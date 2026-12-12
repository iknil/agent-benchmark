"""Copy a sanitized draft without changing the input."""

import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_bench.privacy.rules import RedactionMap, load_redaction_map
from agent_bench.privacy.scanner import PrivacyReport, scan_paths


def redact_directory(
    input_dir: Path,
    output_dir: Path,
    redaction_map: RedactionMap | Path,
    *,
    force: bool = False,
) -> PrivacyReport:
    source, destination = input_dir.resolve(), output_dir.resolve()
    if not source.is_dir():
        raise NotADirectoryError(source)
    if (
        output_dir.is_symlink()
        or source.is_relative_to(destination)
        or destination.is_relative_to(source)
    ):
        raise ValueError("Input and output must be separate directories")
    if destination.exists() and (not force or not destination.is_dir()):
        raise FileExistsError(destination)
    mapping = (
        load_redaction_map(redaction_map)
        if isinstance(redaction_map, Path)
        else redaction_map
    )
    flags = 0 if mapping.case_sensitive else re.IGNORECASE
    keys = sorted(mapping.replacements, key=len, reverse=True)
    regex = re.compile("|".join(f"({re.escape(key)})" for key in keys), flags)

    def replace(value: str) -> str:
        if not keys:
            return value
        return regex.sub(
            lambda match: mapping.replacements[keys[match.lastindex - 1]], value
        )

    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".redact-", dir=destination.parent) as temporary:
        staged = Path(temporary) / "staged-output"
        staged.mkdir()
        for entry in sorted(source.rglob("*")):
            if entry.is_symlink():
                raise ValueError("Redaction input contains a symbolic link")
            parts = [replace(part) for part in entry.relative_to(source).parts]
            if any(
                part in {"", ".", ".."} or "/" in part or "\\" in part for part in parts
            ):
                raise ValueError("Redaction produced an invalid path component")
            target = staged.joinpath(*parts)
            if entry.is_dir():
                target.mkdir()
            elif entry.is_file():
                data = entry.read_bytes()
                if b"\0" not in data:
                    data = replace(
                        data.decode("utf-8", errors="surrogateescape")
                    ).encode("utf-8", errors="surrogateescape")
                with target.open("xb") as stream:
                    stream.write(data)
                shutil.copymode(entry, target)
            else:
                raise ValueError("Redaction input contains a special file")
        backup = Path(temporary) / "previous-output"
        if destination.exists():
            destination.rename(backup)
        try:
            staged.rename(destination)
            return scan_paths([output_dir], redaction_map=mapping)
        except Exception:
            if destination.exists() and not staged.exists():
                destination.rename(staged)
            if backup.exists():
                backup.rename(destination)
            raise
