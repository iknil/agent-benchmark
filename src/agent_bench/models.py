"""Validated benchmark configuration and result records."""

import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

TaskCategory = Literal["coding", "research_doc", "automation"]
HarnessName = Literal["codex", "antigravity", "dsh", "mock"]
TrialStatus = Literal["passed", "failed", "pending_review", "error", "timeout"]
Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")]
PositiveInt = Annotated[int, Field(gt=0)]
Count = Annotated[int, Field(ge=0)]
Weight = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Score = Annotated[float, Field(ge=0, le=1)]


class BenchModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class PrivacySpec(BenchModel):
    sanitized: bool
    allow_patterns: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_patterns(self):
        for pattern in self.allow_patterns:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"Invalid allow pattern: {exc}") from exc
        return self


class WorkspaceSpec(BenchModel):
    init_git: bool = True
    copy_fixture: bool = True


class CommandCheck(BenchModel):
    cmd: str
    timeout_seconds: PositiveInt = 60
    expected_exit_code: int = 0
    cwd: Literal["workspace", "verify"] = "workspace"


class FileExistsCheck(BenchModel):
    kind: Literal["file_exists"]
    path: str


class ContentCheck(BenchModel):
    target: Literal["file", "response"]
    path: str | None = None

    @model_validator(mode="after")
    def validate_target(self):
        if self.target == "file" and not self.path:
            raise ValueError("File checks require a path")
        return self


class RegexCheck(ContentCheck):
    kind: Literal["regex_match", "regex_not_match"]
    pattern: str

    @model_validator(mode="after")
    def validate_pattern(self):
        try:
            re.compile(self.pattern)
        except re.error as exc:
            raise ValueError(f"Invalid check pattern: {exc}") from exc
        return self


class JsonSubsetCheck(ContentCheck):
    kind: Literal["json_subset"]
    expected: dict[str, Any]


OutputCheck = Annotated[
    FileExistsCheck | RegexCheck | JsonSubsetCheck, Field(discriminator="kind")
]


class GraderSpecBase(BenchModel):
    name: str
    weight: Weight = 1.0


class CommandGraderSpec(GraderSpecBase):
    type: Literal["command"]
    commands: list[CommandCheck] = Field(min_length=1)


class OutputCheckGraderSpec(GraderSpecBase):
    type: Literal["output_check"]
    checks: list[OutputCheck] = Field(min_length=1)


class RubricCriterion(BenchModel):
    id: Identifier
    description: str
    weight: Weight = 1.0
    max_score: PositiveInt = 5


class RubricGraderSpec(GraderSpecBase):
    type: Literal["rubric"]
    target_file: str | None = None
    criteria: list[RubricCriterion] = Field(min_length=1)
    pass_threshold: Score = 0.7


GraderSpec = Annotated[
    CommandGraderSpec | OutputCheckGraderSpec | RubricGraderSpec,
    Field(discriminator="type"),
]


class TaskSpec(BenchModel):
    id: Identifier
    title: str
    category: TaskCategory
    version: str
    tags: list[str] = Field(default_factory=list)
    timeout_seconds: PositiveInt = 300
    privacy: PrivacySpec
    prompt: str
    workspace: WorkspaceSpec = Field(default_factory=WorkspaceSpec)
    graders: list[GraderSpec]


class TargetSpec(BenchModel):
    id: Identifier
    harness: HarnessName
    model: str | None = None
    enabled: bool = True
    timeout_seconds: PositiveInt | None = None
    options: dict[str, Any] = Field(default_factory=dict)
    env: dict[str, str] = Field(default_factory=dict)


class TokenUsage(BenchModel):
    input_tokens: Count | None = None
    output_tokens: Count | None = None
    total_tokens: Count | None = None
    cached_tokens: Count | None = None


class HarnessResult(BenchModel):
    exit_code: int
    timed_out: bool
    duration_seconds: Annotated[float, Field(ge=0)]
    final_response: str
    raw_stdout_path: str
    raw_stderr_path: str
    events_count: Count = 0
    tool_calls_count: Count = 0
    token_usage: TokenUsage | None = None
    command: list[str] = Field(default_factory=list)
    error: str | None = None


class GraderResult(BenchModel):
    grader_name: str
    grader_type: str
    status: Literal["passed", "failed", "pending_review", "error"]
    score: Score | None = None
    weight: Weight = 1.0
    details: dict[str, Any] = Field(default_factory=dict)


class TrialResult(BenchModel):
    run_id: str
    task_id: Identifier
    task_category: TaskCategory
    target_id: Identifier
    harness: HarnessName
    model: str | None = None
    trial_index: Count
    started_at: datetime
    finished_at: datetime
    harness_result: HarnessResult
    grader_results: list[GraderResult]
    overall_status: TrialStatus
    overall_score: Score | None = None
    diff_path: str | None = None
    artifacts_dir: str


class RunManifest(BenchModel):
    run_id: str
    timestamp: datetime
    tasks: list[str]
    targets: list[str]
    trials: PositiveInt
    git_commit: str | None = None


class RunSummary(BenchModel):
    run_id: str
    results: list[TrialResult] = Field(default_factory=list)
