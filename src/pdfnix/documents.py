"""Operations on PDF documents. Paths are published only after a successful save."""

from collections.abc import Sequence
from contextlib import ExitStack
from pathlib import Path

import pikepdf

from .errors import PDFNixError
from .files import DEFAULT_OPTIONS, Options, input_file, output_name, stage_outputs, stage_pdf
from .pages import parse_pages


def open_pdf(path: Path, password: str | None) -> pikepdf.Pdf:
    # A single password can be used for a mixture of locked and plain merge inputs.
    try:
        return pikepdf.Pdf.open(path)
    except pikepdf.PasswordError:
        if password is None:
            raise
        return pikepdf.Pdf.open(path, password=password)


def copy_protection(encrypted: bool, options: Options) -> pikepdf.Encryption | bool:
    """A new document cannot inherit the source's encryption dictionary."""
    if not encrypted:
        return False
    if not options.password:
        raise PDFNixError("Provide --password to protect copied pages or decrypt the input first.")
    return pikepdf.Encryption(user=options.password, owner=options.password, R=6)


def info(input_pdf: Path, password: str | None = None) -> dict[str, str]:
    with open_pdf(input_file(input_pdf), password) as pdf:
        properties = {
            "Pages": str(len(pdf.pages)),
            "PDF version": str(pdf.pdf_version),
            "Encrypted": "yes" if pdf.is_encrypted else "no",
        }
        try:
            with pdf.open_metadata() as metadata:
                for key in (
                    "dc:title",
                    "dc:creator",
                    "dc:description",
                    "pdf:Producer",
                    "xmp:CreatorTool",
                ):
                    if key in metadata and metadata[key]:
                        properties[key] = str(metadata[key])
        except (ValueError, SyntaxError, pikepdf.PdfError):
            properties["Metadata"] = "Could not read XMP metadata"
    return properties


def merge(inputs: Sequence[Path], output: Path, *, options: Options = DEFAULT_OPTIONS) -> None:
    if len(inputs) < 2:
        raise PDFNixError("Provide at least two PDFs to merge.")
    paths = [input_file(path) for path in inputs]
    with (
        stage_pdf(output, paths, options) as target,
        pikepdf.Pdf.new() as out,
        ExitStack() as stack,
    ):
        protected = False
        for number, path in enumerate(paths, 1):
            src = stack.enter_context(open_pdf(path, options.password))
            protected |= src.is_encrypted
            if target:
                out.pages.extend(src.pages)
                options.advance(number, len(paths))
        encryption = copy_protection(protected, options)
        if target:
            out.remove_unreferenced_resources()
            out.save(target, encryption=encryption)


def copy_pages(
    input_pdf: Path, pages: str, output: Path, *, options: Options = DEFAULT_OPTIONS
) -> None:
    """Extract and reorder have identical ordering and duplication semantics."""
    path = input_file(input_pdf)
    with open_pdf(path, options.password) as src:
        indices = parse_pages(pages, len(src.pages))
        encryption = copy_protection(src.is_encrypted, options)
        with stage_pdf(output, [path], options) as target, pikepdf.Pdf.new() as out:
            if target:
                for number, index in enumerate(indices, 1):
                    out.pages.append(src.pages[index])
                    options.advance(number, len(indices))
                # Pages can share one resource dictionary that lists every image in the source.
                out.remove_unreferenced_resources()
                out.save(target, encryption=encryption)


def _prune_bookmarks(items: list[pikepdf.OutlineItem], removed: set[tuple[int, int]]) -> None:
    """Drop direct references to deleted pages, promoting surviving children."""
    kept = []
    for item in items:
        _prune_bookmarks(item.children, removed)
        destination = item.destination
        if item.action is not None and item.action.get("/S") == pikepdf.Name.GoTo:
            destination = item.action.get("/D")
        if (
            isinstance(destination, pikepdf.Array)
            and len(destination)
            and getattr(destination[0], "objgen", None) in removed
        ):
            kept.extend(item.children)
        else:
            kept.append(item)
    items[:] = kept


def delete_pages(pdf: pikepdf.Pdf, indices: list[int], options: Options) -> None:
    """Remove page references and their direct bookmarks before a save or splice."""
    if "/Outlines" in pdf.Root:
        removed = {pdf.pages[i].obj.objgen for i in indices}
        with pdf.open_outline(max_depth=256) as outline:
            _prune_bookmarks(outline.root, removed)
    for number, index in enumerate(sorted(indices, reverse=True), 1):
        del pdf.pages[index]
        options.advance(number, len(indices))


def remove_pages(
    input_pdf: Path, pages: str, output: Path, *, options: Options = DEFAULT_OPTIONS
) -> None:
    path = input_file(input_pdf)
    with open_pdf(path, options.password) as pdf, stage_pdf(output, [path], options) as target:
        indices = parse_pages(pages, len(pdf.pages), allow_duplicates=False)
        if len(indices) == len(pdf.pages):
            raise PDFNixError("Refusing to remove every page from the document.")
        if not target:
            return
        delete_pages(pdf, indices, options)
        pdf.save(target, encryption=pdf.is_encrypted)


def split(
    input_pdf: Path,
    out_dir: Path,
    every: int = 1,
    *,
    template: str | None = None,
    options: Options = DEFAULT_OPTIONS,
) -> list[Path]:
    if every < 1:
        raise PDFNixError("Pages per file must be at least one.")
    path = input_file(input_pdf)
    with open_pdf(path, options.password) as src:
        total = len(src.pages)
        if template is None:
            template = "page-{page}.{ext}" if every == 1 else "pages-{start}-{end}.{ext}"
        chunks = [(i, min(i + every, total)) for i in range(0, total, every)]
        outputs = [
            out_dir / output_name(template, path, "pdf", total, start + 1, end)
            for start, end in chunks
        ]
        encryption = copy_protection(src.is_encrypted, options)
        with stage_outputs(outputs, inputs=[path], options=options) as targets:
            for index, target in enumerate(targets):
                start, end = chunks[index]
                with pikepdf.Pdf.new() as out:
                    out.pages.extend(src.pages[start:end])
                    out.remove_unreferenced_resources()
                    out.save(target, encryption=encryption)
                options.advance(index + 1, len(targets))
    return outputs


def rotate(
    input_pdf: Path, pages: str, degrees: int, output: Path, *, options: Options = DEFAULT_OPTIONS
) -> None:
    if degrees not in {90, 180, 270}:
        raise PDFNixError("--degrees must be 90, 180 or 270.")
    path = input_file(input_pdf)
    with open_pdf(path, options.password) as pdf, stage_pdf(output, [path], options) as target:
        indices = parse_pages(pages, len(pdf.pages), allow_duplicates=False)
        if target:
            for number, index in enumerate(indices, 1):
                pdf.pages[index].rotate(degrees, relative=True)
                options.advance(number, len(indices))
            pdf.save(target, encryption=pdf.is_encrypted)


def optimize(
    input_pdf: Path, output: Path, *, linearize: bool = False, options: Options = DEFAULT_OPTIONS
) -> None:
    path = input_file(input_pdf)
    with open_pdf(path, options.password) as pdf, stage_pdf(output, [path], options) as target:
        if not target:
            return
        pdf.remove_unreferenced_resources()
        pdf.save(
            target,
            compress_streams=True,
            recompress_flate=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            linearize=linearize,
            encryption=pdf.is_encrypted,
        )


def decrypt(
    input_pdf: Path, password: str, output: Path, *, options: Options = DEFAULT_OPTIONS
) -> None:
    path = input_file(input_pdf)
    with open_pdf(path, password) as pdf, stage_pdf(output, [path], options) as target:
        if target:
            pdf.save(target)


def encrypt(
    input_pdf: Path,
    user_password: str,
    owner_password: str | None,
    output: Path,
    *,
    options: Options = DEFAULT_OPTIONS,
) -> None:
    if not user_password and not options.dry_run:
        raise PDFNixError("A non-empty password is required.")
    path = input_file(input_pdf)
    with open_pdf(path, options.password) as pdf, stage_pdf(output, [path], options) as target:
        if target:
            pdf.save(
                target,
                encryption=pikepdf.Encryption(
                    user=user_password, owner=owner_password or user_password, R=6
                ),
            )
