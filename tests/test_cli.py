from pathlib import Path

import pikepdf
import pytest
from PIL import Image
from typer.testing import CliRunner

from pdfnix.cli import app


def run(*args: str | Path, stdin: str | None = None) -> str:
    result = CliRunner().invoke(app, list(map(str, args)), input=stdin)
    assert result.exit_code == 0, (result.output, result.exception)
    return result.output


def widths(path: str) -> list[int]:
    with pikepdf.Pdf.open(path) as pdf:
        assert not pdf.check_pdf_syntax()
        return [int(page.mediabox[2]) for page in pdf.pages]


def test_help() -> None:
    output = run("--help")
    for command in (
        "info",
        "to-images",
        "images-to-pdf",
        "merge",
        "remove",
        "extract",
        "split",
        "rotate",
        "reorder",
        "optimize",
        "decrypt",
        "encrypt",
    ):
        assert command in output


def test_info(document: Path) -> None:
    output = run("info", document)
    assert "Example" in output
    assert "Pages" in output and "PDF version" in output


@pytest.mark.parametrize("command", ["extract", "reorder"])
def test_page_order_and_duplicates(document: Path, command: str) -> None:
    run(command, document, "--pages", "4-2,1,2", "-o", "résultats/file.pdf")
    assert widths("résultats/file.pdf") == [288, 216, 144, 72, 144]


def test_merge_in_input_order(document: Path) -> None:
    run("extract", document, "--pages", "5")
    run("merge", "extracted.pdf", document)
    assert widths("merged.pdf") == [360, 72, 144, 216, 288, 360]


def test_remove(document: Path) -> None:
    original = document.read_bytes()
    run("remove", document, "--pages", "1,3-4,3")
    assert widths("output.pdf") == [144, 360]
    assert document.read_bytes() == original


def test_split(document: Path) -> None:
    run("split", document, "--every", "2")
    assert widths("split/pages-001-002.pdf") == [72, 144]
    assert widths("split/pages-003-004.pdf") == [216, 288]
    assert widths("split/pages-005-005.pdf") == [360]
    run("split", document, "-o", "single")
    assert widths("single/page-002.pdf") == [144]


def test_rotate_once_and_wrap(document: Path) -> None:
    run("rotate", document, "--pages", "2,2,3")
    with pikepdf.Pdf.open("rotated.pdf") as pdf:
        assert [p.get("/Rotate", 0) for p in pdf.pages] == [0, 0, 90, 0, 0]


def test_optimize(document: Path) -> None:
    run("optimize", document, "--linearize")
    with pikepdf.Pdf.open("optimized.pdf") as pdf:
        assert len(pdf.pages) == 5
        assert pdf.is_linearized


def test_password_round_trip(document: Path) -> None:
    run("encrypt", document, "--owner-password", "owner", stdin="example\n")
    with pytest.raises(pikepdf.PasswordError):
        pikepdf.Pdf.open("encrypted.pdf")
    assert "yes" in run("info", "encrypted.pdf", "-p", "example")
    run("decrypt", "encrypted.pdf", "-p", "owner")
    assert widths("decrypted.pdf") == widths(str(document))


def test_render_and_reassemble(document: Path) -> None:
    run("to-images", document, "--pages", "3,1,3", "--dpi", "72")
    assert sorted(p.name for p in Path("pages").iterdir()) == ["page-001.png", "page-003.png"]
    with Image.open("pages/page-003.png") as image:
        assert image.size == (216, 144)
        pixel = image.getpixel((10, 125))
        assert isinstance(pixel, tuple) and pixel[:3] == (0, 0, 255)
    run("to-images", document, "--pages", "2", "--format", "jpeg", "--dpi", "144")
    with Image.open("pages/page-002.jpg") as image:
        assert image.size == (288, 288)
    Image.new("RGBA", (36, 36), (255, 0, 0, 0)).save("alpha.png")
    run("images-to-pdf", "alpha.png", "pages/page-002.jpg", "pages/page-003.png", "--dpi", "72")
    assert widths("images.pdf") == [36, 288, 216]
    run("to-images", "images.pdf", "--pages", "1", "--dpi", "72", "-o", "check")
    with Image.open("check/page-001.png") as image:
        pixel = image.getpixel((10, 10))
        assert isinstance(pixel, tuple) and pixel[:3] == (255, 255, 255)


def test_long_path_is_one_line(document: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "40")
    output = Path("file [with brackets] and a longer name than the terminal width.pdf")
    result = run("rotate", document, "-o", output)
    assert result.splitlines() == [f"Created: {output.absolute()}"]
