"""Dataclasses describing the parsed ADF estate."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

UNRESOLVED = "UNRESOLVED"
AUTO_IR = "AutoResolveIntegrationRuntime"


@dataclass
class Dependency:
    """A dependsOn entry: the upstream activity and its conditions."""

    activity: str
    conditions: list[str]


@dataclass
class Activity:
    """One activity at any nesting depth."""

    name: str
    type: str
    pipeline_name: str
    depends_on: list[Dependency] = field(default_factory=list)
    timeout: str = ""
    retry: str = ""
    type_properties: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    parent_activity: str = ""
    branch: str = ""
    nesting_depth: int = 0
    # Inner activity lists for containers: (branch, activities), branch values per spec 6.3.
    inner: list[tuple[str, list["Activity"]]] = field(default_factory=list)
    is_sequential: bool | None = None
    batch_count: Any = None
    case_count: int | None = None
    # References (6.4); expression references are stored as UNRESOLVED.
    input_datasets: list[str] = field(default_factory=list)
    output_datasets: list[str] = field(default_factory=list)
    dataset: str = ""
    linked_service: str = ""
    child_pipeline: str = ""
    wait_on_completion: bool | None = None
    dataflow_name: str = ""
    # Filled by the resolver / fingerprint step.
    level: int = 0
    dependency_prefix: str = ""
    short_label: str = ""
    linked_services: list[str] = field(default_factory=list)
    source_category: str = ""
    sink_category: str = ""
    uses_onprem: bool = False

    @property
    def is_container(self) -> bool:
        """True for ForEach, Until, IfCondition and Switch."""
        return self.type in ("ForEach", "Until", "IfCondition", "Switch")


@dataclass
class Pipeline:
    """A pipeline and its top-level activity list."""

    name: str
    folder: str = ""
    description: str = ""
    parameters: list[str] = field(default_factory=list)
    variables: list[str] = field(default_factory=list)
    concurrency: Any = None
    activities: list[Activity] = field(default_factory=list)
    source_file: str = ""

    def all_activities(self) -> list[Activity]:
        """Every activity, depth first, in document order."""
        out: list[Activity] = []

        def walk(acts: list[Activity]) -> None:
            for a in acts:
                out.append(a)
                for _, inner in a.inner:
                    walk(inner)

        walk(self.activities)
        return out


@dataclass
class Dataset:
    """A dataset and the linked service behind it."""

    name: str
    type: str = ""
    linked_service: str = ""
    has_parameters: bool = False
    type_properties: dict[str, Any] = field(default_factory=dict)


@dataclass
class LinkedService:
    """A linked service (connection)."""

    name: str
    type: str = ""
    integration_runtime: str = AUTO_IR
    has_parameters: bool = False
    uses_key_vault: bool = False
    type_properties: dict[str, Any] = field(default_factory=dict)


@dataclass
class IntegrationRuntime:
    """An integration runtime (SelfHosted, Managed, or Unknown)."""

    name: str
    type: str = "Managed"


@dataclass
class Trigger:
    """A trigger and the pipelines it starts."""

    name: str
    type: str = ""
    runtime_state: str = ""
    pipelines: list[str] = field(default_factory=list)
    frequency: str = ""
    interval: str = ""
    start_time: str = ""
    time_zone: str = ""
    schedule_details: str = ""
    event_details: str = ""
    delay: str = ""
    max_concurrency: str = ""


@dataclass
class DataFlow:
    """A mapping data flow (counts only)."""

    name: str
    type: str = ""
    source_count: int = 0
    sink_count: int = 0
    transformation_count: int = 0


@dataclass
class Estate:
    """Everything loaded from the ADF repository."""

    input_path: str = ""
    pipelines: dict[str, Pipeline] = field(default_factory=dict)
    datasets: dict[str, Dataset] = field(default_factory=dict)
    linked_services: dict[str, LinkedService] = field(default_factory=dict)
    integration_runtimes: dict[str, IntegrationRuntime] = field(default_factory=dict)
    triggers: dict[str, Trigger] = field(default_factory=dict)
    dataflows: dict[str, DataFlow] = field(default_factory=dict)
    folders_scanned: dict[str, int] = field(default_factory=dict)
