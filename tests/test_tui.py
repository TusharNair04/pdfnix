"""Drive the same keyboard bindings and Typer callbacks used in a real terminal."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path

import pikepdf
import pytest
from PIL import Image
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.styles import default_ui_style, merge_styles
from typer.testing import CliRunner

from pdfnix import MOTTO
from pdfnix.cli import app
from pdfnix.errors import PDFNixError
from pdfnix.terminal import Flags, Terminal
from pdfnix.tui import Workspace
from pdfnix.tui_tools import Form, result_lines, tools
from pdfnix.tui_view import STYLE, render


def test_tui_requires_a_terminal() -> None:
    runner = CliRunner()
    help_text = runner.invoke(app, ["tui", "--help"])
    assert help_text.exit_code == 0 and "interactive" in help_text.stdout
    result = runner.invoke(app, ["tui"])
    assert result.exit_code == 1 and "interactive terminal" in result.stderr
    result = runner.invoke(app, ["tui", "--json"])
    assert not result.stdout and not json.loads(result.stderr)["ok"]


def test_all_tools_have_working_forms(invoices: Path, document: Path) -> None:
    with Image.new("RGB", (50, 50), (23, 67, 45)) as image:
        image.save("one page.png")
    with pikepdf.open(invoices) as pdf:
        pdf.save("locked.pdf", encryption=pikepdf.Encryption(owner="test", user="test", R=6))
    settings = {
        "search": {"query": "Invoice"},
        "compare": {"second": str(document)},
        "insert": {"additional": str(document)},
        "replace": {"pages": "1", "replacement": str(document)},
        "extract": {"contains": "Invoice"},
        "crop": {"margin": "2mm"},
        "resize": {"size": "A4"},
        "remove": {"pages": "1"},
        "reorder": {"pages": "2,1"},
        "watermark": {"text": "Draft"},
        "encrypt": {"user_password": "test"},
        "decrypt": {"input_pdf": "locked.pdf", "password": "test"},
        "batch": {"folder": ".", "password": "test"},
    }
    available = tools(app)
    assert len(available) == 30
    for tool in available:
        form = Form(tool, invoices, Flags())
        form.values.update(settings.get(form.name, {}))
        if form.name == "merge":
            form.inputs.append(str(document))
        if form.name == "images-to-pdf":
            form.inputs.append("one page.png")
        before = set(Path.cwd().iterdir())
        report = form.execute(preview=form.writes)
        assert report["ok"], (form.name, report)
        assert list(result_lines(report)), form.name
        assert set(Path.cwd().iterdir()) == before


def make_form(name: str, source: Path, **values: str) -> Form:
    tool = next(t for t in tools(app) if t.name == name)
    form = Form(tool, source, Flags())
    form.values.update(values)
    return form


def test_form_preserves_path_choices_and_flag_defaults(invoices: Path) -> None:
    for command in ("merge", "images-to-pdf"):
        fields = {f.name: f for f in make_form(command, invoices).fields}
        assert fields["inputs"].path and fields["output"].path

    metadata = {f.name: f for f in make_form("metadata", invoices).fields}
    assert metadata["input_pdf"].path and metadata["output"].path
    assert not metadata["action"].path
    assert metadata["action"].choices == ("show", "set", "clear")
    assert metadata["action"].default == "show"

    resize = make_form("resize", invoices, size="A4")
    assert resize.values["fit"] == "On" and resize.values["landscape"] == "Off"
    resize.values["fit"] = "Off"
    assert "--stretch" in resize.arguments()


def test_form_protects_files_and_arguments(
    invoices: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    original = invoices.read_bytes()
    form = make_form("rotate", invoices, output=str(invoices), force="On")
    result = form.execute(False)
    assert not result["ok"] and "input" in result["error"]
    assert invoices.read_bytes() == original
    form.values["output"] = "output file.pdf"
    form.flags.dry_run = True
    assert form.execute(False)["dry_run"]
    assert not Path("output file.pdf").exists()
    form = make_form("search", invoices, query="--help")
    assert form.execute(False)["matches"] == []
    with pytest.raises(PDFNixError, match="required"):
        make_form("encrypt", invoices).execute(False)
    with pytest.raises(PDFNixError, match="dpi"):
        make_form("to-images", invoices, dpi="0").execute(True)
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""


def test_exclude_inapplicable_fields(invoices: Path) -> None:
    form = make_form("metadata", invoices, title="Example", action="set")
    assert form.writes and "--title=Example" in form.arguments()
    form.values["action"] = "show"
    assert not form.writes and "--title=Example" not in form.arguments()
    form = make_form("batch", invoices, operation="rotate", degrees="180", pages="even")
    assert "--degrees=180" in form.arguments()
    form.values["operation"] = "check"
    assert "--degrees=180" not in form.arguments() and "--pages=even" not in form.arguments()
    assert not form.writes
    form = make_form("to-text", invoices)
    assert not form.writes
    form.values["output"] = "first.txt"
    assert form.writes
    form = make_form("config", invoices, action="set", key="split.every", value="2")
    form.flags.config_file = Path("temporary.toml")
    assert form.writes and form.execute(True)["settings"]["split"]["every"] == 2
    assert not form.flags.config_file.exists()
    assert form.execute(False)["ok"] and form.flags.config_file.is_file()


class WideOutput(DummyOutput):
    def get_size(self) -> Size:
        return Size(rows=23, columns=112)


def screen(session: Workspace) -> str:
    return "".join(fragment[1] for fragment in render(session))


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


def test_keyboard_edit_preview_confirm_and_reuse(invoices: Path) -> None:
    async def drive() -> None:
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=WideOutput()):
            session = Workspace(app, Terminal("tui", Flags()), invoices.absolute())
            task = asyncio.create_task(session.app.run_async(set_exception_handler=False))
            await until(lambda: session.app.is_running)
            assert MOTTO in screen(session)
            pipe.send_text("rotate\r\x1b[B\r\x15even\r\x10")
            await until(lambda: session.page == "preview")
            assert "rotated.pdf" in screen(session) and not Path("rotated.pdf").exists()
            pipe.send_text("\r\x12")
            await until(lambda: session.page == "review")
            assert not Path("rotated.pdf").exists() and "even" in screen(session)
            pipe.send_text("\x1b")
            await until(lambda: session.page == "form")
            assert not Path("rotated.pdf").exists()
            pipe.send_text("\x12")
            await until(lambda: session.page == "review")
            pipe.send_text("\r")
            await until(lambda: session.page == "result")
            with pikepdf.open("rotated.pdf") as pdf:
                assert int(pdf.pages[1].get("/Rotate", 0)) % 360 == 0
            pipe.send_text("oinfo\r\x12")
            await until(lambda: session.form.name == "info" and session.page == "result")
            assert "rotated.pdf" in screen(session) and "Pages   3" in screen(session)
            pipe.send_text("q")
            await asyncio.wait_for(task, 3)

    asyncio.run(drive())


def test_keyboard_picker_password_and_recovery(invoices: Path, document: Path) -> None:
    async def drive() -> None:
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            session = Workspace(app, Terminal("tui", Flags()))
            task = asyncio.create_task(session.app.run_async(set_exception_handler=False))
            await until(lambda: session.app.is_running)
            pipe.send_text("merge\r\r")
            await until(lambda: session.page == "browse")
            # Mark two files in display order, then choose the selection at the top.
            pipe.send_text("\x1b[B\x1b[B \x1b[B \x1b[H\r")
            await until(lambda: session.page == "form")
            assert session.form.inputs == [str(invoices.absolute()), str(document.absolute())]
            pipe.send_text("\x1b")
            await until(lambda: session.page == "menu")
            pipe.send_text("\x0freceipts\rencrypt\r\x12")
            await until(lambda: session.page == "error")
            assert "New password" in screen(session)
            pipe.send_text("\r\x1b[B\rtestsecret")
            await until(lambda: session.editor.text == "testsecret")
            assert "testsecret" not in screen(session)
            pipe.send_text("\r\x12")
            await until(lambda: session.page == "review")
            assert "testsecret" not in screen(session)
            pipe.send_text("\r")
            await until(lambda: session.page == "result")
            assert session.form.values["user_password"] == ""
            with pikepdf.open("encrypted.pdf", password="testsecret") as pdf:
                assert pdf.is_encrypted
            pipe.send_text("q")
            await asyncio.wait_for(task, 3)

    asyncio.run(drive())


def test_selected_row_is_white_on_teal() -> None:
    style = merge_styles([default_ui_style(), STYLE])
    selected = style.get_attrs_for_style_str("class:selected")
    # A reversed row shows its text color as the background.
    assert selected.reverse and selected.bold
    assert (selected.color, selected.bgcolor) == ("205057", "ffffff")
