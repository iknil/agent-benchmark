"""Harness interface and isolated subprocess lifecycle."""

import json
import os
import shutil
import signal
import subprocess
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic, sleep
from typing import Any

from agent_bench.models import (
    BenchModel,
    HarnessResult,
    PositiveInt,
    TargetSpec,
    TokenUsage,
)


class HarnessRequest(BenchModel):
    prompt: str
    workspace_dir: Path
    artifacts_dir: Path
    target: TargetSpec
    timeout_seconds: PositiveInt = 300

    @property
    def extra_args(self) -> list[str]:
        args = self.target.options.get("extra_args", [])
        if not isinstance(args, list) or any(not isinstance(arg, str) for arg in args):
            raise ValueError("extra_args must be a list of strings")
        return args


@dataclass
class BuiltCommand:
    argv: list[str]
    stdin_text: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    temp_files: list[Path] = field(default_factory=list)


class ParsedHarnessOutput(BenchModel):
    final_response: str = ""
    events_count: int = 0
    tool_calls_count: int = 0
    token_usage: TokenUsage | None = None
    error: str | None = None


def json_events(stdout: str) -> Iterator[dict[str, Any]]:
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(event, dict):
            yield event


def token_usage(value: Any, previous: TokenUsage | None = None) -> TokenUsage | None:
    if not isinstance(value, dict):
        return previous
    aliases = {
        "input_tokens": ("input_tokens", "prompt_tokens"),
        "output_tokens": ("output_tokens", "completion_tokens"),
        "total_tokens": ("total_tokens",),
        "cached_tokens": (
            "cached_tokens",
            "cached_input_tokens",
            "cache_read_input_tokens",
        ),
    }
    fields = {}
    for field_name, keys in aliases.items():
        for key in keys:
            count = value.get(key)
            if type(count) is int and count >= 0:
                fields[field_name] = count
                break
    if not fields:
        return previous
    new_counts = fields.keys() & {"input_tokens", "output_tokens"}
    if previous:
        fields = {**previous.model_dump(exclude_none=True), **fields}
    if (
        "total_tokens" not in value
        and new_counts
        and {"input_tokens", "output_tokens"} <= fields.keys()
    ):
        fields["total_tokens"] = fields["input_tokens"] + fields["output_tokens"]
    return TokenUsage(**fields)


class HarnessAdapter(ABC):
    name: str
    binary: str

    @abstractmethod
    def build_command(self, request: HarnessRequest) -> BuiltCommand:
        """Build an invocation for this harness."""

    @abstractmethod
    def parse_output(
        self, stdout_text: str, stderr_text: str, artifacts: dict[str, Path]
    ) -> ParsedHarnessOutput:
        """Parse captured logs and optional harness artifacts."""

    def is_available(self) -> tuple[bool, str]:
        path = shutil.which(self.binary)
        return (True, path) if path else (False, f"{self.binary} was not found on PATH")

    def run(self, request: HarnessRequest) -> HarnessResult:
        built = self.build_command(request)
        try:
            return self._execute(request, built)
        finally:
            for path in built.temp_files:
                path.unlink(missing_ok=True)

    def _execute(self, request: HarnessRequest, built: BuiltCommand) -> HarnessResult:
        artifacts_dir = request.artifacts_dir.resolve()
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        artifacts = {
            "stdout": artifacts_dir / "stdout.log",
            "stderr": artifacts_dir / "stderr.log",
            "last_message": artifacts_dir / "last_message.txt",
        }
        env = {
            key: value
            for key, value in (os.environ | request.target.env | built.env).items()
            if not key.startswith("BENCH_")
        }
        start = monotonic()
        error = None
        timed_out = False
        exit_code = -1
        with (
            artifacts["stdout"].open("wb") as stdout,
            artifacts["stderr"].open("wb") as stderr,
        ):
            try:
                with subprocess.Popen(
                    built.argv,
                    cwd=request.workspace_dir,
                    start_new_session=True,
                    env=env,
                    stdin=subprocess.PIPE
                    if built.stdin_text is not None
                    else subprocess.DEVNULL,
                    stdout=stdout,
                    stderr=stderr,
                ) as process:
                    try:
                        process.communicate(
                            built.stdin_text.encode("utf-8")
                            if built.stdin_text is not None
                            else None,
                            timeout=request.timeout_seconds,
                        )
                    except subprocess.TimeoutExpired:
                        timed_out = True
                        error = (
                            f"Harness timed out after {request.timeout_seconds} seconds"
                        )
                        terminate_group(process)
                    except BaseException:
                        terminate_group(process)
                        raise
                    exit_code = process.returncode
            except OSError as exc:
                error = str(exc)
                stderr.write(error.encode("utf-8", errors="replace"))

        stderr_text = artifacts["stderr"].read_text(encoding="utf-8", errors="replace")
        parsed = self.parse_output(
            artifacts["stdout"].read_text(encoding="utf-8", errors="replace"),
            stderr_text,
            artifacts,
        )
        return HarnessResult(
            exit_code=exit_code,
            timed_out=timed_out,
            duration_seconds=monotonic() - start,
            raw_stdout_path=str(artifacts["stdout"]),
            raw_stderr_path=str(artifacts["stderr"]),
            command=built.argv,
            **parsed.model_dump(exclude={"error", "token_usage"}),
            token_usage=parsed.token_usage,
            error=error
            or parsed.error
            or (stderr_text.strip() if exit_code else None)
            or None,
        )


def _signal_group(pid: int, signum: int) -> bool:
    try:
        os.killpg(pid, signum)
    except ProcessLookupError:
        return False
    return True


def terminate_group(process: subprocess.Popen[bytes]) -> tuple[bytes, bytes]:
    if _signal_group(process.pid, signal.SIGTERM):
        deadline = monotonic() + 0.25
        while monotonic() < deadline:
            process.poll()
            if not _signal_group(process.pid, 0):
                break
            sleep(0.025)
        _signal_group(process.pid, signal.SIGKILL)
    return process.communicate()
