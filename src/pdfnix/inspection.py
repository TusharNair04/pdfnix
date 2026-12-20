"""Read text, compare rendered pages and inspect document structure offline."""

from collections.abc import Iterator
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

from .documents import open_pdf
from .errors import PDFNixError
from .files import DEFAULT_OPTIONS, Options, input_file, stage_outputs
from .pages import parse_pages


def pdf_files(source: Path, recursive: bool = False) -> list[Path]:
    root = source.expanduser()
    if not root.is_dir():
        return [input_file(source)]
    files = root.rglob("*") if recursive else root.iterdir()
    selected = sorted(p for p in files if p.is_file() and p.suffix.lower() == ".pdf")
    if not selected:
        raise PDFNixError(f"No PDF files in {root}.")
    return selected


def _text(page: pdfium.PdfPage) -> str:
    with closing(page.get_textpage()) as text:
        return text.get_text_bounded().replace("\r\n", "\n").replace("\r", "\n")


def read_pages(source: Path, pages: str, options: Options) -> Iterator[tuple[int, str]]:
    """Release each native page and text handle before yielding to the caller."""
    with closing(pdfium.PdfDocument(str(input_file(source)), password=options.password)) as doc:
        indices = parse_pages(pages, len(doc))
        for i, index in enumerate(indices, 1):
            with closing(doc[index]) as page:
                text = _text(page)
            options.advance(i, len(indices))
            yield index + 1, text


def to_text(
    source: Path, output: Path, *, pages: str = "all", options: Options = DEFAULT_OPTIONS
) -> None:
    path = input_file(source)
    with stage_outputs([output], inputs=[path], options=options) as targets:
        if not targets:
            with closing(pdfium.PdfDocument(str(path), password=options.password)) as doc:
                parse_pages(pages, len(doc))
            return
        with targets[0].open("w", encoding="utf-8", newline="\n") as stream:
            for i, (_, text) in enumerate(read_pages(path, pages, options)):
                if i:
                    stream.write("\n\f\n")
                stream.write(text)


def search(
    source: Path,
    query: str,
    *,
    pages: str = "all",
    ignore_case: bool = False,
    options: Options = DEFAULT_OPTIONS,
) -> list[dict[str, Any]]:
    if not query.strip():
        raise PDFNixError("Provide non-empty text to search for.")
    needle = query.casefold() if ignore_case else query
    matches = []
    for number, text in read_pages(source, pages, options):
        haystack = text.casefold() if ignore_case else text
        count = haystack.count(needle)
        if count:
            start = max(0, haystack.index(needle) - 48)
            excerpt = " ".join(text[start : start + len(query) + 96].split())
            matches.append({"page": number, "count": count, "excerpt": excerpt})
    return matches


def check(source: Path, *, options: Options = DEFAULT_OPTIONS) -> dict[str, Any]:
    with open_pdf(input_file(source), options.password) as doc:
        messages = [*doc.get_warnings(), *doc.check_pdf_syntax(), *doc.get_warnings()]
        if not len(doc.pages):
            messages.append("No pages in the PDF.")
        return {
            "file": str(source),
            "valid": not messages,
            "pages": len(doc.pages),
            "issues": list(dict.fromkeys(messages)),
        }


def _appearance(page: pdfium.PdfPage, dpi: int) -> bytes:
    scale = dpi / 72
    if page.get_width() * page.get_height() * scale * scale > 80_000_000:
        raise PDFNixError("Comparison would render more than 80 megapixels. Reduce --dpi.")
    with closing(page.render(scale=scale)) as bitmap, closing(bitmap.to_pil()) as image:  # pyright: ignore[reportArgumentType]
        digest = sha256(str(image.size).encode())
        digest.update(image.tobytes())
        return digest.digest()


def compare(
    first: Path,
    second: Path,
    *,
    mode: str = "both",
    dpi: int = 96,
    options: Options = DEFAULT_OPTIONS,
) -> dict[str, Any]:
    """Compare corresponding pages. Only two page handles are needed at once."""
    if mode not in ("both", "text", "visual"):
        raise PDFNixError("--mode must be text, visual or both.")
    with (
        closing(pdfium.PdfDocument(str(input_file(first)), password=options.password)) as left,
        closing(pdfium.PdfDocument(str(input_file(second)), password=options.password)) as right,
    ):
        total = min(len(left), len(right))
        text_changes, visual_changes = [], []
        for i in range(total):
            with closing(left[i]) as a, closing(right[i]) as b:
                if mode != "visual" and _text(a) != _text(b):
                    text_changes.append(i + 1)
                if mode != "text" and _appearance(a, dpi) != _appearance(b, dpi):
                    visual_changes.append(i + 1)
            options.advance(i + 1, total)
        added = list(range(total + 1, len(right) + 1))
        removed = list(range(total + 1, len(left) + 1))
        return {
            "equal": not (text_changes or visual_changes or added or removed),
            "mode": mode,
            "text_changes": text_changes,
            "visual_changes": visual_changes,
            "added": added,
            "removed": removed,
        }
