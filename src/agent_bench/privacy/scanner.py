"""Scan text files and path components without printing detected values."""

import re
from collections.abc import Iterable, Sequence
from ipaddress import IPv4Address
from pathlib import Path
from typing import Literal

import yaml

from agent_bench.models import BenchModel, PrivacySpec
from agent_bench.privacy.rules import (
    DEFAULT_MAP,
    PrivacyRule,
    RedactionMap,
    load_redaction_map,
    load_rules,
)

IGNORED_DIRS = {
    ".git",
    ".venv",
    "__pycache__",
    "node_modules",
    "runs",
    "drafts",
    ".pytest_cache",
    ".ruff_cache",
}


class PrivacyFinding(BenchModel):
    path: str
    line_number: int
    rule_id: str
    severity: Literal["error", "warning"]
    snippet: str = "[REDACTED]"


class PrivacyReport(BenchModel):
    scanned_files: int
    findings: list[PrivacyFinding]

    @property
    def has_errors(self) -> bool:
        return any(finding.severity == "error" for finding in self.findings)


def _files(path: Path) -> Iterable[Path]:
    if path.is_symlink():
        return
    if path.is_dir():
        if path.name not in IGNORED_DIRS:
            for entry in sorted(path.iterdir()):
                yield from _files(entry)
    elif path.is_file() and not (
        path.parent.name in {"privacy", "configs"} and ".local." in path.name
    ):
        yield path


def _task_patterns(path: Path) -> list[str]:
    for directory in path.parents:
        task_file = directory / "task.yaml"
        if task_file.is_file() and not task_file.is_symlink():
            task = yaml.safe_load(task_file.read_text(encoding="utf-8"))
            if isinstance(task, dict) and "privacy" in task:
                return PrivacySpec.model_validate(task["privacy"]).allow_patterns
            break
    return []


def _valid_ip(value: str) -> bool:
    try:
        IPv4Address(value)
    except ValueError:
        return False
    return True


def scan_paths(
    paths: Iterable[Path],
    *,
    rules: Sequence[PrivacyRule] | None = None,
    redaction_map: RedactionMap | Path | None = None,
) -> PrivacyReport:
    if isinstance(redaction_map, Path):
        redaction_map = load_redaction_map(redaction_map)
    elif redaction_map is None and DEFAULT_MAP.is_file():
        redaction_map = load_redaction_map(DEFAULT_MAP)
    active = list(load_rules() if rules is None else rules)
    if redaction_map is not None:
        terms = sorted(
            set(redaction_map.replacements) | set(redaction_map.deny_terms),
            key=lambda term: (-len(term), term),
        )
        if terms:
            active.append(
                PrivacyRule(
                    id="redaction_map",
                    severity="error",
                    pattern="(?i)(?:" + "|".join(map(re.escape, terms)) + ")",
                    description="Raw redaction-map term",
                )
            )
    compiled = [
        (rule, re.compile(rule.pattern), [re.compile(p) for p in rule.allow_patterns])
        for rule in active
    ]

    def hits(line: str, allow: list[re.Pattern[str]]) -> Iterable[PrivacyRule]:
        for rule, regex, allowed_values in compiled:
            for match in regex.finditer(line):
                value = match.group()
                if rule.id == "ipv4" and not _valid_ip(value):
                    continue
                if any(p.fullmatch(value) for p in allowed_values):
                    continue
                if any(
                    exception.start() <= match.start()
                    and exception.end() >= match.end()
                    for pattern in allow
                    for exception in pattern.finditer(line)
                ):
                    continue
                yield rule

    findings = []
    visited = set()
    scanned_files = 0
    for root in map(Path, paths):
        for path in _files(root):
            canonical = path.resolve()
            if canonical in visited:
                continue
            visited.add(canonical)
            allow = [re.compile(p) for p in _task_patterns(path)]
            try:
                display = (
                    str(path.relative_to(Path.cwd()))
                    if path.is_absolute()
                    else str(path)
                )
            except ValueError:
                display = str(path.relative_to(root.parent))
            name_findings = list(hits(display, allow))
            safe_path = "[REDACTED PATH]" if name_findings else display
            for rule in name_findings:
                findings.append(
                    PrivacyFinding(
                        path=safe_path,
                        line_number=0,
                        rule_id=rule.id,
                        severity=rule.severity,
                    )
                )
            data = path.read_bytes()
            if b"\0" in data:
                continue
            scanned_files += 1
            for number, line in enumerate(
                data.decode("utf-8", errors="replace").splitlines(), 1
            ):
                for rule in hits(line, allow):
                    findings.append(
                        PrivacyFinding(
                            path=safe_path,
                            line_number=number,
                            rule_id=rule.id,
                            severity=rule.severity,
                        )
                    )
    return PrivacyReport(scanned_files=scanned_files, findings=findings)
