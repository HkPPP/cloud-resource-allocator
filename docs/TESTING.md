# Testing

Install the project and evaluation dependencies using the
[setup instructions](../README.md#install-and-verify). From the repository
root, run the full suite or a specific module with the environment's Python.

```bash
python -m pytest -q
python -m pytest tests/test_domains.py -v
```

## What the suite checks

| Area | Representative checks |
| --- | --- |
| Input and domains | Malformed records, duplicate IDs, original input indices, empty inventories, horizon clipping, and jobs with no hardware fit. |
| Constraints and relationships | Capacity at every occupied slot, boundary-touching jobs, server pins, omitted intermediaries, and affinity across non-overlapping intervals. |
| Mutable state | Atomic placement, reverse-order undo, exact restoration of fractional usage, independent copies, and protected assignment snapshots. |
| Solvers | Greedy ordering, CSP omissions, objective ordering, MRV ties, forward checking, timeout handling, and incumbent retention. |
| Evaluation | Independent reconstruction of assignments, release-relative wait, utilization denominators, search timing, ranking, and incomplete runs. |
| I/O and CLI | JSON serialization, invalid configuration, missing files, Unicode paths, paths with spaces, and UTF-8 byte-order marks. |

Small scenarios in [the fixture directory](../tests/fixtures/scenarios/) carry
known outcomes. In `greedy_failure.json`, two jobs compete for the same
15-minute window. Greedy schedules five jobs and CSP can schedule six.
Different assignments may have the same optimal objective values.

## Metric edge cases

- With zero valid jobs, completion rate is undefined. With zero scheduled
  jobs, average wait is undefined.
- Utilization divides resource usage by inventory capacity over the **full
  horizon**, including idle servers. A zero denominator gives an undefined value.
- Undefined values appear as `None` in Python and `null` in JSON. Rates are
  fractions internally. Benchmark timeout rate is the fraction of runs that
  timed out and is undefined for an empty benchmark.

## Benchmark and platform coverage

[Scenario-generation tests](../tests/test_scenario_generation.py) regenerate
the four 100-job workloads and compare their bytes with the submitted inputs.
The experiment integration test uses a short solver budget to exercise all 22
runs. The [full benchmark](../README.md#reproduce-the-benchmark-from-scratch)
uses 600 seconds per CSP attempt.

The [CI workflow](../.github/workflows/) runs pytest on Ubuntu and Windows
with Python 3.11 and 3.13. CI installs the development dependencies. Installing
the evaluation extras locally also enables notebook tests that require pandas
and nbformat.
