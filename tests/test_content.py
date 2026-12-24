import json
import struct
from collections.abc import Callable
from contextlib import closing
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any

import pikepdf as pdf
import pypdfium2 as pdfium
import pytest
from PIL import (
    ExifTags,
    Image,
    ImageChops,
    ImageCms,
    ImageDraw,
    ImageFilter,
    ImageOps,
    ImageStat,
    TiffImagePlugin,
)
from typer.testing import CliRunner

from pdfnix.cli import app
from pdfnix.files import Options
from pdfnix.images import image_objects, images_to_pdf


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


@pytest.mark.parametrize("suffix", ["jpg", "png", "tiff"])
@pytest.mark.parametrize("orientation", range(1, 9))
def test_images_to_pdf_applies_exif_orientation(suffix: str, orientation: int) -> None:
    """Phones store sensor-order pixels and an EXIF tag saying how to turn them upright."""
    upright = Image.new("RGB", (40, 80), "white")
    upright.paste("red", (0, 0, 20, 20))
    turn = {
        1: None,
        2: Image.Transpose.FLIP_LEFT_RIGHT,
        3: Image.Transpose.ROTATE_180,
        4: Image.Transpose.FLIP_TOP_BOTTOM,
        5: Image.Transpose.TRANSPOSE,
        6: Image.Transpose.ROTATE_90,
        7: Image.Transpose.TRANSVERSE,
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
        corner = page.getpixel((5, 5))
        assert isinstance(corner, tuple) and corner[0] > 200 and max(corner[1:]) < 60
        for position in ((35, 5), (5, 75), (35, 75)):
            blank = page.getpixel(position)
            assert isinstance(blank, tuple) and min(blank) > 200


@pytest.mark.parametrize("mode", ["RGB", "L"])
def test_images_to_pdf_copies_jpeg_data(mode: str) -> None:
    """Keep the quality of a photo, but not its private details or other versions."""
    noise = Image.effect_noise((64, 48), 60).convert(mode)
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "private camera"
    noise.save(
        "burst.jpg",
        "MPO",
        save_all=True,
        append_images=[noise.transpose(Image.Transpose.ROTATE_180)],
        quality=95,
        exif=exif,
        comment=b"private comment",
    )
    with Path("burst.jpg").open("ab") as file:
        file.write(b"private video")
    assert Path("burst.jpg").read_bytes().count(b"private") >= 3
    cli("images-to-pdf", "burst.jpg", "--dpi", "72")
    with pdf.open("images.pdf") as doc, Image.open("burst.jpg") as photo:
        assert len(doc.pages) == 1 and not doc.check_pdf_syntax()
        stream = next(image_objects(doc.pages[0]))
        assert stream.ColorSpace == (pdf.Name.DeviceRGB if mode == "RGB" else pdf.Name.DeviceGray)
        data = stream.read_raw_bytes()
        assert b"private" not in data
        with Image.open(BytesIO(data)) as copied:
            assert copied.mode == photo.mode == mode
            assert copied.tobytes() == photo.tobytes()


@pytest.mark.parametrize("kind", ["cmyk", "unmarked"])
def test_images_to_pdf_converts_unusual_jpegs(kind: str) -> None:
    """PDF readers can show these JPEGs in the wrong colors if they are copied."""
    red = Image.new("RGB", (40, 40), (200, 30, 30))
    if kind == "cmyk":
        red.convert("CMYK").save("red.jpg", quality=95)
    else:
        red.save("red.jpg", quality=95, keep_rgb=True)
        data = Path("red.jpg").read_bytes()
        marker = data.index(b"\xff\xee\x00\x0eAdobe")
        Path("red.jpg").write_bytes(data[:marker] + data[marker + 16 :])
    cli("images-to-pdf", "red.jpg", "--dpi", "72")
    cli("to-images", "images.pdf", "--dpi", "72")
    with Image.open("pages/page-001.png") as page:
        color = page.getpixel((20, 20))
        assert isinstance(color, tuple)
        assert all(abs(a - b) < 8 for a, b in zip(color, (200, 30, 30), strict=True))


def test_images_to_pdf_adds_every_tiff_page() -> None:
    noise = Image.effect_noise((64, 48), 60)
    pages = [noise.convert("1"), noise, noise.convert("RGB").rotate(180)]
    subfile, orientation = 254, 274
    frames = [
        (noise.resize((16, 12)), {subfile: 1}),  # A preview
        (pages[0], {subfile: 2}),
        (pages[0], {subfile: 4}),  # A mask
        (pages[1], {orientation: 6}),
        (pages[2], {orientation: 6}),
    ]
    scan = BytesIO()
    with TiffImagePlugin.AppendingTiffWriter(scan) as file:
        for image, tags in frames:
            image.save(file, "TIFF", tiffinfo=tags)
            file.newFrame()
    Path("scan.tiff").write_bytes(scan.getvalue())
    pages[1:] = [page.transpose(Image.Transpose.ROTATE_270) for page in pages[1:]]
    noise.convert("RGB").save("photo.png")
    pages.append(noise.convert("RGB"))
    progress = []
    images_to_pdf(
        [Path("scan.tiff"), Path("photo.png")],
        Path("images.pdf"),
        72,
        options=Options(progress=lambda *step: progress.append(step)),
    )
    assert progress == [(1, 4), (2, 4), (3, 4), (4, 4)]
    with pdf.open("images.pdf") as doc:
        assert not doc.check_pdf_syntax()
        streams = [image for page in doc.pages for image in image_objects(page)]
        assert [(int(s.Width), int(s.Height), int(s.BitsPerComponent)) for s in streams] == [
            (64, 48, 1),
            (48, 64, 8),
            (48, 64, 8),
            (64, 48, 8),
        ]
        assert [stream.read_bytes() for stream in streams] == [page.tobytes() for page in pages]


@pytest.mark.parametrize("kind", ["png", "little-endian", "big-endian", "12-bit", "inverted"])
def test_16_bit_gray_keeps_its_brightness(document: Path, kind: str) -> None:
    name = "scan.png" if kind == "png" else "scan.tiff"
    gray = Image.new("I", (64, 48), 0x8888)
    gray = gray.convert("I;16B" if kind == "big-endian" else "I;16")
    # Photometric interpretation 0 means that low values are bright.
    gray.save(name, tiffinfo={262: 0} if kind == "inverted" else {})
    if kind == "12-bit":
        # These bytes also hold the 12-bit value 0x888.
        data = Path(name).read_bytes()
        depth = struct.pack("<HHI", 258, 3, 1)
        assert data.count(depth + b"\x10") == 1
        Path(name).write_bytes(data.replace(depth + b"\x10", depth + b"\x0c"))
    expected = 0x77 if kind == "inverted" else 0x88

    cli("images-to-pdf", name)
    cli("watermark", document, "--image", name, "--pages", "1")
    for output in ("images.pdf", "watermarked.pdf"):
        with pdf.open(output) as doc:
            stream = next(image_objects(doc.pages[0]))
            assert set(stream.read_bytes()) == {expected}


def test_images_to_pdf_rejects_a_damaged_tiff_page() -> None:
    page = Image.effect_noise((64, 48), 60)
    page.save("scan.tiff", save_all=True, append_images=[page, page])
    data = Path("scan.tiff").read_bytes()
    Path("scan.tiff").write_bytes(data[:-100])
    assert "scan.tiff" in cli("images-to-pdf", "scan.tiff", code=1)["error"]
    assert list(Path(".").iterdir()) == [Path("scan.tiff")]


def test_images_to_pdf_keeps_color_profiles() -> None:
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    photo = Image.effect_noise((64, 48), 60).convert("RGB")
    for name in ("photo.jpg", "photo.png", "photo.tiff"):
        photo.save(name, icc_profile=profile)
    # This profile does not describe gray values.
    photo.convert("L").save("gray.jpg", icc_profile=profile)
    cli("images-to-pdf", "photo.jpg", "photo.png", "photo.tiff", "gray.jpg")
    with pdf.open("images.pdf") as doc:
        assert not doc.check_pdf_syntax()
        *spaces, gray = [image.ColorSpace for page in doc.pages for image in image_objects(page)]
        assert gray == pdf.Name.DeviceGray
        assert len(spaces) == 3 and len({space.objgen for space in spaces}) == 1
        assert spaces[0][0] == pdf.Name.ICCBased and spaces[0][1].N == 3
        assert spaces[0][1].read_bytes() == profile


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


def picture(size: tuple[int, int] = (900, 600)) -> Image.Image:
    """Smooth enough for JPEG to help, but too detailed for lossless compression to win."""
    return ImageOps.colorize(Image.effect_noise(size, 12), "navy", "gold")


def save_picture(
    path: str, image: Image.Image, mask: Image.Image | None = None, **entries: Any
) -> None:
    """Fill a 3 x 2 inch page with one image, on a light blue background."""
    with pdf.Pdf.new() as doc:

        def add(source: Image.Image, **extra: Any) -> pdf.Stream:
            fields: dict[str, Any] = {
                "Type": pdf.Name.XObject,
                "Subtype": pdf.Name.Image,
                "Width": source.width,
                "Height": source.height,
                "BitsPerComponent": 8,
                "ColorSpace": pdf.Name.DeviceRGB if source.mode == "RGB" else pdf.Name.DeviceGray,
            }
            return doc.make_stream(source.tobytes(), **{**fields, **extra})

        stream = add(image)
        for key, value in entries.items():
            stream[f"/{key}"] = value(doc) if callable(value) else value
        if mask is not None:
            stream.SMask = add(mask)
        page = doc.add_blank_page(page_size=(216, 144))
        page.Resources = pdf.Dictionary(XObject=pdf.Dictionary(Photo=stream))
        page.Contents = doc.make_stream(
            b"0.8 0.9 1 rg 0 0 216 144 re f q 216 0 0 144 0 0 cm /Photo Do Q"
        )
        doc.save(path)


def rendered(path: str) -> Image.Image:
    with closing(pdfium.PdfDocument(path)) as doc:
        return doc[0].render(scale=2).to_pil().convert("RGB")


def difference(first: str, second: str) -> float:
    changes = ImageChops.difference(rendered(first), rendered(second))
    return max(ImageStat.Stat(changes).mean)


def icc_space(doc: pdf.Pdf) -> pdf.Array:
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    return pdf.Array([pdf.Name.ICCBased, doc.make_stream(profile, N=3)])


def calibrated_space(doc: pdf.Pdf) -> pdf.Array:
    white = pdf.Array([Decimal("0.9505"), 1, Decimal("1.089")])
    return pdf.Array([pdf.Name.CalRGB, pdf.Dictionary(WhitePoint=white)])


@pytest.mark.parametrize("space", [icc_space, calibrated_space])
def test_compress_keeps_color_management(space: Callable[[pdf.Pdf], pdf.Array]) -> None:
    save_picture("photo.pdf", picture(), ColorSpace=space)
    result = cli("compress", "photo.pdf")
    assert result["images_changed"] == 1 and result["reduction_percent"] > 80
    assert difference("photo.pdf", "compressed.pdf") < 6
    with pdf.open("photo.pdf") as before, pdf.open("compressed.pdf") as after:
        assert not after.check_pdf_syntax()
        old, new = (doc.pages[0].resources.XObject.Photo for doc in (before, after))
        assert new.Filter == pdf.Name.DCTDecode and int(new.Width) == 450
        assert new.ColorSpace == old.ColorSpace
        assert b"ICC_PROFILE" not in new.read_raw_bytes()


def test_compress_accepts_settings_written_in_full() -> None:
    encoded = BytesIO()
    picture().save(encoded, "JPEG", quality=95)
    save_picture("photo.pdf", picture(), Decode=pdf.Array([0, 1, 0, 1, 0, 1]))
    with pdf.open("photo.pdf", allow_overwriting_input=True) as doc:
        stream = doc.pages[0].resources.XObject.Photo
        stream.write(encoded.getvalue(), filter=pdf.Array([pdf.Name.DCTDecode]))
        doc.save()
    assert cli("compress", "photo.pdf")["images_changed"] == 1
    assert difference("photo.pdf", "compressed.pdf") < 6


@pytest.mark.parametrize("soft", [False, True])
def test_compress_keeps_transparency(soft: bool) -> None:
    mask = Image.new("L", (900, 600))
    ImageDraw.Draw(mask).ellipse((90, 60, 810, 540), fill=255)
    if soft:
        mask = mask.filter(ImageFilter.GaussianBlur(20))
    # Many programs store black where an image is transparent.
    image = Image.composite(
        picture(), Image.new("RGB", mask.size), mask.point(lambda a: 255 * bool(a))
    )
    save_picture("logo.pdf", image, mask)
    result = cli("compress", "logo.pdf")
    assert result["images_changed"] == 1 and result["reduction_percent"] > 80
    assert difference("logo.pdf", "compressed.pdf") < 6
    # The background shows through where the image is hidden, without a dark edge.
    page = rendered("compressed.pdf")
    assert page.getpixel((4, 4)) == rendered("logo.pdf").getpixel((4, 4))
    with pdf.open("compressed.pdf") as doc:
        assert not doc.check_pdf_syntax()
        stream = doc.pages[0].resources.XObject.Photo
        assert (int(stream.SMask.Width), stream.SMask.Filter) == (450, pdf.Name.FlateDecode)
        assert isinstance(stream, pdf.Stream)
        with pdf.PdfImage(stream).as_pil_image(apply_mask=False) as stored:
            corner = stored.convert("L").getpixel((2, 2))
            assert isinstance(corner, int) and corner > 60


def test_compress_leaves_exact_colors_alone() -> None:
    cases: dict[str, dict[str, Any]] = {
        "inverted": {"Decode": pdf.Array([1, 0, 1, 0, 1, 0])},
        "color-key": {"Mask": pdf.Array([0, 9, 0, 9, 0, 9])},
    }
    for name, entries in cases.items():
        save_picture(f"{name}.pdf", picture(), **entries)
        assert cli("compress", f"{name}.pdf", "--force")["images_changed"] == 0
        assert cli("compare", f"{name}.pdf", "compressed.pdf")["equal"]


def test_compress_skips_damaged_images() -> None:
    save_picture("photo.pdf", picture(), Image.new("L", (900, 600), 128))
    with pdf.open("photo.pdf") as doc:
        page = doc.pages[0]
        good = doc.make_stream(page.resources.XObject.Photo.read_bytes())
        for key in ("Type", "Subtype", "Width", "Height", "BitsPerComponent", "ColorSpace"):
            good[f"/{key}"] = page.resources.XObject.Photo[f"/{key}"]
        page.resources.XObject.Good = good
        page.contents_add(b"/Good Do")
        page.resources.XObject.Photo.SMask.write(b"short")
        doc.save("short-mask.pdf")
        del page.resources.XObject.Photo["/SMask"]
        page.resources.XObject.Photo.write(b"not a jpeg", filter=pdf.Name.DCTDecode)
        doc.save("bad-jpeg.pdf")
    for name in ("short-mask.pdf", "bad-jpeg.pdf"):
        assert cli("compress", name, "--force")["images_changed"] == 1


def test_watermark_applies_exif_orientation(document: Path) -> None:
    logo = Image.new("RGB", (80, 40), "red")
    logo.paste("blue", (40, 0, 80, 40))
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    logo.save("logo.png", exif=exif)
    cli("watermark", document, "--image", "logo.png")
    with pdf.open("watermarked.pdf") as doc:
        ((_, form),) = doc.pages[0].resources.XObject.items()
        stream = form.Resources.XObject.Logo
        assert isinstance(stream, pdf.Stream)
        assert (int(stream.Width), int(stream.Height)) == (40, 80)
        with pdf.PdfImage(stream).as_pil_image() as image:
            assert image.getpixel((20, 5)) == (255, 0, 0)
            assert image.getpixel((20, 75)) == (0, 0, 255)
