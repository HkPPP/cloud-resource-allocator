"""Command-line interface for scheduling configuration and execution."""
import argparse
from dataclasses import asdict, replace
import json
from .evaluation.metrics import MetricsCalculator
from .io import load_config, load_jobs, load_servers, serialize_result
from .preprocessing import validate_jobs
from .schedulers.csp import CSPScheduler
from .schedulers.greedy import GreedyScheduler

def main(argv: list[str] | None = None) -> int:
    """Parse explicit paths relative to the current directory and run the pipeline.

    Unavailable features exit with status 2 and an explanatory message.
    File and validation errors receive concise messages. Successful execution
    prints one complete JSON ScheduleResult to standard output. --metrics adds
    independently validated schedule-quality and utilization metrics. Unsupported
    algorithms retain the explicit unavailable-feature error path.

    Args:
        argv: Command-line arguments without the executable name. None reads
            sys.argv[1:]; an empty list uses parser defaults.

    Returns:
        int: Zero after the serialized schedule has been printed successfully.
            Help and error paths exit with SystemExit instead of returning.

    Raises:
        SystemExit: Zero for help, or two for argument, file, validation and
            unavailable-feature errors.
    """
    parser = argparse.ArgumentParser(description="Intelligent Cloud Resource Scheduler")
    parser.add_argument("--config", default="config/default.json")
    parser.add_argument("--jobs", default="data/jobs.json")
    parser.add_argument("--servers", default="data/servers.json")
    parser.add_argument("--algorithm", choices=("greedy", "csp"), default="greedy")
    parser.add_argument("--pruning", dest="use_pruning", action=argparse.BooleanOptionalAction,
                        help="Override CSP branch-and-bound pruning from the configuration")
    parser.add_argument("--phase-timing", dest="collect_phase_timing", action=argparse.BooleanOptionalAction,
                        help="Override CSP bounds and propagation timing from the configuration")
    parser.add_argument("--metrics", action="store_true",
                        help="Include quality and full-horizon utilization metrics in JSON output")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        overrides = {
            name: value for name in ("use_pruning", "collect_phase_timing")
            if (value := getattr(args, name)) is not None
        }
        config = replace(config, **overrides)
        jobs = load_jobs(args.jobs)
        servers = load_servers(args.servers)
        scheduler = GreedyScheduler() if args.algorithm == "greedy" else CSPScheduler()
        result = scheduler.schedule(jobs, servers, config)
        output = serialize_result(result)
        if args.metrics:
            valid_jobs, _ = validate_jobs(jobs, config)
            invalid_ids = {record.job_id for record in result.invalid_jobs}
            valid_jobs = tuple(job for job in valid_jobs if job.job_id not in invalid_ids)
            metrics = MetricsCalculator().calculate(result, valid_jobs, servers, config)
            payload = json.loads(output)
            payload["metrics"] = asdict(metrics)
            output = json.dumps(payload, indent=2, ensure_ascii=True, allow_nan=False)
        print(output)
        return 0
    except (NotImplementedError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f"{error}\n")
