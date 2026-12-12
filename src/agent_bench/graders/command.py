"""Run hidden verification commands against a finished workspace."""

import os
import subprocess

from agent_bench.graders.base import GraderContext
from agent_bench.harnesses.base import terminate_group
from agent_bench.models import CommandGraderSpec, GraderResult


class CommandGrader:
    def grade(self, spec: CommandGraderSpec, context: GraderContext) -> GraderResult:
        verify = context.task_dir.resolve() / "verify"
        workspace = context.workspace_dir.resolve()
        env = os.environ | {
            "BENCH_WORKSPACE": str(workspace),
            "BENCH_VERIFY_DIR": str(verify),
            "BENCH_TASK_DIR": str(context.task_dir.resolve()),
            "BENCH_RESPONSE_FILE": str(
                context.artifacts_dir.resolve() / "final_response.md"
            ),
        }
        checks = []
        for check in spec.commands:
            timed_out = False
            exit_code = None
            error = None
            stdout = stderr = b""
            try:
                with subprocess.Popen(
                    ["/bin/sh", "-c", check.cmd],
                    cwd=workspace if check.cwd == "workspace" else verify,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                ) as process:
                    try:
                        stdout, stderr = process.communicate(
                            timeout=check.timeout_seconds
                        )
                    except subprocess.TimeoutExpired:
                        timed_out = True
                        stdout, stderr = terminate_group(process)
                    except BaseException:
                        terminate_group(process)
                        raise
                    exit_code = process.returncode
            except OSError as exc:
                error = str(exc)
            checks.append(
                {
                    "cmd": check.cmd,
                    "passed": not timed_out and exit_code == check.expected_exit_code,
                    "expected_exit_code": check.expected_exit_code,
                    "exit_code": exit_code,
                    "timed_out": timed_out,
                    "stdout": stdout.decode("utf-8", errors="replace"),
                    "stderr": stderr.decode("utf-8", errors="replace"),
                    "error": error,
                }
            )
        passed = sum(item["passed"] for item in checks)
        return GraderResult(
            grader_name=spec.name,
            grader_type=spec.type,
            status="error"
            if any(item["error"] for item in checks)
            else ("passed" if passed == len(checks) else "failed"),
            score=passed / len(checks),
            weight=spec.weight,
            details={"checks": checks},
        )
