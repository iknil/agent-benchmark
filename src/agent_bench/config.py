"""Load benchmark targets and find task specifications."""

from collections.abc import Collection
from pathlib import Path

import yaml

from agent_bench.models import BenchModel, TargetSpec, TaskSpec


class TargetMatrix(BenchModel):
    targets: list[TargetSpec]


def load_targets(path: Path) -> list[TargetSpec]:
    matrix = TargetMatrix.model_validate(
        yaml.safe_load(path.read_text(encoding="utf-8"))
    )
    if len({target.id for target in matrix.targets}) != len(matrix.targets):
        raise ValueError("Duplicate target IDs")
    return matrix.targets


def load_task(path: Path) -> TaskSpec:
    return TaskSpec.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def discover_tasks(
    tasks_dir: Path = Path("tasks"),
    *,
    task_ids: Collection[str] = (),
    categories: Collection[str] = (),
    tags: Collection[str] = (),
) -> list[tuple[TaskSpec, Path]]:
    tasks = []
    seen = set()
    for path in sorted(tasks_dir.glob("*/*/task.yaml")):
        task = load_task(path)
        if task.id in seen:
            raise ValueError(f"Duplicate task ID: {task.id}")
        seen.add(task.id)
        if task_ids and task.id not in task_ids:
            continue
        if categories and task.category not in categories:
            continue
        if tags and not set(tags).issubset(task.tags):
            continue
        tasks.append((task, path.parent))
    return tasks
