import pytest

from pdfnix.errors import PDFNixError
from pdfnix.pages import parse_pages


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("1", [0]),
        (" ALL ", [0, 1, 2, 3, 4]),
        ("*", [0, 1, 2, 3, 4]),
        ("-2,4-", [0, 1, 3, 4]),
        ("5-3, 2, 3", [4, 3, 2, 1, 2]),
        ("1, ,2,1,", [0, 1, 0]),
    ],
)
def test_parse_pages(spec: str, expected: list[int]) -> None:
    assert parse_pages(spec, 5) == expected
    assert parse_pages(spec, 5, allow_duplicates=False) == list(dict.fromkeys(expected))


@pytest.mark.parametrize("spec", ["", ", ", "0", "6", "0-2", "2-6", "1--2", "A", "1-foo"])
def test_invalid_selection(spec: str) -> None:
    with pytest.raises(PDFNixError):
        parse_pages(spec, 5)


def test_empty_pdf() -> None:
    with pytest.raises(PDFNixError, match="no pages"):
        parse_pages("all", 0)


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("odd", [0, 2, 4]),
        ("even", [1, 3]),
        ("FIRST,last,last-2", [0, 4, 2]),
        ("1-5:2", [0, 2, 4]),
        ("5-1:3", [4, 1]),
        ("2-:2", [1, 3]),
        ("first-last:3", [0, 3]),
        ("!3,5", [0, 1, 3]),
        ("!even", [0, 2, 4]),
        ("5-1,!even,3", [4, 2, 0, 2]),
    ],
)
def test_extended_selectors(spec: str, expected: list[int]) -> None:
    assert parse_pages(spec, 5) == expected


@pytest.mark.parametrize("spec", ["!", "!all", "last-5", "1-4:0", "1-2:", "2-4:-1", "last--2"])
def test_invalid_extended_selectors(spec: str) -> None:
    with pytest.raises(PDFNixError):
        parse_pages(spec, 5)
