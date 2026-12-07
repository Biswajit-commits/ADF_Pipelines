# ADF Discovery Agent

The **ADF Discovery Agent** reads Azure Data Factory (ADF) objects exported to a Git repository and produces an inventory of the estate, a structural fingerprint for every pipeline, pattern candidates, config (control) table discovery, and client-ready reports (Markdown, HTML and Excel).

The agent only **discovers and reports**. It never converts, modifies or deploys anything. Its CSV outputs are a contract for the later Conversion Accelerator (ADF -> Snowflake stored procedures + Airflow).

The full design specification is in [`ADF_Discovery_Agent_Spec_v2.md`](ADF_Discovery_Agent_Spec_v2.md).

This repository also contains a sample ADF estate (the `pipeline/`, `dataset/`, `linkedService/`, ... folders) that the agent is run against. See [About the sample ADF repository](#about-the-sample-adf-repository) at the end.

---

## Contents

1. [Quick start](#quick-start)
2. [How to run the application](#how-to-run-the-application)
3. [ADF Discovery Agent: End-to-End Execution Flow](#adf-discovery-agent-end-to-end-execution-flow)
4. [Execution flow diagram](#execution-flow-diagram)
5. [Component orchestration](#component-orchestration)
6. [Configuration, logging and error handling](#configuration-logging-and-error-handling)
7. [Folder structure](#folder-structure)
8. [Outputs](#outputs)
9. [Troubleshooting](#troubleshooting)
10. [About the sample ADF repository](#about-the-sample-adf-repository)

---

## Quick start

From the repository root (the folder that contains `adf_discovery_agent/`):

```bash
pip install -r adf_discovery_agent/requirements.txt
python -m adf_discovery_agent scan --input . --output adf_discovery_output
```

Or open `run_discovery.py` in the Snowflake Workspace, adjust the settings block at the top, and click **Run**.

---

## How to run the application

### Prerequisites

- **Python 3.10 or later.**
- An ADF Git repository on disk. By default the agent expects ADF's standard Git layout, with one folder per object type (`pipeline/`, `dataset/`, `linkedService/`, `trigger/`, `dataflow/`, `integrationRuntime/`). Other layouts are supported through `config/folders.json` (see [Configuration](#configuration-files)).

### Python dependencies

Listed in `adf_discovery_agent/requirements.txt`:

| Package | Required? | Used for |
|---|---|---|
| `openpyxl` | Required for the Excel report | `report_excel.py` writes `ADF_Discovery_Report.xlsx`. It is imported only when the `xlsx` format is requested, so all other outputs work without it. |
| `pytest` | For tests only | Running the test suite in `tests/`. |
| `sqlglot` | Optional | More accurate table name extraction from Lookup SQL queries (`sql_tables.py`). A regex fallback is used when it is not installed. |
| `pyodbc` | Optional | Only for `--live-metadata` (`source_metadata.run_live_metadata()`). Also needs an installed ODBC driver. |

Everything else uses the Python standard library.

### Environment variables

The agent does **not** require any environment variables.

The only place environment variables are read is the optional live metadata mode: each connection in the `connections.yaml` file can name two environment variables (`username_env` and `password_env`) that hold the SQL login when `authentication: SqlPassword` is used. The variable names are chosen by you in that file; credentials are never stored in the file or written to any output.

### Commands

There are two supported ways to start the agent. Both end up calling the same function, `adf_discovery_agent/__main__.py: main()`.

**1. Command line (package mode)**

```bash
python -m adf_discovery_agent scan --input <path-to-adf-repo-root> --output <output-folder>
```

Example for this repository:

```bash
python -m adf_discovery_agent scan --input . --output adf_discovery_output --client-name "LuluLemon"
```

**2. Click-to-run wrapper**

```bash
python run_discovery.py
```

or open `run_discovery.py` in the Workspace and click **Run**. Edit the settings block at the top of the file (`INPUT_FOLDER`, `OUTPUT_FOLDER`, `CLIENT_NAME`, `PROJECT_NAME`, `PREPARED_BY`, `CLASSIFICATION`, `SOURCE_METADATA`, `FOLDERS_CONFIG`, `FORMATS`).

> Running `python adf_discovery_agent/__main__.py` directly does **not** work. The package uses relative imports, so it must be started with `python -m adf_discovery_agent` or through `run_discovery.py`.

### Command-line options

All options belong to the `scan` sub-command (defined in `__main__.main()`):

| Option | Default | Purpose |
|---|---|---|
| `--input <path>` | required | ADF repository root. |
| `--output <path>` | required | Output folder (created if missing). |
| `--labels <path>` | `config/labels.json` | Override activity type labels. |
| `--categories <path>` | `config/categories.json` | Override connection categories. |
| `--folders <path>` | `config/folders.json` | Override the object type -> folder mapping. |
| `--log-level` | `INFO` | `DEBUG`, `INFO` or `WARNING`. |
| `--formats <list>` | `csv,md,html,xlsx` | Reports to produce. CSV files are always produced. |
| `--client-name`, `--project-name`, `--prepared-by`, `--classification` | empty, `ADF Migration Discovery`, empty, `Confidential` | Report header and footer text. |
| `--logo <path>` | none | PNG or SVG logo embedded in the HTML report. |
| `--accent-color <hex>` | `#1F4E79` | Report accent colour. |
| `--source-metadata <folder>` | none | Load config table metadata files returned by the client DBA. |
| `--live-metadata <connections.yaml>` | none | Read config table metadata directly from source databases (client approval needed). |
| `--export-config-data` | off | With `--live-metadata` only: also export config table data. |

### Running the tests

```bash
python -m pytest tests
```

The test fixtures are generated by `tests/fixtures/make_fixtures.py` (run `python tests/fixtures/make_fixtures.py` after changing it).

---

## ADF Discovery Agent: End-to-End Execution Flow

This section traces the real function calls, in the order they run. File paths are relative to the repository root.

### Imports versus execution

Before the steps, it helps to separate three things:

- **Module imports.** When `adf_discovery_agent/__main__.py` starts, Python imports `__init__.py` (which only defines `__version__`) and the modules `config_tables`, `fingerprint`, `inventory`, `loader`, `metrics`, `report`, `report_html`, `resolver`, `source_metadata` and `warnings_log`. Importing only defines constants, classes and functions; no scanning happens yet. `sql_tables.py` is imported by `config_tables.py`, and at import time it checks whether `sqlglot` is installed (`HAVE_SQLGLOT`).
- **Lazy imports.** `report_excel.py` (and therefore `openpyxl`) is imported **inside** `run_scan()`, and only when the `xlsx` format is requested. `pyodbc` is imported inside `run_live_metadata()`, only in live mode.
- **Execution.** Work starts when `main()` is called. Everything below happens inside that call, in a single process and a single thread.

### Step-by-step sequence

#### Phase A: Start-up

**Step 1. Entry point**

| | |
|---|---|
| File | `adf_discovery_agent/__main__.py` (package mode) or `run_discovery.py` (wrapper) |
| Function | module-level code: `if __name__ == "__main__": sys.exit(main())`, or the wrapper's top-level script |
| Called by | Python, via `python -m adf_discovery_agent ...` or `python run_discovery.py` / Workspace **Run** |
| Inputs | Command-line arguments, or the wrapper's settings block |
| Processing | The wrapper finds the repository root, adds it to `sys.path`, changes into it, checks that `openpyxl` is available (tries `pip install`, otherwise drops `xlsx` from the formats), and builds an argument list. |
| Next | `main()` |
| Output | None (control passes to `main()`) |

**Step 2. Parse arguments and validate options**

| | |
|---|---|
| File | `adf_discovery_agent/__main__.py` |
| Function | `main(argv)` |
| Called by | Step 1 (`sys.exit(main())`, or `main(args)` in `run_discovery.py`) |
| Inputs | `argv` (None means `sys.argv`) |
| Processing | Builds the `argparse` parser with the `scan` sub-command; configures logging with `logging.basicConfig()` at `--log-level`; validates `--formats` and that `--export-config-data` is used with `--live-metadata` (on error, `parser.error()` stops the program); builds a `ReportOptions` object (`report.py`); always adds `csv` to the formats. |
| Next | `run_scan()` |
| Output | After `run_scan()` returns: prints the console summary and calls `print_coverage()`; returns `0`. |

**Step 3. Start the scan and load configuration**

| | |
|---|---|
| File | `adf_discovery_agent/__main__.py` |
| Function | `run_scan(...)` |
| Called by | `main()` (also called directly by the tests) |
| Inputs | Input and output paths, config overrides, formats, `ReportOptions`, metadata options, `folders_path` |
| Processing | Creates the output folder; loads `labels.json`, `categories.json` and `complexity.json` with `_load_json()`; creates the shared `WarningsLog()` (`warnings_log.py`); loads the folder mapping with `loader.load_folders_config(folders_path)` (stops with `SystemExit` if `folders.json` is invalid). |
| Next | Step 4 |
| Output | Configuration dicts and an empty `WarningsLog` |

#### Phase B: Load the ADF repository

**Step 4. Load all objects**

| | |
|---|---|
| File | `adf_discovery_agent/loader.py` |
| Function | `load_repo(root, warnings, folders, exclude=[output folder])` |
| Called by | `run_scan()` |
| Inputs | Repository root, warnings log, folder mapping |
| Processing | For each object type, in this order: pipeline, dataset, linkedService, integrationRuntime, trigger, dataflow. It calls the nested helper `read(t)`, which calls `_read_type()`. `_read_type()` uses `_find_dir()` (exact, then case-insensitive folder match) and `_json_files()` (all `.json` files, including subfolders), parses each file, and skips with a warning: unparseable JSON, files without `name`/`properties`, files whose ADF `type` marker (`adf_kind()`) does not match the folder, and duplicate names. |
| Next | Per-type parsing (Step 5), then coverage checks (Step 6) |
| Output | A `Repo` object (`models.py`) |

**Step 5. Parse each object type**

| | |
|---|---|
| File | `adf_discovery_agent/loader.py` |
| Functions | Pipelines: `parse_activities()` -> `_parse_activity()` (recursive). Datasets and linked services: `ref_name()` for references, `_uses_key_vault()` for Key Vault detection. Triggers: `_parse_trigger()`. Integration runtimes and data flows: parsed inline in `load_repo()`. |
| Called by | `load_repo()` |
| Inputs | Parsed JSON dicts |
| Processing | `_parse_activity()` reads dependencies, policy and inactive state, and recurses into container branches (ForEach/Until `loop`, IfCondition `ifTrue`/`ifFalse`, Switch `case:<value>`/`default`), recording parent, branch and nesting depth. Expression-based references become `UNRESOLVED` with a warning. A pipeline that fails to parse is recorded as a warning and skipped. |
| Next | Step 6 |
| Output | `Pipeline`, `Activity`, `Dataset`, `LinkedService`, `IntegrationRuntime`, `Trigger` and `DataFlow` objects stored in the `Repo` |

**Step 6. Folder coverage checks**

| | |
|---|---|
| File | `adf_discovery_agent/loader.py` |
| Functions | `_missing_folder_warnings()`, then `_scan_unmapped()` |
| Called by | `load_repo()` (last two calls before it returns) |
| Inputs | The loaded `Repo`, the folder mapping, the folders already read, excluded paths (output folder and the agent package folder) |
| Processing | Warns if the pipeline folder is missing, or if another type's folder is missing while loaded objects reference it. Then walks the rest of the repository and records one warning per folder for JSON files that were not loaded (unmapped ADF files with the `folders.json` entry to add, unsupported ADF types, non-ADF JSON). |
| Next | Back to `run_scan()`, Step 7 |
| Output | Warnings, and `repo.coverage` (used later by `print_coverage()`) |

#### Phase C: Resolve and analyse

**Step 7. Resolve references and categories**

| | |
|---|---|
| File | `adf_discovery_agent/resolver.py` |
| Functions | `Resolver(repo, categories, warnings)`, then `Resolver.resolve_all()` -> `resolve_activity()` for every activity (via `loader.iter_activities()`) |
| Called by | `run_scan()` |
| Inputs | `Repo`, connection categories, warnings log |
| Processing | `resolve_activity()` follows activity -> dataset -> linked service -> integration runtime using `_refs()`, `dataset_ls()`, `dataset_category()`, `ls_category()`, `ls_is_onprem()` and `ir_type()`. It fills source/sink datasets and categories (for example `db`, `file-onprem`), linked services, `uses_onprem`, child pipeline and data flow names. Missing references produce warnings and the category `unknown`. |
| Next | Step 8 |
| Output | No return value; the `Activity` objects are updated in place |

**Step 8. Assign dependency levels**

| | |
|---|---|
| File | `adf_discovery_agent/fingerprint.py` |
| Function | `assign_levels(activities, warnings, pipeline_name)` (called once per pipeline; recurses into inner lists) |
| Called by | `run_scan()` |
| Inputs | A pipeline's top-level activity list |
| Processing | Computes each activity's level within its own list (0 for no dependencies, otherwise 1 + highest level it depends on). Unknown dependencies are ignored with a warning; cycles are detected by `_cycle_members()`, placed at the next free level and reported. |
| Next | Step 9 |
| Output | `Activity.level` set in place |

**Step 9. Build the inventories and complexity ratings**

| | |
|---|---|
| File | `adf_discovery_agent/inventory.py` |
| Function | `build_inventory(repo, resolver, labels, complexity, warnings)` |
| Called by | `run_scan()` |
| Inputs | Resolved `Repo`, `Resolver`, labels, complexity settings |
| Processing | Builds the call graph and trigger map (warning on missing child or triggered pipelines); then one pipeline row each (with `rate_complexity()`), one activity row per activity including nested ones (`_activity_row()`, which uses `fingerprint.short_label()` and `fingerprint.dependency_prefix()`), one connection row per linked service (using `Resolver.ir_type()` and `ls_category()`), and one trigger row per trigger. Uses `fingerprint.max_nesting_depth()`. |
| Next | Step 10 |
| Output | `data` dict with keys `pipelines`, `activities`, `connections`, `triggers` |

**Step 10. Build fingerprints and pattern candidates**

| | |
|---|---|
| File | `adf_discovery_agent/fingerprint.py` |
| Function | `build_fingerprints(pipelines, labels, onprem)` |
| Called by | `run_scan()` |
| Inputs | All pipelines, labels, and a pipeline -> `uses_onprem` map taken from the pipeline rows |
| Processing | For each pipeline, `pipeline_fingerprint()` -> `list_fingerprint()` -> `activity_body()` (recursive for containers) builds the name-free structure text, for example `Lookup(db) > ForEach[Copy(file->db)] > StoredProc`, and its 10-character MD5 ID. Pipelines with the same ID are grouped, ranked and given percentages. |
| Next | Step 11 |
| Output | `data["fingerprints"]` and `data["patterns"]` |

#### Phase D: Config tables and source metadata

**Step 11. Identify config tables**

| | |
|---|---|
| File | `adf_discovery_agent/config_tables.py` |
| Function | `identify_config_tables(repo, warnings)` |
| Called by | `run_scan()` |
| Inputs | `Repo` |
| Processing | Walks every activity list (`loader.iter_activity_lists()`) and, for each Lookup, calls `_lookup_refs()`: decides the role (`_loop_driver()` or `firstRowOnly`), the access method (query, stored procedure, table or expression), the tables read (`sql_tables.extract_tables()` for queries; sqlglot or regex), and the server and database (`server_and_database()`, never credentials). `_merge()` deduplicates rows by `config_table_id` and sets the status with `initial_status()`; `finalize_rows()` turns sets into sorted lists. |
| Next | Step 12 (conditional) or Step 13 |
| Output | Config table rows (`ddl_status` such as `PENDING_METADATA`, `UNSUPPORTED_SOURCE_TYPE`, `PROC_SOURCE`, `UNRESOLVED`) |

**Step 12. Load metadata (conditional)**

| | |
|---|---|
| File | `adf_discovery_agent/source_metadata.py` |
| Functions | Only if `--live-metadata` is given: `run_live_metadata()` (uses `parse_connections_yaml()`, `pending_groups()`, `metadata_queries()`, `data_query()` and `_export()`). Then, only if `--source-metadata` or `--live-metadata` is given: `load_metadata()` followed by `write_source_ddl()`. |
| Called by | `run_scan()` |
| Inputs | Config table rows; the metadata folder (returned by the DBA, or `<output>/source_metadata/` written by live mode) |
| Processing | Live mode runs read-only SELECTs with a 60-second timeout and writes CSV files (`SystemExit` if `pyodbc` is missing). `load_metadata()` matches columns, primary keys and row counts to config tables, flags sensitive column names, counts rows in optional data files without keeping values, and updates `ddl_status`. `write_source_ddl()` writes reference `CREATE TABLE` scripts. |
| Next | Step 13 |
| Output | `config_table_columns` rows; updated config table rows; `source_ddl/` files |

**Step 13. Write the metadata request**

| | |
|---|---|
| File | `adf_discovery_agent/source_metadata.py` |
| Function | `write_metadata_request(out, cfg_rows)` |
| Called by | `run_scan()` (always called, after Step 12) |
| Inputs | Config table rows |
| Processing | For every server and database that still has `PENDING_METADATA` tables, writes a metadata script, an optional data script and a README for the DBA. Does nothing when nothing is pending. |
| Next | Step 14 |
| Output | `source_metadata_request/` folder (or nothing); returns `True` or `False` |

#### Phase E: Metrics and outputs

**Step 14. Final warnings check and shared metrics**

| | |
|---|---|
| Files | `adf_discovery_agent/report_excel.py`, `adf_discovery_agent/metrics.py` |
| Functions | Only if `xlsx` is requested: `report_excel.check_long_values()`. Then always: `metrics.compute_metrics(data, counts, scan, request_generated)` |
| Called by | `run_scan()` |
| Inputs | All output rows, object counts, scan details (input path, timestamp, version) |
| Processing | `check_long_values()` adds warnings for cell values Excel would truncate. Then `data["warnings"]` is set from the warnings log, and `compute_metrics()` computes every figure shown in any report once (totals, KPIs, complexity, patterns, triggers, config tables, warnings). Because all warnings exist before this point, every report shows the same counts. |
| Next | Step 15 |
| Output | A `Metrics` object |

**Step 15. Write CSV files and reports**

| | |
|---|---|
| Files | `adf_discovery_agent/report.py`, `report_html.py`, `report_excel.py` |
| Functions | Always: `report.write_all_csv()` (-> `write_csv()` -> `cell_text()`). If `md`: `report.write_summary_md()`. If `html`: `report_html.write_html_report()` (uses `_table()`, `_logo()`, `charts_svg.bar_chart()` and `findings.key_findings()`). If `xlsx`: `report_excel.write_excel_report()` (uses `_summary_table()`, `_data_sheet()`, `_header()`, `_widths()`, `_excel_value()` and `findings.key_findings()`). |
| Called by | `run_scan()` |
| Inputs | `data` rows, `Metrics`, `ReportOptions`, categories |
| Processing | Writes the nine CSV files (UTF-8 with BOM), then the requested reports. All reports read their figures from the same `Metrics` object. |
| Next | `run_scan()` returns to `main()` |
| Output | Files in the output folder; `run_scan()` returns `{"data", "metrics", "warnings", "repo"}` |

**Step 16. Console summary**

| | |
|---|---|
| File | `adf_discovery_agent/__main__.py` |
| Functions | `main()` prints the totals, then calls `print_coverage(repo.coverage)` |
| Called by | `main()`, after `run_scan()` returns |
| Inputs | The result of `run_scan()` |
| Processing | Prints pipelines, activities, linked services, triggers, distinct fingerprints, warnings and the output folder, followed by a per-type folder coverage list. |
| Next | `main()` returns `0`; `sys.exit(0)` in package mode |
| Output | Console text |

### Conditional paths at a glance

| Condition | What runs | What is skipped |
|---|---|---|
| `--live-metadata` given | `run_live_metadata()`, then `load_metadata()` and `write_source_ddl()` | - |
| `--source-metadata` given (no live mode) | `load_metadata()` and `write_source_ddl()` | `run_live_metadata()` |
| Neither metadata option | - | All metadata loading and `source_ddl/` |
| Some config tables still `PENDING_METADATA` | `write_metadata_request()` writes `source_metadata_request/` | - |
| `xlsx` in formats | `check_long_values()` and `write_excel_report()` (imports `openpyxl`) | - |
| `md` / `html` not in formats | - | `write_summary_md()` / `write_html_report()` |
| `sqlglot` installed | `_sqlglot_tables()` (falls back to `_regex_tables()` on a parse error) | - |
| `sqlglot` not installed | `_regex_tables()` | - |

---

## Execution flow diagram

A plain-text overview of the main flow. Steps in `[brackets]` run only when their condition is met; the [step tables](#step-by-step-sequence) and [conditional paths](#conditional-paths-at-a-glance) above give the full detail.

```
python -m adf_discovery_agent scan ...    python run_discovery.py
               |                                 |
               |                                 | (finds repo root, sets sys.path,
               |                                 |  drops xlsx if openpyxl is missing)
               +--------> __main__.main() <------+
                          parse args, configure logging
                          (invalid options -> parser.error, stop)
                                 |
                                 v
                    __main__.run_scan()
                    load labels / categories / complexity JSON
                    create the shared WarningsLog
                    load folders.json (invalid -> SystemExit, stop)
                                 |
   1. loader.load_repo() ............... read and parse the repository,
                                         then folder coverage checks
   2. Resolver.resolve_all() ........... activity -> dataset -> linked service -> IR
   3. fingerprint.assign_levels() ...... dependency levels, per pipeline
   4. inventory.build_inventory() ...... pipelines, activities, connections,
                                         triggers, complexity rating
   5. fingerprint.build_fingerprints() . fingerprints and pattern candidates
   6. config_tables.identify_config_tables()
   7. [if --live-metadata]               run_live_metadata()
                                         (SystemExit if pyodbc is missing)
      [if --source-metadata or live]     load_metadata() + write_source_ddl()
   8. write_metadata_request() ......... only if tables are still pending
   9. [if xlsx] check_long_values()
  10. metrics.compute_metrics()
  11. write_all_csv() (always)
      -> [md]   write_summary_md()
      -> [html] write_html_report()
      -> [xlsx] write_excel_report()
                                 |
                                 v
              main(): console summary + print_coverage()  ->  exit code 0

  WarningsLog collects problems from every step -> warnings.csv and all reports
```

Bad files, missing references, cycles and similar problems never stop the scan. They are recorded in the shared `WarningsLog` and end up in `warnings.csv` and every report. Only invalid options, an invalid `folders.json`, or live mode without `pyodbc` stop the run.

---

## Component orchestration

### Is it a multi-agent system?

No. Despite the name, the "agent" is a **single, sequential Python program**. There are no independent agents, background workers, threads or parallel tasks in the code. The word "agent" describes the tool as a whole.

The work is split into **components** (modules), which are coordinated by one function: `run_scan()` in `adf_discovery_agent/__main__.py`.

### How components are created and triggered

| Component | Created or called by | Trigger | Responsibility |
|---|---|---|---|
| `WarningsLog` (`warnings_log.py`) | `run_scan()` creates one instance | Always | Collects every problem from every step |
| Loader (`loader.py`) | `run_scan()` calls `load_repo()` | Always | Reads and parses the repository |
| `Resolver` (`resolver.py`) | `run_scan()` creates the instance and calls `resolve_all()` | Always | Resolves references and connection categories |
| Fingerprinting (`fingerprint.py`) | `run_scan()` calls `assign_levels()` and `build_fingerprints()` | Always | Dependency levels, fingerprints, patterns |
| Inventory (`inventory.py`) | `run_scan()` calls `build_inventory()` | Always | Inventory rows and complexity ratings |
| Config tables (`config_tables.py`, `sql_tables.py`) | `run_scan()` calls `identify_config_tables()` | Always | Finds control tables read by Lookups |
| Source metadata (`source_metadata.py`) | `run_scan()` | Live or offline loading only with the related options; request scripts always checked | Metadata request, loading, live mode, DDL |
| Metrics and findings (`metrics.py`, `findings.py`) | `run_scan()` calls `compute_metrics()`; the report writers call `key_findings()` | Always | Every report figure and the key findings text |
| Writers (`report.py`, `report_html.py`, `report_excel.py`, `charts_svg.py`) | `run_scan()` | CSV always; others according to `--formats` | Output files |

### How information is passed between components

Components do not call each other through a framework; they share plain Python objects that `run_scan()` passes along:

- **`Repo`** (from `load_repo()`) holds all parsed objects. The resolver and `assign_levels()` **update the `Activity` objects inside it in place**, so later steps see the resolved categories and levels.
- **`Resolver`** is passed to `build_inventory()`, which reuses its lookups for the connection inventory.
- **`data` dict** collects all output rows: `pipelines`, `activities`, `connections`, `triggers`, `fingerprints`, `patterns`, `config_tables`, `config_columns` and `warnings`.
- **`WarningsLog`** is passed to every step and collects warnings.
- **`Metrics`** is computed once from `data` and passed to every report writer, so all reports show the same numbers.

### How results are combined

`run_scan()` combines everything into the `data` dict and the `Metrics` object, writes all files, and returns `{"data", "metrics", "warnings", "repo"}`. `main()` uses that result for the console summary; the tests use it to check results directly.

---

## Configuration, logging and error handling

### Configuration files

All in `adf_discovery_agent/config/`. They can be changed without code changes.

| File | Loaded by | Purpose | Override |
|---|---|---|---|
| `labels.json` | `run_scan()` | Activity type -> short label used in fingerprints (for example `Copy({source}->{sink})`) | `--labels` |
| `categories.json` | `run_scan()` | Linked service type -> connection category (`file`, `db`, `dw`, `api`, `nosql`, `saas`) | `--categories` |
| `complexity.json` | `run_scan()` | Thresholds and activity type lists for the Low / Medium / High rating | none |
| `folders.json` | `loader.load_folders_config()` | Object type -> folder name(s), plus an `ignore` list | `--folders` |

Example `folders.json` for a repository with a renamed pipeline folder:

```json
{
  "pipeline": ["Pipelines_Export"],
  "ignore": ["factory", "tests", "publish_config.json", "arm-template-parameters-definition.json"]
}
```

Types left out use their standard ADF folder names. An unknown key (for example `pipelines`) stops the run with a clear message.

### Logging

- `main()` configures Python logging with `logging.basicConfig()` at the level given by `--log-level` (default `INFO`), format `LEVEL message`.
- All modules use the logger named `adf_discovery_agent`.
- Every warning recorded in `WarningsLog` is also logged at WARNING level, so it appears on the console during the run.
- INFO messages include folders not found and case-insensitive folder matches. Use `--log-level DEBUG` for maximum detail, or `WARNING` for a quiet run.

### Error handling

| Situation | Behaviour |
|---|---|
| Unparseable or invalid JSON file, wrong object type in a folder, duplicate name | Skipped; warning recorded; scan continues |
| Missing dataset, linked service, integration runtime, pipeline or data flow | Warning; category `unknown` or type `Unknown`; scan continues |
| Expression-based reference | Recorded as `UNRESOLVED` with a warning |
| Dependency on an unknown activity, dependency cycle | Warning; levels still assigned |
| Error while parsing one activity or pipeline, or resolving one activity | Caught; warning recorded; scan continues |
| Folder not found, or JSON files outside mapped folders | Warning (or INFO for an unreferenced folder); see `warnings.csv` and the folder coverage list |
| Invalid command-line options | `argparse` stops with a usage message |
| Invalid `folders.json` | `SystemExit` with a message naming the problem |
| `--live-metadata` without `pyodbc` | `SystemExit` with a message |
| Live connection or query failure | Warning with the exception type only (no connection details); other databases continue |
| `openpyxl` missing and `xlsx` requested | The package-mode CLI fails when the Excel writer is imported; `run_discovery.py` avoids this by removing `xlsx` from the formats first |

---

## Folder structure

```
<repository root>/
  adf_discovery_agent/          # the agent package
    __init__.py                 # package docstring and __version__
    __main__.py                 # entry point: main(), run_scan(), print_coverage()
    config/
      labels.json               # activity type -> short label
      categories.json           # linked service type -> connection category
      complexity.json           # complexity rating thresholds
      folders.json              # object type -> folder mapping and ignore list
    models.py                   # dataclasses and output column lists
    warnings_log.py             # WarningsLog
    loader.py                   # reads and parses the repository
    resolver.py                 # Resolver: references and categories
    fingerprint.py              # labels, levels, fingerprints, patterns
    inventory.py                # inventory rows and complexity rating
    config_tables.py            # config table identification
    sql_tables.py               # table names from SQL queries
    source_metadata.py          # metadata request, loading, live mode, source DDL
    metrics.py                  # Metrics and compute_metrics()
    findings.py                 # key findings sentences
    report.py                   # CSV files, summary.md, ReportOptions
    report_html.py              # HTML report
    report_excel.py             # Excel report
    charts_svg.py               # inline SVG bar charts
    requirements.txt            # openpyxl, pytest (+ optional notes)
  run_discovery.py              # click-to-run wrapper with a settings block
  tests/                        # pytest suite and fixtures
    conftest.py                 # shared fixtures and helpers
    fixtures/make_fixtures.py   # generates tests/fixtures/repo and metadata
    test_*.py                   # loader, resolver, inventory, fingerprint, config tables, reports, folders
  adf_discovery_output/         # outputs of the last scan of this repository
  ADF_Discovery_Agent_Spec_v2.md  # design specification
  pipeline/ dataset/ linkedService/ trigger/ dataflow/ factory/  # sample ADF estate (input)
```

### Python files

| File | Responsibility | Main functions / classes |
|---|---|---|
| `adf_discovery_agent/__init__.py` | Package marker and version | `__version__` |
| `adf_discovery_agent/__main__.py` | CLI and scan orchestration | `main()`, `run_scan()`, `print_coverage()`, `_load_json()` |
| `adf_discovery_agent/models.py` | Shared data model and CSV column contracts | `Activity`, `Pipeline`, `Dataset`, `LinkedService`, `IntegrationRuntime`, `Trigger`, `DataFlow`, `Repo`, `*_COLUMNS` |
| `adf_discovery_agent/warnings_log.py` | De-duplicated warning collection | `WarningsLog` |
| `adf_discovery_agent/loader.py` | Folder mapping, file reading, parsing, coverage checks | `load_repo()`, `load_folders_config()`, `parse_activities()`, `iter_activities()`, `iter_activity_lists()` |
| `adf_discovery_agent/resolver.py` | Reference resolution and connection categories | `Resolver` |
| `adf_discovery_agent/fingerprint.py` | Short labels, dependency levels, fingerprints, patterns | `assign_levels()`, `build_fingerprints()`, `short_label()`, `dependency_prefix()`, `max_nesting_depth()` |
| `adf_discovery_agent/inventory.py` | Inventory rows and complexity rating | `build_inventory()`, `rate_complexity()` |
| `adf_discovery_agent/config_tables.py` | Config table discovery from Lookup activities | `identify_config_tables()`, `server_and_database()` |
| `adf_discovery_agent/sql_tables.py` | Table extraction from SQL (sqlglot or regex) | `extract_tables()` |
| `adf_discovery_agent/source_metadata.py` | Metadata request scripts, loading, live mode, reconstructed DDL | `write_metadata_request()`, `load_metadata()`, `write_source_ddl()`, `run_live_metadata()` |
| `adf_discovery_agent/metrics.py` | All report figures, computed once | `Metrics`, `compute_metrics()`, `fmt_num()` |
| `adf_discovery_agent/findings.py` | Rule-based key findings | `key_findings()` |
| `adf_discovery_agent/report.py` | CSV files and summary.md | `write_all_csv()`, `write_summary_md()`, `cell_text()`, `ReportOptions` |
| `adf_discovery_agent/report_html.py` | Offline HTML report | `write_html_report()` |
| `adf_discovery_agent/report_excel.py` | Formatted Excel report | `write_excel_report()`, `check_long_values()` |
| `adf_discovery_agent/charts_svg.py` | Inline SVG charts | `bar_chart()` |
| `run_discovery.py` | Click-to-run wrapper | top-level script calling `main()` |

A few helpers exist but are not called during a scan: `fingerprint.is_other_label()`, `config_tables.table_key()` and `WarningsLog.by_type()`.

---

## Outputs

All files are written to the `--output` folder (`adf_discovery_output/` in this repository), as UTF-8 with BOM.

| File | Written by | When |
|---|---|---|
| `pipeline_inventory.csv`, `activity_inventory.csv`, `connection_inventory.csv`, `trigger_inventory.csv` | `report.write_all_csv()` | Always |
| `pipeline_fingerprints.csv`, `pattern_candidates.csv` | `report.write_all_csv()` | Always |
| `config_tables.csv`, `config_table_columns.csv` | `report.write_all_csv()` | Always (columns file has only a header without metadata) |
| `warnings.csv` | `report.write_all_csv()` | Always |
| `summary.md` | `report.write_summary_md()` | Format `md` |
| `ADF_Discovery_Report.html` | `report_html.write_html_report()` | Format `html` |
| `ADF_Discovery_Report.xlsx` | `report_excel.write_excel_report()` | Format `xlsx` (needs `openpyxl`) |
| `source_metadata_request/` | `source_metadata.write_metadata_request()` | Config tables still pending metadata |
| `source_metadata/` | `source_metadata.run_live_metadata()` | `--live-metadata` |
| `source_ddl/<server>__<database>/<schema>.<table>.sql` | `source_metadata.write_source_ddl()` | Metadata loaded |

### Typical config table workflow

1. Run a scan. If config tables are found, send `source_metadata_request/` to the client DBA; its `README.md` explains what to run.
2. Put the returned CSV files in one folder, for example `dba_metadata/`.
3. Scan again with `--source-metadata dba_metadata` (or set `SOURCE_METADATA` in `run_discovery.py`). This fills `config_table_columns.csv` and writes `source_ddl/`.

---

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `ImportError: attempted relative import with no known parent package` | `__main__.py` was run directly. Use `python -m adf_discovery_agent scan ...` or `python run_discovery.py`. |
| `ModuleNotFoundError: No module named 'openpyxl'` | Install it (`pip install -r adf_discovery_agent/requirements.txt`), run with `--formats csv,md,html`, or use `run_discovery.py`, which skips the Excel report automatically. |
| `openpyxl is not available; skipping ADF_Discovery_Report.xlsx` | Printed by `run_discovery.py` when the compute environment cannot install packages. All other outputs are still produced. |
| Pipelines: 0, or `NOT FOUND` in the folder coverage list | Check `--input` points at the folder that contains the ADF object folders, and map renamed folders in `folders.json`. `warnings.csv` names the folders that look like ADF content. |
| `unknown keys [...]; allowed: [...]` | Typo in `folders.json`; use the exact keys listed in the message. |
| Many `Unknown linked service type` warnings | Add the type to `config/categories.json` (or pass `--categories`). |
| `--live-metadata requires the 'pyodbc' package` | Install `pyodbc` and an ODBC driver, or use the offline `--source-metadata` workflow. |
| A JSON file "disappeared" | It is listed in `warnings.csv` with the reason (unmapped folder, wrong type, duplicate, unparseable). Add it to `ignore` in `folders.json` to silence intentional cases. |

---

## About the sample ADF repository

*The text below is the original README of the sample ADF estate that this repository contains and that the agent scans.*

### Basic ADF Activity Repository

Welcome to the Basic ADF Activity Repository! This repository is designed to provide you with a collection of fundamental Azure Data Factory (ADF) activities and operations to kickstart your data integration projects. Whether you are a beginner or looking to refine your ADF skills, this repo is a perfect starting point.

📂 **Repository Contents**

🔄 **Data Movement Activities:** Templates and examples for Copy Data, Data Flow, and more.

**🛠️ Data Transformation Activities:** Samples including Lookup, Filter, and Conditional Split.

**📅 Scheduling and Monitoring:** Pipelines demonstrating scheduling, triggers, and monitoring techniques.

**⚙️ Custom Activities:** Guides on creating and integrating custom activities using Azure Functions and other services.


**🚀 Getting Started**


**1. Clone the Repository:**

Copy code
git clone https://github.com/abhilas0/adf-pipelines

**2. Explore the Examples:** Navigate through the folders to find the activity or operation you need.


**🤝 Contributing**
We welcome contributions! If you have a new activity or improvement, feel free to open a pull request.

Happy data integrating! 😊
