import pytest

from dataclasses import replace
from cloud_scheduler.models import Assignment, ScheduleResult, UnscheduledJob, Job
from cloud_scheduler.evaluation.validator import ScheduleValidator

def test_valid_and_boundary(jobs,servers,config):
    """Verify valid and boundary.

    Args:
        jobs: Fixture containing valid jobs a and b, each requesting two CPU cores and
            four GB RAM for 15 minutes.
        servers: Fixture containing the GPU server first and CPU-only server second;
            both have four CPU cores.
        config: Fixture containing a 60-minute horizon and 15-minute slot resolution,
            unless overridden in this case.

    Returns:
        None. Test assertions report behavioral failures through pytest.
    """
    r=ScheduleResult('test',(Assignment('a','gpu',0,15,0),Assignment('b','gpu',15,30,1)))
    assert ScheduleValidator().validate_schedule(r,jobs,servers,config).valid

@pytest.mark.parametrize('kind',['overflow','time','duplicate','missing','status_overlap','unknown_server','wrong_duration','wrong_index','pin','affinity'])
def test_invalid_output(kind,jobs,servers,config):
    """Verify invalid output.

    Args:
        kind: Named hard-constraint or output-accounting violation introduced by this
            case.
        jobs: Fixture containing valid jobs a and b, each requesting two CPU cores and
            four GB RAM for 15 minutes.
        servers: Fixture containing the GPU server first and CPU-only server second;
            both have four CPU cores.
        config: Fixture containing a 60-minute horizon and 15-minute slot resolution,
            unless overridden in this case.

    Returns:
        None. Test assertions report behavioral failures through pytest.
    """
    js=list(jobs); assignments=[Assignment('a','gpu',0,15,0),Assignment('b','gpu',0,15,1)]; unscheduled=()
    if kind=='overflow': js=[replace(j,cpu=3) for j in js]
    if kind=='time': assignments[0]=replace(assignments[0],start_minute=60,end_minute=75)
    if kind=='duplicate': assignments.append(assignments[0])
    if kind=='missing': assignments.pop()
    if kind=='status_overlap': unscheduled=(UnscheduledJob(0,'a'),)
    if kind=='unknown_server': assignments[0]=replace(assignments[0],server_id='absent')
    if kind=='wrong_duration': assignments[0]=replace(assignments[0],end_minute=30)
    if kind=='wrong_index': assignments[0]=replace(assignments[0],input_index=99)
    if kind=='pin': js[0]=replace(js[0],required_server_id='cpu')
    if kind=='affinity': js[0]=replace(js[0],different_server_from=('b',))
    report=ScheduleValidator().validate_schedule(ScheduleResult('test',tuple(assignments),unscheduled_jobs=unscheduled),js,servers,config)
    assert not report.valid
    assert report.errors or report.constraint_violations

def test_relationship_conflict_with_nonoverlapping_times(jobs,servers,config):
    """Verify relationship conflict with nonoverlapping times.

    Args:
        jobs: Fixture containing valid jobs a and b, each requesting two CPU cores and
            four GB RAM for 15 minutes.
        servers: Fixture containing the GPU server first and CPU-only server second;
            both have four CPU cores.
        config: Fixture containing a 60-minute horizon and 15-minute slot resolution,
            unless overridden in this case.

    Returns:
        None. Test assertions report behavioral failures through pytest.
    """
    js=[replace(jobs[0],same_server_as=('b',)),jobs[1]]
    r=ScheduleResult('test',(Assignment('a','gpu',0,15,0),Assignment('b','cpu',15,30,1)))
    assert not ScheduleValidator().validate_schedule(r,js,servers,config).valid

@pytest.mark.parametrize('field,capacity',[('cpu',4),('ram_gb',16),('gpu',1),('storage_gb',100)])
def test_validator_detects_each_resource_overflow(field,capacity,jobs,servers,config):
    """Verify validator detects each resource overflow.

    Args:
        field: Resource field whose capacity, type or numerical boundary is being
            tested.
        capacity: Exact capacity of the selected server resource, in the resource's
            native units.
        jobs: Fixture containing valid jobs a and b, each requesting two CPU cores and
            four GB RAM for 15 minutes.
        servers: Fixture containing the GPU server first and CPU-only server second;
            both have four CPU cores.
        config: Fixture containing a 60-minute horizon and 15-minute slot resolution,
            unless overridden in this case.

    Returns:
        None. Test assertions report behavioral failures through pytest.
    """
    js=[replace(j,**{field:capacity}) for j in jobs]
    result=ScheduleResult('test',(Assignment('a','gpu',0,15,0),Assignment('b','gpu',0,15,1)))
    report=ScheduleValidator().validate_schedule(result,js,servers,config)
    assert not report.valid and report.constraint_violations

def test_validator_does_not_consult_mutable_tracker(monkeypatch,jobs,servers,config):
    """Verify validator does not consult mutable tracker.

    Args:
        monkeypatch: pytest fixture used to replace mutable tracker access with a
            fail-fast function.
        jobs: Fixture containing valid jobs a and b, each requesting two CPU cores and
            four GB RAM for 15 minutes.
        servers: Fixture containing the GPU server first and CPU-only server second;
            both have four CPU cores.
        config: Fixture containing a 60-minute horizon and 15-minute slot resolution,
            unless overridden in this case.

    Returns:
        None. Test assertions report behavioral failures through pytest.
    """
    from cloud_scheduler.state import ScheduleState
    def forbidden(*args,**kwargs):
        """Fail immediately if independent validation touches mutable solver state.

        Args:
            None.
            *args: Positional arguments intercepted from forbidden tracker access.
            **kwargs: Keyword arguments intercepted from forbidden tracker access.

        Returns:
            None. Test assertions report behavioral failures through pytest.

        Raises:
            AssertionError: Mutable solver state was consulted during independent
                validation.
        """
        raise AssertionError('Validator accessed mutable scheduling state')
    monkeypatch.setattr(ScheduleState,'__init__',forbidden)
    monkeypatch.setattr(ScheduleState,'get_usage',forbidden)
    result=ScheduleResult('test',(Assignment('a','gpu',0,15,0),Assignment('b','cpu',0,15,1)))
    assert ScheduleValidator().validate_schedule(result,jobs,servers,config).valid

def test_all_unscheduled_is_a_valid_complete_result(jobs,servers,config):
    """Verify all unscheduled is a valid complete result.

    Args:
        jobs: Fixture containing valid jobs a and b, each requesting two CPU cores and
            four GB RAM for 15 minutes.
        servers: Fixture containing the GPU server first and CPU-only server second;
            both have four CPU cores.
        config: Fixture containing a 60-minute horizon and 15-minute slot resolution,
            unless overridden in this case.

    Returns:
        None. Test assertions report behavioral failures through pytest.
    """
    result=ScheduleResult('test',unscheduled_jobs=tuple(UnscheduledJob(i,j.job_id) for i,j in enumerate(jobs)))
    assert ScheduleValidator().validate_schedule(result,jobs,servers,config).valid

def test_valid_job_cannot_be_disguised_as_invalid(jobs,servers,config):
    """Verify valid job cannot be disguised as invalid.

    Args:
        jobs: Fixture containing valid jobs a and b, each requesting two CPU cores and
            four GB RAM for 15 minutes.
        servers: Fixture containing the GPU server first and CPU-only server second;
            both have four CPU cores.
        config: Fixture containing a 60-minute horizon and 15-minute slot resolution,
            unless overridden in this case.

    Returns:
        None. Test assertions report behavioral failures through pytest.
    """
    from cloud_scheduler.models import InvalidJob
    result=ScheduleResult('test',invalid_jobs=(InvalidJob(0,'a',('INVALID_RESOURCE',),('Claimed negative CPU',)),),
                          unscheduled_jobs=(UnscheduledJob(1,'b'),))
    assert not ScheduleValidator().validate_schedule(result,jobs,servers,config).valid


@pytest.mark.parametrize('kind', ['assignment_type','collection_type','bad_index','bad_time',
    'error_string','error_lengths','wrong_codes','invalid_unscheduled','invalid_scheduled',
    'duplicate_input','timeout_proof','bad_runtime','bad_nodes','bad_statistics'])
def test_malformed_or_misclassified_results_return_reports(kind, jobs, servers, config):
    """Reject malformed output and unsupported validity claims without crashing.

    Args:
        kind: Output shape, status-accounting or performance invariant to violate.
        jobs: Original valid test submissions.
        servers: Available inventory for independent validation.
        config: Valid scheduling horizon and resolution.

    Returns:
        None. Each result produces a nonempty invalid report rather than an exception.
    """
    from cloud_scheduler.models import InvalidJob
    raw = list(jobs)
    result = ScheduleResult('test',unscheduled_jobs=tuple(
        UnscheduledJob(i,j.job_id) for i,j in enumerate(jobs)))
    if kind == 'assignment_type': result=replace(result,assignments=({'job_id':'a'},))
    if kind == 'collection_type': result=replace(result,assignments=None)
    if kind == 'bad_index': result=replace(result,assignments=(Assignment('a','gpu',0,15,True),))
    if kind == 'bad_time': result=replace(result,assignments=(Assignment('a','gpu',[],15,0),))
    if kind in ('error_string','error_lengths','wrong_codes'):
        raw=[{}]
        record=InvalidJob(0,None,('INVALID_RECORD',),('Invalid record',))
        if kind == 'error_string': record=replace(record,error_codes='MISSING_FIELD')
        if kind == 'error_lengths': record=replace(record,error_codes=('MISSING_FIELD',),reasons=())
        result=ScheduleResult('test',invalid_jobs=(record,))
    if kind in ('invalid_unscheduled','invalid_scheduled'):
        raw=[replace(jobs[0],cpu=-1)]
        result=ScheduleResult('test',unscheduled_jobs=(UnscheduledJob(0,'a'),))
        if kind == 'invalid_scheduled':
            result=ScheduleResult('test',assignments=(Assignment('a','gpu',0,15,0),))
    if kind == 'duplicate_input':
        raw=[jobs[0],jobs[0]]
        result=ScheduleResult('test',unscheduled_jobs=(UnscheduledJob(0,'a'),UnscheduledJob(1,'a')))
    if kind == 'timeout_proof': result=replace(result,timed_out=True,optimality_proven=True)
    if kind == 'bad_runtime': result=replace(result,runtime_ms=float('nan'))
    if kind == 'bad_nodes': result=replace(result,search_nodes=True)
    if kind == 'bad_statistics': result=replace(result,statistics={'bad':float('inf')})
    report=ScheduleValidator().validate_schedule(result,raw,servers,config)
    assert not report.valid and (report.errors or report.constraint_violations)


def test_validator_rechecks_mixed_invalid_batch(servers, config):
    """Accept genuine malformed records and valid omissions with original indices.

    Args:
        servers: Valid heterogeneous inventory.
        config: Scheduling horizon used to resolve default deadlines.

    Returns:
        None. A real mixed Greedy result is independently validated.
    """
    from cloud_scheduler.schedulers.greedy import GreedyScheduler
    raw=[{},Job('ok',1,1,15),Job('large',1,1,15,gpu=99),Job('dup',1,1,15),Job('dup',1,1,15)]
    result=GreedyScheduler().schedule(raw,servers,config)
    report=ScheduleValidator().validate_schedule(result,raw,servers,config)
    assert report.valid and not report.errors and not report.constraint_violations
    assert len(result.invalid_jobs)==3 and len(result.unscheduled_jobs)==1


def test_validator_rejects_forged_reference_error(jobs, servers, config):
    """Require independently detected invalid-reference codes on an invalid record.

    Args:
        jobs: Base valid jobs.
        servers: Inventory without the declared missing server.
        config: Valid time configuration.

    Returns:
        None. A fabricated error code cannot excuse an actually invalid request.
    """
    from cloud_scheduler.models import InvalidJob
    raw=[replace(jobs[0],required_server_id='missing')]
    result=ScheduleResult('test',invalid_jobs=(
        InvalidJob(0,'a',('INVALID_RESOURCE',),('Invented resource error',)),))
    report=ScheduleValidator().validate_schedule(result,raw,servers,config)
    assert not report.valid and any('error codes' in error for error in report.errors)


def test_resource_validation_uses_all_active_jobs_and_half_open_intervals(config):
    """Reconstruct cumulative demand across three jobs and release at shared endpoints.

    Args:
        config: Horizon and slot resolution for final assignments.

    Returns:
        None. Triple overlap overflows; a boundary-touching replacement is feasible.
    """
    from cloud_scheduler.models import Server
    jobs=[Job(str(i),2,1,15,deadline_minute=60) for i in range(3)]
    server=[Server('s',4,4)]
    overlap=ScheduleResult('test',tuple(Assignment(str(i),'s',0,15,i) for i in range(3)))
    assert ScheduleValidator().validate_resource_usage(overlap,jobs,server,config)
    boundary=replace(overlap,assignments=(*overlap.assignments[:2],Assignment('2','s',15,30,2)))
    assert ScheduleValidator().validate_schedule(boundary,jobs,server,config).valid


def test_validator_conditional_edges_do_not_cross_omitted_intermediates(servers, config):
    """Validate direct relationships without taking closure through an omitted job.

    Args:
        servers: Two servers on which the endpoints execute.
        config: Valid planning horizon.

    Returns:
        None. Omitting b permits a and c on different servers.
    """
    raw=[Job('a',1,1,15,same_server_as=('b',),different_server_from=('c',)),
         Job('b',1,1,15,same_server_as=('c',)),Job('c',1,1,15)]
    result=ScheduleResult('test',(Assignment('a','gpu',0,15,0),Assignment('c','cpu',0,15,2)),
                          unscheduled_jobs=(UnscheduledJob(1,'b'),))
    assert ScheduleValidator().validate_schedule(result,raw,servers,config).valid
