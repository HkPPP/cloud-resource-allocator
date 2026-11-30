# Algorithm contracts

This document defines solver behavior and invariants. The shared objective framework
implements objective evaluation and lexicographic comparison.

## Shared pipeline

`BaseScheduler.schedule` validates configuration and inventory, classifies
malformed jobs, normalizes relationships, constructs immutable domains and state,
invokes the selected solver, and accounts for every submission. `solve(prepared)`
supports reuse of prepared inputs across benchmark runs. All algorithms share
constraints, identity mapping and the `ScheduleResult` output structure.

## Greedy First-Fit

Jobs are processed in original valid input order. Candidate placements are ordered
by start minute, then original server order. The first feasible candidate is
selected; jobs without a feasible candidate remain unscheduled. Earlier
assignments are final. The result satisfies hard constraints without a guarantee
of objective optimality. The GPU failure fixture has an expected count of five.

## Chronological backtracking and optimization

`CSPScheduler.solve()` initializes each run and builds its final result. It resets
`_server_order`, `_best_assignments`, `_search_nodes`, `_deadline` and `_timed_out`.
The initial empty incumbent is a feasible all-omitted schedule. The working state
and domain dictionary are private to the run; prepared input remains immutable.

`_deadline` is an absolute `perf_counter()` timestamp, or `None` for unlimited
search. `backtrack()` must check it periodically and unwind its branch changes
before raising `TimeoutError`, or set `_timed_out=True` and return after unwinding.
It increments `_search_nodes` on each recursive entry, including the root. The
best complete feasible assignments are copied into `_best_assignments` by
`update_best_solution()`. Only normal, uninterrupted completion of exhaustive or
soundly pruned search permits `optimality_proven=True`.

Basic backtracking selects the next undecided job in input order, considers real
placements and `UNASSIGNED`, and restores state after each explored branch.
Complete decisions form feasible schedules; the best lexicographic result is
retained as an independent snapshot. Branch-and-bound excludes only branches
whose optimistic objective vector cannot improve the incumbent. A singleton
`UNASSIGNED` domain remains feasible.

Before forward checking, an optimistic bound assumes every undecided job can
start at release with no additional servers. A surviving branch can use its
filtered domains for a tighter bound. Set `use_pruning` to false to disable
both checks. With `collect_phase_timing` enabled, CSP results and benchmark
runs report `bounds_ms` and `propagation_ms` separately, including time spent
in a phase interrupted by the deadline. A disabled phase reports zero when
timing is enabled.

The initial all-omitted incumbent ensures that even an immediate timeout can
return a feasible result. Interrupted searches report that optimality was not
proven. A proof requires completed search with sound pruning. Tied optimal
schedules may contain different assignments.

## Forward checking and MRV

Forward checking removes real placements that conflict with current assignments.
Omission values are retained; removed values are recorded for exact restoration.
Conflicts between hypothetical future decisions do not justify filtering.

MRV counts feasible real placements, excluding `UNASSIGNED`, and breaks ties by
input order. Zero real placements is a valid count. Basic BT, BT+FC and MRV+FC
are configurations of the same solver.

## Timeouts and restoration

State undo follows reverse placement order (LIFO), restoring saved resource
values for the affected slots. Each branch unwinds its placements in reverse
order before returning to its parent. Omission
decisions do not create state assignments or undo entries.

Search uses a monotonic deadline with checks at bounded search and propagation
intervals. Assignments, usage and domain deletions are restored on normal return,
timeout and error. Incumbents are copied rather than retained as mutable tracker
views. A timeout result accounts for every submission and passes independent
validation. Correctness tests avoid machine-dependent timing thresholds; only
forced tiny-budget cases assert interruption.
