"""Pages that were deleted or not selected must not survive inside the saved file."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, String
from typer.testing import CliRunner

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
