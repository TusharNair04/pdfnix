# Contributing to PDFNix

## Branches and reviews

Start a short-lived branch from current `develop`. Use a descriptive prefix such
as `feature/`, `fix/`, `docs/`, `chore/`, `test/`, `refactor/` or `ci/`. Keep commits
focused. Submit changes to `develop` through a pull request. Only the repository's
own `develop` branch can propose a release to `main`.

Both branches require a pull request, passing CI, an up-to-date branch and
resolved conversations. Direct pushes, force pushes and deletion are blocked
after initialization, including for the owner.

@TusharNair04 owns all paths. If you open a PR, wait for that account to
approve your current commit. The PDFNix owner review check is red until
approval and runs again on review or push. Other reviewers' approvals do
not replace the owner's approval. New commits require fresh approval.

GitHub prevents authors from approving their own PRs. When @TusharNair04
opens a PR, the owner can review the diff and use the review exception
to merge it after all checks pass. Use the exception only for your own PRs.

Use merge commits so the next branch retains its ancestors. After a release,
open a synchronization PR from `main` to `develop` when needed to include the
release merge in the next cycle. Preserve both long-lived branches. Create a
release tag only on a reviewed, merged commit on `main`.

The gate runs the branch policy, formatting, lint, type checks, package build
and tests on Linux, macOS and Windows. Reproduce failures with synthetic inputs.
Never include personal documents, passwords, private paths or tokens in a PR.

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
`src` first so changes are picked up immediately. CI also runs the suite against the
installed distribution on Linux, macOS and Windows.

## Making a change

- Put argument definitions in `src/pdfnix/cli.py`, `edit_cli.py` or
  `inspect_cli.py`. Share Typer options through `bindings.py` and handle common
  output in `terminal.py`. Keep PDF processing independent of Typer.
- Use `documents.open_pdf` for pikepdf inputs and `editing.edit_pages` for
  per-page transformations. Check both plain and protected PDFs when adding
  a writer. Close PDFium handles promptly when reading or rendering pages.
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
`pdfnix` in a terminal opens the menu. Check CI for each target platform before
publishing any release.
