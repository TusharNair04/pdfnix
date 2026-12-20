import errno
import os
from pathlib import Path

import pikepdf
import pytest
from PIL import Image
from typer.testing import CliRunner

from pdfnix.cli import app
from pdfnix.errors import PDFNixError
from pdfnix.files import stage_outputs


def fails(*args: str | Path) -> str:
    result = CliRunner().invoke(app, list(map(str, args)))
    assert result.exit_code == 1, (result.output, result.exception)
    assert result.stdout == ""
    assert "Error:" in result.stderr
    assert "Traceback" not in result.stderr
    return result.stderr


@pytest.mark.parametrize(
    "args",
    [
        ("merge", "sample.pdf", "other.pdf"),
        ("merge", "other.pdf", "sample.pdf"),
        ("remove", "sample.pdf", "--pages", "1"),
        ("extract", "sample.pdf", "--pages", "1"),
        ("rotate", "sample.pdf"),
        ("reorder", "sample.pdf", "--pages", "2,1"),
        ("optimize", "sample.pdf"),
        ("encrypt", "sample.pdf", "-p", "example"),
    ],
)
def test_never_replace_input(document: Path, args: tuple[str, ...]) -> None:
    original = document.read_bytes()
    Path("other.pdf").write_bytes(original)
    assert "already exists" in fails(*args, "-o", document)
    assert document.read_bytes() == original


def test_image_input_is_protected() -> None:
    path = Path("photo.png")
    Image.new("RGB", (72, 72)).save(path)
    original = path.read_bytes()
    assert "already exists" in fails("images-to-pdf", path, "-o", path)
    assert path.read_bytes() == original


@pytest.mark.parametrize("command, suffix", [("split", "pdf"), ("to-images", "png")])
def test_preflight_every_path(document: Path, command: str, suffix: str) -> None:
    folder = Path("outputs")
    folder.mkdir()
    existing = folder / f"page-005.{suffix}"
    existing.write_bytes(b"untouched")
    assert existing.name in fails(command, document, "-o", folder)
    assert list(folder.iterdir()) == [existing]
    assert existing.read_bytes() == b"untouched"


def test_split_input_in_output_directory(document: Path) -> None:
    source = document.rename("page-002.pdf")
    original = source.read_bytes()
    assert "already exists" in fails("split", source, "-o", ".")
    assert source.read_bytes() == original
    assert not Path("page-001.pdf").exists()


def test_existing_default_output(document: Path) -> None:
    path = Path("rotated.pdf")
    path.write_bytes(b"untouched")
    assert "already exists" in fails("rotate", document)
    assert path.read_bytes() == b"untouched"


def test_hard_link_to_input(document: Path) -> None:
    alias = Path("alias.pdf")
    alias.hardlink_to(document)
    original = document.read_bytes()
    assert "already exists" in fails("optimize", document, "-o", alias)
    assert alias.samefile(document)
    assert document.read_bytes() == original


def test_dangling_symlink(document: Path) -> None:
    alias = Path("alias.pdf")
    try:
        alias.symlink_to("missing.pdf")
    except OSError:
        pytest.skip("Symlink creation unavailable on this system")
    assert "already exists" in fails("optimize", document, "-o", alias)
    assert alias.is_symlink() and not Path("missing.pdf").exists()


@pytest.mark.parametrize("error", [OSError, KeyboardInterrupt])
def test_cleanup_after_interruption(error: type[BaseException]) -> None:
    with pytest.raises(error), stage_outputs([Path("one.pdf"), Path("two.pdf")]) as files:
        files[0].write_bytes(b"data")
        raise error()
    assert not list(Path.cwd().iterdir())


def unsupported_link(*args: object) -> None:
    raise OSError(errno.ENOTSUP, "No hard links")


def test_exclusive_copy_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "link", unsupported_link)
    path = Path("saved.pdf")
    with stage_outputs([path]) as files:
        files[0].write_bytes(b"finished")
    assert path.read_bytes() == b"finished"


@pytest.mark.parametrize("links", [True, False])
def test_rollback_after_late_collision(monkeypatch: pytest.MonkeyPatch, links: bool) -> None:
    if not links:
        monkeypatch.setattr(os, "link", unsupported_link)
    targets = [Path("one.pdf"), Path("two.pdf")]
    with pytest.raises(FileExistsError), stage_outputs(targets) as files:
        for path in files:
            path.write_bytes(b"our data")
        targets[1].write_bytes(b"created by another writer")
    assert not targets[0].exists()
    assert targets[1].read_bytes() == b"created by another writer"
    assert not list(Path.cwd().glob(".pdfnix-*"))


def test_repeated_target() -> None:
    with pytest.raises(PDFNixError, match="unique"), stage_outputs([Path("one.pdf")] * 2):
        pytest.fail("Duplicate targets were accepted")


def test_bookmarked_page_removal(document: Path) -> None:
    with pikepdf.Pdf.open(document) as pdf:
        with pdf.open_outline() as outline:
            parent = pikepdf.OutlineItem("Remove", 1)
            parent.children.append(pikepdf.OutlineItem("Keep", 2))
            outline.root.append(parent)
            action = pikepdf.Dictionary(
                S=pikepdf.Name.GoTo, D=pikepdf.Array([pdf.pages[3].obj, pikepdf.Name.Fit])
            )
            outline.root.append(pikepdf.OutlineItem("Remove action", action=action))
        pdf.save("bookmarks.pdf")

    result = CliRunner().invoke(app, ["remove", "bookmarks.pdf", "--pages", "2,4"])
    assert result.exit_code == 0, (result.output, result.exception)
    with pikepdf.Pdf.open("output.pdf") as pdf:
        assert len(pdf.pages) == 3
        assert [item.title for item in pdf.open_outline().root] == ["Keep"]
        assert pdf.Root.Outlines.First.Dest[0].objgen == pdf.pages[1].obj.objgen
        assert pdf.open_metadata()["dc:title"] == "Example"
        streams = [obj.read_bytes() for obj in pdf.objects if isinstance(obj, pikepdf.Stream)]
        assert all(b"marker-2" not in data and b"marker-4" not in data for data in streams)
        assert not pdf.check_pdf_syntax()


@pytest.mark.parametrize("command", ["info", "extract", "to-images"])
def test_password_required(document: Path, command: str) -> None:
    with pikepdf.Pdf.open(document) as pdf:
        pdf.save("locked.pdf", encryption=pikepdf.Encryption(owner="example", user="example", R=6))
    args = ["--pages", "1"] if command == "extract" else []
    assert "password" in fails(command, "locked.pdf", *args).lower()
    error = fails("decrypt", "locked.pdf", "-p", "wrong-secret", "-o", "result.pdf")
    assert "password" in error.lower() and "wrong-secret" not in error
    assert not Path("result.pdf").exists()


@pytest.mark.parametrize("command", ["info", "to-images", "images-to-pdf", "optimize"])
def test_invalid_document(command: str) -> None:
    Path("broken.pdf").write_bytes(b"broken")
    fails(command, "broken.pdf")
    assert list(Path(".").iterdir()) == [Path("broken.pdf")]


@pytest.mark.parametrize(
    "args",
    [
        ("info", "missing.pdf"),
        ("merge", "sample.pdf"),
        ("rotate", "sample.pdf", "--degrees", "45"),
        ("remove", "sample.pdf", "--pages", "all"),
        ("extract", "sample.pdf", "--pages", "10"),
        ("to-images", "sample.pdf", "--format", "bmp"),
    ],
)
def test_validation_errors(document: Path, args: tuple[str, ...]) -> None:
    fails(*args)
    assert list(Path(".").iterdir()) == [document]
