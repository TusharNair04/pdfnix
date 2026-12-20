"""Output planning, staging, publication and rollback shared by all writers."""

import errno
import os
import shutil
import stat
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from string import Formatter
from tempfile import TemporaryDirectory

from .errors import PDFNixError

_NO_LINK = {errno.ENOSYS, errno.ENOTSUP, errno.EPERM, errno.EXDEV}


@dataclass(frozen=True)
class Options:
    """Per-operation settings, independent of the CLI and rendering library."""

    force: bool = False
    dry_run: bool = False
    password: str | None = field(default=None, repr=False)
    progress: Callable[[int, int], None] | None = None

    def advance(self, completed: int, total: int) -> None:
        if self.progress and not self.dry_run:
            self.progress(completed, total)


DEFAULT_OPTIONS = Options()


def input_file(path: Path, *, pdf: bool = True) -> Path:
    path = path.expanduser().resolve()
    if not path.is_file():
        raise PDFNixError(f"Input file missing or invalid: {path}")
    if pdf and path.suffix.lower() != ".pdf":
        raise PDFNixError(f"Expected a PDF file: {path}")
    return path


def output_name(template: str, source: Path, ext: str, total: int, first: int, last: int) -> str:
    """Format a filename only, keeping a batch inside its chosen directory."""
    width = max(3, len(str(total)))
    start = str(first).zfill(width)
    fields = {
        "page": start,
        "start": start,
        "end": str(last).zfill(width),
        "stem": source.stem,
        "ext": ext,
    }
    parts = []
    try:
        for literal, key, spec, conversion in Formatter().parse(template):
            parts.append(literal)
            if key is not None:
                if key not in fields or spec or conversion:
                    raise PDFNixError(f"Unsupported field in --output-template: {key}")
                parts.append(fields[key])
    except ValueError as exc:
        raise PDFNixError("Invalid --output-template. Check the braces.") from exc
    name = "".join(parts)
    if any(c in name for c in ("/", "\\", ":", "\x00")) or not name.lower().endswith("." + ext):
        raise PDFNixError(
            f"Use a filename ending in .{ext} with no directories in --output-template."
        )
    return name


def _preflight(
    paths: list[Path], inputs: Sequence[Path], force: bool
) -> dict[Path, os.stat_result]:
    if not paths:
        raise PDFNixError("No output files to create.")
    parent = paths[0].parent
    if len(set(paths)) != len(paths) or any(path.parent != parent for path in paths):
        raise PDFNixError("Outputs must have unique names in one directory.")
    for ancestor in (parent, *parent.parents):
        if os.path.lexists(ancestor):
            if not ancestor.is_dir():
                raise PDFNixError(f"Expected an output directory: {ancestor}")
            break
    sources = [path.stat() for path in inputs] if force else []
    existing = {}
    for path in paths:
        try:
            identity = path.lstat()
        except FileNotFoundError:
            continue
        if not force:
            raise PDFNixError(
                f"Output already exists: {path}. Choose a new destination or use --force."
            )
        if not stat.S_ISREG(identity.st_mode):
            raise PDFNixError(f"Cannot replace a symlink, directory or special file: {path}")
        if any(os.path.samestat(identity, source) for source in sources):
            raise PDFNixError(f"Cannot replace an input file: {path}")
        existing[path] = identity
    return existing


def _publish(staged: list[Path], paths: list[Path], existing: dict[Path, os.stat_result]) -> None:
    """Keep backups for replacements until every member of the batch succeeds."""
    published: dict[Path, os.stat_result] = {}
    backups: dict[Path, Path] = {}
    try:
        for index, (temporary, target) in enumerate(zip(staged, paths, strict=True)):
            identity = temporary.stat()
            if target in existing:
                previous = existing[target]
                if not os.path.samestat(previous, target.lstat()):
                    raise PDFNixError(f"Output changed during processing: {target}")
                # Replacing a restricted file must not make it more widely readable.
                if os.name == "posix":
                    temporary.chmod(stat.S_IMODE(previous.st_mode) & 0o777)
                if len(paths) > 1:
                    backup = temporary.parent / f".backup-{index}"
                    shutil.copy2(target, backup)
                    backups[target] = backup
                current = target.lstat()
                if (
                    not os.path.samestat(previous, current)
                    or current.st_mtime_ns != previous.st_mtime_ns
                ):
                    raise PDFNixError(f"Output changed during processing: {target}")
                temporary.replace(target)
                published[target] = identity
                continue
            # Even with --force a file that appeared after planning is off limits.
            try:
                os.link(temporary, target)
            except OSError as exc:
                if exc.errno not in _NO_LINK:
                    raise
                with temporary.open("rb") as source, target.open("xb") as dest:
                    published[target] = os.fstat(dest.fileno())
                    shutil.copyfileobj(source, dest)
            else:
                published[target] = identity
    except BaseException:
        for target, identity in published.items():
            with suppress(OSError):
                if os.path.samestat(identity, target.lstat()):
                    if target in backups:
                        backups[target].replace(target)
                    else:
                        target.unlink()
        raise


@contextmanager
def stage_outputs(
    targets: Sequence[Path], *, inputs: Sequence[Path] = (), options: Options = DEFAULT_OPTIONS
) -> Iterator[list[Path]]:
    """Check all paths before writing. Previews yield no staging paths."""
    paths = [target.expanduser().absolute() for target in targets]
    existing = _preflight(paths, inputs, options.force)
    if options.dry_run:
        yield []
        return
    parent = paths[0].parent
    parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=parent, prefix=".pdfnix-") as directory:
        staged = [Path(directory) / path.name for path in paths]
        yield staged
        _publish(staged, paths, existing)


@contextmanager
def stage_pdf(output: Path, inputs: Sequence[Path], options: Options) -> Iterator[Path | None]:
    with stage_outputs([output], inputs=inputs, options=options) as staged:
        yield staged[0] if staged else None
