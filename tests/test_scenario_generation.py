"""Check reproducible workloads, independent feasibility and intended pressure."""
import json
import subprocess
import sys

from cloud_scheduler.config import SchedulerConfig
from cloud_scheduler.models import Placement, Server
from cloud_scheduler.preprocessing import preprocess_inputs
from cloud_scheduler.schedulers.greedy import GreedyScheduler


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
        if name == "overloaded":
            assert pressure["cpu"] > 1
        elif name == "gpu_bottleneck":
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
