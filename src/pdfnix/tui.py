"""Keyboard navigation, file selection and operation lifecycle for the terminal UI."""

import asyncio
import os
from collections.abc import Callable
from pathlib import Path

import typer
from prompt_toolkit.application import Application
from prompt_toolkit.clipboard import DummyClipboard
from prompt_toolkit.filters import Condition
from prompt_toolkit.history import DummyHistory
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.widgets import TextArea

from .bindings import LocalCommand
from .errors import PDFNixError
from .terminal import Terminal
from .tui_tools import Field, Form, result_lines, tools
from .tui_view import STYLE, render, wrap

_IMAGES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp", ".gif"}


class Browser:
    """The picker never changes the process working directory."""

    def __init__(self, folder: Path, field: Field | None, form: Form):
        self.field = field
        self.name = field.name if field else ""
        self.directories = self.name in {"out_dir", "output", "folder"}
        self.can_select_folder = self.directories or self.name in {"source", ""}
        self.multiple = self.name == "inputs"
        self.marked = form.inputs.copy() if self.multiple else []
        self.extensions = {".pdf"}
        if self.name == "image" or (self.multiple and form.name == "images-to-pdf"):
            self.extensions = _IMAGES
        if not field:
            self.extensions = self.extensions | _IMAGES
        self.open(folder)

    def open(self, folder: Path) -> None:
        items = []
        for path in folder.iterdir():
            if path.name.startswith("."):
                continue
            directory = path.is_dir()
            if directory or (not self.directories and path.suffix.lower() in self.extensions):
                items.append((not directory, path.name.casefold(), path))
        self.entries = [(path, not is_file) for is_file, _, path in sorted(items)]
        self.folder = folder

    def rows(self, query: str) -> list[tuple[str, Path | None]]:
        rows: list[tuple[str, Path | None]] = []
        if not query:
            if self.can_select_folder:
                rows.append(("Use this folder", None))
            if self.multiple:
                rows.append((f"Use selected files  ({len(self.marked)})", None))
            if self.folder != self.folder.parent:
                rows.append(("..  /  Parent folder", self.folder.parent))
        for path, directory in self.entries:
            if query.casefold() not in path.name.casefold():
                continue
            if directory:
                label = path.name + "/"
            elif self.multiple:
                order = self.marked.index(str(path)) + 1 if str(path) in self.marked else " "
                label = f"[{order}]  {path.name}"
            else:
                label = path.name
            rows.append((label, path))
        return rows


class Workspace:
    """One session, with at most one PDF operation running at any time."""

    def __init__(self, cli: typer.Typer, ui: Terminal, source: Path | None = None):
        self.tools = tools(cli)
        self.ui = ui
        self.source = source
        self.folder = (source if source.is_dir() else source.parent) if source else Path.cwd()
        self.form = Form(self.tools[0], source, ui.flags)
        self.page = "menu"
        self.index = 0
        self.menu_index = 0
        self.field_index = 0
        self.query = ""
        self.notice = ""
        self.browser: Browser | None = None
        self.editing: Field | None = None
        self.lines: list[str] = []
        self._wrapped: list[str] = []
        self._wrap_width = 0
        self.next_pdf: Path | None = None
        self.progress = (0, 0)
        self.rows_per_page = 10
        self.control = FormattedTextControl(lambda: render(self), focusable=True, show_cursor=False)
        self.editor = TextArea(
            multiline=False,
            wrap_lines=False,
            history=DummyHistory(),
            prompt="  › ",
            password=Condition(lambda: bool(self.editing and self.editing.secret)),
            style="class:editor",
        )
        layout = HSplit(
            [
                Window(self.control, wrap_lines=False, style="class:base"),
                ConditionalContainer(
                    self.editor, filter=Condition(lambda: self.editing is not None)
                ),
            ]
        )
        monochrome = (
            ui.flags.no_color
            or "NO_COLOR" in os.environ
            or not ui.settings.get("general", {}).get("color", True)
        )
        self.app: Application[None] = Application(
            layout=Layout(layout, focused_element=self.control),
            key_bindings=self._bindings(),
            clipboard=DummyClipboard(),
            full_screen=True,
            style=STYLE,
            color_depth=ColorDepth.DEPTH_1_BIT if monochrome else None,
            min_redraw_interval=0.025,
        )
        self.app.timeoutlen = 0.25
        self.app.ttimeoutlen = 0.1

    def matches(self) -> list[LocalCommand]:
        query = self.query.lower()
        if not query:
            return self.tools
        matches = [t for t in self.tools if query in f"{t.name} {t.rich_help_panel}".lower()]
        return sorted(matches, key=lambda t: (t.name != query, not str(t.name).startswith(query)))

    @property
    def field(self) -> Field | None:
        fields = self.form.visible()
        return fields[self.index] if self.index < len(fields) else None

    @property
    def actions(self) -> list[str]:
        if not self.form.writes:
            return ["Run"]
        if self.ui.flags.dry_run:
            return ["Preview"]
        return ["Review and run", "Preview"]

    def show(self, page: str, index: int = 0) -> None:
        self.page = page
        self.index = index
        self.query = self.notice = ""
        self._wrap_width = 0
        self._wrapped = []

    def menu(self) -> None:
        self.form = Form(self.tools[0], self.source, self.ui.flags)
        self.lines = []
        self.next_pdf = None
        self.show("menu", self.menu_index)

    def select_tool(self, tool: LocalCommand) -> None:
        self.menu_index = self.tools.index(tool)
        self.form = Form(tool, self.source, self.ui.flags)
        self.show("form")

    def browse(self, field: Field | None) -> None:
        folder = self.folder
        if field and self.form.values[field.name]:
            current = Path(self.form.values[field.name]).expanduser().absolute()
            candidate = current if current.is_dir() else current.parent
            if candidate.is_dir():
                folder = candidate
        self.browser = Browser(folder, field, self.form)
        self.field_index = self.index
        self.show("browse")

    def pick(self, mark: bool = False) -> None:
        browser = self.browser
        assert browser is not None
        rows = browser.rows(self.query)
        if not rows:
            return
        _, path = rows[self.index]
        if path and path.is_dir():
            if mark:
                return
            browser.open(path)
            self.show("browse")
            return
        field = browser.field
        if browser.multiple:
            if path and str(path) not in browser.marked:
                browser.marked.append(str(path))
            elif path and mark:
                browser.marked.remove(str(path))
            if mark:
                return
            self.form.inputs = browser.marked
        elif field is None:
            self.source = path or browser.folder
            self.menu_index = 0
        else:
            chosen = path or browser.folder
            if field.name == "output":
                filename = Path(self.form.values[field.name]).name
                if not filename:
                    self.folder = browser.folder
                    self.browser = None
                    self.show("form", self.field_index)
                    self.edit(field, str(chosen) + os.sep)
                    return
                chosen /= filename
            self.form.values[field.name] = str(chosen)
        self.folder = browser.folder
        self.browser = None
        if field:
            self.show("form", self.field_index)
        else:
            self.menu()

    def edit(self, field: Field, initial: str | None = None) -> None:
        self.editing = field
        self.editor.buffer.reset()
        value = self.form.values[field.name] if initial is None else initial
        self.editor.text = "" if field.secret else value
        self.editor.buffer.cursor_position = len(self.editor.text)
        self.app.layout.focus(self.editor)

    def finish_edit(self, save: bool) -> None:
        field = self.editing
        assert field is not None
        if save:
            value = self.editor.text
            if field.name == "inputs":
                if value:
                    self.form.inputs.append(value)
            else:
                self.form.values[field.name] = value
        self.editor.buffer.reset()
        self.editing = None
        self.app.layout.focus(self.control)

    def move(self, offset: int) -> None:
        if self.page == "menu":
            count = len(self.matches())
        elif self.page == "form":
            count = len(self.form.visible()) + len(self.actions)
        elif self.page == "browse" and self.browser:
            count = len(self.browser.rows(self.query))
        else:
            count = len(self.report_rows()) - self.rows_per_page + 1
        self.index = max(0, min(count - 1, self.index + offset))

    def report_rows(self) -> list[str]:
        width = max(10, self.app.output.get_size().columns - 6)
        if self._wrap_width != width:
            self._wrapped = [row for line in self.lines for row in wrap(line, width)]
            self._wrap_width = width
        return self._wrapped

    def back(self) -> None:
        if self.editing:
            self.finish_edit(False)
        elif self.query:
            self.query = ""
            self.index = 0
        elif self.page == "menu":
            self.app.exit()
        elif self.page == "browse":
            page = "form" if self.browser and self.browser.field else "menu"
            self.browser = None
            self.show(page, self.field_index)
        elif self.page == "form":
            self.menu()
        else:
            self.show("form", self.field_index)

    def _progress(self, completed: int, total: int) -> None:
        self.progress = (completed, total)
        self.app.invalidate()

    def submit(self, preview: bool = False) -> None:
        confirmed = self.page == "review"
        if not confirmed:
            self.field_index = self.index
        self.next_pdf = None
        self.progress = (0, 0)
        self.show("busy")
        self.app.create_background_task(self._run(preview, confirmed))

    async def _run(self, preview: bool, confirmed: bool) -> None:
        writing = self.form.writes
        review = writing and not confirmed and not preview and not self.ui.flags.dry_run
        progress = self.ui.settings.get("general", {}).get("progress", True)
        try:
            result = await asyncio.to_thread(
                self.form.execute,
                preview or review,
                self._progress if progress and not self.ui.flags.no_progress else None,
            )
            self.lines = list(result_lines(result, self.form.values.get("fmt")))
            if not result["ok"]:
                self.show("error")
            elif review:
                details = [
                    f"{f.label}   {self.form.display(f)}"
                    for f in self.form.visible()
                    if not f.secret and self.form.display(f) and not f.destination
                ]
                self.lines = [*details, "", *self.lines]
                self.show("review")
            else:
                if not result["dry_run"]:
                    for field in self.form.fields:
                        if field.secret:
                            self.form.values[field.name] = ""
                    paths = result.get("outputs", [])
                    if len(paths) == 1 and Path(paths[0]).suffix.lower() == ".pdf":
                        self.next_pdf = Path(paths[0])
                self.show("preview" if result["dry_run"] else "result")
        except Exception as exc:
            self.lines = [str(exc) or "The operation could not be completed."]
            self.show("error")
        self.app.invalidate()

    def form_key(self, key: str) -> None:
        if key in {"c-r", "c-p"}:
            self.submit(preview=key == "c-p")
            return
        field = self.field
        if not field:
            if key == "enter":
                selected = self.actions[self.index - len(self.form.visible())]
                self.submit(preview=selected == "Preview")
            return
        values = self.form.values
        if key == "c-l":
            if field.name == "inputs":
                self.form.inputs.clear()
            values[field.name] = field.default
        elif field.choices and key in {"left", "right", "enter", " "}:
            index = field.choices.index(values[field.name]) + (-1 if key == "left" else 1)
            values[field.name] = field.choices[index % len(field.choices)]
        elif field.path and (key == "c-o" or (key == "enter" and not field.destination)):
            self.browse(field)
        elif key in {"enter", "c-e"} and not field.choices:
            self.edit(field)

    def key(self, key: str) -> None:
        if self.page == "busy":
            return
        size = self.app.output.get_size()
        if (size.columns < 46 or size.rows < 12) and key not in {"c-c", "escape"}:
            return
        self.notice = ""
        if key == "escape":
            self.back()
        elif self.editing:
            if key in {"enter", "c-r", "c-p"}:
                self.finish_edit(True)
                if key != "enter":
                    self.form_key(key)
            elif key == "c-c":
                self.finish_edit(False)
        elif key in {"c-c", "c-d"} or (
            key.lower() == "q" and not self.query and self.page != "browse"
        ):
            self.app.exit()
        elif key in {"up", "s-tab", "down", "tab"}:
            self.move(-1 if key in {"up", "s-tab"} else 1)
        elif key in {"pageup", "pagedown", "home", "end"}:
            distance = self.rows_per_page if key.startswith("page") else 10**9
            self.move(-distance if key in {"home", "pageup"} else distance)
        elif self.page == "form":
            self.form_key(key)
        elif self.page in {"menu", "browse"}:
            if self.page == "menu" and key == "c-o":
                self.browse(None)
            elif self.page == "menu" and key == "enter":
                matches = self.matches()
                if matches:
                    self.select_tool(matches[self.index])
            elif self.page == "browse" and (
                key == "enter" or (key == " " and self.browser and self.browser.multiple)
            ):
                self.pick(mark=key == " ")
            elif key == "backspace":
                self.query = self.query[:-1]
                self.index = 0
            elif len(key) == 1 and key.isprintable():
                self.query += key
                self.index = 0
        elif self.page == "review":
            if key == "enter":
                self.submit()
        elif key == "enter":
            self.back()
        elif key.lower() == "m":
            self.menu()
        elif key.lower() == "o" and self.next_pdf:
            self.source = self.next_pdf
            self.folder = self.source.parent
            self.menu()

    def _bindings(self) -> KeyBindings:
        keys = KeyBindings()
        browsing = Condition(lambda: not self.editing)

        def handle(key: str) -> Callable[[KeyPressEvent], None]:
            def press(event: KeyPressEvent) -> None:
                try:
                    self.key(event.data if key == "text" else key)
                except (OSError, ValueError, PDFNixError) as exc:
                    self.notice = str(exc)

            return press

        for key in ("enter", "escape", "c-c", "c-r", "c-p"):
            keys.add(key)(handle(key))
        for key in (
            "up",
            "down",
            "left",
            "right",
            "tab",
            "s-tab",
            "pageup",
            "pagedown",
            "home",
            "end",
            "backspace",
            "c-d",
            "c-e",
            "c-l",
            "c-o",
        ):
            keys.add(key, filter=browsing)(handle(key))
        keys.add(Keys.Any, filter=browsing)(handle("text"))
        return keys


def launch(app: typer.Typer, ui: Terminal, path: Path | None) -> None:
    session = Workspace(app, ui, path)
    session.app.run()
