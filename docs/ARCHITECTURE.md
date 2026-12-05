# Architecture and input contracts

The CLI loads three JSON files: configuration, server inventory, and job
submissions. Both solvers use the same preprocessing and validation pipeline.
The [component diagrams](COMPONENT_INTERACTIONS.md) trace one submission from
input to result.

## Package layout

Paths below are relative to `src/cloud_scheduler/`.

| Module | Responsibility |
| --- | --- |
| `models.py`, `config.py` | Define resources, jobs, servers, placements, indexed results, and immutable scheduling options. |
| `io.py`, `preprocessing.py` | Load JSON, validate global inputs, classify individual records, and normalize references. |
| `domains.py` | Generate initial placements using hardware, pins, and time windows. |
| `constraints.py`, `state.py` | Check candidate feasibility and track reversible per-server, per-slot usage. |
| `objectives.py` | Score complete schedules and compare them in configured priority order. |
| `schedulers/` | Share the raw-input pipeline across Greedy First-Fit and CSP search. |
| `evaluation/validator.py` | Reconstruct usage from final assignments and verify each submission's classification. |
| `evaluation/metrics.py`, `evaluation/benchmark.py` | Compute schedule metrics and aggregate repeated solver runs on prepared inputs. |
| `cli.py`, `__main__.py` | Parse command-line options and emit validated JSON results. |

The repository-level [evaluation directory](../evaluation/) contains the
two-stage experiment, notebook, and diagnostics. Package function docstrings
document parameters and return values. A documentation test checks both.

## Input identity and errors

A job file contains a JSON array. Every element keeps its zero-based
`input_index`, including a malformed record or a record without a job ID.
Each index appears once in the result.

| Input condition | Outcome |
| --- | --- |
| Malformed JSON, invalid configuration, or invalid inventory (including duplicate server IDs) | The run fails. |
| Malformed job, unknown field, or duplicate job ID | An indexed `InvalidJob` records the errors. All occurrences of a duplicate ID are invalid. |
| Valid job with no hardware fit | Its only domain value is `UNASSIGNED`. It appears as unscheduled. |
| Empty jobs array or empty inventory | The input is accepted. |

CPU, GPU, and time values use integers. RAM and storage use finite,
nonnegative GB values. Boolean values are invalid as quantities.
Job duration must be positive.

Release defaults to zero and deadline defaults to the horizon. Time values
align to the slot grid. A window shorter than the job duration is invalid.
A valid window may extend beyond the horizon, but each candidate must finish
by the earlier of its deadline and the horizon. A release at or after the
horizon therefore leaves the job with no real placement.

## Relationships

Preprocessing checks declared references before normalizing direct edges in
both directions. An unknown job or server invalidates the declaring job. An
edge to a known invalid job is removed without invalidating its neighbor.

A self co-location edge is redundant and discarded. A self anti-affinity edge
is invalid. If a direct pair requires both co-location and anti-affinity, both
endpoints are invalid. Different pins in a co-location pair can make the pair
impossible to schedule together while each job remains valid.

Relationships apply only when both endpoints are assigned, even across
different execution times. If A must share with B and B must share with C,
omitting B removes both obligations. A and C can then use different servers
unless they have a direct constraint of their own.

## State ownership

`PreparedInstance` holds frozen records and tuples, including initial domains
and the mapping from valid job IDs to input indices. Each solver run owns its
mutable state. A failed placement leaves assignments and usage intact.

A successful placement saves the previous resource values for its occupied
slots. Undo restores those exact values in reverse placement order. Undoing
an absent job raises `KeyError`. Undoing an assigned job out of order raises
`ValueError`. State copies own independent usage arrays and undo histories.

## Timing and validation

| Entry point | Measured work | Validation |
| --- | --- | --- |
| `BaseScheduler.schedule(...)` | Preprocessing and solve | Validates before returning, outside the measured interval. |
| `solve(prepared)` | Solve only | The caller validates the returned schedule. |
| `BenchmarkRunner.run(...)` | Repeated solve calls on the same prepared input | Validates each result before computing metrics. |

The CLI emits a `ScheduleResult`. With `--metrics`, it also includes quality
and full-horizon utilization metrics. Undefined metrics serialize as JSON
`null`.

When prepared input contains invalid jobs, pass the original records to
`BenchmarkRunner.run` as `submissions=raw_jobs` so validation can inspect the
original errors. For all-valid inputs, the runner can reconstruct submission
order from the prepared records and indices.
