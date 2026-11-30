# Config table metadata request

The ADF Discovery Agent found control (config) tables that ADF pipelines read at runtime. Please run the scripts below with a read-only login and return the results.

## What to run

| Server | Database | Metadata script | Optional data script | Tables |
|---|---|---|---|---|
| databaseserveradf.database.windows.net | azuresqldbfortesting | databaseserveradf.database.windows.net__azuresqldbfortesting__metadata.sql | databaseserveradf.database.windows.net__azuresqldbfortesting__data.sql | 6 |

## Instructions

1. Connect to the server and database listed for each script, using a read-only login.
2. Run each `__metadata.sql` script. It contains three queries; save the result of each query to the file named in the comment above it (`<server>__<database>__columns.csv`, `__primary_keys.csv`, `__row_counts.csv`).
3. Optional: run each `__data.sql` script and save each result to the file named in its comment (`<database>.<schema>.<table>.csv`). Data export is optional; skip it if the data cannot be shared.
4. CSV format: UTF-8, comma separated, one header row with the column names, values quoted with double quotes where needed.
5. Return all files together in one folder.

These queries target SQL Server and Azure SQL. For Azure Synapse dedicated SQL pools the row count query may need adjusting.
