"""Prepare a trial workspace independently from the benchmark repository."""

import os
import shutil
import subprocess
from pathlib import Path
from tempfile import mkdtemp

from agent_bench.models import TaskSpec


def _git(workspace: Path, *args: str, allowed_codes: tuple[int, ...] = (0,)) -> str:
    env = {
        name: value for name, value in os.environ.items() if not name.startswith("GIT_")
    }
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    result = subprocess.run(
        [
            "git",
            "-c",
            f"core.hooksPath={os.devnull}",
            "-c",
            "core.fsmonitor=false",
            *args,
        ],
        cwd=workspace,
        env=env,
        capture_output=True,
        start_new_session=True,
        timeout=30,
        check=False,
    )
    if result.returncode not in allowed_codes:
        raise subprocess.CalledProcessError(
            result.returncode, result.args, result.stdout, result.stderr
        )
    return result.stdout.decode("utf-8", errors="backslashreplace")


def _ignore_fixture_entries(directory: str, names: list[str]) -> set[str]:
    ignored = {"verify", "task.yaml", ".git"}
    for name in set(names) - ignored:
        entry = Path(directory) / name
        if entry.is_symlink() or not (entry.is_dir() or entry.is_file()):
            raise ValueError("Fixture contains a symlink or special file")
    return set(names) & ignored


def prepare_workspace(task: TaskSpec, task_dir: Path) -> Path:
    workspace = Path(mkdtemp(prefix="agent-bench-"))
    try:
        fixture = task_dir / "fixture"
        if task.workspace.copy_fixture:
            if fixture.is_symlink():
                raise ValueError("Fixture cannot be a symbolic link")
            if fixture.is_dir():
                shutil.copytree(
                    fixture,
                    workspace,
                    dirs_exist_ok=True,
                    ignore=_ignore_fixture_entries,
                )
            elif fixture.exists():
                raise NotADirectoryError(fixture)
        if task.workspace.init_git:
            _git(workspace, "init", "-q", "--template=")
            _git(workspace, "config", "--local", "user.name", "benchmark")
            _git(workspace, "config", "--local", "user.email", "benchmark@example.test")
            _git(workspace, "add", "-A")
            _git(workspace, "commit", "-q", "--allow-empty", "-m", "baseline")
        return workspace
    except BaseException:
        cleanup_workspace(workspace)
        raise


def capture_diff(workspace: Path, artifacts_dir: Path) -> Path | None:
    if not (workspace / ".git").is_dir():
        return None
    status = _git(workspace, "status", "--short")
    # Compare against the original commit even if the harness creates commits.
    baseline = _git(workspace, "rev-list", "--max-parents=0", "HEAD").splitlines()[0]
    diff = _git(
        workspace, "diff", "--binary", "--no-ext-diff", "--no-textconv", baseline, "--"
    )
    untracked = _git(workspace, "ls-files", "--others", "--exclude-standard", "-z")
    patches = [
        _git(
            workspace,
            "diff",
            "--binary",
            "--no-index",
            "--no-ext-diff",
            "--no-textconv",
            "--",
            os.devnull,
            path,
            allowed_codes=(0, 1),
        )
        for path in untracked.split("\0")
        if path
    ]
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    output = artifacts_dir / "workspace.diff"
    output.write_text(
        status + ("\n" if status else "") + diff + "".join(patches), encoding="utf-8"
    )
    return output


def cleanup_workspace(workspace: Path, *, keep: bool = False) -> None:
    if not keep and workspace.exists():
        shutil.rmtree(workspace)
