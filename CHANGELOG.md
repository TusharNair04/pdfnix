# PDFNix changelog

## 1.0.0

The first public release.

- Run `pdfnix` in a terminal to browse 30 tools. Use `pdfnix tui [PATH]` to
  start with a file or directory, or run individual commands in scripts.
- Merge, split, extract, insert and reorder pages. Form fields and links between the
  copied pages keep working, and `merge` keeps the bookmarks of every input.
- Leave the images, form values and tags of other pages out of the saved file when
  extracting or removing pages. The README describes what can remain.
- Edit pages, convert images, compress PDFs, add watermarks and page numbers,
  search text, compare documents and process folders locally.
- Create a four-page practice document with `pdfnix demo` to try text search
  and image extraction.
- Preview changes with `--dry-run`, use `--json` for structured output and
  manage preferences with `pdfnix config`.
