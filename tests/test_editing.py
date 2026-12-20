import json
from pathlib import Path
from typing import Any

import pikepdf
import pytest
from PIL import Image
from typer.testing import CliRunner

from pdfnix.cli import app


def invoke(*args: str | Path, code: int = 0) -> dict[str, Any]:
    result = CliRunner().invoke(app, [*map(str, args), "--json"])
    assert result.exit_code == code, (result.output, result.exception)
    assert not (result.stdout if code else result.stderr)
    return json.loads(result.stderr if code else result.stdout)


def widths(path: str, password: str = "") -> list[int]:
    with pikepdf.Pdf.open(path, password=password) as pdf:
        assert not pdf.check_pdf_syntax()
        return [int(page.mediabox[2]) for page in pdf.pages]


@pytest.mark.parametrize(
    ("position", "order"),
    [
        (["--after", "0"], [300, 220, 72, 144, 216, 288, 360]),
        (["--before", "3"], [72, 144, 300, 220, 216, 288, 360]),
        (["--after", "2"], [72, 144, 300, 220, 216, 288, 360]),
        ([], [72, 144, 216, 288, 360, 300, 220]),
    ],
)
def test_insert(document: Path, invoices: Path, position: list[str], order: list[int]) -> None:
    invoke("insert", document, invoices, *position, "--pages", "last,first")
    assert widths("inserted.pdf") == order
    assert invoke("info", "inserted.pdf")["metadata"]["dc:title"] == "Example"


def test_old_pdf_version_is_upgraded_for_new_content(invoices: Path) -> None:
    with pikepdf.Pdf.open(invoices) as pdf:
        pdf.save("old.pdf", force_version="1.3")
        pdf.save("new.pdf", force_version="1.7")
    invoke("watermark", "old.pdf", "--text", "DRAFT")
    invoke("insert", "old.pdf", "new.pdf")
    with pikepdf.Pdf.open("watermarked.pdf") as marked:
        assert marked.pdf_version >= "1.4"
    with pikepdf.Pdf.open("inserted.pdf") as combined:
        assert combined.pdf_version >= "1.7"


def test_replace_range_and_entire_document(document: Path, invoices: Path) -> None:
    invoke("replace", document, "--pages", "4-2", "--with", invoices, "--source-pages", "1,3")
    assert widths("replaced.pdf") == [72, 220, 300, 360]
    invoke("replace", document, "--pages", "all", "--with", invoices, "--force")
    assert widths("replaced.pdf") == [220, 260, 300]


def test_reverse_retains_links_and_metadata(document: Path) -> None:
    with pikepdf.Pdf.open(document) as doc:
        with doc.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("First", 0))
        doc.save("linked.pdf")
    invoke("reverse", "linked.pdf")
    assert widths("reversed.pdf") == [360, 288, 216, 144, 72]
    with pikepdf.Pdf.open("reversed.pdf") as doc:
        assert doc.Root.Outlines.First.Dest[0].objgen == doc.pages[4].obj.objgen
        assert doc.open_metadata()["dc:title"] == "Example"


def test_crop_units_and_rotation(invoices: Path) -> None:
    invoke("crop", invoices, "--margin", "10mm", "--pages", "1")
    with pikepdf.Pdf.open("cropped.pdf") as doc:
        assert float(doc.pages[0].cropbox[0]) == pytest.approx(72 / 2.54)
        assert list(doc.pages[1].cropbox) == [0, 0, 260, 300]
    invoke("crop", invoices, "--margin", "10,20,30,40", "--force")
    with pikepdf.Pdf.open("cropped.pdf") as doc:
        assert list(doc.pages[0].cropbox) == [40, 30, 200, 290]
        assert list(doc.pages[1].cropbox) == [30, 20, 250, 260]


def test_resize_preserves_text_and_visual_content(invoices: Path) -> None:
    invoke("resize", invoices, "--size", "400x400pt", "--fit")
    assert widths("resized.pdf") == [400, 400, 400]
    assert invoke("compare", invoices, "resized.pdf", "--mode", "text")["equal"]
    invoke("to-images", "resized.pdf", "--dpi", "72")
    with Image.open("pages/page-001.png") as img:
        assert img.size == (400, 400)
        assert img.getpixel((60, 360)) == (0, 0, 255)
        assert img.getpixel((30, 360)) == (255, 255, 255)
    with Image.open("pages/page-002.png") as img:
        assert img.getpixel((385, 360)) == (0, 0, 255)
    invoke("resize", invoices, "--size", "A4", "--landscape", "--pages", "even", "--force")
    with pikepdf.Pdf.open("resized.pdf") as doc:
        assert float(doc.pages[1].mediabox[2]) == pytest.approx(297 * 72 / 25.4)
        assert list(doc.pages[0].mediabox) == [0, 0, 220, 300]


def test_resize_clips_old_margins_and_scales_links(invoices: Path) -> None:
    with pikepdf.Pdf.open(invoices) as doc:
        page = doc.pages[0]
        page.obj.CropBox = pikepdf.Array([40, 0, 220, 300])
        page.obj.Annots = pikepdf.Array(
            [
                doc.make_indirect(
                    pikepdf.Dictionary(
                        Type=pikepdf.Name.Annot,
                        Subtype=pikepdf.Name.Link,
                        Rect=pikepdf.Array([40, 10, 80, 40]),
                    )
                )
            ]
        )
        doc.save("with-link.pdf")
    invoke("resize", "with-link.pdf", "--size", "400x300", "--pages", "1")
    with pikepdf.Pdf.open("resized.pdf") as doc:
        assert list(doc.pages[0].obj.Annots[0].Rect) == [110, 10, 150, 40]
    invoke("to-images", "resized.pdf", "--pages", "1", "--dpi", "72")
    with Image.open("pages/page-001.png") as img:
        assert img.getpixel((95, 290)) == (255, 255, 255)


@pytest.mark.parametrize(
    "args",
    [
        ["insert", "sample.pdf", "receipts.pdf", "--after", "6"],
        ["insert", "sample.pdf", "receipts.pdf", "--after", "1", "--before", "1"],
        ["replace", "sample.pdf", "--with", "receipts.pdf", "--pages", "1,3"],
        ["resize", "sample.pdf", "--size", "0x3"],
        ["resize", "sample.pdf", "--size", "bogus"],
        ["crop", "sample.pdf", "--margin", "100mm"],
        ["crop", "sample.pdf", "--margin", "-1"],
        ["watermark", "sample.pdf"],
        ["watermark", "sample.pdf", "--text", "hello", "--image", "other.png"],
        ["number", "sample.pdf", "--format", "{invalid}"],
        ["number", "sample.pdf", "--position", "unknown"],
    ],
)
def test_invalid_edits(document: Path, invoices: Path, args: list[str]) -> None:
    invoke(*args, code=1)
    assert set(Path(".").iterdir()) == {document, invoices}


def test_marking_preserves_original_text(invoices: Path) -> None:
    invoke("number", invoices, "--format", "Sheet {page} of {total}", "--pages", "even")
    invoke("watermark", "numbered.pdf", "--text", "DRAFT (A)", "--angle", "30", "--pages", "odd")
    data = invoke("to-text", "watermarked.pdf")
    for item, label in zip(data["pages"], ["Invoice A", "Receipt", "Invoice B"], strict=True):
        assert label in item["text"]
        assert ("DRAFT (A)" in item["text"]) == (item["page"] != 2)
        assert ("Sheet 2 of 3" in item["text"]) == (item["page"] == 2)
    assert invoke("check", "watermarked.pdf")["valid"]


def test_transparent_image_watermark_and_extraction(invoices: Path) -> None:
    image = Image.new("RGBA", (64, 32), (255, 0, 0, 255))
    image.putpixel((0, 0), (0, 0, 0, 0))
    image.save("logo.png")
    invoke("watermark", invoices, "--image", "logo.png", "--opacity", "0.5", "--pages", "1")
    changes = invoke("compare", invoices, "watermarked.pdf")
    assert changes["visual_changes"] == [1]
    assert changes["text_changes"] == []
    invoke("to-images", "watermarked.pdf", "--dpi", "72", "--pages", "1")
    with Image.open("pages/page-001.png") as rendered:
        rgb = rendered.getpixel((110, 150))
        assert isinstance(rgb, tuple) and rgb[0] == 255 and 120 <= rgb[1] <= 135
    result = invoke("extract-images", "watermarked.pdf")
    assert len(result["outputs"]) == 1
    with Image.open(result["outputs"][0]) as logo:
        assert logo.size == (64, 32)
        assert logo.convert("RGBA").getpixel((0, 0)) == (0, 0, 0, 0)


@pytest.mark.parametrize(
    "args",
    [
        ["insert", "sample.pdf", "receipts.pdf"],
        ["replace", "sample.pdf", "--with", "receipts.pdf", "--pages", "1"],
        ["crop", "sample.pdf", "--margin", "2pt"],
        ["resize", "sample.pdf", "--size", "Letter"],
        ["reverse", "sample.pdf"],
        ["watermark", "sample.pdf", "--text", "Test"],
        ["number", "sample.pdf"],
        ["metadata", "clear", "sample.pdf"],
        ["compress", "sample.pdf"],
        ["to-text", "sample.pdf"],
    ],
)
def test_edits_respect_preview_and_input_guards(
    document: Path, invoices: Path, args: list[str]
) -> None:
    original = {p: p.read_bytes() for p in (document, invoices)}
    result = invoke("--dry-run", *args, "-o", "preview/new.pdf")
    assert result["dry_run"] and not Path("preview").exists()
    invoke("--force", *args, "-o", document, code=1)
    if args[0] in ("insert", "replace"):
        invoke("--force", *args, "-o", invoices, code=1)
    assert all(p.read_bytes() == data for p, data in original.items())
