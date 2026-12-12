# `agent-benchmark` Architecture & Implementation Design

> Owner: Gemini (Architect & Supervisor)  
> Implementer: Codex  
> Status: v0.1 Initial Architecture Spec

## 1. Goals & Scope

`agent-benchmark` is a local-first evaluation framework for benchmarking LLM + Agent Harness combinations on realistic, **privacy-sanitized** daily engineering and knowledge tasks.

Core requirements:
1. **Multi-harness support**: Unified adapter abstraction supporting `codex`, `antigravity` (`agy`), `dsh` (DeepSeek Harness), plus a deterministic `mock` adapter for offline testing and easy future extension (`claude`, `opencode`, etc.).
2. **Daily task coverage**:
   - `coding`: feature implementation, bug fixing, refactoring (graded via hidden deterministic tests/scripts).
   - `research_doc`: technical research, RFC/architecture design, documentation writing (graded via structured Rubric with LLM-as-a-Judge and/or human review).
   - `automation`: shell scripting, log/data processing, structured transformation (graded via deterministic output assertions and scripts).
3. **Privacy-first by construction**:
   - Automated privacy scanner (`agent-bench privacy scan`) detecting secrets, PII, internal domains, private IPs, local paths, and any raw terms defined in local redaction maps.
   - Deterministic redaction workflow (`agent-bench privacy redact`) turning raw drafts in gitignored `drafts/` into safe, sanitized tasks in `tasks/` via gitignored `privacy/redaction.local.yaml`.
   - Automatic privacy preflight check before benchmark runs.
4. **Isolated, reproducible execution**:
   - Every `(task_id, target_id, trial_index)` executes in a fresh temporary workspace copied from `task/fixture/`.
   - `task/verify/` is **never** exposed to the agent workspace during execution.
   - Captures complete run artifacts: git diff, raw stdout/stderr, JSONL event stream, final response, wall-clock duration, token usage (when reported), and grading breakdown.

---

## 2. Repository Structure

```text
agent-benchmark/
├── AGENTS.md
├── README.md
├── pyproject.toml
├── .gitignore
├── configs/
│   └── targets.example.yaml
├── docs/
│   └── DESIGN.md
├── privacy/
│   ├── rules.yaml
│   └── redaction.example.yaml
├── tasks/
│   ├── coding/
│   │   └── py-rate-limiter-bugfix/
│   │       ├── task.yaml
│   │       ├── fixture/
│   │       └── verify/
│   ├── research_doc/
│   │   └── cache-architecture-rfc/
│   │       ├── task.yaml
│   │       └── fixture/
│   └── automation/
│       └── log-summary-pipeline/
│           ├── task.yaml
│           ├── fixture/
│           └── verify/
├── src/
│   └── agent_bench/
│       ├── __init__.py
│       ├── cli.py
│       ├── models.py
│       ├── config.py
│       ├── privacy/
│       │   ├── __init__.py
│       │   ├── rules.py
│       │   ├── scanner.py
│       │   └── redactor.py
│       ├── harnesses/
│       │   ├── __init__.py
│       │   ├── base.py
│       │   ├── codex.py
│       │   ├── antigravity.py
│       │   ├── dsh.py
│       │   ├── mock.py
│       │   └── registry.py
│       ├── runner/
│       │   ├── __init__.py
│       │   ├── workspace.py
│       │   └── executor.py
│       ├── graders/
│       │   ├── __init__.py
│       │   ├── base.py
│       │   ├── command.py
│       │   ├── output_check.py
│       │   └── rubric.py
│       └── reporting/
│           ├── __init__.py
│           ├── store.py
│           └── markdown.py
└── tests/
    ├── test_models_and_loader.py
    ├── test_privacy.py
    ├── test_harnesses.py
    ├── test_workspace_and_runner.py
    ├── test_graders.py
    └── test_cli_e2e.py
```

### `.gitignore` Additions
Ensure the following local/runtime paths are ignored:
- `runs/`
- `drafts/`
- `privacy/*.local.yaml`, `privacy/*.local.yml`, `privacy/*.local.json`
- `configs/*.local.yaml`, `configs/*.local.yml`
- `.pytest_cache/`, `.ruff_cache/`

---

## 3. Tech Stack & Packaging (`pyproject.toml`)

- Python `>=3.11`, managed via `uv` (`hatchling` or `setuptools` build backend with `src` layout).
- Runtime dependencies:
  - `pydantic>=2.7`
  - `pyyaml>=6.0`
  - `typer>=0.12`
  - `rich>=13.7`
- Dev dependencies (`[dependency-groups]` / `[project.optional-dependencies]`):
  - `pytest>=8.0`
  - `ruff>=0.6`
- Console script entrypoint: `agent-bench = "agent_bench.cli:app"`.

---

## 4. Core Data Models (`src/agent_bench/models.py`)

Use Pydantic v2 `BaseModel` with strict validation and JSON serialization.

### 4.1 Task Schema (`task.yaml`)
```yaml
id: py-rate-limiter-bugfix
title: Fix sliding window rate limiter edge cases
category: coding                  # coding | research_doc | automation
version: "1.0"
tags: [python, bugfix, concurrency]
timeout_seconds: 300
privacy:
  sanitized: true
  allow_patterns: []              # Optional explicit regexes allowlisted for this task
prompt: |
  You are working in a Python package implementing a sliding-window rate limiter.
  ...
workspace:
  init_git: true                  # Initialize a clean git repo in the isolated copy so diffs can be recorded
  copy_fixture: true              # Copy fixture/ into workspace if present
graders:
  - type: command                 # command | output_check | rubric
    name: hidden-pytest
    weight: 1.0
    commands:
      - cmd: "python3 -m pytest -q $BENCH_VERIFY_DIR/test_hidden.py"
        timeout_seconds: 60
```

Supported grader specs (discriminated union on `type`):
1. `CommandGraderSpec`:
   - `type: Literal["command"]`
   - `name: str`
   - `weight: float = 1.0`
   - `commands: list[CommandCheck]` where `CommandCheck` has `cmd: str`, `timeout_seconds: int = 60`, `expected_exit_code: int = 0`, `cwd: Literal["workspace", "verify"] = "workspace"`.
2. `OutputCheckGraderSpec`:
   - `type: Literal["output_check"]`
   - `name: str`
   - `weight: float = 1.0`
   - `checks: list[OutputCheck]` supporting:
     - `kind: "file_exists"`, `path: str`
     - `kind: "regex_match"`, `target: Literal["file", "response"]`, `path: str | None`, `pattern: str`
     - `kind: "regex_not_match"`, `target: Literal["file", "response"]`, `path: str | None`, `pattern: str`
     - `kind: "json_subset"`, `target: Literal["file", "response"]`, `path: str | None`, `expected: dict[str, Any]` (deep subset match)
3. `RubricGraderSpec`:
   - `type: Literal["rubric"]`
   - `name: str`
   - `weight: float = 1.0`
   - `target_file: str | None = None` (if set, grade the generated file in workspace; otherwise grade `final_response`)
   - `criteria: list[RubricCriterion]` where each has `id: str`, `description: str`, `weight: float = 1.0`, `max_score: int = 5`.
   - `pass_threshold: float = 0.7`

### 4.2 Target Matrix Schema (`configs/targets.example.yaml`)
```yaml
targets:
  - id: codex-default
    harness: codex                # codex | antigravity | dsh | mock
    model: null                   # Optional model override
    enabled: true
    timeout_seconds: 300
    options:
      sandbox: workspace-write    # Harness-specific options
      extra_args: []
  - id: agy-default
    harness: antigravity
    model: null
    enabled: true
    options:
      mode: auto
      effort: medium
      extra_args: []
  - id: dsh-headless
    harness: dsh
    model: null                   # If set, injected via temporary --patch YAML for agent-default-model
    enabled: true
    options:
      profile: headless
      provider: null              # Optional provider override when model is set
      permission_mode: workspace-write
      approval_policy: never
      extra_args: []
  - id: mock-smoke
    harness: mock
    model: mock-v1
    enabled: false
    options:
      mode: echo                  # echo | apply_solution | fail
```

### 4.3 Execution & Grading Results
- `TokenUsage`: `input_tokens: int | None`, `output_tokens: int | None`, `total_tokens: int | None`, `cached_tokens: int | None`
- `HarnessResult`: `exit_code: int`, `timed_out: bool`, `duration_seconds: float`, `final_response: str`, `raw_stdout_path: str`, `raw_stderr_path: str`, `events_count: int`, `tool_calls_count: int`, `token_usage: TokenUsage | None`, `command: list[str]`, `error: str | None`
- `GraderResult`: `grader_name: str`, `grader_type: str`, `status: Literal["passed", "failed", "pending_review", "error"]`, `score: float | None` (normalized `0.0..1.0`, or `None` when `pending_review`), `weight: float`, `details: dict[str, Any]`
- `TrialResult`: `run_id`, `task_id`, `task_category`, `target_id`, `harness`, `model`, `trial_index`, `started_at`, `finished_at`, `harness_result`, `grader_results`, `overall_status` (`passed | failed | pending_review | error | timeout`), `overall_score: float | None`, `diff_path: str | None`, `artifacts_dir: str`.

---

## 5. Privacy Protection System (`src/agent_bench/privacy/`)

### 5.1 Built-in + Configurable Detection Rules (`privacy/rules.yaml`)
Every rule has `id`, `severity` (`error` | `warning`), `pattern` (regex), `description`, and optional `allow_patterns`.

Built-in default rules (loaded from `privacy/rules.yaml` with code fallback):
1. **Secrets & Credentials (`error`)**:
   - OpenAI/Anthropic/GitHub/AWS/Slack/Bearer/generic API key patterns (`sk-...`, `ghp_...`, `gho_...`, `AKIA[0-9A-Z]{16}`, `xox[baprs]-...`, `-----BEGIN (RSA|EC|OPENSSH|PRIVATE) KEY-----`).
2. **Personal/Corporate Emails (`error`)**:
   - Email regex, **allowlisting** safe RFC/example domains: `@example\.com`, `@example\.org`, `@example\.net`, `@example\.test`, `@acme\.test`, `@localhost`.
3. **Local Absolute User Paths (`error`)**:
   - `/home/<username>/`, `/Users/<username>/`, `C:\Users\<username>\` (flagging real user home paths unless explicitly allowlisted).
4. **Internal Domains & Hostnames (`error`)**:
   - Domains ending in `.corp`, `.internal`, `.lan`, `.local`, `.intranet`, `.private` (excluding `example.test`, `localhost`).
5. **IPv4 Addresses (`error`)**:
   - Private RFC1918 ranges (`10.x.x.x`, `172.16-31.x.x`, `192.168.x.x`) and non-doc public IPv4s, **allowlisting** `127.0.0.1`, `0.0.0.0`, and RFC 5737 doc ranges (`192.0.2.x`, `198.51.100.x`, `203.0.113.x`).
6. **Phone Numbers (`warning` or `error`)**:
   - Mainland China mobile (`(?<!\d)1[3-9]\d{9}(?!\d)`) and international formatted phone numbers (careful to avoid false positives on timestamps/hashes).
7. **Local Redaction Map Leakage (`error`)**:
   - If `privacy/redaction.local.yaml` exists (or passed via `--redaction-map`), **every raw key** in `replacements` and every entry in `deny_terms` is scanned case-insensitively across all target files. Finding any raw term raises an `error`.

### 5.2 Redaction Map Schema (`privacy/redaction.example.yaml`)
```yaml
# Copy to privacy/redaction.local.yaml (gitignored). NEVER commit real values.
case_sensitive: false
replacements:
  "RealCompanyName": "AcmeCorp"
  "internal-project-x": "service-alpha"
  "legacy-internal-host": "api.example.test"
  "old-contact@example.com": "alice@example.com"
deny_terms:
  - "secret-codename"
```

### 5.3 Scanner & Redactor Behavior
- **Scanner (`scanner.py`)**:
  - Skips binary files (null-byte check) and ignored directories (`.git`, `.venv`, `__pycache__`, `node_modules`, `runs`, `drafts`, `privacy/redaction.local.yaml`, `configs/targets.local.yaml`).
  - Supports per-task `privacy.allow_patterns` from `task.yaml` when scanning inside a task directory.
  - Returns `PrivacyReport(scanned_files, findings)` with file path, line number, rule_id, severity, and **masked snippet** (so the scanner output itself does not print raw secrets verbatim!).
- **Redactor (`redactor.py`)**:
  - Copies an input draft directory (e.g., `drafts/my-raw-task`) to an output directory (e.g., `tasks/coding/my-clean-task`).
  - Sorts replacement keys by length descending (longest-match-first) to avoid partial replacement corruption.
  - Applies replacements to both file contents AND relative file/directory names (if a filename contains a sensitive project name!).
  - Automatically runs `scanner.scan_paths([output_dir])` afterwards and reports any remaining privacy findings.

---

## 6. Harness Adapters (`src/agent_bench/harnesses/`)

### 6.1 Base Interface (`base.py`)
```python
class HarnessAdapter(ABC):
    name: str

    @abstractmethod
    def build_command(self, request: HarnessRequest) -> BuiltCommand:
        """Return argv, stdin_text, env overrides, and any temp files to clean up."""

    @abstractmethod
    def parse_output(self, stdout_text: str, stderr_text: str, artifacts: dict[str, Path]) -> ParsedHarnessOutput:
        """Extract final_response, events_count, tool_calls_count, token_usage, error."""

    def is_available(self) -> tuple[bool, str]:
        """Check CLI binary availability via shutil.which + optional --version."""

    def run(self, request: HarnessRequest) -> HarnessResult:
        """Execute subprocess in isolated cwd with timeout, process-group kill, artifact persistence."""
```

Subprocess execution requirements:
- Always run with `cwd=request.workspace_dir` and `start_new_session=True`.
- On timeout, send `SIGTERM` then `SIGKILL` to the entire process group (`os.killpg`) so orphaned subshells/MCP servers never linger.
- Persist `stdout.log` and `stderr.log` directly inside `request.artifacts_dir`.
- Sanitize environment: remove benchmark internal vars (`BENCH_*`), keep required auth/PATH/HOME variables so local CLIs work normally, plus merge optional `target.env`.

### 6.2 Concrete Adapters

1. **`codex` (`codex.py`)**:
   - Command:
     ```text
     codex exec --json -C <workspace> -o <artifacts_dir>/last_message.txt --ephemeral --skip-git-repo-check -s <sandbox> [-m <model>] [extra_args...] -
     ```
   - `stdin_text`: `request.prompt`
   - Default `sandbox`: `"workspace-write"` (configurable via `target.options["sandbox"]`).
   - Output parsing:
     - Parse JSONL lines in `stdout.log` tolerantly (ignore non-JSON diagnostic lines).
     - Count events and tool/command execution items (e.g., `item.completed` where item type is command/tool/mcp/file_change).
     - Extract token usage from `turn.completed` / `usage` objects (`input_tokens`, `cached_input_tokens`, `output_tokens`).
     - Prefer `<artifacts_dir>/last_message.txt` if non-empty, else fallback to the last `agent_message` text in JSONL, else raw stdout.

2. **`antigravity` (`antigravity.py`)**:
   - Command:
     ```text
     agy -p --output-format stream-json --mode <mode> --disable-slash-commands [--model <model>] [--effort <effort>] [--sandbox] [--print-timeout <sec>s] [extra_args...] <prompt>
     ```
   - Working directory: `cwd=<workspace>`.
   - Default `mode`: `"auto"` (configurable via `target.options["mode"]`; optional `effort`, `sandbox: bool`, `dangerously_skip_permissions: bool`).
   - Output parsing:
     - Parse NDJSON lines in `stdout.log` tolerantly.
     - Extract assistant final message / `result` text, tool call counts, token usage (supporting common stream-json fields: `result`, `message.content`, `usage`, `tool_use`/`tool_call`), and error messages.

3. **`dsh` (`dsh.py`)**:
   - Command:
     ```text
     dsh --profile <profile> [--patch <tmp_patch.yml>] --json --permission-mode <permission_mode> --approval-policy <approval_policy> [extra_args...] -
     ```
   - `stdin_text`: `request.prompt`
   - Defaults: `profile="headless"`, `permission_mode="workspace-write"`, `approval_policy="never"`.
   - Model override: if `target.model` or `target.options.get("provider")` is set, generate a temporary YAML patch file in `artifacts_dir/dsh_model_patch.yml`:
     ```yaml
     - id: agent-default-model
       config:
         model: <model>
         provider: <provider>   # included only if specified
     ```
     and pass `--patch <path>`.
   - Output parsing:
     - Parse NDJSON lines in `stdout.log` tolerantly; extract final response text (last assistant/result/message event), event count, tool calls, token usage, and error details.

4. **`mock` (`mock.py`)**:
   - Pure-Python adapter (no external binary required), executes deterministically for unit/integration tests and smoke runs.
   - Modes via `target.options["mode"]`:
     - `echo`: echoes prompt summary and writes optional configured files (`options.write_files: dict[str, str]`).
     - `solve_commands`: runs configured shell/python snippets (`options.commands: list[str]`) inside `workspace_dir` (useful in E2E tests to simulate a passing vs failing agent!).
     - `fail`: simulates non-zero exit code.

---

## 7. Isolated Workspace & Runner (`src/agent_bench/runner/`)

### 7.1 Workspace Manager (`workspace.py`)
For each trial:
1. Create an isolated directory under `runs/<run_id>/trials/<task_id>__<target_id>__t<trial_index>/workspace/` (or a temp dir copied/archived as needed; keeping `workspace/` inside the trial artifact directory or copying diff + final snapshot makes inspection super convenient, with an option `--cleanup-workspace` to remove workspace files after saving `diff.patch`). Let's store execution workspace in a temp directory (`tempfile.mkdtemp(prefix="agent-bench-")`) so agents NEVER see `runs/` or parent repo `.git` by traversing upward!
2. Copy `task_dir/fixture/` contents into `workspace_dir` (NEVER copy `verify/` or `task.yaml`).
3. If `task.workspace.init_git` is true:
   - Run `git init -q`, configure local `user.name=benchmark`, `user.email=benchmark@example.test`, `git add -A`, `git commit -q -m "baseline"`.
   - After harness finishes, capture `git status --short` and `git diff` (plus untracked file diffs or patch) into `artifacts_dir/workspace.diff`.
4. After grading finishes, clean up the temp workspace (unless `--keep-workspaces` is passed, in which case record its path).

### 7.2 Benchmark Executor (`executor.py`)
1. Run privacy preflight scan on all selected task directories (unless `skip_privacy_check=True`). Abort cleanly with non-zero exit if any `error` finding is detected.
2. Create `runs/<run_id>/` (`YYYYMMDD-HHMMSS-<short_hex>`), save `run_manifest.json` (tasks, targets, trials, timestamp, git commit of benchmark repo if available).
3. Execute `(task, target, trial_index)` combinations (supporting `concurrency >= 1` via `ThreadPoolExecutor` since subprocesses are I/O-bound).
4. For each trial:
   - Prepare isolated workspace.
   - Invoke harness adapter.
   - Save `final_response.md`, `workspace.diff`, `stdout.log`, `stderr.log`.
   - Run all configured graders on the workspace + response + hidden `verify/`.
   - Compute weighted `overall_score` and `overall_status`:
     - If harness timed out -> `timeout`
     - If harness errored/exited non-zero AND no grader passed -> `error` (note: still run graders if exit_code != 0? Yes, record grader results, or mark `failed`/`error` cleanly; if any grader returns `pending_review`, overall is `pending_review` unless deterministic graders already failed)
     - Specifically:
       - If `timed_out`: `overall_status = "timeout"`, `overall_score = 0.0`
       - Else if any grader has `status == "error"`: `overall_status = "error"`
       - Else if any grader has `status == "pending_review"`: `overall_status = "pending_review"`, `overall_score = None` (partial deterministic score stored in grader_results)
       - Else compute weighted average `overall_score = sum(g.score * g.weight) / sum(g.weight)`; `overall_status = "passed"` if all graders passed else `"failed"`.
   - Persist `trial_result.json`.
5. Aggregate results into `summary.json` and render `report.md`.

---

## 8. Graders (`src/agent_bench/graders/`)

1. **`CommandGrader` (`command.py`)**:
   - Runs each `CommandCheck` with env vars:
     - `BENCH_WORKSPACE`: path to agent's finished workspace
     - `BENCH_VERIFY_DIR`: path to `task_dir/verify`
     - `BENCH_RESPONSE_FILE`: path to `artifacts_dir/final_response.md`
     - `BENCH_TASK_DIR`: path to `task_dir`
   - Score = fraction of checks matching `expected_exit_code` (`passed_count / total_count`). Passed iff all checks pass. Captures stdout/stderr per check in `details`.
2. **`OutputCheckGrader` (`output_check.py`)**:
   - Evaluates declarative checks (`file_exists`, `regex_match`, `regex_not_match`, `json_subset`).
   - Score = fraction of passed checks. Passed iff all checks pass. Captures per-check pass/fail details.
3. **`RubricGrader` (`rubric.py`)**:
   - Reads the evaluated content (`workspace / target_file` if specified and exists, else `final_response`).
   - Always writes `artifacts_dir/rubric_<grader_name>_prompt.md` and `artifacts_dir/rubric_<grader_name>_manual.yaml` so human review is always supported out of the box.
   - If `judge_target` is NOT provided: returns `status="pending_review"`, `score=None`.
   - If `judge_target` IS provided: invokes the judge target's `HarnessAdapter` in a clean temp dir with a strict JSON rubric prompt requesting:
     ```json
     {
       "criteria": [
         {"id": "<criterion_id>", "score": 4, "rationale": "..."}
       ],
       "summary": "..."
     }
     ```
     Parses JSON (tolerating markdown code fences), validates criterion scores in `[0, max_score]`, computes weighted normalized score `0.0..1.0`, and marks `passed` iff `score >= pass_threshold`.
   - Also supports loading a filled manual review file if present (`agent-bench grade <run_dir>` picks up completed `*_manual.yaml` files or re-runs LLM judge!).

---

## 9. Reporting (`src/agent_bench/reporting/`)

`markdown.py` generates `runs/<run_id>/report.md`:
1. **Run Metadata**: Run ID, timestamp, task count, target count, trials per cell.
2. **Leaderboard Table (by Target)**:
   - Target ID | Harness | Model | Pass Rate | Avg Score | Pending Review | Avg Duration (s) | Avg Tool Calls | Total Tokens
3. **Category Breakdown Table**:
   - Score & pass rate per `(Target, Category)`.
4. **Task x Target Matrix**:
   - Compact matrix showing status icon + score + duration for every `(Task, Target)`.
5. **Failure & Pending Review Notes**:
   - Concise summary of failed checks, errors, and instructions for reviewing `pending_review` rubric artifacts.

---

## 10. CLI Specification (`src/agent_bench/cli.py`)

Using `typer` + `rich`:
- `agent-bench doctor`:
  - Verifies installed binaries (`codex`, `agy`, `dsh`, `git`, `python3`), prints version/status table, and checks if `privacy/redaction.local.yaml` exists.
- `agent-bench tasks list [--tasks-dir tasks] [--category ...] [--tag ...]`:
  - Lists discovered tasks in a Rich table.
- `agent-bench privacy scan [PATHS...] [--rules privacy/rules.yaml] [--redaction-map privacy/redaction.local.yaml] [--strict]`:
  - Defaults to scanning `tasks/`, `configs/`, `docs/`, `README.md`.
  - Exits `0` if no `error` findings (or no `warning` if `--strict`), exits `1` otherwise.
- `agent-bench privacy redact --input <dir> --output <dir> [--map privacy/redaction.local.yaml] [--force]`:
  - Copies & redacts draft directory to target path, then automatically scans output.
- `agent-bench run --targets <file> [--tasks-dir tasks] [--target <id>]... [--task <id>]... [--category <cat>]... [--trials 1] [--concurrency 1] [--judge-target <id>] [--output-dir runs] [--skip-privacy-check] [--keep-workspaces] [--dry-run]`:
  - Runs the benchmark matrix and prints Rich summary + path to `report.md`.
- `agent-bench grade <run_dir> [--targets <file>] [--judge-target <id>]`:
  - Re-grades rubric/manual trials in an existing run and regenerates `summary.json` and `report.md`.
- `agent-bench report <run_dir> [--format md|json]`:
  - Prints or regenerates the report for `<run_dir>`.

---

## 11. Built-in Sanitized Sample Tasks (`tasks/`)

All 3 sample tasks MUST be 100% synthetic, realistic, self-contained, and pass `agent-bench privacy scan --strict`:

1. **`tasks/coding/py-rate-limiter-bugfix`**:
   - Fixture: small Python module `rate_limiter.py` implementing a sliding-window rate limiter with 2 subtle realistic bugs (e.g., off-by-one boundary condition at exact window expiry + missing cleanup/thread-safety or per-key isolation bug) and basic `test_basic.py`.
   - Hidden `verify/test_hidden.py`: comprehensive pytest suite verifying boundary expiry, multi-key isolation, burst behavior, and monotonicity with injectable clock.
   - Grader: `command` (`python3 -m pytest -q`).
2. **`tasks/research_doc/cache-architecture-rfc`**:
   - Fixture: `context.md` describing a fictional high-read catalog service (`acme-catalog`, `api.example.test`) experiencing cache stampede & stale reads.
   - Prompt: write `RFC.md` analyzing root causes, comparing 2+ mitigation strategies (singleflight/request coalescing, probabilistic early expiration, lease/versioned invalidation), recommending one with rollout & observability metrics.
   - Grader: `output_check` (verifies `RFC.md` exists and covers required sections) + `rubric` (weighted criteria for root-cause clarity, tradeoff depth, operational rollout plan).
3. **`tasks/automation/log-summary-pipeline`**:
   - Fixture: `logs/app.jsonl` containing synthetic structured JSONL service logs (using only `192.0.2.x` RFC 5737 IPs and `example.test` hosts).
   - Prompt: write/run a script that produces `output/summary.json` aggregating request counts by endpoint, error rate, and p95 latency per service.
   - Grader: `output_check` (`file_exists` + `json_subset` verifying exact aggregated counts/metrics) + `command` verification script checking p95 accuracy within tolerance.

---

## 12. Verification & Acceptance Criteria

Before the initialization is considered complete, all of the following MUST pass:
1. `uv sync --all-groups` (or `uv sync --dev`) installs cleanly with zero errors.
2. `uv run ruff check src tests` passes with zero warnings/errors.
3. `uv run pytest` passes 100%, covering:
   - Schema validation & task discovery
   - Privacy scanner (detects secrets, real emails, private IPs, local paths, redaction map leaks; allowlists `example.com`, RFC 5737 IPs) & redactor end-to-end
   - Harness command construction & JSONL/stream-json output parsing for `codex`, `antigravity`, `dsh`, and `mock`
   - Isolated workspace execution (verifies `verify/` is never leaked into agent workspace, git diff is captured, timeouts terminate cleanly)
   - All 3 graders (`command`, `output_check`, `rubric` in both `manual` and `llm_judge` via `mock`)
   - CLI end-to-end tests (`doctor`, `tasks list`, `privacy scan`, `privacy redact`, `run` with `mock` target, `grade`, `report`)
4. `uv run agent-bench privacy scan --strict` passes cleanly on the entire repo (`tasks/`, `configs/`, `docs/`, `README.md`).
5. `uv run agent-bench run --targets configs/targets.example.yaml --target mock-smoke` runs end-to-end and generates a valid `report.md`.
