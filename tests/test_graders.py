import json
import shlex
from pathlib import Path

import pytest
import yaml

from agent_bench.graders.base import GraderContext, grade_trial
from agent_bench.harnesses.mock import MockAdapter
from agent_bench.models import TargetSpec, TaskSpec


@pytest.fixture
def context(tmp_path):
    workspace = tmp_path / "workspace"
    artifacts = tmp_path / "artifacts"
    task_dir = tmp_path / "task"
    for path in (workspace, artifacts, task_dir / "verify"):
        path.mkdir(parents=True)
    (artifacts / "final_response.md").write_text('{"ok": true}')
    task = TaskSpec(
        id="example",
        title="Example",
        category="coding",
        version="1",
        privacy={"sanitized": True},
        prompt="Example",
        graders=[],
    )
    return GraderContext(task, task_dir, workspace, artifacts, '{"ok": true}')


def _grade(context, spec):
    context.task.graders = TaskSpec.model_validate(
        {
            **context.task.model_dump(),
            "graders": [spec],
        }
    ).graders
    return grade_trial(context)[0]


def test_command_grader_environment_and_timeout(context):
    grade = _grade(
        context,
        {
            "type": "command",
            "name": "checks",
            "commands": [
                {
                    "cwd": "verify",
                    "expected_exit_code": 2,
                    "cmd": """
                test "$PWD" = "$BENCH_VERIFY_DIR" &&
                test "$BENCH_VERIFY_DIR" = "$BENCH_TASK_DIR/verify" &&
                test -d "$BENCH_WORKSPACE" &&
                grep -q 'true' "$BENCH_RESPONSE_FILE" || exit 3
                printf 'example stdout'
                printf 'example stderr' >&2
                exit 2
            """,
                },
                {"cmd": "printf 'started'; sleep 10", "timeout_seconds": 1},
            ],
        },
    )
    assert (grade.status, grade.score) == ("failed", 0.5)
    first, second = grade.details["checks"]
    assert (first["stdout"], first["stderr"], first["exit_code"]) == (
        "example stdout",
        "example stderr",
        2,
    )
    assert second["timed_out"] and second["stdout"] == "started"


def test_output_checks_reject_escape_and_compare_nested_json(context):
    outside = context.workspace_dir.parent / "outside.txt"
    outside.write_text("outside")
    (context.workspace_dir / "link").symlink_to(outside)
    (context.workspace_dir / "output.json").write_text(
        '{"nested": {"items": [{"id": 2, "extra": true}]}, "extra": 1}'
    )
    grade = _grade(
        context,
        {
            "type": "output_check",
            "name": "output",
            "checks": [
                {"kind": "file_exists", "path": "../outside.txt"},
                {
                    "kind": "regex_not_match",
                    "target": "file",
                    "path": "link",
                    "pattern": "x",
                },
                {"kind": "regex_match", "target": "response", "pattern": "true"},
                {"kind": "regex_not_match", "target": "response", "pattern": "false"},
                {"kind": "file_exists", "path": "output.json"},
                {
                    "kind": "json_subset",
                    "target": "file",
                    "path": "output.json",
                    "expected": {"nested": {"items": [{"id": 2}]}},
                },
                {"kind": "json_subset", "target": "response", "expected": {"ok": 1}},
            ],
        },
    )
    assert grade.score == pytest.approx(4 / 7)
    assert all(
        "inside the workspace" in check["error"]
        for check in grade.details["checks"][:2]
    )


RUBRIC = {
    "type": "rubric",
    "name": "view",
    "criteria": [
        {"id": "clarity", "description": "Clarity", "weight": 3.0},
        {"id": "accuracy", "description": "Accuracy", "max_score": 2},
    ],
}
SCORES = {
    "criteria": [
        {"id": "clarity", "score": 5, "rationale": "Clear"},
        {"id": "accuracy", "score": 1, "rationale": "Some detail missing"},
    ],
    "summary": "Good",
}


def test_rubric_manual(context):
    pending = _grade(context, RUBRIC)
    assert (pending.status, pending.score) == ("pending_review", None)
    prompt = context.artifacts_dir / "rubric_view_prompt.md"
    assert context.final_response in prompt.read_text()
    manual = context.artifacts_dir / "rubric_view_manual.yaml"
    assert yaml.safe_load(manual.read_text())["criteria"][0]["score"] is None
    manual.write_text(yaml.safe_dump(SCORES))
    original = manual.read_text()
    grade = _grade(context, RUBRIC)
    assert (grade.status, grade.score, grade.details["source"]) == (
        "passed",
        0.875,
        "manual",
    )
    assert manual.read_text() == original


@pytest.mark.parametrize("valid", [True, False])
def test_rubric_judge(context, valid):
    scores = (
        SCORES
        if valid
        else {
            **SCORES,
            "criteria": [SCORES["criteria"][0], {"id": "accuracy", "score": 3}],
        }
    )
    payload = "```json\n" + json.dumps(scores) + "\n```"
    judge = TargetSpec(
        id="judge",
        harness="mock",
        options={
            "mode": "solve_commands",
            "commands": [f"test ! -e verify && printf '%s' {shlex.quote(payload)}"],
        },
    )
    context = GraderContext(
        context.task,
        context.task_dir,
        context.workspace_dir,
        context.artifacts_dir,
        context.final_response,
        judge,
        MockAdapter(),
    )
    grade = _grade(context, RUBRIC)
    if valid:
        assert (grade.status, grade.score, grade.details["source"]) == (
            "passed",
            0.875,
            "llm_judge",
        )
    else:
        assert grade.status == "error"
        assert "maximum" in grade.details["error"]
    assert (Path(context.artifacts_dir) / "rubric_view_manual.yaml").is_file()
