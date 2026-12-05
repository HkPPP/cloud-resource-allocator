# Workload evaluation

Open the [notebook](scenario_evaluation.ipynb) to inspect the 11 saved graphs.
The [completed run ZIP](completed-run.zip) includes the HTML report, underlying
observations, assignments, and exported figures. See the [project README](../README.md)
for extraction and platform-specific reproduction commands.

## Experiment design

1. **Selection on the overloaded workload (10 runs).** Run Greedy and nine CSP
   configurations. The nine combine three search variants with the three
   objective orders that put `max_jobs` ahead of `min_active_servers`.
2. **Rank the validated CSP results.** Prefer more scheduled jobs, then less
   total wait, then fewer active servers, then shorter runtime. Configuration
   ID breaks any remaining tie.
3. **Transfer to the other workloads (12 runs).** Run Greedy and the top three
   CSP configurations on each remaining profile using the saved job order.

The submitted experiment completed all 22 runs. The runner records errors and
validation failures and flags incomplete coverage if fewer than three CSP
configurations qualify.

## Run or reuse the experiment

From the repository root, with the project environment active, launch JupyterLab.

```bash
python -m pip install -e ".[dev,evaluation]"
python -m jupyterlab evaluation/scenario_evaluation.ipynb
```

Select the project’s Python kernel. Restart the kernel after changing solver
code so the notebook loads the updated modules.

| Notebook setting | Effect |
| --- | --- |
| `REUSE_LATEST_REPORT = False` (default) | Run the full experiment and write a new timestamped directory under `results/`. |
| `REUSE_LATEST_REPORT = True` | Load the latest saved observations and redraw the report. Extract the ZIP first if using the submitted run on a fresh checkout. |
| `TIMEOUT_SECONDS = 600` | Give each CSP attempt a ten-minute search budget. Cached results must match this setting. |

Reuse checks the implementation and workload hashes, objective priorities,
and timeout. A mismatch raises an error before the cached observations are used.

## Report files and metrics

| File | Contents |
| --- | --- |
| `report.html` | Tables, charts, and diagnostics. Keep it with the extracted images. |
| `runs.csv` | One row per run for comparison or further analysis. |
| `report.json` | Assignments, validation results, configurations, workload hashes, implementation fingerprint, and execution environment. |
| `comparison.png` | Schedule quality and timing. Hatched bars identify timeouts. |
| `search_performance.png` | Recursive calls and calls per second for CSP. Work per call varies with propagation and domain size. |
| `resource_utilization.png` | Full-day CPU, RAM, GPU, and storage utilization. |

The three main charts have 6000 × 3375 PNG exports and matching SVG and PDF
versions. Legends identify both the algorithm and its objective order.

`runtime_ms` measures the full solve. For CSP, `time_to_best_ms` measures
elapsed time to the last strict improvement. The initial empty incumbent
has a value of zero. For Greedy, the report uses solve runtime as the time
to obtain the result. Older reports can lack the improvement timestamp.

## Inspect a schedule

The timeline uses recorded assignments. After a kernel restart it can load
the latest saved report. Historical runs can be inspected when the workload
hashes match.

| Setting | Selection |
| --- | --- |
| `TIMELINE_REPORT_PATH` | Optional path to a specific `report.json`. |
| `TIMELINE_SCENARIO` | Workload to inspect. |
| `TIMELINE_CONFIGURATION` | A recorded configuration label or `Greedy`. The default selects the top CSP configuration when available. |
| `SNAPSHOT_MINUTE` | Minute at which to inspect job status and remaining resources. |

Execution bars show scheduled jobs by server. Omitted jobs appear with their
release and deadline windows. The snapshot classifies jobs as running,
finished, waiting, unreleased, or omitted and shows used and remaining resources.
Files beginning with `timeline_<scenario>_<id>` contain job and per-slot CSVs,
timeline images, and diagnostics for the selected configuration.

## Interpret omission diagnostics

Per-server heatmaps show resource pressure. Tables count slots at or above
90% utilization and at full capacity. A resource with zero capacity is N/A.

For each omitted job, the diagnostics try every aligned server/start choice
against the recorded assignments. They check pins, hardware, direct
relationships, and capacity across all occupied slots. A candidate can fail
several checks. A feasible insertion applies to one job at a time. Moving
scheduled jobs could make other insertions possible.

| Export | Comparison |
| --- | --- |
| `omission_rejections_selected_total` and `omission_rejections_selected_by_scenario` | Greedy and the same three selected CSP configurations across all four workloads (16 runs). The older `by_algorithm` chart names show the same comparison. |
| `omission_rejections_overloaded_selection` | Greedy and all nine selection candidates on the overloaded workload (10 runs). |
| `omission_rejections_all_recorded.json` | Diagnostics for all 22 recorded runs. |

The selected configurations retain their individual objective orders. Set
`AGGREGATE_INCLUDE_GREEDY = False` for a CSP-only aggregate. The exported
coverage tables identify the runs included in each comparison.
