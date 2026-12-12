from ipaddress import IPv4Address
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from agent_bench.cli import app
from agent_bench.privacy.redactor import redact_directory
from agent_bench.privacy.rules import RedactionMap, load_rules
from agent_bench.privacy.scanner import scan_paths


@pytest.mark.parametrize(
    ("rule", "value"),
    [
        ("secret_token", "sk-" + "test" * 8),
        ("secret_token", "sk-ant-" + "test" * 8),
        ("secret_token", "ghp_" + "a" * 30),
        ("secret_token", "gho_" + "a" * 30),
        ("secret_token", "AKIA" + "Z" * 16),
        ("secret_token", "xoxb-" + "sample" * 3),
        ("bearer_token", "Bearer " + "sample" * 4),
        ("generic_key", 'api_key="' + "sample" * 4 + '"'),
        ("private_key", "-----BEGIN " + "OPENSSH PRIVATE KEY-----"),
        ("email", "sample@" + "fictional-example" + ".invalid"),
        ("local_path", "/home/" + "example-user" + "/file"),
        ("local_path", "/Users/" + "example-user" + "/file"),
        ("local_path", r"C:\Users" + "\\example-user\\file"),
        ("internal_domain", "sample." + "internal"),
        ("internal_domain", "sample." + "lan"),
        ("ipv4", str(IPv4Address(0x0A000003))),
        ("ipv4", str(IPv4Address(0xAC100003))),
        ("ipv4", str(IPv4Address(0xC0A80003))),
        ("ipv4", str(IPv4Address(0xC0010203))),
        ("phone", "13" + "0" * 9),
        ("phone", "+" + "1 000 000 0000"),
    ],
)
def test_detection_masks_values(tmp_path, rule, value):
    sample = tmp_path / "sample.txt"
    sample.write_text("example\n" + value + "\n")
    report = scan_paths([sample])
    finding = next(f for f in report.findings if f.rule_id == rule)
    assert finding.line_number == 2
    assert finding.severity == ("warning" if rule == "phone" else "error")
    assert value not in report.model_dump_json()


def test_allowlists_and_ignored_files(tmp_path):
    (tmp_path / "sample.txt").write_text(
        "alice@example.com alice@EXAMPLE.org alice@example.net alice@example.test "
        "alice@acme.test alice@localhost 192.0.2.10 198.51.100.10 203.0.113.10 "
        "127.0.0.1 0.0.0.0 999.999.999.999 privacy/redaction.local.yaml"
    )
    (tmp_path / "binary.dat").write_bytes(b"\0" + b"sk-" + b"a" * 32)
    for name in ("drafts", "runs", ".git", "privacy", "configs"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "settings.local.yaml").write_text("sk-" + "z" * 32)
    report = scan_paths([tmp_path])
    assert report.scanned_files == 1
    assert report.findings == []


def test_task_allow_patterns_only_cover_matched_spans(tmp_path):
    (tmp_path / "task.yaml").write_text(
        yaml.safe_dump(
            {
                "privacy": {
                    "sanitized": True,
                    "allow_patterns": [r"sample@fictional\.invalid"],
                }
            }
        )
    )
    sample = tmp_path / "text"
    sample.write_text("sample@fictional" + ".invalid second@fictional" + ".invalid")
    report = scan_paths([tmp_path])
    [finding] = report.findings
    assert Path(finding.path).name == "text"
    assert finding.line_number == 1


def test_map_leaks_in_content_and_filename_are_masked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = Path("privacy")
    path.mkdir()
    (path / "redaction.local.yaml").write_text(
        yaml.safe_dump(
            {
                "case_sensitive": True,
                "replacements": {"sample-old": "sample-new"},
                "deny_terms": ["sample-denied"],
            }
        )
    )
    Path("SAMPLE-OLD.txt").write_text("SAMPLE-DENIED")
    report = scan_paths([Path(".")])
    assert report.scanned_files == 1
    assert [f.rule_id for f in report.findings] == ["redaction_map", "redaction_map"]
    assert "SAMPLE-" not in report.model_dump_json()


def test_redactor_copy_filenames_longest_match_and_rescan(tmp_path):
    source = tmp_path / "drafts" / "sample"
    nested = source / "old-service"
    nested.mkdir(parents=True)
    original = "OLD-SERVICE old denied\r\n"
    (nested / "OLD.txt").write_bytes(original.encode())
    (nested / "image.bin").write_bytes(b"old\0")
    destination = tmp_path / "clean"
    mapping = RedactionMap(
        replacements={"old": "new", "old-service": "service-alpha"},
        deny_terms=["denied"],
    )
    report = redact_directory(source, destination, mapping)
    assert (
        destination / "service-alpha/new.txt"
    ).read_bytes() == b"service-alpha new denied\r\n"
    assert (destination / "service-alpha/image.bin").read_bytes() == b"old\0"
    assert (nested / "OLD.txt").read_bytes() == original.encode()
    assert [f.rule_id for f in report.findings] == ["redaction_map"]
    with pytest.raises(FileExistsError):
        redact_directory(source, destination, mapping)
    assert not redact_directory(
        source,
        destination,
        RedactionMap(replacements={**mapping.replacements, "denied": "safe"}),
        force=True,
    ).findings


def test_redactor_collision_preserves_existing_directory(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "alpha.txt").write_text("example")
    (source / "beta.txt").write_text("example")
    destination = tmp_path / "output"
    destination.mkdir()
    existing = destination / "example.txt"
    existing.write_text("original")
    with pytest.raises(FileExistsError):
        redact_directory(
            source,
            destination,
            RedactionMap(replacements={"alpha": "beta"}),
            force=True,
        )
    assert existing.read_text() == "original"


def test_packaged_rules_and_cli(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert load_rules()
    sample = tmp_path / "content.txt"
    sample.write_text("13" + "0" * 9)
    runner = CliRunner()
    assert runner.invoke(app, ["privacy", "scan", str(sample)]).exit_code == 0
    result = runner.invoke(app, ["privacy", "scan", "--strict", str(sample)])
    assert result.exit_code == 1
    assert "[REDACTED]" in result.stdout
