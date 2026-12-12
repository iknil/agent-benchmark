"""Deterministic harness for offline tests."""

import sys
from pathlib import Path
from time import monotonic

from agent_bench.harnesses.base import (
    BuiltCommand,
    HarnessAdapter,
    HarnessRequest,
    ParsedHarnessOutput,
)
from agent_bench.models import HarnessResult


class MockAdapter(HarnessAdapter):
    name = "mock"
    binary = sys.executable

    def is_available(self) -> tuple[bool, str]:
        return True, "Built-in Python mock"

    def build_command(self, request: HarnessRequest) -> BuiltCommand:
        commands = request.target.options.get("commands", [])
        if not isinstance(commands, list) or any(
            not isinstance(cmd, str) for cmd in commands
        ):
            raise ValueError("commands must be a list of strings")
        return BuiltCommand(["/bin/sh", "-ec", "\n".join(commands)])

    def parse_output(
        self, stdout_text: str, stderr_text: str, artifacts: dict[str, Path]
    ) -> ParsedHarnessOutput:
        return ParsedHarnessOutput(final_response=stdout_text.strip())

    def run(self, request: HarnessRequest) -> HarnessResult:
        options = request.target.options
        mode = options.get("mode", "echo")
        if mode in ("solve_commands", "apply_solution"):
            return super().run(request)
        start = monotonic()
        response = ""
        error = None
        try:
            if mode == "echo":
                workspace = request.workspace_dir.resolve()
                for name, content in options.get("write_files", {}).items():
                    path = (workspace / name).resolve()
                    if Path(name).is_absolute() or not path.is_relative_to(workspace):
                        raise ValueError("Mock file must be inside the workspace")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(content, encoding="utf-8")
                response = request.prompt.strip()
            elif mode == "fail":
                error = "Mock harness failure"
            else:
                raise ValueError(f"Unknown mock mode: {mode}")
        except (OSError, ValueError) as exc:
            error = str(exc)
        request.artifacts_dir.mkdir(parents=True, exist_ok=True)
        stdout = request.artifacts_dir / "stdout.log"
        stderr = request.artifacts_dir / "stderr.log"
        stdout.write_text(response, encoding="utf-8")
        stderr.write_text(error or "", encoding="utf-8")
        return HarnessResult(
            exit_code=int(error is not None),
            timed_out=False,
            duration_seconds=monotonic() - start,
            final_response=response,
            raw_stdout_path=str(stdout),
            raw_stderr_path=str(stderr),
            error=error,
        )
