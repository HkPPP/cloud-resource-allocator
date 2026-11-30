"""Check reproducible workloads, independent feasibility and intended pressure."""
import json
import subprocess
import sys

from cloud_scheduler.config import SchedulerConfig
from cloud_scheduler.models import Placement, Server
from cloud_scheduler.preprocessing import preprocess_inputs
from cloud_scheduler.schedulers.greedy import GreedyScheduler
from cloud_scheduler.models import Assignment, ScheduleResult, UnscheduledJob
from cloud_scheduler.evaluation.validator import ScheduleValidator


def test_generated_workloads_are_reproducible_and_valid(repo_root, tmp_path):
    """Generate twice, compare committed bundles and validate workload properties.

    Args:
        repo_root: Repository root containing the generator and saved scenarios.
        tmp_path: Isolated output directories, including a path with spaces.

    Returns:
        None: Assertions verify deterministic bytes, individually feasible jobs,
            deliberate bottlenecks and independently validated Greedy schedules.
    """
    outputs = [tmp_path / "first output", tmp_path / "second output"]
    for output in outputs:
        subprocess.run(
            [sys.executable, str(repo_root / "scripts/generate_scenarios.py"),
             "--output-dir", str(output)],
            cwd=tmp_path, check=True, capture_output=True, text=True,
        )
    names = {"overloaded", "realistic_daily", "gpu_bottleneck", "tight_windows"}
    assert {path.stem for path in outputs[0].glob("*.json")} == names
    for name in names:
        filename = f"{name}.json"
        content = (outputs[0] / filename).read_bytes()
        assert content == (outputs[1] / filename).read_bytes()
        assert content == (repo_root / "data/scenarios" / filename).read_bytes()
        assert b"\r\n" not in content
        bundle = json.loads(content)
        config = SchedulerConfig(**(bundle["config"] | {
            "objectives": tuple(bundle["config"]["objectives"]),
        }))
        servers = tuple(Server(**record) for record in bundle["servers"])
        prepared = preprocess_inputs(bundle["jobs"], servers, config)
        assert len(prepared.jobs) == 100
        assert not prepared.invalid_jobs
        assert all(any(isinstance(value, Placement) for value in values)
                   for _, values in prepared.domains)
        assert config.horizon_minutes == 1440 and config.slot_minutes == 15
        assert all(0 <= job.release_minute < job.deadline_minute <= 1440
                   for job in prepared.jobs)
        assert sum(job.required_server_id is not None for job in prepared.jobs) == 5
        assert [job.job_id for job in prepared.jobs] != sorted(job.job_id for job in prepared.jobs)
        summary = bundle["metadata"]["summary"]
        assert sum(summary["hourly_release_counts"]) == 100
        pressure = summary["daily_resource_pressure"]
        large_count = sum(job.cpu > 8 or job.ram_gb > 32 for job in prepared.jobs)
        if name == "tight_windows":
            assert large_count == 20
            assert summary["jobs_over_half_server_capacity"] == 20
        else:
            assert large_count == 0
        if name == "overloaded":
            assert pressure["cpu"] > 1
            assert large_count == 0
            assert all(sum(isinstance(value, Placement) for value in values) > 1
                       for _, values in prepared.domains)
            reference_path = outputs[0] / bundle["metadata"]["reference_file"]
            assert reference_path.read_bytes() == (outputs[1] / bundle["metadata"]["reference_file"]).read_bytes()
            assert reference_path.read_bytes() == (repo_root / "data/scenarios" / bundle["metadata"]["reference_file"]).read_bytes()
            reference = json.loads(reference_path.read_bytes())
            result = ScheduleResult(**(reference | {
                "assignments": tuple(Assignment(**row) for row in reference["assignments"]),
                "unscheduled_jobs": tuple(UnscheduledJob(**row) for row in reference["unscheduled_jobs"]),
                "invalid_jobs": (),
            }))
            assert len(result.assignments) == 72 and len(result.unscheduled_jobs) == 28
            assert not result.optimality_proven
            assert ScheduleValidator().validate_schedule(result, bundle["jobs"], servers, config).valid
            job_map = {job.job_id: job for job in prepared.jobs}
            for minute in range(0, 1440, 15):
                for server in servers:
                    running = [job_map[assignment.job_id] for assignment in result.assignments
                               if assignment.server_id == server.server_id
                               and assignment.start_minute <= minute < assignment.end_minute]
                    assert sum(job.cpu for job in running) == server.cpu_capacity
                    assert sum(job.ram_gb for job in running) == server.ram_capacity_gb
        elif name == "gpu_bottleneck":
            assert summary["jobs_over_half_server_capacity"] == 60
            assert summary["gpu_job_count"] == 60
            assert pressure["gpu"] > 1
            assert pressure["cpu"] < 1 and pressure["ram_gb"] < 1
        elif name == "tight_windows":
            assert summary["slack_minutes"]["max"] <= 30
            assert summary["peak_compulsory_resource_pressure"]["cpu"] > 1
            assert len({job.release_minute for job in prepared.jobs}) == 5
        else:
            assert pressure["cpu"] < 1
            assert sum(count > 0 for count in summary["hourly_release_counts"]) >= 8
        # schedule() runs the independent validator before returning.
        result = GreedyScheduler().schedule(bundle["jobs"], servers, config)
        assert not result.invalid_jobs
        assert len(result.assignments) + len(result.unscheduled_jobs) == 100
        if name == "overloaded":
            import random
            assert len(result.assignments) < 72
            for seed in range(5):
                shuffled = list(bundle["jobs"])
                random.Random(seed).shuffle(shuffled)
                baseline = GreedyScheduler().schedule(shuffled, servers, config)
                assert len(baseline.assignments) < 72
