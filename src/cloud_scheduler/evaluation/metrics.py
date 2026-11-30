"""Measured metrics contracts; no fabricated values or benchmarks."""
from dataclasses import dataclass
from fractions import Fraction
from typing import Sequence, cast
from ..config import SchedulerConfig
from ..models import Job, ScheduleResult, Server

@dataclass(frozen=True)
class MetricsReport:
    """Rates/utilizations are fractions in [0,1], not percentages.

    Completion denominator is valid submissions. None denotes undefined completion
    (no valid jobs), waiting (no scheduled jobs), or utilization (zero capacity).
    Per-run timed_out is a boolean; timeout_rate is aggregated by benchmarks.
    Phase timings are in milliseconds. None denotes an unreported phase.
    """
    completion_rate: float | None
    average_waiting_minutes: float | None
    unscheduled_count: int
    invalid_count: int
    cpu_utilization: float | None
    ram_utilization: float | None
    gpu_utilization: float | None
    storage_utilization: float | None
    runtime_ms: float
    search_nodes: int
    timed_out: bool
    optimality_proven: bool
    bounds_ms: float | None = None
    propagation_ms: float | None = None

class MetricsCalculator:
    """Calculate quality/utilization only after independent schedule validation."""

    def calculate(self, result: ScheduleResult, jobs: Sequence[Job], servers: Sequence[Server], config: SchedulerConfig) -> MetricsReport:
        """Use valid resolved jobs (excluding INVALID records) for quality metrics.

        Utilization is sum(demand * assigned duration) / sum(capacity * horizon)
        for each resource, including idle horizon minutes. Wait averages scheduled
        jobs only. Preserve runtime, search nodes, proof status and reported phase timings.
        Empty/zero-denominator values follow MetricsReport's None convention.
        Do not round internally; report formatting may convert fractions to percent.

        Args:
            result: Independently validated ScheduleResult whose assignments, indexed
                classifications and performance fields are used to compute metrics.
            jobs: Resolved valid submitted jobs only, including valid unscheduled jobs
                but excluding INVALID records; their count is the completion
                denominator.
            servers: Server inventory in original input order; an empty inventory is
                permitted.
            config: Scheduling settings defining the integer-minute horizon, slot
                resolution and solver options.

        Returns:
            MetricsReport: Quality and full-horizon utilization fractions plus copied
                runtime, node, timeout and proof fields. Undefined denominators produce
                None, not zero.

        Raises:
            ValueError: An assignment refers to a job absent from the valid input.
        """
        job_map = {job.job_id: job for job in jobs}
        if any(a.job_id not in job_map for a in result.assignments):
            raise ValueError("Assignments must refer to the supplied valid jobs.")
        count = len(result.assignments)
        wait = sum(a.start_minute - job_map[a.job_id].release_minute
                   for a in result.assignments)
        utilizations = []
        for demand_field, capacity_field in (
            ("cpu", "cpu_capacity"), ("ram_gb", "ram_capacity_gb"),
            ("gpu", "gpu_capacity"), ("storage_gb", "storage_capacity_gb"),
        ):
            used = sum((Fraction(str(getattr(job_map[a.job_id], demand_field)))
                        * (a.end_minute - a.start_minute) for a in result.assignments),
                       Fraction())
            available = sum((Fraction(str(getattr(server, capacity_field)))
                             * config.horizon_minutes for server in servers), Fraction())
            utilizations.append(float(used / available) if available else None)
        return MetricsReport(
            completion_rate=count / len(jobs) if jobs else None,
            average_waiting_minutes=wait / count if count else None,
            unscheduled_count=len(result.unscheduled_jobs),
            invalid_count=len(result.invalid_jobs),
            cpu_utilization=utilizations[0], ram_utilization=utilizations[1],
            gpu_utilization=utilizations[2], storage_utilization=utilizations[3],
            runtime_ms=result.runtime_ms, search_nodes=result.search_nodes,
            timed_out=result.timed_out, optimality_proven=result.optimality_proven,
            bounds_ms=cast(float | None, result.statistics.get("bounds_ms")),
            propagation_ms=cast(float | None, result.statistics.get("propagation_ms")),
        )
