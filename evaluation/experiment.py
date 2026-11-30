"""Run the two-stage workload comparison without notebook-specific dependencies."""
from __future__ import annotations

import csv
from dataclasses import asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
from itertools import permutations
import json
from pathlib import Path
import platform
import subprocess
import sys
from time import perf_counter

from cloud_scheduler.config import SchedulerConfig
from cloud_scheduler.evaluation.metrics import MetricsCalculator
from cloud_scheduler.evaluation.validator import ScheduleValidator
from cloud_scheduler.models import Server
from cloud_scheduler.preprocessing import preprocess_inputs
from cloud_scheduler.schedulers.csp import CSPScheduler
from cloud_scheduler.schedulers.greedy import GreedyScheduler


SCENARIOS = ("overloaded", "realistic_daily", "gpu_bottleneck", "tight_windows")
VARIANTS = {"BT": (False, False), "BT+FC": (False, True), "BT+FC+MRV": (True, True)}
OBJECTIVES = ("max_jobs", "min_wait", "min_active_servers")
PRIORITY_ORDERS = tuple(order for order in permutations(OBJECTIVES)
                        if order.index("max_jobs") < order.index("min_active_servers"))
PLANNED_RUNS = 1 + len(VARIANTS) * len(PRIORITY_ORDERS) + 3 * 4


def implementation_fingerprint(root: Path) -> str:
    """Identify the scheduler and experiment implementation independently of Git.

    Args:
        root: Repository containing the package and evaluation runner.

    Returns:
        str: SHA-256 of relative source paths and contents, including uncommitted
            edits but excluding notebook outputs and generated reports.
    """
    digest = sha256()
    paths = [*sorted((root / "src/cloud_scheduler").rglob("*.py")),
             root / "evaluation/experiment.py"]
    for path in paths:
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def load_saved_report(path: Path, root: Path, timeout: float) -> dict:
    """Load observations only when their implementation and settings still match.

    Args:
        path: Saved full JSON report to reuse.
        root: Current repository and workload location.
        timeout: Intended common CSP solve budget in seconds.

    Returns:
        dict: Matching saved report without changing its observations or provenance.

    Raises:
        ValueError: Cache predates provenance tracking or differs from current
            code, workloads, timeout or experiment priority orders.
    """
    report = json.loads(path.read_text(encoding="utf-8"))
    metadata = report.get("metadata", {})
    differences = []
    if metadata.get("implementation_sha256") != implementation_fingerprint(root):
        differences.append("scheduler/evaluation implementation")
    expected_hashes = {name: sha256((root / "data/scenarios" / f"{name}.json").read_bytes()).hexdigest()
                       for name in SCENARIOS}
    if metadata.get("input_sha256") != expected_hashes:
        differences.append("workload inputs")
    if metadata.get("timeout_seconds") != timeout:
        differences.append("timeout budget")
    if metadata.get("priority_orders") != [list(order) for order in PRIORITY_ORDERS]:
        differences.append("objective priorities")
    if differences:
        raise ValueError("Saved report does not match current " + ", ".join(differences)
                         + ". Set REUSE_LATEST_REPORT = False and run a fresh experiment.")
    return report


def configuration_id(variant: str, objectives: tuple[str, ...]) -> str:
    """Give a variant and policy pair an unambiguous display identifier.

    Args:
        variant: Greedy or one of the CSP variant labels.
        objectives: Objective names in priority order.

    Returns:
        str: Stable label used across both evaluation stages.
    """
    return "Greedy" if variant == "Greedy" else f"{variant} | {' > '.join(objectives)}"


def run_one(bundle: dict, scenario: str, variant: str, objectives: tuple[str, ...],
            timeout: float, stage: str) -> dict:
    """Prepare, time and independently validate one fresh solver invocation.

    Args:
        bundle: Saved workload with config, servers and jobs in fixed input order.
        scenario: Profile label attached to the observation.
        variant: Greedy or a supported CSP technique combination.
        objectives: Run-specific lexicographic objective order.
        timeout: Positive CSP solve budget in seconds, excluding preprocessing.
        stage: Selection or transfer phase label.

    Returns:
        dict: Run identity, effective config, status, metrics and full result.
            Unavailable, erroneous and invalid runs carry diagnostics and are
            excluded from ranking; no substitute schedule is fabricated.
    """
    mrv, fc = VARIANTS.get(variant, (False, False))
    config = SchedulerConfig(**(bundle["config"] | {
        "objectives": objectives, "search_timeout_seconds": timeout,
        "use_mrv": mrv, "use_forward_checking": fc,
    }))
    row = {
        "stage": stage, "scenario": scenario, "variant": variant,
        "configuration": configuration_id(variant, objectives),
        "objectives": list(objectives), "config": asdict(config),
        "status": "error", "error": None,
    }
    started = None
    try:
        servers = tuple(Server(**record) for record in bundle["servers"])
        prepared = preprocess_inputs(bundle["jobs"], servers, config)
        if prepared.invalid_jobs or len(prepared.jobs) != 100:
            raise ValueError("Performance inputs must contain exactly 100 valid jobs.")
        solver = GreedyScheduler() if variant == "Greedy" else CSPScheduler()
        started = perf_counter()
        result = solver.solve(prepared)
        elapsed = (perf_counter() - started) * 1000
        row["runtime_ms"] = elapsed
        result = replace(result, runtime_ms=elapsed,
                         statistics={**result.statistics, "timing_scope": "solve"})
        row["result"] = asdict(result)
        validation = ScheduleValidator().validate_schedule(
            result, bundle["jobs"], servers, config)
        row["validation"] = asdict(validation)
        if not validation.valid:
            row.update(status="invalid", error="; ".join(
                (*validation.errors, *validation.constraint_violations)))
            return row
        jobs = {job.job_id: job for job in prepared.jobs}
        row.update(asdict(MetricsCalculator().calculate(result, prepared.jobs, servers, config)))
        row.update(
            status="ok", scheduled_count=len(result.assignments),
            time_to_best_ms=(elapsed if variant == "Greedy"
                             else result.statistics.get("time_to_best_ms")),
            total_waiting_minutes=sum(a.start_minute - jobs[a.job_id].release_minute
                                      for a in result.assignments),
            active_servers=len({a.server_id for a in result.assignments}),
        )
    except NotImplementedError as error:
        row.update(status="unavailable", error=f"{type(error).__name__}: {error}")
    except Exception as error:
        row.update(status="error", error=f"{type(error).__name__}: {error}")
    if "runtime_ms" not in row:
        row["runtime_ms"] = None if started is None else (perf_counter() - started) * 1000
    return row


def select_top(rows: list[dict], count: int = 3) -> list[dict]:
    """Rank successful overloaded CSP runs using a common evaluation policy.

    Args:
        rows: Observations, potentially including failures and Greedy.
        count: Maximum number of CSP variant-policy pairs to select.

    Returns:
        list[dict]: Most jobs first, then least total wait, fewest active servers,
            shortest runtime and finally configuration ID. Timed-out but valid
            schedules remain eligible; this does not establish optimality.
    """
    eligible = [row for row in rows if row["stage"] == "selection"
                and row["scenario"] == "overloaded"
                and row["variant"] != "Greedy" and row["status"] == "ok"]
    return sorted(eligible, key=lambda row: (
        -row["scheduled_count"], row["total_waiting_minutes"], row["active_servers"],
        row["runtime_ms"], row["configuration"],
    ))[:count]


def run_experiment(root: Path, timeout: float = 600, progress=print) -> dict:
    """Execute 19 selection runs followed by up to 12 transfer runs.

    Args:
        root: Repository containing the four saved data/scenarios bundles.
        timeout: Same positive solve budget for every CSP attempt.
        progress: Callable receiving one concise message per completed attempt.

    Returns:
        dict: Rows, selected IDs, completeness, environment and input hashes.
            Fewer than three available CSP pairs leave the experiment incomplete;
            Greedy still runs on all profiles. Original input order is preserved.
    """
    SchedulerConfig(search_timeout_seconds=timeout).validate()
    source_fingerprint = implementation_fingerprint(root)
    bundles = {}
    hashes = {}
    for name in SCENARIOS:
        content = (root / "data/scenarios" / f"{name}.json").read_bytes()
        bundles[name] = json.loads(content)
        hashes[name] = sha256(content).hexdigest()
    rows = []

    def attempt(scenario: str, variant: str, objectives: tuple[str, ...], stage: str) -> None:
        """Append an observation and emit progress after a single run.

        Args:
            scenario: Saved workload name.
            variant: Solver variant label.
            objectives: Effective objective priority tuple.
            stage: Selection or transfer phase.

        Returns:
            None: Appends one row to the local experiment observations.
        """
        row = run_one(bundles[scenario], scenario, variant, objectives, timeout, stage)
        rows.append(row)
        progress(f"{len(rows):02d}: {scenario} / {row['configuration']} — {row['status']}")

    attempt("overloaded", "Greedy", OBJECTIVES, "selection")
    for variant in VARIANTS:
        for priorities in PRIORITY_ORDERS:
            attempt("overloaded", variant, priorities, "selection")
    selected = select_top(rows)
    for scenario in SCENARIOS[1:]:
        attempt(scenario, "Greedy", OBJECTIVES, "transfer")
        for candidate in selected:
            attempt(scenario, candidate["variant"], tuple(candidate["objectives"]), "transfer")
    git_info = {}
    for label, command in (("commit", ["git", "rev-parse", "HEAD"]),
                           ("working_tree", ["git", "status", "--porcelain"])):
        try:
            git_info[label] = subprocess.check_output(command, cwd=root, text=True).strip()
        except (OSError, subprocess.CalledProcessError):
            git_info[label] = "unavailable"
    return {
        "rows": rows, "selected": [row["configuration"] for row in selected],
        "planned_runs": PLANNED_RUNS, "attempted_runs": len(rows),
        "complete": len(rows) == PLANNED_RUNS and all(row["status"] == "ok" for row in rows),
        "metadata": {
            "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
            "python": sys.version, "platform": platform.platform(),
            "processor": platform.processor(), "git": git_info,
            "timeout_seconds": timeout, "timing_scope": "solve; excludes preparation and validation",
            "input_sha256": hashes, "repetitions": 1, "priority_orders": PRIORITY_ORDERS,
            "implementation_sha256": source_fingerprint,
            "ranking": "scheduled descending, total wait ascending, active servers ascending, runtime ascending, ID",
        },
    }


def save_report(report: dict, directory: Path) -> None:
    """Persist full observations and a flat table suitable for later analysis.

    Args:
        report: Experiment observations and reproducibility metadata.
        directory: Destination, normally a fresh timestamped results subdirectory.

    Returns:
        None: Writes report.json and runs.csv using portable UTF-8/LF output.
    """
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "report.json").open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    rows = [{key: value for key, value in row.items()
             if key not in ("result", "validation", "config", "objectives")}
            for row in report["rows"]]
    fields = sorted({key for row in rows for key in row})
    with (directory / "runs.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
