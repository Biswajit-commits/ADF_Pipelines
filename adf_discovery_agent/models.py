"""Dataclasses for parsed ADF objects and output column contracts.

models.py defines the data model the agent shares across modules. 

It has no logic of its own: just constants, dataclasses for the parsed ADF objects, and the fixed column lists for each output file.

How it fits in
    - loader.py creates these objects from the repository JSON files.
    - resolver.py and fingerprint.py fill in the derived fields on Activity.
    - The *_COLUMNS lists define the exact column order of every CSV file. Other tools
      (the Conversion Accelerator) depend on them, so treat them as a contract.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# Placeholder used wherever a value cannot be determined (for example an expression-based reference).
UNRESOLVED = "UNRESOLVED"

# ADF's implicit default integration runtime. It has no file in the repository and is always Managed.
AUTO_IR = "AutoResolveIntegrationRuntime"


@dataclass
class Dependency:
    """A dependsOn entry of an activity.

    Attributes:
        activity: Name of the activity this one waits for (in the same activity list).
        conditions: Dependency conditions such as Succeeded, Failed, Skipped or Completed.
    """

    activity: str
    conditions: list[str]


@dataclass
class Activity:
    """One ADF activity, possibly nested inside a container.

    The first group of fields comes straight from the pipeline JSON (set by loader.py).
    The later fields are derived: ``level`` by fingerprint.assign_levels() and the
    reference and category fields by resolver.Resolver.

    Key attributes:
        parent / branch / nesting_depth: Where the activity sits. Top-level activities have
            an empty parent and depth 0.
        inner: For containers, the inner activity lists as (branch, activities) pairs.
        raw: The original activity JSON, kept for fields the parser does not model.
    """

    name: str
    type: str
    pipeline_name: str
    depends_on: list[Dependency] = field(default_factory=list)
    timeout: str = ""
    retry: str = ""
    state: str = "Active"
    on_inactive_mark_as: str = ""
    type_properties: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    parent: str = ""
    branch: str = ""
    nesting_depth: int = 0
    # (branch, activities) for containers; Switch cases use "case:<value>".
    inner: list[tuple[str, list["Activity"]]] = field(default_factory=list)
    level: int = 0
    # Filled by the resolver.
    source_datasets: list[str] = field(default_factory=list)
    sink_datasets: list[str] = field(default_factory=list)
    linked_services: list[str] = field(default_factory=list)
    source_category: str = ""
    sink_category: str = ""
    uses_onprem: bool = False
    child_pipeline: str = ""
    wait_on_completion: Optional[bool] = None
    dataflow_name: str = ""
    is_sequential: Optional[bool] = None
    batch_count: Any = None
    case_count: int = 0


@dataclass
class Pipeline:
    """One ADF pipeline.

    Attributes:
        folder: ADF UI folder path (properties.folder.name), not a file system folder.
        parameters / variables: Names only; values are not needed for discovery.
        activities: Top-level activities. Nested activities live in Activity.inner.
        file_path: Source JSON file, kept for troubleshooting.
    """

    name: str
    folder: str = ""
    description: str = ""
    parameters: list[str] = field(default_factory=list)
    variables: list[str] = field(default_factory=list)
    concurrency: Any = None
    activities: list[Activity] = field(default_factory=list)
    file_path: str = ""


@dataclass
class Dataset:
    """One ADF dataset.

    Attributes:
        linked_service: Name of the linked service behind the dataset, UNRESOLVED if it is
            an expression, or None if absent.
        type_properties: Raw typeProperties; used to find config table schema and table names.
    """

    name: str
    type: str = ""
    linked_service: Optional[str] = None
    has_parameters: bool = False
    type_properties: dict[str, Any] = field(default_factory=dict)


@dataclass
class LinkedService:
    """One ADF linked service. type_properties is kept in memory only and never written out.

    type_properties can contain connection strings and credentials. Only the server and
    database names are ever extracted from it (see config_tables.server_and_database()).

    Attributes:
        integration_runtime: IR name from connectVia, or AUTO_IR when not set.
        uses_key_vault: True if any secret is an Azure Key Vault reference.
    """

    name: str
    type: str = ""
    integration_runtime: str = AUTO_IR
    has_parameters: bool = False
    uses_key_vault: bool = False
    type_properties: dict[str, Any] = field(default_factory=dict)


@dataclass
class IntegrationRuntime:
    """One ADF integration runtime.

    Attributes:
        type: SelfHosted (reaches on-premises systems) or Managed.
    """

    name: str
    type: str = ""


@dataclass
class Trigger:
    """One ADF trigger, flattened to the trigger_inventory.csv fields.

    Schedule fields are filled for schedule and tumbling window triggers.
    event_details is filled for blob and custom event triggers.
    """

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


@dataclass
class DataFlow:
    """One ADF mapping data flow, summarised by its number of sources, sinks and transformations."""

    name: str
    type: str = ""
    source_count: int = 0
    sink_count: int = 0
    transformation_count: int = 0


@dataclass
class Repo:
    """All objects loaded from an ADF Git repository.

    Every collection is a dict keyed by object name, because ADF references objects by name.
    """

    root: str
    pipelines: dict[str, Pipeline] = field(default_factory=dict)
    datasets: dict[str, Dataset] = field(default_factory=dict)
    linked_services: dict[str, LinkedService] = field(default_factory=dict)
    integration_runtimes: dict[str, IntegrationRuntime] = field(default_factory=dict)
    triggers: dict[str, Trigger] = field(default_factory=dict)
    dataflows: dict[str, DataFlow] = field(default_factory=dict)
    # Per object type: folders used, files loaded/skipped; plus "unmapped" file count.
    coverage: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Output column contracts.
#
# Each list fixes the exact columns and their order for one CSV file (and the matching
# Excel sheet). Do not reorder or rename without updating downstream consumers.
# ---------------------------------------------------------------------------

PIPELINE_COLUMNS = [
    "pipeline_name", "folder", "total_activity_count", "top_level_activity_count", "max_nesting_depth",
    "activity_types", "parameter_count", "parameter_names", "variable_count", "calls_pipelines",
    "called_by_pipelines", "triggers", "has_trigger", "uses_onprem", "uses_dataflow", "linked_services_used",
    "possibly_unused", "complexity", "complexity_reasons",
]
ACTIVITY_COLUMNS = [
    "pipeline_name", "activity_name", "activity_type", "short_label", "parent_activity", "branch",
    "nesting_depth", "level", "depends_on", "dependency_prefix", "source_datasets", "sink_datasets",
    "linked_services", "source_category", "sink_category", "child_pipeline", "wait_on_completion",
    "dataflow_name", "is_sequential", "batch_count", "timeout", "retry", "state", "on_inactive_mark_as",
]
CONNECTION_COLUMNS = [
    "linked_service_name", "linked_service_type", "category", "integration_runtime", "integration_runtime_type",
    "is_onprem", "is_parameterized", "uses_key_vault", "dataset_count", "pipeline_count", "pipelines",
]
TRIGGER_COLUMNS = [
    "trigger_name", "trigger_type", "runtime_state", "pipelines", "frequency", "interval", "start_time",
    "time_zone", "schedule_details", "event_details",
]
WARNING_COLUMNS = ["object_type", "object_name", "pipeline_name", "message"]
FINGERPRINT_COLUMNS = ["pipeline_name", "fingerprint_id", "fingerprint_text", "activity_count", "max_nesting_depth"]
PATTERN_COLUMNS = [
    "rank", "fingerprint_id", "fingerprint_text", "pipeline_count", "percent_of_pipelines",
    "cumulative_percent", "example_pipelines", "uses_onprem_count",
]
CONFIG_TABLE_COLUMNS = [
    "config_table_id", "linked_service", "linked_service_type", "server", "database", "schema", "table",
    "source_procedure", "access_methods", "roles", "lookup_activities", "pipelines", "pipeline_count",
    "sample_query", "column_count", "row_count", "primary_key", "sensitive_columns", "ddl_status",
    "source_ddl_file", "data_file",
]
CONFIG_COLUMN_COLUMNS = [
    "config_table_id", "schema", "table", "column_name", "ordinal_position", "data_type", "max_length",
    "numeric_precision", "numeric_scale", "datetime_precision", "is_nullable", "default_value", "is_identity",
    "identity_seed", "identity_increment", "is_primary_key", "primary_key_ordinal", "is_sensitive",
]
# Columns whose values are kept in the order given (not sorted) when joined.
# The primary key column order matters, so it must not be sorted alphabetically.
ORDERED_LIST_COLUMNS = {"primary_key"}
