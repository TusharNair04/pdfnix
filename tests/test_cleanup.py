"""Copied pages bring their fields, links and bookmarks. Other pages leave nothing behind."""

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, String
from typer.testing import CliRunner

import pdfnix
from pdfnix.cli import app


def run(*args: str | Path) -> None:
    result = CliRunner().invoke(app, list(map(str, args)))
    assert result.exit_code == 0, (result.output, result.exception)
    assert result.stderr == ""


def pages_mentioned(path: str) -> set[int]:
    """The source pages whose private data appears in any object of the file."""
    with pikepdf.Pdf.open(path) as pdf:
        assert not pdf.check_pdf_syntax()
        data = b""
        for obj in pdf.objects:
            if isinstance(obj, pikepdf.Stream):
                data += obj.read_bytes()
            elif isinstance(obj, pikepdf.Object):
                data += obj.unparse(resolved=True)
    return {i for i in range(1, 4) if f"private-{i}".encode() in data}


def fields(pdf: pikepdf.Pdf) -> dict[str, str]:
    """Values by full field name, for fields that are part of the form."""
    found = {}

    def visit(field: pikepdf.Object, prefix: str = "") -> None:
        name = prefix + str(field.get("/T", ""))
        if "/V" in field:
            found[name] = str(field.V)
        for kid in field.get("/Kids", []):
            visit(kid, name + ".")

    for field in pdf.Root.AcroForm.Fields:
        visit(field)
    return found


def new_pdf() -> pikepdf.Pdf:
    pdf = pikepdf.Pdf.new()
    for i in range(1, 4):
        page = pdf.add_blank_page(page_size=(72 * i, 72))
        page.Contents = pdf.make_stream(f"% private-{i}".encode())
    return pdf


def add_widget(pdf: pikepdf.Pdf, page: int, **entries: Any) -> pikepdf.Object:
    target = pdf.pages[page - 1].obj
    appearance = pdf.make_stream(
        f"% private-{page}".encode(),
        Type=Name.XObject,
        Subtype=Name.Form,
        BBox=Array([0, 0, 36, 18]),
    )
    widget = pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Widget,
            Rect=Array([0, 0, 36, 18]),
            P=target,
            AP=Dictionary(N=appearance),
            **entries,
        )
    )
    target.Annots = Array([*target.get("/Annots", []), widget])
    return widget


def add_form(pdf: pikepdf.Pdf) -> None:
    """One group with a field on each page, a field on pages 1 and 3, and a reset button."""
    group = pdf.make_indirect(Dictionary(T=String("person")))
    members = [
        add_widget(pdf, i, FT=Name.Tx, T=String(f"item{i}"), V=String(f"private-{i}"), Parent=group)
        for i in range(1, 4)
    ]
    shared = pdf.make_indirect(Dictionary(FT=Name.Tx, T=String("shared"), V=String("both")))
    shared.Kids = Array([add_widget(pdf, 1, Parent=shared), add_widget(pdf, 3, Parent=shared)])
    group.Kids = Array(members)
    reset = Dictionary(S=Name.ResetForm, Fields=Array([members[1]]))
    button = add_widget(pdf, 1, FT=Name.Btn, T=String("reset"), A=reset)
    pdf.Root.AcroForm = Dictionary(
        Fields=Array([group, shared, button]),
        CO=Array([members[1], members[0]]),
        DA=String("/Helv 0 Tf 0 g"),
        Q=1,
        NeedAppearances=True,
        XFA=pdf.make_stream(b"private-2"),
    )


def add_link(pdf: pikepdf.Pdf) -> None:
    link = Dictionary(
        Type=Name.Annot,
        Subtype=Name.Link,
        Rect=Array([0, 0, 9, 9]),
        Dest=Array([pdf.pages[1].obj, Name.Fit]),
    )
    pdf.pages[0].obj.Annots = Array([pdf.make_indirect(link)])


def add_names(pdf: pikepdf.Pdf) -> None:
    destinations = [Array([page.obj, Name.Fit]) for page in pdf.pages]
    # The first name is UTF-16, which pikepdf's name trees can list but not delete.
    names = [pikepdf.Object.parse(b"<feff0032>"), destinations[1], String("three"), destinations[2]]
    pdf.Root.Names = Dictionary(Dests=pdf.make_indirect(Dictionary(Names=Array(names))))
    pdf.Root.Dests = Dictionary(two=destinations[1], one=destinations[0])
    with pdf.open_outline() as outline:
        for title, target in [
            ("private-2", names[0]),
            ("private-2 again", Name.two),
            ("Third", names[2]),
            ("First", Name.one),
        ]:
            outline.root.append(
                pikepdf.OutlineItem(title, action=Dictionary(S=Name.GoTo, D=target))
            )


def add_open_action(pdf: pikepdf.Pdf) -> None:
    pdf.Root.OpenAction = Array([pdf.pages[1].obj, Name.Fit])


def add_tags(pdf: pikepdf.Pdf, depth: int = 1) -> None:
    root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
    parent = root
    for _ in range(depth):
        parent.K = pdf.make_indirect(Dictionary(S=Name.Div, P=parent))
        parent = parent.K
    parent.K = Array()
    numbers = pikepdf.NumberTree.new(pdf)
    for i, page in enumerate(pdf.pages, 1):
        entry = Dictionary(S=Name.Figure, P=parent, Pg=page.obj, K=0, Alt=String(f"private-{i}"))
        parent.K.append(pdf.make_indirect(entry))
        page.obj.StructParents = i
        numbers[i] = Array([parent.K[i - 1]])
    # A paragraph that continues from page 2 to page 3.
    mark = Dictionary(Type=Name.MCR, Pg=pdf.pages[2].obj, MCID=1)
    text = String("private-2 private-3")
    paragraph = Dictionary(
        S=Name.P, P=parent, Pg=pdf.pages[1].obj, K=Array([1, mark]), ActualText=text
    )
    parent.K.append(pdf.make_indirect(paragraph))
    root.ParentTree = numbers.obj
    pdf.Root.StructTreeRoot = root


def add_deep_tags(pdf: pikepdf.Pdf) -> None:
    add_tags(pdf, depth=1500)


@pytest.fixture
def blank() -> Path:
    path = Path("blank.pdf")
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page(page_size=(36, 36))
        pdf.save(path)
    return path


@pytest.mark.parametrize("replace", [False, True])
@pytest.mark.parametrize(
    "refer", [add_form, add_link, add_names, add_open_action, add_tags, add_deep_tags]
)
def test_deleted_page_leaves_nothing_behind(
    blank: Path, refer: Callable[[pikepdf.Pdf], None], replace: bool
) -> None:
    with new_pdf() as pdf:
        refer(pdf)
        pdf.save("source.pdf")
    if replace:
        run("replace", "source.pdf", "--with", blank, "--pages", "2", "-o", "result.pdf")
    else:
        run("remove", "source.pdf", "--pages", "2", "-o", "result.pdf")
    assert pages_mentioned("result.pdf") == {1, 3}


def test_deletion_keeps_what_belongs_to_other_pages() -> None:
    with new_pdf() as pdf:
        add_form(pdf)
        add_names(pdf)
        add_tags(pdf)
        pdf.save("source.pdf")
    run("remove", "source.pdf", "--pages", "2")
    with pikepdf.Pdf.open("output.pdf") as pdf:
        assert fields(pdf) == {
            "person.item1": "private-1",
            "person.item3": "private-3",
            "shared": "both",
        }
        assert [str(field.T) for field in pdf.Root.AcroForm.CO] == ["item1"]
        with pdf.open_outline() as outline:
            assert [item.title for item in outline.root] == ["Third", "First"]
        assert list(pikepdf.NameTree(pdf.Root.Names.Dests)) == ["three"]
        assert list(pdf.Root.Dests.keys()) == ["/one"]
        root = pdf.Root.StructTreeRoot
        first, third, paragraph = root.K.K
        assert (str(first.Alt), str(third.Alt)) == ("private-1", "private-3")
        assert [mark.MCID for mark in paragraph.K] == [1]
        assert "/ActualText" not in paragraph and "/Pg" not in paragraph
        assert list(pikepdf.NumberTree(root.ParentTree)) == [1, 3]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (("extract", "source.pdf", "--pages", "1"), {"extracted.pdf": {1}}),
        (("reorder", "source.pdf", "--pages", "3,1,3"), {"reordered.pdf": {1, 3}}),
        (("split", "source.pdf"), {f"split/page-00{i}.pdf": {i} for i in range(1, 4)}),
        (("insert", "blank.pdf", "source.pdf", "--pages", "1,3"), {"inserted.pdf": {1, 3}}),
    ],
)
def test_copies_keep_only_their_own_fields(
    blank: Path, args: tuple[str, ...], expected: dict[str, set[int]]
) -> None:
    with new_pdf() as pdf:
        add_form(pdf)
        pdf.save("source.pdf")
    run(*args)
    for path, kept in expected.items():
        assert pages_mentioned(path) == kept
        with pikepdf.Pdf.open(path) as pdf:
            values = {f"person.item{i}": f"private-{i}" for i in kept}
            if kept != {2}:
                values["shared"] = "both"
            assert fields(pdf) == values
            form = pdf.Root.AcroForm
            assert form.NeedAppearances
            assert all(str(field.DA) == "/Helv 0 Tf 0 g" and field.Q == 1 for field in form.Fields)
            if 1 in kept:
                assert [str(field.T) for field in form.CO] == ["item1"]
                button = next(field for field in form.Fields if field.T == "reset")
                assert [str(name) for name in button.A.Fields] == ["person.item2"]


def test_inserted_fields_do_not_share_names_with_existing_fields() -> None:
    with new_pdf() as pdf:
        add_form(pdf)
        pdf.save("source.pdf")
    run("insert", "source.pdf", "source.pdf", "--after", "1", "--pages", "2")
    with pikepdf.Pdf.open("inserted.pdf") as pdf:
        assert [float(page.mediabox[2]) for page in pdf.pages] == [72, 144, 144, 216]
        assert fields(pdf) == {
            "person.item1": "private-1",
            "person.item2": "private-2",
            "person.item3": "private-3",
            "shared": "both",
            "person+1.item2": "private-2",
        }


@pytest.mark.parametrize(
    ("args", "kept"),
    [
        (("remove", "source.pdf", "--pages", "2"), {1, 3}),
        (("replace", "source.pdf", "--with", "blank.pdf", "--pages", "2-3"), {1}),
        (("insert", "blank.pdf", "source.pdf", "--pages", "3"), {3}),
    ],
)
@pytest.mark.parametrize("inherited", [False, True])
def test_edits_omit_images_of_absent_pages(
    blank: Path, args: tuple[str, ...], kept: set[int], inherited: bool
) -> None:
    with new_pdf() as pdf:
        images = Dictionary()
        for i, page in enumerate(pdf.pages, 1):
            images[f"/Im{i}"] = pdf.make_stream(
                f"private-{i}...".encode(),
                Type=Name.XObject,
                Subtype=Name.Image,
                Width=4,
                Height=1,
                BitsPerComponent=8,
                ColorSpace=Name.DeviceRGB,
            )
            page.Contents = pdf.make_stream(f"/Im{i} Do".encode())
        shared = pdf.make_indirect(Dictionary(XObject=images))
        for page in pdf.pages:
            if inherited:
                del page.obj["/Resources"]
            else:
                page.obj.Resources = shared
        if inherited:
            pdf.Root.Pages.Resources = shared
        pdf.save("source.pdf")
    run(*args, "-o", "result.pdf")
    assert pages_mentioned("result.pdf") == kept


def link_targets(pdf: pikepdf.Pdf) -> list[tuple[int, int | None]]:
    """Page numbers of each link and the page it leads to."""
    numbers = {page.obj.objgen: i for i, page in enumerate(pdf.pages, 1)}
    found = []
    for i, page in enumerate(pdf.pages, 1):
        for item in page.obj.get("/Annots", []):
            if item.Subtype == Name.Link:
                target = item.Dest if "/Dest" in item else item.A.D
                assert isinstance(target, Array)
                found.append((i, numbers[target[0].objgen] if target[0] is not None else None))
    return found


def add_named_links(pdf: pikepdf.Pdf) -> None:
    """Page 1 links to pages 2 and 3, and page 3 links to page 1, all by name."""
    add_names(pdf)
    for page, entries in [
        (1, {"Dest": Name.two}),
        (1, {"A": Dictionary(S=Name.GoTo, D=String("three"))}),
        (3, {"Dest": Name.one}),
    ]:
        target = pdf.pages[page - 1].obj
        link = Dictionary(Subtype=Name.Link, Rect=Array([0, 0, 9, 9]), **entries)
        target.Annots = Array([*target.get("/Annots", []), pdf.make_indirect(link)])


@pytest.mark.parametrize(
    ("args", "output", "expected"),
    [
        (("extract", "source.pdf", "--pages", "1,3"), "extracted.pdf", [(1, None), (1, 2), (2, 1)]),
        (("reorder", "source.pdf", "--pages", "3-1"), "reordered.pdf", [(1, 3), (3, 2), (3, 1)]),
        (("split", "source.pdf", "--every", "2"), "split/pages-001-002.pdf", [(1, 2), (1, None)]),
        (("insert", "blank.pdf", "source.pdf"), "inserted.pdf", [(2, 3), (2, 4), (4, 2)]),
        (
            ("merge", "source.pdf", "source.pdf"),
            "merged.pdf",
            [(1, 2), (1, 3), (3, 1), (4, 5), (4, 6), (6, 4)],
        ),
    ],
)
def test_named_links_follow_copied_pages(
    blank: Path, args: tuple[str, ...], output: str, expected: list[tuple[int, int | None]]
) -> None:
    with new_pdf() as pdf:
        add_named_links(pdf)
        pdf.save("source.pdf")
    run(*args)
    with pikepdf.Pdf.open(output) as pdf:
        assert link_targets(pdf) == expected


def test_link_into_tags_does_not_copy_them() -> None:
    with new_pdf() as pdf:
        add_tags(pdf)
        figure = pdf.Root.StructTreeRoot.K.K[1]
        action = Dictionary(
            S=Name.GoTo, D=Array([pdf.pages[1].obj, Name.Fit]), SD=Array([figure, Name.Fit])
        )
        link = Dictionary(Subtype=Name.Link, Rect=Array([0, 0, 9, 9]), A=action)
        pdf.pages[0].obj.Annots = Array([pdf.make_indirect(link)])
        pdf.save("source.pdf")
    run("extract", "source.pdf", "--pages", "1")
    assert pages_mentioned("extracted.pdf") == {1}


def test_merge_keeps_bookmarks(blank: Path) -> None:
    for name in ("one", "two"):
        with new_pdf() as pdf:
            add_names(pdf)
            with pdf.open_outline() as outline:
                chapter = pikepdf.OutlineItem(name, 0, color=(1, 0, 0))
                chapter.bold = chapter.is_closed = True
                chapter.children.append(pikepdf.OutlineItem("Named", String("three")))
                site = Dictionary(S=Name.URI, URI=String("https://example.com"))
                outline.root[:] = [chapter, pikepdf.OutlineItem("Site", action=site)]
            pdf.save(f"{name}.pdf")
    run("merge", "one.pdf", blank, "two.pdf")
    with pikepdf.Pdf.open("merged.pdf") as pdf, pdf.open_outline() as outline:
        pages = [page.obj.objgen for page in pdf.pages]
        assert [item.title for item in outline.root] == ["one", "Site", "two", "Site"]
        for chapter, site, start in [(*outline.root[:2], 0), (*outline.root[2:], 4)]:
            assert chapter.color == (1, 0, 0) and chapter.bold and chapter.is_closed
            assert isinstance(chapter.destination, Array)
            assert pages.index(chapter.destination[0].objgen) == start
            (named,) = chapter.children
            assert named.title == "Named" and isinstance(named.destination, Array)
            assert pages.index(named.destination[0].objgen) == start + 2
            assert site.action is not None and site.action.URI == "https://example.com"


def test_merge_ignores_damaged_bookmarks(blank: Path) -> None:
    with new_pdf() as pdf:
        item = pdf.make_indirect(Dictionary(Title=String("Damaged"), Dest=Dictionary()))
        pdf.Root.Outlines = pdf.make_indirect(Dictionary(First=item, Last=item, Count=1))
        pdf.save("source.pdf")
    run("merge", "source.pdf", blank)
    with pikepdf.Pdf.open("merged.pdf") as pdf:
        assert len(pdf.pages) == 4 and "/Outlines" not in pdf.Root


def test_merge_keeps_forms_apart() -> None:
    for name, font in [("one", Name.Helvetica), ("two", Name.Courier), ("three", Name.Courier)]:
        with new_pdf() as pdf:
            add_form(pdf)
            form = pdf.Root.AcroForm
            form.DR = Dictionary(
                Font=Dictionary(Helv=Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=font))
            )
            form.Fields[1].DA = String("0 g /Helv 9 Tf")
            pdf.save(f"{name}.pdf")
    run("merge", "one.pdf", "two.pdf", "three.pdf")
    values = {
        "item1": "private-1",
        "item2": "private-2",
        "item3": "private-3",
    }
    with pikepdf.Pdf.open("merged.pdf") as pdf:
        assert fields(pdf) == {
            name: value
            for suffix in ("", "+1", "+2")
            for name, value in [
                *((f"person{suffix}.{key}", value) for key, value in values.items()),
                (f"shared{suffix}", "both"),
            ]
        }
        form = pdf.Root.AcroForm
        assert len(form.CO) == 6
        by_name = {str(field.T): field for field in form.Fields}
        for suffix, font in [("", "/Helv"), ("+1", "/Helv_1"), ("+2", "/Helv_1")]:
            # A copied button acts on the fields it came with, not on their namesakes.
            targets = [str(name) for name in by_name[f"reset{suffix}"].A.Fields]
            assert targets == [f"person{suffix}.item2"]
            assert str(by_name[f"person{suffix}"].DA) == f"{font} 0 Tf 0 g"
            assert str(by_name[f"shared{suffix}"].DA) == f"0 g {font} 9 Tf"
        fonts = form.DR.Font
        assert {name: str(font.BaseFont) for name, font in fonts.items()} == {
            "/Helv": "/Helvetica",
            "/Helv_1": "/Courier",
        }


def test_fields_missing_from_the_form_do_not_print_warnings() -> None:
    with new_pdf() as pdf:
        add_form(pdf)
        pdf.save("connected.pdf")
        del pdf.Root["/AcroForm"]
        with pytest.warns(pikepdf.PageCopyWarning):
            pdf.save("source.pdf")
    # Warnings are errors in this test suite, so use a separate process.
    package = str(Path(pdfnix.__file__).parents[1])
    for args in (["rotate", "source.pdf"], ["merge", "source.pdf", "connected.pdf"]):
        result = subprocess.run(
            [sys.executable, "-m", "pdfnix", "--json", *args],
            env={**os.environ, "PYTHONPATH": package},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0 and result.stderr == ""
        assert json.loads(result.stdout)["ok"]
