"""Shared layout for the TrueZone PDF documents (reportlab Platypus)."""
from __future__ import annotations

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (BaseDocTemplate, Frame, Image, KeepTogether, NextPageTemplate, PageBreak, PageTemplate,
                                Paragraph, Preformatted, Spacer, Table, TableStyle)
from reportlab.platypus.tableofcontents import TableOfContents
from PIL import Image as PILImage

INK = colors.HexColor("#1F2937")
ACCENT = colors.HexColor("#0F4C81")
SOFT = colors.HexColor("#E8EEF5")
RULE = colors.HexColor("#C9D3DF")
MUTED = colors.HexColor("#6B7280")
CODEBG = colors.HexColor("#F4F6F8")
W, H = A4
MARGIN = 20 * mm
BODY_W = W - 2 * MARGIN

ss = getSampleStyleSheet()
S = {
    "body": ParagraphStyle("body", parent=ss["Normal"], fontName="Helvetica", fontSize=10, leading=14.2, textColor=INK,
                           spaceAfter=6, alignment=TA_LEFT),
    "small": ParagraphStyle("small", fontName="Helvetica", fontSize=8.5, leading=11, textColor=INK),
    "cell": ParagraphStyle("cell", fontName="Helvetica", fontSize=8.6, leading=11, textColor=INK),
    "cellb": ParagraphStyle("cellb", fontName="Helvetica-Bold", fontSize=8.6, leading=11, textColor=colors.white),
    "h1": ParagraphStyle("h1", fontName="Helvetica-Bold", fontSize=17, leading=21, textColor=ACCENT, spaceBefore=4,
                         spaceAfter=10),
    "h2": ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=12.5, leading=16, textColor=INK, spaceBefore=10,
                         spaceAfter=5),
    "h3": ParagraphStyle("h3", fontName="Helvetica-Bold", fontSize=10.5, leading=14, textColor=ACCENT, spaceBefore=6,
                         spaceAfter=3),
    "bullet": ParagraphStyle("bullet", fontName="Helvetica", fontSize=10, leading=14, textColor=INK, leftIndent=12,
                             bulletIndent=2, spaceAfter=2),
    "code": ParagraphStyle("code", fontName="Courier", fontSize=7.8, leading=9.6, textColor=INK, backColor=CODEBG,
                           borderPadding=(5, 5, 5, 5), leftIndent=4, rightIndent=4, spaceBefore=4, spaceAfter=9),
    "caption": ParagraphStyle("caption", fontName="Helvetica-Oblique", fontSize=8.5, leading=11, textColor=MUTED,
                              spaceBefore=2, spaceAfter=10),
    "cover_t": ParagraphStyle("cover_t", fontName="Helvetica-Bold", fontSize=28, leading=33, textColor=ACCENT),
    "cover_s": ParagraphStyle("cover_s", fontName="Helvetica", fontSize=14, leading=19, textColor=INK),
    "toc1": ParagraphStyle("toc1", fontName="Helvetica-Bold", fontSize=10.5, leading=16, leftIndent=0),
    "toc2": ParagraphStyle("toc2", fontName="Helvetica", fontSize=9.5, leading=13, leftIndent=14),
}


class Doc(BaseDocTemplate):
    def __init__(self, path: str, title: str, short: str, version: str, date: str, build: str):
        super().__init__(path, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=24 * mm,
                         bottomMargin=20 * mm, title=title, author="TrueZone", subject=short,
                         creator="TrueZone")
        self.meta = dict(title=title, short=short, version=version, date=date, build=build)
        frame = Frame(MARGIN, 20 * mm, BODY_W, H - 44 * mm, id="f")
        cover_frame = Frame(MARGIN, 20 * mm, BODY_W, H - 40 * mm, id="c")
        self.addPageTemplates([PageTemplate("cover", [cover_frame], onPage=self._cover),
                               PageTemplate("body", [frame], onPage=self._page)])
        self._h = 0

    def _cover(self, c, d):
        c.saveState()
        c.setFillColor(ACCENT)
        c.rect(0, H - 70 * mm, W, 70 * mm, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 12)
        c.drawString(MARGIN, H - 22 * mm, "TrueZone")
        c.setFont("Helvetica", 10)
        c.drawString(MARGIN, H - 28 * mm, "Offline travel-document reader")
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 8)
        c.drawRightString(W - MARGIN, 12 * mm, "Internal. Contains no personal data.")
        c.restoreState()

    def _page(self, c, d):
        c.saveState()
        c.setStrokeColor(RULE)
        c.setLineWidth(0.6)
        c.line(MARGIN, H - 15 * mm, W - MARGIN, H - 15 * mm)
        c.setFont("Helvetica-Bold", 8.5)
        c.setFillColor(ACCENT)
        c.drawString(MARGIN, H - 12.5 * mm, "TrueZone")
        c.setFont("Helvetica", 8.5)
        c.setFillColor(MUTED)
        c.drawRightString(W - MARGIN, H - 12.5 * mm, self.meta["short"])
        c.line(MARGIN, 14 * mm, W - MARGIN, 14 * mm)
        c.drawRightString(W - MARGIN, 9.5 * mm, f"Page {d.page}")
        c.restoreState()

    def afterFlowable(self, f):
        if isinstance(f, Paragraph) and getattr(f, "_toc", None) is not None:
            level, text = f._toc
            key = f"h{self._h}"
            self._h += 1
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(text, key, level=level, closed=False)
            self.notify("TOCEntry", (level, text, self.page, key))

    def handle_documentBegin(self):
        self._h = 0
        super().handle_documentBegin()


class Builder:
    """Collects the story with numbered headings."""

    def __init__(self):
        self.story: list = []
        self.n1 = 0
        self.n2 = 0

    def add(self, *f):
        self.story.extend(f)

    def h1(self, text, new_page=True):
        self.n1 += 1
        self.n2 = 0
        label = f"{self.n1}. {text}"
        p = Paragraph(label, S["h1"])
        p._toc = (0, label)
        if new_page:
            self.story.append(PageBreak())
        self.story.append(p)

    def h2(self, text):
        self.n2 += 1
        label = f"{self.n1}.{self.n2} {text}"
        p = Paragraph(label, S["h2"])
        p._toc = (1, label)
        self.story.append(p)

    def h3(self, text):
        self.story.append(Paragraph(text, S["h3"]))

    def p(self, text):
        self.story.append(Paragraph(text, S["body"]))

    def bullets(self, items):
        for it in items:
            self.story.append(Paragraph(it, S["bullet"], bulletText="•"))
        self.story.append(Spacer(1, 4))

    def code(self, text):
        self.story.append(Preformatted(text.strip("\n"), S["code"], maxLineLength=98, newLineChars="    "))

    def table(self, rows, widths, header=True, font=None):
        st = S["cell"] if font is None else font
        data = []
        for i, r in enumerate(rows):
            style = S["cellb"] if header and i == 0 else st
            data.append([c if not isinstance(c, str) else Paragraph(c, style) for c in r])
        total = sum(widths)
        t = Table(data, colWidths=[BODY_W * w / total for w in widths], repeatRows=1 if header else 0)
        cmds = [("GRID", (0, 0), (-1, -1), 0.4, RULE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
        if header:
            cmds += [("BACKGROUND", (0, 0), (-1, 0), ACCENT)]
            for i in range(1, len(rows)):
                if i % 2 == 0:
                    cmds.append(("BACKGROUND", (0, i), (-1, i), SOFT))
        t.setStyle(TableStyle(cmds))
        self.story.append(t)
        self.story.append(Spacer(1, 8))

    def image(self, path, caption, max_h=200 * mm, max_w=None):
        w, h = PILImage.open(path).size
        max_w = max_w or BODY_W
        scale = min(max_w / w, max_h / h)
        self.story.append(KeepTogether([Image(path, width=w * scale, height=h * scale),
                                        Paragraph(caption, S["caption"])]))

    def cover(self, title, subtitle, control_rows):
        self.story += [Spacer(1, 62 * mm), Paragraph(title, S["cover_t"]), Spacer(1, 6),
                       Paragraph(subtitle, S["cover_s"]), Spacer(1, 18 * mm)]
        self.table([["Item", "Value"]] + control_rows, [1, 2.6])
        self.story.append(NextPageTemplate("body"))
        self.story.append(PageBreak())
        self.story.append(Paragraph("Contents", S["h1"]))
        toc = TableOfContents()
        toc.levelStyles = [S["toc1"], S["toc2"]]
        toc.dotsMinLevel = 0
        self.story.append(toc)


def build(path, title, short, version, date, build_id, fill):
    b = Builder()
    fill(b)
    doc = Doc(path, title, short, version, date, build_id)
    doc.multiBuild(b.story)
    from pypdf import PdfReader, PdfWriter
    r = PdfReader(path)
    last = r.pages[-1].extract_text() or ""
    if len(last.replace(" ", "")) < 120 and "Page" in last:
        w = PdfWriter()
        for pg in r.pages[:-1]:
            w.add_page(pg)
        w.add_metadata(r.metadata or {})
        with open(path, "wb") as fh:
            w.write(fh)
