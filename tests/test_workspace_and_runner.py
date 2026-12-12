import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from agent_bench.models import TargetSpec, TaskSpec
from agent_bench.reporting.store import load_manifest, load_summary, load_trial
from agent_bench.runner.executor import regrade_run, run_benchmark


@pytest.fixture
def benchmark(tmp_path):
    task_dir = tmp_path / "example"
    (task_dir / "fixture").mkdir(parents=True)
    (task_dir / "verify").mkdir()
    (task_dir / "fixture" / "input.txt").write_text("synthetic input")
    (task_dir / "verify" / "marker.txt").write_text("hidden marker")
    task = TaskSpec(
        id="example",
        title="Example",
        category="coding",
        version="1",
        privacy={"sanitized": True},
        prompt="Write result",
        graders=[
            {
                "type": "output_check",
                "name": "result",
                "checks": [
                    {"kind": "file_exists", "path": "result.txt"},
                ],
            },
            {
                "type": "command",
                "name": "hidden",
                "commands": [
                    {
                        "cmd": 'test -f "$BENCH_VERIFY_DIR/marker.txt" && test -f result.txt'
                    },
                ],
            },
        ],
    )
    return task, task_dir


def test_matrix_concurrency_and_workspace_cleanup(benchmark, tmp_path):
    targets = [
        TargetSpec(
            id="pass",
            harness="mock",
            options={
                "mode": "solve_commands",
                "commands": [
                    'test ! -e verify && test ! -e task.yaml && test -z "${BENCH_VERIFY_DIR:-}"',
                    "printf 'generated' > result.txt",
                    "pwd",
                ],
            },
        ),
        TargetSpec(id="fail", harness="mock"),
        TargetSpec(id="crash", harness="mock", options={"mode": "fail"}),
        TargetSpec(
            id="timeout",
            harness="mock",
            timeout_seconds=1,
            options={
                "mode": "solve_commands",
                "commands": ["sleep 10"],
            },
        ),
    ]
    path = run_benchmark(
        [benchmark], targets, output_dir=tmp_path, trials=2, concurrency=4
    )
    manifest = load_manifest(path)
    assert manifest.trials == 2
    trials = load_summary(path).results
    assert [trial.overall_status for trial in trials] == [
        "passed",
        "passed",
        "failed",
        "failed",
        "error",
        "error",
        "timeout",
        "timeout",
    ]
    assert (path / "report.md").is_file()
    workspaces = set()
    for trial in trials[:2]:
        artifacts = Path(trial.artifacts_dir)
        assert load_trial(artifacts) == trial
        workspace = Path(trial.harness_result.final_response)
        assert not workspace.exists()
        workspaces.add(workspace)
        assert "+generated" in Path(trial.diff_path).read_text()
    assert len(workspaces) == 2


def test_privacy_preflight_blocks_before_creating_run(benchmark, tmp_path):
    _, task_dir = benchmark
    (task_dir / "fixture" / "input.txt").write_text("api" + ".internal")
    target = TargetSpec(id="smoke", harness="mock")
    output = tmp_path / "runs"
    with pytest.raises(ValueError, match="Privacy preflight"):
        run_benchmark([benchmark], [target], output_dir=output)
    assert not output.exists()
    assert run_benchmark(
        [benchmark],
        [target],
        output_dir=output,
        skip_privacy_check=True,
    ).exists()


def test_regrade_uses_archived_submission_after_cleanup(benchmark, tmp_path):
    task, task_dir = benchmark
    task = TaskSpec.model_validate(
        {
            **task.model_dump(),
            "graders": [
                *task.model_dump()["graders"],
                {
                    "type": "rubric",
                    "name": "review",
                    "target_file": "result.txt",
                    "criteria": [{"id": "content", "description": "Good content"}],
                },
            ],
        }
    )
    target = TargetSpec(
        id="smoke",
        harness="mock",
        options={
            "write_files": {"result.txt": "archived submission"},
        },
    )
    path = run_benchmark([(task, task_dir)], [target], output_dir=tmp_path)
    initial = load_summary(path).results[0]
    assert initial.overall_status == "pending_review"
    artifacts = Path(initial.artifacts_dir)
    assert (artifacts / "submitted_result.txt").read_text() == "archived submission"
    prompt = artifacts / "rubric_review_prompt.md"
    prompt.unlink()
    (artifacts / "rubric_review_manual.yaml").write_text(
        yaml.safe_dump(
            {
                "criteria": [{"id": "content", "score": 5}],
            }
        )
    )
    updated = regrade_run(path).results[0]
    assert updated.overall_status == "passed"
    assert updated.grader_results[-1].details["source"] == "manual"
    assert "archived submission" in prompt.read_text()
    assert load_trial(artifacts) == updated


def test_rate_limiter_sample_detects_exactly_two_fixture_bugs(tmp_path):
    sample = Path("tasks/coding/py-rate-limiter-bugfix").resolve()
    fixture = tmp_path / "rate_limiter.py"
    source = (sample / "fixture" / fixture.name).read_text()
    fixture.write_text(source)

    def check(path):
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(path)],
            env={"PYTHONPATH": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"},
            check=False,
            cwd=tmp_path,
            text=True,
            capture_output=True,
            timeout=20,
            start_new_session=True,
        )

    assert check(sample / "fixture" / "test_basic.py").returncode == 0
    buggy = check(sample / "verify" / "test_hidden.py")
    assert buggy.returncode == 1 and "2 failed, 2 passed" in buggy.stdout
    fixture.write_text(
        source.replace('key.split(":", 1)[0]', "key").replace(
            "events[0] < now",
            "events[0] <= now",
        )
    )
    assert check(sample / "verify" / "test_hidden.py").returncode == 0
