"""Build PDFNix locally. This command never publishes or uploads artifacts."""

import hashlib
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"


def source_zip(sdist: Path, target: Path) -> None:
    """Start with Hatch's source set, then add the checkout-only files."""
    with tarfile.open(sdist) as archive, ZipFile(target, "w") as bundle:

        def add(name: str, data: bytes) -> None:
            entry = ZipInfo(f"PDFNix/{name}")
            entry.external_attr = 0o100644 << 16
            bundle.writestr(entry, data, compress_type=ZIP_DEFLATED)

        for member in archive:
            if not member.isfile():
                continue
            name = member.name.split("/", 1)[1]
            if name == "PKG-INFO":
                continue
            stream = archive.extractfile(member)
            if stream is None:
                raise ValueError(f"Missing file in source distribution: {name}")
            with stream:
                add(name, stream.read())
        for name in (
            ".github/CODEOWNERS",
            ".github/pull_request_template.md",
            ".github/workflows/ci.yml",
            ".github/workflows/macos.yml",
            ".github/workflows/release.yml",
            "scripts/release.py",
        ):
            add(name, (ROOT / name).read_bytes())


def main() -> None:
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DIST) as directory:
        stage = Path(directory)
        subprocess.run(
            [sys.executable, "-m", "hatchling", "build", "-d", directory], cwd=ROOT, check=True
        )
        (sdist,) = stage.glob("pdfnix-*.tar.gz")
        (wheel,) = stage.glob("pdfnix-*.whl")
        version = sdist.name.removeprefix("pdfnix-").removesuffix(".tar.gz")
        if not wheel.name.startswith(f"pdfnix-{version}-"):
            raise ValueError("Mismatched PDFNix distribution versions.")
        source = stage / f"PDFNix-{version}-source.zip"
        source_zip(sdist, source)
        files = [wheel, sdist, source]
        manifest = stage / "SHA256SUMS"
        with manifest.open("w", encoding="utf-8", newline="\n") as checksums:
            for path in files:
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                checksums.write(f"{digest}  {path.name}\n")
        for path in [*files, manifest]:
            print(path.replace(DIST / path.name))


if __name__ == "__main__":
    main()
