"""Evaluate declarative workspace and response checks."""

import json
import re
from typing import Any

from agent_bench.graders.base import GraderContext, workspace_path
from agent_bench.models import (
    FileExistsCheck,
    GraderResult,
    OutputCheck,
    OutputCheckGraderSpec,
)


def json_subset(expected: Any, actual: Any) -> bool:
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and json_subset(value, actual[key])
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(expected) == len(actual)
            and all(json_subset(left, right) for left, right in zip(expected, actual))
        )
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual
    return expected == actual


def _check(check: OutputCheck, context: GraderContext) -> bool:
    if isinstance(check, FileExistsCheck):
        return workspace_path(context.workspace_dir, check.path).is_file()
    content = context.final_response
    if check.target == "file":
        path = workspace_path(context.workspace_dir, check.path or "")
        if not path.is_file():
            return False
        content = path.read_text(encoding="utf-8")
    if check.kind == "json_subset":
        return json_subset(check.expected, json.loads(content))
    matched = re.search(check.pattern, content) is not None
    return matched if check.kind == "regex_match" else not matched


class OutputCheckGrader:
    def grade(
        self, spec: OutputCheckGraderSpec, context: GraderContext
    ) -> GraderResult:
        checks = []
        for check in spec.checks:
            details = check.model_dump()
            try:
                details["passed"] = _check(check, context)
            except (OSError, ValueError, RuntimeError) as exc:
                details.update(passed=False, error=str(exc))
            checks.append(details)
        passed = sum(item["passed"] for item in checks)
        return GraderResult(
            grader_name=spec.name,
            grader_type=spec.type,
            status="passed" if passed == len(checks) else "failed",
            score=passed / len(checks),
            weight=spec.weight,
            details={"checks": checks},
        )
