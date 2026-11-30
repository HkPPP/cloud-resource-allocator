"""Read-only hard-constraint checking contracts."""
from __future__ import annotations

from typing import TYPE_CHECKING, Mapping
from .config import SchedulerConfig
from .models import Assignment, Job, Placement
from .time_utils import occupied_slots

if TYPE_CHECKING:
    from .state import ScheduleState

class ConstraintChecker:
    """All checks are pure; direct relationships are symmetric and conditional."""

    def check_time_window(self, job: Job, placement: Placement, config: SchedulerConfig) -> bool:
        """Check aligned start and half-open end within release, deadline and horizon.
        Boundary touching is valid; the job must execute continuously for its duration.

        Args:
            job: Validated job whose resource demands, time window and placement
                relationships are being examined.
            placement: Candidate server ID and integer start minute; the job end is
                start plus its duration.
            config: Scheduling settings defining the integer-minute horizon, slot
                resolution and solver options.

        Returns:
            bool: True if the aligned, continuous interval starts at or after release
                and ends at or before both deadline and horizon. The exclusive end may
                equal either bound.
        """
        start = placement.start_minute

        if isinstance(start, bool) or not isinstance(start, int):
            return False

        end = start + job.duration_minutes
        slot_minutes = config.slot_minutes

        return (
            start % slot_minutes == 0 and
            end % slot_minutes == 0 and
            0 <= start and
            job.release_minute <= start and
            end <= job.deadline_minute and
            end <= config.horizon_minutes
        )
    
    def check_resource_capacity(self, job: Job, placement: Placement, state: ScheduleState) -> bool:
        """Require usage plus demand <= all four capacities in every occupied slot.
        Overlapping jobs are allowed when their cumulative demands fit.

        Args:
            job: Validated job whose resource demands, time window and placement
                relationships are being examined.
            placement: Candidate server ID and integer start minute; the job end is
                start plus its duration.
            state: Current solver-owned assignments and per-server, per-slot resource
                usage. Read-only unless mutation is explicitly described above.

        Returns:
            bool: True if current usage plus the candidate demand fits every resource in
                every occupied slot on the selected server. Other servers and
                boundary-touching intervals do not contribute.
        """
        capacity = state.get_server_capacity(placement.server_id)
        if capacity is None:
            raise StopIteration
        requirements = job.resource_requirements()

        for slot in occupied_slots(job, placement, state.prepared.config):
            current_usage = state.get_usage_by_slot(placement.server_id, slot)
            expected_usage = current_usage + requirements
            if not expected_usage.fits_within(capacity):
                return False
        return True



    def check_server_pinning(self, job: Job, placement: Placement) -> bool:
        """Accept an unpinned job or a placement matching the required server exactly.

        Args:
            job: Validated job whose resource demands, time window and placement
                relationships are being examined.
            placement: Candidate server ID and integer start minute; the job end is
                start plus its duration.

        Returns:
            bool: True when the job has no pin or its required server ID equals the
                candidate server ID.
        """
        return (
            job.required_server_id is None or
            job.required_server_id == placement.server_id
        )

    def check_colocation(self, job: Job, placement: Placement, assignments: Mapping[str, Assignment], jobs: Mapping[str, Job]) -> bool:
        """Check direct same-server edges declared in either direction.
        Ignore unscheduled neighbors; time overlap is irrelevant to server affinity.

        Args:
            job: Validated job whose resource demands, time window and placement
                relationships are being examined.
            placement: Candidate server ID and integer start minute; the job end is
                start plus its duration.
            assignments: Current partial mapping of scheduled job IDs to assignments.
                Unassigned related jobs are absent and impose no relationship
                constraint.
            jobs: Mapping from unique valid job IDs to job definitions; relationships
                are direct edges and release times are measured in integer minutes.

        Returns:
            bool: True if every assigned direct same-server neighbor uses the candidate
                server. Unassigned neighbors and unrelated jobs impose no constraint.
        """
        for other_id, assignment in assignments.items():
            other_job = jobs[other_id]

            requires_same_server = (
                other_id in job.same_server_as or 
                job.job_id in other_job.same_server_as
            )

            if requires_same_server and assignment.server_id != placement.server_id:
                    return False
        return True

    def check_anti_affinity(self, job: Job, placement: Placement, assignments: Mapping[str, Assignment], jobs: Mapping[str, Job]) -> bool:
        """Check different-server edges in either direction for assigned neighbors only.
        Different intervals do not exempt jobs from this server identity restriction.

        Args:
            job: Validated job whose resource demands, time window and placement
                relationships are being examined.
            placement: Candidate server ID and integer start minute; the job end is
                start plus its duration.
            assignments: Current partial mapping of scheduled job IDs to assignments.
                Unassigned related jobs are absent and impose no relationship
                constraint.
            jobs: Mapping from unique valid job IDs to job definitions; relationships
                are direct edges and release times are measured in integer minutes.

        Returns:
            bool: True if every assigned direct different-server neighbor uses another
                server, even when execution intervals do not overlap.
        """
        for other_id, assignment in assignments.items():
            other_job = jobs[other_id]

            requires_different_server = (
                other_id in job.different_server_from or
                job.job_id in other_job.different_server_from
            )

            if requires_different_server and assignment.server_id == placement.server_id:
                    return False
        return True
        
    def can_place(self, job: Job, placement: Placement, state: ScheduleState) -> bool:
        """Determine whether a new assignment satisfies every hard scheduling constraint.

        Check time alignment and bounds, cumulative resource capacity, server pinning,
        co-location and anti-affinity. Unknown servers and duplicate assignments are
        rejected. Evaluation reads the current state without changing it.

        Args:
            job: Validated job whose resource demands, time window and placement
                relationships are being examined.
            placement: Candidate server ID and integer start minute; the job end is
                start plus its duration.
            state: Current solver-owned assignments and per-server, per-slot resource
                usage. Read-only unless mutation is explicitly described above.

        Returns:
            bool: True only if all hard constraints hold. Unknown servers and duplicate
                job assignments return False. No assignments or usage are changed.
        """
        server_id = placement.server_id
        if state.get_server_capacity(server_id) is None:
            return False
        if state.get_assignment(job.job_id) is not None:
            return False
        if not self.check_time_window(job, placement, state.prepared.config):
            return False
        if not self.check_server_pinning(job, placement):
            return False

        incoming_colocation, incoming_anti_affinity = state.incoming_relationships(job.job_id)
        for neighbor_id in job.same_server_as + incoming_colocation:
            assignment = state.get_assignment(neighbor_id)
            if assignment is not None and assignment.server_id != server_id:
                return False
        for neighbor_id in job.different_server_from + incoming_anti_affinity:
            assignment = state.get_assignment(neighbor_id)
            if assignment is not None and assignment.server_id == server_id:
                return False
        return self.check_resource_capacity(job, placement, state)
