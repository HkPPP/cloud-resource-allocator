# Algorithm contracts

Both schedulers accept the same inputs and return a `ScheduleResult`. They
differ in how they choose among feasible placements.

## Shared pipeline

1. `BaseScheduler.schedule` preprocesses the raw submissions, server inventory,
   and configuration into an immutable `PreparedInstance`.
2. The selected solver runs `solve(prepared)` with private mutable state.
   Its result accounts for each original input index exactly once as assigned,
   valid but unscheduled, or invalid.
3. An independent validator checks the result before `schedule` returns it.

Call `solve(prepared)` directly to reuse preparation across benchmark runs.
The caller then validates the returned schedule.

## Greedy First-Fit

Greedy processes valid jobs in input order. For each job it tries the earliest
start first, breaking ties by server input order. It commits to the first
feasible placement and omits the job if every candidate fails.

This rule can miss a better schedule. In the `greedy_failure` fixture, Greedy
assigns a flexible job to the GPU server and schedules five jobs. CSP can fit
all six by reserving that server for the GPU job.

## CSP search

Backtracking starts with a feasible incumbent that omits every job. At each
node, the solver selects an undecided job, explores feasible placements, and
also considers omission (`UNASSIGNED`). A complete decision assigns or omits
every valid job.

The solver saves a copy of the assignments when a complete schedule strictly
improves the incumbent under the configured objective order. Branch-and-bound
skips a branch when its optimistic score cannot improve that incumbent.
See the [CSP formulation](CSP_FORMULATION.md) for the objective definitions.

| Benchmark variant | Job selection | Remaining placements |
| --- | --- | --- |
| Backtracking (BT) | Input order | Check feasibility when trying a placement. |
| BT + forward checking (FC) | Input order | Filter remaining domains against current assignments. |
| BT + FC + minimum remaining values (MRV) | Fewest feasible real placements, then input order | Apply the same forward checking. |

MRV excludes the omission value from its count. A job with zero real
placements can still be omitted. Each branch uses its own domain mapping.
On exit, the solver undoes its placement and restores the previous slot usage.

## Timing and optimality

- `search_nodes` counts recursive entries, including the root when entered.
  Greedy reports zero.
- `time_to_best_ms` records the last strict CSP improvement. The initial empty
  incumbent has a value of zero. A tie preserves the recorded time.
- A search that reaches its monotonic deadline returns the best saved schedule
  with `timed_out=True` and `optimality_proven=False`.
- A completed CSP search proves optimality under the specified objective order.
  Several assignments can share the same optimal score.
