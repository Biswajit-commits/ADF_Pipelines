"""Resolves activity -> dataset -> linked service -> integration runtime, and connection categories."""
from __future__ import annotations

from .models import AUTO_IR, UNRESOLVED, Activity, Estate
from .warnings_log import WarningsLog


class Resolver:
    """Resolves references and categories (Sections 6.6, 6.7 and 8.3)."""

    def __init__(self, estate: Estate, categories: dict[str, list[str]], warnings: WarningsLog) -> None:
        self.estate = estate
        self.warnings = warnings
        self.type_to_category = {t.lower(): cat for cat, types in categories.items() for t in types}
        self._warned_ls_type: set[str] = set()

    # -- integration runtimes -------------------------------------------------
    def ir_type(self, ir_name: str, ls_name: str = "") -> str:
        """SelfHosted, Managed, or Unknown for an integration runtime name."""
        if ir_name in ("", AUTO_IR):
            return "Managed"
        ir = self.estate.integration_runtimes.get(ir_name)
        if ir is None:
            if ir_name == UNRESOLVED:
                return "Unknown"
            self.warnings.add("integrationRuntime", ir_name,
                              f"Referenced integration runtime not found (linked service {ls_name})")
            return "Unknown"
        return ir.type or "Unknown"

    def ls_is_onprem(self, ls_name: str) -> bool:
        """True when the linked service runs on a SelfHosted integration runtime."""
        ls = self.estate.linked_services.get(ls_name)
        return bool(ls) and self.ir_type(ls.integration_runtime, ls_name) == "SelfHosted"

    # -- categories -----------------------------------------------------------
    def ls_category(self, ls_name: str) -> str:
        """Category of a linked service, with -onprem suffix when applicable."""
        ls = self.estate.linked_services.get(ls_name)
        if ls is None:
            return "unknown"
        cat = self.type_to_category.get(ls.type.lower())
        if cat is None:
            cat = "other"
            if ls.type not in self._warned_ls_type:
                self._warned_ls_type.add(ls.type)
                self.warnings.add("linkedService", ls_name, f"Unknown linked service type '{ls.type}'")
        return f"{cat}-onprem" if self.ls_is_onprem(ls_name) else cat

    def dataset_ls(self, ds_name: str, act: Activity | None = None) -> str:
        """Linked service behind a dataset, or '' when it cannot be resolved (warning added)."""
        if not ds_name or ds_name == UNRESOLVED:
            return ""
        ds = self.estate.datasets.get(ds_name)
        if ds is None:
            self.warnings.add("activity" if act else "dataset", act.name if act else ds_name,
                              f"Referenced dataset '{ds_name}' not found", act.pipeline_name if act else "")
            return ""
        if not ds.linked_service or ds.linked_service == UNRESOLVED:
            return ""
        if ds.linked_service not in self.estate.linked_services:
            self.warnings.add("dataset", ds_name, f"Referenced linked service '{ds.linked_service}' not found")
            return ""
        return ds.linked_service

    def datasets_category(self, ds_names: list[str], act: Activity) -> str:
        """Distinct categories for datasets, sorted and joined with '/'; 'unknown' if none resolve."""
        cats = set()
        for ds in ds_names:
            ls = self.dataset_ls(ds, act)
            cats.add(self.ls_category(ls) if ls else "unknown")
        return "/".join(sorted(cats)) if cats else "unknown"

    # -- activities -----------------------------------------------------------
    def resolve_activity(self, act: Activity) -> None:
        """Fill linked_services, source/sink categories and on-prem flag on an activity."""
        ls_names: list[str] = []
        if act.type == "Copy":
            act.source_category = self.datasets_category(act.input_datasets, act)
            act.sink_category = self.datasets_category(act.output_datasets, act)
            ls_names = [self.dataset_ls(d, act) for d in act.input_datasets + act.output_datasets]
        elif act.dataset:
            act.source_category = self.datasets_category([act.dataset], act)
            ls_names = [self.dataset_ls(act.dataset, act)]
        elif act.type in ("Lookup", "GetMetadata", "Delete", "Validation"):
            act.source_category = "unknown"
        if act.linked_service and act.linked_service != UNRESOLVED:
            if act.linked_service not in self.estate.linked_services:
                self.warnings.add("activity", act.name, f"Referenced linked service '{act.linked_service}' not found",
                                  act.pipeline_name)
            else:
                ls_names.append(act.linked_service)
                if not act.source_category:
                    act.source_category = self.ls_category(act.linked_service)
        act.linked_services = sorted({x for x in ls_names if x})
        act.uses_onprem = any(self.ls_is_onprem(x) for x in act.linked_services)

    def resolve_all(self) -> None:
        """Resolve every activity in every pipeline and check pipeline/data flow references."""
        for pl in self.estate.pipelines.values():
            for act in pl.all_activities():
                self.resolve_activity(act)
                if act.child_pipeline and act.child_pipeline != UNRESOLVED \
                        and act.child_pipeline not in self.estate.pipelines:
                    self.warnings.add("activity", act.name, f"Referenced pipeline '{act.child_pipeline}' not found",
                                      pl.name)
                if act.dataflow_name and act.dataflow_name != UNRESOLVED \
                        and act.dataflow_name not in self.estate.dataflows:
                    self.warnings.add("activity", act.name, f"Referenced data flow '{act.dataflow_name}' not found",
                                      pl.name)
        for tr in self.estate.triggers.values():
            for p in tr.pipelines:
                if p != UNRESOLVED and p not in self.estate.pipelines:
                    self.warnings.add("trigger", tr.name, f"Referenced pipeline '{p}' not found")
        for ds in self.estate.datasets.values():
            if ds.linked_service and ds.linked_service != UNRESOLVED \
                    and ds.linked_service not in self.estate.linked_services:
                self.warnings.add("dataset", ds.name, f"Referenced linked service '{ds.linked_service}' not found")
        for ls in self.estate.linked_services.values():
            self.ls_category(ls.name)
