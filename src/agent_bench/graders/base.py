"""Shared grader inputs and dispatch."""

from dataclasses import dataclass
from pathlib import Path

from agent_bench.harnesses.base import HarnessAdapter
from agent_bench.models import (
    CommandGraderSpec,
    GraderResult,
    GraderSpec,
    OutputCheckGraderSpec,
    TargetSpec,
    TaskSpec,
)


@dataclass(frozen=True)
class GraderContext:
    task: TaskSpec
    task_dir: Path
    workspace_dir: Path
    artifacts_dir: Path
    final_response: str
    judge_target: TargetSpec | None = None
    judge_adapter: HarnessAdapter | None = None
    archived_submissions: bool = False


def workspace_path(workspace: Path, relative: str) -> Path:
    root = workspace.resolve()
    path = (root / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(root):
        raise ValueError("File path must stay inside the workspace")
    return path


def _grade(spec: GraderSpec, context: GraderContext) -> GraderResult:
    from agent_bench.graders.command import CommandGrader
    from agent_bench.graders.output_check import OutputCheckGrader
    from agent_bench.graders.rubric import RubricGrader

    if isinstance(spec, CommandGraderSpec):
        return CommandGrader().grade(spec, context)
    if isinstance(spec, OutputCheckGraderSpec):
        return OutputCheckGrader().grade(spec, context)
    return RubricGrader().grade(spec, context)


def grade_trial(context: GraderContext) -> list[GraderResult]:
    return [_grade(spec, context) for spec in context.task.graders]
