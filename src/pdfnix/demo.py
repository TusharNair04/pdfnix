"""A small offline document for exploring the menu and command line."""

from pathlib import Path

import pikepdf as pdf

from .files import DEFAULT_OPTIONS, Options, stage_pdf

_PAGES = (
    (
        "Invoice A",
        "Find text across pages",
        "search pdfnix-demo.pdf Invoice",
        "Look for matches on pages 1 and 3.",
    ),
    (
        "Delivery note",
        "Turn selected pages",
        "rotate pdfnix-demo.pdf --pages even",
        "Pages 2 and 4 turn clockwise. The others stay upright.",
    ),
    (
        "Invoice B",
        "Copy pages by content",
        "extract pdfnix-demo.pdf --contains Invoice",
        "The new PDF contains two pages in their original order.",
    ),
    (
        "Receipt",
        "Check the document",
        "check pdfnix-demo.pdf",
        "Check that the original file contains four readable pages.",
    ),
)


def _banner(doc: pdf.Pdf) -> pdf.Stream:
    # A native RGB image for extract-images and compression exercises.
    width, height = 1000, 180
    pixels = bytes(
        channel
        for y in range(height)
        for x in range(width)
        for channel in (14 + y // 6, 48 + x // 9 + y // 4, 88 + x // 13)
    )
    return doc.make_stream(
        pixels,
        Type=pdf.Name.XObject,
        Subtype=pdf.Name.Image,
        Width=width,
        Height=height,
        BitsPerComponent=8,
        ColorSpace=pdf.Name.DeviceRGB,
    )


def create_sample(output: Path, *, options: Options = DEFAULT_OPTIONS) -> None:
    with stage_pdf(output, [], options) as target:
        if target is None:
            return
        with pdf.Pdf.new() as doc:
            fonts = pdf.Dictionary()
            for key, name in (
                ("/Title", "Helvetica-Bold"),
                ("/Body", "Helvetica"),
                ("/Code", "Courier"),
            ):
                fonts[key] = doc.make_indirect(
                    pdf.Dictionary(
                        Type=pdf.Name.Font, Subtype=pdf.Name.Font, BaseFont=pdf.Name("/" + name)
                    )
                )
            for number, (title, task, example, expected) in enumerate(_PAGES, 1):
                page = doc.add_blank_page(page_size=(612, 792))
                page.Resources = pdf.Dictionary(Font=fonts)
                banner = "0.06 0.26 0.32 rg 56 542 500 90 re f"
                if number == 1:
                    page.Resources.XObject = pdf.Dictionary(Banner=_banner(doc))
                    banner = "q 500 0 0 90 56 542 cm /Banner Do Q"
                # Strings in this stream are fixed ASCII examples, independent of user input.
                content = f"""
                    0.06 0.15 0.22 rg
                    BT /Title 22 Tf 56 720 Td (PDFNix) Tj ET
                    BT /Body 11 Tf 394 722 Td (PRACTICE DOCUMENT) Tj ET
                    0.02 0.46 0.42 rg 56 686 500 2 re f
                    {banner}
                    1 g BT /Title 36 Tf 76 574 Td ({title}) Tj ET
                    0.02 0.46 0.42 rg BT /Title 12 Tf 56 460 Td (TRY IT   /   0{number}) Tj ET
                    0.06 0.15 0.22 rg BT /Title 24 Tf 56 418 Td ({task}) Tj ET
                    0.93 0.97 0.97 rg 56 326 500 58 re f
                    0.06 0.15 0.22 rg
                    BT /Code 12 Tf 70 352 Td (pdfnix {example}) Tj ET
                    BT /Body 14 Tf 56 283 Td ({expected}) Tj ET
                    0.02 0.46 0.42 rg 56 104 500 1 re f
                    BT /Body 11 Tf 56 78 Td (Open the menu with pdfnix tui pdfnix-demo.pdf) Tj ET
                    BT /Title 12 Tf 510 78 Td (0{number} / 04) Tj ET
                """
                page.Contents = doc.make_stream(content.encode("ascii"))
                options.advance(number, len(_PAGES))
            with doc.open_metadata(set_pikepdf_as_editor=False) as metadata:
                metadata["dc:title"] = "PDFNix practice document"
                metadata["dc:creator"] = ["PDFNix"]
            doc.save(target)
