"""Conservative image recompression that leaves text and vector drawing operators intact."""

import math
import re
import shutil
import zlib
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pikepdf as pdf
from PIL import Image, ImageStat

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


def _items(value: Any) -> list[Any]:
    """Several image settings can be a single value or an array."""
    if value is None:
        return []
    return list(value) if isinstance(value, pdf.Array) else [value]


def _channels(stream: pdf.Stream) -> int | None:
    """Count the channels of an 8-bit image that JPEG can store without changing its meaning."""
    space = stream.get("/ColorSpace")
    detail = None
    if isinstance(space, pdf.Array) and len(space) == 2:
        # A color profile or calibration describes the samples and stays attached to them.
        space, detail = space
    if space == pdf.Name.ICCBased and isinstance(detail, pdf.Stream):
        channels = int(detail.get("/N", 0))
        if channels not in (1, 3) or not _is_default(detail.get("/Range"), channels):
            return None
    elif space in (pdf.Name.DeviceGray, pdf.Name.CalGray):
        channels = 1
    elif space in (pdf.Name.DeviceRGB, pdf.Name.CalRGB):
        channels = 3
    else:
        return None
    if (
        stream.get("/BitsPerComponent") != 8
        or any(key in stream for key in ("/ImageMask", "/Alternates"))
        # A color key hides exact colors, which JPEG does not keep.
        or isinstance(stream.get("/Mask"), pdf.Array)
        or not _is_default(stream.get("/Decode"), channels)
        or any(
            str(name) not in ("/FlateDecode", "/DCTDecode")
            for name in _items(stream.get("/Filter"))
        )
        # Pillow does not apply this instruction for reading JPEG colors.
        or any("/ColorTransform" in (item or {}) for item in _items(stream.get("/DecodeParms")))
    ):
        return None
    return channels


def _is_default(ranges: Any, channels: int) -> bool:
    return ranges is None or (isinstance(ranges, pdf.Array) and list(ranges) == [0, 1] * channels)


def _load(stream: pdf.Stream) -> Image.Image | None:
    """Read an image, or return None so that a damaged or unsupported one stays as it is."""
    if int(stream.Width) * int(stream.Height) > 80_000_000:
        return None
    try:
        image = pdf.PdfImage(stream).as_pil_image()
        image.load()
    except (pdf.PikepdfError, NotImplementedError, OSError, TypeError, ValueError):
        return None
    return image


def _scale(image: Image.Image, limit: int) -> Image.Image:
    """Reduce an image to a maximum edge, without tinting its visible edges with hidden colors."""
    image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    if image.mode not in ("LA", "RGBA"):
        return image
    visible = image.getchannel("A").point(lambda value: 255 if value else 0)
    image = image.convert(image.mode.removesuffix("A"))
    if visible.getextrema() in ((0, 0), (255, 255)):
        return image
    # JPEG blurs across edges, so replace hidden pixels with the average visible color.
    average = tuple(round(value) for value in ImageStat.Stat(image, visible).mean)
    return Image.composite(image, Image.new(image.mode, image.size, average), visible)


def _recode(stream: pdf.Stream, limit: int, quality: int, grayscale: bool) -> bool:
    channels = _channels(stream)
    mask = stream.get("/SMask")
    # A matte ties the colors and size of an image to its mask.
    if channels is None or (isinstance(mask, pdf.Stream) and "/Matte" in mask):
        return False
    image = _load(stream)
    # Pillow images include the transparency of a mask as an extra channel.
    if image is None or image.mode.removesuffix("A") != ("L" if channels == 1 else "RGB"):
        return False
    image = _scale(image, limit)
    convert = grayscale and channels != 1
    if convert:
        image = image.convert("L")
    encoded = BytesIO()
    image.save(encoded, "JPEG", quality=quality, optimize=True)
    if not convert and encoded.tell() >= int(stream.Length):
        return False
    stream.write(encoded.getvalue(), filter=pdf.Name.DCTDecode)
    stream.Width, stream.Height = image.size
    if convert:
        stream.ColorSpace = pdf.Name.DeviceGray
    if "/Decode" in stream:
        del stream["/Decode"]
    return True


def _shrink_mask(mask: pdf.Stream, limit: int) -> bool:
    """Reduce a transparency mask without JPEG, which would leave specks around the edges."""
    if _channels(mask) != 1 or "/Matte" in mask or max(int(mask.Width), int(mask.Height)) <= limit:
        return False
    image = _load(mask)
    if image is None or image.mode != "L":
        return False
    image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    data = zlib.compress(image.tobytes(), 9)
    if len(data) >= int(mask.Length):
        return False
    mask.write(data, filter=pdf.Name.FlateDecode)
    mask.Width, mask.Height = image.size
    if "/Decode" in mask:
        del mask["/Decode"]
    return True


def _attempt(
    source: Path, target: Path, options: Options, dpi: int, quality: int, grayscale: bool
) -> int:
    with open_pdf(source, options.password) as doc:
        doc.remove_unreferenced_resources()
        changed: set[tuple[int, int]] = set()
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
                if _recode(obj, limit, quality, grayscale):
                    changed.add(obj.objgen)
                options.advance(i, len(images))
            # Images can share a mask, so shrink masks after every image has used them.
            masks: dict[tuple[int, int], tuple[pdf.Stream, int]] = {}
            for obj, limit in images.values():
                if isinstance(mask := obj.get("/SMask"), pdf.Stream):
                    _, other = masks.get(mask.objgen, (mask, 0))
                    masks[mask.objgen] = (mask, max(limit, other))
            shrunk = {key for key, (mask, limit) in masks.items() if _shrink_mask(mask, limit)}
            changed |= {
                obj.objgen
                for obj, _ in images.values()
                if isinstance(mask := obj.get("/SMask"), pdf.Stream) and mask.objgen in shrunk
            }
        doc.save(
            target,
            compress_streams=True,
            recompress_flate=True,
            object_stream_mode=pdf.ObjectStreamMode.generate,
            encryption=doc.is_encrypted,
        )
        return len(changed)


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
