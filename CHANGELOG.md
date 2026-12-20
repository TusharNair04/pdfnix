# PDFNix changelog

## 1.0.0

- Renamed the distribution, Python package and executable to `pdfnix`. The
  application displays its name as PDFNix. All 29 existing tools remain available.
- Run `pdfnix` in a terminal to start the interactive menu. Redirected sessions
  get command help. The explicit `pdfnix tui [PATH]` entry point remains available.
- Added `pdfnix demo` to create a four-page practice document with searchable
  text and an embedded image. The menu now offers 30 tools.
- Added a read-only fallback for previous preferences. Run `pdfnix config init`
  to copy the effective settings into the new configuration file.
- Updated shell completion and environment variables to `PDFNIX_SHELL` and
  `PDFNIX_CONFIG`. See the README for migration steps.
- Added a local release build with a wheel, source distribution, project ZIP and
  checksums.

## Earlier versions

- 0.5.0 introduced the keyboard-driven interface with previews and confirmation.
- 0.4.0 added page editing, compression, text search, image extraction, marking,
  metadata management, document checks, comparison and batch operations.
- 0.3.0 added configuration, JSON output, progress and safer file handling.
- 0.2.0 introduced the installable package and automated test suite.
