"""Independent validation; must never consult ScheduleState or its resource arrays."""
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from math import isfinite
from typing import Mapping, Sequence
from ..config import SchedulerConfig
from ..models import Assignment, InvalidJob, Job, RawJob, ScheduleResult, Server, UnscheduledJob
from ..preprocessing import validate_jobs, validate_references, validate_servers

@dataclass(frozen=True)
class ValidationReport:
    """valid iff both collections are empty.

    errors contain structural/status/identity errors; constraint_violations contain
    time, capacity, pinning and relationship violations, with job/server context.
    """
    valid: bool
    errors: tuple[str, ...] = ()
    constraint_violations: tuple[str, ...] = ()

class ScheduleValidator:
    """Rebuild usage from final assignments, independently of scheduler state.

    validate_schedule is the full raw-input boundary: it rechecks request validity
    and passes normalized jobs to the component checks. Component methods can be
    used separately with already validated job definitions; they do not each repeat
    all configuration, inventory and per-record validation.
    """

    def validate_schedule(self, result: ScheduleResult, jobs: Sequence[RawJob], servers: Sequence[Server], config: SchedulerConfig) -> ValidationReport:
        """Combine all checks, collecting errors rather than failing at first issue.

        Independently inspect raw submissions and indexed classification. Never
        trust claimed INVALID status to excuse a valid job or misreported errors.
        Invalid global inventory/config raises ValueError; malformed output becomes
        a report. Resource reconstruction must not use the scheduler's tracker.

        Args:
            result: Final ScheduleResult containing indexed classifications, assignments
                and performance fields. Validation methods treat it as untrusted output.
            jobs: Original submissions in input order, including raw malformed records.
                Per-record identity is the zero-based position in this sequence.
            servers: Server inventory in original input order; an empty inventory is
                permitted.
            config: Scheduling settings defining the integer-minute horizon, slot
                resolution and solver options.

        Returns:
            ValidationReport: Combined structural errors and hard-constraint violations.
                valid is True exactly when both collections are empty.

        Raises:
            ValueError: Global configuration or server inventory is invalid.
        """
        config.validate()
        inventory = validate_servers(servers)
        if not isinstance(result, ScheduleResult):
            return ValidationReport(False, ("Result must be a ScheduleResult.",))
        checked_jobs, expected_invalid = _normalize_submissions(jobs, inventory, config)
        errors = list(self.validate_status_accounting(result, jobs))
        errors.extend(self.validate_assignments(result, checked_jobs, inventory))
        expected = {record.input_index: record for record in expected_invalid}
        for field in ("assignments", "unscheduled_jobs", "invalid_jobs"):
            for record in _records(result, field):
                index = getattr(record, "input_index", None)
                if not _integer(index) or not 0 <= index < len(jobs):
                    continue
                identified_invalid = expected.get(index)
                if field == "invalid_jobs":
                    if identified_invalid is None:
                        errors.append(f"Submission {index} is valid but classified INVALID.")
                    elif isinstance(record, InvalidJob):
                        if (not _strings(record.error_codes)
                                or set(record.error_codes) != set(identified_invalid.error_codes)):
                            errors.append(f"Submission {index} has incorrect invalid error codes.")
                elif identified_invalid is not None:
                    errors.append(f"Invalid submission {index} was classified as {field}.")
        if not isinstance(result.algorithm, str) or not result.algorithm:
            errors.append("Algorithm name must be a nonempty string.")
        if (isinstance(result.runtime_ms, bool) or not isinstance(result.runtime_ms, (int, float))
                or result.runtime_ms < 0
                or isinstance(result.runtime_ms, float) and not isfinite(result.runtime_ms)):
            errors.append("Runtime must be a nonnegative finite number.")
        if not _integer(result.search_nodes) or result.search_nodes < 0:
            errors.append("Search nodes must be a nonnegative integer.")
        if not isinstance(result.timed_out, bool) or not isinstance(result.optimality_proven, bool):
            errors.append("Timeout and optimality flags must be booleans.")
        if result.timed_out and result.optimality_proven:
            errors.append("A timed-out result cannot claim proven optimality.")
        if not isinstance(result.statistics, Mapping):
            errors.append("Algorithm statistics must be a mapping.")
        elif any(not isinstance(key, str) or not isinstance(value, (str, int, float, bool))
                 or isinstance(value, float) and not isfinite(value)
                 for key, value in result.statistics.items()):
            errors.append("Algorithm statistics need string keys and finite scalar values.")
        violations = (
            self.validate_time_constraints(result, checked_jobs, config)
            + self.validate_resource_usage(result, checked_jobs, inventory, config)
            + self.validate_placement_constraints(result, checked_jobs)
        )
        return ValidationReport(not errors and not violations, tuple(errors), violations)

    def validate_assignments(self, result: ScheduleResult, jobs: Sequence[RawJob], servers: Sequence[Server]) -> tuple[str, ...]:
        """Find unknown IDs, duplicate assignments, mismatched input indices and
        wrong end-start durations; no assignment may refer to an invalid job.
        Return structural errors with record context; do not mutate result.

        Args:
            result: Final ScheduleResult containing indexed classifications, assignments
                and performance fields. Validation methods treat it as untrusted output.
            jobs: Original submissions in input order, including raw malformed records.
                Per-record identity is the zero-based position in this sequence.
            servers: Server inventory in original input order; an empty inventory is
                permitted.

        Returns:
            tuple[str, ...]: Contextual structural assignment errors; empty when IDs,
                indices, uniqueness and durations are correct.

        """
        errors = []
        job_map = _job_lookup(jobs)
        server_ids = {server.server_id for server in servers}
        seen = set()
        for record in _records(result, "assignments"):
            if not isinstance(record, Assignment):
                errors.append("Assignment entries must be Assignment records.")
                continue
            if not isinstance(record.job_id, str) or record.job_id not in job_map:
                errors.append(f"Assignment references unknown or invalid job {record.job_id!r}.")
                continue
            if record.job_id in seen:
                errors.append(f"Duplicate assignment for job {record.job_id!r}.")
            seen.add(record.job_id)
            if not isinstance(record.server_id, str) or record.server_id not in server_ids:
                errors.append(f"Unknown assignment server {record.server_id!r}.")
            if (not _integer(record.input_index) or not 0 <= record.input_index < len(jobs)
                    or _submission_id(jobs[record.input_index]) != record.job_id):
                errors.append(f"Assignment {record.job_id!r} has an incorrect input index.")
            if (not _integer(record.start_minute) or not _integer(record.end_minute)
                    or record.end_minute - record.start_minute != job_map[record.job_id].duration_minutes):
                errors.append(f"Assignment {record.job_id!r} has an incorrect duration.")
        return tuple(errors)

    def validate_resource_usage(self, result: ScheduleResult, jobs: Sequence[RawJob], servers: Sequence[Server], config: SchedulerConfig) -> tuple[str, ...]:
        """Reconstruct each resource independently from assignment intervals.
        Sweep events or fresh arrays; release before acquire at equal endpoints.
        Return every cumulative overflow with server/time/resource context.

        Args:
            result: Final ScheduleResult containing indexed classifications, assignments
                and performance fields. Validation methods treat it as untrusted output.
            jobs: Original submissions in input order, including raw malformed records.
                Per-record identity is the zero-based position in this sequence.
            servers: Server inventory in original input order; an empty inventory is
                permitted.
            config: Scheduling settings defining the integer-minute horizon, slot
                resolution and solver options.

        Returns:
            tuple[str, ...]: Independently reconstructed capacity violations with
                server, time and resource context; empty when every cumulative sum fits.

        """
        violations = []
        job_map = _job_lookup(jobs)
        for server in servers:
            events = {}
            for position, record in enumerate(_assignments(result)):
                if (record.server_id != server.server_id or record.job_id not in job_map
                        or not _integer(record.start_minute) or not _integer(record.end_minute)
                        or not 0 <= record.start_minute < record.end_minute <= config.horizon_minutes):
                    continue
                events.setdefault(record.start_minute, []).append((True, position, job_map[record.job_id]))
                events.setdefault(record.end_minute, []).append((False, position, job_map[record.job_id]))
            active = {}
            for minute, changes in sorted(events.items()):
                # Half-open intervals release ending jobs before acquiring new jobs.
                for starting, position, job in changes:
                    if not starting:
                        active.pop(position, None)
                for starting, position, job in changes:
                    if starting:
                        active[position] = job
                for demand, capacity in (("cpu", "cpu_capacity"), ("ram_gb", "ram_capacity_gb"),
                                         ("gpu", "gpu_capacity"), ("storage_gb", "storage_capacity_gb")):
                    total = sum((Fraction(str(getattr(job, demand))) for job in active.values()), Fraction())
                    if total > Fraction(str(getattr(server, capacity))):
                        violations.append(f"Server {server.server_id!r} exceeds {demand} capacity at minute {minute}.")
        return tuple(violations)

    def validate_time_constraints(self, result: ScheduleResult, jobs: Sequence[RawJob], config: SchedulerConfig) -> tuple[str, ...]:
        """Check integer aligned starts/ends, duration, release/deadline and horizon.
        Interpret default deadlines from config and half-open intervals exactly.

        Args:
            result: Final ScheduleResult containing indexed classifications, assignments
                and performance fields. Validation methods treat it as untrusted output.
            jobs: Original submissions in input order, including raw malformed records.
                Per-record identity is the zero-based position in this sequence.
            config: Scheduling settings defining the integer-minute horizon, slot
                resolution and solver options.

        Returns:
            tuple[str, ...]: Violations of integer alignment, duration, release,
                deadline or horizon bounds; empty when all intervals are valid.

        """
        violations = []
        job_map = _job_lookup(jobs)
        for record in _assignments(result):
            job = job_map.get(record.job_id)
            if job is None:
                continue
            start, end = record.start_minute, record.end_minute
            deadline = config.horizon_minutes if job.deadline_minute is None else job.deadline_minute
            if (not _integer(start) or not _integer(end)
                    or start % config.slot_minutes or end % config.slot_minutes
                    or not 0 <= job.release_minute <= start < end
                    or end > min(deadline, config.horizon_minutes)
                    or end - start != job.duration_minutes):
                violations.append(f"Job {record.job_id!r} violates its time window, duration or slot grid.")
        return tuple(violations)

    def validate_placement_constraints(self, result: ScheduleResult, jobs: Sequence[RawJob]) -> tuple[str, ...]:
        """Check pins and both directions of direct same/different-server edges.
        Check pairs only when both jobs are assigned, without transitive closure.

        Args:
            result: Final ScheduleResult containing indexed classifications, assignments
                and performance fields. Validation methods treat it as untrusted output.
            jobs: Original submissions in input order, including raw malformed records.
                Per-record identity is the zero-based position in this sequence.

        Returns:
            tuple[str, ...]: Pinning or conditional direct relationship violations;
                empty when every scheduled pair satisfies its hard constraints.

        """
        violations = []
        job_map = _job_lookup(jobs)
        assigned = {a.job_id: a for a in _assignments(result)}
        for job_id, assignment in assigned.items():
            job = job_map.get(job_id)
            if job is None:
                continue
            if job.required_server_id is not None and assignment.server_id != job.required_server_id:
                violations.append(f"Job {job_id!r} violates server pinning.")
            for other_id, other_assignment in assigned.items():
                if other_id == job_id or other_id not in job_map:
                    continue
                other = job_map[other_id]
                same = other_id in job.same_server_as or job_id in other.same_server_as
                different = other_id in job.different_server_from or job_id in other.different_server_from
                if same and assignment.server_id != other_assignment.server_id:
                    violations.append(f"Jobs {job_id!r} and {other_id!r} violate co-location.")
                if different and assignment.server_id == other_assignment.server_id:
                    violations.append(f"Jobs {job_id!r} and {other_id!r} violate anti-affinity.")
        return tuple(dict.fromkeys(violations))

    def validate_status_accounting(self, result: ScheduleResult, jobs: Sequence[RawJob]) -> tuple[str, ...]:
        """Require exactly one classification for each original zero-based index.
        Detect missing/out-of-range/repeated indices, identity mismatches, duplicate
        IDs classified as valid, and invalid entries lacking structured errors.

        Args:
            result: Final ScheduleResult containing indexed classifications, assignments
                and performance fields. Validation methods treat it as untrusted output.
            jobs: Original submissions in input order, including raw malformed records.
                Per-record identity is the zero-based position in this sequence.

        Returns:
            tuple[str, ...]: Missing, repeated, out-of-range or mismatched original
                submission identities and malformed classifications; empty when each
                record appears exactly once.

        """
        errors = []
        counts = Counter()
        for field, record_type in (("assignments", Assignment), ("invalid_jobs", InvalidJob),
                                   ("unscheduled_jobs", UnscheduledJob)):
            values = getattr(result, field)
            if not isinstance(values, (tuple, list)):
                errors.append(f"{field} must be a sequence of records.")
                continue
            for record in values:
                if not isinstance(record, record_type):
                    errors.append(f"Unexpected record type in {field}.")
                    continue
                index = record.input_index
                if not _integer(index) or not 0 <= index < len(jobs):
                    errors.append(f"Invalid input index {index!r} in {field}.")
                    continue
                counts[index] += 1
                if record.job_id != _submission_id(jobs[index]):
                    errors.append(f"Submission {index} has a mismatched job ID in {field}.")
                if isinstance(record, InvalidJob):
                    if (not _strings(record.error_codes) or not _strings(record.reasons)
                            or len(record.error_codes) != len(record.reasons)):
                        errors.append(f"Invalid submission {index} lacks parallel structured errors.")
        valid_ids = Counter(job_id for raw in jobs if (job_id := _submission_id(raw)) is not None)
        for record in (*_records(result, "assignments"), *_records(result, "unscheduled_jobs")):
            job_id = getattr(record, "job_id", None)
            if isinstance(job_id, str) and valid_ids[job_id] > 1:
                errors.append(f"Duplicate input ID {job_id!r} cannot be classified as valid.")
        for index in range(len(jobs)):
            if counts[index] != 1:
                errors.append(f"Submission {index} has {counts[index]} classifications; expected one.")
        return tuple(errors)


def _integer(value: object) -> bool:
    """Recognize an integer time or input index without accepting booleans.

    Args:
        value: Untrusted output quantity.

    Returns:
        bool: Whether value is an integer and is not bool.
    """
    return isinstance(value, int) and not isinstance(value, bool)


def _strings(value: object) -> bool:
    """Recognize nonempty sequences of structured error strings.

    Args:
        value: Error codes or human-readable reasons from untrusted output.

    Returns:
        bool: True for a nonempty list or tuple of nonempty strings.
    """
    return (isinstance(value, (list, tuple)) and bool(value)
            and all(isinstance(item, str) and bool(item) for item in value))


def _records(result: ScheduleResult, field: str) -> tuple:
    """Read a classification sequence safely without trusting its container type.

    Args:
        result: Untrusted final scheduler result.
        field: Classification collection name.

    Returns:
        tuple: Entries in file order, or empty if the collection is malformed.
    """
    values = getattr(result, field)
    return tuple(values) if isinstance(values, (tuple, list)) else ()


def _assignments(result: ScheduleResult) -> tuple[Assignment, ...]:
    """Select assignment records safe to use for ID-based component checks.

    Args:
        result: Untrusted final scheduler result.

    Returns:
        tuple[Assignment, ...]: Assignment records with string job and server IDs.
            Malformed records are reported separately by structural checks.
    """
    return tuple(a for a in _records(result, "assignments") if isinstance(a, Assignment)
                 and isinstance(a.job_id, str) and isinstance(a.server_id, str))


def _submission_id(record: RawJob) -> str | None:
    """Read original record identity without constructing a Job.

    Args:
        record: Raw submission, including malformed scalar values.

    Returns:
        str | None: Identifiable nonempty string ID, otherwise None.
    """
    value = record.job_id if isinstance(record, Job) else (
        record.get("job_id") if isinstance(record, Mapping) else None)
    return value if isinstance(value, str) and value else None


def _job_lookup(jobs: Sequence[RawJob]) -> dict[str, Job]:
    """Build a read-only-use lookup from job-shaped input records.

    Args:
        jobs: Original or independently normalized submissions in input order.

    Returns:
        dict[str, Job]: Job definitions with identifiable IDs; malformed shapes are
            excluded. Full validation is performed by validate_schedule beforehand.
    """
    found = {}
    for record in jobs:
        try:
            job = record if isinstance(record, Job) else Job(**record) if isinstance(record, Mapping) else None
        except TypeError:
            continue
        if job is not None and _submission_id(job) is not None:
            found[job.job_id] = job
    return found


def _normalize_submissions(jobs: Sequence[RawJob], servers: Sequence[Server], config: SchedulerConfig) -> tuple[tuple[RawJob, ...], tuple[InvalidJob, ...]]:
    """Recheck submission validity without building domains or scheduling state.

    Args:
        jobs: All original submissions, including invalid records.
        servers: Validated server inventory.
        config: Validated scheduling settings.

    Returns:
        tuple: Indexed normalized jobs (None at invalid positions), and independent
            validation errors. Reuses input rules, never solver allocation logic.
    """
    valid, invalid = validate_jobs(jobs, config)
    invalid_indices = {error.input_index for error in invalid}
    indices = {job.job_id: index for job, index in zip(
        valid, (i for i in range(len(jobs)) if i not in invalid_indices), strict=True)}
    survivors, reference_errors = validate_references(valid, servers, invalid, input_indices=indices)
    checked = [None] * len(jobs)
    for job in survivors:
        checked[indices[job.job_id]] = job
    return tuple(checked), tuple(sorted((*invalid, *reference_errors), key=lambda e: e.input_index))
