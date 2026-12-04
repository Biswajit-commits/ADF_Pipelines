"""ADF Discovery Agent: inventory and structural fingerprints for Azure Data Factory estates.

Purpose
    Reads Azure Data Factory (ADF) objects exported to a Git repository and reports on them.
    The agent only discovers and reports; it never converts, modifies or deploys anything.

Main outputs
    - Inventory CSV files (pipelines, activities, connections, triggers, warnings).
    - Structural fingerprints and pattern candidates (groups of pipelines with the same shape).
    - Config (control) table discovery and metadata request scripts.
    - Client reports: summary.md, an offline HTML report and a formatted Excel workbook.

Entry point
    Run ``python -m adf_discovery_agent scan --input <repo> --output <dir>`` (see __main__.py).

This file only holds the package version, which is shown in every report footer.
"""

# Agent version, printed in the console summary and in every report.
__version__ = "2.0.0"
