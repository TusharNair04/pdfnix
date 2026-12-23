"""Local PDF rendering and image conversion."""

from collections.abc import Iterator, Sequence
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pikepdf as pdf
import pypdfium2 as pdfium
from PIL import Image, ImageOps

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


def _add_image_page(doc: pdf.Pdf, source: Image.Image, dpi: int) -> None:
    """Append an upright image, keeping the exact pixels of formats other than JPEG."""
    # MPO is the multi-picture JPEG variant written by many phones.
    jpeg = source.format in {"JPEG", "MPO"}
    with closing(ImageOps.exif_transpose(source)) as upright, closing(_rgb(upright)) as image:
        width, height = image.size
        if jpeg:
            encoded = BytesIO()
            image.save(encoded, "JPEG")
            data = encoded.getvalue()
        else:
            data = image.tobytes()
    stream = doc.make_stream(
        data,
        Type=pdf.Name.XObject,
        Subtype=pdf.Name.Image,
        Width=width,
        Height=height,
        BitsPerComponent=8,
        ColorSpace=pdf.Name.DeviceRGB,
    )
    if jpeg:
        stream.Filter = pdf.Name.DCTDecode
    w, h = width * 72 / dpi, height * 72 / dpi
    # Set the size afterward because add_blank_page rejects very small and large pages.
    page = doc.add_blank_page()
    page.obj.MediaBox = pdf.Array([0, 0, w, h])
    page.obj.Resources = pdf.Dictionary(XObject=pdf.Dictionary(Image=stream))
    page.obj.Contents = doc.make_stream(f"q {w:.6f} 0 0 {h:.6f} 0 0 cm /Image Do Q\n".encode())


def images_to_pdf(
    images: Sequence[Path], output: Path, dpi: int = 150, *, options: Options = DEFAULT_OPTIONS
) -> None:
    if not images:
        raise PDFNixError("Provide at least one image.")
    paths = [input_file(path, pdf=False) for path in images]
    with stage_pdf(output, paths, options) as target, pdf.Pdf.new() as doc:
        for number, path in enumerate(paths, 1):
            with Image.open(path) as image:
                if not target:
                    image.verify()
                    continue
                _add_image_page(doc, image, dpi)
            options.advance(number, len(paths))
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
