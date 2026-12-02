"""The same letter as an editable Word file (for staff who want to adjust it before sending)."""

from io import BytesIO

from django.conf import settings
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from apps.company.models import Company

from .text import addressee_lines, letter_date, paragraphs

FONT = "Calibri"
NAVY = RGBColor(0x1F, 0x28, 0x35)
LEFT_MARGIN_MM = 30
RIGHT_MARGIN_MM = 25
PAGE_WIDTH_MM = 210


def _image(name: str) -> str:
    return str(settings.BASE_DIR / "static" / "img" / name)


def _set_font(run, size=None, bold=None, italic=None, underline=None, color=None):
    run.font.name = FONT
    run._element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    if size:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    if underline is not None:
        run.underline = underline
    if color is not None:
        run.font.color.rgb = color


def _tight(paragraph, before=0, after=0, line=None):
    fmt = paragraph.paragraph_format
    fmt.space_before, fmt.space_after = Pt(before), Pt(after)
    if line:
        fmt.line_spacing = line
    return paragraph


_ANCHOR = (
    '<wp:anchor xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="0" behindDoc="1" '
    'locked="0" layoutInCell="1" allowOverlap="1">'
    '<wp:simplePos x="0" y="0"/>'
    '<wp:positionH relativeFrom="page"><wp:posOffset>0</wp:posOffset></wp:positionH>'
    '<wp:positionV relativeFrom="page"><wp:posOffset>{top}</wp:posOffset></wp:positionV>'
    '<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapNone/>'
    "</wp:anchor>"
)


def _pin_to_page(paragraph, image: str, *, from_bottom: bool):
    """Put a picture at the very edge of the page, behind the text.

    A picture inside the margins would leave a white border; one pinned to the page does not,
    and it does not push the text around.
    """
    inline = paragraph.add_run().add_picture(image, width=Mm(PAGE_WIDTH_MM))._inline
    cx, cy = int(inline.extent.cx), int(inline.extent.cy)
    top = Mm(297).emu - cy if from_bottom else 0
    anchor = parse_xml(_ANCHOR.format(top=top, cx=cx, cy=cy))
    for child in inline:
        if child.tag.endswith(("}docPr", "}cNvGraphicFramePr", "}graphic")):
            anchor.append(child)
    drawing = inline.getparent()
    drawing.remove(inline)
    drawing.append(anchor)


def _bottom_rule(paragraph, color="1F2835", size=12):
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for key, value in (("val", "single"), ("sz", str(size)), ("space", "4"), ("color", color)):
        bottom.set(qn(f"w:{key}"), value)
    borders.append(bottom)
    paragraph._p.get_or_add_pPr().append(borders)


def _no_borders(table):
    props = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = OxmlElement(f"w:{edge}")
        element.set(qn("w:val"), "nil")
        borders.append(element)
    props.append(borders)


def render_notice_docx(notice) -> bytes:
    company = Company.get()
    document = Document()
    normal = document.styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(12)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)

    section = document.sections[0]
    section.page_width, section.page_height = Mm(PAGE_WIDTH_MM), Mm(297)
    section.left_margin, section.right_margin = Mm(LEFT_MARGIN_MM), Mm(RIGHT_MARGIN_MM)
    section.top_margin, section.bottom_margin = Mm(12), Mm(40)
    section.header_distance = section.footer_distance = Mm(0)

    # Letterhead: corner artwork, then the logo and contact details, then the tagline.
    header = section.header
    header.is_linked_to_previous = False
    top = _tight(header.paragraphs[0], after=0)
    _pin_to_page(top, _image("letterhead-top.png"), from_bottom=False)
    top.paragraph_format.space_after = Mm(30)  # room for the artwork before the logo

    table = header.add_table(
        rows=1, cols=2, width=Mm(PAGE_WIDTH_MM - LEFT_MARGIN_MM - RIGHT_MARGIN_MM)
    )
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    _no_borders(table)
    logo_cell, contact_cell = table.rows[0].cells
    logo_cell.width, contact_cell.width = Mm(45), Mm(110)
    logo_cell.paragraphs[0].add_run().add_picture(_image("o3-logo.png"), width=Mm(24))
    contact = contact_cell.paragraphs[0]
    contact.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    lines = [line for line in (company.address.replace("\r", "").split("\n")) if line.strip()]
    lines += [value for value in (company.email, company.phone) if value]
    for index, text in enumerate(lines):
        if index:
            contact.add_run().add_break()
        _set_font(contact.add_run(text), size=9, color=RGBColor(0x33, 0x33, 0x33))

    if company.tagline:
        tagline = _tight(header.add_paragraph(), before=6, after=0)
        tagline.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_font(tagline.add_run(company.tagline), size=10, italic=True)
        _bottom_rule(tagline)

    footer = section.footer
    footer.is_linked_to_previous = False
    _pin_to_page(_tight(footer.paragraphs[0]), _image("letterhead-bottom.png"), from_bottom=True)

    # The letter.
    first = _tight(document.add_paragraph(), before=14)
    _set_font(first.add_run(f"{letter_date(notice.issued_on)}."))
    lines = addressee_lines(notice)
    to = _tight(document.add_paragraph())
    for index, text in enumerate(lines):
        if index:
            to.add_run().add_break()
        _set_font(to.add_run(f"To: {text}" if index == 0 else text))
    _set_font(_tight(document.add_paragraph(), after=6).add_run("Dear Sir/Ma,"))

    title = _tight(document.add_paragraph(), before=8, after=4)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_font(title.add_run(company.increase_letter_title), size=16, bold=True)

    for text in paragraphs(notice.body):
        paragraph = _tight(document.add_paragraph(), after=8)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        _set_font(paragraph.add_run(text))

    _set_font(_tight(document.add_paragraph(), before=2).add_run("Yours Sincerely,"))
    signature = _tight(document.add_paragraph(), before=4, after=2)
    if company.signature_image:
        try:
            signature.add_run().add_picture(company.signature_image.path, height=Mm(14))
        except (OSError, ValueError, NotImplementedError):
            signature.add_run().add_break()
    else:
        signature.add_run().add_break()
        signature.add_run().add_break()
    _set_font(_tight(document.add_paragraph()).add_run(company.signatory_name), underline=True)
    if company.signatory_title:
        _set_font(_tight(document.add_paragraph()).add_run(company.signatory_title))

    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()
