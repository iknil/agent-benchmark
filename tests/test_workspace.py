import pytest

from agent_bench.models import TaskSpec, WorkspaceSpec
from agent_bench.runner.workspace import (
    capture_diff,
    cleanup_workspace,
    prepare_workspace,
)


@pytest.fixture
def task():
    return TaskSpec(
        id="example",
        title="Example task",
        category="coding",
        version="1.0",
        privacy={"sanitized": True},
        prompt="Example prompt",
        graders=[],
    )


@pytest.fixture
def task_dir(tmp_path):
    root = tmp_path / "example"
    for name in ("fixture/nested", "fixture/verify", "verify"):
        (root / name).mkdir(parents=True)
    for name, data in {
        "fixture/nested/source.txt": "example baseline\n",
        "fixture/task.yaml": "hidden fixture metadata",
        "fixture/verify/check.txt": "hidden fixture check",
        "verify/check.txt": "hidden check",
        "task.yaml": "hidden metadata",
    }.items():
        (root / name).write_text(data)
    return root


def test_workspace_only_copies_fixture_and_records_diff(task, task_dir, tmp_path):
    workspace = prepare_workspace(task, task_dir)
    try:
        assert not workspace.is_relative_to(task_dir.parent)
        assert not (workspace / "verify").exists()
        assert not (workspace / "task.yaml").exists()
        assert (workspace / ".git").is_dir()
        source = workspace / "nested/source.txt"
        assert source.read_text() == "example baseline\n"
        assert capture_diff(workspace, tmp_path).read_text() == ""
        source.write_text("example updated\n")
        (workspace / "new file.txt").write_text("example new\n")
        diff = capture_diff(workspace, tmp_path).read_text()
        assert " M nested/source.txt" in diff
        assert "-example baseline" in diff
        assert "+example updated" in diff
        assert "new file.txt" in diff
        assert "+example new" in diff
        cleanup_workspace(workspace, keep=True)
        assert workspace.is_dir()
    finally:
        cleanup_workspace(workspace)
    assert not workspace.exists()


def test_workspace_optional_git_and_fixture(task, task_dir, tmp_path):
    task.workspace = WorkspaceSpec(init_git=False, copy_fixture=False)
    workspace = prepare_workspace(task, task_dir)
    try:
        assert list(workspace.iterdir()) == []
        assert capture_diff(workspace, tmp_path) is None
    finally:
        cleanup_workspace(workspace)


def test_workspace_rejects_symlink_to_hidden_checks(task, task_dir):
    (task_dir / "fixture" / "link").symlink_to(task_dir / "verify")
    with pytest.raises(ValueError, match="symlink"):
        prepare_workspace(task, task_dir)
