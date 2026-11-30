-- ADF Discovery Agent metadata request for server databaseserveradf.database.windows.net, database azuresqldbfortesting
-- Run against database: azuresqldbfortesting

-- Output file: databaseserveradf.database.windows.net__azuresqldbfortesting__columns.csv
WITH wanted (table_schema, table_name) AS (
  SELECT s, t FROM (VALUES ('INFORMATION_SCHEMA', 'TABLES'), ('SalesLT', 'Address'), ('Saleslt', 'Customer_copy'), ('dbo', 'HW_table'), ('saleslt', 'customer'), ('saleslt', 'product')) AS v (s, t)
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

-- Output file: databaseserveradf.database.windows.net__azuresqldbfortesting__primary_keys.csv
WITH wanted (table_schema, table_name) AS (
  SELECT s, t FROM (VALUES ('INFORMATION_SCHEMA', 'TABLES'), ('SalesLT', 'Address'), ('Saleslt', 'Customer_copy'), ('dbo', 'HW_table'), ('saleslt', 'customer'), ('saleslt', 'product')) AS v (s, t)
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

-- Output file: databaseserveradf.database.windows.net__azuresqldbfortesting__row_counts.csv
WITH wanted (table_schema, table_name) AS (
  SELECT s, t FROM (VALUES ('INFORMATION_SCHEMA', 'TABLES'), ('SalesLT', 'Address'), ('Saleslt', 'Customer_copy'), ('dbo', 'HW_table'), ('saleslt', 'customer'), ('saleslt', 'product')) AS v (s, t)
)
SELECT s.name AS TABLE_SCHEMA, t.name AS TABLE_NAME, SUM(p.rows) AS ROW_COUNT
FROM sys.tables AS t
JOIN sys.schemas AS s ON t.schema_id = s.schema_id
JOIN sys.partitions AS p ON p.object_id = t.object_id AND p.index_id IN (0, 1)
JOIN wanted AS w ON s.name = w.table_schema AND t.name = w.table_name
GROUP BY s.name, t.name;
