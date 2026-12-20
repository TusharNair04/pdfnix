import json
from pathlib import Path
from typing import Any

import pikepdf
import pytest
from PIL import Image
from typer.testing import CliRunner

from pdfnix import __version__, diagnostics
from pdfnix.cli import app
from pdfnix.files import Options, stage_outputs


def invoke(*args: str | Path, code: int = 0) -> Any:
    result = CliRunner().invoke(app, list(map(str, args)))
    assert result.exit_code == code, (result.output, result.exception)
    return result


def success(*args: str | Path) -> dict[str, Any]:
    result = invoke(*args, "--json")
    assert result.stderr == ""
    data = json.loads(result.stdout)
    assert data["ok"]
    return data


def test_help_and_version() -> None:
    help_text = invoke("-h").stdout
    assert "Page operations" in help_text and "Conversion" in help_text
    assert "--pages" in invoke("extract", "-h").stdout
    assert __version__ in invoke("-V").stdout
    assert success("--version")["version"] == __version__


def test_info_structured_output(document: Path) -> None:
    result = success("info", document)
    assert result == json.loads(invoke("--json", "info", document).stdout)
    assert result["pages"] == 5
    assert result["encrypted"] is False
    assert result["size_bytes"] == document.stat().st_size
    assert result["metadata"]["dc:title"] == "Example"


@pytest.mark.parametrize(
    "args, code",
    [
        (["--json", "info"], 2),
        (["--json", "unknown"], 2),
        (["to-images", "x.pdf", "--dpi", "0", "--json"], 2),
        (["info", "x.pdf", "--json"], 1),
        (["--json", "--quiet", "--verbose", "info", "x.pdf"], 1),
    ],
)
def test_json_errors(args: list[str], code: int) -> None:
    result = invoke(*args, code=code)
    assert result.stdout == ""
    error = json.loads(result.stderr)
    assert error["ok"] is False and error["error"]


def test_verbose_quiet_and_debug(document: Path) -> None:
    result = invoke("-v", "rotate", document, "--no-color", "--no-progress")
    assert "Created:" in result.stdout and "Finished rotate" in result.stderr
    assert "\x1b" not in result.output
    assert not invoke("rotate", document, "-q", "--force").output
    assert "Traceback" in invoke("--debug", "info", "absent.pdf", code=1).stderr
    assert not invoke("info", "absent.pdf", "--quiet", code=1).stdout


def test_doctor(monkeypatch: pytest.MonkeyPatch) -> None:
    data = success("doctor")
    assert data["required"]["pikepdf"] and "tesseract" in data["optional"]
    original = diagnostics.import_module

    def missing(module: str) -> Any:
        if module == "pypdfium2":
            raise ImportError
        return original(module)

    monkeypatch.setattr(diagnostics, "import_module", missing)
    report = json.loads(invoke("doctor", "--json", code=1).stdout)
    assert not report["ok"] and report["required"]["pypdfium2"] is None


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish", "powershell", "pwsh"])
def test_completion_script(shell: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PDFNIX_SHELL", shell)
    script = invoke("--show-completion").stdout
    assert "_PDFNIX_COMPLETE" in script and "pdfnix" in script
    assert "Would install" in invoke("--dry-run", "--install-completion").stdout


@pytest.mark.parametrize(
    "args",
    [
        ("merge", "sample.pdf", "sample.pdf"),
        ("images-to-pdf", "image.png"),
        ("remove", "sample.pdf", "--pages", "even"),
        ("extract", "sample.pdf", "--pages", "last-1"),
        ("rotate", "sample.pdf"),
        ("reorder", "sample.pdf", "--pages", "odd"),
        ("optimize", "sample.pdf"),
        ("encrypt", "sample.pdf"),
        ("decrypt", "locked.pdf", "-p", "user"),
        ("split", "sample.pdf", "--every", "3"),
        ("to-images", "sample.pdf", "--pages", "1-5:2"),
    ],
)
def test_previews_do_not_write(document: Path, args: tuple[str, ...]) -> None:
    Image.new("RGB", (36, 36)).save("image.png")
    with pikepdf.Pdf.open(document) as pdf:
        pdf.save("locked.pdf", encryption=pikepdf.Encryption(owner="owner", user="user", R=6))
    original = {p: p.read_bytes() for p in Path.cwd().iterdir()}
    data = success("--dry-run", *args, "-o", "new/nested/result.pdf")
    assert data["dry_run"] and data["outputs"]
    assert {p: p.read_bytes() for p in Path.cwd().iterdir()} == original


def test_dry_run_checks_input_and_destination(document: Path) -> None:
    error = invoke("remove", document, "--pages", "all", "--dry-run", code=1)
    assert "every page" in error.stderr
    invoke("rotate", document, "--dry-run", "-o", document, code=1)
    target = Path("rotated.pdf")
    target.write_bytes(b"old")
    assert "Would replace" in invoke("rotate", document, "--dry-run", "--force").stdout
    assert target.read_bytes() == b"old"
    result = success("rotate", document, "--force")
    assert result["outputs"] == [str(target.absolute())]
    with pikepdf.Pdf.open(target) as pdf:
        assert len(pdf.pages) == 5


def test_force_protects_sources_and_aliases(document: Path) -> None:
    original = document.read_bytes()
    alias = Path("alias.pdf")
    alias.hardlink_to(document)
    for name in (document, alias):
        assert "input" in invoke("--force", "merge", document, document, "-o", name, code=1).stderr
    alias.rename("page-005.pdf")
    invoke("split", document, "--force", "-o", ".", code=1)
    assert not Path("page-001.pdf").exists()
    assert document.read_bytes() == original


def test_force_rolls_back_replacements_on_late_collision() -> None:
    paths = [Path("one.pdf"), Path("two.pdf"), Path("three.pdf")]
    paths[0].write_bytes(b"original")
    with pytest.raises(FileExistsError), stage_outputs(paths, options=Options(force=True)) as files:
        for path in files:
            path.write_bytes(b"new")
        paths[2].write_bytes(b"unrelated")
    assert paths[0].read_bytes() == b"original"
    assert not paths[1].exists()
    assert paths[2].read_bytes() == b"unrelated"


def test_force_rejects_non_files(document: Path) -> None:
    path = Path("directory")
    path.mkdir()
    invoke("--force", "rotate", document, "-o", path, code=1)
    assert path.is_dir()
    link = Path("symlink.pdf")
    try:
        link.symlink_to("directory/missing.pdf")
    except OSError:
        pytest.skip("Symlink creation unavailable")
    invoke("--force", "rotate", document, "-o", link, code=1)
    assert link.is_symlink() and not link.exists()


def test_progress_is_per_operation(document: Path) -> None:
    from pdfnix import documents

    updates = []
    opts = Options(progress=lambda current, total: updates.append((current, total)))
    documents.split(document, Path("pages"), 2, options=opts)
    assert updates == [(1, 3), (2, 3), (3, 3)]
    result = invoke("split", document, "-o", "batch")
    assert not result.stderr


def test_config_lifecycle_and_override(document: Path) -> None:
    config = Path(success("config", "path")["path"])
    assert not config.exists()
    assert success("config", "init")["settings"]["rendering"]["dpi"] == 200
    assert config.exists()
    invoke("config", "init", code=1)
    success("config", "set", "rendering.dpi", "72")
    success("config", "set", "rendering.format", "jpg")
    success("config", "set", "general.progress", "false")
    values = success("config", "list")["settings"]
    assert values["general"]["progress"] is False
    assert values["rendering"]["dpi"] == 72
    success("to-images", document, "--pages", "first")
    with Image.open("pages/page-001.jpg") as image:
        assert image.size == (72, 144)
    success("to-images", document, "--pages", "first", "-f", "png", "--dpi", "144")
    with Image.open("pages/page-001.png") as image:
        assert image.size == (144, 288)
    original = config.read_bytes()
    success("config", "reset", "--dry-run")
    assert config.read_bytes() == original
    success("config", "reset")
    assert success("config")["settings"]["rendering"]["format"] == "png"


def test_custom_config_and_env(document: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = Path("profile.toml")
    success("config", "init", "--config", path, "--dry-run")
    assert not path.exists()
    success("--config", path, "config", "set", "split.every", "3")
    monkeypatch.setenv("PDFNIX_CONFIG", str(path))
    assert len(success("split", document, "--dry-run")["outputs"]) == 2
    assert len(success("split", document, "--dry-run", "--every", "1")["outputs"]) == 5
    other = Path("other.toml")
    other.write_text("[split]\nevery = 2\n", encoding="utf-8")
    assert len(success("split", document, "--dry-run", "--config", other)["outputs"]) == 3
    invoke("split", document, "--config", "missing.toml", code=1)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("rendering.dpi", "0"),
        ("images.dpi", "true"),
        ("general.progress", "1"),
        ("rendering.jpeg_quality", "200"),
        ("rendering.format", "pdf"),
        ("general.password", "secret"),
        ("general.overwrite", "true"),
        ("unknown", "10"),
    ],
)
def test_invalid_config(key: str, value: str) -> None:
    invoke("config", "set", key, value, code=1)
    assert not Path(success("config", "path")["path"]).exists()


def test_malformed_config_preserved(document: Path) -> None:
    path = Path("invalid.toml")
    path.write_text("[broken", encoding="utf-8")
    failure = invoke("--config", path, "rotate", document, "--json", code=1)
    assert "TOML" in json.loads(failure.stderr)["error"]
    invoke("--config", path, "config", "set", "rendering.dpi", "100", code=1)
    assert path.read_text(encoding="utf-8") == "[broken"
    assert not Path("rotated.pdf").exists()


@pytest.mark.parametrize(
    "args",
    [
        ("merge", "sample.pdf", "locked.pdf"),
        ("remove", "locked.pdf", "--pages", "odd"),
        ("extract", "locked.pdf", "--pages", "first"),
        ("rotate", "locked.pdf"),
        ("reorder", "locked.pdf", "--pages", "last,first"),
        ("optimize", "locked.pdf", "--linearize"),
        ("split", "locked.pdf", "--every", "3"),
    ],
)
def test_encrypted_outputs(document: Path, args: tuple[str, ...]) -> None:
    success(
        "encrypt",
        document,
        "--password",
        "example",
        "--owner-password",
        "owner",
        "-o",
        "locked.pdf",
    )
    data = success(*args, "-p", "example")
    assert "example" not in json.dumps(data)
    for path in data["outputs"]:
        with pytest.raises(pikepdf.PasswordError):
            pikepdf.Pdf.open(path)
        with pikepdf.Pdf.open(path, password="example") as pdf:
            assert pdf.is_encrypted
            assert len(pdf.pages) >= 1


def test_change_password_and_render(document: Path) -> None:
    success("encrypt", document, "-p", "old-pass", "-o", "input.pdf")
    success("encrypt", "input.pdf", "--input-password", "old-pass", "-p", "new-pass")
    result = invoke("info", "encrypted.pdf", "-p", "old-pass", "--json", code=1)
    assert "old-pass" not in result.output
    assert success("info", "encrypted.pdf", "-p", "new-pass")["encrypted"] is True
    success("to-images", "encrypted.pdf", "--pages", "last", "-p", "new-pass", "--dpi", "72")
    with Image.open("pages/page-005.png") as image:
        assert image.size == (360, 144)


def test_json_avoids_password_prompt(document: Path) -> None:
    result = invoke("encrypt", document, "--json", code=1)
    assert not result.stdout
    assert "password" in json.loads(result.stderr)["error"]


def test_output_templates(document: Path) -> None:
    data = success(
        "split", document, "--every", "3", "--output-template", "{stem}-{start}-{end}.{ext}"
    )
    assert [Path(path).name for path in data["outputs"]] == [
        "sample-001-003.pdf",
        "sample-004-005.pdf",
    ]
    assert all(Path(path).is_file() for path in data["outputs"])
    data = success(
        "to-images", document, "--pages", "last,first", "--output-template", "{stem}_{page}.png"
    )
    assert [Path(path).name for path in data["outputs"]] == ["sample_005.png", "sample_001.png"]


@pytest.mark.parametrize(
    "template", ["../{page}.pdf", "same.pdf", "{unknown}.pdf", "{page}.jpg", "{.pdf"]
)
def test_bad_filenames_prevent_the_entire_batch(document: Path, template: str) -> None:
    invoke("split", document, "--output-template", template, code=1)
    assert list(Path(".").iterdir()) == [document]


def test_color_and_json_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert "\x1b" not in invoke("--no-color", "--help").stdout
    assert "\x1b" not in invoke("info", "--no-color", "-h").stdout
    for flag in ("-v", "--debug"):
        result = invoke("info", "missing.pdf", flag, "--json", code=1)
        assert not result.stdout
        assert json.loads(result.stderr)["ok"] is False


def test_progress_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from rich.console import Console

    from pdfnix.terminal import Flags, Terminal

    monkeypatch.setattr(Console, "is_terminal", property(lambda self: True))
    ui = Terminal("split", Flags())
    with ui.run():
        assert ui.options().progress is not None
    for flags in [
        Flags(quiet=True),
        Flags(no_progress=True),
        Flags(json_output=True),
        Flags(dry_run=True),
    ]:
        ui = Terminal("split", flags)
        with ui.run():
            assert ui.options().progress is None
    invoke("config", "set", "general.progress", "false")
    ui = Terminal("split", Flags())
    with ui.run():
        assert ui.options().progress is None


def test_private_input_password_prompt(document: Path) -> None:
    success("encrypt", document, "-p", "secret-for-test")
    result = CliRunner().invoke(
        app, ["rotate", "encrypted.pdf", "--ask-password"], input="secret-for-test\n"
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert "secret-for-test" not in result.output
    assert success("info", "rotated.pdf", "-p", "secret-for-test")["encrypted"]
    failure = invoke("--ask-password", "info", "encrypted.pdf", "--json", code=1)
    assert "interactive" in json.loads(failure.stderr)["error"]


def test_replacement_preserves_private_permissions(document: Path) -> None:
    import os
    import stat

    if os.name != "posix":
        pytest.skip("POSIX permission bits")
    path = Path("rotated.pdf")
    path.write_bytes(b"old")
    path.chmod(0o600)
    invoke("--force", "rotate", document)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_force_detects_a_changed_destination() -> None:
    from pdfnix.errors import PDFNixError

    path = Path("saved.pdf")
    path.write_bytes(b"existing")
    with (
        pytest.raises(PDFNixError, match="changed"),
        stage_outputs([path], options=Options(force=True)) as files,
    ):
        files[0].write_bytes(b"ours")
        other = Path("other.pdf")
        other.write_bytes(b"concurrent")
        other.replace(path)
    assert path.read_bytes() == b"concurrent"
