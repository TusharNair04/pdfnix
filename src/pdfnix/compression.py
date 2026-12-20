"""Conservative image recompression that leaves text and vector drawing operators intact."""

import math
import re
import shutil
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pikepdf as pdf
from PIL import Image

from .documents import open_pdf
from .errors import PDFNixError
from .files import DEFAULT_OPTIONS, Options, input_file, stage_pdf
from .images import image_objects

PRESETS = {
    "lossless": (0, 0),
    "print": (300, 90),
    "balanced": (150, 80),
    "email": (120, 70),
    "maximum": (72, 50),
}


def _target_bytes(value: str | None) -> int | None:
    if value is None:
        return None
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(B|KB|MB|GB|KIB|MIB|GIB)?", value.strip().upper())
    if not match:
        raise PDFNixError("Use a positive file size such as 500KB or 2MB.")
    unit = match[2] or "B"
    size = float(match[1]) * (1024 if "I" in unit else 1000) ** "BKMG".index(unit[0])
    if not math.isfinite(size) or size < 1:
        raise PDFNixError("--target-size must be at least one byte.")
    return int(size)


def _recode(stream: pdf.Stream, limit: int, quality: int, grayscale: bool) -> bool:
    # Avoid changing color management, masks or data interpreted by custom decode arrays.
    space = str(stream.get("/ColorSpace"))
    if (
        space not in ("/DeviceRGB", "/DeviceGray")
        or stream.get("/BitsPerComponent") != 8
        or any(key in stream for key in ("/Mask", "/SMask", "/Decode", "/ImageMask", "/Alternates"))
        or str(stream.get("/Filter")) not in ("None", "/FlateDecode", "/DCTDecode")
    ):
        return False
    if int(stream.Width) * int(stream.Height) > 80_000_000:
        return False
    with pdf.PdfImage(stream).as_pil_image() as image:
        if image.mode not in ("RGB", "L"):
            return False
        image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
        convert = grayscale and image.mode != "L"
        encoded = BytesIO()
        if convert:
            with image.convert("L") as gray:
                gray.save(encoded, "JPEG", quality=quality, optimize=True)
        else:
            image.save(encoded, "JPEG", quality=quality, optimize=True)
        if not convert and encoded.tell() >= int(stream.Length):
            return False
        stream.write(encoded.getvalue(), filter=pdf.Name.DCTDecode)
        stream.Width, stream.Height = image.size
        stream.ColorSpace = (
            pdf.Name.DeviceGray if grayscale or image.mode == "L" else pdf.Name.DeviceRGB
        )
    return True


def _attempt(
    source: Path, target: Path, options: Options, dpi: int, quality: int, grayscale: bool
) -> int:
    with open_pdf(source, options.password) as doc:
        doc.remove_unreferenced_resources()
        changed = 0
        if dpi:
            # A resource may occur on many sheets. Use the largest sheet as
            # the conservative maximum for its long edge across all uses.
            images: dict[tuple[int, int], tuple[pdf.Stream, int]] = {}
            for page in doc.pages:
                x, y, r, t = map(float, page.cropbox)
                limit = max(
                    1, math.ceil(max(r - x, t - y) * float(page.get("/UserUnit", 1)) * dpi / 72)
                )
                for obj in image_objects(page):
                    key = obj.objgen
                    if key not in images or images[key][1] < limit:
                        images[key] = (obj, limit)
            for i, (obj, limit) in enumerate(images.values(), 1):
                changed += int(_recode(obj, limit, quality, grayscale))
                options.advance(i, len(images))
        doc.save(
            target,
            compress_streams=True,
            recompress_flate=True,
            object_stream_mode=pdf.ObjectStreamMode.generate,
            encryption=doc.is_encrypted,
        )
        return changed


def compress(
    input_pdf: Path,
    output: Path,
    *,
    preset: str = "balanced",
    dpi: int | None = None,
    quality: int | None = None,
    grayscale: bool = False,
    target_size: str | None = None,
    options: Options = DEFAULT_OPTIONS,
) -> dict[str, Any]:
    if preset not in PRESETS:
        raise PDFNixError(f"Unknown preset. Choose from {', '.join(PRESETS)}.")
    if preset == "lossless" and (dpi is not None or quality is not None or grayscale):
        raise PDFNixError("The lossless preset does not accept image changes.")
    target_bytes = _target_bytes(target_size)
    resolution, level = PRESETS[preset]
    resolution = dpi if dpi is not None else resolution
    level = quality if quality is not None else level
    source = input_file(input_pdf)
    original = source.stat().st_size
    stats: dict[str, Any] = {
        "original_bytes": original,
        "preset": preset,
        "target_bytes": target_bytes,
    }
    with stage_pdf(output, [source], options) as target:
        if target is None:
            with open_pdf(source, options.password):
                return stats
        trials = [(resolution, level)]
        if target_bytes and resolution:
            if not grayscale:
                # Meet a generous target without introducing JPEG artifacts.
                trials.insert(0, (0, 0))
            for ratio in (0.75, 0.5, 0.25, 0.125):
                pair = (max(36, int(resolution * ratio)), min(level, max(20, int(level * ratio))))
                if pair not in trials:
                    trials.append(pair)
        best = None
        changed = 0
        with TemporaryDirectory(dir=target.parent) as folder:
            candidate = Path(folder) / "trial.pdf"
            for res, q in trials:
                # Decode the original on every attempt to avoid cumulative JPEG damage.
                count = _attempt(source, candidate, options, res, q, grayscale)
                size = candidate.stat().st_size
                if best is None or size < best:
                    candidate.replace(target)
                    best, changed = size, count
                if (
                    target_bytes is None
                    or best <= target_bytes
                    or (not grayscale and original <= target_bytes)
                ):
                    break
        if not grayscale and target.stat().st_size >= original:
            shutil.copyfile(source, target)
            changed = 0
        final = target.stat().st_size
        stats.update(
            output_bytes=final,
            reduction_percent=round(100 * (original - final) / original, 2),
            images_changed=changed,
            target_met=final <= target_bytes if target_bytes else None,
        )
    return stats
