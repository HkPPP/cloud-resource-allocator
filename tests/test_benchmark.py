"""Measured runner behavior without implementing any CSP search strategy."""
from dataclasses import replace
import pytest
from cloud_scheduler.evaluation.benchmark import BenchmarkRunner
from cloud_scheduler.models import Job, Placement
from cloud_scheduler.preprocessing import preprocess_inputs
from cloud_scheduler.schedulers.csp import CSPScheduler
from cloud_scheduler.schedulers.greedy import GreedyScheduler


def test_benchmark_reports_csp_phase_timings(prepared):
    untimed = BenchmarkRunner().run([CSPScheduler()], prepared).runs[0]
    prepared = replace(prepared, config=replace(prepared.config, collect_phase_timing=True))
    basic = BenchmarkRunner().run([CSPScheduler()], prepared).runs[0]
    with_fc = replace(prepared, config=replace(prepared.config, use_forward_checking=True))
    propagated = BenchmarkRunner().run([CSPScheduler()], with_fc).runs[0]

    assert untimed.bounds_ms is None and untimed.propagation_ms is None
    assert basic.bounds_ms is not None and basic.bounds_ms >= 0
    assert basic.propagation_ms == 0
    assert propagated.bounds_ms is not None and propagated.bounds_ms >= 0
    assert propagated.propagation_ms is not None and propagated.propagation_ms >= 0


def test_benchmark_measures_each_solve_and_aggregates_timeouts(monkeypatch, prepared):
    """Measure solve calls outside validation and aggregate per-run timeout flags.

    Args:
        monkeypatch: Fixture supplying a deterministic clock for measurement assertions.
        prepared: Immutable input reused for both independently executed runs.

    Returns:
        None. Run durations reflect the clock rather than solver-reported runtime.
    """
    import cloud_scheduler.evaluation.benchmark as module
    class RecordingGreedy(GreedyScheduler):
        def solve(self, prepared):
            """Run Greedy, recording preparation identity and varying timeout metadata.

            Args:
                prepared: Immutable scheduling instance reused between calls.

            Returns:
                ScheduleResult: Real Greedy assignments with controlled test metadata.
            """
            self.seen.append(prepared)
            return replace(super().solve(prepared),runtime_ms=99999,
                           timed_out=len(self.seen)==1)
    solver=RecordingGreedy()
    solver.seen=[]
    clock=iter([1.0,1.25,2.0,2.5])
    monkeypatch.setattr(module,'perf_counter',lambda: next(clock))
    report=BenchmarkRunner().run([solver],prepared,repetitions=2)
    assert solver.seen==[prepared,prepared]
    assert [run.runtime_ms for run in report.runs]==[250.0,500.0]
    assert report.timeout_rate==0.5
    assert all(run.completion_rate==1 for run in report.runs)
    assert [run.timed_out for run in report.runs]==[True,False]


def test_benchmark_validates_invalid_records_using_original_submissions(servers, config):
    """Retain independent error verification when prepared input has invalid records.

    Args:
        servers: Inventory for a real mixed-input Greedy run.
        config: Valid scheduling settings.

    Returns:
        None. Missing context is rejected; supplied raw context permits valid metrics.
    """
    raw=[{},Job('a',1,1,15),Job('b',1,1,15,gpu=99)]
    prepared=preprocess_inputs(raw,servers,config)
    with pytest.raises(ValueError,match='Original submissions'):
        BenchmarkRunner().run([GreedyScheduler()],prepared)
    report=BenchmarkRunner().run([GreedyScheduler()],prepared,submissions=raw)
    assert report.runs[0].invalid_count==1
    assert report.runs[0].completion_rate==0.5
    assert report.runs[0].unscheduled_count==1 and report.timeout_rate==0


def test_benchmark_rejects_invalid_solver_before_metrics(monkeypatch, prepared):
    """Prevent invalid schedules from contributing accepted benchmark measurements.

    Args:
        monkeypatch: Fixture disabling metrics to detect inappropriate evaluation.
        prepared: Valid immutable input used by a deliberately corrupt test solver.

    Returns:
        None. Validation rejects the result before the metrics calculator is called.
    """
    from cloud_scheduler.evaluation.metrics import MetricsCalculator
    class CorruptGreedy(GreedyScheduler):
        def solve(self, prepared):
            """Return a real schedule with one corrupted server identifier.

            Args:
                prepared: Valid test input.

            Returns:
                ScheduleResult: Deliberately invalid assignments for a rejection test.
            """
            result=super().solve(prepared)
            return replace(result,assignments=(replace(result.assignments[0],server_id='missing'),
                                               *result.assignments[1:]))
    def forbidden(*args, **kwargs):
        """Fail if invalid output reaches metric calculation.

        Args:
            *args: Intercepted positional arguments.
            **kwargs: Intercepted keyword arguments.

        Returns:
            None. Calls raise an assertion error.

        Raises:
            AssertionError: Metrics were requested for invalid output.
        """
        raise AssertionError('Invalid output reached metrics')
    monkeypatch.setattr(MetricsCalculator,'calculate',forbidden)
    with pytest.raises(ValueError,match='Invalid benchmark schedule'):
        BenchmarkRunner().run([CorruptGreedy()],prepared)


@pytest.mark.parametrize('repetitions',[True,1.5,'2'])
def test_benchmark_rejects_invalid_repetition_types(repetitions, prepared):
    """Require an actual positive integer repetition count.

    Args:
        repetitions: Wrong-typed repetition value, including bool.
        prepared: Valid prepared input.

    Returns:
        None. Invalid types raise ValueError without running a scheduler.
    """
    with pytest.raises(ValueError):
        BenchmarkRunner().run([GreedyScheduler()],prepared,repetitions)


def test_benchmark_rejects_mismatched_original_values(prepared):
    """Reject same-ID raw context with demands different from the prepared problem.

    Args:
        prepared: Valid prepared instance whose first job requires two CPU cores.

    Returns:
        None. Incorrect original context cannot produce misleading resource metrics.
    """
    changed=(replace(prepared.jobs[0],cpu=1),prepared.jobs[1])
    with pytest.raises(ValueError,match='do not match'):
        BenchmarkRunner().run([GreedyScheduler()],prepared,submissions=changed)
