"""Command-line entry point for local benchmark workflows."""

import shutil
import subprocess
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text
from yaml import YAMLError

from agent_bench.config import discover_tasks, load_targets
from agent_bench.models import TargetSpec
from agent_bench.privacy.redactor import redact_directory
from agent_bench.privacy.rules import DEFAULT_MAP, load_rules
from agent_bench.privacy.scanner import PrivacyReport, scan_paths
from agent_bench.reporting.markdown import write_report
from agent_bench.reporting.store import load_manifest, load_summary
from agent_bench.runner.executor import regrade_run, run_benchmark

app = typer.Typer(no_args_is_help=True)
privacy_app = typer.Typer(no_args_is_help=True)
tasks_app = typer.Typer(no_args_is_help=True)
app.add_typer(privacy_app, name="privacy")
app.add_typer(tasks_app, name="tasks")

EXAMPLE_TARGETS = Path("configs/targets.example.yaml")
LOCAL_TARGETS = Path("configs/targets.local.yaml")


def _fail(exc: Exception) -> typer.Exit:
    typer.echo(f"Error: {exc}", err=True)
    return typer.Exit(1)


def _print_report(report: PrivacyReport, *, strict: bool = False) -> None:
    for finding in report.findings:
        typer.echo(
            f"{finding.path}:{finding.line_number}: {finding.severity} "
            f"{finding.rule_id} {finding.snippet}"
        )
    typer.echo(
        f"Scanned {report.scanned_files} files; {len(report.findings)} findings."
    )
    if report.has_errors or (strict and report.findings):
        raise typer.Exit(1)


def _table(title: str, *columns: str) -> Table:
    return Table(*columns, title=title)


@app.command()
def doctor() -> None:
    """Check harness binaries and local configuration."""
    table = _table("Benchmark environment", "Check", "Status")
    for binary in ("codex", "agy", "dsh", "git", "python3"):
        path = shutil.which(binary)
        status = "Missing"
        if path:
            try:
                result = subprocess.run(
                    [path, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    start_new_session=True,
                    check=False,
                )
                lines = (result.stdout or result.stderr).strip().splitlines()
                status = lines[0] if lines and result.returncode == 0 else "Found"
            except (OSError, subprocess.TimeoutExpired):
                status = "Found (version unavailable)"
        table.add_row(binary, Text(status))
    table.add_row(
        str(DEFAULT_MAP), "Present" if DEFAULT_MAP.is_file() else "Missing (optional)"
    )
    Console().print(table)


@tasks_app.command("list")
def tasks_list(
    tasks_dir: Path = Path("tasks"),
    category: Annotated[list[str] | None, typer.Option()] = None,
    tag: Annotated[list[str] | None, typer.Option()] = None,
) -> None:
    """List tasks with optional category and tag filters."""
    try:
        tasks = discover_tasks(tasks_dir, categories=category or (), tags=tag or ())
    except (OSError, ValueError, YAMLError) as exc:
        raise _fail(exc) from exc
    table = _table("Benchmark tasks", "ID", "Category", "Title", "Tags")
    table.columns[0].no_wrap = True
    for task, _ in tasks:
        table.add_row(
            task.id, task.category, Text(task.title), Text(", ".join(task.tags))
        )
    Console().print(table)


@privacy_app.command("scan")
def privacy_scan(
    paths: Annotated[list[Path] | None, typer.Argument()] = None,
    rules: Annotated[Path | None, typer.Option("--rules")] = None,
    redaction_map: Annotated[Path | None, typer.Option("--redaction-map")] = None,
    strict: bool = False,
) -> None:
    """Check files for sensitive material."""
    if paths is None:
        paths = [
            path
            for name in ("tasks", "configs", "docs", "README.md")
            if (path := Path(name)).exists()
        ]
    try:
        report = scan_paths(paths, rules=load_rules(rules), redaction_map=redaction_map)
    except (OSError, ValueError, YAMLError) as exc:
        raise _fail(exc) from exc
    _print_report(report, strict=strict)


@privacy_app.command("redact")
def privacy_redact(
    input_dir: Annotated[Path, typer.Option("--input")],
    output_dir: Annotated[Path, typer.Option("--output")],
    mapping: Annotated[Path, typer.Option("--map")] = DEFAULT_MAP,
    force: bool = False,
) -> None:
    """Copy a draft with configured replacements and scan the result."""
    try:
        report = redact_directory(input_dir, output_dir, mapping, force=force)
    except (OSError, ValueError, YAMLError) as exc:
        raise _fail(exc) from exc
    _print_report(report)


def _targets(path: Path | None) -> dict[str, TargetSpec]:
    return {
        target.id: target
        for target in load_targets(
            path or (LOCAL_TARGETS if LOCAL_TARGETS.is_file() else EXAMPLE_TARGETS)
        )
    }


def _named_targets(ids: list[str], matrix: dict[str, TargetSpec]) -> list[TargetSpec]:
    missing = sorted(set(ids) - matrix.keys())
    if missing:
        raise ValueError(f"Unknown target(s): {', '.join(missing)}")
    return [matrix[target_id] for target_id in dict.fromkeys(ids)]


def _show_summary(run_dir: Path) -> None:
    summary = load_summary(run_dir)
    table = _table("Trial outcomes", "Status", "Count")
    for status in ("passed", "failed", "pending_review", "error", "timeout"):
        table.add_row(
            status,
            str(sum(trial.overall_status == status for trial in summary.results)),
        )
    Console().print(table)
    typer.echo(f"Report: {run_dir / 'report.md'}")


@app.command("run")
def run_command(
    targets: Path | None = None,
    tasks_dir: Path = Path("tasks"),
    target: Annotated[list[str] | None, typer.Option()] = None,
    task: Annotated[list[str] | None, typer.Option()] = None,
    category: Annotated[list[str] | None, typer.Option()] = None,
    trials: Annotated[int, typer.Option(min=1)] = 1,
    concurrency: Annotated[int, typer.Option(min=1)] = 1,
    judge_target: str | None = None,
    output_dir: Path = Path("runs"),
    skip_privacy_check: bool = False,
    keep_workspaces: bool = False,
    dry_run: bool = False,
) -> None:
    """Execute a task and target matrix."""
    try:
        matrix = _targets(targets)
        selected = (
            _named_targets(target, matrix)
            if target
            else [item for item in matrix.values() if item.enabled]
        )
        judge = _named_targets([judge_target], matrix)[0] if judge_target else None
        tasks = discover_tasks(
            tasks_dir, task_ids=task or (), categories=category or ()
        )
        missing = sorted(set(task or ()) - {spec.id for spec, _ in tasks})
        if missing:
            raise ValueError(f"Task(s) missing from selection: {', '.join(missing)}")
        if not tasks or not selected:
            raise ValueError("Select at least one task and one target")
        if dry_run:
            table = _table("Dry run", "Task ID", "Target ID", "Trials")
            for spec, _ in tasks:
                for item in selected:
                    table.add_row(spec.id, item.id, str(trials))
            Console().print(table)
            return
        run_dir = run_benchmark(
            tasks,
            selected,
            trials=trials,
            concurrency=concurrency,
            judge_target=judge,
            output_dir=output_dir,
            skip_privacy_check=skip_privacy_check,
            keep_workspaces=keep_workspaces,
        )
        _show_summary(run_dir)
    except (OSError, ValueError, YAMLError) as exc:
        raise _fail(exc) from exc


@app.command("grade")
def grade_command(
    run_dir: Path,
    targets: Path | None = None,
    judge_target: str | None = None,
) -> None:
    """Refresh saved rubric grades and rebuild reports."""
    try:
        judge = (
            _named_targets([judge_target], _targets(targets))[0]
            if judge_target
            else None
        )
        regrade_run(run_dir, judge_target=judge)
        _show_summary(run_dir)
    except (OSError, ValueError, YAMLError) as exc:
        raise _fail(exc) from exc


@app.command("report")
def report_command(run_dir: Path, format: str = "md") -> None:
    """Print the report or its structured summary."""
    if format not in {"md", "json"}:
        raise typer.BadParameter("Choose md or json", param_hint="--format")
    try:
        summary = load_summary(run_dir)
        if format == "json":
            typer.echo(summary.model_dump_json(indent=2))
        else:
            path = write_report(run_dir, load_manifest(run_dir), summary)
            typer.echo(path.read_text(encoding="utf-8"), nl=False)
    except (OSError, ValueError) as exc:
        raise _fail(exc) from exc
