# Config table metadata request

The ADF Discovery Agent found configuration (control) tables that ADF pipelines read at runtime.
To recreate them in Snowflake we need their structure. Please run the scripts below with a
**read-only** login. The scripts contain SELECT statements only.

## Output format

- Save each result as a CSV file: UTF-8, comma separated, one header row, double-quote quoting.
- Use the exact output file names given in the comment above each query.
- Return all files together in one folder.
- The data scripts (`*__data.sql`) are **optional**. Run them only if data export is approved.

These queries target SQL Server and Azure SQL. For Azure Synapse dedicated SQL pools the row count
query may need adjusting by the DBA.

## Scripts to run

### Server `databaseserveradf.database.windows.net`, database `azuresqldbfortesting`

- Run `databaseserveradf.database.windows.net__azuresqldbfortesting__metadata.sql`; save `databaseserveradf.database.windows.net__azuresqldbfortesting__columns.csv`, `databaseserveradf.database.windows.net__azuresqldbfortesting__primary_keys.csv`, `databaseserveradf.database.windows.net__azuresqldbfortesting__row_counts.csv`.
- Optional: run `databaseserveradf.database.windows.net__azuresqldbfortesting__data.sql`; save one file per table as named in the script.
- Tables: dbo.HW_table, INFORMATION_SCHEMA.TABLES, SalesLT.Address, saleslt.customer, Saleslt.Customer_copy, saleslt.product
