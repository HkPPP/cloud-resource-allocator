# Full-day performance workloads

Each bundle contains 100 valid jobs, a 1,440-minute horizon, 15-minute slots,
configuration, server inventory and generation metadata. The default objective
order is `max_jobs`, `min_wait`, `min_active_servers`; the search timeout is 30
seconds. Experiments can replace these settings without regenerating the jobs.

From the repository root, using the project's installed virtual environment:

```text
python scripts/generate_scenarios.py
python scripts/generate_scenarios.py --seed 20261129 --output-dir "alternative scenarios"
```

These commands work on Windows and Ubuntu. The default destination is resolved
relative to the script, not the current working directory. Existing files for
the four profiles are overwritten. The generator uses only the standard library
and the installed project package.

## Profiles

Every profile has six servers: two GPU servers first, followed by four CPU-only
servers. Each server provides 16 CPU cores, 64 GB RAM and 1,000 GB storage. GPU
servers have two GPUs each, except in `gpu_bottleneck`, where each has one.
This shared inventory makes workload differences easier to interpret. Server
order is fixed; Greedy uses it to break placement ties.

| File | Jobs and arrivals | Intended pressure |
| --- | --- | --- |
| `overloaded.json` | 72 complementary jobs fill every server for 24 hours, plus 28 competing jobs; durations 180–540 minutes, overlapping flexible windows, and multiple server/start choices. All jobs use at most half a server's CPU and RAM. | The complementary jobs can fill CPU and RAM throughout the day. Total demand exceeds capacity. |
| `realistic_daily.json` | Mixed CPU-, RAM- and GPU-oriented demands; weighted durations of 30, 60, 120 or 240 minutes; slack 60–360 minutes; 15 GPU jobs; morning/afternoon peaks plus background arrivals. | A synthetic daily workload with spare daily capacity and variable arrivals. It is illustrative, not calibrated against production traces. |
| `gpu_bottleneck.json` | 60 one-GPU jobs lasting 120–240 minutes, plus 40 CPU-only jobs lasting 30–90 minutes; slack 60–240 minutes; peaked arrivals plus background traffic. | GPU demand exceeds daily GPU capacity while aggregate daily CPU and RAM demands remain below capacity. |
| `tight_windows.json` | Five 20-job batches released at 00:00, 06:00, 10:00, 14:00 and 20:00; durations 30–90 minutes; slack 0–30 minutes; 15 GPU jobs spread across the batches; only 20 jobs exceed half a server's CPU or RAM. | Compulsory CPU demand exceeds capacity within some intervals despite spare capacity elsewhere in the day. |

Slack means `deadline - release - duration`, the permitted start-time delay.
All windows remain within the horizon. Overloaded windows extend before and after
the constructed placement where the horizon allows; the other profiles preserve
their generated slack without clipping deadlines. All jobs request 10, 25 or 50 GB storage, intentionally leaving storage
as a nonbinding resource. Five jobs per profile are pinned to compatible servers.
Co-location and anti-affinity edges are omitted to isolate resource and window
effects; their correctness cases remain in the test suite.

## Reproducibility and interpretation

The default base seed is `20261129`; profiles receive successive seeds in the
order listed above. Each profile uses a private random generator. Jobs are
shuffled once before writing, and experiments must preserve their saved order.
The generator version, actual seed and measured summaries are saved in metadata.
The regression test verifies byte-for-byte reproduction of the checked-in files.

Overloaded uses generator version 3 with no CPU/RAM demand above half server
capacity. The other profiles retain version 2: tight windows has 20% larger jobs,
while realistic and GPU-bottleneck CPU/RAM demands stay at or below half capacity.
A demand of exactly half capacity is not counted as large. GPU scarcity is retained: a one-GPU job on
a one-GPU server necessarily uses 100% of its GPU capacity.

The summary counts `jobs_over_half_server_capacity` when a job exceeds half of
at least one resource on every individually eligible server, respecting pins.
The per-resource counts use the same eligible inventory and may overlap.
Regenerated workloads require fresh evaluation runs; historical reports describe
the previous workloads.

`daily_resource_pressure` is total requested resource-minutes divided by total
inventory resource-minutes over the horizon. A value above 1 proves that not all
demand for that resource can be served. A value below 1 does not establish
feasibility: windows, pins, server capacities and competing resources still matter.

`peak_compulsory_resource_pressure` uses each job's unavoidable execution interval,
`[latest_start, release + duration)`, if nonempty. A value above 1 identifies a
time-local capacity shortage. It is a lower bound on peak demand, not a prediction
of achieved utilization. Metadata also records hourly arrivals, slack and domain
sizes. These are workload descriptions, not measured solver performance.

Generation validates all jobs and requires each to have at least one real initial
placement. The overloaded and GPU profiles also enforce their intended daily
bottlenecks. No optimal scheduling counts are assumed for these large instances.

Bundles are intended for Python/notebook loading: convert `config.objectives` to
a tuple, construct `SchedulerConfig` and `Server` objects, and pass `jobs` to the
scheduler. The current CLI accepts separate config, server and job files; a bundle
cannot be passed directly as `--jobs`.

Small scenarios with known expected outcomes remain in
`tests/fixtures/scenarios/`. They are independent of these performance workloads.

## Overloaded workload

The generator builds 72 complementary jobs across six servers, then adds 28
competitors. The complementary jobs can fill CPU and RAM for the full day.
Maximizing job count can favor shorter jobs and produce lower utilization.

The overloaded bundle retains its original generation metadata, including the
historical reference filename, to preserve the input hash recorded by saved
benchmark runs. The generator writes only the four workload bundles.

For the default seed, Greedy on the saved input schedules 62 jobs at about 75.8%
CPU and 71.0% RAM utilization. Five fixed diagnostic reshuffles schedule 58–62
jobs. These checks demonstrate room for improvement in this instance, not a
claim about all Greedy inputs or actual CSP performance on the new workload.
