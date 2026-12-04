"""Resolves activity -> dataset -> linked service -> integration runtime, and connection categories.

resolver.py follows each activity's references down to the systems it actually touches: activity, then dataset, then linked service, then integration runtime. 

Along the way it fills in the activity fields that loader.py left empty (the ones models.py marks as filled by the resolver).

"""

from __future__ import annotations

from typing import Optional

from .loader import iter_activities, ref_name
from .models import AUTO_IR, UNRESOLVED, Activity, Repo
from .warnings_log import WarningsLog

DATASET_ACTIVITY_TYPES = {"Lookup", "GetMetadata", "Delete", "Validation"}
LS_PREFIXES = ("Databricks", "HDInsight", "Synapse", "AzureML")
LS_TYPES = {"SqlServerStoredProcedure", "Script", "WebActivity", "WebHook", "AzureFunctionActivity", "Custom",
            "SparkJob", "DataLakeAnalyticsU-SQL", "AzureDataExplorerCommand"}


class Resolver:
    """Resolves references and categories for activities and linked services."""

    def __init__(self, repo: Repo, categories: dict[str, list[str]], warnings: WarningsLog) -> None:
        """Build the type -> category lookup."""
        self.repo = repo
        self.warnings = warnings
        self.type_to_category = {t: c for c, types in categories.items() for t in types}

    def ir_type(self, ir_name: str, ls_name: str = "") -> str:
        """Return SelfHosted, Managed or Unknown for an integration runtime name."""
        if ir_name == AUTO_IR:
            return "Managed"
        ir = self.repo.integration_runtimes.get(ir_name)
        if ir is None:
            self.warnings.add("integrationRuntime", ir_name,
                              f"Integration runtime referenced by linked service '{ls_name}' not found")
            return "Unknown"
        return ir.type or "Unknown"

    def ls_is_onprem(self, ls_name: str) -> bool:
        """True if the linked service runs on a SelfHosted integration runtime."""
        ls = self.repo.linked_services.get(ls_name)
        return bool(ls) and self.ir_type(ls.integration_runtime, ls_name) == "SelfHosted"

    def ls_category(self, ls_name: Optional[str]) -> str:
        """Category of a linked service, with -onprem suffix; unknown if unresolvable."""
        if not ls_name or ls_name == UNRESOLVED:
            return "unknown"
        ls = self.repo.linked_services.get(ls_name)
        if ls is None:
            return "unknown"
        cat = self.type_to_category.get(ls.type)
        if cat is None:
            self.warnings.add("linkedService", ls_name, f"Unknown linked service type '{ls.type}'")
            cat = "other"
        return cat + "-onprem" if self.ls_is_onprem(ls_name) else cat

    def dataset_ls(self, ds_name: str, act: Optional[Activity] = None) -> Optional[str]:
        """Linked service of a dataset, warning when the dataset or linked service is missing."""
        if ds_name == UNRESOLVED:
            return None
        ds = self.repo.datasets.get(ds_name)
        pl = act.pipeline_name if act else ""
        if ds is None:
            self.warnings.add("activity" if act else "dataset", act.name if act else ds_name,
                              f"Referenced dataset '{ds_name}' not found", pl)
            return None
        if ds.linked_service and ds.linked_service != UNRESOLVED and \
                ds.linked_service not in self.repo.linked_services:
            self.warnings.add("dataset", ds_name, f"Referenced linked service '{ds.linked_service}' not found")
            return None
        return ds.linked_service if ds.linked_service != UNRESOLVED else None

    def dataset_category(self, ds_names: list[str], act: Optional[Activity] = None) -> str:
        """Joined distinct categories for one or more datasets."""
        if not ds_names:
            return "unknown"
        cats = sorted({self.ls_category(self.dataset_ls(d, act)) for d in ds_names})
        return "/".join(cats)

    def resolve_activity(self, act: Activity) -> None:
        """Fill dataset, linked service, category and container details on an activity."""
        tp, raw, pl = act.type_properties, act.raw, act.pipeline_name
        lss: set[str] = set()
        if act.type == "Copy":
            act.source_datasets = self._refs(raw.get("inputs"), act, "input dataset")
            act.sink_datasets = self._refs(raw.get("outputs"), act, "output dataset")
            act.source_category = self.dataset_category(act.source_datasets, act)
            act.sink_category = self.dataset_category(act.sink_datasets, act)
        elif act.type in DATASET_ACTIVITY_TYPES:
            ds = ref_name(tp.get("dataset"), self.warnings, "activity", act.name, pl, "dataset reference")
            act.source_datasets = [ds] if ds else []
            act.source_category = self.dataset_category(act.source_datasets, act)
        for d in act.source_datasets + act.sink_datasets:
            ls = self.dataset_ls(d, act)
            if ls:
                lss.add(ls)
        if act.type in LS_TYPES or act.type.startswith(LS_PREFIXES):
            direct = ref_name(raw.get("linkedServiceName"), self.warnings, "activity", act.name, pl,
                              "linked service reference")
            if direct:
                if direct != UNRESOLVED and direct not in self.repo.linked_services:
                    self.warnings.add("activity", act.name, f"Referenced linked service '{direct}' not found", pl)
                elif direct != UNRESOLVED:
                    lss.add(direct)
                act.source_category = self.ls_category(direct)
            elif act.type in ("SqlServerStoredProcedure", "Script"):
                act.source_category = "unknown"
        if act.type == "ExecutePipeline":
            act.child_pipeline = ref_name(tp.get("pipeline"), self.warnings, "activity", act.name, pl,
                                          "pipeline reference") or ""
            act.wait_on_completion = bool(tp.get("waitOnCompletion", True))
        if act.type == "ExecuteDataFlow":
            act.dataflow_name = ref_name(tp.get("dataflow"), self.warnings, "activity", act.name, pl,
                                         "data flow reference") or ""
            if act.dataflow_name and act.dataflow_name != UNRESOLVED and \
                    act.dataflow_name not in self.repo.dataflows:
                self.warnings.add("activity", act.name, f"Referenced data flow '{act.dataflow_name}' not found", pl)
        act.linked_services = sorted(lss)
        act.uses_onprem = any(self.ls_is_onprem(ls) for ls in lss)

    def _refs(self, items: object, act: Activity, what: str) -> list[str]:
        """Reference names from a list of reference objects."""
        out = []
        for it in items if isinstance(items, list) else []:
            n = ref_name(it, self.warnings, "activity", act.name, act.pipeline_name, what)
            if n:
                out.append(n)
        return out

    def resolve_all(self) -> None:
        """Resolve every activity in every pipeline."""
        for pl in self.repo.pipelines.values():
            for act in iter_activities(pl.activities):
                try:
                    self.resolve_activity(act)
                except Exception as exc:
                    self.warnings.add("activity", act.name, f"Could not resolve references: {exc}", pl.name)
