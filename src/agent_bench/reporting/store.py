"""Round-trip benchmark artifacts using strict Pydantic JSON validation."""

from pathlib import Path
from tempfile import NamedTemporaryFile

from agent_bench.models import BenchModel, RunManifest, RunSummary, TrialResult


def save_json(path: Path, model: BenchModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = model.model_dump_json(indent=2)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(payload + "\n")
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def save_manifest(run_dir: Path, manifest: RunManifest) -> None:
    save_json(run_dir / "run_manifest.json", manifest)


def load_manifest(run_dir: Path) -> RunManifest:
    return RunManifest.model_validate_json((run_dir / "run_manifest.json").read_bytes())


def save_trial(trial_dir: Path, trial: TrialResult) -> None:
    save_json(trial_dir / "trial_result.json", trial)


def load_trial(trial_dir: Path) -> TrialResult:
    return TrialResult.model_validate_json(
        (trial_dir / "trial_result.json").read_bytes()
    )


def save_summary(run_dir: Path, summary: RunSummary) -> None:
    save_json(run_dir / "summary.json", summary)


def load_summary(run_dir: Path) -> RunSummary:
    return RunSummary.model_validate_json((run_dir / "summary.json").read_bytes())
