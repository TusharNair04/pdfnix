"""Vector text marks and reusable image overlays with page-local coordinates."""

import math
from pathlib import Path
from string import Formatter

import pikepdf as pdf
from PIL import Image

from .editing import edit_pages
from .errors import PDFNixError
from .files import DEFAULT_OPTIONS, Options, input_file
from .images import turn_upright

_POSITION = {
    f"{vertical}-{horizontal}": (x, y)
    for x, horizontal in enumerate(("left", "center", "right"))
    for y, vertical in enumerate(("bottom", "middle", "top"))
}
_POSITION["center"] = (1, 1)


def _image(doc: pdf.Pdf, path: Path) -> pdf.Object:
    with (
        Image.open(path) as source,
        turn_upright(source) as upright,
        upright.convert("RGBA") as rgba,
    ):
        image = doc.make_stream(
            rgba.convert("RGB").tobytes(),
            Type=pdf.Name.XObject,
            Subtype=pdf.Name.Image,
            Width=rgba.width,
            Height=rgba.height,
            BitsPerComponent=8,
            ColorSpace=pdf.Name.DeviceRGB,
        )
        alpha = rgba.getchannel("A")
        if alpha.getextrema() != (255, 255):
            image.SMask = doc.make_stream(
                alpha.tobytes(),
                Type=pdf.Name.XObject,
                Subtype=pdf.Name.Image,
                Width=rgba.width,
                Height=rgba.height,
                BitsPerComponent=8,
                ColorSpace=pdf.Name.DeviceGray,
            )
        return image


def _label(pattern: str, page: int, total: int) -> str:
    fields = {"page": str(page), "total": str(total)}
    parts = []
    try:
        for literal, key, spec, conversion in Formatter().parse(pattern):
            parts.append(literal)
            if key is not None:
                if key not in fields or spec or conversion:
                    raise PDFNixError("Use only {page} and {total} in --format.")
                parts.append(fields[key])
    except ValueError as exc:
        raise PDFNixError("Invalid numbering format. Check the braces.") from exc
    return "".join(parts)


def mark(
    input_pdf: Path,
    output: Path,
    *,
    pages: str = "all",
    text: str | None = None,
    image: Path | None = None,
    numbering: str | None = None,
    start: int = 1,
    position: str = "center",
    font_size: float = 48,
    angle: float = 0,
    opacity: float = 0.25,
    options: Options = DEFAULT_OPTIONS,
) -> None:
    if sum(value is not None for value in (text, image, numbering)) != 1:
        raise PDFNixError("Supply exactly one of --text or --image.")
    if position not in _POSITION:
        raise PDFNixError("Choose center or a position such as bottom-left or top-right.")
    if not (math.isfinite(angle) and 0 < opacity <= 1 and 0 < font_size <= 1000):
        raise PDFNixError("Check angle, opacity (0 to 1) and font size (up to 1000 points).")
    logo = input_file(image, pdf=False) if image else None
    resource: pdf.Object | None = None
    radians = math.radians(angle)
    c, s = math.cos(radians), math.sin(radians)
    horizontal, vertical = _POSITION[position]

    def apply(doc: pdf.Pdf, page: pdf.Page, index: int) -> None:
        nonlocal resource
        page.flatten_rotation()
        x0, y0, x1, y1 = map(float, page.cropbox)
        width, height = x1 - x0, y1 - y0
        unit = float(page.get("/UserUnit", 1))
        if min(width, height, unit) <= 0:
            raise PDFNixError(f"Invalid geometry on page {index + 1}.")
        inset = min(18 / unit, width / 12, height / 12)
        resources = pdf.Dictionary(
            ExtGState=pdf.Dictionary(
                Alpha=pdf.Dictionary(Type=pdf.Name.ExtGState, ca=opacity, CA=opacity)
            )
        )
        if logo:
            if resource is None:
                resource = _image(doc, logo)
            resources.XObject = pdf.Dictionary(Logo=resource)
            w, h = float(resource.Width), float(resource.Height)
            factor = min(width * 0.6 / w, height * 0.6 / h)
            w, h = w * factor, h * factor
            drawing = f"{w:.6f} 0 0 {h:.6f} {-w / 2:.6f} {-h / 2:.6f} cm /Logo Do"
        else:
            label = (
                _label(numbering, start + index, len(doc.pages))
                if numbering is not None
                else text or ""
            )
            if not label.strip() or not label.isprintable():
                raise PDFNixError("Use a nonempty, single-line label.")
            try:
                encoded = label.encode("cp1252").hex()
            except UnicodeEncodeError as exc:
                raise PDFNixError(
                    "The PDF text font supports Windows-1252 only. Use --image for other scripts."
                ) from exc
            if resource is None:
                resource = doc.make_indirect(
                    pdf.Dictionary(
                        Type=pdf.Name.Font,
                        Subtype=pdf.Name.Type1,
                        BaseFont=pdf.Name.Courier,
                        Encoding=pdf.Name.WinAnsiEncoding,
                    )
                )
            resources.Font = pdf.Dictionary(Label=resource)
            h = font_size / unit
            w = len(label) * h * 0.6
            drawing = f"BT /Label {h:.6f} Tf {-w / 2:.6f} {-h * 0.3:.6f} Td <{encoded}> Tj ET"
        span_x, span_y = abs(c) * w + abs(s) * h, abs(s) * w + abs(c) * h
        scale = min(1, (width - 2 * inset) / span_x, (height - 2 * inset) / span_y)
        left, bottom = inset + span_x * scale / 2, inset + span_y * scale / 2
        x = (left, width / 2, width - left)[horizontal]
        y = (bottom, height / 2, height - bottom)[vertical]
        a, b = c * scale, s * scale
        data = f"q /Alpha gs {a:.8f} {b:.8f} {-b:.8f} {a:.8f} {x:.6f} {y:.6f} cm {drawing} Q\n"
        form = doc.make_stream(
            data.encode("ascii"),
            Type=pdf.Name.XObject,
            Subtype=pdf.Name.Form,
            BBox=pdf.Array([0, 0, width, height]),
            Resources=resources,
        )
        page.add_overlay(form, rect=pdf.Rectangle(page.cropbox))

    # Transparency in the graphics state and soft masks require PDF 1.4.
    edit_pages(
        input_pdf,
        output,
        pages,
        options,
        apply,
        extra_inputs=[logo] if logo else [],
        min_version="1.4",
    )
