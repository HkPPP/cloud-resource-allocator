"""Benchmark execution and performance aggregation contracts."""
from dataclasses import dataclass, replace
from time import perf_counter
from typing import Sequence
from ..preprocessing import PreparedInstance
from ..models import Job, RawJob
from ..schedulers.base import BaseScheduler
from .metrics import MetricsCalculator, MetricsReport
from .validator import ScheduleValidator, _normalize_submissions

@dataclass(frozen=True)
class BenchmarkReport:
    """Per-run reports and aggregate timed-out-runs / total-runs; None if empty."""
    runs: tuple[MetricsReport, ...]
    timeout_rate: float | None

class BenchmarkRunner:
    """Share immutable preparation and isolate all mutable state between runs."""

    def run(self, schedulers: Sequence[BaseScheduler], prepared: PreparedInstance, repetitions: int = 1, *, submissions: Sequence[RawJob] | None = None) -> BenchmarkReport:
        """Measure each solve with a monotonic clock; exclude shared preparation.

        Reject repetitions < 1; independently validate each result before metrics.
        Preserve solver configuration fairness, report actual observations only,
        and aggregate boolean timeouts over all completed benchmark attempts.
        Correctness tests must not assert machine-specific timing thresholds.

        Args:
            schedulers: Scheduler instances to benchmark in sequence; each run receives
                private mutable state. Empty sequences produce an empty report.
            prepared: Immutable normalized input containing valid jobs, servers,
                configuration, initial domains, indexed errors and original submission
                identities.
            repetitions: Positive number of measured solve calls per scheduler; shared
                preprocessing is excluded from solve timing.
            submissions: Original raw records matching prepared input, required when
                preprocessing found invalid submissions. With all-valid input, omitted
                context is reconstructed from the prepared jobs and input indices.

        Returns:
            BenchmarkReport: Independently validated per-run metrics and timed-out-run
                fraction; empty schedulers yield empty runs and timeout_rate=None.

        Raises:
            ValueError: repetitions is not a positive integer, original submissions
                are missing for an instance with invalid
                records, identity accounting is inconsistent, or a solver result fails
                independent validation.
        """
        if isinstance(repetitions, bool) or not isinstance(repetitions, int) or repetitions < 1:
            raise ValueError("repetitions must be a positive integer.")
        if not schedulers:
            return BenchmarkReport((), None)
        if submissions is None:
            if prepared.invalid_jobs:
                raise ValueError("Original submissions are required to benchmark invalid records.")
            records = [None] * prepared.submitted_count
            job_map = {job.job_id: job for job in prepared.jobs}
            for job_id, index in prepared.input_indices:
                if (isinstance(index, bool) or not isinstance(index, int)
                        or not 0 <= index < len(records) or records[index] is not None
                        or job_id not in job_map):
                    raise ValueError("Prepared input indices are inconsistent.")
                records[index] = job_map[job_id]
            if any(record is None for record in records) or len(job_map) != len(records):
                raise ValueError("Prepared input indices do not cover every submission.")
            submissions = tuple(records)
        elif len(submissions) != prepared.submitted_count:
            raise ValueError("Original submissions must match the prepared input count.")

        prepared.config.validate()
        checked, invalid = _normalize_submissions(submissions, prepared.servers, prepared.config)
        expected_indices = tuple((job.job_id, index) for index, job in enumerate(checked)
                                 if isinstance(job, Job))
        expected_jobs = tuple(job for job in checked if isinstance(job, Job))
        expected_errors = tuple((e.input_index, e.job_id, e.error_codes) for e in invalid)
        supplied_errors = tuple((e.input_index, e.job_id, e.error_codes)
                                for e in prepared.invalid_jobs)
        if (expected_jobs != prepared.jobs or expected_indices != prepared.input_indices
                or expected_errors != supplied_errors):
            raise ValueError("Original submissions do not match the prepared instance.")

        validator = ScheduleValidator()
        calculator = MetricsCalculator()
        runs = []
        for scheduler in schedulers:
            for _ in range(repetitions):
                started = perf_counter()
                result = scheduler.solve(prepared)
                elapsed_ms = (perf_counter() - started) * 1000
                report = validator.validate_schedule(
                    result, submissions, prepared.servers, prepared.config)
                if not report.valid:
                    raise ValueError("Invalid benchmark schedule: " + "; ".join(
                        (*report.errors, *report.constraint_violations)))
                result = replace(result, runtime_ms=elapsed_ms,
                                 statistics={**result.statistics, "timing_scope": "solve"})
                runs.append(calculator.calculate(
                    result, prepared.jobs, prepared.servers, prepared.config))
        return BenchmarkReport(tuple(runs), sum(run.timed_out for run in runs) / len(runs))
