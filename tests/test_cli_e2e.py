import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from agent_bench.cli import app

runner = CliRunner()


def test_doctor_and_task_list():
    doctor = runner.invoke(app, ["doctor"])
    assert doctor.exit_code == 0
    for name in ("codex", "agy", "dsh", "git", "python3"):
        assert name in doctor.output
    tasks = runner.invoke(
        app, ["tasks", "list", "--category", "coding", "--tag", "bugfix"]
    )
    assert tasks.exit_code == 0
    assert "py-rate-limiter-bugfix" in tasks.output
    assert "research_doc" not in tasks.output


def test_scan_and_redact(tmp_path):
    strict = runner.invoke(app, ["privacy", "scan", "--strict"])
    assert strict.exit_code == 0
    assert "0 findings" in strict.output

    source = tmp_path / "draft"
    source.mkdir()
    old = "catalog" + ".internal"
    (source / "context.txt").write_text(old)
    mapping = tmp_path / "map.yaml"
    mapping.write_text(yaml.safe_dump({"replacements": {old: "catalog.example.test"}}))
    scan = runner.invoke(app, ["privacy", "scan", str(source)])
    assert scan.exit_code == 1 and old not in scan.output
    output = tmp_path / "output"
    redact = runner.invoke(
        app,
        [
            "privacy",
            "redact",
            "--input",
            str(source),
            "--output",
            str(output),
            "--map",
            str(mapping),
        ],
    )
    assert redact.exit_code == 0
    assert (output / "context.txt").read_text() == "catalog.example.test"


def test_dry_run_default_selects_enabled_targets(tmp_path):
    output = tmp_path / "runs"
    args = [
        "run",
        "--targets",
        "configs/targets.example.yaml",
        "--dry-run",
        "--task",
        "log-summary-pipeline",
        "--output-dir",
        str(output),
    ]
    default = runner.invoke(app, args)
    assert default.exit_code == 0, default.output
    assert "codex-default" in default.output
    assert "mock-smoke" not in default.output
    explicit = runner.invoke(app, [*args, "--target", "mock-smoke", "--trials", "2"])
    assert explicit.exit_code == 0
    assert "mock-smoke" in explicit.output
    assert "codex-default" not in explicit.output
    assert not output.exists()


def test_run_grade_and_report(tmp_path):
    matrix = tmp_path / "targets.yaml"
    rfc = "\n".join(
        f"## {heading}"
        for heading in (
            "Root Cause",
            "Alternatives",
            "Recommendation",
            "Rollout",
            "Observability",
        )
    )
    matrix.write_text(
        yaml.safe_dump(
            {
                "targets": [
                    {
                        "id": "mock-smoke",
                        "harness": "mock",
                        "enabled": False,
                        "options": {"write_files": {"RFC.md": rfc}},
                    }
                ]
            }
        )
    )
    output = tmp_path / "runs"
    run = runner.invoke(
        app,
        [
            "run",
            "--targets",
            str(matrix),
            "--target",
            "mock-smoke",
            "--category",
            "research_doc",
            "--output-dir",
            str(output),
        ],
    )
    assert run.exit_code == 0, run.output
    (run_dir,) = output.iterdir()
    trial_dir = next((run_dir / "trials").iterdir())
    manual = trial_dir / "rubric_design-review_manual.yaml"
    review = yaml.safe_load(manual.read_text())
    for criterion in review["criteria"]:
        criterion["score"] = 5
    manual.write_text(yaml.safe_dump(review))

    grade = runner.invoke(app, ["grade", str(run_dir)])
    assert grade.exit_code == 0, grade.output
    report = runner.invoke(app, ["report", str(run_dir)])
    assert report.exit_code == 0
    assert "Leaderboard by Target" in report.output
    assert "Category Breakdown" in report.output
    assert "All trials passed." in report.output
    report_json = runner.invoke(app, ["report", str(run_dir), "--format", "json"])
    assert report_json.exit_code == 0
    (trial,) = json.loads(report_json.output)["results"]
    assert trial["overall_score"] == 1.0
    assert Path(trial["artifacts_dir"]) == trial_dir
