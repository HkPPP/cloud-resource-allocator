# Intelligent Cloud Resource Scheduler

This project schedules batch jobs across heterogeneous cloud servers. It compares
Greedy First-Fit with constraint satisfaction (CSP) search using backtracking,
forward checking, and minimum remaining values (MRV). An independent validator
checks every returned schedule against time windows, capacities, and placement
constraints.

The benchmark compares three priority orders for the CSP solver’s objectives.

- **Maximize jobs** (`max_jobs`) schedules as many jobs as possible.
- **Minimize wait** (`min_wait`) minimizes total time from release to start
  across scheduled jobs.
- **Minimize active servers** (`min_active_servers`) minimizes the number of
  distinct servers used.

The first objective on which two schedules differ decides which one the solver prefers.

## Review the completed experiment

**Open the [evaluation notebook](evaluation/scenario_evaluation.ipynb) to see all 11 saved
graphs.** The notebook includes the benchmark and the diagnostics for omitted jobs. You can
read it on GitHub without running any code.

The experiment used four synthetic workloads of 100 jobs each.

1. On the overloaded workload, compare Greedy with nine combinations of CSP
   strategy and objective order (10 runs).
2. On the other three workloads, compare Greedy with the three highest-ranked
   CSP combinations (12 runs).

The table shows jobs scheduled by Greedy and by the same top-ranked CSP
configuration across all four workloads.

| Workload | Greedy | Backtracking + forward checking + MRV¹ |
|---|---:|---:|
| Overloaded | 62 | 66 |
| Realistic daily | 97 | 100 |
| GPU bottleneck | 52 | 53 |
| Tight windows | 67 | 76 |

¹ This configuration prioritized the number of scheduled jobs, then the number of active
servers, then total wait. Each CSP run had a 600-second search budget. Counts describe the
schedules found in that run. A timeout leaves optimality open.

### Inspect the original results offline

The [completed run ZIP](evaluation/completed-run.zip) contains the HTML report, exported
figures, per-run CSV, full assignments, and omission diagnostics. It comes with the
repository.

To extract it, run the following from the repository root with Python 3 (use `python3` or `py
-3` if that is your interpreter command).

```bash
python -m zipfile -e evaluation/completed-run.zip results
```

Open `results/evaluation_20261130T055531_312623Z/report.html` in a browser. Keep the extracted
files together so the charts load.

In the same directory, `runs.csv` has one row per run and `report.json` records assignments,
validation results, input hashes, and the execution environment.

## Install and verify

The submitted experiment ran on **Python 3.13.5**, Linux x86-64 under WSL2. The project
supports Python 3.11 or newer. The scheduler uses the standard library.

The commands below install the test and evaluation packages in a virtual environment. Run them
from the repository root.

**Linux or macOS**

```bash
python3.13 -m venv .venv
source .venv/bin/activate
```

**Windows PowerShell**

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**Then, on either platform**

```bash
python --version
python -m pip install -e ".[dev,evaluation]" pytest==8.3.4 jupyterlab==4.3.4 ipykernel==6.29.5 nbformat==5.10.4 nbclient==0.10.2 pandas==2.3.3 matplotlib==3.10.7 nbconvert==7.16.6
```

Run the tests and both schedulers on the included example.

```bash
python -m pytest -q
python -m cloud_scheduler --algorithm greedy --config config/default.json --servers data/servers.json --jobs data/jobs.json --metrics
python -m cloud_scheduler --algorithm csp --config config/default.json --servers data/servers.json --jobs data/jobs.json --metrics
```

Each scheduler prints its assignments and metrics as JSON.

## Reproduce the benchmark from scratch

The four [workload JSON files](data/scenarios/) are included with their exact job order.
Complete [Install and verify](#install-and-verify), then run the commands for your platform
from the repository root. Each block uses the project’s virtual environment directly and
writes the executed notebook under `results/`.

**Linux or macOS (Bash or Zsh)**

```bash
.venv/bin/python -m ipykernel install --sys-prefix --name cloud-scheduler
.venv/bin/python -m nbconvert --to notebook --execute \
  --ExecutePreprocessor.kernel_name=cloud-scheduler \
  --ExecutePreprocessor.timeout=-1 \
  --output-dir=results --output=scenario_evaluation.executed \
  evaluation/scenario_evaluation.ipynb
```

**Windows (PowerShell)**

```powershell
.\.venv\Scripts\python.exe -m ipykernel install --sys-prefix --name cloud-scheduler
.\.venv\Scripts\python.exe -m nbconvert --to notebook --execute `
  --ExecutePreprocessor.kernel_name=cloud-scheduler `
  --ExecutePreprocessor.timeout=-1 `
  --output-dir=results --output=scenario_evaluation.executed `
  evaluation/scenario_evaluation.ipynb
```

Allow about **three hours** for the default experiment. The notebook writes the HTML report,
CSV, JSON, graphs, and diagnostics into a new timestamped folder under `results/`.

The fixed inputs and objective orders reproduce the protocol. Machine speed can change how far
a time-limited search gets and which schedule it returns. Use the ZIP for the exact submitted
observations.

To regenerate the dataset separately, run the command below. The generation test checks
byte-for-byte agreement with the included workloads. See the [workload
guide](data/scenarios/README.md) for the seed, server inventory, and profile definitions.

```bash
python scripts/generate_scenarios.py --seed 20261129 --output-dir results/regenerated-scenarios
```

The [evaluation guide](evaluation/README.md) explains the charts, saved-report reuse, and
timeline controls. The [architecture guide](docs/ARCHITECTURE.md) and [CSP
formulation](docs/CSP_FORMULATION.md) describe the implementation.
