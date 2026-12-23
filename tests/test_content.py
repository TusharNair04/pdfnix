import json
from pathlib import Path
from typing import Any

import pikepdf as pdf
import pytest
from PIL import Image
from typer.testing import CliRunner

from pdfnix.cli import app
from pdfnix.images import image_objects


def run(*args: str | Path, code: int = 0) -> Any:
    result = CliRunner().invoke(app, list(map(str, args)))
    assert result.exit_code == code, (result.exception, result.output)
    return result


def cli(*args: str | Path, code: int = 0) -> dict[str, Any]:
    result = run("--json", *args, code=code)
    assert not (result.stdout if code == 1 else result.stderr)
    return json.loads(result.stderr if code == 1 else result.stdout)


@pytest.fixture
def photo(invoices: Path) -> Path:
    """An uncompressed RGB image and visible text on the same PDF page."""
    with pdf.open(invoices) as doc:
        page = doc.pages[0]
        with Image.effect_noise((720, 720), 60).convert("RGB") as image:
            photo = doc.make_stream(
                image.tobytes(),
                Type=pdf.Name.XObject,
                Subtype=pdf.Name.Image,
                Width=720,
                Height=720,
                BitsPerComponent=8,
                ColorSpace=pdf.Name.DeviceRGB,
            )
        page.resources.XObject = pdf.Dictionary(Photo=photo)
        page.contents_add(b"\nq 120 0 0 120 10 150 cm /Photo Do Q\n")
        doc.save("photo.pdf", compress_streams=False)
    return Path("photo.pdf")


def test_read_write_search_and_extract(invoices: Path) -> None:
    assert run("to-text", invoices, "--pages", "3,1").stdout == "Invoice B\n\f\nInvoice A\n"
    cli("to-text", invoices, "-o", "out/text.txt")
    assert Path("out/text.txt").read_text(encoding="utf-8").split("\n\f\n") == [
        "Invoice A",
        "Receipt",
        "Invoice B",
    ]
    assert cli("search", invoices, "invoice")["matches"] == []
    assert run("search", invoices, "invoice", "-i", "--format", "pages").stdout == "1,3\n"
    assert cli("search", invoices, "Invoice", "--pages", "3-1")["pages"] == [3, 1]
    cli("extract", invoices, "--contains", "invoice", "-i")
    assert [s["text"] for s in cli("to-text", "extracted.pdf")["pages"]] == [
        "Invoice A",
        "Invoice B",
    ]
    cli("extract", invoices, "--contains", "no match", "-o", "missing.pdf", code=1)
    assert not Path("missing.pdf").exists()


def test_directory_search(invoices: Path) -> None:
    path = Path("subfolder/archive.PDF")
    path.parent.mkdir()
    path.write_bytes(invoices.read_bytes())
    assert len(cli("search", ".", "Receipt")["matches"]) == 1
    assert len(cli("search", ".", "Receipt", "-r")["matches"]) == 2
    cli("search", ".", "Receipt", "--recursive", "--format", "pages", code=1)


def test_compare_and_check(invoices: Path) -> None:
    assert cli("compare", invoices, invoices)["equal"]
    cli("extract", invoices, "--pages", "1,3")
    result = cli("compare", invoices, "extracted.pdf")
    assert result["removed"] == [3] and result["added"] == []
    assert result["text_changes"] == result["visual_changes"] == [2]
    result = cli("compare", "extracted.pdf", invoices, "--mode", "text")
    assert result["visual_changes"] == [] and result["added"] == [3]
    assert cli("check", invoices)["issues"] == []
    Path("bad.pdf").write_bytes(b"corrupt")
    assert "error" in cli("check", "bad.pdf", code=1)


def test_metadata_info_xmp_and_clear(document: Path) -> None:
    original = document.read_bytes()
    cli(
        "metadata",
        "set",
        document,
        "--author",
        "Renée",
        "--keywords",
        "test",
        "--subject",
        "Résumé",
    )
    metadata = cli("metadata", "show", "metadata.pdf")["metadata"]
    assert metadata["Title"] == "Example" and metadata["Author"] == "Renée"
    with pdf.open("metadata.pdf") as doc:
        assert str(doc.docinfo.Author) == "Renée"
        assert doc.open_metadata()["dc:creator"] == ["Renée"]
        assert doc.open_metadata()["dc:description"] == "Résumé"
    cli("metadata", "clear", "metadata.pdf")
    assert not cli("metadata", "show", "cleared.pdf")["metadata"]
    with pdf.open("cleared.pdf") as doc:
        assert "/Info" not in doc.trailer and "/Metadata" not in doc.Root
        assert len(doc.pages) == 5
    assert document.read_bytes() == original
    cli("metadata", "set", document, code=1)
    cli("metadata", "clear", document, "--title", "unrelated", code=1)


def test_extract_native_image_and_dry_run(photo: Path) -> None:
    preview = cli("extract-images", photo, "--dry-run")
    assert not Path("embedded-images").exists()
    outputs = cli("extract-images", photo)["outputs"]
    assert preview["outputs"] == outputs
    with Image.open(outputs[0]) as image:
        assert image.size == (720, 720)
    assert not cli("extract-images", photo, "--pages", "2")["outputs"]
    cli("extract-images", photo, code=1)


@pytest.mark.parametrize("suffix", ["jpg", "png"])
@pytest.mark.parametrize("orientation", [1, 3, 6, 8])
def test_images_to_pdf_applies_exif_orientation(suffix: str, orientation: int) -> None:
    """Phones store sensor-order pixels and an EXIF tag saying how to turn them upright."""
    upright = Image.new("RGB", (40, 80), "white")
    upright.paste("red", (0, 0, 40, 20))
    turn = {
        1: None,
        3: Image.Transpose.ROTATE_180,
        6: Image.Transpose.ROTATE_90,
        8: Image.Transpose.ROTATE_270,
    }[orientation]
    exif = Image.Exif()
    exif[0x0112] = orientation
    stored = upright.transpose(turn) if turn is not None else upright
    stored.save(f"phone.{suffix}", exif=exif)

    cli("images-to-pdf", f"phone.{suffix}", "--dpi", "72")
    cli("to-images", "images.pdf", "--dpi", "72")
    with Image.open("pages/page-001.png") as page:
        assert page.size == (40, 80)
        top, bottom = page.getpixel((20, 5)), page.getpixel((20, 70))
        assert isinstance(top, tuple) and top[0] > 200 and max(top[1:]) < 60
        assert isinstance(bottom, tuple) and min(bottom) > 200


def test_images_to_pdf_keeps_lossless_pixels() -> None:
    noise = Image.effect_noise((64, 48), 60).convert("RGB")
    for name in ("scan.png", "scan.tiff", "photo.jpg"):
        noise.save(name)
    # Phones also save JPEGs in the multi-picture format.
    noise.save("burst.jpg", "MPO", save_all=True, append_images=[noise])
    cli("images-to-pdf", "scan.png", "scan.tiff", "photo.jpg", "burst.jpg", "--dpi", "72")
    with pdf.open("images.pdf") as doc:
        streams = [image for page in doc.pages for image in image_objects(page)]
        assert [str(stream.Filter) for stream in streams] == [
            "/FlateDecode",
            "/FlateDecode",
            "/DCTDecode",
            "/DCTDecode",
        ]
        assert all(stream.read_bytes() == noise.tobytes() for stream in streams[:2])
        assert all(list(map(int, page.mediabox)) == [0, 0, 64, 48] for page in doc.pages)
        assert not doc.check_pdf_syntax()


def test_compress_preserves_structure_and_text(photo: Path) -> None:
    result = cli("compress", photo, "--dpi", "72", "--quality", "65", "--grayscale")
    assert result["original_bytes"] == photo.stat().st_size
    assert result["images_changed"] == 1 and result["output_bytes"] < result["original_bytes"]
    assert cli("compare", photo, "compressed.pdf", "--mode", "text")["equal"]
    with pdf.open("compressed.pdf") as doc:
        assert not doc.check_pdf_syntax()
        stream = doc.pages[0].resources.XObject.Photo
        assert stream.ColorSpace == pdf.Name.DeviceGray
        assert int(stream.Width) == 300 and stream.Filter == pdf.Name.DCTDecode
    assert cli("compare", photo, "compressed.pdf", "--mode", "visual")["visual_changes"] == [1]


def test_compression_targets_and_lossless(photo: Path) -> None:
    cli("compress", photo, "--preset", "lossless")
    assert cli("compare", photo, "compressed.pdf")["equal"]
    result = cli("compress", photo, "--target-size", "1B", "--force")
    assert not result["target_met"] and result["output_bytes"] > 1
    result = cli("compress", photo, "--target-size", "2MiB", "--force")
    assert result["target_met"] and result["target_bytes"] == 2097152
    assert result["images_changed"] == 0
    assert cli("compare", photo, "compressed.pdf")["equal"]
    for args in (
        ["--target-size", "3zz"],
        ["--preset", "bad"],
        ["--preset", "lossless", "--quality", "30"],
    ):
        cli("compress", photo, *args, "--dry-run", "--force", code=1)


def test_protected_operations(invoices: Path, document: Path) -> None:
    cli("encrypt", invoices, "-p", "example")
    assert cli("search", "encrypted.pdf", "Receipt", "-p", "example")["pages"] == [2]
    assert not cli("to-text", "encrypted.pdf", "-p", "wrong", code=1)["ok"]
    for args in [
        ("insert", document, "encrypted.pdf"),
        ("replace", "encrypted.pdf", "--pages", "2", "--with", document),
        ("reverse", "encrypted.pdf"),
        ("resize", "encrypted.pdf", "--size", "A4"),
        ("crop", "encrypted.pdf", "--margin", "2mm"),
        ("number", "encrypted.pdf"),
        ("watermark", "encrypted.pdf", "--text", "Test"),
        ("compress", "encrypted.pdf"),
        ("metadata", "set", "encrypted.pdf", "--author", "Example"),
    ]:
        path = cli(*args, "-p", "example")["outputs"][0]
        with pytest.raises(pdf.PasswordError):
            pdf.open(path)
        with pdf.open(path, password="example") as locked:
            assert locked.is_encrypted
            assert not locked.check_pdf_syntax()


def test_batch_read_and_write(document: Path, invoices: Path) -> None:
    assert len(cli("batch", "info", ".")["results"]) == 2
    assert all(r["valid"] for r in cli("batch", "check", ".")["results"])
    preview = cli("batch", "to-text", ".", "--dry-run")
    assert not Path("batch-to-text").exists()
    assert preview["outputs"] == cli("batch", "to-text", ".")["outputs"]
    assert "Invoice A" in Path("batch-to-text/receipts.txt").read_text(encoding="utf-8")
    for action in ("rotate", "compress", "optimize", "reverse"):
        data = cli("batch", action, ".", "-o", "out", "--force", "--recursive")
        assert len(data["outputs"]) == 2
    assert not cli("batch", "reverse", ".", "-o", "out", "--skip-existing")["outputs"]
    with pdf.open("out/receipts.pdf") as doc:
        assert int(doc.pages[0].mediabox[2]) == 300


def test_batch_failure_does_not_publish_partial_results(document: Path) -> None:
    other = Path("z-bad.pdf")
    other.write_bytes(b"broken")
    output = Path("batch")
    output.mkdir()
    existing = output / document
    existing.write_bytes(b"existing")
    result = cli("batch", "optimize", ".", "--force", "-o", output, code=1)
    assert "z-bad.pdf" in result["error"]
    assert existing.read_bytes() == b"existing"
    assert list(output.iterdir()) == [existing]


def test_batch_check_reports_all_inputs_after_failure(invoices: Path) -> None:
    Path("broken.pdf").write_bytes(b"bad")
    result = run("batch", "check", ".", "--json", code=1)
    assert not result.stderr
    report = json.loads(result.stdout)
    assert not report["ok"]
    broken, good = report["results"]
    assert not broken["valid"] and broken["issues"] and broken["pages"] is None
    assert good["valid"] and Path(good["file"]).name == invoices.name


def test_batch_protects_all_inputs_and_duplicate_names(invoices: Path) -> None:
    original = invoices.read_bytes()
    cli("batch", "reverse", ".", "--force", "-o", ".", code=1)
    assert invoices.read_bytes() == original
    child = Path("folder")
    child.mkdir()
    (child / invoices).write_bytes(original)
    result = cli("batch", "reverse", ".", "--recursive", "-o", "out", code=1)
    assert "Duplicate" in result["error"] and not Path("out").exists()
