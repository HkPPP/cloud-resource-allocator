"""CSP search, propagation and optimization interfaces."""
from time import perf_counter
from typing import Iterator, Mapping, Sequence
from .base import BaseScheduler
from ..models import Assignment, DomainValue, Job, Placement, ScheduleResult, UNASSIGNED, UnscheduledJob
from ..objectives import Direction, _OBJECTIVES, compare_schedules
from ..preprocessing import PreparedInstance
from ..state import ScheduleState

Domains = dict[str, tuple[DomainValue, ...]]
_DEADLINE_CHECK_INTERVAL = 64

class CSPScheduler(BaseScheduler):
    """One configurable solver supporting BT, FC and MRV+FC.

    Search includes UNASSIGNED. Singleton UNASSIGNED domains are valid. Track the
    best complete feasible incumbent and use admissible lexicographic bounds.
    Resource constraints are cumulative across all simultaneously assigned jobs."""

    def __init__(self) -> None:
        """Initialize empty search metadata.

        Args:
            None.

        Returns:
            None. Run-specific values are populated or reset in solve().
        """
        super().__init__()
        self._server_order: dict[str, int] = {}
        self._server_order_prepared: PreparedInstance | None = None
        self._best_assignments: dict[str, Assignment] = {}
        self._best_score: tuple[float, ...] | None = None
        self._search_nodes: int = 0
        self._deadline: float | None = None
        self._timed_out: bool = False
        self._bounds_seconds = 0.0
        self._propagation_seconds = 0.0

    def _prepare_servers(self, prepared: PreparedInstance) -> None:
        """Cache deterministic server order for the prepared input.

        Args:
            prepared: Immutable input whose server inventory defines tie order.

        Returns:
            None. Updates the cached server order and its prepared input.
        """
        self._server_order = {
            server.server_id: index for index, server in enumerate(prepared.servers)
        }
        self._server_order_prepared = prepared

    def _scan_domain(self, values: tuple[DomainValue, ...]) -> Iterator[DomainValue]:
        """Poll the search deadline while traversing a domain.

        Args:
            values: Candidate values in their current order.

        Returns:
            Iterator[DomainValue]: Candidate values in the same order.

        Raises:
            TimeoutError: The search deadline was reached during iteration.
        """
        if self._deadline is None:
            yield from values
            return
        for index, value in enumerate(values):
            if index % _DEADLINE_CHECK_INTERVAL == 0 and self.is_deadline():
                raise TimeoutError("Search deadline reached")
            yield value

    def _remaining_bounds(
        self, remaining: Sequence[Job], domains: Domains, state: ScheduleState,
        *, domains_filtered: bool = False,
    ) -> tuple[int, int]:
        """Calculate optimistic scheduling and minimum waiting-time bounds.

        Args:
            remaining: Undecided valid jobs.
            domains: Current job-to-domain mapping.
            state: Current schedule state.
            domains_filtered: Whether the placements are already feasible in this state.

        Returns:
            tuple[int, int]: Number of potentially schedulable jobs
                and their combined minimum waiting time.
        """
        schedulable_jobs = 0
        required_wait = 0

        for job in remaining:
            earliest_start = None

            for value in self._scan_domain(domains[job.job_id]):
                if not isinstance(value, Placement):
                    continue

                if (earliest_start is not None and value.start_minute >= earliest_start):
                    continue

                if not domains_filtered and not state.can_place(job, value):
                    continue

                earliest_start = value.start_minute

                if earliest_start == job.release_minute:
                    break

            if earliest_start is not None:
                schedulable_jobs += 1
                required_wait += earliest_start - job.release_minute

        return schedulable_jobs, required_wait

    def is_deadline(self) -> bool:
        """Check whether the current search has reached its deadline.

        Args:
            None.

        Returns:
            bool: True when a configured deadline has expired; otherwise False.
        """
        return (self._deadline is not None and perf_counter() >= self._deadline)

    def solve(self, prepared: PreparedInstance) -> ScheduleResult:
        """Create private state/domains and best incumbent; dispatch configured techniques.
        Stop with a valid incumbent on timeout; prove optimality only after exhaustive
        search or sound bounds. Reject unsupported optional techniques explicitly.

        Args:
            prepared: Immutable normalized input containing valid jobs, servers,
                configuration, initial domains, indexed errors and original submission
                identities.

        Returns:
            ScheduleResult: Best complete feasible incumbent, accounting for every
                submission; proof status is true only after complete search or sound
                bounds establish optimality.
        """
        started = perf_counter()
        if self._server_order_prepared is not prepared:
            self._prepare_servers(prepared)
        self._best_assignments = {}
        self._best_score = None
        self.update_best_solution({}, prepared)
        self._search_nodes = 0
        self._timed_out = False
        self._bounds_seconds = 0.0
        self._propagation_seconds = 0.0
        timeout = prepared.config.search_timeout_seconds
        self._deadline = None if timeout is None else started + timeout

        state = ScheduleState(prepared)
        domains = dict(prepared.domains)
        if prepared.jobs:
            if self.is_deadline():
                self._timed_out = True
            else:
                try:
                    self.backtrack(prepared.jobs, domains, state, prepared)
                except TimeoutError:
                    self._timed_out = True

        statistics: dict[str, str | bool | float] = {
            "timing_scope": "solve",
            "use_mrv": prepared.config.use_mrv,
            "use_forward_checking": prepared.config.use_forward_checking,
            "use_pruning": prepared.config.use_pruning,
            "collect_phase_timing": prepared.config.collect_phase_timing,
        }
        if prepared.config.collect_phase_timing:
            statistics.update(
                bounds_ms=self._bounds_seconds * 1000,
                propagation_ms=self._propagation_seconds * 1000,
            )

        return ScheduleResult(
            algorithm="csp",
            assignments=tuple(self._best_assignments.values()),
            invalid_jobs=prepared.invalid_jobs,
            unscheduled_jobs=tuple(
                UnscheduledJob(input_index, job_id)
                for job_id, input_index in prepared.input_indices
                if job_id not in self._best_assignments
            ),
            runtime_ms=(perf_counter() - started) * 1000,
            search_nodes=self._search_nodes,
            timed_out=self._timed_out,
            optimality_proven=not self._timed_out,
            statistics=statistics,
        )

    def backtrack(
        self, remaining: Sequence[Job], domains: Domains, state: ScheduleState,
        prepared: PreparedInstance, *, domains_filtered: bool = False,
    ) -> None:
        """Explore real placements and UNASSIGNED, checking hard constraints.
        Maintain incumbent and timeout checks; undo every decision and domain deletion
        on all exits. A complete branch assigns or omits every valid job.

        Args:
            remaining: Undecided valid jobs in their original relative input order.
            domains: Current job-ID-to-domain mapping. Real values are Placements;
                UNASSIGNED represents omission and must be retained.
            state: Current solver-owned assignments and per-server, per-slot resource
                usage. Read-only unless mutation is explicitly described above.
            prepared: Immutable normalized input containing valid jobs, servers,
                configuration, initial domains, indexed errors and original submission
                identities.
            domains_filtered: Whether forward checking filtered these domains against
                the current state before entering this node.

        Returns:
            None: Updates the solver-owned best incumbent as branches are explored.
                Branch-local assignment, usage and domain changes are restored on
                return, timeout or error.

        Raises:
            TimeoutError: Search deadline reached.
            ValueError: Unexpected domain value.
        """
        self._search_nodes += 1

        if self.is_deadline():
            raise TimeoutError("Search deadline reached")

        # Every job has been assigned or deliberately omitted.
        if not remaining:
            self.update_best_solution(state.get_assignments(), prepared)
            return

        use_pruning = prepared.config.use_pruning
        if use_pruning and self.should_prune(
            remaining, domains, state, prepared, domains_filtered=domains_filtered,
        ):
            return

        job = self.select_next_job(
            remaining, domains, state, prepared.config.use_mrv,
            domains_filtered=domains_filtered,
        )

        next_remaining = tuple(other for other in remaining if other.job_id != job.job_id)
        use_forward_checking = prepared.config.use_forward_checking

        for value in self.order_domain_values(job, domains, prepared):
            if self.is_deadline():
                raise TimeoutError("Search deadline reached")

            placed = False

            if isinstance(value, Placement):
                if not state.can_place(job, value):
                    continue
                state.place(job, value)
                placed = True

            elif value is not UNASSIGNED:
                raise ValueError(f"Unexpected domain value: {value!r}")

            try:
                if use_pruning and use_forward_checking and next_remaining and self.should_prune(
                    next_remaining, domains, state, prepared, cheap=True,
                ):
                    continue
                # The selected job is now decided for this branch.
                branch_domains = domains.copy()
                del branch_domains[job.job_id]

                if use_forward_checking and next_remaining:
                    branch_domains = self.propagate_constraints(next_remaining, branch_domains, state, prepared)

                self.backtrack(
                    next_remaining, branch_domains, state, prepared,
                    domains_filtered=use_forward_checking,
                )

            finally:
                if placed:
                    state.undo(job.job_id)

    def select_next_job(
        self, remaining: Sequence[Job], domains: Domains, state: ScheduleState,
        use_mrv: bool, *, domains_filtered: bool = False,
    ) -> Job:
        """Use input order for BT, or fewest currently feasible REAL placements for MRV.
        Exclude UNASSIGNED from counts; ties use input order; zero is a valid count.
        Raise ValueError when no remaining jobs exist.

        Args:
            remaining: Undecided valid jobs in their original relative input order.
            domains: Current job-ID-to-domain mapping. Real values are Placements;
                UNASSIGNED represents omission and must be retained.
            state: Current solver-owned assignments and per-server, per-slot resource
                usage. Read-only unless mutation is explicitly described above.
            use_mrv: Whether to select by feasible real-placement count. False preserves
                input order; UNASSIGNED is never counted.
            domains_filtered: Whether all remaining real placements were already
                checked against the current state.

        Returns:
            Job: First undecided input-order job for basic BT, or the job with fewest
                feasible real placements for MRV, using input order to break ties.

        Raises:
            ValueError: There are no remaining undecided jobs.
        """
        if not remaining:
            raise ValueError("There are no remaining undecided jobs.")
        if not use_mrv:
            return remaining[0]

        return min(
            remaining,
            key=lambda job: sum(
                1 for value in self._scan_domain(domains[job.job_id])
                if isinstance(value, Placement) and (domains_filtered or state.can_place(job, value))
            ),
        )

    def order_domain_values(self, job: Job, domains: Domains, prepared: PreparedInstance) -> tuple[DomainValue, ...]:
        """Return candidates by ascending start then input server order, UNASSIGNED last.
        Do not remove omission or mutate the supplied domains.

        Args:
            job: Validated job whose resource demands, time window and placement
                relationships are being examined.
            domains: Current job-ID-to-domain mapping. Real values are Placements;
                UNASSIGNED represents omission and must be retained.
            prepared: Immutable normalized input containing valid jobs, servers,
                configuration, initial domains, indexed errors and original submission
                identities.

        Returns:
            tuple[DomainValue, ...]: Real candidates ordered by start and input server
                order, then UNASSIGNED. The input mapping is unchanged.
        """
        if self._server_order_prepared is not prepared:
            self._prepare_servers(prepared)

        values = domains[job.job_id]

        placements = [value for value in values if isinstance(value, Placement)]

        ordered_placements = sorted(placements,
            key=lambda placement: (placement.start_minute, self._server_order[placement.server_id]))

        omission_values = [value for value in values if value is UNASSIGNED]

        return tuple(ordered_placements + omission_values)

    def forward_check(self, remaining: Sequence[Job], domains: Domains, state: ScheduleState) -> Domains:
        """Return filtered domains removing real values conflicting with current state.
        Retain UNASSIGNED; do not treat a singleton omission domain as global failure.
        Preserve the original mapping for exact restoration.

        Args:
            remaining: Undecided valid jobs in their original relative input order.
            domains: Current job-ID-to-domain mapping. Real values are Placements;
                UNASSIGNED represents omission and must be retained.
            state: Current solver-owned assignments and per-server, per-slot resource
                usage. Read-only unless mutation is explicitly described above.

        Returns:
            Domains: New domain mapping with conflicts against current assignments
                removed and UNASSIGNED retained; the supplied mapping remains unchanged.
        """
        filtered = domains.copy()
        for job in remaining:
            filtered[job.job_id] = tuple(
                value for value in self._scan_domain(domains[job.job_id])
                if value is UNASSIGNED or (isinstance(value, Placement) and state.can_place(job, value)))
        return filtered

    def propagate_constraints(self, remaining: Sequence[Job], domains: Domains, state: ScheduleState, prepared: PreparedInstance) -> Domains:
        """Dispatch enabled propagation without losing valid completions.
        Apply forward checking only when enabled; otherwise retain the domains.

        Args:
            remaining: Undecided valid jobs in their original relative input order.
            domains: Current job-ID-to-domain mapping. Real values are Placements;
                UNASSIGNED represents omission and must be retained.
            state: Current solver-owned assignments and per-server, per-slot resource
                usage. Read-only unless mutation is explicitly described above.
            prepared: Immutable normalized input containing valid jobs, servers,
                configuration, initial domains, indexed errors and original submission
                identities.

        Returns:
            Domains: Filtered domains when forward checking is enabled. Otherwise,
                returns the original domain mapping.
        """
        if prepared.config.use_forward_checking:
            started = perf_counter() if prepared.config.collect_phase_timing else None
            try:
                filtered = self.forward_check(remaining, domains, state)
            finally:
                if started is not None:
                    self._propagation_seconds += perf_counter() - started
            if self.is_deadline():
                raise TimeoutError("Search deadline reached")
            return filtered
        return domains

    def update_best_solution(self, assignments: Mapping[str, Assignment], prepared: PreparedInstance) -> None:
        """Compare only complete feasible decisions lexicographically and snapshot winners.
        Keep the existing incumbent on equal scores.

        Args:
            assignments: Complete feasible assignments, keyed by job ID when a mapping
                is required. Omitted jobs have no assignment.
            prepared: Immutable normalized input containing valid jobs, servers,
                configuration, initial domains, indexed errors and original submission
                identities.

        Returns:
            None: Replaces the private incumbent with a detached snapshot only when this
                complete feasible schedule improves its lexicographic score.
        """
        snapshot = dict(assignments)
        candidate = tuple(snapshot.values())
        jobs = {job.job_id: job for job in prepared.jobs}
        objectives = prepared.config.objectives
        if self._best_score is not None and compare_schedules(candidate, tuple(self._best_assignments.values()), jobs, objectives) <= 0:
            return
        score = tuple(_OBJECTIVES[name].evaluate(candidate, jobs) for name in objectives)
        self._best_assignments, self._best_score = snapshot, score

    def should_prune(
        self, remaining: Sequence[Job], domains: Domains, state: ScheduleState,
        prepared: PreparedInstance, *, cheap: bool = False, domains_filtered: bool = False,
    ) -> bool:
        """Time an admissible bound and compare it against the incumbent.

        Args:
            remaining: Undecided valid jobs.
            domains: Candidate placements by job ID.
            state: Current partial schedule.
            prepared: Problem definition and objective priorities.
            cheap: Whether to assume all remaining jobs can start at release.
            domains_filtered: Whether the placements are already feasible in this state.

        Returns:
            bool: Whether the branch can be discarded without losing a better schedule.
        """
        started = perf_counter() if prepared.config.collect_phase_timing else None
        try:
            prune = self._bound_cannot_improve(
                remaining, domains, state, prepared, cheap=cheap, domains_filtered=domains_filtered,
            )
        finally:
            if started is not None:
                self._bounds_seconds += perf_counter() - started
        if self.is_deadline():
            raise TimeoutError("Search deadline reached")
        return prune

    def _bound_cannot_improve(
        self, remaining: Sequence[Job], domains: Domains, state: ScheduleState,
        prepared: PreparedInstance, *, cheap: bool, domains_filtered: bool,
    ) -> bool:
        """Compare an optimistic completion lexicographically against the incumbent.

        Args:
            remaining: Undecided valid jobs.
            domains: Candidate placements by job ID.
            state: Current partial schedule.
            prepared: Problem definition and objective priorities.
            cheap: Whether to skip domain scans for remaining-job bounds.
            domains_filtered: Whether the placements are already feasible in this state.

        Returns:
            bool: Whether the optimistic completion can be discarded.
        """
        if self._best_score is None:
            return False

        assignments = tuple(state.get_assignments().values())
        required_wait = 0
        for name, incumbent_value in zip(prepared.config.objectives, self._best_score):
            objective = _OBJECTIVES[name]
            if name == "max_jobs":
                schedulable_jobs = len(remaining)
                if len(assignments) + schedulable_jobs < incumbent_value:
                    return True
                if not cheap:
                    schedulable_jobs, required_wait = self._remaining_bounds(
                        remaining, domains, state, domains_filtered=domains_filtered,
                    )
                bound = len(assignments) + schedulable_jobs
            elif name == "min_wait":
                jobs = {job.job_id: job for job in prepared.jobs}
                bound = objective.evaluate(assignments, jobs) + required_wait
            elif name == "min_active_servers":
                bound = objective.evaluate(assignments, {})
            else:
                return False

            # Later objectives matter only when the preceding bounds tie the incumbent.
            if bound != incumbent_value:
                if objective.direction == Direction.MAXIMIZE:
                    return bound < incumbent_value
                return bound > incumbent_value

        return True

    def restore_state(self, snapshot: ScheduleState, domain_snapshot: Domains) -> tuple[ScheduleState, Domains]:
        """Return restored independent state/domains, exactly matching the branch snapshot.
        Restore usage, assignments and removed values even after timeout/exception.

        Args:
            snapshot: Independent ScheduleState snapshot captured before the branch
                being restored.
            domain_snapshot: Saved job domains before branch filtering; restoration must
                not alias mutable containers.

        Returns:
            tuple[ScheduleState, Domains]: Independently restored state and domain
                mapping matching the saved branch snapshots.
        """
        return snapshot.copy(), domain_snapshot.copy()
