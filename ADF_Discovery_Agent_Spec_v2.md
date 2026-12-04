# ADF Discovery Agent - Code Generation Instructions

## 1. Purpose

Build a Python tool called **ADF Discovery Agent**. It reads Azure Data Factory (ADF) objects exported to a Git repository and produces:

1. An **inventory** of the ADF estate (pipelines, activities, connections, triggers, summary).
2. A **structural fingerprint** for every pipeline, and a list of **pattern candidates** (groups of pipelines that share the same fingerprint).

The agent only **discovers and reports**. It must not convert, modify or deploy anything.

These outputs will later feed the conversion accelerator (ADF -> Snowflake stored procedures + Airflow orchestration), so the output formats defined here are a contract and must be followed exactly.

### Revision notes (v2.1)

Changes made after the first implementation of this spec. No output file, column or fingerprint rule changed.

- **Configurable folder mapping** (Sections 3, 4, 5, 7.6, 10, 12): object folders are mapped in `config/folders.json` (override with `--folders`), read recursively and matched case-insensitively. Anything not loaded (missing, unmapped, wrong-type or duplicate files) is reported in `warnings.csv`, so no file is skipped silently. The console summary shows folder coverage.
- **Code documentation standard** (Section 2): module, class and function docstrings plus "why" comments are required in all Python files, including tests and `run_discovery.py`.
- **Click-to-run wrapper** (Section 3): `run_discovery.py` at the repository root.

---

## 2. Technical requirements

- Python 3.10 or later.
- Use only the standard library for core logic: `json`, `csv`, `hashlib`, `pathlib`, `argparse`, `logging`, `dataclasses`, `collections`, `re`, `html`, `base64`, `datetime`.
- Use `openpyxl` for the Excel report (Section 7.10). This is the only required third-party runtime dependency.
- Optional dependencies, used only when installed or when the related option is used:
  - `sqlglot`: more accurate extraction of table names from Lookup queries (Section 7.11.1). A regex fallback must work without it.
  - `pyodbc`: only for the optional live metadata mode (Section 7.11.5).
- Build the HTML report with the standard library only (no web frameworks, no external CSS/JS libraries, no CDN links).
- Use `pytest` for tests.
- Provide a `requirements.txt` listing `openpyxl` and `pytest`.
- Type hints on all functions.
- Code documentation (applies to every Python file, including `tests/` and `run_discovery.py`):
  - A module docstring at the top of every file: its purpose, main responsibilities, and where it fits in the scan flow (load, resolve, inventory, fingerprint, config tables, metrics, reports).
  - A docstring for every class (purpose and key attributes) and every function and method, including private and nested helpers. Describe what it does, important arguments, the return value, and exceptions or side effects where relevant.
  - Comments before complex logic, important processing steps and non-obvious conditions. Explain why something is done, not what the code does; do not comment obvious statements.
  - Simple, professional English; short comments on separate lines with blank lines between sections; one consistent style across all files.
- All output files written as UTF-8 with BOM (`utf-8-sig`) so they open correctly in Excel.
- The agent must never crash because of one bad or unexpected file. Log a warning, record it in the warnings output, and continue.

---

## 3. Project structure

```
adf_discovery_agent/
  __init__.py
  __main__.py            # CLI entry point
  config/
    labels.json          # activity type -> short label mapping (Section 8.2)
    categories.json      # linked service type -> category mapping (Section 8.3)
    complexity.json      # complexity rating thresholds (Section 7.1.1)
    folders.json         # object type -> folder name(s), plus ignore list (Section 5)
  loader.py              # reads Git-format ADF folders
  models.py              # dataclasses
  resolver.py            # activity -> dataset -> linked service -> integration runtime
  inventory.py           # builds inventory outputs
  fingerprint.py         # builds fingerprints and pattern candidates
  metrics.py             # computes all report metrics once (Section 7.8)
  findings.py            # rule-based key findings text (Section 7.8)
  report.py              # writes CSV files and summary.md
  report_html.py         # writes the HTML client report (Section 7.9)
  report_excel.py        # writes the Excel client report (Section 7.10)
  charts_svg.py          # inline SVG bar charts for the HTML report
  config_tables.py       # identifies config tables from Lookup activities (Section 7.11)
  sql_tables.py          # extracts table references from SQL queries
  source_metadata.py     # metadata request scripts, metadata loading, live mode, source DDL
  warnings_log.py        # collects warnings
tests/
  fixtures/              # small hand-made ADF JSON samples
    make_fixtures.py     # generates the fixture repository and metadata files
  test_loader.py
  test_resolver.py
  test_inventory.py
  test_fingerprint.py
  test_reports.py
  test_config_tables.py
  test_folders.py        # folder mapping (Section 5)
run_discovery.py         # click-to-run wrapper with a settings block (repository root)
```

---

## 4. Command-line interface

```
python -m adf_discovery_agent scan --input <path-to-adf-repo-root> --output <output-folder>
```

Optional arguments:

- `--labels <path>`: override the default `labels.json`.
- `--categories <path>`: override the default `categories.json`.
- `--folders <path>`: override the default `folders.json`, for repositories whose folder names differ from the ADF defaults (Section 5).
- `--log-level <DEBUG|INFO|WARNING>`: default `INFO`.
- `--formats <list>`: comma-separated report formats to produce, from `csv`, `md`, `html`, `xlsx`. Default: all four. CSV files are always produced because other tools depend on them; this option only controls `md`, `html` and `xlsx`.
- `--client-name <text>`: client name shown on the HTML and Excel reports. Default: empty.
- `--project-name <text>`: project or engagement name. Default: `ADF Migration Discovery`.
- `--prepared-by <text>`: author or team name. Default: empty.
- `--classification <text>`: confidentiality label shown in the report header and footer. Default: `Confidential`.
- `--logo <path>`: optional PNG or SVG logo, embedded in the HTML report as a base64 data URI.
- `--accent-color <hex>`: report accent colour, for example `#1F4E79` (the default).
- `--source-metadata <folder>`: folder with config table metadata (and optional data) files returned by the client DBA (Section 7.11.4).
- `--live-metadata <connections.yaml>`: optional; read config table metadata directly from source databases using read-only connections (Section 7.11.5). Use only with client approval.
- `--export-config-data`: with `--live-metadata`, also export config table data to CSV.

On completion, print a short console summary: number of pipelines, activities, linked services, triggers, distinct fingerprints, and warnings, plus the output folder path. Then print a **folder coverage** list: for each object type, the folder(s) read (or `NOT FOUND` with the names looked for) and the number of files loaded and skipped, plus the number of JSON files outside mapped folders that were not loaded.

---

## 5. Input format

The input is an ADF Git repository root. By default it contains one folder per object type, each holding one JSON file per object (this is the layout ADF's own Git integration creates):

```
<repo-root>/
  pipeline/
  dataset/
  linkedService/
  trigger/
  dataflow/
  integrationRuntime/
  factory/               # optional, may be ignored
```

### 5.1 Folder mapping (`config/folders.json`)

Folder names are not hard-coded. `config/folders.json` maps each object type to one or more folder paths relative to `--input`, plus an `ignore` list:

```json
{
  "pipeline": ["pipeline"],
  "dataset": ["dataset"],
  "linkedService": ["linkedService"],
  "trigger": ["trigger"],
  "dataflow": ["dataflow"],
  "integrationRuntime": ["integrationRuntime"],
  "ignore": ["factory", "tests", "publish_config.json", "arm-template-parameters-definition.json"]
}
```

- `--folders <path>` replaces the default file. Any object type left out uses its standard ADF folder name.
- A type may list several folders, for example `"pipeline": ["Pipelines_Export", "legacy/pipelines"]`. A single string is accepted as a one-item list.
- `ignore` entries match a folder or file name at any depth, or a path relative to the root. Hidden folders (starting with `.`) are always ignored.
- Unknown keys (for example the typo `pipelines`) or values that are not lists of strings stop the run with a clear message.

### 5.2 Reading rules

- Mapped folders are matched exactly first, then case-insensitively part by part (exports made on Windows often differ only in letter case).
- JSON files are read from each mapped folder **and its subfolders**. Non-JSON files are ignored.
- Every JSON file has a top-level `name` and a `properties` object; a file without them is skipped with a warning.
- If a file fails to parse, record a warning and skip it.
- ADF Git files carry a top-level `type` such as `Microsoft.DataFactory/factories/pipelines`. If that type does not match the folder's object type, the file is skipped with a warning (it would otherwise be parsed as the wrong object).
- If two files of the same type have the same object name, the first (in sorted path order) is loaded and the other is skipped with a warning, because ADF references objects by name.

### 5.3 Nothing is skipped silently

- **Missing mapped folder:** treat it as zero objects. Record a warning when the `pipeline` folder is missing, and for any other type only when loaded objects reference it (activities reference datasets; datasets or activities reference linked services; ExecuteDataFlow activities exist; linked services reference a non-default integration runtime). A missing `trigger` folder is logged as INFO only.
- **Files outside mapped folders:** after loading, walk the rest of the input folder (skipping mapped, ignored and hidden folders, the output folder and the agent's own package folder) and record one warning per folder and kind:
  - ADF object files of a supported type: name the `folders.json` entry to add (for example `add "Pipelines_Export" to "pipeline"`). They are **not** loaded automatically, so the user stays in control of what is scanned.
  - ADF object files of a type the agent does not use (for example `managedVirtualNetworks`): reported as not used.
  - Other JSON files: listed by name (up to five), with a hint to add them to `ignore`.

---

## 6. Parsing rules

### 6.1 Pipelines

From each pipeline file, read:

- `name`
- `properties.folder.name` (may be missing -> empty string)
- `properties.description` (may be missing)
- `properties.parameters` (object; keys are parameter names)
- `properties.variables` (object; keys are variable names)
- `properties.concurrency` (may be missing)
- `properties.activities` (list of top-level activities)

### 6.2 Activities

For each activity, read:

- `name`
- `type`
- `dependsOn`: list of `{ "activity": <name>, "dependencyConditions": [<conditions>] }`. Conditions are `Succeeded`, `Failed`, `Skipped`, `Completed`.
- `policy.timeout` and `policy.retry` (may be missing)
- `state` (`Active` or `Inactive`; missing means `Active`) and `onInactiveMarkAs` (`Succeeded`, `Failed` or `Skipped`; missing means `Succeeded`). ADF uses these for deactivated activities.
- `typeProperties` (object)

### 6.3 Nested activities (critical)

Container activities hold inner activities. These **must** be parsed recursively, at any depth. Each inner activity keeps a reference to its parent activity and its branch.

| Container `type` | Where inner activities are | Branch value to record |
|---|---|---|
| `ForEach` | `typeProperties.activities` | `loop` |
| `Until` | `typeProperties.activities` | `loop` |
| `IfCondition` | `typeProperties.ifTrueActivities` | `ifTrue` |
| `IfCondition` | `typeProperties.ifFalseActivities` | `ifFalse` |
| `Switch` | `typeProperties.cases[*].activities` | `case:<case value>` |
| `Switch` | `typeProperties.defaultActivities` | `default` |

Also record for containers:

- ForEach: `typeProperties.isSequential` (default `false`), `typeProperties.batchCount` (may be missing).
- Switch: number of cases.

Dependencies (`dependsOn`) only refer to activities **in the same activity list** (same container and same branch). Resolve them within that scope only.

### 6.4 Activity references to other objects

| Activity `type` | Reference | Location |
|---|---|---|
| `Copy` | Source dataset(s) | `inputs[*].referenceName` |
| `Copy` | Sink dataset(s) | `outputs[*].referenceName` |
| `Lookup`, `GetMetadata`, `Delete`, `Validation` | Dataset | `typeProperties.dataset.referenceName` |
| `SqlServerStoredProcedure`, `Script` | Linked service | `linkedServiceName.referenceName` |
| `ExecutePipeline` | Child pipeline | `typeProperties.pipeline.referenceName`; also read `typeProperties.waitOnCompletion` (default `true`) |
| `ExecuteDataFlow` | Data flow | `typeProperties.dataflow.referenceName` |
| `WebActivity`, `WebHook`, `AzureFunctionActivity` | Linked service (optional) | `linkedServiceName.referenceName` if present |
| Databricks, HDInsight, Synapse, Custom, AzureML activities | Linked service | `linkedServiceName.referenceName` if present |

If a reference value is not a plain string (for example an expression object), record it as `UNRESOLVED` and add a warning.

### 6.5 Datasets

From each dataset file, read:

- `name`
- `properties.type`
- `properties.linkedServiceName.referenceName`
- `properties.parameters` (record whether any exist)

### 6.6 Linked services

From each linked service file, read:

- `name`
- `properties.type`
- `properties.connectVia.referenceName` -> integration runtime name. If missing, use `AutoResolveIntegrationRuntime`.
- `properties.parameters` (record whether any exist)
- Whether any value anywhere inside `properties.typeProperties` is an object with `"type": "AzureKeyVaultSecret"` -> `uses_key_vault = true`.

### 6.7 Integration runtimes

From each integration runtime file, read:

- `name`
- `properties.type` (`SelfHosted` or `Managed`)

`AutoResolveIntegrationRuntime` is implicit (no file) and is type `Managed`.

A linked service is **on-prem** when its integration runtime type is `SelfHosted`. If the integration runtime file is missing for a referenced name, mark the type as `Unknown` and add a warning.

### 6.8 Triggers

From each trigger file, read:

- `name`
- `properties.type`: `ScheduleTrigger`, `TumblingWindowTrigger`, `BlobEventsTrigger`, `CustomEventsTrigger`, or other.
- `properties.runtimeState` (`Started` / `Stopped`; may be missing).
- Pipelines started:
  - Schedule and event triggers: `properties.pipelines[*].pipelineReference.referenceName`
  - Tumbling window triggers: `properties.pipeline.pipelineReference.referenceName`
- Schedule details from `properties.typeProperties`:
  - Schedule trigger: `recurrence.frequency`, `recurrence.interval`, `recurrence.startTime`, `recurrence.timeZone`, `recurrence.schedule` (store as compact JSON string).
  - Tumbling window: `frequency`, `interval`, `startTime`, `delay`, `maxConcurrency`.
  - Blob event: `blobPathBeginsWith`, `blobPathEndsWith`, `events` (joined with `;`).

### 6.9 Data flows

From each data flow file, read:

- `name`
- `properties.type`
- Counts of `properties.typeProperties.sources`, `sinks` and `transformations` (missing -> 0).

---

## 7. Inventory outputs

All files go into the `--output` folder. List-type values inside a CSV cell are joined with `;` and sorted alphabetically unless stated otherwise. Booleans are written as `true` / `false`.

### 7.1 `pipeline_inventory.csv`

One row per pipeline.

| Column | Description |
|---|---|
| `pipeline_name` | Pipeline name |
| `folder` | ADF folder path |
| `total_activity_count` | All activities including nested ones |
| `top_level_activity_count` | Activities directly in `properties.activities` |
| `max_nesting_depth` | 0 if no containers; 1 if containers have no nested containers; and so on |
| `activity_types` | Distinct activity types used (including nested) |
| `parameter_count` | Number of pipeline parameters |
| `parameter_names` | Parameter names |
| `variable_count` | Number of pipeline variables |
| `calls_pipelines` | Child pipelines called via ExecutePipeline (including nested) |
| `called_by_pipelines` | Pipelines that call this pipeline |
| `triggers` | Triggers that start this pipeline |
| `has_trigger` | `true` if at least one trigger starts it |
| `uses_onprem` | `true` if any activity resolves to an on-prem linked service |
| `uses_dataflow` | `true` if it contains ExecuteDataFlow |
| `linked_services_used` | Distinct linked services used (via datasets or directly) |
| `possibly_unused` | `true` if the pipeline has no trigger and is not called by any other pipeline |
| `complexity` | `Low`, `Medium` or `High` (Section 7.1.1) |
| `complexity_reasons` | The rules that set the rating, `;`-joined |

#### 7.1.1 Complexity rating

A simple, rule-based rating to help the client and the delivery team size the migration. Thresholds and activity type lists are stored in `config/complexity.json` so they can be tuned without code changes.

**High** if any of these is true:
- `uses_onprem` is `true` (reason `onprem_source`)
- the pipeline contains any of: ExecuteDataFlow, ExecuteWranglingDataflow, ExecuteSSISPackage, DataLakeAnalyticsU-SQL, any Databricks, HDInsight, Synapse Notebook/Spark, Custom or AzureML activity, or an `Other(...)` label (reason `complex_activity:<type>`)
- `max_nesting_depth` >= 2 (reason `deep_nesting`)
- `total_activity_count` > 25 (reason `many_activities`)

**Medium** if not High and any of these is true:
- `total_activity_count` between 8 and 25 (reason `moderate_activities`)
- `max_nesting_depth` = 1 (reason `has_container`)
- `calls_pipelines` is not empty (reason `calls_children`)
- contains WebActivity, WebHook or AzureFunctionActivity (reason `external_call`)
- any activity has a dependency condition other than `Succeeded` (reason `error_handling_path`)

**Low** otherwise (reason `simple`).

### 7.2 `activity_inventory.csv`

One row per activity, including nested activities.

| Column | Description |
|---|---|
| `pipeline_name` | Owning pipeline |
| `activity_name` | Activity name |
| `activity_type` | ADF `type` value |
| `short_label` | Short label from Section 8.2 (without nested content; containers shown as e.g. `ForEach`, `ForEachSeq`, `If`, `Switch`, `Until`) |
| `parent_activity` | Name of the container activity, empty for top-level |
| `branch` | `loop`, `ifTrue`, `ifFalse`, `case:<value>`, `default`, or empty |
| `nesting_depth` | 0 for top-level, 1 inside one container, etc. |
| `level` | Dependency level within its own activity list (Section 8.4, Step 3) |
| `depends_on` | Entries formatted `ActivityName:Condition1,Condition2`, joined with `;` |
| `dependency_prefix` | Prefix from Section 8.4, Step 2 (empty if none) |
| `source_datasets` | Copy inputs; or the dataset for Lookup/GetMetadata/Delete/Validation |
| `sink_datasets` | Copy outputs |
| `linked_services` | Linked services resolved from datasets or direct reference |
| `source_category` | Category (Section 8.3) of: the input datasets for Copy; the activity's dataset for Lookup, GetMetadata, Delete and Validation; the directly referenced linked service for SqlServerStoredProcedure, Script and other activities that have one; otherwise empty |
| `sink_category` | Category of the output datasets for Copy; otherwise empty |
| `child_pipeline` | For ExecutePipeline |
| `wait_on_completion` | For ExecutePipeline |
| `dataflow_name` | For ExecuteDataFlow |
| `is_sequential` | For ForEach |
| `batch_count` | For ForEach |
| `timeout` | `policy.timeout` |
| `retry` | `policy.retry` |
| `state` | `Active` or `Inactive` |
| `on_inactive_mark_as` | `Succeeded`, `Failed` or `Skipped` for inactive activities; empty for active ones |

### 7.3 `connection_inventory.csv`

One row per linked service.

| Column | Description |
|---|---|
| `linked_service_name` | Name |
| `linked_service_type` | ADF type |
| `category` | Category from Section 8.3, including `-onprem` suffix if applicable |
| `integration_runtime` | IR name |
| `integration_runtime_type` | `SelfHosted`, `Managed`, or `Unknown` |
| `is_onprem` | `true` if IR type is `SelfHosted` |
| `is_parameterized` | `true` if it has parameters |
| `uses_key_vault` | `true` if any secret comes from Azure Key Vault |
| `dataset_count` | Number of datasets using it |
| `pipeline_count` | Number of pipelines using it (via datasets or directly) |
| `pipelines` | Names of those pipelines |

### 7.4 `trigger_inventory.csv`

One row per trigger.

| Column | Description |
|---|---|
| `trigger_name` | Name |
| `trigger_type` | ADF trigger type |
| `runtime_state` | `Started`, `Stopped`, or empty |
| `pipelines` | Pipelines started |
| `frequency` | Schedule or tumbling window frequency |
| `interval` | Interval |
| `start_time` | Start time |
| `time_zone` | Time zone (schedule triggers) |
| `schedule_details` | Compact JSON of `recurrence.schedule`, or empty |
| `event_details` | For event triggers: `beginsWith=...;endsWith=...;events=...` |

### 7.5 `summary.md`

A human-readable Markdown report with these sections:

1. **Scan details**: input path, scan timestamp, agent version.
2. **Totals**: pipelines, activities (top-level and total), datasets, linked services, integration runtimes, triggers, data flows.
3. **Activity types**: table of activity type and count, sorted by count descending.
4. **Connection categories**: table of category and number of linked services.
5. **On-prem usage**: number and list of pipelines that use on-prem sources.
6. **Pipelines without triggers**: count, plus how many of these are called by another pipeline and how many are neither triggered nor called (possibly unused).
7. **Pipeline call chains**: top-level pipelines (not called by any other) that call children, with the child names.
8. **Fingerprint overview**: number of distinct fingerprints, the top 10 pattern candidates (fingerprint text and pipeline count), and the percentage of pipelines covered by the top 10.
9. **Config tables**: number of config tables found, counts by role and by `ddl_status`, number of tables with sensitive columns, and whether a metadata request was generated.
10. **Warnings**: total warnings count, with a pointer to `warnings.csv`.

Sections 2 to 9 of `summary.md` must use the shared metrics from Section 7.8, and must also include a **Complexity distribution** section (count of Low, Medium and High pipelines) after Section 6.

### 7.6 `warnings.csv`

| Column | Description |
|---|---|
| `object_type` | pipeline, activity, dataset, linkedService, trigger, integrationRuntime, dataflow, file |
| `object_name` | Name or file path |
| `pipeline_name` | If the warning relates to an activity |
| `message` | Clear description of the issue |

Typical warnings: unparseable file, missing referenced dataset/linked service/IR/pipeline, unresolved (expression-based) reference, dependency on an unknown activity, dependency cycle, unknown activity type, unknown linked service type.

Folder mapping warnings (Section 5), recorded with `object_type` = `file`: missing mapped folder that is needed, folder with ADF object files that is not mapped (with the `folders.json` entry to add), ADF files of an unsupported type, non-ADF JSON files, a file whose ADF type does not match its folder, and duplicate object names.


### 7.7 Client report files

In addition to the CSV inventory, the agent produces two client-ready reports in the output folder:

- `ADF_Discovery_Report.html`: a self-contained, presentation-quality report for reading in a browser, sharing by email, or printing to PDF.
- `ADF_Discovery_Report.xlsx`: a formatted workbook with a summary sheet, charts, and every inventory table, for clients who want to filter and analyse the data themselves.

Both reports are generated from the same data as the CSV files. They must never show numbers that differ from each other, from `summary.md`, or from the CSV files.

### 7.8 Shared metrics and key findings

Compute every figure shown in any report **once**, in `metrics.py`, and pass the same metrics object to the Markdown, HTML and Excel writers. Metrics include at least:

- Totals: pipelines, activities (top-level and total), datasets, linked services, integration runtimes, triggers, data flows.
- Activity type counts, sorted by count descending.
- Connection category counts.
- On-prem: number and percentage of pipelines, list of on-prem linked services with the number of pipelines using each.
- Pipelines without triggers: total, called by others, possibly unused.
- Complexity distribution: count and percentage for Low, Medium, High.
- Fingerprints: number of distinct fingerprints, top 10 coverage percentage, number of fingerprints shared by only one pipeline.
- Triggers: count by type, count by runtime state, schedule frequency distribution.
- Config tables: total, count by role, count by `ddl_status`, tables with sensitive columns, pipelines that depend on a config table.
- Warnings: total and count by `object_type`.

**Key findings** (`findings.py`): generate up to six short, factual sentences from the metrics using fixed rules, in this order. Include a finding only when its condition is met:

| Order | Condition | Example sentence |
|---|---|---|
| 1 | Always | "The factory contains 412 pipelines and 3,870 activities, which reduce to 64 distinct structural patterns." |
| 2 | Always | "The 10 most common patterns cover 71% of pipelines, which indicates strong potential for pattern-based automated conversion." |
| 3 | On-prem pipelines > 0 | "87 pipelines (21%) read from on-premises sources through a self-hosted integration runtime; these require an ingestion approach before conversion." |
| 4 | Possibly unused > 0 | "43 pipelines are neither triggered nor called by other pipelines and may be unused; confirming these could reduce migration scope." |
| 5 | High complexity > 0 | "58 pipelines (14%) are rated High complexity, mainly due to on-prem sources and data flow activities." (name the two most common High reasons) |
| 6 | Stopped or event triggers > 0 | "6 triggers are stopped in ADF and 4 are event-based; both need confirmation of the intended schedule in the target." |
| 7 | Warnings > 0 | "The scan raised 12 warnings, mostly unresolved dataset references; see the Warnings section." |

Keep only the first six findings that qualify. Wording must be neutral and factual. Format numbers with thousands separators and percentages to whole numbers.

### 7.9 HTML report: `ADF_Discovery_Report.html`

**Technical rules**

- One self-contained file: all CSS and JavaScript inline, logo embedded as a base64 data URI, charts drawn as inline SVG. No external requests of any kind, so it works offline and as an email attachment.
- Generated with the standard library only. HTML-escape every value taken from ADF data (`html.escape`).
- Plain ASCII in all generated text; use HTML entities if special characters are ever needed.
- Responsive layout (readable on a laptop and a tablet), using a system font stack.
- Accent colour from `--accent-color`; otherwise a neutral, professional palette (white background, dark grey text, light grey table borders).
- Print-friendly: a `@media print` stylesheet that hides interactive controls, shows all table rows, avoids breaking table rows across pages, and repeats table headers on each page. Printing to PDF from a browser must give a clean document.
- Small inline vanilla JavaScript only for table sorting (click a column header) and a text filter box above large tables. The report must remain fully readable with JavaScript disabled.

**Header** (on every page when printed, as far as browsers allow): report title "ADF Discovery Report", client name, project name, scan date, prepared by, classification label, and the logo if provided.

**Footer**: classification label, "Generated by ADF Discovery Agent v<version>", and the generation timestamp.

**Sections, in order**

1. **Executive summary**
   - KPI cards: Pipelines, Activities, Linked services, Triggers, Distinct patterns, Top 10 pattern coverage (%), On-prem pipelines, Possibly unused pipelines.
   - Key findings from Section 7.8, as a numbered list.
2. **Estate composition**
   - Horizontal bar chart of activity types (top 15; remaining types grouped as "Other types"), with counts shown at the end of each bar.
   - Horizontal bar chart of connection categories.
3. **Complexity assessment**
   - Bar chart of Low / Medium / High counts.
   - Table of the most common complexity reasons with counts.
   - One-paragraph explanation of how the rating works (from Section 7.1.1, in plain language).
4. **Pattern analysis**
   - Explanation of what a structural pattern is (two or three plain-language sentences; no hashing details).
   - Table of the top 20 pattern candidates: rank, fingerprint text, pipeline count, % of pipelines, cumulative %, example pipelines.
   - Bar chart of cumulative coverage for the top 20 patterns.
5. **Source and target connections**
   - Table of all linked services: name, type, category, integration runtime type, on-prem flag, Key Vault flag, pipelines using it. On-prem rows visually highlighted.
6. **On-premises dependencies**
   - Count and percentage of on-prem pipelines, and the list of on-prem linked services with pipeline counts. If none, state that no on-prem dependencies were found.
7. **Scheduling and triggers**
   - Triggers by type and by runtime state (small tables).
   - Table of all triggers: name, type, state, pipelines, frequency, interval, time zone.
   - Stopped and event-based triggers listed separately.
8. **Pipeline structure**
   - Parent/child call chains (top-level parents with their children, as an indented list).
   - List of possibly unused pipelines.
9. **Config tables**
   - One-paragraph plain-language explanation: these are control tables that metadata-driven pipelines read at runtime, and they must be recreated in Snowflake.
   - Table of config tables: database, schema, table, role, access method, pipelines using it, column count, row count, DDL status. Tables with sensitive columns are flagged (column names only, never values).
   - If a metadata request was generated, a note saying which databases still need metadata from the client DBA.
10. **Pipeline inventory**
   - Table of all pipelines: name, folder, activity count, nesting depth, complexity, on-prem flag, pattern rank (rank of its fingerprint in the pattern candidates list), triggers. Sortable and filterable.
   - Note that activity-level detail is available in the Excel report and CSV files.
11. **Scan quality**
    - Warnings by object type, and the first 50 warnings in a table, with a note pointing to the Excel report for the full list. If there are no warnings, say so.
12. **Appendix: methodology and definitions**
    - What was scanned (folders and object counts), connection category definitions (Section 8.3 table), complexity rules (Section 7.1.1), and a short glossary (pipeline, activity, linked service, dataset, integration runtime, trigger, pattern, config table).

**Charts** (`charts_svg.py`)

- Pure SVG generated in Python: horizontal bars, category labels on the left, values on the right, accent colour bars.
- Every chart has a title and an accessible `<title>`/`aria-label` description.
- Sizes scale with the number of bars; long labels are truncated with "..." and shown in full in the SVG `<title>` tooltip.

**Activity-level data is not included** in the HTML report, to keep it readable and small.

### 7.10 Excel report: `ADF_Discovery_Report.xlsx`

Generated with `openpyxl`.

**Sheets, in this order**

| Sheet name | Content |
|---|---|
| `Summary` | Report header block, KPI table, key findings, and summary tables with charts (see below) |
| `Pattern Candidates` | All rows of `pattern_candidates.csv` |
| `Pipelines` | All rows of `pipeline_inventory.csv`, plus `fingerprint_id` and `pattern_rank` columns |
| `Activities` | All rows of `activity_inventory.csv` |
| `Connections` | All rows of `connection_inventory.csv` |
| `Triggers` | All rows of `trigger_inventory.csv` |
| `Fingerprints` | All rows of `pipeline_fingerprints.csv` |
| `Config Tables` | All rows of `config_tables.csv` |
| `Config Table Columns` | All rows of `config_table_columns.csv`; sensitive columns highlighted in light red |
| `Warnings` | All rows of `warnings.csv` |
| `Read Me` | Purpose of each sheet, column definitions for every sheet (from Sections 7 and 8.5), complexity rules, and connection category definitions |

**Summary sheet layout**

- Rows 1 to 6: report title, client name, project name, scan date, prepared by, classification.
- KPI table (metric, value) with the same eight KPIs as the HTML executive summary.
- Key findings, one per row.
- Summary tables, each followed by a native Excel bar chart (`openpyxl.chart.BarChart`) referencing the table's cells: activity types (top 15), connection categories, complexity distribution, top 10 pattern candidates (fingerprint text and pipeline count).
- Place tables and charts so they do not overlap; charts to the right of their tables.

**Formatting rules (all data sheets)**

- Header row: bold, white text on the accent colour, wrapped, vertically centred.
- Freeze panes below the header row (and after the first column on `Activities` and `Pipelines`).
- Auto-filter on the full data range.
- Column widths set from the longest value in the column (header included), between 10 and 60 characters; wrap text in columns that hit the maximum (for example `fingerprint_text`, list columns).
- Write numbers as numbers and booleans as real Excel booleans (not text). Percentages as numbers with a percentage number format.
- List values joined with `; ` for readability.
- Highlight rows where `uses_onprem` or `is_onprem` is true with a light orange fill.
- Colour the `complexity` cell: Low light green, Medium light yellow, High light red.
- Highlight rows where `possibly_unused` is true with a light grey fill.
- Excel cell limit: truncate any value longer than 32,000 characters, append `...[truncated]`, and add a warning.
- Workbook properties: title "ADF Discovery Report", creator from `--prepared-by`, subject from `--project-name`.
- Sheet names must be 31 characters or fewer.


### 7.11 Config (control) tables

Metadata-driven ADF pipelines read control tables at runtime, usually through a Lookup activity: for example a list of tables to load (which drives a ForEach), or a watermark value for incremental loads. These tables live in the source database, not in ADF, and must be recreated in Snowflake for converted pipelines to run.

The Discovery Agent **identifies** these tables from ADF, **collects** their structure (and optionally their data) from the source database, and **records** the source DDL. It does **not** convert DDL to Snowflake; that is done by the Conversion Accelerator.

#### 7.11.1 Identification from ADF

Examine every Lookup activity at any nesting depth.

**Access method:**

| Condition | `access_method` |
|---|---|
| `typeProperties.source.sqlReaderQuery` (or `typeProperties.source.query`) is a plain string | `query` |
| `typeProperties.source.sqlReaderStoredProcedureName` is present | `stored_procedure` |
| Neither is present | `table` (use the Lookup dataset's `typeProperties.schema` + `typeProperties.table`, or legacy `tableName`) |
| The query, procedure name or table is an expression object or contains `@` expressions | `expression` |

**Role:**

| Condition | `role` |
|---|---|
| A ForEach in the same activity list has `typeProperties.items.value` referring to `activity('<this Lookup>').output.value` | `loop_driver` |
| Otherwise, `typeProperties.firstRowOnly` is true or absent (ADF default is true) | `single_value` (typically a watermark or control value) |
| Otherwise | `other` |

**Table names from queries** (`sql_tables.py`):

- If `sqlglot` is installed, parse with `read="tsql"` and collect all table references, excluding CTE names.
- Otherwise use a regex fallback: identifiers after `FROM` and `JOIN`, supporting `table`, `schema.table`, `database.schema.table`, and bracketed or double-quoted forms such as `[etl].[config]`. Ignore subqueries (a `(` after `FROM`/`JOIN`) and names defined in a `WITH` clause.
- Remove brackets and quotes. A table with no schema gets schema `dbo`.
- Compare names case-insensitively; keep the original case for display.
- If nothing can be extracted, record schema and table as `UNRESOLVED` and add a warning.

**Source database:**

- From the Lookup dataset's linked service, read `typeProperties.server` and `typeProperties.database` if present; otherwise parse `typeProperties.connectionString` for `Data Source` / `Server` and `Initial Catalog` / `Database`.
- **Never record or output passwords, user names, keys, SAS tokens or full connection strings.** Only the server name and database name.
- If the connection string is a Key Vault reference, a parameter or an expression, set server and database to `UNRESOLVED`.

**Eligible source types** for metadata collection: `SqlServer`, `AzureSqlDatabase`, `AzureSqlMI`, `AzureSqlDW`. Other types are listed with `ddl_status = UNSUPPORTED_SOURCE_TYPE`.

**Deduplication:** `config_table_id` = lower case `<linked_service_name>|<schema>|<table>`. One row per id, merging all Lookups that read it.

**Procedure-based lookups** (`access_method = stored_procedure`): record one row with schema and table `UNRESOLVED`, the procedure name in `source_procedure`, and `ddl_status = PROC_SOURCE`. The procedure's code is needed to find the underlying tables.

#### 7.11.2 `config_tables.csv`

One row per config table.

| Column | Description |
|---|---|
| `config_table_id` | Id as defined above |
| `linked_service` | Linked service name |
| `linked_service_type` | Linked service type |
| `server` | Server name, or `UNRESOLVED` |
| `database` | Database name, or `UNRESOLVED` |
| `schema` | Schema name |
| `table` | Table name |
| `source_procedure` | For procedure-based lookups |
| `access_methods` | Distinct access methods |
| `roles` | Distinct roles |
| `lookup_activities` | Entries `PipelineName.ActivityName` |
| `pipelines` | Pipelines that read it |
| `pipeline_count` | Number of pipelines |
| `sample_query` | First query found, whitespace collapsed, maximum 1,000 characters |
| `column_count` | From metadata, else empty |
| `row_count` | From metadata, else empty |
| `primary_key` | Primary key columns in order, from metadata |
| `sensitive_columns` | Column names flagged as sensitive (Section 7.11.6) |
| `ddl_status` | `PENDING_METADATA`, `METADATA_LOADED`, `TABLE_NOT_FOUND_IN_METADATA`, `UNSUPPORTED_SOURCE_TYPE`, `PROC_SOURCE`, or `UNRESOLVED` |
| `source_ddl_file` | Path of the reconstructed source DDL file, if any |
| `data_file` | File name of the data export, if provided |

#### 7.11.3 Metadata request (offline mode, default)

The agent cannot read the source database by default. When at least one config table has `ddl_status = PENDING_METADATA`, write a folder `<output>/source_metadata_request/` that the client DBA can run with a read-only login:

- `README.md`: plain instructions for the DBA: which scripts to run against which server and database, the exact output file names to save, the CSV format (UTF-8, comma separated, header row, double-quote quoting), that data export is optional, and to return all files in one folder.
- One metadata script per server and database: `<server>__<database>__metadata.sql`, containing the three queries below, restricted to that database's config tables. Each query is preceded by a comment naming its output file:
  - `<server>__<database>__columns.csv`
  - `<server>__<database>__primary_keys.csv`
  - `<server>__<database>__row_counts.csv`
- One optional data script per server and database: `<server>__<database>__data.sql`, containing `SELECT * FROM [<schema>].[<table>];` for each config table, each preceded by a comment naming its output file `<database>.<schema>.<table>.csv`.

Replace `('<schema>', '<table>'), ...` with the database's config tables, escaping single quotes by doubling them. Server and database names in file names: replace any character outside `[A-Za-z0-9_.-]` with `_`.

Columns query:

```sql
WITH wanted (table_schema, table_name) AS (
  SELECT s, t FROM (VALUES ('etl', 'config'), ('etl', 'watermark')) AS v (s, t)
)
SELECT c.TABLE_SCHEMA, c.TABLE_NAME, c.COLUMN_NAME, c.ORDINAL_POSITION, c.DATA_TYPE,
       c.CHARACTER_MAXIMUM_LENGTH, c.NUMERIC_PRECISION, c.NUMERIC_SCALE, c.DATETIME_PRECISION,
       c.IS_NULLABLE, c.COLUMN_DEFAULT,
       COLUMNPROPERTY(OBJECT_ID(QUOTENAME(c.TABLE_SCHEMA) + '.' + QUOTENAME(c.TABLE_NAME)),
                      c.COLUMN_NAME, 'IsIdentity') AS IS_IDENTITY,
       IDENT_SEED(QUOTENAME(c.TABLE_SCHEMA) + '.' + QUOTENAME(c.TABLE_NAME)) AS IDENT_SEED,
       IDENT_INCR(QUOTENAME(c.TABLE_SCHEMA) + '.' + QUOTENAME(c.TABLE_NAME)) AS IDENT_INCR
FROM INFORMATION_SCHEMA.COLUMNS AS c
JOIN wanted AS w ON c.TABLE_SCHEMA = w.table_schema AND c.TABLE_NAME = w.table_name
ORDER BY c.TABLE_SCHEMA, c.TABLE_NAME, c.ORDINAL_POSITION;
```

Primary keys query:

```sql
WITH wanted (table_schema, table_name) AS (
  SELECT s, t FROM (VALUES ('etl', 'config'), ('etl', 'watermark')) AS v (s, t)
)
SELECT kcu.TABLE_SCHEMA, kcu.TABLE_NAME, kcu.COLUMN_NAME, kcu.ORDINAL_POSITION
FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS AS tc
JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE AS kcu
  ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
 AND tc.TABLE_SCHEMA = kcu.TABLE_SCHEMA
 AND tc.TABLE_NAME = kcu.TABLE_NAME
JOIN wanted AS w ON kcu.TABLE_SCHEMA = w.table_schema AND kcu.TABLE_NAME = w.table_name
WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
ORDER BY kcu.TABLE_SCHEMA, kcu.TABLE_NAME, kcu.ORDINAL_POSITION;
```

Row counts query:

```sql
WITH wanted (table_schema, table_name) AS (
  SELECT s, t FROM (VALUES ('etl', 'config'), ('etl', 'watermark')) AS v (s, t)
)
SELECT s.name AS TABLE_SCHEMA, t.name AS TABLE_NAME, SUM(p.rows) AS ROW_COUNT
FROM sys.tables AS t
JOIN sys.schemas AS s ON t.schema_id = s.schema_id
JOIN sys.partitions AS p ON p.object_id = t.object_id AND p.index_id IN (0, 1)
JOIN wanted AS w ON s.name = w.table_schema AND t.name = w.table_name
GROUP BY s.name, t.name;
```

Note in the README that these queries target SQL Server and Azure SQL; for Azure Synapse dedicated pools the row count query may need adjusting by the DBA.

#### 7.11.4 Loading returned metadata (`--source-metadata <folder>`)

- Read the three metadata CSV files per server and database by their file name prefix.
- Match rows to config tables case-insensitively on server, database, schema and table. Set `ddl_status = METADATA_LOADED` for matched tables; `TABLE_NOT_FOUND_IN_METADATA` with a warning if metadata for that database was provided but the table is missing. Tables whose database files are absent stay `PENDING_METADATA`.
- `CHARACTER_MAXIMUM_LENGTH = -1` means `MAX`.
- Data files named `<database>.<schema>.<table>.csv`: record the file name in `data_file`. Count data rows and compare with `row_count`; add a warning if they differ by more than 10%. **Do not copy data values into any report.**
- Regenerate `source_metadata_request/` only for databases that are still pending.

#### 7.11.5 Live metadata mode (optional)

Only for environments where the client approves direct read-only access.

- `--live-metadata <connections.yaml>` lists, per server and database, an ODBC connection definition. Secrets are never stored in the file; they come from environment variables or Azure AD authentication:

```yaml
connections:
  - server: sql-prod-01.database.windows.net
    database: etl_control
    driver: "ODBC Driver 18 for SQL Server"
    authentication: ActiveDirectoryInteractive   # or SqlPassword
    username_env: SRC_SQL_USER                   # only for SqlPassword
    password_env: SRC_SQL_PASSWORD               # only for SqlPassword
```

- Run exactly the three queries from Section 7.11.3 (and the data queries only with `--export-config-data`), with a 60-second query timeout.
- Write the results as the same CSV files into `<output>/source_metadata/`, then load them exactly as in Section 7.11.4. Offline and live modes must produce identical outputs from identical data.
- Never log connection strings, user names or passwords. Run only `SELECT` statements.
- Requires `pyodbc` and an installed ODBC driver; if missing, stop with a clear message.

#### 7.11.6 `config_table_columns.csv`

One row per column of every config table with loaded metadata.

| Column | Description |
|---|---|
| `config_table_id` | Config table id |
| `schema` | Schema |
| `table` | Table |
| `column_name` | Column name |
| `ordinal_position` | Position |
| `data_type` | Source data type |
| `max_length` | Character length, `MAX`, or empty |
| `numeric_precision` | Precision |
| `numeric_scale` | Scale |
| `datetime_precision` | Datetime precision |
| `is_nullable` | `true` / `false` |
| `default_value` | Source default expression as returned |
| `is_identity` | `true` / `false` |
| `identity_seed` | Seed, if identity |
| `identity_increment` | Increment, if identity |
| `is_primary_key` | `true` / `false` |
| `primary_key_ordinal` | Position in the primary key |
| `is_sensitive` | `true` if the column name suggests secrets |

**Sensitive columns:** a column is sensitive when its name matches, case-insensitively, `password|pwd|secret|token|apikey|api_key|connectionstring|connection_string|accountkey|account_key|sas`. Add a warning per sensitive column. Report column names only, never values.

#### 7.11.7 Reconstructed source DDL

For each table with `ddl_status = METADATA_LOADED`, write `<output>/source_ddl/<server>__<database>/<schema>.<table>.sql` containing a T-SQL `CREATE TABLE` rebuilt from metadata:

- Header comment: `-- RECONSTRUCTED FROM SOURCE METADATA BY ADF Discovery Agent. FOR REFERENCE ONLY.`
- Data types with lengths, precision and scale (`MAX` where length is -1), `IDENTITY(seed, increment)`, `NULL` / `NOT NULL`, `DEFAULT <expression>` as returned, and a `PRIMARY KEY` constraint.
- Bracket-quote all identifiers.

This file is the record of the source structure. The Conversion Accelerator uses `config_table_columns.csv` (not this file) to generate Snowflake DDL.

---

## 8. Fingerprint generation

### 8.1 Concept

A fingerprint describes a pipeline's **shape** with all names and values removed. Pipelines that do the same kind of work in the same order receive the same fingerprint, even if their names, tables, paths, procedures and parameter values differ.

### 8.2 Short labels for activity types

Store this mapping in `config/labels.json`. Any activity type not in the mapping gets the label `Other(<type>)` and a warning.

| ADF `type` | Short label |
|---|---|
| Copy | `Copy(<source>-><sink>)` |
| Lookup | `Lookup(<source>)` |
| GetMetadata | `GetMeta(<source>)` |
| Delete | `Delete(<source>)` |
| Validation | `Validate` |
| ForEach | `ForEach[...]` (parallel) or `ForEachSeq[...]` (when `isSequential` is true) |
| IfCondition | `If[T: ... \| F: ...]` |
| Switch | `Switch[... \|\| default: ...]` |
| Until | `Until[...]` |
| Wait | `Wait` |
| SetVariable | `SetVar` |
| AppendVariable | `AppendVar` |
| Filter | `Filter` |
| ExecutePipeline | `ExecPipe` |
| Fail | `Fail` |
| SqlServerStoredProcedure | `StoredProc` |
| Script | `Script` |
| ExecuteDataFlow | `DataFlow` |
| ExecuteWranglingDataflow | `PowerQuery` |
| ExecuteSSISPackage | `SSIS` |
| DataLakeAnalyticsU-SQL | `USQL` |
| AzureDataExplorerCommand | `ADXCommand` |
| WebActivity | `Web` |
| WebHook | `WebHook` |
| AzureFunctionActivity | `Function` |
| DatabricksNotebook | `DBXNotebook` |
| DatabricksSparkJar | `DBXJar` |
| DatabricksSparkPython | `DBXPython` |
| SynapseNotebook | `SynapseNotebook` |
| SparkJob | `SynapseSpark` |
| HDInsightHive | `HDI(Hive)` |
| HDInsightPig | `HDI(Pig)` |
| HDInsightMapReduce | `HDI(MapReduce)` |
| HDInsightSpark | `HDI(Spark)` |
| HDInsightStreaming | `HDI(Streaming)` |
| Custom | `Custom` |
| AzureMLExecutePipeline | `AzureML` |
| AzureMLBatchExecution | `AzureML` |

### 8.3 Connection categories

Store this mapping in `config/categories.json`. The category is based on the **linked service type** behind the dataset (or the directly referenced linked service).

| Category | Linked service types |
|---|---|
| `file` | AzureBlobStorage, AzureBlobFS, AzureDataLakeStore, AzureFileStorage, AmazonS3, GoogleCloudStorage, FileServer, Sftp, FtpServer, Hdfs |
| `db` | SqlServer, AzureSqlDatabase, AzureSqlMI, Oracle, MySql, AzureMySql, PostgreSql, AzurePostgreSql, Db2, SapHana, Sybase |
| `dw` | AzureSqlDW, Snowflake, SnowflakeV2, AmazonRedshift, GoogleBigQuery, Teradata, Netezza |
| `api` | RestService, HttpServer, OData |
| `nosql` | CosmosDb, CosmosDbMongoDbApi, MongoDbV2, AzureTableStorage, Cassandra |
| `saas` | Salesforce, SalesforceV2, Dynamics, DynamicsCrm, SapTable, SapOpenHub, ServiceNow, SharePointOnlineList |

Rules:

- Linked service type not in the mapping -> `other`, plus a warning naming the type.
- Reference that cannot be resolved (missing dataset or linked service, or expression-based) -> `unknown`.
- If the linked service uses a `SelfHosted` integration runtime, append `-onprem` (for example `db-onprem`).
- If a Copy has multiple inputs or outputs, join the distinct categories, sorted, with `/` (for example `db/file`).

### 8.4 Algorithm

Apply these steps to each pipeline's top-level activity list. Apply the same steps recursively to every inner activity list of every container.

**Step 1 - Collect.** Take the activities in the list, with their type, dependencies (with conditions), references, and inner activity lists.

**Step 2 - Label.** Convert each activity into its short label (Section 8.2), filling in categories (Section 8.3). Then add a dependency prefix if any of the activity's dependencies use a condition other than `Succeeded`:

- Map `Failed` -> `onFail`, `Completed` -> `onDone`, `Skipped` -> `onSkip`.
- Collect the distinct mapped values across all its dependencies, sort them, join with `,`, and wrap in brackets.
- Examples: `(onFail)Web`, `(onDone)StoredProc`, `(onFail,onSkip)Web`.
- No prefix if all conditions are `Succeeded` or the activity has no dependencies.

**Step 3 - Assign levels.**

- An activity with no dependencies is level 0.
- Otherwise, its level is 1 + the highest level among the activities it depends on.
- Dependencies pointing to an activity not in the same list are ignored, with a warning.
- If a cycle is detected, place all activities in the cycle at the next free level, add a warning, and continue.

**Step 4 - Fill in containers.** Build the inner fingerprint text for each container by running Steps 1-5 on its inner list(s), then format:

| Container | Format | Notes |
|---|---|---|
| ForEach | `ForEach[<inner>]` / `ForEachSeq[<inner>]` | |
| Until | `Until[<inner>]` | |
| IfCondition | `If[T: <true inner> \| F: <false inner>]` | Empty branch left empty, e.g. `If[T: StoredProc \| F: ]` |
| Switch | `Switch[<case1> \| <case2> \| ... \|\| default: <default inner>]` | Case values are dropped; case inner texts are sorted alphabetically; empty default left empty |

Nested containers follow the same rule, e.g. `ForEach[If[T: Copy(file->db) | F: ]]`.

**Step 5 - Join.**

- Within a level, sort labels alphabetically (Python default string sort) and join with ` + `.
- Join levels in ascending order with ` > `.
- A pipeline (or branch) with no activities produces an empty string; at pipeline level, use `EMPTY`.
- Fingerprint text must contain plain ASCII characters only. Use `->` between source and sink categories (for example `Copy(file->db)`); never use Unicode arrows or other special symbols.

**Step 6 - Fingerprint ID.** `fingerprint_id` = first 10 hexadecimal characters of the MD5 hash of the UTF-8 fingerprint text.

**Step 7 - Group.** Group all pipelines by `fingerprint_id` to produce the pattern candidates output.

### 8.5 Fingerprint outputs

#### `pipeline_fingerprints.csv`

One row per pipeline.

| Column | Description |
|---|---|
| `pipeline_name` | Pipeline name |
| `fingerprint_id` | 10-character ID |
| `fingerprint_text` | Full fingerprint text |
| `activity_count` | Total activities including nested |
| `max_nesting_depth` | As in pipeline inventory |

#### `pattern_candidates.csv`

One row per distinct fingerprint, sorted by `pipeline_count` descending, then `fingerprint_text` ascending.

| Column | Description |
|---|---|
| `rank` | 1, 2, 3, ... |
| `fingerprint_id` | ID |
| `fingerprint_text` | Text |
| `pipeline_count` | Number of pipelines sharing it |
| `percent_of_pipelines` | Rounded to one decimal place |
| `cumulative_percent` | Running total of `percent_of_pipelines` |
| `example_pipelines` | Up to 5 pipeline names, sorted alphabetically |
| `uses_onprem_count` | How many of these pipelines use on-prem sources |

---

## 9. Worked example (must be a test case)

Input pipeline `PL_Load_Sales`:

| Activity | Type | Depends on | Details |
|---|---|---|---|
| GetTableList | Lookup | - | Dataset on AzureSqlDatabase linked service |
| LoopTables | ForEach | GetTableList (Succeeded) | `isSequential: false`; inner activity CopyToStaging |
| CopyToStaging | Copy (inner) | - | Input dataset on AzureBlobStorage, output dataset on AzureSqlDatabase |
| MergeSales | SqlServerStoredProcedure | LoopTables (Succeeded) | |
| LogSuccess | SqlServerStoredProcedure | MergeSales (Succeeded) | |
| SendAlert | WebActivity | MergeSales (Failed) | |

Expected levels: GetTableList 0, LoopTables 1, MergeSales 2, LogSuccess 3, SendAlert 3.

Expected fingerprint text:

```
Lookup(db) > ForEach[Copy(file->db)] > StoredProc > (onFail)Web + StoredProc
```

A second pipeline `PL_Load_HR` with different activity names, an AzureBlobFS (ADLS Gen2) source instead of AzureBlobStorage, and different procedure names must produce the **same** fingerprint text and ID.

---

## 10. Tests

Create small hand-made JSON fixtures under `tests/fixtures/` in the Git folder layout. Tests must cover:

**Loader and parsing**
- All object types load; missing folders do not cause errors.
- An invalid JSON file produces a warning and does not stop the scan.
- Nested activities are found at multiple depths for ForEach, Until, IfCondition (both branches) and Switch (cases and default).

**Resolver**
- Copy activity resolves source and sink through dataset -> linked service -> integration runtime.
- A linked service without `connectVia` resolves to `AutoResolveIntegrationRuntime` (`Managed`).
- A linked service on a `SelfHosted` IR is marked on-prem and its category gets `-onprem`.
- Missing references produce warnings and the `unknown` category.

**Inventory**
- Row counts in each CSV match the fixture contents.
- A deactivated activity is recorded with `state = Inactive` and its `on_inactive_mark_as` (default `Succeeded`); active activities have `state = Active` and an empty `on_inactive_mark_as`.
- `source_category` is filled for Copy, Lookup, GetMetadata, Delete and Validation from their datasets, and for SqlServerStoredProcedure and Script from their linked service; `sink_category` only for Copy.
- `called_by_pipelines` and `triggers` are populated correctly.

**Fingerprint invariance (must pass)**
- Renaming every activity in a pipeline does not change its fingerprint.
- Changing table names, procedure names and parameter values does not change it.
- Reordering activities in the JSON file does not change it.
- Reordering Switch cases does not change it.

**Fingerprint sensitivity (must pass)**
- Adding an activity changes it.
- Changing a Copy sink from a `db` type to a `file` type changes it.
- Changing a dependency condition from `Succeeded` to `Failed` changes it.
- Changing ForEach `isSequential` from false to true changes it.

**Reports**
- The HTML file contains no `http://` or `https://` references to external resources (scripts, stylesheets, images, fonts).
- The HTML file is valid enough to parse with Python's `html.parser` without errors, and all ADF-derived values are escaped (test with a pipeline name containing `<script>`).
- The Excel workbook opens with `openpyxl`, contains all sheets in Section 7.10 in order, and each data sheet's row count equals its CSV file's row count.
- KPI values in `summary.md`, the HTML report and the Excel `Summary` sheet are identical (read them back and compare).
- Complexity rating: one fixture pipeline for each of Low, Medium and High, with expected reasons.
- `--formats csv` produces only the CSV files; the default produces all reports.

**Config tables**
- A Lookup feeding a ForEach is classified `loop_driver`; a Lookup with `firstRowOnly` true is `single_value`.
- Table extraction from queries handles `table`, `schema.table`, `db.schema.table`, bracketed names, joins, subqueries and CTEs, both with and without `sqlglot` installed.
- Server and database are parsed from both `server`/`database` properties and connection strings; no password, user name or connection string appears in any output file (search all outputs for a fixture password value).
- Metadata request scripts contain only the expected tables, with single quotes escaped.
- Loading fixture metadata files sets `ddl_status` correctly, fills `config_table_columns.csv`, flags sensitive columns, and produces the reconstructed DDL file.
- Data values from data files never appear in any report.

**Folder mapping** (Section 5)
- The default mapping loads the fixture repository with no folder warnings.
- A renamed pipeline folder produces a "No pipeline folder found" warning and an unmapped-folder warning naming the `folders.json` entry to add; after mapping it in `folders.json`, all pipelines load.
- JSON files in subfolders of a mapped folder are loaded.
- Folder names match case-insensitively, and one object type can be read from several folders.
- A file whose ADF type does not match its folder, and a duplicate object name, are skipped with warnings.
- Non-ADF JSON files and unsupported ADF object types are reported; ignored folders are not; adding a file to `ignore` silences its warning.
- A missing folder warns only when objects reference that type (a missing `trigger` folder does not warn).
- A `folders.json` with an unknown key stops the run.
- `run_scan` honours `--folders`, and an output folder inside the repository is not reported as unmapped on a second run.

**Worked example**
- Section 9 produces exactly the expected fingerprint text, and both pipelines share one ID.

---

## 11. Out of scope

Do not implement any of the following:

- Connecting to live Azure APIs (input is files only).
- ARM template (single-file export) input. Design the loader so this can be added later as a second input mode.
- Parsing or translating ADF expressions.
- Parsing SQL beyond extracting table names from Lookup queries (Section 7.11.1).
- Converting config table DDL or data to Snowflake (done by the Conversion Accelerator).
- Metadata collection for source types other than SQL Server, Azure SQL and Azure Synapse.
- Similarity-based (near-match) clustering.
- Any conversion to Snowflake or Airflow.

---

## 12. Acceptance criteria

The generated code is complete when:

1. `python -m adf_discovery_agent scan --input <repo> --output <dir>` runs end to end on the sandbox repository without crashing.
2. All twelve output files are produced with default options: `pipeline_inventory.csv`, `activity_inventory.csv`, `connection_inventory.csv`, `trigger_inventory.csv`, `summary.md`, `warnings.csv`, `pipeline_fingerprints.csv`, `pattern_candidates.csv`, `ADF_Discovery_Report.html`, `ADF_Discovery_Report.xlsx`, `config_tables.csv`, `config_table_columns.csv` (header only if no metadata is loaded). When config tables are pending metadata, `source_metadata_request/` is also produced; when metadata is loaded, `source_ddl/` is produced.
3. The number of rows in `pipeline_inventory.csv` equals the number of valid pipeline files.
4. Nested activities appear in `activity_inventory.csv` with correct `parent_activity`, `branch` and `nesting_depth`.
5. All tests in Section 10 pass.
6. Label, category, complexity and folder mapping settings can be changed through the JSON config files (`labels.json`, `categories.json`, `complexity.json`, `folders.json`) without code changes.
7. The HTML report opens offline in a browser, prints cleanly to PDF, and the Excel report opens in Excel with formatting, filters and charts as described in Sections 7.9 and 7.10.
8. No secrets (passwords, user names, keys, connection strings) or config table data values appear in any output file.
9. No JSON file under the input folder is skipped without a warning, unless it is in an ignored location (Section 5.3).
10. Every Python file meets the code documentation standard in Section 2.
