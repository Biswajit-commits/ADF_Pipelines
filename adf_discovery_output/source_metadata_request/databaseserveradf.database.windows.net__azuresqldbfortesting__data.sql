-- OPTIONAL data export for server databaseserveradf.database.windows.net, database azuresqldbfortesting
-- Run against database: azuresqldbfortesting

-- Output file: azuresqldbfortesting.INFORMATION_SCHEMA.TABLES.csv
SELECT * FROM [INFORMATION_SCHEMA].[TABLES];

-- Output file: azuresqldbfortesting.SalesLT.Address.csv
SELECT * FROM [SalesLT].[Address];

-- Output file: azuresqldbfortesting.Saleslt.Customer_copy.csv
SELECT * FROM [Saleslt].[Customer_copy];

-- Output file: azuresqldbfortesting.dbo.HW_table.csv
SELECT * FROM [dbo].[HW_table];

-- Output file: azuresqldbfortesting.saleslt.customer.csv
SELECT * FROM [saleslt].[customer];

-- Output file: azuresqldbfortesting.saleslt.product.csv
SELECT * FROM [saleslt].[product];
