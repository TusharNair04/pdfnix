"""Page splicing, paper geometry and coordinate-preserving transformations."""

import math
import re
from collections.abc import Callable, Sequence
from pathlib import Path

import pikepdf as pdf

from .cleanup import adopt_fields, delete_pages, isolate_fields
from .documents import copy_protection, open_pdf
from .errors import PDFNixError
from .files import DEFAULT_OPTIONS, Options, input_file, stage_pdf
from .pages import parse_pages


def splice(
    input_pdf: Path,
    other_pdf: Path,
    output: Path,
    *,
    after: int | None = None,
    before: int | None = None,
    replace: str | None = None,
    source_pages: str = "all",
    options: Options = DEFAULT_OPTIONS,
) -> None:
    base, other = input_file(input_pdf), input_file(other_pdf)
    if sum(value is not None for value in (before, after, replace)) > 1:
        raise PDFNixError("Choose only one insertion or replacement position.")
    with (
        open_pdf(base, options.password) as doc,
        open_pdf(other, options.password) as src,
        stage_pdf(output, [base, other], options) as target,
    ):
        total = len(doc.pages)
        selected = parse_pages(source_pages, len(src.pages))
        removed: list[int] = []
        if replace is not None:
            removed = sorted(parse_pages(replace, total, allow_duplicates=False))
            if removed[-1] - removed[0] + 1 != len(removed):
                raise PDFNixError("Replace one contiguous range of pages at a time.")
            offset = removed[0]
        elif before is not None:
            if not 1 <= before <= total:
                raise PDFNixError(f"--before must be between 1 and {total}.")
            offset = before - 1
        else:
            offset = total if after is None else after
            if not 0 <= offset <= total:
                raise PDFNixError(f"--after must be between 0 and {total}.")
        encryption = True if doc.is_encrypted else copy_protection(src.is_encrypted, options)
        if not target:
            return
        if removed:
            delete_pages(doc, removed)
        isolate_fields(src)
        for i, index in enumerate(selected):
            doc.pages.insert(offset + i, src.pages[index])
            options.advance(i + 1, len(selected))
        adopt_fields(doc, src, doc.pages[offset : offset + len(selected)])
        doc.remove_unreferenced_resources()
        doc.save(target, encryption=encryption, min_version=src.pdf_version)


def reverse(input_pdf: Path, output: Path, *, options: Options = DEFAULT_OPTIONS) -> None:
    source = input_file(input_pdf)
    with open_pdf(source, options.password) as doc, stage_pdf(output, [source], options) as target:
        if target:
            # PageList.reverse() copies the pages and leaves bookmarks pointing
            # to detached originals. Reattach the same objects in reverse order.
            original = list(doc.pages)
            del doc.pages[:]
            doc.pages.extend(original[::-1])
            doc.save(target, encryption=doc.is_encrypted)


def edit_pages(
    input_pdf: Path,
    output: Path,
    pages: str,
    options: Options,
    edit: Callable[[pdf.Pdf, pdf.Page, int], None],
    *,
    extra_inputs: Sequence[Path] = (),
    min_version: str = "",
) -> None:
    """Apply edits in memory, including geometry checks during a preview."""
    source = input_file(input_pdf)
    with (
        open_pdf(source, options.password) as doc,
        stage_pdf(output, [source, *extra_inputs], options) as target,
    ):
        indices = parse_pages(pages, len(doc.pages), allow_duplicates=False)
        for number, index in enumerate(indices, 1):
            edit(doc, doc.pages[index], index)
            options.advance(number, len(indices))
        if target:
            doc.save(target, encryption=doc.is_encrypted, min_version=min_version)


_UNITS = {"pt": 1.0, "in": 72.0, "mm": 72 / 25.4, "cm": 72 / 2.54}
_PAPER = {
    "a3": "297mmx420mm",
    "a4": "210mmx297mm",
    "a5": "148mmx210mm",
    "letter": "8.5inx11in",
    "legal": "8.5inx14in",
    "tabloid": "11inx17in",
}


def _points(length: str) -> float:
    match = re.fullmatch(r"(\d+(?:\.\d+)?|\.\d+)\s*(pt|mm|cm|in)?", length.strip().lower())
    if not match:
        raise PDFNixError(f"Invalid length '{length}'. Use pt, mm, cm or in.")
    result = float(match[1]) * _UNITS[match[2] or "pt"]
    if not math.isfinite(result):
        raise PDFNixError("Length must be finite.")
    return result


def crop(
    input_pdf: Path,
    output: Path,
    margin: str,
    *,
    pages: str = "all",
    options: Options = DEFAULT_OPTIONS,
) -> None:
    margins = [_points(item) for item in margin.split(",")]
    if len(margins) == 1:
        margins *= 4
    if len(margins) != 4:
        raise PDFNixError("Use one margin or four in top,right,bottom,left order.")

    def apply(doc: pdf.Pdf, page: pdf.Page, index: int) -> None:
        # Margins follow the visible page, including its clockwise rotation.
        turns = int(page.get("/Rotate", 0)) // 90 % 4
        unit = float(page.get("/UserUnit", 1))
        top, right, bottom, left = [m / unit for m in margins[turns:] + margins[:turns]]
        x, y, r, t = map(float, page.cropbox)
        if x + left >= r - right or y + bottom >= t - top:
            raise PDFNixError(f"Margins would remove all of page {index + 1}.")
        page.obj.CropBox = pdf.Array([x + left, y + bottom, r - right, t - top])

    edit_pages(input_pdf, output, pages, options, apply)


def _paper_size(size: str) -> tuple[float, float]:
    size = size.strip().lower().replace("×", "x")
    width, sep, height = _PAPER.get(size, size).partition("x")
    if not sep:
        raise PDFNixError("Use A3, A4, A5, Letter, Legal, Tabloid or WIDTHxHEIGHT (e.g. 8inx10in).")
    # A trailing unit applies to both dimensions in e.g. 210x297mm.
    unit = re.search(r"(pt|mm|cm|in)$", height)
    if unit and not width.strip().endswith(tuple(_UNITS)):
        width = width.strip() + unit[0]
    w, h = _points(width), _points(height)
    if not (3 <= w <= 14400 and 3 <= h <= 14400):
        raise PDFNixError("Paper dimensions must be between 3 and 14400 points.")
    return w, h


def resize(
    input_pdf: Path,
    output: Path,
    size: str,
    *,
    pages: str = "all",
    fit: bool = True,
    landscape: bool = False,
    options: Options = DEFAULT_OPTIONS,
) -> None:
    width, height = _paper_size(size)
    if landscape:
        width, height = max(width, height), min(width, height)

    def apply(doc: pdf.Pdf, page: pdf.Page, index: int) -> None:
        page.flatten_rotation()
        x, y, r, t = map(float, page.cropbox)
        w, h = r - x, t - y
        if min(w, h) <= 0:
            raise PDFNixError(f"Invalid page dimensions on page {index + 1}.")
        sx, sy = width / w, height / h
        if fit:
            sx = sy = min(sx, sy)
        dx, dy = (width - w * sx) / 2 - x * sx, (height - h * sy) / 2 - y * sy
        # Clip the old crop box before fitting to prevent revealing hidden margins.
        prefix = (
            f"q {sx:.10f} 0 0 {sy:.10f} {dx:.8f} {dy:.8f} cm\n"
            f"{x:.8f} {y:.8f} {w:.8f} {h:.8f} re W n\n"
        )
        page.contents_add(prefix.encode("ascii"), prepend=True)
        page.contents_add(b"\nQ\n")
        for annotation in page.get("/Annots", []):
            for key in ("/Rect", "/QuadPoints", "/Vertices", "/L", "/CL"):
                if key in annotation:
                    annotation[key] = pdf.Array(
                        [
                            float(v) * sy + dy if i % 2 else float(v) * sx + dx
                            for i, v in enumerate(annotation[key])
                        ]
                    )
        for key in ("/TrimBox", "/BleedBox", "/ArtBox", "/UserUnit"):
            if key in page.obj:
                del page.obj[key]
        page.obj.MediaBox = pdf.Array([0, 0, width, height])
        page.obj.CropBox = pdf.Array([0, 0, width, height])

    edit_pages(input_pdf, output, pages, options, apply)
