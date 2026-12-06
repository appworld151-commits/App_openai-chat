"""Build PDF / DOCX / PPTX / XLSX / TXT files from a structured plan.

Plan shapes (produced by the model, parsed leniently by `parse_plan`):
  document (pdf, docx): {"title": str, "blocks": [{"t": "h1|h2|p|b", "x": str}]}
  pptx:                 {"title": str, "slides": [{"title": str, "bullets": [str]}]}
  xlsx:                 {"title": str, "sheets": [{"name": str, "columns": [str], "rows": [[...]]}]}
  txt:                  {"title": str, "text": str}
"""
import io
import json
import re
from pathlib import Path

FORMATS = ("pdf", "docx", "pptx", "xlsx", "txt")
FONT_PATH = Path(__file__).parent / "fonts" / "DejaVuSans.ttf"
_ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")

SCHEMA_HINT = {
    "pdf": 'JSON only: {"title": str, "blocks": [{"t": "h1"|"h2"|"p"|"b", "x": str}]} (h=heading, p=paragraph, b=bullet)',
    "docx": 'JSON only: {"title": str, "blocks": [{"t": "h1"|"h2"|"p"|"b", "x": str}]} (h=heading, p=paragraph, b=bullet)',
    "pptx": 'JSON only: {"title": str, "slides": [{"title": str, "bullets": [str, ...]}]} with 5-10 slides, max 6 short bullets each',
    "xlsx": 'JSON only: {"title": str, "sheets": [{"name": str, "columns": [str], "rows": [[str|number, ...]]}]}',
    "txt": 'JSON only: {"title": str, "text": str}',
}


def is_rtl(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    return sum(1 for c in letters if _ARABIC.match(c)) / len(letters) > 0.3


def parse_plan(fmt: str, raw: str) -> dict:
    """Parse model output as JSON; fall back to plain text so the user always
    gets a file with the model's content."""
    raw = (raw or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S)
    candidate = m.group(1) if m else raw
    start, end = candidate.find("{"), candidate.rfind("}")
    plan = None
    if start != -1 and end > start:
        try:
            plan = json.loads(candidate[start:end + 1])
        except ValueError:
            plan = None
    if not isinstance(plan, dict):
        lines = [l for l in raw.splitlines()]
        title = (lines[0].strip("# ").strip() if lines else "Document")[:100] or "Document"
        plan = {"title": title, "text": raw,
                "blocks": [{"t": "p", "x": p.strip()} for p in re.split(r"\n\s*\n", raw) if p.strip()],
                "slides": [{"title": title, "bullets": [l.strip("-• ") for l in lines[1:8] if l.strip()]}],
                "sheets": [{"name": "Sheet1", "columns": ["Text"],
                            "rows": [[l] for l in lines if l.strip()]}]}
    plan.setdefault("title", "Document")
    return plan


def _s(v) -> str:
    return "" if v is None else str(v)


def _plan_text(plan: dict) -> str:
    if plan.get("text"):
        return _s(plan["text"])
    out = [_s(plan.get("title"))]
    for b in plan.get("blocks") or []:
        mark = "- " if b.get("t") == "b" else ""
        out.append(mark + _s(b.get("x")))
    for sl in plan.get("slides") or []:
        out.append(_s(sl.get("title")))
        out.extend("- " + _s(x) for x in sl.get("bullets") or [])
    return "\n".join(out)


def _blocks(plan: dict) -> list[dict]:
    if plan.get("blocks"):
        return [{"t": _s(b.get("t")) or "p", "x": _s(b.get("x"))}
                for b in plan["blocks"] if isinstance(b, dict)]
    return [{"t": "p", "x": p} for p in _plan_text(plan).split("\n") if p.strip()]


# ----------------------------------------------------------------- TXT -----
def build_txt(plan: dict) -> bytes:
    text = _plan_text(plan)
    if plan.get("text") and plan.get("title"):
        text = f"{plan['title']}\n\n{text}"
    return text.encode("utf-8-sig")


# ----------------------------------------------------------------- PDF -----
def build_pdf(plan: dict) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    if "AWFont" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("AWFont", str(FONT_PATH)))
    rtl = is_rtl(_plan_text(plan))
    if rtl:
        import arabic_reshaper
        from bidi.algorithm import get_display

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    margin = 50
    max_w = width - 2 * margin
    y = height - margin

    def shape(line):
        return get_display(arabic_reshaper.reshape(line)) if rtl else line

    def wrap(text, size):
        text = arabic_reshaper.reshape(text) if rtl else text
        lines, cur = [], ""
        for word in text.split(" "):
            trial = (cur + " " + word).strip()
            if pdfmetrics.stringWidth(trial, "AWFont", size) <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
        return [get_display(l) if rtl else l for l in lines]

    def draw(text, size, gap=4, bullet=False):
        nonlocal y
        if bullet:
            text = "• " + text if not rtl else text + " •"
        for para in text.split("\n"):
            for line in wrap(para, size):
                if y < margin + size:
                    c.showPage()
                    y = height - margin
                c.setFont("AWFont", size)
                if rtl:
                    c.drawRightString(width - margin, y, line)
                else:
                    c.drawString(margin, y, line)
                y -= size * 1.35
        y -= gap

    draw(_s(plan.get("title")), 20, gap=10)
    for b in _blocks(plan):
        t = b["t"]
        if t == "h1":
            draw(b["x"], 16, gap=6)
        elif t == "h2":
            draw(b["x"], 13, gap=4)
        elif t == "b":
            draw(b["x"], 11, gap=2, bullet=True)
        else:
            draw(b["x"], 11, gap=6)
    c.save()
    return buf.getvalue()


# ---------------------------------------------------------------- DOCX -----
def _rtl_paragraph(p):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
    for run in p.runs:
        rpr = run._r.get_or_add_rPr()
        rpr.append(OxmlElement("w:rtl"))


def build_docx(plan: dict) -> bytes:
    from docx import Document
    rtl = is_rtl(_plan_text(plan))
    doc = Document()
    p = doc.add_heading(_s(plan.get("title")), 0)
    if rtl:
        _rtl_paragraph(p)
    for b in _blocks(plan):
        t = b["t"]
        if t == "h1":
            para = doc.add_heading(b["x"], 1)
        elif t == "h2":
            para = doc.add_heading(b["x"], 2)
        elif t == "b":
            para = doc.add_paragraph(b["x"], style="List Bullet")
        else:
            para = doc.add_paragraph(b["x"])
        if rtl:
            _rtl_paragraph(para)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


# ---------------------------------------------------------------- PPTX -----
def build_pptx(plan: dict) -> bytes:
    from pptx import Presentation
    rtl = is_rtl(_plan_text(plan))
    prs = Presentation()

    def mark_rtl(tf):
        for para in tf.paragraphs:
            ppr = para._p.get_or_add_pPr()
            ppr.set("rtl", "1")
            ppr.set("algn", "r")

    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = _s(plan.get("title"))
    if rtl:
        mark_rtl(slide.shapes.title.text_frame)
    for sl in plan.get("slides") or []:
        if not isinstance(sl, dict):
            continue
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = _s(sl.get("title"))
        tf = s.placeholders[1].text_frame
        bullets = [_s(x) for x in (sl.get("bullets") or [])] or [""]
        tf.text = bullets[0]
        for text in bullets[1:]:
            tf.add_paragraph().text = text
        if rtl:
            mark_rtl(s.shapes.title.text_frame)
            mark_rtl(tf)
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


# ---------------------------------------------------------------- XLSX -----
def build_xlsx(plan: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    rtl = is_rtl(_plan_text(plan) + " ".join(
        _s(c) for sh in plan.get("sheets") or [] if isinstance(sh, dict)
        for r in sh.get("rows") or [] for c in (r if isinstance(r, list) else [r])))
    wb = Workbook()
    wb.remove(wb.active)
    sheets = [s for s in plan.get("sheets") or [] if isinstance(s, dict)] or \
        [{"name": "Sheet1", "columns": ["Text"], "rows": [[_plan_text(plan)]]}]
    for i, sh in enumerate(sheets, 1):
        name = re.sub(r"[\[\]\*\?/\\:]", "", _s(sh.get("name")) or f"Sheet{i}")[:31] or f"Sheet{i}"
        ws = wb.create_sheet(name)
        if rtl:
            ws.sheet_view.rightToLeft = True
        ws.append([_s(c) for c in sh.get("columns") or []])
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in sh.get("rows") or []:
            ws.append(row if isinstance(row, list) else [row])
        for row in ws.iter_rows():  # never let model text become a formula
            for cell in row:
                if isinstance(cell.value, str) and cell.value[:1] in "=+-@" \
                        and not re.fullmatch(r"-?[\d.,]+", cell.value):
                    cell.data_type = "s"
        for col in ws.columns:
            width = max((len(_s(c.value)) for c in col), default=8)
            ws.column_dimensions[col[0].column_letter].width = min(60, max(10, width + 2))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


BUILDERS = {"pdf": build_pdf, "docx": build_docx, "pptx": build_pptx,
            "xlsx": build_xlsx, "txt": build_txt}


def build_file(fmt: str, plan: dict) -> tuple[bytes, str]:
    data = BUILDERS[fmt](plan)
    base = re.sub(r"[^\w\-]+", "_", _s(plan.get("title")), flags=re.U).strip("_")[:40] or "document"
    return data, f"{base}.{fmt}"
