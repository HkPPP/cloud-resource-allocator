"""Generate reproducible, validated full-day scheduling workloads."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import random
from statistics import median

from cloud_scheduler.config import SchedulerConfig
from cloud_scheduler.models import Assignment, Job, Placement, ScheduleResult, Server, UnscheduledJob
from cloud_scheduler.evaluation.validator import ScheduleValidator
from cloud_scheduler.preprocessing import PreparedInstance, preprocess_inputs


PROFILES = ("overloaded", "realistic_daily", "gpu_bottleneck", "tight_windows")
HORIZON = 1440
SLOT = 15
RESOURCE_FIELDS = (
    ("cpu", "cpu_capacity"),
    ("ram_gb", "ram_capacity_gb"),
    ("gpu", "gpu_capacity"),
    ("storage_gb", "storage_capacity_gb"),
)


def make_overloaded_jobs(rng: random.Random, servers: tuple[Server, ...]) -> tuple[list[Job], list[dict]]:
    """Construct a full-capacity witness and competing jobs with flexible windows.

    Args:
        rng: Private seeded generator for partitions, demands, windows and shuffle.
        servers: Six-server inventory with 16 CPU cores and 64 GB RAM per server.

    Returns:
        tuple[list[Job], list[dict]]: Shuffled 100-job input and separate reference
            placements for 72 jobs. Three complementary lanes fill each server;
            lane boundaries differ, providing durations between three and nine hours.
    """
    jobs, reference = [], []
    templates = (((6, 16), (6, 24), (4, 24)),
                 ((8, 16), (4, 24), (4, 24)),
                 ((4, 32), (6, 16), (6, 16)))
    for server in servers:
        demands = rng.choice(templates)
        for lane, (cpu, ram) in enumerate(demands):
            while True:
                cuts = [0, *sorted(rng.sample(range(12, 85), 3)), 96]
                if all(12 <= right - left <= 36 for left, right in zip(cuts, cuts[1:])):
                    break
            for left, right in zip(cuts, cuts[1:]):
                start, end = left * SLOT, right * SLOT
                job_id = f"overloaded-{len(jobs) + 1:03d}"
                jobs.append(Job(
                    job_id, cpu, ram, end - start,
                    gpu=int(server.gpu_capacity > 0 and lane < 2),
                    storage_gb=rng.choice((10, 25, 50)),
                    release_minute=max(0, start - rng.choice((30, 60, 120))),
                    deadline_minute=min(HORIZON, end + rng.choice((30, 60, 120))),
                    required_server_id=server.server_id if len(jobs) in (0, 15, 30, 45, 60) else None,
                ))
                reference.append({"job_id": job_id, "server_id": server.server_id,
                                  "start_minute": start, "end_minute": end})
    for _ in range(28):
        duration = rng.choice((120, 180, 240, 360))
        slack = rng.choice((60, 120, 240))
        release = rng.randrange((HORIZON - duration - slack) // SLOT + 1) * SLOT
        cpu, ram = rng.choice(((4, 16), (6, 24), (8, 16), (4, 32)))
        jobs.append(Job(f"overloaded-{len(jobs) + 1:03d}", cpu, ram, duration,
                        gpu=int(rng.random() < 0.25), storage_gb=rng.choice((10, 25, 50)),
                        release_minute=release, deadline_minute=release + duration + slack))
    rng.shuffle(jobs)
    return jobs, reference


def overloaded_reference(bundle: dict) -> dict:
    """Reproduce and independently validate the separate full-utilization witness.

    Args:
        bundle: Generated overloaded input with seed and matching job order.

    Returns:
        dict: Valid serialized reference ScheduleResult with 72 assignments and
            28 omissions. It demonstrates feasibility, not max-job optimality.

    Raises:
        ValueError: Bundle differs from generation or reference validation fails.
    """
    servers = tuple(Server(**record) for record in bundle["servers"])
    jobs, placements = make_overloaded_jobs(random.Random(bundle["metadata"]["seed"]), servers)
    if [asdict(job) for job in jobs] != bundle["jobs"]:
        raise ValueError("Reference does not match the generated workload.")
    indices = {job.job_id: index for index, job in enumerate(jobs)}
    assigned = {placement["job_id"] for placement in placements}
    result = ScheduleResult(
        "reference", assignments=tuple(Assignment(**placement, input_index=indices[placement["job_id"]])
                                       for placement in placements),
        unscheduled_jobs=tuple(UnscheduledJob(index, job.job_id)
                              for index, job in enumerate(jobs) if job.job_id not in assigned),
        optimality_proven=False,
    )
    config = SchedulerConfig(**(bundle["config"] | {"objectives": tuple(bundle["config"]["objectives"])}))
    validation = ScheduleValidator().validate_schedule(result, bundle["jobs"], servers, config)
    if not validation.valid:
        raise ValueError(f"Reference schedule is invalid: {validation}")
    return asdict(result)


def make_servers(profile: str) -> tuple[Server, ...]:
    """Build a shared inventory, reducing GPU capacity for the GPU profile.

    Args:
        profile: One of the four supported workload names.

    Returns:
        tuple[Server, ...]: Two GPU servers followed by four CPU-only servers;
            every server has 16 CPU cores, 64 GB RAM and 1,000 GB storage.
    """
    gpu_count = 1 if profile == "gpu_bottleneck" else 2
    return tuple(
        Server(f"gpu-{i + 1}", 16, 64, gpu_count, 1000) for i in range(2)
    ) + tuple(Server(f"cpu-{i + 1}", 16, 64, 0, 1000) for i in range(4))


def make_jobs(profile: str, rng: random.Random, servers: tuple[Server, ...]) -> list[Job]:
    """Create 100 jobs with profile-specific demands and legal time windows.

    Args:
        profile: Workload controlling resource mix, arrivals, durations and slack.
        rng: Private seeded generator used for all draws and the final shuffle.
        servers: Inventory used to select compatible pins for five jobs.

    Returns:
        list[Job]: Exactly 100 jobs in a single saved shuffle order; times are
            slot-aligned and each job individually fits at least one server.
    """
    if profile == "overloaded":
        return make_overloaded_jobs(rng, servers)[0]
    jobs = []
    for index in range(100):
        gpu = 0
        if profile == "gpu_bottleneck":
            gpu = int(index < 60)
            cpu, ram = rng.choice(((2, 8), (4, 16), (4, 24)))
            duration = rng.choice((120, 180, 240)) if gpu else rng.choice((30, 60, 90))
            slack = rng.choice((60, 120, 240))
        else:
            cpu, ram = rng.choice(((8, 8), (2, 32), (4, 16), (2, 8)))
            gpu = int(index % 7 == 0)
            if profile == "tight_windows":
                cpu, ram = rng.choice(((12, 16), (4, 48)) if index % 5 == 0
                                      else ((8, 16), (8, 32), (6, 24)))
                duration = rng.choice((30, 60, 90))
                slack = rng.choice((0, 0, 15, 30))
            else:
                duration = rng.choices((30, 60, 120, 240), weights=(35, 35, 20, 10))[0]
                slack = rng.choice((60, 120, 240, 360))

        latest_release_slot = (HORIZON - duration - slack) // SLOT
        if profile == "tight_windows":
            # Five batches spanning the day; each batch contains 20 jobs.
            release_slot = (0, 24, 40, 56, 80)[index // 20]
        elif index < 20:
            # A background population samples all legal release slots.
            release_slot = rng.randint(0, latest_release_slot)
        else:
            # Morning and afternoon peaks, bounded without changing window slack.
            center = rng.choice((36, 60))
            release_slot = max(0, min(latest_release_slot, center + rng.randint(-6, 6)))
        release = release_slot * SLOT
        job = Job(
            job_id=f"{profile}-{index + 1:03d}", cpu=cpu, ram_gb=ram,
            gpu=gpu, storage_gb=rng.choice((10, 25, 50)),
            duration_minutes=duration, release_minute=release,
            deadline_minute=release + duration + slack,
        )
        # A small identical pin fraction; affinity is left to correctness tests
        # so these profiles isolate load, specialization and time flexibility.
        if index % 20 == 0:
            eligible = [server for server in servers if server.supports(job)]
            job = Job(**(asdict(job) | {"required_server_id": rng.choice(eligible).server_id}))
        jobs.append(job)
    rng.shuffle(jobs)
    return jobs


def summarize(prepared: PreparedInstance) -> dict:
    """Measure resource pressure and window flexibility without running a solver.

    Args:
        prepared: Validated instance with resolved windows and initial domains.

    Returns:
        dict: Resource-minute pressure, peak compulsory resource pressure, hourly
            release counts, job mix, window slack, and real domain sizes. Daily
            pressure uses all inventory capacity, including idle periods.
    """
    pressure = {}
    compulsory_pressure = {}
    for demand, capacity in RESOURCE_FIELDS:
        total_capacity = sum(getattr(server, capacity) for server in prepared.servers)
        requested = sum(getattr(job, demand) * job.duration_minutes for job in prepared.jobs)
        pressure[demand] = requested / (total_capacity * HORIZON) if total_capacity else None
        # A job must run in [latest_start, earliest_end), if that interval exists.
        peak = max(
            sum(getattr(job, demand) for job in prepared.jobs
                if job.latest_start() <= minute < job.release_minute + job.duration_minutes)
            for minute in range(0, HORIZON, SLOT)
        )
        compulsory_pressure[demand] = peak / total_capacity if total_capacity else None
    slacks = [job.latest_start() - job.release_minute for job in prepared.jobs]
    domain_sizes = [sum(isinstance(value, Placement) for value in values)
                    for _, values in prepared.domains]
    eligible = {
        job.job_id: [server for server in prepared.servers
                     if server.supports(job)
                     and (job.required_server_id is None or job.required_server_id == server.server_id)]
        for job in prepared.jobs
    }
    large_job_counts = {
        demand: sum(all(getattr(job, demand) > getattr(server, capacity) / 2
                        for server in eligible[job.job_id]) for job in prepared.jobs)
        for demand, capacity in RESOURCE_FIELDS
    }
    large_jobs = sum(
        all(any(getattr(job, demand) > getattr(server, capacity) / 2
                for demand, capacity in RESOURCE_FIELDS) for server in eligible[job.job_id])
        for job in prepared.jobs
    )
    return {
        "daily_resource_pressure": pressure,
        "peak_compulsory_resource_pressure": compulsory_pressure,
        "hourly_release_counts": [sum(job.release_minute // 60 == hour for job in prepared.jobs)
                                  for hour in range(24)],
        "gpu_job_count": sum(job.gpu > 0 for job in prepared.jobs),
        "pinned_job_count": sum(job.required_server_id is not None for job in prepared.jobs),
        "slack_minutes": {"min": min(slacks), "median": median(slacks), "max": max(slacks)},
        "real_domain_sizes": {"min": min(domain_sizes), "median": median(domain_sizes),
                              "max": max(domain_sizes)},
        "jobs_over_half_server_capacity": large_jobs,
        "jobs_over_half_server_capacity_by_resource": large_job_counts,
    }


def generate_scenario(profile: str, seed: int) -> dict:
    """Generate and validate one bundle before it can be written to disk.

    Args:
        profile: Supported workload name.
        seed: Integer seed used independently for this profile.

    Returns:
        dict: JSON-compatible config, servers, shuffled jobs and generation metadata.

    Raises:
        ValueError: Profile is unknown, a job is invalid or has no real placement,
            or a deliberate resource bottleneck was not achieved.
    """
    if profile not in PROFILES:
        raise ValueError(f"Unknown profile: {profile}")
    servers = make_servers(profile)
    jobs = make_jobs(profile, random.Random(seed), servers)
    config = SchedulerConfig(
        horizon_minutes=HORIZON, slot_minutes=SLOT,
        objectives=("max_jobs", "min_wait", "min_active_servers"),
        search_timeout_seconds=30,
    )
    prepared = preprocess_inputs(jobs, servers, config)
    if prepared.invalid_jobs or len(prepared.jobs) != 100:
        raise ValueError(f"Invalid generated jobs: {prepared.invalid_jobs}")
    if any(not any(isinstance(value, Placement) for value in values)
           for _, values in prepared.domains):
        raise ValueError("Every generated job must have an individual legal placement.")
    summary = summarize(prepared)
    if profile == "overloaded" and summary["daily_resource_pressure"]["cpu"] <= 1:
        raise ValueError("Overloaded workload must exceed daily CPU capacity.")
    if profile == "gpu_bottleneck":
        pressure = summary["daily_resource_pressure"]
        if not (pressure["gpu"] > 1 and pressure["cpu"] < 1 and pressure["ram_gb"] < 1):
            raise ValueError("GPU workload must overload GPUs with spare daily CPU/RAM capacity.")
    return {
        "config": asdict(config), "servers": [asdict(server) for server in servers],
        "jobs": [asdict(job) for job in jobs],
        "metadata": {
            "profile": profile, "seed": seed, "generator_version": 3 if profile == "overloaded" else 2,
            "job_count": 100, "shuffle": "once during generation; preserve saved order",
            "relationships": "five compatible pins; no co-location or anti-affinity edges",
            "summary": summary,
            **({"reference_file": "references/overloaded_reference.json",
                "reference_assigned_jobs": 72, "competing_jobs": 28,
                "reference_targets": {"cpu_utilization": 1.0, "ram_utilization": 1.0},
                "reference_is_max_jobs_optimum": False} if profile == "overloaded" else {}),
        },
    }


def main() -> None:
    """Write all four bundles to an explicit or repository-relative destination.

    Args:
        None. Reads --output-dir and --seed from the command line.

    Returns:
        None: Writes UTF-8 JSON with LF newlines and prints pressure summaries.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path,
                        default=Path(__file__).resolve().parents[1] / "data" / "scenarios")
    parser.add_argument("--seed", type=int, default=20261129)
    args = parser.parse_args()
    # Build all bundles before writing, so validation failures leave existing files alone.
    bundles = [(profile, generate_scenario(profile, args.seed + index))
               for index, profile in enumerate(PROFILES)]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    reference = overloaded_reference(dict(bundles)["overloaded"])
    reference_path = args.output_dir / "references" / "overloaded_reference.json"
    reference_path.parent.mkdir(parents=True, exist_ok=True)
    with reference_path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(reference, indent=2, allow_nan=False) + "\n")
    for profile, bundle in bundles:
        path = args.output_dir / f"{profile}.json"
        with path.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(bundle, indent=2, allow_nan=False) + "\n")
        pressure = bundle["metadata"]["summary"]["daily_resource_pressure"]
        print(f"{profile}: 100 valid jobs; CPU pressure={pressure['cpu']:.2f}, "
              f"GPU pressure={pressure['gpu']:.2f}; {path}")


if __name__ == "__main__":
    main()
