from datetime import UTC, datetime

import pytest
import yaml
from pydantic import ValidationError

from agent_bench.config import discover_tasks, load_targets
from agent_bench.models import (
    CommandGraderSpec,
    OutputCheckGraderSpec,
    RubricGraderSpec,
    RunManifest,
    TaskSpec,
)


def example_task(**overrides):
    return {
        "id": "example-task",
        "title": "Example task",
        "category": "coding",
        "version": "1.0",
        "tags": ["python", "example"],
        "privacy": {"sanitized": True},
        "prompt": "Write a local example.",
        "graders": [
            {"type": "command", "name": "smoke", "commands": [{"cmd": "true"}]},
            {
                "type": "output_check",
                "name": "output",
                "checks": [
                    {"kind": "file_exists", "path": "output.json"},
                    {"kind": "regex_match", "target": "response", "pattern": "^done"},
                    {
                        "kind": "regex_not_match",
                        "target": "file",
                        "path": "output.json",
                        "pattern": "error",
                    },
                    {
                        "kind": "json_subset",
                        "target": "file",
                        "path": "output.json",
                        "expected": {"value": {"ok": True}},
                    },
                ],
            },
            {
                "type": "rubric",
                "name": "review",
                "criteria": [
                    {"id": "clarity", "description": "Clear prose"},
                ],
            },
        ],
        **overrides,
    }


def test_task_grader_discriminators_and_round_trip():
    task = TaskSpec.model_validate(example_task())
    assert [type(grader) for grader in task.graders] == [
        CommandGraderSpec,
        OutputCheckGraderSpec,
        RubricGraderSpec,
    ]
    assert task.graders[0].commands[0].cwd == "workspace"
    assert task.graders[2].criteria[0].max_score == 5
    assert TaskSpec.model_validate_json(task.model_dump_json()) == task
    manifest = RunManifest(
        run_id="example",
        timestamp=datetime.now(UTC),
        tasks=[task.id],
        targets=["mock"],
        trials=1,
    )
    assert RunManifest.model_validate_json(manifest.model_dump_json()) == manifest


@pytest.mark.parametrize(
    "overrides",
    [
        {"category": "unknown"},
        {"timeout_seconds": "30"},
        {"timeout_seconds": 0},
        {"version": 1.0},
        {"privacy": {"sanitized": "true"}},
        {"privacy": {"sanitized": True, "allow_patterns": ["["]}},
        {"graders": [{"type": "unknown"}]},
        {
            "graders": [
                {
                    "type": "output_check",
                    "name": "output",
                    "checks": [
                        {"kind": "regex_match", "target": "file", "pattern": "done"},
                    ],
                }
            ]
        },
    ],
)
def test_invalid_task(overrides):
    with pytest.raises(ValidationError):
        TaskSpec.model_validate(example_task(**overrides))


def test_discovery_and_filters(tmp_path):
    for category, identifier, tags in [
        ("coding", "example-task", ["python", "sample"]),
        ("automation", "example-script", ["shell"]),
    ]:
        folder = tmp_path / category / identifier
        folder.mkdir(parents=True)
        (folder / "task.yaml").write_text(
            yaml.safe_dump(example_task(category=category, id=identifier, tags=tags))
        )
    assert [task.id for task, _ in discover_tasks(tmp_path)] == [
        "example-script",
        "example-task",
    ]
    assert discover_tasks(tmp_path, categories=["coding"], tags=["shell"]) == []
    [(task, directory)] = discover_tasks(
        tmp_path,
        task_ids=["example-task"],
        categories=["coding"],
        tags=["python", "sample"],
    )
    assert directory.name == task.id


def test_targets_validation_and_duplicate_ids(tmp_path):
    path = tmp_path / "targets.yaml"
    target = {
        "id": "example",
        "harness": "mock",
        "enabled": False,
        "options": {"mode": "echo"},
        "env": {"EXAMPLE_SETTING": "yes"},
    }
    path.write_text(yaml.safe_dump({"targets": [target]}))
    [loaded] = load_targets(path)
    assert not loaded.enabled
    assert loaded.env == target["env"]
    path.write_text(yaml.safe_dump({"targets": [target, target]}))
    with pytest.raises(ValueError, match="Duplicate target"):
        load_targets(path)
    path.write_text(yaml.safe_dump({"targets": [{**target, "harness": "unknown"}]}))
    with pytest.raises(ValidationError):
        load_targets(path)
