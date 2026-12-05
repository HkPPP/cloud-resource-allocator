# CSP formulation

## Decisions and time

Each valid job has one decision variable. Its domain contains candidate
`(server, start_minute)` placements and the omission value `UNASSIGNED`.
Initial candidates satisfy the job's hardware requirements, server pin,
release time, deadline, and the scheduling horizon.

A placement occupies the half-open interval `[start, start + duration)`.
Times align to the slot grid. A job ending at minute 30 frees its resources
for another job starting at minute 30. A scheduled job runs on one server
for its entire duration.

## Hard constraints

- **Capacity.** For each server, slot, and resource, sum the demands of jobs
  running there. The sum must fit the server's capacity for CPU, RAM, GPU,
  and storage independently.
- **Placement.** A pinned job must use its required server. Direct co-location
  and anti-affinity constraints compare server IDs whenever both jobs are
  assigned, even if they run at different times.
- **Omission.** An omitted job consumes zero resources. Relationships through
  an omitted intermediary impose no transitive constraint. A valid job with
  no feasible placement retains the singleton domain `{UNASSIGNED}`.

Invalid submissions are classified before variables are created. Omitting all
valid jobs always gives the solver a feasible starting schedule.

## Objective order

| Objective | Quantity compared across feasible schedules |
| --- | --- |
| `max_jobs` | Maximize the number of assigned jobs. |
| `min_wait` | Minimize total `start_minute - release_minute` over assigned jobs. |
| `min_active_servers` | Minimize the number of distinct servers with an assignment. |

The first objective with different values decides the comparison. Later
objectives break ties. For example, with job count first and wait second,
a six-job schedule beats a five-job schedule regardless of wait.

All three values are zero for an empty schedule. Putting a minimization
objective first can therefore favor omission. Branch-and-bound uses optimistic
bounds for the ordered objectives to determine whether a partial schedule
can still improve the best complete schedule.
