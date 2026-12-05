"""Verify experiment selection, incomplete coverage and exported observations."""
import importlib.util
import json

import pytest


@pytest.fixture
def experiment(repo_root):
    """Load the repository evaluation runner without changing package imports.

    Args:
        repo_root: Absolute repository root.

    Returns:
        ModuleType: Fresh evaluation runner for isolated monkeypatching.
    """
    spec = importlib.util.spec_from_file_location("evaluation_experiment", repo_root / "evaluation/experiment.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("available,attempts,complete", [(True, 22, True), (False, 13, False)])
def test_two_stage_protocol(experiment, monkeypatch, repo_root, tmp_path, available, attempts, complete):
    """Transfer only successful pairs and retain explicit unavailable observations.

    Args:
        experiment: Loaded runner module.
        monkeypatch: Fixture replacing costly solver invocations.
        repo_root: Repository containing the saved workloads.
        tmp_path: Output directory for exported reports.
        available: Whether CSP configurations return valid schedules.
        attempts: Expected actual attempt count.
        complete: Expected coverage flag.

    Returns:
        None: Checks the 31-run protocol, missing configurations and exported data.
    """
    def fake_run(bundle, scenario, variant, objectives, timeout, stage):
        """Return controlled observations to check experiment orchestration.

        Args:
            bundle: Saved input bundle, retained unmodified.
            scenario: Workload name.
            variant: Technique label.
            objectives: Policy ordering.
            timeout: Shared budget.
            stage: Experiment phase.

        Returns:
            dict: Deterministic status and quality fields.
        """
        assert len(bundle["jobs"]) == 100 and timeout == 30
        assert objectives.index("max_jobs") < objectives.index("min_active_servers")
        return {
            "scenario": scenario, "variant": variant, "objectives": list(objectives),
            "stage": stage, "configuration": experiment.configuration_id(variant, objectives),
            "status": "ok" if available or variant == "Greedy" else "unavailable",
            "scheduled_count": 10, "total_waiting_minutes": 0, "active_servers": 1,
            "runtime_ms": 1, "timed_out": True,
        }
    monkeypatch.setattr(experiment, "run_one", fake_run)
    report = experiment.run_experiment(repo_root, timeout=30, progress=lambda _: None)
    assert report["attempted_runs"] == attempts
    assert report["complete"] is complete
    assert len(report["selected"]) == (3 if available else 0)
    assert sum(row["variant"] == "Greedy" for row in report["rows"]) == 4
    assert len([row for row in report["rows"] if row["stage"] == "selection"]) == 10
    for row in report["rows"]:
        if row["stage"] == "transfer" and row["variant"] != "Greedy":
            assert row["configuration"] in report["selected"]
    experiment.save_report(report, tmp_path)
    assert json.loads((tmp_path / "report.json").read_text())["complete"] is complete
    assert len((tmp_path / "runs.csv").read_text().splitlines()) == attempts + 1
    cached = experiment.load_saved_report(tmp_path / "report.json", repo_root, 30)
    assert cached["attempted_runs"] == attempts
    with pytest.raises(ValueError, match="timeout budget"):
        experiment.load_saved_report(tmp_path / "report.json", repo_root, 60)
    monkeypatch.setattr(experiment, "implementation_fingerprint", lambda _: "changed source")
    with pytest.raises(ValueError, match="implementation"):
        experiment.load_saved_report(tmp_path / "report.json", repo_root, 30)


def test_ranking_prefers_quality_and_excludes_failed_runs(experiment):
    """Use common quality priorities before runtime, retaining valid timeouts.

    Args:
        experiment: Loaded evaluation runner.

    Returns:
        None: Invalid, erroneous and unavailable observations cannot enter selection.
    """
    base = {"stage": "selection", "scenario": "overloaded", "variant": "BT",
            "status": "ok", "scheduled_count": 10, "total_waiting_minutes": 10,
            "active_servers": 2, "runtime_ms": 1, "configuration": "base"}
    rows = [base,
            base | {"configuration": "more jobs", "scheduled_count": 11, "runtime_ms": 100},
            base | {"configuration": "less wait", "total_waiting_minutes": 5},
            base | {"configuration": "fewer servers", "active_servers": 1, "timed_out": True}]
    rows.extend(base | {"configuration": status, "status": status, "scheduled_count": 100}
                for status in ("invalid", "error", "unavailable"))
    rows.append(base | {"configuration": "greedy", "variant": "Greedy", "scheduled_count": 100})
    assert [row["configuration"] for row in experiment.select_top(rows)] == [
        "more jobs", "less wait", "fewer servers"]


def test_current_schedulers_integrate_with_full_protocol(experiment, repo_root):
    """Exercise the merged schedulers under a short budget on all four profiles.

    Args:
        experiment: Loaded runner module using the actual production schedulers.
        repo_root: Repository containing generated workload bundles.

    Returns:
        None: All 22 attempts must produce independently validated schedules;
            this checks integration, not benchmark quality or timing thresholds.
    """
    report = experiment.run_experiment(repo_root, timeout=0.01, progress=lambda _: None)
    assert report["complete"]
    assert report["attempted_runs"] == 22
    assert all(row["status"] == "ok" for row in report["rows"]), [
        (row["configuration"], row.get("error")) for row in report["rows"]
        if row["status"] != "ok"]
