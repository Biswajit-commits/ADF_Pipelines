# ADF Discovery Summary

## 1. Scan details

- Input path: `/snowflake/stages/user__public__adf_pipelines_`
- Scan timestamp: 2026-11-26 12:00:44 UTC
- Agent version: 1.0.0

## 2. Totals

| Object | Count |
|---|---|
| Pipelines | 58 |
| Activities (top-level) | 96 |
| Activities (total, including nested) | 123 |
| Datasets | 40 |
| Linked services | 10 |
| Integration runtimes | 0 |
| Triggers | 3 |
| Data flows | 2 |

### Key indicators

| KPI | Value |
|---|---|
| Pipelines | 58 |
| Activities | 123 |
| Linked services | 10 |
| Triggers | 3 |
| Distinct patterns | 24 |
| Top 10 pattern coverage (%) | 76% |
| On-prem pipelines | 0 |
| Possibly unused pipelines | 49 |

### Key findings

1. The factory contains 58 pipelines and 123 activities, which reduce to 24 distinct structural patterns.
2. The 10 most common patterns cover 76% of pipelines, which indicates strong potential for pattern-based automated conversion.
3. 49 pipelines are neither triggered nor called by other pipelines and may be unused; confirming these could reduce migration scope.
4. 4 pipelines (7%) are rated High complexity, mainly due to data flow activities and deep nesting.
5. 3 triggers are stopped in ADF and 1 is event-based; both need confirmation of the intended schedule in the target.
6. The scan raised 6 warnings, mostly config tables that could not be identified; see the Warnings section.

## 3. Activity types

| Activity type | Count |
|---|---|
| Copy | 59 |
| Lookup | 24 |
| IfCondition | 16 |
| ForEach | 9 |
| ExecutePipeline | 6 |
| GetMetadata | 5 |
| ExecuteDataFlow | 2 |
| SetVariable | 1 |
| WebActivity | 1 |

## 4. Connection categories

| Category | Linked services |
|---|---|
| db | 4 |
| api | 3 |
| file | 2 |
| other | 1 |

## 5. On-prem usage

0 pipelines (0%) use on-prem sources.


## 6. Pipelines without triggers

- Pipelines without a trigger: 54
- Of these, called by another pipeline: 5
- Neither triggered nor called (possibly unused): 49

## Complexity distribution

| Complexity | Pipelines | % of pipelines |
|---|---|---|
| Low | 31 | 53% |
| Medium | 23 | 40% |
| High | 4 | 7% |

## 7. Pipeline call chains

- PL_Exceute_PL1_PL2_PL3
  - PL_1_Customer
  - PL_2_Product
  - PL_3_Address
- PL_Ingestion_Product_Addres_To_JSON
  - PL_Ingestion_Product_Addres_To_JSON_Child
- PL_NestedIf
  - PL_Child_Pipeline_NestedIf
- PL_NestedIf-example
  - PL_Child-Pipeline-NestedIf-example

## 8. Fingerprint overview

- Distinct fingerprints: 24
- Top 10 pattern coverage: 76% of pipelines
- Fingerprints used by only one pipeline: 14

| Rank | Fingerprint | Pipelines |
|---|---|---|
| 1 | `Copy(db->file)` | 19 |
| 2 | `Lookup(db) > If[T: Copy(db->file) \| F: ]` | 7 |
| 3 | `Copy(api->file)` | 3 |
| 4 | `ForEachSeq[Copy(db->file)]` | 3 |
| 5 | `Copy(file->file)` | 2 |
| 6 | `DataFlow` | 2 |
| 7 | `ForEach[Copy(db->file)]` | 2 |
| 8 | `GetMeta(file) > ForEach[If[T: Copy(file->file) \| F: ]]` | 2 |
| 9 | `Lookup(db) > ForEach[Copy(db->file)]` | 2 |
| 10 | `Lookup(db) > If[T: Copy(db->file) > ExecPipe \| F: ]` | 2 |

## 9. Config tables

- Config tables found: 7
- Tables with sensitive columns: 0
- Pipelines that depend on a config table: 19
- Metadata request generated: yes

| Role | Tables |
|---|---|
| single_value | 6 |
| loop_driver | 1 |
| other | 1 |

| DDL status | Tables |
|---|---|
| PENDING_METADATA | 6 |
| UNSUPPORTED_SOURCE_TYPE | 1 |

## 10. Warnings

Total warnings: 6. See `warnings.csv` for details.

## Appendix: most common High complexity reasons

| Reason | Pipelines |
|---|---|
| complex_activity:ExecuteDataFlow (data flow activities) | 2 |
| deep_nesting (deep nesting) | 2 |
