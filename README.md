# PDFNix

**All your PDF tools in one CLI. Fully local.**

Merge reports, extract matching pages, compress scans or process a whole
directory. Use the keyboard-driven menu or run commands from your shell.
Your documents stay on your computer.

![Terminal recording. PDFNix creates a sample PDF, extracts the pages that mention
"Invoice", then opens the menu and compresses the sample from 27 KB to 7 KB.](https://raw.githubusercontent.com/TusharNair04/pdfnix/main/docs/demo.gif)

## Install

Use Python 3.11 or newer on macOS, Linux or Windows. Install PDFNix in an isolated
environment with [pipx](https://pipx.pypa.io/).

```sh
pipx install pdfnix
```

You can also use `uv tool install pdfnix` or run `python -m pip install pdfnix` inside
a virtual environment. Installation downloads Python dependencies. All tools work
offline once installed. If the command is missing after installing with pipx, run
`pipx ensurepath` and restart the terminal.

To install from a checkout or the unpacked source ZIP, run `pipx install .` in the
folder containing `pyproject.toml`.

## Quick start

Run PDFNix without arguments to open the interactive terminal interface (TUI).

```sh
pdfnix
```

Press **Ctrl+O** to choose a file or **Q** to quit. To explore with a sample,
type **demo**, press **Enter**, then **Ctrl+R**. Confirm the destination with
**Enter** and press **O** to work with the new PDF.

You can also run the same tools from the command line. In a writable folder,
try this complete workflow.

```sh
pdfnix --version
pdfnix doctor
pdfnix demo
pdfnix search pdfnix-demo.pdf Invoice --format pages
pdfnix extract pdfnix-demo.pdf --contains Invoice -o invoices.pdf
pdfnix check invoices.pdf --json
pdfnix tui pdfnix-demo.pdf
```

The search prints `1,3`. The extracted PDF contains those two pages. The demo
also includes an embedded RGB image for testing compression and image export.
Choose another sample filename with `pdfnix demo -o example.pdf`.

The executable and Python module share the same interface. Use `python -m pdfnix`
inside the environment where PDFNix is installed. Running without arguments
prints help when input or output is redirected.

## Command options

Use `-h` or `--help` for grouped help, and `pdfnix COMMAND -h` for individual options.
The following flags work before or after a subcommand.

| Flag | Effect |
| --- | --- |
| `--json` | Emit a single JSON record for scripting |
| `--quiet`, `-q` | Suppress progress and file creation messages |
| `--verbose`, `-v` | Report the configuration path and timing on stderr |
| `--debug` | Include a traceback on processing failures |
| `--no-color` | Disable color, including help and usage errors |
| `--no-progress` | Disable terminal progress bars |
| `--dry-run` | Check inputs, page selections and destinations without writing |
| `--force` | Allow replacement of existing output files |
| `--ask-password` | Read the input PDF password from a hidden terminal prompt |
| `--config PATH` | Use a particular TOML preferences file |

`--version` (`-V`), `--show-completion` and `--install-completion` run at the top level.
Multi-page and multi-file operations show progress on interactive stderr.
Use `--quiet` or `--verbose` individually. JSON mode suppresses progress and human
diagnostics and keeps requested data visible even with `--quiet`.

## Interactive terminal interface

Both `pdfnix` and `pdfnix tui` open the same menu of 30 tools. Use
`pdfnix tui PATH` to fill compatible inputs with a PDF or image, or to start
browsing a folder. Relative output paths start where you launched the TUI.

```sh
pdfnix
pdfnix tui report.pdf
pdfnix tui ~/Documents --dry-run
```

For a first edit, open `pdfnix tui report.pdf`, type `rotate` and press
**Enter**. Move down to **Pages**, press **Enter**, clear the default with
**Ctrl+U**, type `even` and press **Enter** again. **Ctrl+P** previews the
destination. Return to the form with **Esc**. **Ctrl+R** opens a review of
the operation. Check the settings and output path, then press **Enter** to
write the file or **Esc** to cancel.

| Key | Action |
| --- | --- |
| Type a name | Filter tools or the current folder |
| ↑ / ↓ or Tab / Shift+Tab | Move between rows |
| Enter | Open a tool, edit a field, select a file or confirm a review |
| ← / → | Cycle through choices and switches |
| Ctrl+O | Choose a starting source from the menu, or browse for a path in a form |
| Space | Mark files in order for merge or images-to-pdf |
| Ctrl+E | Type a path manually while its field is selected |
| Ctrl+L | Reset the selected field |
| Ctrl+P | Check settings and preview destinations without writing |
| Ctrl+R | Run a read-only tool or review changes before writing |
| Page Up / Page Down | Scroll long lists and results |
| M / O | From results, return to the menu or use a single output PDF as the next input |
| Esc | Cancel editing, clear a filter or go back |
| Q | Quit from the unfiltered menu, a form or the results screen |

For multiple inputs, mark files with **Space** and select **Use selected
files** at the top of the list. The numbers next to filenames show the order.
The file picker hides dotfiles. Use **Ctrl+E** on a path field for hidden files.

Passwords are masked and passed directly to the command in memory. Successful
runs clear the password fields. **Replace existing** starts off unless you launch
with `--force`. A session started with `--dry-run` cannot write files. Previews
show planned operations and paths. Use `to-images` to see rendered pages.

The TUI requires interactive input and output. For scripts and `--json`, use
the individual commands below. The TUI respects `--config`, `--no-color` and
`--no-progress`.

## CLI usage

### File handling

By default each output must be new. Preview a replacement before writing it.

```sh
pdfnix rotate report.pdf --pages even -o revised.pdf --force --dry-run
pdfnix rotate report.pdf --pages even -o revised.pdf --force
```

`--force` refuses inputs, hard links to inputs, symbolic links, directories and
special files. The CLI checks every planned destination and stages a batch before
publishing. It keeps temporary backups of replaced files for batch rollback.
Allow enough space for the batch and backups. On filesystems without hard links,
a new file is copied into an exclusively created destination. Wait for the command
to finish before reading it. A preview checks the planned operation without
writing files. It cannot predict failures such as running out of disk space.

### Scripting

A successful command returns 0. Processing errors return 1, and syntax errors
return 2. In JSON mode, results go to stdout and errors go to stderr. A failed
`doctor` or `batch check` returns 1 with its diagnostic report on stdout.
`check` also returns 1 for structural warnings and sends the JSON report to
stdout when it could open the file. Missing optional programs are informational.

```sh
pdfnix --json split input.pdf --every 5 -o chunks --dry-run
```

For a five-page input, the preview has this shape.

```json
{
  "ok": true,
  "command": "split",
  "dry_run": true,
  "outputs": ["/work/chunks/pages-001-005.pdf"]
}
```

`info --json` includes the file path, byte size, integer page count, PDF version,
encryption flag and available XMP fields.

## Examples

Run `pdfnix COMMAND --help` for command-specific options.

### Inspect and edit

```sh
pdfnix info input.pdf
pdfnix merge a.pdf b.pdf c.pdf -o merged.pdf
pdfnix remove input.pdf --pages "2,4-6" -o cleaned.pdf
pdfnix extract input.pdf --pages "1-3,8" -o excerpt.pdf
pdfnix reorder input.pdf --pages "3,1,1,2,4-10" -o reordered.pdf
pdfnix rotate input.pdf --pages "2,4-6" --degrees 90 -o rotated.pdf
pdfnix split input.pdf -o split
pdfnix split input.pdf -o chunks --every 10
pdfnix insert report.pdf appendix.pdf --after 5 -o expanded.pdf
pdfnix replace report.pdf --pages 2-4 --with updated.pdf -o revised.pdf
pdfnix reverse input.pdf -o reversed.pdf
pdfnix crop input.pdf --margin 10mm -o cropped.pdf
pdfnix resize input.pdf --size A4 --fit -o resized.pdf
```

`insert` appends by default. Use `--after 0` to prepend, `--before N` to insert
before a page, or `--pages` to select pages from the second PDF. `replace` takes
one contiguous range and can replace it with any number of pages. Select those
pages with `--source-pages`.

`crop` accepts a single margin or four in top, right, bottom, left order, such
as `--margin 5mm,0,10mm,0`. Measurements accept pt (default), mm, cm and in.
`resize` centers the visible content and keeps its proportions by default.
Use `--stretch` to fill the page or `--landscape` for horizontal paper.
Sizes include A3, A4, A5, Letter, Legal, Tabloid and dimensions like `210x297mm`.
Both commands accept `--pages`.

Copied pages keep their form fields and the links between them. `merge` also keeps the
bookmarks of every input. If two documents use the same field name, the later field is
renamed, for example from `total` to `total+1`. Scripts that calculate values still use
the original names, so check calculations after merging or inserting forms.

Removing or replacing pages also deletes their form fields, bookmarks and accessibility
tags. A form calculation stops working if it relies on a field that is no longer
in the file.

Check bookmarks, links and interactive forms after copying or resizing pages.
Document-level features such as attachments and accessibility tags may be lost when
copying pages from another PDF.
**Cropping hides content and leaves it in the file.** Attachments and fill patterns
shared between pages can still retain information after pages are removed. Use
dedicated redaction software for confidential material.

### Find and export text

```sh
pdfnix to-text report.pdf --pages 1-3
pdfnix to-text report.pdf -o report.txt
pdfnix search report.pdf 'Invoice' --format pages
pdfnix search archive 'invoice' --ignore-case --recursive --json
pdfnix extract report.pdf --contains 'invoice' -i -o invoices.pdf
```

These commands use the PDF's existing text layer. Image-only scans need OCR
first. `to-text` separates pages with a form feed and writes UTF-8 files.
Without `-o`, `--json` returns a list of page numbers and text under `pages`.
`search` finds literal text and prints an excerpt for each matching page.
For a single file, `--format pages` prints a selection such as `1,3,7`.
Combine `extract --contains` with `--pages` to search within a selection.
If no page matches, `search` succeeds with no results and `extract` exits with
status 1 without creating a file.

### Check, compare and edit metadata

```sh
pdfnix check report.pdf --json
pdfnix compare original.pdf revised.pdf --mode both --dpi 96 --json
pdfnix metadata show report.pdf
pdfnix metadata set report.pdf --title 'Annual report' --author 'Team' -o titled.pdf
pdfnix metadata clear titled.pdf -o cleared.pdf
```

`check` checks syntax and reports structural warnings. `compare` compares pages
at the same position by extracted text, rendered pixels or both (the default).
Use `--mode text` or `--mode visual` to run a single comparison. A completed
comparison exits with status 0 even when differences exist. In JSON, inspect
`equal`, `text_changes`, `visual_changes`, `added` and `removed`. Extra pages at
the end of either file count as added or removed.

`metadata set` updates the document information dictionary and XMP. It accepts
title, author, subject, keywords, creator and producer. `metadata clear` removes
these document-level metadata containers. Embedded files, images and annotations
can still contain identifying information.

### Watermark and number pages

```sh
pdfnix watermark report.pdf --text DRAFT --angle 35 --opacity 0.2 -o draft.pdf
pdfnix watermark report.pdf --image logo.png --position top-right -o branded.pdf
pdfnix number report.pdf --pages 2- --start 0 --format 'Page {page} of {total}' -o numbered.pdf
```

`--start` sets the number for the first page of the document. The example skips
the cover and prints 1 on page 2. `{total}` counts the entire document, including
skipped pages. The default positions are center for watermarks and bottom-center
for numbers. Both accept `--position`, `--pages` and `--font-size` for text.
Text marks use single-line Windows-1252 characters. For other scripts, use an
image watermark. PNG transparency is supported, and photos are turned upright.

### Convert

```sh
pdfnix to-images input.pdf -o pages --dpi 200
pdfnix to-images input.pdf -o selected --pages "1-3,7" --dpi 300
pdfnix to-images input.pdf -o photos --format jpg --quality 90
pdfnix extract-images input.pdf -o originals --pages 1-3
pdfnix images-to-pdf page1.png page2.png page3.jpg -o images.pdf
```

`to-images` renders whole pages. `extract-images` exports embedded image
objects as native-resolution PNGs, including images inside forms. A reused
object appears once per selected page. Inline images are skipped. Photos that
`images-to-pdf` turned upright are exported the way the camera stored them, which can be
sideways.

Rendered files use the original page numbers, such as `page-003.png`.
Customize output filenames for both `split` and `to-images` with `--output-template`.

```sh
pdfnix split input.pdf --every 3 --output-template "{stem}-{start}-{end}.{ext}"
pdfnix to-images input.pdf --pages even --output-template "{stem}-{page}.{ext}"
```

`{stem}` is the input name without its extension. `{page}` and `{start}` are the first
page in a chunk and `{end}` is the last. Numbers are padded to at least three digits.
Use `{ext}` for the output extension. Each name must be unique, stay within the
chosen directory and end with the correct extension.

Image inputs include PNG, JPEG, WebP and TIFF. Each image becomes one PDF page, and a
multi-page TIFF adds all of its pages. Animations contribute their first frame. Photos are
turned upright using their EXIF orientation. Transparent areas are flattened onto white.

JPEG photos are copied without losing quality, and their location and camera details are
left out. CMYK and other unusual JPEGs are converted to RGB at high quality. Other formats are
stored without lossy compression, so large images can produce large files. Use `compress`
to shrink the result. Images with 16 bits per color are reduced to 8.

### Compress a PDF

```sh
pdfnix compress report.pdf --preset lossless -o archive.pdf
pdfnix compress report.pdf --preset email --target-size 2MB -o small.pdf --json
pdfnix compress scans.pdf --dpi 120 --quality 75 --grayscale -o scans-small.pdf
```

| Preset | Image resolution limit (DPI) | JPEG quality |
| --- | ---: | ---: |
| `lossless` | Original | Original |
| `print` | 300 | 90 |
| `balanced` (default) | 150 | 80 |
| `email` | 120 | 70 |
| `maximum` | 72 | 50 |

Use `lossless` to recompress streams without re-encoding images. Other presets
can reduce image quality. They keep text and vector graphics and operate on
8-bit RGB and grayscale images, including transparent images and those with a color
profile. CMYK, indexed-color, JPEG 2000 and black-and-white images are left as they are,
and so are damaged images. `--grayscale` affects eligible images only. The DPI limit
uses the longest edge of the largest page using each image. Override preset values
with `--dpi` and `--quality` for lossy compression.

`--target-size` is best effort. The command tries lossless compression first
unless grayscale conversion is requested. Lossy presets can then try lower
resolutions and quality settings. An unreachable target still produces the
smallest result found and exits successfully. Check `target_met` and
`output_bytes` in JSON when enforcing an upload limit.

### Process a directory

```sh
pdfnix batch check inbox --recursive --json
pdfnix batch compress inbox --preset email -o out --dry-run
pdfnix batch compress inbox --preset email -o out --skip-existing
pdfnix batch rotate inbox --degrees 90 --pages even -o rotated
pdfnix batch to-text inbox -o texts
```

`batch` also supports `info`, `optimize` and `reverse`. It processes PDFs
sequentially in sorted path order. `batch check` reports every file, including
unreadable inputs. Writers stage all results before publishing them. If a
file fails during processing, existing destinations remain unchanged.

By default, writers use a directory named `batch-OPERATION`. With `--recursive`,
the output directory is excluded from the input scan when it sits inside the
source. Outputs share one directory, so duplicate destination names cause an
error. Choose `--skip-existing` to leave existing files alone or `--force` to
replace them.

### Optimize and protect

```sh
pdfnix optimize input.pdf -o optimized.pdf
pdfnix optimize input.pdf -o web.pdf --linearize
pdfnix encrypt input.pdf -o protected.pdf
pdfnix decrypt protected.pdf -o unlocked.pdf
```

`optimize` recompresses PDF streams without downsampling images. The file may grow,
especially with `--linearize` for progressive loading.

Use `pdfnix --ask-password info protected.pdf` to avoid putting an input
password in shell history. PDF readers also accept `--password` (`-p`). `merge` uses one password across all protected
inputs and accepts a mix of protected and plain PDFs. `encrypt` takes the new
password via `-p` and accepts `--input-password` for an already encrypted source.
`encrypt` and `decrypt` prompt with hidden input when the password is omitted.
JSON mode never prompts. Passwords on the command line can appear in history
and process listings. Keep them out of your preferences file.

`remove`, `rotate`, `reverse`, `crop`, `resize`, `watermark`, `number`, `metadata`,
`compress` and `optimize` retain the original encryption. `insert` and `replace`
keep the base document's encryption. When only the second input is protected,
they apply the same policy as `merge`, `extract`, `split` and `reorder`.
Those commands use the supplied password for both user and owner access when
copying protected inputs. Original permissions and separate owner passwords
do not carry over. `decrypt` creates a plain PDF. Exported text and images are
always unencrypted.

## Page selections

Page numbers start at 1. Quote page selections to prevent shell expansion.

| Selection | Meaning |
| --- | --- |
| `1` | First page |
| `1-5` | Pages 1 through 5, inclusive |
| `5-1` | Pages 5 through 1, in reverse |
| `1,3,7` | Individual pages |
| `1-3,7,10-12` | Mixed selection |
| `5-` | Page 5 through the end |
| `-5` | First five pages |
| `all` or `*` | All pages |
| `first,last` | First and last pages |
| `last-2` | Third page from the end |
| `odd` or `even` | Odd or even page numbers |
| `1-10:2` | Pages 1, 3, 5, 7 and 9 |
| `!3,5` | All pages except 3 and 5 |
| `1-10,!even` | Only odd pages among the first ten |

`extract` and `reorder` preserve both order and duplicates. `remove`, `rotate` and
`to-images` process each selected page once.

A leading `!` excludes the entire comma-separated list. After an inclusion,
prefix each exclusion with `!`. In shells with history expansion, use single
quotes around expressions containing `!`.

## Preferences

```sh
pdfnix config path
pdfnix config init
pdfnix config set rendering.dpi 300
pdfnix config set general.progress false
pdfnix config list
pdfnix config reset --dry-run
```

The path is selected by `--config`, then `PDFNIX_CONFIG`, then the platform
configuration directory (`XDG_CONFIG_HOME`, `APPDATA` or `~/.config`) followed by
`pdfnix/config.toml`. No file is created on first use. Command options override
file preferences, which override the built-in defaults below.

```toml
[general]
color = true
progress = true

[rendering]
dpi = 200
format = "png"
jpeg_quality = 92

[images]
dpi = 150

[split]
every = 1
```

`rendering` controls `to-images`, and `images.dpi` controls `images-to-pdf`.
DPI ranges from 36 to 1200, JPEG quality from 1 to 100 and chunk size starts at 1.
`config init` creates a new file. `config set` and `config reset` rewrite the
preferences file in standard TOML format, including defaults and dropping comments.
Unknown keys are rejected. Overwrite permission is always per command.

## Shell completion

```sh
pdfnix --show-completion
pdfnix --install-completion --dry-run
pdfnix --install-completion
```

The CLI uses `SHELL` or a platform default. Override with `PDFNIX_SHELL`
set to `bash`, `zsh`, `fish`, `powershell` or `pwsh`. Installation updates the
appropriate completion file or shell profile. Restart your shell afterward.

## Development

See [CONTRIBUTING.md](https://github.com/TusharNair04/pdfnix/blob/main/CONTRIBUTING.md) for setup, tests and release builds.
The [changelog](https://github.com/TusharNair04/pdfnix/blob/main/CHANGELOG.md) lists the changes in each version.
The project uses Typer, Rich, prompt-toolkit, pikepdf, pypdfium2 and Pillow.

Released under the [MIT license](https://github.com/TusharNair04/pdfnix/blob/main/LICENSE).
