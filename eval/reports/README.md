# Evaluation reports

`cuttlefish-eval --tier <name>` writes each run's report here, as `<start time, UTC>-<tier>.json` and `.md`, in the same format every time (`format_version` in the JSON). The JSON is the record; the Markdown is drawn from it.

Git ignores reports, so day-to-day runs don't clutter the repository. Add one on purpose when it matters, for example a milestone's results:

```
git add -f eval/reports/<report>.json eval/reports/<report>.md
```
