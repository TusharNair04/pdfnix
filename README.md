# PDFNix

**All your PDF tools in one CLI. Fully local.**

## Page editing and marking

This preview is under review for PDFNix 1.0. Use Python 3.11 or newer. From a
checkout run `pipx install .` or `python -m pip install .` in a virtual environment.
Use `pdfnix --help` for the available commands.

```sh
pdfnix doctor
pdfnix info report.pdf --json
pdfnix split report.pdf --every 2 --dry-run
pdfnix extract report.pdf --pages 1,3 -o selected.pdf
pdfnix resize report.pdf --size A4
pdfnix watermark report.pdf --text DRAFT
```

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

See [CONTRIBUTING.md](CONTRIBUTING.md). Distributed under the [MIT license](LICENSE).
