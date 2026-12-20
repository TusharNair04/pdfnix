"""Page selection shared by PDF editing and image rendering."""

from .errors import PDFNixError


def _selection(part: str, total: int) -> range:
    """Expand one selector into zero-based page indices, retaining direction."""
    value, _, stride = part.partition(":")
    try:
        step = int(stride) if ":" in part else 1
        if step <= 0:
            raise ValueError
        if value in ("all", "*", "odd", "even"):
            start = 1 if value == "even" else 0
            return range(start, total, step * (2 if value in ("odd", "even") else 1))

        if value.startswith("last-"):
            offset = int(value[5:])
            if offset < 0:
                raise ValueError
            left = right = total - offset
        else:
            first, separator, last = value.partition("-")
            left = total if first == "last" else 1 if first in ("", "first") else int(first)
            right = left
            if separator:
                right = total if last in ("", "last") else int(last)
    except ValueError as exc:
        raise PDFNixError(f"Invalid page selection '{part}'.") from exc

    if not (1 <= left <= total and 1 <= right <= total):
        raise PDFNixError(f"Page selection '{part}' is outside 1-{total}.")
    step = step if right >= left else -step
    return range(left - 1, right - 1 + (1 if step > 0 else -1), step)


def parse_pages(spec: str, total: int, *, allow_duplicates: bool = True) -> list[int]:
    """A leading ! complements the whole list. Later ! tokens filter inclusions."""
    if total <= 0:
        raise PDFNixError("The PDF contains no pages.")
    spec = spec.strip().lower()
    complement = spec.startswith("!")
    selected: list[int] = list(range(total)) if complement else []
    excluded: set[int] = set()
    for part in map(str.strip, spec.split(",")):
        if not part:
            continue
        value = part.removeprefix("!").strip()
        if value in ("", "-") or value.startswith(":"):
            raise PDFNixError(f"Invalid page selection '{part}'.")
        pages = _selection(value, total)
        if complement or part.startswith("!"):
            excluded.update(pages)
        else:
            selected.extend(pages)
    result = [index for index in selected if index not in excluded]
    if not result:
        raise PDFNixError("No pages selected.")
    return result if allow_duplicates else list(dict.fromkeys(result))
