"""Load and validate privacy rule and replacement files."""

import re
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import Field, model_validator

from agent_bench.models import BenchModel

DEFAULT_RULES = Path("privacy/rules.yaml")
DEFAULT_MAP = Path("privacy/redaction.local.yaml")


class PrivacyRule(BenchModel):
    id: str
    severity: Literal["error", "warning"]
    pattern: str
    description: str
    allow_patterns: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_patterns(self) -> Self:
        try:
            for pattern in [self.pattern, *self.allow_patterns]:
                re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"Invalid privacy pattern: {exc}") from exc
        return self


class RuleSet(BenchModel):
    rules: list[PrivacyRule]


class RedactionMap(BenchModel):
    case_sensitive: bool = False
    replacements: dict[str, str] = Field(default_factory=dict)
    deny_terms: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_terms(self) -> Self:
        if any(not term.strip() for term in [*self.replacements, *self.deny_terms]):
            raise ValueError("Redaction terms cannot be blank")
        if not self.case_sensitive and len(self.replacements) != len(
            {term.lower() for term in self.replacements}
        ):
            raise ValueError("Duplicate case-insensitive replacement terms")
        return self


def load_rules(path: Path | None = None) -> list[PrivacyRule]:
    if path is None:
        path = DEFAULT_RULES
        if not path.is_file():
            package = Path(__file__).resolve().parent
            path = package / "default_rules.yaml"
            if not path.is_file():
                path = package.parents[2] / DEFAULT_RULES
    return RuleSet.model_validate(
        yaml.safe_load(path.read_text(encoding="utf-8"))
    ).rules


def load_redaction_map(path: Path) -> RedactionMap:
    return RedactionMap.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
