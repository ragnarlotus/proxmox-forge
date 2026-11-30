# Presentation

The UI renders existing authoritative data without deciding update policies.

| Component | Responsibility |
| --- | --- |
| `help.py` | Localized CLI help. |
| `progress.py` | Live progress from the existing event stream. |
| `table.py` | Final result grid, diagnostics, totals and canonical English archive; also reused by email. |
| `history.py` | Read-only history/status command and text or JSON output. |
| `resource-table.py` | Display resource deficits selected by the planner. |
| `formatting.py` | Shared duration formatting. |

`../results/records.py` owns authoritative record parsing and outcome classification. `../results/history_data.py` reads retained logs independently of presentation. The `../i18n/` directory owns translation catalogues and lookup only. See [result data and history](../results/README.md) for the authoritative record model and [workflow presentation and notifications](../workflows/README.md#rich-console-results-f225-f226-accepted) for table and email behavior.
