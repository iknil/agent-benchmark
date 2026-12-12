"""Render a benchmark summary and actionable grading notes."""

from pathlib import Path
from statistics import mean

from agent_bench.models import RunManifest, RunSummary, TrialResult

_ICONS = {
    "passed": "✓",
    "failed": "✗",
    "pending_review": "◷",
    "timeout": "⏱",
    "error": "!",
}


def _cell(text: object) -> str:
    return str(text).replace("|", r"\|").replace("\n", " ")


def _row(*values: object) -> str:
    return "| " + " | ".join(map(_cell, values)) + " |"


def _score(trials: list[TrialResult]) -> str:
    scores = [
        trial.overall_score for trial in trials if trial.overall_score is not None
    ]
    return f"{mean(scores):.3f}" if scores else "—"


def _pass_rate(trials: list[TrialResult]) -> str:
    completed = [trial for trial in trials if trial.overall_status != "pending_review"]
    return (
        f"{sum(trial.overall_status == 'passed' for trial in completed) / len(completed):.1%}"
        if completed
        else "—"
    )


def _tokens(trials: list[TrialResult]) -> str:
    totals = [
        usage.total_tokens
        for trial in trials
        if (usage := trial.harness_result.token_usage)
        and usage.total_tokens is not None
    ]
    return str(sum(totals)) if totals else "—"


def render_report(manifest: RunManifest, summary: RunSummary) -> str:
    results = summary.results
    lines = [
        "# Benchmark Report",
        "",
        "## Run Metadata",
        "",
        f"- Run ID: `{manifest.run_id}`",
        f"- Timestamp: {manifest.timestamp.isoformat()}",
        f"- Tasks: {len(manifest.tasks)}",
        f"- Targets: {len(manifest.targets)}",
        f"- Trials per cell: {manifest.trials}",
        f"- Git commit: {manifest.git_commit or '—'}",
        "",
        "## Leaderboard by Target",
        "",
        _row(
            "Target ID",
            "Harness",
            "Model",
            "Pass Rate",
            "Avg Score",
            "Pending Review",
            "Avg Duration (s)",
            "Avg Tool Calls",
            "Total Tokens",
        ),
        _row(*(["---"] * 9)),
    ]
    by_target = {
        target: [trial for trial in results if trial.target_id == target]
        for target in manifest.targets
    }
    for target, trials in by_target.items():
        if trials:
            lines.append(
                _row(
                    target,
                    trials[0].harness,
                    trials[0].model or "—",
                    _pass_rate(trials),
                    _score(trials),
                    sum(t.overall_status == "pending_review" for t in trials),
                    f"{mean(t.harness_result.duration_seconds for t in trials):.2f}",
                    f"{mean(t.harness_result.tool_calls_count for t in trials):.1f}",
                    _tokens(trials),
                )
            )
    lines += [
        "",
        "Pass rate uses trials with a resolved status. Average score uses trials with scores.",
        "",
        "## Category Breakdown",
        "",
        _row("Target ID", "Category", "Pass Rate", "Avg Score"),
        _row(*(["---"] * 4)),
    ]
    for target, trials in by_target.items():
        for category in sorted({trial.task_category for trial in trials}):
            group = [trial for trial in trials if trial.task_category == category]
            lines.append(_row(target, category, _pass_rate(group), _score(group)))

    lines += [
        "",
        "## Task × Target Matrix",
        "",
        _row("Task", *manifest.targets),
        _row(*(["---"] * (len(manifest.targets) + 1))),
    ]
    for task in manifest.tasks:
        cells = []
        for trials in by_target.values():
            entries = []
            for trial in trials:
                if trial.task_id == task:
                    score = _score([trial])
                    entries.append(
                        f"T{trial.trial_index} {_ICONS[trial.overall_status]} "
                        f"{score} ({trial.harness_result.duration_seconds:.2f}s)"
                    )
            cells.append("<br>".join(entries) or "—")
        lines.append(_row(task, *cells))

    lines += ["", "## Failure & Pending Review Notes", ""]
    notes = []
    for trial in results:
        label = f"`{trial.task_id}` / `{trial.target_id}` / trial {trial.trial_index}"
        if trial.harness_result.error or trial.harness_result.exit_code:
            message = (
                trial.harness_result.error
                or f"Exit code {trial.harness_result.exit_code}"
            )
            notes.append(f"- {label} — {_cell(message.splitlines()[0])}")
        for grade in trial.grader_results:
            name = _cell(grade.grader_name)
            if grade.status == "pending_review":
                manual = grade.details["manual_file"]
                trial_directory = Path(trial.artifacts_dir).name
                notes.append(
                    f"- {label} — {name} needs review. Fill in "
                    f"`trials/{trial_directory}/{manual}` and run `agent-bench grade <run_dir>`."
                )
            elif grade.status in ("failed", "error"):
                checks = [
                    item.get("cmd") or item.get("kind")
                    for item in grade.details.get("checks", [])
                    if not item["passed"]
                ]
                detail = grade.details.get("error") or ", ".join(checks)
                notes.append(
                    f"- {label} — {name} ({grade.status})"
                    + (f": {_cell(detail)}" if detail else "")
                )
    lines.extend(notes or ["All trials passed."])
    return "\n".join(lines) + "\n"


def write_report(run_dir: Path, manifest: RunManifest, summary: RunSummary) -> Path:
    path = run_dir / "report.md"
    path.write_text(render_report(manifest, summary), encoding="utf-8")
    return path
