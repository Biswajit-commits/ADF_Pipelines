# ADF Discovery Summary

## 1. Scan details

- Input path: .
- Scan timestamp: 2026-12-07 09:11:44
- Agent version: 2.0.0

## 2. Totals

| Object | Count |
|---|---|
| Pipelines | 58 |
| Activities (top-level) | 96 |
| Activities (total) | 123 |
| Datasets | 40 |
| Linked services | 10 |
| Integration runtimes | 0 |
| Triggers | 3 |
| Data flows | 2 |

### Key metrics

| KPI | Value |
|---|---|
| Pipelines | 58 |
| Activities | 123 |
| Linked services | 10 |
| Triggers | 3 |
| Distinct patterns | 24 |
| Top 10 pattern coverage (%) | 75.7 |
| On-prem pipelines | 0 |
| Possibly unused pipelines | 49 |

### Key findings

1. The factory contains 58 pipelines and 123 activities, which reduce to 24 distinct structural patterns.
2. The 10 most common patterns cover 76% of pipelines, which indicates strong potential for pattern-based automated conversion.
3. 49 pipelines are neither triggered nor called by other pipelines and may be unused; confirming these could reduce migration scope.
4. 4 pipelines (7%) are rated High complexity, mainly due to ExecuteDataFlow activities and deeply nested containers.
5. 3 triggers are stopped in ADF and 1 is event-based; both need confirmation of the intended schedule in the target.
6. The scan raised 1 warning, mostly related to linkedService objects; see the Warnings section.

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

0 pipelines (0.0%) use on-prem sources.


## 6. Pipelines without triggers

- Without a trigger: 54
- Called by another pipeline: 5
- Neither triggered nor called (possibly unused): 49

  - PL_Copy_3_tables
  - PL_Copy_Customer
  - PL_Copy_Customer_JSON_To_Folder
  - PL_Copy_Customer_To_CSV_Pipe
  - PL_Copy_Customer_To_JSON
  - PL_Copy_ProductTable_To_CSV
  - PL_DS_SCD_Type-2
  - PL_Dataflow_Eexcution
  - PL_Date-Example-folder
  - PL_Date_Example
  - PL_Date_Wise_Folder
  - PL_Exceute_PL1_PL2_PL3
  - PL_ForEach
  - PL_ForEach_Example_3
  - PL_ForEach_Example_copy_Customer_Address
  - PL_Foreach_Example
  - PL_Foreach_Example_2
  - PL_Get-Metadata
  - PL_Get-Metadata-Example_2
  - PL_Get_File_Existance_and_Copy
  - PL_Get_Metadata_2
  - PL_If-example
  - PL_If_Example
  - PL_Increamental_Pipeline_using_HW_Table
  - PL_Increamental_Pipeline_with_Variable
  - PL_Ingest_CustomerAdress_SQLDB_ADLS
  - PL_Ingest_CustomerAdress_SQLDB_ADLS_2
  - PL_Ingest_Product_Sqldb_to_ADLS
  - PL_Ingest_Product_Sqldb_to_ADLS_2
  - PL_Ingestion_Customer_JOIN_ADLS
  - PL_Ingestion_Customer_SQLDB_ADLS
  - PL_Ingestion_Customer_SQLDB_ADLS_Folder
  - PL_Ingestion_Product_Addres_To_JSON
  - PL_Ingestion_Product_To_JSON
  - PL_Ingestion_Product_To_JSON_copy1
  - PL_Ingestion_customer_table
  - PL_Lookup_Threshold_value_and_Copy
  - PL_Lookup_and_Foreach
  - PL_Lookup_and_Foreach_Example
  - PL_MergeCSV
  - PL_NestedIf
  - PL_NestedIf-example
  - PL_Rest_API_Pagination
  - PL_Rest_Api
  - PL_Rest_Api_India
  - PL_SCD_Type-1
  - PL_SFTP_Server
  - PL_Without_Foreach_Example
  - PL_ingestion_customer_table_2

## Complexity distribution

| Complexity | Pipelines | Percent |
|---|---|---|
| Low | 31 | 53.4% |
| Medium | 23 | 39.7% |
| High | 4 | 6.9% |

## 7. Pipeline call chains

- PL_Exceute_PL1_PL2_PL3 -> PL_1_Customer, PL_2_Product, PL_3_Address
- PL_Ingestion_Product_Addres_To_JSON -> PL_Ingestion_Product_Addres_To_JSON_Child
- PL_NestedIf -> PL_Child_Pipeline_NestedIf
- PL_NestedIf-example -> PL_Child-Pipeline-NestedIf-example

## 8. Fingerprint overview

- Distinct fingerprints: 24
- Top 10 coverage: 75.7% of pipelines
- Fingerprints shared by only one pipeline: 14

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
- Pipelines depending on a config table: 19
- Tables with sensitive columns: 0
- Metadata request generated: yes

| Role | Tables |
|---|---|
| single_value | 6 |
| loop_driver | 1 |
| other | 1 |

| ddl_status | Tables |
|---|---|
| PENDING_METADATA | 6 |
| UNSUPPORTED_SOURCE_TYPE | 1 |

## 10. Warnings

Total warnings: 1. See `warnings.csv` for details.
