# Full-day performance workloads

Each JSON file contains 100 jobs, six servers, the scheduler configuration,
and generation metadata for a 24-hour day in 15-minute slots. Job order is
part of the input because Greedy processes jobs in that order.

The bundles specify a 30-second search timeout and prioritize `max_jobs`,
`min_wait`, then `min_active_servers`. The submitted benchmark overrides
the budget to 600 seconds and compares three objective orders.

## Workload profiles

All job windows fit within the 24-hour horizon. Slack is the time a job can
wait after release and still meet its deadline: `deadline - release - duration`.

| Workload | Job mix and arrivals | Durations and windows | Resource pressure |
| --- | --- | --- | --- |
| [Overloaded](overloaded.json) | 72 complementary jobs plus 28 competitors. | The 72 jobs last 180–540 minutes. Their windows allow shifts around their constructed placements. | The 72 jobs can fill every server’s CPU and RAM all day. With competitors, daily CPU demand exceeds capacity. Favoring shorter jobs can increase job count while reducing utilization. |
| [Realistic daily](realistic_daily.json) | Synthetic mix of CPU, RAM, and GPU demands. Fifteen jobs request a GPU. Background arrivals continue through morning and afternoon peaks. | Jobs last 30, 60, 120, or 240 minutes, with 60–360 minutes of slack. | Demand varies throughout the day, with spare aggregate capacity. |
| [GPU bottleneck](gpu_bottleneck.json) | 60 one-GPU jobs and 40 CPU-only jobs. | GPU jobs last 120–240 minutes. CPU-only jobs last 30–90 minutes. Both have 60–240 minutes of slack. | Daily GPU demand exceeds capacity while daily CPU and RAM demand stay below capacity. |
| [Tight windows](tight_windows.json) | Five batches of 20 arrive at 00:00, 06:00, 10:00, 14:00, and 20:00. Fifteen jobs request a GPU. | Jobs last 30–90 minutes, with at most 30 minutes of slack. | Twenty jobs exceed half a server’s CPU or RAM. Compulsory CPU demand exceeds capacity during some intervals. |

Each server has 16 CPU cores, 64 GB RAM, and 1,000 GB storage. The first two
servers have GPUs and the remaining four are CPU-only. Each GPU server has
two GPUs, except in the GPU-bottleneck workload, where it has one. Greedy
uses server input order to break ties between placements at the same start time.

Across all profiles, five jobs are pinned to compatible servers, and storage
requests are 10, 25, or 50 GB per job. The workloads omit affinity edges to
isolate resource and window effects. The [constraint tests](../../tests/test_constraints.py)
exercise relationship constraints separately.

## Regenerate or load the inputs

From the repository root, use the project's installed Python environment.
To reproduce the files in a separate directory, run:

```bash
python scripts/generate_scenarios.py --seed 20261129 --output-dir results/regenerated-scenarios
```

Running `python scripts/generate_scenarios.py` with no arguments overwrites
the four workload files in this directory. Profiles receive consecutive seeds
in the table order. Each uses a private random generator and shuffles its jobs
once. The [generation test](../../tests/test_scenario_generation.py) checks
byte-for-byte reproduction.

The notebook loads the bundles directly. For Python API use, convert
`config.objectives` to a tuple, construct the `SchedulerConfig` and `Server`
objects, and pass the raw `jobs` records to the scheduler. The CLI takes
separate config, server, and job files.

## Read the metadata

| Field | Meaning |
| --- | --- |
| `daily_resource_pressure` | Requested resource-minutes divided by available resource-minutes over the whole day. A value above 1 proves demand exceeds capacity. |
| `peak_compulsory_resource_pressure` | Peak demand from jobs' unavoidable intervals divided by inventory capacity. Each nonempty interval is `[latest_start, release + duration)`. |
| `jobs_over_half_server_capacity` | Jobs exceeding half of at least one resource on every individually eligible server, respecting pins. Per-resource counts can overlap. |

Pressure below 1 can still leave jobs unscheduled because of timing, placement,
or competing demands. Generation checks that each job has at least one
individually feasible placement.

The overloaded bundle uses generator version 3. The other bundles use version 2.
The overloaded metadata retains a historical reference filename to preserve the
hash recorded by the completed experiment. The generator writes four workload
bundles. Saved reports require matching workload hashes for reuse.

For the default overloaded input order, Greedy scheduled 62 jobs at about
75.8% CPU and 71.0% RAM utilization. Five fixed diagnostic reshuffles scheduled
58–62 jobs. The benchmark uses the original saved order.
