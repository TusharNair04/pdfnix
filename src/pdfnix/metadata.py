"""Manage the PDF document information dictionary and catalog XMP metadata."""

from pathlib import Path

from .documents import open_pdf
from .errors import PDFNixError
from .files import DEFAULT_OPTIONS, Options, input_file, stage_pdf

FIELDS = {
    "title": ("Title", "dc:title"),
    "author": ("Author", "dc:creator"),
    "subject": ("Subject", "dc:description"),
    "keywords": ("Keywords", "pdf:Keywords"),
    "creator": ("Creator", "xmp:CreatorTool"),
    "producer": ("Producer", "pdf:Producer"),
}


def show(source: Path, *, options: Options = DEFAULT_OPTIONS) -> dict[str, str]:
    with open_pdf(input_file(source), options.password) as doc:
        metadata = {str(key).lstrip("/"): str(value) for key, value in doc.docinfo.items()}
        if "/Metadata" in doc.Root:
            xmp = doc.open_metadata(set_pikepdf_as_editor=False, update_docinfo=False)
            for _, (key, tag) in FIELDS.items():
                if tag in xmp:
                    value = xmp[tag]
                    metadata[key] = (
                        ", ".join(map(str, value)) if isinstance(value, list) else str(value)
                    )
        return metadata


def update(
    source: Path,
    output: Path,
    fields: dict[str, str],
    *,
    clear: bool = False,
    options: Options = DEFAULT_OPTIONS,
) -> None:
    if clear and fields:
        raise PDFNixError("Use metadata set to specify new fields.")
    if not clear and (not fields or set(fields) - FIELDS.keys()):
        raise PDFNixError("Provide at least one supported metadata field.")
    path = input_file(source)
    with open_pdf(path, options.password) as doc, stage_pdf(output, [path], options) as target:
        if clear:
            if "/Metadata" in doc.Root:
                del doc.Root["/Metadata"]
            if "/Info" in doc.trailer:
                del doc.trailer["/Info"]
        else:
            with doc.open_metadata(set_pikepdf_as_editor=False, update_docinfo=False) as xmp:
                for name, value in fields.items():
                    key, tag = FIELDS[name]
                    doc.docinfo["/" + key] = value
                    xmp[tag] = [value] if name == "author" else value
        if target:
            doc.save(target, encryption=doc.is_encrypted, fix_metadata_version=False)
