# Implementation milestones

The scheduler, validation pipeline, and benchmark are implemented. The original
milestones are listed in dependency order below, alongside the tests that
exercise each part of the completed project.

| Milestone | Implemented behavior | Tests in `tests/` |
| --- | --- | --- |
| 1. Models and validation | Load inputs and retain the original index of every invalid submission. | `test_models.py`, `test_preprocessing.py`, `test_io.py` |
| 2. Domain generation | Filter candidates by hardware, pins, time windows, and horizon. Retain omission. | `test_domains.py` |
| 3. Constraints and state | Enforce cumulative capacity and conditional relationships. Undo placements exactly. | `test_constraints.py`, `test_state.py` |
| 4. Greedy baseline | Place jobs in input order and serialize the result through the CLI. | `test_greedy.py`, `test_project_setup.py` |
| 5. Independent validation | Reconstruct usage and verify each submission's final classification. | `test_validator.py` |
| 6. Basic CSP search | Explore placements and omissions. Preserve a feasible incumbent on timeout. | `test_csp.py`, `test_csp_solve.py` |
| 7. Optimization | Compare complete schedules in priority order and prune using admissible bounds. | `test_objectives.py`, `test_csp.py` |
| 8. Forward checking | Remove conflicting placements from remaining branch domains. | `test_csp.py` |
| 9. MRV | Select the job with the fewest feasible placements, breaking ties by input order. | `test_csp.py` |
| 10. Evaluation | Measure utilization and quality, aggregate runs, and report benchmark results. | `test_metrics.py`, `test_benchmark.py`, `test_evaluation_experiment.py` |

The [testing guide](TESTING.md) describes platform coverage and regression
fixtures. The [project README](../README.md) gives the commands to reproduce
the submitted experiment.
