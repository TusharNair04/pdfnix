"""Responsive terminal layout. All document and file strings render as plain text."""

import textwrap
from pathlib import Path
from typing import TYPE_CHECKING

from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.styles import Style
from rich.cells import cell_len, chop_cells, set_cell_size

from . import MOTTO, __version__

if TYPE_CHECKING:
    from .tui import Workspace


STYLE = Style.from_dict(
    {
        "base": "bg:#101820 #e6edf2",
        "brand": "bg:#5ce2c4 #0a2124 bold",
        "bar": "bg:#203240 #c3d6e1",
        "heading": "#f0f7fa bold",
        "accent": "#66e2c6 bold",
        "muted": "#9eb3c3",
        "panel": "bg:#172631 #c4d6e0",
        "label": "bg:#172631 #68dec5 bold",
        # prompt_toolkit reverses "selected" by default, so this shows white on teal.
        # Reversing still marks the row when color is off.
        "selected": "bg:#ffffff #205057 bold",
        "key": "bg:#203240 #75e7cd bold",
        "warning": "#ffca70 bold",
        "error": "#ff9387 bold",
        "editor": "bg:#284454 #ffffff bold",
    }
)


def _clean(text: str) -> str:
    return "".join(c if c.isprintable() else " " for c in text)


def fit(text: str, width: int) -> str:
    text = _clean(text)
    if cell_len(text) > width:
        return set_cell_size(text, width - 1) + "…"
    return set_cell_size(text, width)


def wrap(text: str, width: int) -> list[str]:
    return [
        chunk for line in text.split("\n") for chunk in (chop_cells(_clean(line), width) or [""])
    ]


def _context(s: "Workspace") -> tuple[str, str, str]:
    if s.page == "menu":
        tools = s.matches()
        if not tools:
            return "Find a tool", "Try typing split, rotate or search.", ""
        tool = tools[s.index]
        tip = (
            "Type to filter by name or group."
            if s.source
            else "Type demo to create a sample PDF, or Ctrl+O to choose your own."
        )
        return str(tool.rich_help_panel), str(tool.help), tip
    if s.page == "browse" and s.browser:
        if s.browser.multiple:
            return (
                "Input order",
                "Space marks or unmarks a file. Enter accepts your selection.",
                ("  →  ".join(s.browser.marked) or "No files selected yet."),
            )
        return "Browse", "Enter opens a folder or selects a file.", "Type to filter this folder."
    field = s.field
    if field is None:
        return "Next step", "Review the operation or preview output paths without writing.", ""
    hint = field.help
    if field.secret:
        hint = (
            "Masked input. Leave blank for an unlocked document."
            if not field.required
            else ("Password required. Your entry stays hidden.")
        )
    extra = ""
    if field.choices:
        extra = "  /  ".join(value or "Default" for value in field.choices)
    elif not field.secret:
        extra = s.form.display(field)
    return field.label, hint, extra


def _list(s: "Workspace") -> list[tuple[str, str]]:
    if s.page == "menu":
        return [(str(t.name), str(t.rich_help_panel)) for t in s.matches()]
    if s.page == "browse":
        assert s.browser
        return [(label, "") for label, _ in s.browser.rows(s.query)]
    entries = []
    for field in s.form.visible():
        value = s.form.display(field)
        if field.choices:
            value = "‹ " + (value or "Default") + " ›"
        label = field.label + (" *" if field.required else "")
        entries.append((label, value or ("Required" if field.required else "—")))
    return entries + [(action, "↵") for action in s.actions]


def _keys(s: "Workspace", width: int) -> str:
    if s.editing:
        return "Enter Save   Esc Cancel   Ctrl+U Erase   Ctrl+A / E Start / end"
    if s.page == "menu":
        if width < 62:
            return "↑↓ Move  Enter Open  Ctrl+O Source  Q Quit"
        return "↑↓ Move   Enter Open   Ctrl+O Source   Type Filter   Q Quit"
    if s.page == "browse":
        if s.browser and s.browser.multiple:
            return "↑↓ Move  Space Mark  Enter Pick  Esc Back"
        return "↑↓ Move  Enter Pick  Esc Back  Type Filter"
    if s.page == "form":
        if width < 64:
            return "Enter Edit  ^R Run  ^P Preview  Esc Back"
        return "↑↓ Move   Enter Edit   Ctrl+R Run   Ctrl+P Preview   Esc Back"
    if s.page == "busy":
        return "Working locally. Please wait for the operation to finish."
    if s.page == "review":
        return "Enter Confirm write   Esc Cancel   ↑↓ Scroll"
    return "Enter Edit  M Menu  " + ("O Use output  " if s.next_pdf else "") + "Q Quit  ↑↓ Scroll"


def render(s: "Workspace") -> StyleAndTextTuples:
    size = s.app.output.get_size()
    width, height = size.columns, size.rows - int(s.editing is not None)
    if width < 46 or size.rows < 12:
        return [("class:warning", "Enlarge terminal to 46 × 12. Ctrl+C quits.")]
    output: StyleAndTextTuples = []

    def row(style: str, text: str, *, last: bool = False) -> None:
        output.append(("class:" + style, fit(text, width) + ("" if last else "\n")))

    brand = "  PDFNix  "
    status = "PREVIEW ONLY" if s.ui.flags.dry_run else "LOCAL"
    bar = f"  v{__version__}    /    {s.source.name if s.source else 'No source selected'}"
    output.extend(
        [
            ("class:brand", brand),
            ("class:bar", fit(bar, width - len(brand) - len(status) - 3) + f" {status}  \n"),
        ]
    )
    height -= 6
    s.rows_per_page = height
    if s.page in {"menu", "form", "browse"}:
        items = _list(s)
        title = {"menu": "Choose a tool", "form": s.form.name, "browse": "Browse"}[s.page]
        position = f"{s.index + 1 if items else 0} / {len(items)}"
        title_width = width - len(position) - 3
        if s.page == "menu" and cell_len(f"  {title}    ·    {MOTTO}") <= title_width:
            title = f"{title}    ·    {MOTTO}"
        row("heading", fit(f"  {title}", title_width) + position)
        heading, hint, extra = _context(s)
        if s.page == "form":
            if s.editing:
                subtitle = f"Editing {s.editing.label}   ·   Type on the last line"
            elif not s.field:
                subtitle = "Enter to continue"
            elif s.field and s.field.path:
                subtitle = "Ctrl+O Browse  Ctrl+E Type  Ctrl+L Reset"
            elif s.field and s.field.choices:
                subtitle = "← → Change choice   Ctrl+L Reset"
            else:
                subtitle = "Enter Edit value   Ctrl+L Reset   * Required"
        else:
            subtitle = "Filter   " + (s.query + "▏" if s.query else "Start typing…")
            if s.page == "browse" and s.browser:
                subtitle = f"{s.browser.folder}   /   {subtitle}" if not s.query else subtitle
        row("accent", "  " + subtitle)
        side_width = min(42, width // 3) if width >= 88 else 0
        left = width - side_width
        side: list[tuple[str, str]] = []
        if side_width:

            def panel(style: str, text: str) -> None:
                for line in textwrap.wrap(_clean(text), side_width - 5) or [""]:
                    side.append((style, "  " + line))

            panel("label", heading)
            panel("panel", "")
            panel("panel", hint)
            panel("panel", "")
            panel("panel", extra)
            if s.page in {"form", "menu"}:
                panel("panel", "")
                panel("label", "Working folder")
                panel("panel", str(Path.cwd()))
        start = min(max(0, s.index - height // 2), max(0, len(items) - height))
        for i in range(height):
            index = start + i
            active = index == s.index and bool(items)
            text = ""
            style = "base"
            if index < len(items):
                label, value = items[index]
                if s.page == "form" and cell_len(value) > left - 26:
                    value = "…" + value[-(left - 27) :]
                text = ("  › " if active else "    ") + (fit(label, 22) + value if value else label)
                if active:
                    style = "selected"
                elif s.page == "form" and index >= len(s.form.visible()):
                    style = "accent"
            elif not items and i == 0:
                text = "    No matches. Esc clears the filter."
            output.append(("class:" + style, fit(text, left)))
            if side_width:
                st, line = side[i] if i < len(side) else ("panel", "")
                output.append(("class:" + st, fit(line, side_width)))
            output.append(("", "\n"))
        if side_width:
            if s.page == "menu":
                hint = "Ctrl+O selects a starting PDF, image or folder for your tools."
                extra = "Use Page Up and Page Down to browse the full list."
            elif s.page == "form":
                hint = "* Required    ·    Ctrl+P checks your settings without writing."
            else:
                hint = "Esc clears your filter or returns to the previous screen."
                extra = "Use .. to go up one level."
        row("error" if s.notice else "muted", "  " + (s.notice or hint))
        row("muted", "  " + (str(s.form.tool.help) if s.page == "form" else extra))
    elif s.page == "busy":
        done, total = s.progress
        row("accent", f"  Running {s.form.name}…")
        remaining = height + 3
        if total:
            cells = width - 22
            filled = min(cells, cells * done // total)
            row("accent", "  " + "━" * filled + "·" * (cells - filled) + f"   {done} / {total}")
            remaining -= 1
        for _ in range(remaining):
            row("base", "")
    else:
        title = {
            "result": "Complete",
            "error": "Needs attention",
            "review": "Review changes",
            "preview": "Preview only",
        }[s.page]
        lines = s.report_rows()
        offset = min(s.index, max(0, len(lines) - height))
        row("error" if s.page == "error" else "accent", f"  {s.form.name}    /    {title}")
        row("muted", f"  Lines {offset + 1}–{min(offset + height, len(lines))} of {len(lines)}")
        for i in range(height):
            row("base", "  " + (lines[offset + i] if offset + i < len(lines) else ""))
        row("base", "")
        note = ""
        if s.page == "review":
            note = (
                "Existing outputs can be replaced."
                if s.form.values["force"] == "On"
                else ("No files written yet. Confirm to proceed.")
            )
        if s.page == "preview":
            note = "No files written."
        row("warning", "  " + note)
    row("key", "  " + _keys(s, width), last=True)
    return output
