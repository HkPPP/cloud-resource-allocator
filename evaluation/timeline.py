"""Reconstruct final schedule timelines and resource snapshots from saved results."""
from decimal import Decimal
from collections import Counter


RESOURCES = {"cpu": "cpu_capacity", "ram_gb": "ram_capacity_gb",
             "gpu": "gpu_capacity", "storage_gb": "storage_capacity_gb"}


def build_timeline(bundle: dict, result: dict) -> tuple[list[dict], list[dict]]:
    """Describe all jobs and rebuild per-server usage for each scheduling slot.

    Args:
        bundle: Original config, servers and jobs matching the validated result.
        result: Serialized ScheduleResult including assignments and omissions.

    Returns:
        tuple[list[dict], list[dict]]: Job records with final classification and
            execution/window bounds, followed by per-slot server resource records.
            Remaining resources include all four units and use decimal accounting.

    Raises:
        ValueError: Result lacks exact job accounting or reconstructed usage exceeds
            a server capacity; inspect the independent validation report first.
    """
    assignments = {assignment["job_id"]: assignment for assignment in result["assignments"]}
    omitted = {job["job_id"] for job in result["unscheduled_jobs"]}
    job_ids = {job["job_id"] for job in bundle["jobs"]}
    if (result.get("invalid_jobs") or assignments.keys() & omitted
            or assignments.keys() | omitted != job_ids
            or len(assignments) != len(result["assignments"])
            or len(omitted) != len(result["unscheduled_jobs"])):
        raise ValueError("Timeline requires exact accounting for valid workload jobs.")
    config = bundle["config"]
    jobs = []
    for job in bundle["jobs"]:
        assignment = assignments.get(job["job_id"])
        deadline = job.get("deadline_minute")
        if deadline is None:
            deadline = config["horizon_minutes"]
        jobs.append({
            "job_id": job["job_id"], "status": "scheduled" if assignment else "omitted",
            "server_id": assignment["server_id"] if assignment else None,
            "start_minute": assignment["start_minute"] if assignment else None,
            "end_minute": assignment["end_minute"] if assignment else None,
            "release_minute": job.get("release_minute", 0), "deadline_minute": deadline,
            "latest_start_minute": deadline - job["duration_minutes"],
            "duration_minutes": job["duration_minutes"],
            **{name: job.get(name, 0) for name in RESOURCES},
        })
    usage = []
    for minute in range(0, config["horizon_minutes"], config["slot_minutes"]):
        for server in bundle["servers"]:
            running = [job for job in jobs if job["server_id"] == server["server_id"]
                       and job["start_minute"] <= minute < job["end_minute"]]
            record = {"slot_start_minute": minute,
                      "slot_end_minute": minute + config["slot_minutes"],
                      "server_id": server["server_id"],
                      "running_job_ids": ", ".join(job["job_id"] for job in running)}
            for resource, capacity_field in RESOURCES.items():
                used = sum((Decimal(str(job[resource])) for job in running), Decimal(0))
                capacity = Decimal(str(server.get(capacity_field, 0)))
                if used > capacity:
                    raise ValueError(f"Resource overflow on {server['server_id']} at {minute}: {resource}")
                record[f"used_{resource}"] = float(used)
                record[f"remaining_{resource}"] = float(capacity - used)
            usage.append(record)
    return jobs, usage


def job_snapshot(jobs: list[dict], minute: int, horizon: int) -> list[dict]:
    """Classify each job at a chosen minute within the returned final schedule.

    Args:
        jobs: Job records returned by build_timeline.
        minute: Integer minute within the half-open scheduling horizon.
        horizon: Positive horizon length in minutes.

    Returns:
        list[dict]: Detached records with snapshot_status distinguishing running,
            finished, waiting, not released and globally omitted jobs. An open
            start window does not imply an omitted job currently fits resources.

    Raises:
        ValueError: Minute is not an integer in the scheduling horizon.
    """
    if isinstance(minute, bool) or not isinstance(minute, int) or not 0 <= minute < horizon:
        raise ValueError("Snapshot minute must be an integer inside the horizon.")
    rows = []
    for job in jobs:
        if job["status"] == "omitted":
            status = ("omitted: not released" if minute < job["release_minute"] else
                      "omitted: start window open" if minute <= job["latest_start_minute"] else
                      "omitted: past latest start")
        elif minute >= job["end_minute"]:
            status = "finished"
        elif minute >= job["start_minute"]:
            status = "running"
        elif minute >= job["release_minute"]:
            status = "waiting for scheduled start"
        else:
            status = "not released"
        rows.append(job | {"snapshot_status": status})
    return rows


def diagnose_omissions(bundle: dict, result: dict) -> dict:
    """Scan omitted jobs against a fixed returned schedule without moving other jobs.

    Args:
        bundle: Matching validated workload, with resource demands and relationships.
        result: Serialized independently validated final scheduling result.

    Returns:
        dict: Per-job summaries, every server/start candidate with rejection reasons,
            and candidate-level rejection counts. Feasible insertions are individual
            alternatives, not a jointly feasible set. Resource reasons are evaluated
            only after pinning, hardware and assigned-neighbor relationships pass.
            Failure to insert directly does not prove global impossibility.
    """
    _, usage = build_timeline(bundle, result)
    config = bundle["config"]
    step, horizon = config["slot_minutes"], config["horizon_minutes"]
    slots = {(row["server_id"], row["slot_start_minute"]): row for row in usage}
    jobs = {job["job_id"]: job for job in bundle["jobs"]}
    assignments = {row["job_id"]: row for row in result["assignments"]}
    candidates, summaries = [], []
    reason_counts = Counter()
    for omitted in result["unscheduled_jobs"]:
        job = jobs[omitted["job_id"]]
        release = job.get("release_minute", 0)
        deadline = job.get("deadline_minute")
        latest = min(horizon, deadline if deadline is not None else horizon) - job["duration_minutes"]
        starts = range(max(0, (release + step - 1) // step * step), latest + 1, step)
        feasible, counts = [], Counter()
        tested = 0
        for start in starts:
            for server in bundle["servers"]:
                tested += 1
                reasons = []
                server_id = server["server_id"]
                if job.get("required_server_id") not in (None, server_id):
                    reasons.append("pinning")
                if any(Decimal(str(job.get(resource, 0))) > Decimal(str(server.get(capacity, 0)))
                       for resource, capacity in RESOURCES.items()):
                    reasons.append("Job exceeds server capacity")
                for other_id, assignment in assignments.items():
                    other = jobs[other_id]
                    if ((other_id in job.get("same_server_as", ())
                         or job["job_id"] in other.get("same_server_as", ()))
                            and assignment["server_id"] != server_id):
                        reasons.append("co-location")
                    if ((other_id in job.get("different_server_from", ())
                         or job["job_id"] in other.get("different_server_from", ()))
                            and assignment["server_id"] == server_id):
                        reasons.append("anti-affinity")
                if not reasons:
                    for resource in RESOURCES:
                        demand = Decimal(str(job.get(resource, 0)))
                        if any(demand > Decimal(str(slots[(server_id, minute)][f"remaining_{resource}"]))
                               for minute in range(start, start + job["duration_minutes"], step)):
                            reasons.append(resource)
                reasons = sorted(set(reasons))
                counts.update(reasons)
                record = {"job_id": job["job_id"], "server_id": server_id,
                          "start_minute": start, "end_minute": start + job["duration_minutes"],
                          "feasible_insertion": not reasons,
                          "blocking_reasons": "; ".join(reasons)}
                candidates.append(record)
                if not reasons:
                    feasible.append(record)
        reason_counts.update(counts)
        earliest = feasible[0] if feasible else {}
        summaries.append({
            "job_id": job["job_id"], "release_minute": release,
            "latest_start_minute": latest, "duration_minutes": job["duration_minutes"],
            "candidate_count": tested, "feasible_placement_count": len(feasible),
            "can_insert_without_changes": bool(feasible),
            "example_server": earliest.get("server_id"), "example_start": earliest.get("start_minute"),
            "diagnosis": ("direct insertion possible" if feasible else
                          "no legal start within horizon" if not starts else
                          "blocked with current assignments fixed"),
            "blocking_candidate_counts": "; ".join(f"{name}: {count}" for name, count in sorted(counts.items())),
        })
    return {"jobs": summaries, "candidates": candidates,
            "blocking_counts": dict(reason_counts)}


def aggregate_omissions(bundles: dict, observations: list[dict], include_greedy: bool = True) -> dict:
    """Combine omission diagnostics across the actual recorded configurations.

    Args:
        bundles: Scenario-name-to-original-workload mapping, checked against hashes.
        observations: Saved experiment rows; only independently valid results count.
        include_greedy: Include Greedy as well as the recorded CSP configurations.

    Returns:
        dict: Total and per-scenario candidate rejection counts, per-run coverage
            and per-job diagnostics. Runs with no omissions still count in coverage.
            Unrecorded scenario/configuration combinations are never synthesized.

    Raises:
        ValueError: A scenario/configuration pair occurs more than once, which would
            silently double-count a single-run experiment.
    """
    totals, by_scenario = Counter(), {}
    runs, jobs, seen = [], [], set()
    for row in observations:
        if row["status"] != "ok" or (not include_greedy and row["variant"] == "Greedy"):
            continue
        identity = (row["scenario"], row["configuration"])
        if identity in seen:
            raise ValueError(f"Duplicate recorded configuration: {identity}")
        seen.add(identity)
        diagnostic = diagnose_omissions(bundles[row["scenario"]], row["result"])
        totals.update(diagnostic["blocking_counts"])
        by_scenario.setdefault(row["scenario"], Counter()).update(diagnostic["blocking_counts"])
        runs.append({"scenario": row["scenario"], "configuration": row["configuration"],
                     "variant": row["variant"], "omitted_jobs": len(diagnostic["jobs"]),
                     "individually_insertable_jobs": sum(job["can_insert_without_changes"] for job in diagnostic["jobs"]),
                     "tested_candidates": len(diagnostic["candidates"]),
                     "rejected_candidates": sum(not candidate["feasible_insertion"] for candidate in diagnostic["candidates"]),
                     "blocking_counts": diagnostic["blocking_counts"]})
        jobs.extend(job | {"scenario": row["scenario"], "configuration": row["configuration"]}
                    for job in diagnostic["jobs"])
    return {"blocking_counts": dict(totals),
            "by_scenario": {name: dict(counts) for name, counts in by_scenario.items()},
            "runs": runs, "jobs": jobs}


def subset_omissions(diagnostics: dict, configurations=None, scenarios=None) -> dict:
    """Recompute totals for an explicit subset of already diagnosed runs.

    Args:
        diagnostics: Aggregate omission diagnostics with per-run reason counts.
        configurations: Allowed full configuration IDs, or None for all.
        scenarios: Allowed scenario names, or None for all.

    Returns:
        dict: Reconciled totals and job/run coverage for the selected observations.
            Distinct objective orders stay separate, including zero-omission runs.
    """
    runs = [run for run in diagnostics["runs"]
            if (configurations is None or run["configuration"] in configurations)
            and (scenarios is None or run["scenario"] in scenarios)]
    identities = {(run["scenario"], run["configuration"]) for run in runs}
    total, by_scenario = Counter(), {}
    for run in runs:
        total.update(run["blocking_counts"])
        by_scenario.setdefault(run["scenario"], Counter()).update(run["blocking_counts"])
    return {"blocking_counts": dict(total),
            "by_scenario": {name: dict(counts) for name, counts in by_scenario.items()},
            "runs": runs,
            "jobs": [job for job in diagnostics["jobs"]
                     if (job["scenario"], job["configuration"]) in identities]}
