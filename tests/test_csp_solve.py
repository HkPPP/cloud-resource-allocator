"""CSP run orchestration with controlled search callbacks, not a search implementation."""
from dataclasses import replace
from unittest.mock import patch
import pytest
import cloud_scheduler.schedulers.csp as csp_module
from cloud_scheduler.models import Job, Placement, Server, UNASSIGNED
from cloud_scheduler.preprocessing import preprocess_inputs
from cloud_scheduler.schedulers.csp import CSPScheduler
from cloud_scheduler.evaluation.validator import ScheduleValidator
from cloud_scheduler.state import ScheduleState


@pytest.mark.parametrize('use_forward_checking', [False, True])
def test_mrv_reuses_filtered_domains_during_search(jobs, servers, config, use_forward_checking):
    prepared = preprocess_inputs(
        jobs, servers, replace(config, use_mrv=True, use_forward_checking=use_forward_checking),
    )
    solver = CSPScheduler()
    select_next_job = solver.select_next_job
    checks_per_selection = []

    def record_selection(remaining, domains, state, use_mrv, **kwargs):
        with patch.object(state, 'can_place', wraps=state.can_place) as can_place:
            selected = select_next_job(remaining, domains, state, use_mrv, **kwargs)
        checks_per_selection.append(can_place.call_count)
        return selected

    with patch.object(solver, 'select_next_job', side_effect=record_selection):
        result = solver.solve(prepared)

    assert result.optimality_proven
    assert len(result.assignments) == len(jobs)
    root_checks, *child_checks = checks_per_selection
    assert root_checks > 0
    assert child_checks
    if use_forward_checking:
        assert all(count == 0 for count in child_checks)
    else:
        assert all(count > 0 for count in child_checks)


def test_cheap_bound_prunes_before_propagation(prepared):
    config = replace(prepared.config, objectives=('max_jobs',), use_forward_checking=True)
    prepared = replace(prepared, config=config)
    solver = CSPScheduler()

    with patch.object(solver, 'propagate_constraints', wraps=solver.propagate_constraints) as propagate:
        result = solver.solve(prepared)

    assert result.optimality_proven
    assert len(result.assignments) == len(prepared.jobs)
    assert propagate.call_count == 1
    assert not propagate.call_args.args[2].get_assignments()


@pytest.mark.parametrize('phase', ['bounds', 'mrv', 'propagation'])
def test_deadline_polls_inside_long_domain_scan(monkeypatch, prepared, phase):
    solver = CSPScheduler()
    solver._deadline = 1
    state = ScheduleState(prepared)
    job = prepared.jobs[0]
    candidates = 512
    domains = {job.job_id: (Placement('gpu', 0),) * candidates + (UNASSIGNED,)}
    clock = 0.0
    checks = 0

    def reject_placement(job, placement):
        nonlocal clock, checks
        checks += 1
        clock = 2.0
        return False

    monkeypatch.setattr(csp_module, 'perf_counter', lambda: clock)
    monkeypatch.setattr(state, 'can_place', reject_placement)

    with pytest.raises(TimeoutError):
        if phase == 'bounds':
            solver._remaining_bounds((job,), domains, state)
        elif phase == 'mrv':
            solver.select_next_job((job,), domains, state, use_mrv=True)
        else:
            solver.forward_check((job,), domains, state)

    assert 0 < checks < candidates


def test_disabling_pruning_keeps_forward_checking_and_optimality(prepared):
    config = replace(
        prepared.config, use_forward_checking=True, use_pruning=False,
        collect_phase_timing=True,
    )
    solver = CSPScheduler()
    with (
        patch.object(solver, 'should_prune') as prune,
        patch.object(solver, 'forward_check', wraps=solver.forward_check) as forward_check,
    ):
        result = solver.solve(replace(prepared, config=config))

    prune.assert_not_called()
    assert forward_check.called
    assert result.optimality_proven
    assert len(result.assignments) == len(prepared.jobs)
    assert result.statistics['bounds_ms'] == 0


def test_disabling_phase_timing_skips_phase_clock_reads(prepared):
    prepared = replace(prepared, config=replace(prepared.config, use_forward_checking=True))
    with patch.object(csp_module, 'perf_counter', side_effect=[1.0, 2.0]) as clock:
        result = CSPScheduler().solve(prepared)

    assert result.optimality_proven
    assert clock.call_count == 2
    assert 'bounds_ms' not in result.statistics
    assert 'propagation_ms' not in result.statistics


def test_propagation_timeout_records_time_and_undoes_placement(monkeypatch, prepared):
    config = replace(
        prepared.config, use_forward_checking=True, search_timeout_seconds=1,
        collect_phase_timing=True,
    )
    prepared = replace(prepared, config=config)
    solver = CSPScheduler()
    clock = 0.0
    seen_states = []

    def time_out(remaining, domains, state):
        nonlocal clock
        assert state.get_assignments()
        seen_states.append(state)
        clock = 2.0
        raise TimeoutError

    monkeypatch.setattr(csp_module, 'perf_counter', lambda: clock)
    monkeypatch.setattr(solver, 'forward_check', time_out)
    result = solver.solve(prepared)

    assert result.timed_out and not result.optimality_proven
    assert ScheduleValidator().validate_schedule(
        result, prepared.jobs, prepared.servers, prepared.config,
    ).valid
    assert len(seen_states) == 1
    assert not seen_states[0].get_assignments()
    assert result.statistics['propagation_ms'] == 2000
    assert result.statistics['bounds_ms'] == 0


def test_solve_initializes_private_run_and_builds_result(monkeypatch, jobs, servers, config):
    """Initialize the run and preserve a complete incumbent after working-state undo.

    Args:
        monkeypatch: Fixture supplying a controlled search callback and monotonic clock.
        jobs: Valid test jobs following one malformed raw submission.
        servers: Inventory in the intended deterministic server order.
        config: Unlimited-search configuration.

    Returns:
        None. The result retains original indices, invalid records, score metadata
            and the saved assignment even after mutable search state is undone.
    """
    raw=[{},*jobs]
    prepared=preprocess_inputs(raw,servers,replace(config,use_mrv=True,use_forward_checking=True))
    initial_domains=prepared.domains
    solver=CSPScheduler()
    clock=iter([10.0,10.25])
    monkeypatch.setattr(csp_module,'perf_counter',lambda: next(clock))

    def search(remaining, domains, state, instance):
        """Simulate a completed branch to inspect solve's input and output contract.

        Args:
            remaining: All normalized valid jobs at search entry.
            domains: Private mutable domain mapping.
            state: Fresh empty state for this solve invocation.
            instance: Original immutable prepared input.

        Returns:
            None. Saves a complete decision with a scheduled a and omitted b.
        """
        assert instance is prepared and remaining==prepared.jobs
        assert not state.get_assignments()
        assert solver._server_order=={'gpu':0,'cpu':1}
        assert solver._best_assignments=={} and solver._search_nodes==0
        assert solver._deadline is None and solver._timed_out is False
        assert domains==dict(prepared.domains)
        domains.pop('b')
        placement=prepared.domains[0][1][0]
        state.place(remaining[0],placement)
        solver._best_assignments=dict(state.get_assignments())
        solver._search_nodes=3
        state.undo('a')

    monkeypatch.setattr(solver,'backtrack',search)
    result=solver.solve(prepared)
    assert prepared.domains==initial_domains
    assert result.algorithm=='csp' and result.runtime_ms==250
    assert result.search_nodes==3 and result.optimality_proven and not result.timed_out
    assert result.invalid_jobs==prepared.invalid_jobs
    assert [(a.job_id,a.input_index) for a in result.assignments]==[('a',1)]
    assert [(j.job_id,j.input_index) for j in result.unscheduled_jobs]==[('b',2)]
    assert result.statistics == {
        'timing_scope': 'solve', 'use_mrv': True, 'use_forward_checking': True,
        'use_pruning': True, 'collect_phase_timing': False,
    }
    assert ScheduleValidator().validate_schedule(result,raw,servers,prepared.config).valid


def test_deadline_before_search_returns_empty_feasible_incumbent(monkeypatch, prepared):
    """Return honest omissions when initialization consumes a search timeout budget.

    Args:
        monkeypatch: Fixture supplying an expired clock and a forbidden search entry.
        prepared: Valid prepared input with two jobs.

    Returns:
        None. Search is not called, every valid job is omitted and optimality is false.
    """
    prepared=replace(prepared,config=replace(prepared.config,search_timeout_seconds=0.1))
    solver=CSPScheduler()
    clock=iter([10.0,10.2,10.3])
    monkeypatch.setattr(csp_module,'perf_counter',lambda: next(clock))

    def forbidden(*args):
        """Reject entering search after its deadline has already expired.

        Args:
            *args: Arguments that would have entered the backtracking strategy.

        Returns:
            None. This callback must not be reached.

        Raises:
            AssertionError: Expired search was entered.
        """
        raise AssertionError('Expired search was entered')

    monkeypatch.setattr(solver,'backtrack',forbidden)
    result=solver.solve(prepared)
    assert result.timed_out and not result.optimality_proven
    assert not result.assignments and len(result.unscheduled_jobs)==2
    assert result.search_nodes==0
    assert solver._deadline==10.1
    assert ScheduleValidator().validate_schedule(result,prepared.jobs,prepared.servers,prepared.config).valid


@pytest.mark.parametrize('signal',['exception','flag'])
def test_search_timeout_preserves_saved_incumbent(signal, monkeypatch, prepared):
    """Support both documented interruption signals without losing saved assignments.

    Args:
        signal: Deadline interruption by TimeoutError or a cooperative timeout flag.
        monkeypatch: Fixture supplying a controlled search callback and clock.
        prepared: Valid scheduling input.

    Returns:
        None. A feasible incumbent survives timeout and never claims optimality.
    """
    solver=CSPScheduler()
    prepared=replace(prepared,config=replace(prepared.config,search_timeout_seconds=1))
    clock=iter([10.0,10.1,11.1])
    monkeypatch.setattr(csp_module,'perf_counter',lambda: next(clock))

    def search(remaining, domains, state, instance):
        """Save a feasible complete decision before simulating interrupted search.

        Args:
            remaining: Jobs supplied to the search.
            domains: Initial candidate domains.
            state: Fresh mutable state.
            instance: Prepared input supplying job domains.

        Returns:
            None. Cooperative mode marks a timeout before returning.

        Raises:
            TimeoutError: Exception mode interrupts the search after saving its best.
        """
        state.place(remaining[0],domains[remaining[0].job_id][0])
        solver._best_assignments=dict(state.get_assignments())
        solver._search_nodes=4
        state.undo(remaining[0].job_id)
        if signal=='exception':
            raise TimeoutError('Search deadline reached')
        solver._timed_out=True

    monkeypatch.setattr(solver,'backtrack',search)
    result=solver.solve(prepared)
    assert result.timed_out and not result.optimality_proven
    assert len(result.assignments)==1 and len(result.unscheduled_jobs)==1
    assert result.search_nodes==4
    assert ScheduleValidator().validate_schedule(result,prepared.jobs,prepared.servers,prepared.config).valid


def test_solver_reuse_resets_every_run_field(monkeypatch, prepared):
    """Clear incumbents, flags, deadlines and caches when reusing a scheduler.

    Args:
        monkeypatch: Fixture supplying an observing completed-search callback.
        prepared: First problem whose metadata is deliberately dirtied after solving.

    Returns:
        None. The next problem starts independently with its own inventory order.
    """
    solver=CSPScheduler()
    calls=[]

    def search(remaining, domains, state, instance):
        """Verify clean run metadata and save a complete all-omitted decision.

        Args:
            remaining: Current problem's undecided jobs.
            domains: Private domains for this run.
            state: Fresh empty state.
            instance: Current immutable scheduling problem.

        Returns:
            None. The test callback signals normal completed exploration.
        """
        assert solver._best_assignments=={}
        assert solver._search_nodes==0 and not solver._timed_out
        assert solver._deadline is None
        assert solver._server_order=={s.server_id:i for i,s in enumerate(instance.servers)}
        assert not state.get_assignments()
        calls.append(instance)

    monkeypatch.setattr(solver,'backtrack',search)
    solver.solve(prepared)
    solver._best_assignments={'stale':object()}
    solver._search_nodes=99
    solver._timed_out=True
    solver._deadline=0
    second=preprocess_inputs([Job('new',1,1,15)],[Server('new-server',2,4)],prepared.config)
    result=solver.solve(second)
    assert calls==[prepared,second]
    assert not result.assignments and [j.job_id for j in result.unscheduled_jobs]==['new']
    assert result.search_nodes==0 and not result.timed_out


def test_empty_valid_problem_has_proven_empty_optimum(config):
    """Complete a problem with only invalid submissions without invoking search.

    Args:
        config: Valid settings; a tiny timeout does not prevent proving an empty optimum.

    Returns:
        None. Invalid submissions are retained, with no valid jobs left to search.
    """
    config=replace(config,search_timeout_seconds=1e-12)
    prepared=preprocess_inputs([{}],[],config)
    result=CSPScheduler().solve(prepared)
    assert len(result.invalid_jobs)==1
    assert not result.assignments and not result.unscheduled_jobs
    assert result.optimality_proven and not result.timed_out
    assert result.search_nodes==0
    assert ScheduleValidator().validate_schedule(result,[{}],[],config).valid
