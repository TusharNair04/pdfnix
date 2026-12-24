"""Local PDF rendering and image conversion."""

import re
import zlib
from collections.abc import Iterator, Sequence
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pikepdf as pdf
import pypdfium2 as pdfium
from PIL import ExifTags, Image, ImageOps, TiffImagePlugin

from .documents import open_pdf
from .errors import PDFNixError
from .files import DEFAULT_OPTIONS, Options, input_file, output_name, stage_outputs, stage_pdf
from .pages import parse_pages


def _rgb(image: Image.Image) -> Image.Image:
    """Return an independent RGB image, compositing transparency onto white."""
    if image.mode in {"RGBA", "LA"} or "transparency" in image.info:
        with image.convert("RGBA") as rgba:
            background = Image.new("RGB", rgba.size, "white")
            background.paste(rgba, mask=rgba.getchannel("A"))
            return background
    return image.convert("RGB")


def turn_upright(source: Image.Image) -> Image.Image:
    """Return a copy that follows the EXIF orientation, with 16-bit gray scaled to 8 bits.

    Pillow's own conversion turns every gray value above 255 white.
    """
    image = ImageOps.exif_transpose(source)
    # Older Pillow versions open 16-bit PNGs in the 32-bit mode.
    if not (image.mode.startswith("I;16") or (image.mode == "I" and source.format == "PNG")):
        return image
    bits, inverted = 16, False
    if isinstance(source, TiffImagePlugin.TiffImageFile):
        bits = source.tag_v2.get(TiffImagePlugin.BITSPERSAMPLE, (bits,))[0]
        inverted = source.tag_v2.get(TiffImagePlugin.PHOTOMETRIC_INTERPRETATION) == 0
    scale = 255 / (2**bits - 1)
    gray = image.convert("I").point(lambda value: value * scale + 0.5).convert("L")
    # This refers to one of the 16-bit values, which can no longer be told apart.
    gray.info.pop("transparency", None)
    return ImageOps.invert(gray) if inverted else gray


def to_images(
    input_pdf: Path,
    out_dir: Path,
    pages: str = "all",
    dpi: int = 200,
    fmt: str = "png",
    quality: int = 92,
    *,
    template: str | None = None,
    options: Options = DEFAULT_OPTIONS,
) -> list[Path]:
    fmt = fmt.lower()
    if fmt not in {"png", "jpg", "jpeg"}:
        raise PDFNixError("--format must be png, jpg or jpeg.")
    extension = "png" if fmt == "png" else "jpg"

    path = input_file(input_pdf)
    with closing(pdfium.PdfDocument(str(path), password=options.password)) as renderer:
        indices = parse_pages(pages, len(renderer), allow_duplicates=False)
        if template is None:
            template = "page-{page}.{ext}"
        outputs = [
            out_dir / output_name(template, path, extension, len(renderer), i + 1, i + 1)
            for i in indices
        ]
        with stage_outputs(outputs, inputs=[path], options=options) as targets:
            for position, target in enumerate(targets):
                index = indices[position]
                with (
                    closing(renderer[index]) as page,
                    # PDFium accepts fractional scales despite its untyped integer default.
                    closing(page.render(scale=dpi / 72.0)) as bitmap,  # pyright: ignore[reportArgumentType]
                    closing(bitmap.to_pil()) as image,
                ):
                    if extension == "jpg":
                        with closing(_rgb(image)) as rgb:
                            rgb.save(target, "JPEG", quality=quality, optimize=True)
                    else:
                        image.save(target, "PNG", optimize=True)
                options.advance(position + 1, len(targets))
    return outputs


# Matrices that turn the unit square upright for each EXIF orientation.
_UPRIGHT = {
    1: (1, 0, 0, 1, 0, 0),
    2: (-1, 0, 0, 1, 1, 0),
    3: (-1, 0, 0, -1, 1, 1),
    4: (1, 0, 0, -1, 0, 1),
    5: (0, -1, -1, 0, 1, 1),
    6: (0, -1, 1, 0, 0, 1),
    7: (0, 1, 1, 0, 0, 0),
    8: (0, 1, -1, 0, 1, 0),
}
_JPEG_MARKER = re.compile(rb"\xff+([^\x00\xff])")
# Within a scan, FF 00 is an escaped byte and FF D0 to FF D7 are restart markers.
_JPEG_SCAN_END = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")


def _bare_jpeg(data: bytes) -> bytes | None:
    """Drop metadata, previews and extra pictures from a JPEG without re-encoding it.

    Return None if PDF readers may not support the JPEG or may show it in other colors.
    """
    parts = [data[:2]]
    position = 2
    adobe = None
    jfif = usable = False
    while match := _JPEG_MARKER.match(data, position):
        marker, start = match[1][0], match.end()
        if marker == 0xD9:  # The end of the main picture. Phones can append others.
            return b"".join((*parts, b"\xff\xd9")) if usable else None
        length = int.from_bytes(data[start : start + 2], "big")
        body = data[start + 2 : start + length]
        position = start + length
        if length < 2 or position > len(data):
            return None
        if marker == 0xEE and body.startswith(b"Adobe") and len(body) >= 12:
            adobe = body[11]
        elif 0xE0 <= marker <= 0xEF or marker == 0xFE:
            jfif = jfif or body.startswith(b"JFIF\0")
            continue
        elif 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            # Only 8-bit gray and color pictures with Huffman coding are safe to copy.
            ids = body[6::3]
            usable = marker <= 0xC2 and body[:1] == b"\x08" and len(ids) in (1, 3)
            # Readers disagree on whether these colors are RGB or YCbCr.
            if len(ids) == 3 and (jfif if adobe == 0 else adobe is None and ids == b"RGB"):
                return None
        elif marker == 0xDA:
            scan_end = _JPEG_SCAN_END.search(data, position)
            if not scan_end:
                return None
            position = scan_end.start()
        parts.append(b"\xff" + data[start - 1 : position])
    return None


def _color_space(
    doc: pdf.Pdf, mode: str, profile: bytes | None, profiles: dict[bytes, pdf.Object]
) -> pdf.Object:
    """Attach a color profile if it describes the stored colors, sharing it between pages."""
    signature, space, channels = (
        (b"RGB acsp", pdf.Name.DeviceRGB, 3)
        if mode == "RGB"
        else (b"GRAYacsp", pdf.Name.DeviceGray, 1)
    )
    if not profile or profile[16:20] + profile[36:40] != signature:
        return space
    if profile not in profiles:
        stream = doc.make_stream(profile, N=channels, Alternate=space)
        profiles[profile] = doc.make_indirect(pdf.Array([pdf.Name.ICCBased, stream]))
    return profiles[profile]


def _add_image_page(
    doc: pdf.Pdf, source: Image.Image, path: Path, dpi: int, profiles: dict[bytes, pdf.Object]
) -> None:
    """Append a loaded image, copying JPEG data and keeping the exact pixels of other formats."""
    # MPO is the multi-picture JPEG variant written by many phones.
    jpeg = source.format in {"JPEG", "MPO"}
    data = _bare_jpeg(path.read_bytes()) if jpeg else None
    mode, (width, height) = source.mode, source.size
    turn = _UPRIGHT[1]
    if data:
        # Turn the page instead of the photo, which would need re-encoding.
        turn = _UPRIGHT.get(source.getexif().get(ExifTags.Base.Orientation, 1), turn)
    else:
        with closing(turn_upright(source)) as upright:
            if upright.mode not in {"1", "L"} or "transparency" in upright.info:
                upright = _rgb(upright)
            mode, (width, height) = upright.mode, upright.size
            if jpeg:
                encoded = BytesIO()
                upright.save(encoded, "JPEG", quality=95, subsampling=0)
                data = encoded.getvalue()
            else:
                # Every page stays in memory until the PDF is saved, so compress it now.
                data = zlib.compress(upright.tobytes())
    image = doc.make_stream(
        data,
        Type=pdf.Name.XObject,
        Subtype=pdf.Name.Image,
        Width=width,
        Height=height,
        BitsPerComponent=1 if mode == "1" else 8,
        ColorSpace=_color_space(doc, mode, source.info.get("icc_profile"), profiles),
        Filter=pdf.Name.DCTDecode if jpeg else pdf.Name.FlateDecode,
    )
    if turn[0] == 0:
        width, height = height, width
    w, h = width * 72 / dpi, height * 72 / dpi
    # Set the size afterward because add_blank_page rejects very small and large pages.
    page = doc.add_blank_page()
    page.obj.MediaBox = pdf.Array([0, 0, w, h])
    page.obj.Resources = pdf.Dictionary(XObject=pdf.Dictionary(Image=image))
    matrix = " ".join(f"{value * (h if i % 2 else w):.6f}" for i, value in enumerate(turn))
    page.obj.Contents = doc.make_stream(f"q {matrix} cm /Image Do Q\n".encode())


def _load_pages(source: Image.Image, path: Path) -> Iterator[int]:
    """Load each page of a TIFF in turn, yielding how many remain. Other formats hold one page.

    Extra frames in GIF, PNG and WebP files are animations. In a JPEG they are other
    versions of the photo.
    """
    try:
        if not isinstance(source, TiffImagePlugin.TiffImageFile):
            source.load()
            yield 0
            return
        # Pillow 12.3 scrambles rotated gray pages if it maps them from the named file.
        source.filename = ""
        pages = []
        for frame in range(source.n_frames):
            source.seek(frame)
            # These flags mark a reduced preview or a transparency mask of another page.
            if not source.tag_v2.get(254, 0) & 0b101:
                pages.append(frame)
        pages = pages or [0]
        for number, frame in enumerate(pages, 1):
            source.seek(frame)
            # Pillow keeps the profile of an earlier page if this one has none.
            source.info["icc_profile"] = source.tag_v2.get(TiffImagePlugin.ICCPROFILE)
            source.load()
            yield len(pages) - number
    except Exception as exc:
        # Pillow reports damage with many exception types and rarely names the file.
        raise PDFNixError(f"Could not read {path.name}: {exc}") from exc


def images_to_pdf(
    images: Sequence[Path], output: Path, dpi: int = 150, *, options: Options = DEFAULT_OPTIONS
) -> None:
    if not images:
        raise PDFNixError("Provide at least one image.")
    paths = [input_file(path, pdf=False) for path in images]
    profiles: dict[bytes, pdf.Object] = {}
    completed = 0
    with stage_pdf(output, paths, options) as target, pdf.Pdf.new() as doc:
        for number, path in enumerate(paths, 1):
            with Image.open(path) as image:
                if not target:
                    image.verify()
                    continue
                for remaining in _load_pages(image, path):
                    _add_image_page(doc, image, path, dpi, profiles)
                    completed += 1
                    # The total grows when a file turns out to hold several pages.
                    options.advance(completed, completed + remaining + len(paths) - number)
        if target:
            doc.save(target)


def image_objects(page: pdf.Page) -> Iterator[pdf.Stream]:
    """Visit unique image XObjects, including forms with repeated resource names."""
    seen: set[tuple[int, int]] = set()
    pending: list[pdf.Object] = [page.resources]
    while pending:
        resources = pending.pop()
        objects = resources.get("/XObject", {})
        for name in sorted(objects.keys()):
            obj = objects[name]
            if not isinstance(obj, pdf.Stream) or obj.objgen in seen:
                continue
            seen.add(obj.objgen)
            if obj.get("/Subtype") == pdf.Name.Image:
                yield obj
            elif obj.get("/Subtype") == pdf.Name.Form and isinstance(
                obj.get("/Resources"), pdf.Dictionary
            ):
                pending.append(obj.Resources)


def extract_images(
    input_pdf: Path,
    out_dir: Path,
    *,
    pages: str = "all",
    options: Options = DEFAULT_OPTIONS,
) -> list[Path]:
    """Export embedded image samples at native resolution in PNG format."""
    source = input_file(input_pdf)
    with open_pdf(source, options.password) as doc:
        indices = parse_pages(pages, len(doc.pages), allow_duplicates=False)
        pad = max(3, len(str(len(doc.pages))))
        outputs = []
        streams: list[pdf.Stream] = []
        for index in indices:
            for number, stream in enumerate(image_objects(doc.pages[index]), 1):
                outputs.append(out_dir / f"page-{index + 1:0{pad}d}-image-{number:03d}.png")
                streams.append(stream)
        if not outputs:
            return []
        with stage_outputs(outputs, inputs=[source], options=options) as targets:
            for i, target in enumerate(targets):
                with pdf.PdfImage(streams[i]).as_pil_image() as img:
                    if img.mode not in ("1", "L", "P", "RGB", "RGBA", "LA", "I;16"):
                        with img.convert("RGB") as converted:
                            converted.save(target, "PNG")
                    else:
                        img.save(target, "PNG")
                options.advance(i + 1, len(targets))
    return outputs
