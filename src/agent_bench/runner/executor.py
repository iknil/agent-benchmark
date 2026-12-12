"""Execute trial matrices and refresh saved rubric grades."""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from uuid import uuid4

from agent_bench.graders.base import GraderContext, grade_trial
from agent_bench.graders.rubric import RubricGrader
from agent_bench.harnesses.base import HarnessRequest
from agent_bench.harnesses.registry import get_adapter
from agent_bench.models import (
    GraderResult,
    HarnessResult,
    RubricGraderSpec,
    RunManifest,
    RunSummary,
    TargetSpec,
    TaskSpec,
    TrialResult,
    TrialStatus,
)
from agent_bench.privacy.scanner import scan_paths
from agent_bench.reporting.markdown import write_report
from agent_bench.reporting.store import (
    load_manifest,
    load_trial,
    save_json,
    save_manifest,
    save_summary,
    save_trial,
)
from agent_bench.runner.workspace import (
    capture_diff,
    cleanup_workspace,
    prepare_workspace,
)


def _overall(
    harness: HarnessResult, grades: list[GraderResult]
) -> tuple[TrialStatus, float | None]:
    if harness.timed_out:
        return "timeout", 0.0
    statuses = {grade.status for grade in grades}
    if "error" in statuses:
        return "error", None
    if "pending_review" in statuses and "failed" not in statuses:
        return "pending_review", None
    if (harness.exit_code or harness.error) and "passed" not in statuses:
        return "error", None
    if "pending_review" in statuses:
        return "failed", None
    weighted = sum((grade.score or 0.0) * grade.weight for grade in grades)
    score = weighted / sum(grade.weight for grade in grades) if grades else 1.0
    return ("failed" if "failed" in statuses else "passed"), score


def _artifact_dir(run_dir: Path, task_id: str, target_id: str, index: int) -> Path:
    # Escape the separator inside IDs so distinct matrix entries cannot collide.
    task_id = task_id.replace("__", "%5F%5F")
    target_id = target_id.replace("__", "%5F%5F")
    return run_dir / "trials" / f"{task_id}__{target_id}__t{index}"


def _harness_error(artifacts: Path, message: str) -> HarnessResult:
    stdout = artifacts / "stdout.log"
    stderr = artifacts / "stderr.log"
    if not stdout.exists():
        stdout.write_text("", encoding="utf-8")
    if not stderr.exists():
        stderr.write_text(message, encoding="utf-8")
    return HarnessResult(
        exit_code=-1,
        timed_out=False,
        duration_seconds=0.0,
        final_response="",
        raw_stdout_path=str(stdout),
        raw_stderr_path=str(stderr),
        error=message,
    )


def _run_trial(
    run_dir: Path,
    task: TaskSpec,
    task_dir: Path,
    target: TargetSpec,
    index: int,
    judge_target: TargetSpec | None,
    keep_workspaces: bool,
) -> TrialResult:
    started = datetime.now(UTC)
    artifacts = _artifact_dir(run_dir, task.id, target.id, index)
    artifacts.mkdir(parents=True)
    workspace = None
    diff = None
    grades = []
    try:
        try:
            workspace = prepare_workspace(task, task_dir)
            if keep_workspaces:
                (artifacts / "workspace_path.txt").write_text(
                    str(workspace) + "\n", encoding="utf-8"
                )
            harness = get_adapter(target.harness).run(
                HarnessRequest(
                    prompt=task.prompt,
                    target=target,
                    workspace_dir=workspace,
                    artifacts_dir=artifacts,
                    timeout_seconds=target.timeout_seconds or task.timeout_seconds,
                )
            )
        except (OSError, ValueError, subprocess.SubprocessError, RuntimeError) as exc:
            harness = _harness_error(artifacts, str(exc))
        (artifacts / "final_response.md").write_text(
            harness.final_response, encoding="utf-8"
        )
        if workspace is not None:
            try:
                diff = capture_diff(workspace, artifacts)
            except (OSError, IndexError, subprocess.SubprocessError) as exc:
                (artifacts / "workspace_diff_error.txt").write_text(
                    str(exc), encoding="utf-8"
                )
            grades = grade_trial(
                GraderContext(
                    task,
                    task_dir,
                    workspace,
                    artifacts,
                    harness.final_response,
                    judge_target,
                )
            )
        status, score = _overall(harness, grades)
        trial = TrialResult(
            run_id=run_dir.name,
            task_id=task.id,
            task_category=task.category,
            target_id=target.id,
            harness=target.harness,
            model=target.model,
            trial_index=index,
            started_at=started,
            finished_at=datetime.now(UTC),
            harness_result=harness,
            grader_results=grades,
            overall_status=status,
            overall_score=score,
            diff_path=str(diff) if diff else None,
            artifacts_dir=str(artifacts),
        )
        save_trial(artifacts, trial)
        return trial
    finally:
        if workspace is not None:
            cleanup_workspace(workspace, keep=keep_workspaces)


def _git_head() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            timeout=5,
            text=True,
            start_new_session=True,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _publish(run_dir: Path, manifest: RunManifest, results: list[TrialResult]) -> None:
    summary = RunSummary(run_id=manifest.run_id, results=results)
    save_summary(run_dir, summary)
    write_report(run_dir, manifest, summary)


def run_benchmark(
    tasks: list[tuple[TaskSpec, Path]],
    targets: list[TargetSpec],
    *,
    output_dir: Path = Path("runs"),
    trials: int = 1,
    concurrency: int = 1,
    judge_target: TargetSpec | None = None,
    skip_privacy_check: bool = False,
    keep_workspaces: bool = False,
) -> Path:
    if trials < 1 or concurrency < 1:
        raise ValueError("Trials and concurrency must be at least one")
    if not tasks or not targets:
        raise ValueError("Select at least one task and one target")
    if len({task.id for task, _ in tasks}) != len(tasks) or len(
        {target.id for target in targets}
    ) != len(targets):
        raise ValueError("Task and target IDs must be unique")
    if not skip_privacy_check:
        privacy = scan_paths(task_dir for _, task_dir in tasks)
        if privacy.has_errors:
            errors = sum(finding.severity == "error" for finding in privacy.findings)
            raise ValueError(
                f"Privacy preflight found {errors} error(s). Run privacy scan for details."
            )

    timestamp = datetime.now(UTC)
    run_id = f"{timestamp:%Y%m%d-%H%M%S}-{uuid4().hex[:8]}"
    run_dir = output_dir.resolve() / run_id
    run_dir.mkdir(parents=True)
    manifest = RunManifest(
        run_id=run_id,
        timestamp=timestamp,
        tasks=[task.id for task, _ in tasks],
        targets=[target.id for target in targets],
        trials=trials,
        git_commit=_git_head(),
    )
    save_manifest(run_dir, manifest)
    for task, _ in tasks:
        save_json(run_dir / "task_specs" / f"{task.id}.json", task)

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [
            pool.submit(
                _run_trial,
                run_dir,
                task,
                task_dir.resolve(),
                target,
                index,
                judge_target,
                keep_workspaces,
            )
            for (task, task_dir), target, index in product(
                tasks, targets, range(1, trials + 1)
            )
        ]
        results = [future.result() for future in futures]
    _publish(run_dir, manifest, results)
    return run_dir


def regrade_run(run_dir: Path, *, judge_target: TargetSpec | None = None) -> RunSummary:
    run_dir = run_dir.resolve()
    manifest = load_manifest(run_dir)
    tasks = {
        task_id: TaskSpec.model_validate_json(
            (run_dir / "task_specs" / f"{task_id}.json").read_bytes()
        )
        for task_id in manifest.tasks
    }
    results = []
    for task_id, target_id, index in product(
        manifest.tasks, manifest.targets, range(1, manifest.trials + 1)
    ):
        artifacts = _artifact_dir(run_dir, task_id, target_id, index)
        trial = load_trial(artifacts)
        task = tasks[task_id]
        context = GraderContext(
            task=task,
            task_dir=artifacts,
            workspace_dir=artifacts,
            artifacts_dir=artifacts,
            final_response=(artifacts / "final_response.md").read_text(
                encoding="utf-8"
            ),
            judge_target=judge_target,
            archived_submissions=True,
        )
        for position, (spec, previous) in enumerate(
            zip(task.graders, trial.grader_results)
        ):
            if isinstance(spec, RubricGraderSpec):
                updated = RubricGrader().grade(spec, context)
                if not (
                    judge_target is None
                    and updated.status == "pending_review"
                    and previous.details.get("source") == "llm_judge"
                ):
                    trial.grader_results[position] = updated
        trial.overall_status, trial.overall_score = _overall(
            trial.harness_result, trial.grader_results
        )
        save_trial(artifacts, trial)
        results.append(trial)
    _publish(run_dir, manifest, results)
    return RunSummary(run_id=manifest.run_id, results=results)
