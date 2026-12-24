# PDFNix changelog

## 1.0.2

- `images-to-pdf` adds every page of a multi-page TIFF. Earlier versions used only the
  first page without a warning.
- `images-to-pdf` copies JPEG photos into the PDF at their original quality. Earlier
  versions compressed them again. The new files can be larger, and `compress` reduces them.
  Location and camera details are still left out.
- `images-to-pdf` keeps color profiles, so photos from recent phones no longer look dull.
  Gray and black-and-white images take less space.
- `images-to-pdf` and `watermark --image` show 16-bit grayscale images correctly. They
  came out mostly or completely white.
- `images-to-pdf` names the file if an image is damaged.

## 1.0.1

- `compress` now reduces transparent images, images with a color profile and photos
  whose settings are written in a longer form. Version 1.0.0 skipped all of them, which
  could leave a file at its original size.
- `compress` leaves a damaged image as it is instead of failing.
- `watermark --image` turns photos upright, following their EXIF orientation.
- The selected row in the menu has its intended color.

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
