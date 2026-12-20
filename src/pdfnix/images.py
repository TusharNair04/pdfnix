"""Local PDF rendering and image conversion."""

from collections.abc import Sequence
from contextlib import ExitStack, closing
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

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


def images_to_pdf(
    images: Sequence[Path], output: Path, dpi: int = 150, *, options: Options = DEFAULT_OPTIONS
) -> None:
    if not images:
        raise PDFNixError("Provide at least one image.")
    paths = [input_file(path, pdf=False) for path in images]
    with stage_pdf(output, paths, options) as target, ExitStack() as stack:
        converted: list[Image.Image] = []
        for number, path in enumerate(paths, 1):
            with Image.open(path) as image:
                if not target:
                    image.verify()
                    continue
                converted.append(stack.enter_context(closing(_rgb(image))))
            options.advance(number, len(paths))
        if not target:
            return
        converted[0].save(
            target, "PDF", save_all=True, append_images=converted[1:], resolution=float(dpi)
        )
