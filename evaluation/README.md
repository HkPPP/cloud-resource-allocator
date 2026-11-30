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
a running kernel. By default, `REUSE_LATEST_REPORT = True` redraws the most recent
saved observations without running the algorithms again. Set it to `False` to
run a new experiment. If no saved report exists, the notebook runs the experiment.
Change `TIMEOUT_SECONDS` to adjust the common CSP search budget for new runs
(default 30 seconds); cached reports retain their original budget.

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
- `runs.csv`: flat observations for further analysis.
- `report.json`: full results, assignments, validation, effective configurations,
  input hashes and environment information.

The notebook includes actual outputs from its last execution. Re-run it for the
current implementation and environment. A successful notebook execution does not
mean all algorithms are implemented or that the comparison is complete. Missing
CSP configurations are visible in both notebook and exported report.

All chart legends identify the actual algorithm and objective priority order.
Search calls are not feasibility checks: work per call varies with domains,
constraints and propagation. Throughput alone does not establish schedule quality.
