# Contributing to PDFNix

## Branches and reviews

`main` is the only long-lived branch. Fork the repository or create a short-lived
branch from `main`, keep your commits focused and open a pull request against `main`.
You can name the branch anything. Prefixes such as `fix/` and `docs/` are welcome.

@TusharNair04 reviews and merges pull requests. A pull request is ready to merge when
the PDFNix gate passes, its conversations are resolved and it is up to date with `main`.

The gate runs formatting, lint, type checks, the package build and tests on Linux and
Windows. The macOS tests run after merging, because GitHub's macOS runners can take
hours to become available. Maintainers can start them for any branch from the Actions tab.

Reproduce failures with synthetic inputs. Never include personal documents, passwords,
private paths or tokens in a pull request.

Releases are tagged commits on `main`.

## Development setup

Use Python 3.11 or newer. From a checkout, create an isolated environment.

```sh
python -m venv .venv
```

Activate it with `source .venv/bin/activate` on macOS and Linux or
`.\.venv\Scripts\Activate.ps1` in Windows PowerShell. Install the project and run the checks.

```sh
python -m pip install -e ".[dev]"
pdfnix --help
python -m pytest -q
ruff format --check src tests scripts
ruff check src tests scripts
pyright
```

Run `ruff format src tests scripts` to apply formatting. The local pytest configuration puts
`src` first so changes are picked up immediately. CI runs the suite against the
installed distribution.

## Making a change

- Put argument definitions in `src/pdfnix/cli.py`, `edit_cli.py` or
  `inspect_cli.py`. Share Typer options through `bindings.py` and handle common
  output in `terminal.py`. Keep PDF processing independent of Typer.
- Use `documents.open_pdf` for pikepdf inputs and `editing.edit_pages` for
  per-page transformations. Check both plain and protected PDFs when adding
  a writer. Close PDFium handles promptly when reading or rendering pages.
- Drop pages with `cleanup.delete_pages`. Call `cleanup.isolate_pages` before copying
  pages to another PDF and `cleanup.adopt_fields` afterwards. They keep forms and links
  working, and keep data from the other pages out of the saved file.
- The interactive menu builds its forms from Typer parameters. Check field
  choices and write detection in `tui_tools.py` when adding commands. Keep
  keyboard handling in `tui.py` and rendering in `tui_view.py`. Use the pipe
  input examples in `tests/test_tui.py` to exercise the actual key bindings.
- Reuse `pages.parse_pages` for selections and `files.stage_pdf` or
  `files.stage_outputs` for writes. Pass the resolved input paths and per-run
  `Options` so previews and input protection work with every command.
- Test both human and JSON output. Keep progress callbacks optional. Use temporary
  config paths or the existing pytest fixture when exercising preference changes.
- Raise `PDFNixError` when input is invalid. The CLI handles expected failures on stderr.
- Keep processing offline. Generate test inputs in a temporary directory, using
  the fixtures in `tests/conftest.py` as examples. Never include private documents
  or real passwords in tests, issues or logs.
- Add a regression test for bug fixes. Verify the saved PDF or image as well as the
  command exit status. Update the README for changes to commands or file behavior.

## Pull requests and bug reports

Include the use case, a minimal reproduction, the OS and Python version, expected
and observed results, and checks run. For changes to file handling, describe what
happens if the operation fails or the destination already exists.

## Build a local release

The version lives in `src/pdfnix/__init__.py`. Update the changelog and the
wheel example in the README when changing it. After the checks above, run
`python scripts/release.py` from the checkout. The build prepares four files
in `dist/` without publishing them.

- The wheel installs the CLI and TUI.
- The source distribution supports rebuilding the Python package.
- The source ZIP extracts to `PDFNix/` and includes tests, CI and release tooling.
- `SHA256SUMS` records checksums for the three artifacts.

From `dist/`, run `shasum -a 256 -c SHA256SUMS` on macOS or
`sha256sum --check SHA256SUMS` on Linux. On Windows, compare the output of
`Get-FileHash -Algorithm SHA256` for each artifact with the manifest.

Install the wheel in a fresh virtual environment. Run `python -m pip check` and
`python -m pytest -o pythonpath= -q` from the checkout using that environment.
From a new working directory, verify `pdfnix --version`, `python -m pdfnix --help`,
`pdfnix doctor --json` and the README quick start. Confirm that launching
`pdfnix` in a terminal opens the menu. Before publishing a release, check that the
PDFNix macOS workflow passed for the same commit. Rerun it if it was cancelled.
