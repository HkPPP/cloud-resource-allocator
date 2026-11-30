# Workload evaluation

Open `scenario_evaluation.ipynb` and select your project environment's Python kernel.
Install notebook dependencies from the repository root with:

```text
python -m pip install -e ".[dev,evaluation]"
python -m jupyterlab evaluation/scenario_evaluation.ipynb
```

Use your OS-specific virtual environment interpreter from the main README.
The same commands work on Windows and Ubuntu. Restart the kernel and run all
cells after modifying scheduler code; imported Python modules remain cached in
a running kernel. By default, `REUSE_LATEST_REPORT = False` runs a fresh experiment.
Set it to `True` to redraw the latest saved observations without running the
algorithms again. Reuse requires matching implementation and workload hashes,
objective priorities and timeout; old or incompatible reports are rejected with
instructions to run a fresh experiment. Restart the kernel after merging code.
Change `TIMEOUT_SECONDS` to adjust the common CSP search budget for new runs
(default 600 seconds / 10 minutes); cached reports retain their original budget.

The notebook performs the agreed 22-run experiment: 10 overloaded selection
attempts, then Greedy and the top three successful CSP variant–objective pairs on
each remaining profile. Only objective orders with `max_jobs` before
`min_active_servers` are included (three orders per CSP variant). It reads saved scenarios without regenerating or shuffling
them. Independent validation precedes metrics and ranking. Unavailable features,
exceptions and invalid schedules are reported, not substituted with Greedy output.
If fewer than three CSP pairs succeed, coverage is explicitly incomplete.

Outputs go into a new `results/evaluation_<UTC timestamp>/` directory:

- `report.html`: readable report, tables and diagnostics; keep it with the PNG.
- `comparison.png`: quality and runtime charts.
- `search_performance.png`: recursive backtracking calls and average calls per
  second, excluding Greedy.
- `resource_utilization.png`: full-day CPU, RAM, GPU and storage utilization.
- The three main chart PNGs use 6000 × 3375 resolution (16:9); matching SVG and
  PDF exports preserve vector sharpness. Insert the exported PNG directly into
  Slides rather than copying the notebook preview. Compact legends show the
  algorithm and Jobs/Wait/Servers priority order in one horizontal row.
- `runs.csv`: flat observations for further analysis.
- `report.json`: full results, assignments, validation, effective configurations,
  input hashes, implementation fingerprint and environment information.

The notebook starts without saved outputs. Run it for the current implementation
and environment. A successful notebook execution does not
mean all algorithms are implemented or that the comparison is complete. Missing
CSP configurations are visible in both notebook and exported report.

All chart legends identify the actual algorithm and objective priority order.
Search calls are not feasibility checks: work per call varies with domains,
constraints and propagation. Throughput alone does not establish schedule quality.

The report records `time_to_best_ms` (elapsed time of the last strict incumbent
improvement) separately from `runtime_ms` (total solve cost). The initial empty
fallback has time-to-best zero; Greedy uses its solve runtime as a conservative
time-to-result. Historical results cannot supply this timestamp retroactively.
Hatched bars flag timeouts independently of both timing values. Metric titles
explain the preferred direction or where no universal direction exists.

## Inspecting a schedule

The timeline section uses the already collected `report` observations; rerunning
that section does not invoke a solver. After a kernel restart it loads the latest
saved report on its own. Set `TIMELINE_REPORT_PATH` to inspect a different JSON
report. Historical solver versions and timeouts are allowed for viewing; matching
workload hashes are still required. Select `TIMELINE_SCENARIO`,
`TIMELINE_CONFIGURATION` (an actual configuration label or `Greedy`) and
`SNAPSHOT_MINUTE`. The default configuration is the selected top CSP pair.

The notebook displays execution bars by job/server, omitted-job release/deadline
windows, and a snapshot classifying every job as running, finished, waiting,
not released or omitted. Resource tables show used and remaining CPU, RAM, GPUs
and storage per server. Omitted jobs are globally absent from the final schedule;
their open windows do not prove they could fit at the selected time.

The HTML report includes these views. Files prefixed `timeline_<scenario>_<id>`
contain job and per-slot resource CSVs and the two timeline PNGs for the chosen
configuration. These reconstruct the final schedule, not intermediate search
decisions. The saved report and workload hashes must match before reconstruction.

The capacity-pressure section adds four per-server utilization heatmaps and peak
occupancy tables, including slots at 90% and at capacity. Zero-capacity resources
are N/A. Omission diagnostics examine every aligned server/start choice against
the unchanged final schedule, checking pins, hardware, direct relationships and
all occupied resource slots. Feasible examples can improve job count individually;
they have not been checked together. Blocked direct insertions can still become
possible after rescheduling other jobs.

Additional exports include `_pressure.png`, `_pressure.csv`, `_blocking.png`,
`_omission_diagnostics.csv` and `_candidate_checks.csv`. Candidate rejection counts
can overlap and describe the current schedule, not a proof of global infeasibility.

The total rejection chart compares the same four configurations on all profiles:
Greedy plus each selected CSP variant–objective pair (16 runs). Set
`AGGREGATE_INCLUDE_GREEDY` to `False` for selected CSP pairs only. The two MRV
objective orders remain separate. A coverage table and per-run/per-job CSV/JSON
exports accompany `omission_rejections_total.png`, `.pdf` and `.svg`.

Breakdown exports are `omission_rejections_selected_total` and
`omission_rejections_selected_by_scenario` (PNG/PDF/SVG). The original linked
`by_algorithm` filenames also display this corrected comparison.
`omission_rejections_overloaded_selection` separately shows Greedy and all nine
CSP selection candidates. All 22 recorded diagnostics remain in
`omission_rejections_all_recorded.json`; discarded selection candidates are not
pooled into the 16-run selected comparison.
Pinning rejects a candidate when its server differs from the job's required server.
