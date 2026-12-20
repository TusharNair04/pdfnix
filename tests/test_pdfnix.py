"""Public entry points, the practice document and the preferences upgrade path."""

import json
from pathlib import Path
from typing import Any

import pikepdf
import pytest
import typer
from typer.testing import CliRunner

from pdfnix import MOTTO, __version__, cli, tui
from pdfnix.terminal import Terminal

runner = CliRunner()


def invoke(*args: str | Path, code: int = 0) -> dict[str, Any]:
    result = runner.invoke(cli.app, ["--json", *map(str, args)])
    assert result.exit_code == code, (result.exception, result.output)
    return json.loads(result.stderr if code else result.stdout)


def test_pdfnix_entry_points(monkeypatch: pytest.MonkeyPatch) -> None:
    assert runner.invoke(cli.app, ["-V"]).stdout.strip() == f"PDFNix {__version__}"
    assert invoke("--version")["version"] == __version__
    help_result = runner.invoke(cli.app, [])
    assert help_result.exit_code == 0
    assert "PDFNix" in help_result.stdout and "demo" in help_result.stdout
    assert MOTTO in help_result.stdout
    launches = []

    def launch(app: typer.Typer, ui: Terminal, path: Path | None) -> None:
        launches.append((ui.name, path))

    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(tui, "launch", launch)
    assert runner.invoke(cli.app, []).exit_code == 0
    assert runner.invoke(cli.app, ["tui", "."]).exit_code == 0
    assert runner.invoke(cli.app, ["--help"]).exit_code == 0
    assert launches == [("tui", None), ("tui", Path.cwd())]


@pytest.mark.parametrize("env_override", [False, True])
def test_preferences_upgrade(
    document: Path, monkeypatch: pytest.MonkeyPatch, env_override: bool
) -> None:
    new = Path(invoke("config", "path")["path"])
    assert new == Path.cwd() / "preferences/pdfnix/config.toml"
    old = new.parent.parent / "pdfx-local/config.toml"
    if env_override:
        old = Path.cwd() / "previous.toml"
        monkeypatch.setenv("PDFX_LOCAL_CONFIG", str(old))
    old.parent.mkdir(parents=True, exist_ok=True)
    original = b"# keep my comments\n[split]\nevery = 3\n"
    old.write_bytes(original)
    assert invoke("config", "list")["source"] == str(old)
    assert len(invoke("split", document, "--dry-run")["outputs"]) == 2
    assert invoke("config", "init", "--dry-run")["settings"]["split"]["every"] == 3
    assert not new.exists()
    invoke("config", "init")
    assert new.is_file()
    invoke("config", "set", "split.every", "2")
    assert invoke("config", "list")["source"] == str(new)
    assert len(invoke("split", document, "--dry-run")["outputs"]) == 3
    assert old.read_bytes() == original


def test_selected_config_does_not_inherit_legacy(monkeypatch: pytest.MonkeyPatch) -> None:
    previous = Path("old.toml")
    previous.write_text("[split]\nevery = 4\n", encoding="utf-8")
    monkeypatch.setenv("PDFX_LOCAL_CONFIG", str(previous))
    monkeypatch.setenv("PDFNIX_CONFIG", "chosen.toml")
    assert invoke("config", "init")["settings"]["split"]["every"] == 1
    assert invoke("config", "path")["path"] == str(Path("chosen.toml").absolute())
    assert invoke("config", "path", "--config", "a.toml")["path"] == str(Path("a.toml").absolute())


def test_demo_end_to_end() -> None:
    sample = Path("pdfnix-demo.pdf")
    preview = invoke("demo", "--dry-run")
    assert not sample.exists()
    assert invoke("demo")["outputs"] == preview["outputs"] == [str(sample.absolute())]
    original = sample.read_bytes()
    assert "already exists" in invoke("demo", code=1)["error"]
    assert sample.read_bytes() == original
    assert invoke("check", sample)["valid"]
    assert invoke("info", sample)["pages"] == 4
    assert invoke("search", sample, "Invoice")["pages"] == [1, 3]
    assert len(invoke("extract-images", sample)["outputs"]) == 1
    invoke("extract", sample, "--contains", "Invoice", "-o", "invoices.pdf")
    with pikepdf.open("invoices.pdf") as doc:
        assert len(doc.pages) == 2 and not doc.check_pdf_syntax()
    assert invoke("compress", sample)["output_bytes"] <= len(original)
    assert invoke("compare", sample, "compressed.pdf", "--mode", "text")["equal"]
