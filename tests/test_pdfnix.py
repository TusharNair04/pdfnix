"""Public entry points, the practice document and configuration selection."""

import json
import os
import select
import subprocess
import sys
import sysconfig
from pathlib import Path
from time import monotonic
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
    assert "[COMMAND [ARGS]...]" in help_result.stdout
    assert "interactive menu" in help_result.stdout
    launches = []

    def launch(app: typer.Typer, ui: Terminal, path: Path | None) -> None:
        launches.append((ui.name, path))

    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(tui, "launch", launch)
    assert runner.invoke(cli.app, []).exit_code == 0
    assert runner.invoke(cli.app, ["tui", "."]).exit_code == 0
    assert runner.invoke(cli.app, ["--help"]).exit_code == 0
    assert launches == [("tui", None), ("tui", Path.cwd())]


@pytest.mark.skipif(sys.platform == "win32", reason="Requires a POSIX pseudo-terminal")
def test_installed_command_opens_menu(monkeypatch: pytest.MonkeyPatch) -> None:
    import termios

    command = Path(sysconfig.get_path("scripts")) / "pdfnix"
    if not command.is_file():
        pytest.skip("Install PDFNix in the test environment to exercise the console script")
    monkeypatch.setenv("TERM", "xterm-256color")
    master, slave = os.openpty()
    with (
        os.fdopen(master, "r+b", buffering=0) as console,
        os.fdopen(slave, "r+b", buffering=0) as tty,
    ):
        termios.tcsetwinsize(tty, (24, 80))
        with subprocess.Popen([command], stdin=tty, stdout=tty) as process:
            output = b""
            sent_quit = False
            deadline = monotonic() + 10
            try:
                # Keep draining the terminal through the final redraw on exit.
                while process.poll() is None:
                    assert monotonic() < deadline, output
                    if select.select([console], [], [], 0.1)[0]:
                        output += console.read(4096)
                        if not sent_quit and b"Choose a tool" in output:
                            console.write(b"q")
                            sent_quit = True
            finally:
                if process.poll() is None:
                    process.kill()
            assert sent_quit and process.returncode == 0, output


@pytest.mark.parametrize("custom_path", [False, True])
def test_config_initialization(
    document: Path, monkeypatch: pytest.MonkeyPatch, custom_path: bool
) -> None:
    path = Path.cwd() / "preferences/pdfnix/config.toml"
    if custom_path:
        path = Path.cwd() / "profiles/work.toml"
        monkeypatch.setenv("PDFNIX_CONFIG", str(path))

    assert invoke("config", "path")["path"] == str(path)
    assert invoke("doctor")["config"] == str(path)
    preview = invoke("config", "init", "--dry-run")
    assert preview["source"] == preview["path"] == str(path)
    assert preview["settings"]["split"]["every"] == 1
    assert not path.parent.exists()

    invoke("config", "init")
    assert path.is_file()
    invoke("config", "set", "split.every", "2")
    assert invoke("config", "list")["source"] == str(path)
    assert len(invoke("split", document, "--dry-run")["outputs"]) == 3


def test_explicit_config_is_isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    profile = Path("profile.toml").absolute()
    profile.write_text("[split]\nevery = 4\n", encoding="utf-8")
    monkeypatch.setenv("PDFNIX_CONFIG", str(profile))
    selected = Path("chosen.toml").absolute()
    result = invoke("config", "init", "--config", selected)
    assert result["settings"]["split"]["every"] == 1
    assert result["path"] == result["source"] == str(selected)
    assert invoke("doctor", "--config", selected)["config"] == str(selected)
    assert invoke("config", "list")["settings"]["split"]["every"] == 4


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
