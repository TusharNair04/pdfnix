from pathlib import Path

import pikepdf
import pytest


@pytest.fixture(autouse=True)
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PDFNIX_CONFIG", raising=False)
    monkeypatch.delenv("PDFX_LOCAL_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "preferences"))
    monkeypatch.setenv("COLUMNS", "140")
    monkeypatch.setenv("NO_COLOR", "1")


@pytest.fixture
def document() -> Path:
    """Distinct page widths and stream markers make order and retained content testable."""
    path = Path("sample.pdf")
    with pikepdf.Pdf.new() as pdf:
        for i in range(1, 6):
            page = pdf.add_blank_page(page_size=(72 * i, 144))
            page.Contents = pdf.make_stream(f"% marker-{i}\n0 0 1 rg 0 0 36 36 re f".encode())
        pdf.pages[1].Rotate = 270
        with pdf.open_metadata() as metadata:
            metadata["dc:title"] = "Example"
        pdf.save(path)
    return path


@pytest.fixture
def invoices() -> Path:
    """Searchable pages with colored corners, non-square geometry and one rotation."""
    path = Path("receipts.pdf")
    with pikepdf.Pdf.new() as pdf:
        font = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica
            )
        )
        for index, label in enumerate(["Invoice A", "Receipt", "Invoice B"]):
            page = pdf.add_blank_page(page_size=(220 + 40 * index, 300))
            page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
            page.Contents = pdf.make_stream(
                f"0 0 1 rg 0 0 36 36 re f BT /F1 14 Tf 10 100 Td ({label}) Tj ET".encode()
            )
        pdf.pages[1].Rotate = 270
        pdf.save(path)
    return path
