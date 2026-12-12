# Collaboration & Engineering Guidelines (`AGENTS.md`)

This repository (`agent-benchmark`) evaluates LLMs and agent harnesses (`codex`, `antigravity`/`agy`, `dsh`, etc.) on sanitized daily tasks.

## Roles & Workflow

- **Gemini (Architect & Supervisor)**: Owns architecture design (`docs/DESIGN.md`), task specs, privacy policy, code review, and final acceptance verification.
- **Codex (Implementation Engineer)**: Owns actual code implementation, refactoring, unit/integration tests, and CLI tooling strictly following `docs/DESIGN.md`.

## Mandatory Privacy Rules (Zero-Leak Policy)

1. **Never commit sensitive or personally identifiable information** into `tasks/`, `configs/`, `docs/`, `tests/`, or `src/`. This includes:
   - Real names, personal/corporate emails, phone numbers, internal usernames
   - Company names, internal project codenames, internal URLs/domains (`.corp`, `.internal`, `.lan`, etc.)
   - API keys, tokens, credentials, private keys, cookies
   - Private/internal IP addresses (except RFC 5737 doc ranges `192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24` and `127.0.0.1`)
   - Local absolute home paths (`/home/<user>/...`, `/Users/<user>/...`, `C:\Users\<user>\...`)
2. **Use synthetic placeholders only**: e.g. `example.com`, `example.test`, `acme-service`, `alice@example.com`, `192.0.2.10`.
3. **Local-only files (gitignored)**:
   - `privacy/redaction.local.yaml` (real-term -> alias mapping)
   - `configs/targets.local.yaml` (personal models/endpoints/flags)
   - `drafts/` (unsanitized task drafts before redaction)
   - `runs/` (benchmark execution artifacts and transcripts)
4. **Gate**: Before declaring any task or PR ready, run `uv run agent-bench privacy scan` and `uv run pytest`.

## Engineering Standards

- Python >= 3.11 managed with `uv` (`pyproject.toml`).
- Strong typing with Pydantic v2 models for all schemas and serialized artifacts.
- Keep `tasks/<category>/<id>/verify/` strictly hidden from the agent workspace during execution.
- Clean subprocess lifecycle: always use isolated working directories, timeouts, and process-group cleanup.
- Format & lint with `ruff`.
