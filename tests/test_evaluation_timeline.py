"""Exercise overlap accounting and final schedule snapshots."""
import importlib.util

import pytest


def test_timeline_overlap_boundaries_and_omissions(repo_root):
    """Rebuild exact fractional resources and distinguish waiting from omission.

    Args:
        repo_root: Repository containing the timeline helper.

    Returns:
        None: Asserts cumulative overlap, half-open ends, idle capacity and statuses.
    """
    spec = importlib.util.spec_from_file_location("evaluation_timeline", repo_root / "evaluation/timeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    bundle = {
        "config": {"horizon_minutes": 60, "slot_minutes": 15},
        "servers": [{"server_id": "s", "cpu_capacity": 4, "ram_capacity_gb": 1,
                     "gpu_capacity": 1, "storage_capacity_gb": 10},
                    {"server_id": "idle", "cpu_capacity": 2, "ram_capacity_gb": 2}],
        "jobs": [{"job_id": "a", "cpu": 1, "ram_gb": 0.1, "duration_minutes": 30},
                 {"job_id": "b", "cpu": 2, "ram_gb": 0.2, "gpu": 1,
                  "duration_minutes": 15},
                 {"job_id": "c", "cpu": 1, "ram_gb": 0.1, "duration_minutes": 15,
                  "release_minute": 15, "deadline_minute": 45}],
    }
    result = {
        "assignments": [{"job_id": "a", "server_id": "s", "start_minute": 0, "end_minute": 30},
                        {"job_id": "b", "server_id": "s", "start_minute": 15, "end_minute": 30}],
        "unscheduled_jobs": [{"job_id": "c"}], "invalid_jobs": [],
    }
    jobs, slots = module.build_timeline(bundle, result)
    overlap = next(row for row in slots if row["slot_start_minute"] == 15 and row["server_id"] == "s")
    assert overlap["used_cpu"] == 3 and overlap["remaining_cpu"] == 1
    assert overlap["used_ram_gb"] == 0.3 and overlap["remaining_ram_gb"] == 0.7
    assert overlap["remaining_gpu"] == 0
    assert all(row["used_cpu"] == 0 for row in slots if row["slot_start_minute"] >= 30)
    assert all(row["remaining_cpu"] == 2 for row in slots if row["server_id"] == "idle")
    start = {job["job_id"]: job["snapshot_status"] for job in module.job_snapshot(jobs, 0, 60)}
    assert start == {"a": "running", "b": "waiting for scheduled start", "c": "omitted: not released"}
    end = {job["job_id"]: job["snapshot_status"] for job in module.job_snapshot(jobs, 30, 60)}
    assert end == {"a": "finished", "b": "finished", "c": "omitted: start window open"}
    assert module.job_snapshot(jobs, 31, 60)[2]["snapshot_status"] == "omitted: past latest start"
    with pytest.raises(ValueError):
        module.job_snapshot(jobs, 60, 60)
    with pytest.raises(ValueError, match="accounting"):
        module.build_timeline(bundle, result | {"unscheduled_jobs": []})
    with pytest.raises(ValueError, match="overflow"):
        module.build_timeline(bundle | {"servers": [bundle["servers"][0] | {"cpu_capacity": 2}]}, result)


def test_omission_scan_checks_all_slots_resources_and_relationships(repo_root):
    """Find actual insertions and distinguish resource and server restrictions.

    Args:
        repo_root: Repository containing the pure timeline diagnostic module.

    Returns:
        None: Every claimed insertion independently validates; rejected examples
            expose all four resource limits, pinning and direct affinity rules.
    """
    from dataclasses import asdict, replace
    from cloud_scheduler.config import SchedulerConfig
    from cloud_scheduler.models import Assignment, ScheduleResult, Server, UnscheduledJob
    from cloud_scheduler.evaluation.validator import ScheduleValidator

    spec = importlib.util.spec_from_file_location("evaluation_timeline", repo_root / "evaluation/timeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    common = {"cpu": 1, "ram_gb": 1, "duration_minutes": 30, "deadline_minute": 30}
    jobs = [common | {"job_id": "existing", "cpu": 3, "gpu": 1, "storage_gb": 2,
                      "release_minute": 15, "deadline_minute": 45},
            common | {"job_id": "cpu", "cpu": 2},
            common | {"job_id": "ram", "ram_gb": 4},
            common | {"job_id": "gpu", "cpu": 0, "ram_gb": 0, "gpu": 2},
            common | {"job_id": "storage", "cpu": 0, "storage_gb": 10, "required_server_id": "s"},
            common | {"job_id": "fits", "duration_minutes": 15, "release_minute": 45, "deadline_minute": 60},
            common | {"job_id": "anti", "duration_minutes": 15, "release_minute": 15, "different_server_from": ["existing"]},
            common | {"job_id": "colo", "duration_minutes": 15, "release_minute": 15, "same_server_as": ["existing"]},
            common | {"job_id": "pin", "duration_minutes": 15, "release_minute": 15, "required_server_id": "t"}]
    servers = (Server("s", 4, 4, 2, 10), Server("t", 1, 1, 1, 10))
    config = SchedulerConfig(horizon_minutes=60, slot_minutes=15)
    result = ScheduleResult("test", assignments=(Assignment("existing", "s", 15, 45, 0),),
                            unscheduled_jobs=tuple(UnscheduledJob(i, job["job_id"]) for i, job in enumerate(jobs) if i))
    bundle = {"config": asdict(config), "servers": [asdict(server) for server in servers], "jobs": jobs}
    diagnostic = module.diagnose_omissions(bundle, asdict(result))
    summary = {row["job_id"]: row for row in diagnostic["jobs"]}
    for name in ("cpu", "ram", "gpu", "storage"):
        assert not summary[name]["can_insert_without_changes"]
    assert summary["fits"]["can_insert_without_changes"]
    assert {"cpu", "ram_gb", "gpu", "storage_gb", "pinning", "co-location", "anti-affinity"} <= diagnostic["blocking_counts"].keys()
    for candidate in diagnostic["candidates"]:
        if not candidate["feasible_insertion"]:
            continue
        index = next(i for i, job in enumerate(jobs) if job["job_id"] == candidate["job_id"])
        assignment = Assignment(candidate["job_id"], candidate["server_id"], candidate["start_minute"], candidate["end_minute"], index)
        inserted = replace(result, assignments=(*result.assignments, assignment),
                           unscheduled_jobs=tuple(job for job in result.unscheduled_jobs if job.job_id != assignment.job_id))
        assert ScheduleValidator().validate_schedule(inserted, jobs, servers, config).valid
    empty = module.diagnose_omissions(
        {"config": asdict(config), "servers": [asdict(server) for server in servers], "jobs": [jobs[0]]},
        asdict(replace(result, unscheduled_jobs=())))
    assert empty == {"jobs": [], "candidates": [], "blocking_counts": {}}


def test_aggregate_uses_recorded_runs_and_preserves_coverage(repo_root, monkeypatch):
    """Sum recorded diagnostics without inventing runs or losing zero-omission runs.

    Args:
        repo_root: Repository containing the aggregate helper.
        monkeypatch: Fixture substituting controlled per-run diagnostic observations.

    Returns:
        None: Totals reconcile to per-run counts, optional Greedy exclusion works,
            failures are excluded and duplicated runs cannot silently inflate counts.
    """
    spec = importlib.util.spec_from_file_location("evaluation_timeline", repo_root / "evaluation/timeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "diagnose_omissions", lambda bundle, result: {
        "blocking_counts": result, "jobs": [], "candidates": []})
    base = {"status": "ok", "scenario": "a", "variant": "BT", "configuration": "BT"}
    rows = [base | {"result": {"cpu": 3}},
            base | {"variant": "Greedy", "configuration": "Greedy", "result": {"cpu": 2}},
            base | {"scenario": "b", "result": {"cpu": 1, "ram_gb": 4}},
            base | {"scenario": "b", "configuration": "BT+FC", "result": {}},
            base | {"status": "error", "configuration": "failed", "result": {"cpu": 100}}]
    bundles = {"a": {}, "b": {}}
    report = module.aggregate_omissions(bundles, rows)
    assert report["blocking_counts"] == {"cpu": 6, "ram_gb": 4}
    assert report["by_scenario"]["a"] == {"cpu": 5}
    assert len(report["runs"]) == 4
    selected = module.subset_omissions(report, configurations=["BT"])
    assert len(selected["runs"]) == 2
    assert selected["blocking_counts"] == {"cpu": 4, "ram_gb": 4}
    selection = module.subset_omissions(report, scenarios=["a"])
    assert len(selection["runs"]) == 2
    assert selection["blocking_counts"] == {"cpu": 5}
    assert module.aggregate_omissions(bundles, rows, False)["blocking_counts"] == {"cpu": 4, "ram_gb": 4}
    with pytest.raises(ValueError, match="Duplicate"):
        module.aggregate_omissions(bundles, rows + [rows[0]])
