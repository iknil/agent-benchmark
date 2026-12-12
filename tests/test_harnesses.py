import json
import shlex
import sys
from pathlib import Path
from time import sleep

import pytest
import yaml

from agent_bench.harnesses.antigravity import AntigravityAdapter
from agent_bench.harnesses.base import HarnessRequest
from agent_bench.harnesses.codex import CodexAdapter
from agent_bench.harnesses.dsh import DshAdapter
from agent_bench.harnesses.mock import MockAdapter
from agent_bench.harnesses.registry import get_adapter
from agent_bench.models import TargetSpec, TokenUsage


@pytest.fixture
def request_for(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def make(name, *, model=None, options=None, env=None, timeout=5):
        return HarnessRequest(
            prompt="Example prompt",
            workspace_dir=workspace,
            artifacts_dir=tmp_path / "artifacts",
            target=TargetSpec(
                id=name, harness=name, model=model, options=options or {}, env=env or {}
            ),
            timeout_seconds=timeout,
        )

    return make


def test_codex_command_and_parsing(request_for):
    request = request_for(
        "codex",
        model="example-model",
        options={
            "sandbox": "read-only",
            "extra_args": ["--example"],
        },
    )
    adapter = get_adapter("codex")
    built = adapter.build_command(request)
    message = request.artifacts_dir / "last_message.txt"
    assert built.argv == [
        "codex",
        "exec",
        "--json",
        "-C",
        str(request.workspace_dir),
        "-o",
        str(message),
        "--ephemeral",
        "--skip-git-repo-check",
        "-s",
        "read-only",
        "-m",
        "example-model",
        "--example",
        "-",
    ]
    assert built.stdin_text == request.prompt
    events = [
        {"type": "item.started", "item": {"type": "command_execution"}},
        {"type": "item.completed", "item": {"type": "command_execution"}},
        {"type": "item.completed", "item": {"type": "mcp_tool_call"}},
        {
            "type": "item.completed",
            "item": {"type": "agent_message", "text": "fallback"},
        },
        {
            "type": "turn.completed",
            "usage": {
                "input_tokens": 20,
                "cached_input_tokens": 10,
                "output_tokens": 5,
            },
        },
    ]
    stdout = stream(events)
    result = adapter.parse_output(stdout, "", {"last_message": message})
    assert result.final_response == "fallback"
    assert result.events_count == 5
    assert result.tool_calls_count == 2
    assert result.token_usage == TokenUsage(
        input_tokens=20, output_tokens=5, cached_tokens=10, total_tokens=25
    )
    message.parent.mkdir()
    message.write_text("final\n")
    assert (
        adapter.parse_output(stdout, "", {"last_message": message}).final_response
        == "final"
    )
    assert adapter.parse_output("plain output", "", {}).final_response == "plain output"


def stream(events):
    return (
        "diagnostic\n[]\n"
        + "\n".join(json.dumps(event) for event in events)
        + "\n{broken"
    )


def test_antigravity_command(request_for):
    request = request_for(
        "antigravity",
        model="example-model",
        options={
            "effort": "medium",
            "sandbox": True,
            "mode": "auto",
            "extra_args": ["--example"],
        },
    )
    assert AntigravityAdapter().build_command(request).argv == [
        "agy",
        "-p",
        "--output-format",
        "stream-json",
        "--mode",
        "auto",
        "--disable-slash-commands",
        "--model",
        "example-model",
        "--effort",
        "medium",
        "--sandbox",
        "--print-timeout",
        "5s",
        "--example",
        request.prompt,
    ]


@pytest.mark.parametrize("adapter", [AntigravityAdapter(), DshAdapter()])
def test_stream_json_tolerates_diagnostics_and_malformed_events(adapter):
    events = [
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "text", "text": "example"},
                    {"type": "tool_use", "name": "example"},
                ],
                "usage": {"input_tokens": 9},
            },
        },
        {"type": "tool_call"},
        {"type": "message", "role": "user", "content": "ignore"},
        {"type": "result", "result": "complete", "usage": {"output_tokens": 3}},
        {"type": "error", "error": {"message": "example warning"}},
    ]
    result = adapter.parse_output(stream(events), "", {})
    assert result.events_count == 5
    assert result.tool_calls_count == 2
    assert result.final_response == "complete"
    assert result.error == "example warning"
    assert result.token_usage == TokenUsage(
        input_tokens=9, output_tokens=3, total_tokens=12
    )
    assert adapter.parse_output(stream(events[:1]), "", {}).final_response == "example"


@pytest.mark.parametrize(
    "model,provider,expected",
    [
        (
            "example-model",
            "example-provider",
            {"model": "example-model", "provider": "example-provider"},
        ),
        ("example-model", None, {"model": "example-model"}),
        (None, "example-provider", {"provider": "example-provider"}),
    ],
)
def test_dsh_patch_lifecycle(request_for, model, provider, expected, monkeypatch):
    request = request_for("dsh", model=model, options={"provider": provider})
    adapter = DshAdapter()
    execute = adapter._execute

    def inspect_patch(req, built):
        patch = request.artifacts_dir / "dsh_model_patch.yml"
        assert built.argv == [
            "dsh",
            "--profile",
            "headless",
            "--patch",
            str(patch),
            "--json",
            "--permission-mode",
            "workspace-write",
            "--approval-policy",
            "never",
            "-",
        ]
        assert yaml.safe_load(patch.read_text()) == [
            {"id": "agent-default-model", "config": expected}
        ]
        assert built.stdin_text == request.prompt
        built.argv = [sys.executable, "-c", "print(input())"]
        return execute(req, built)

    monkeypatch.setattr(adapter, "_execute", inspect_patch)
    request.artifacts_dir.mkdir()
    (request.artifacts_dir / "dsh_model_patch.yml").write_text("stale patch")
    result = adapter.run(request)
    assert result.exit_code == 0
    assert result.final_response.strip() == request.prompt
    assert not (request.artifacts_dir / "dsh_model_patch.yml").exists()


def test_dsh_without_override(request_for):
    assert "--patch" not in DshAdapter().build_command(request_for("dsh")).argv


@pytest.mark.parametrize("mode", ["echo", "solve_commands", "apply_solution", "fail"])
def test_mock_modes(request_for, mode):
    request = request_for(
        "mock",
        options={
            "mode": mode,
            "write_files": {"local/example.txt": "example"},
            "commands": [
                "mkdir local",
                "printf example >local/example.txt",
                "printf complete",
            ],
        },
    )
    result = MockAdapter().run(request)
    assert Path(result.raw_stdout_path).is_file()
    assert Path(result.raw_stderr_path).is_file()
    if mode == "fail":
        assert result.exit_code == 1
        assert "Mock harness failure" in result.error
    else:
        assert result.exit_code == 0
        assert (request.workspace_dir / "local/example.txt").read_text() == "example"
        assert result.final_response == (
            request.prompt if mode == "echo" else "complete"
        )


def test_subprocess_environment_and_working_directory(request_for, monkeypatch):
    monkeypatch.setenv("BENCH_IGNORED", "hidden")
    request = request_for(
        "mock",
        env={"BENCH_VERIFY_DIR": "hidden", "EXAMPLE": "visible"},
        options={
            "mode": "solve_commands",
            "commands": [
                'printf "%s|" "$PWD"',
                'printf "%s|%s|%s" "$EXAMPLE" "$BENCH_IGNORED" "$BENCH_VERIFY_DIR"',
                "printf diagnostic >&2",
            ],
        },
    )
    result = MockAdapter().run(request)
    assert result.final_response == f"{request.workspace_dir}|visible||"
    assert Path(result.raw_stderr_path).read_text() == "diagnostic"


def test_timeout_terminates_child_that_ignores_term(request_for):
    child = (
        "import signal,time; from pathlib import Path; "
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        "print('ready', flush=True); time.sleep(2); Path('escaped').touch()"
    )
    command = f"{shlex.quote(sys.executable)} -c {shlex.quote(child)}"
    request = request_for(
        "mock",
        timeout=1,
        options={
            "mode": "solve_commands",
            "commands": [f"{command} & wait"],
        },
    )
    result = MockAdapter().run(request)
    assert result.timed_out
    assert result.exit_code != 0
    assert Path(result.raw_stdout_path).read_text().strip() == "ready"
    assert result.duration_seconds < 2
    sleep(1.1)
    assert not (request.workspace_dir / "escaped").exists()


def test_spawn_failure_writes_logs(request_for, monkeypatch):
    adapter = CodexAdapter()
    monkeypatch.setattr(adapter, "binary", "example-missing-executable")
    result = adapter.run(request_for("codex"))
    assert result.exit_code != 0
    assert result.error
    assert Path(result.raw_stdout_path).read_text() == ""
    assert Path(result.raw_stderr_path).read_text()
