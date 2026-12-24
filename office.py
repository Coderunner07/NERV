"""Sheets and Slides: real .xlsx and .pptx files in documents/, made with openpyxl and python-pptx (both MIT,
installed into vendor/ by install.sh). Docs (Word) lives in docs.py."""
import io
from copy import copy
import os
import re
import shutil
import sys
import time

import docs
from common import ROOT, free_pct
import signal, subprocess, tempfile, threading
from pathlib import Path

sys.path.append(str(ROOT / "vendor"))  # appended, so nothing in it can shadow the standard library

MAX_ROWS, MAX_COLS, MAX_SLIDES = 500, 30, 60
THEMES = {"clean": ("FFFFFF", "1F4E79", "222222"), "dark": ("111418", "6CB6FF", "E8E8E8"),
          "nerv": ("050403", "FF7A1A", "FFD9AE")}  # background, headings, text
THEME_MARK = re.compile(r"\A<!-- theme: (\w+) -->\n?")


def path_of(name, kind):
    return docs.path_for(re.sub(r"\.(xlsx|pptx|deck)$", "", str(name).strip(), flags=re.I)).with_suffix(
        {"sheet": ".xlsx", "deck": ".deck"}[kind])


def listing(kind):
    suffix = {"sheet": ".xlsx", "deck": ".deck"}[kind]
    return [p.stem for p in sorted(docs.DOCS.glob("*" + suffix), key=lambda p: p.stat().st_mtime, reverse=True)]


def keep(path):
    """The previous version goes to documents/history before anything overwrites it."""
    if path.exists():
        (docs.DOCS / "history").mkdir(exist_ok=True)
        shutil.copy(path, docs.DOCS / "history" / f"{path.stem}-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1000}{path.suffix}")


def need(name, kind):
    path = path_of(name, kind)
    if not path.exists():
        raise ValueError(f"no {kind} called {name!r}; there are: {', '.join(listing(kind)) or 'none'}")
    return path


# ---------------------------------------------------------------- sheets

def column(letters):
    n = 0
    for c in letters:
        n = n * 26 + ord(c) - 64
    return n


NUMFMT = {"money": "#,##0.00", "percent": "0.0%", "int": "0"}  # what the Format buttons can set
def sheet_names(name):
    import openpyxl
    return openpyxl.load_workbook(need(name, "sheet"), read_only=True).sheetnames
def read_formats(name, index=0):
    """{'B2': {'b': 1, 'n': 'money'}} for the cells that are bold or have a number format the buttons know."""
    import openpyxl
    sheet = openpyxl.load_workbook(need(name, "sheet")).worksheets[index]
    names = {v: k for k, v in NUMFMT.items()}
    out = {}
    for row in sheet.iter_rows(max_row=MAX_ROWS, max_col=MAX_COLS):
        for c in row:
            f = {**({"b": 1} if c.font and c.font.b else {}), **({"n": names[c.number_format]} if c.number_format in names else {})}
            if f:
                out[c.coordinate] = f
    return out
def add_worksheet(name, title):
    import openpyxl
    path = need(name, "sheet")
    book = openpyxl.load_workbook(path)
    title = re.sub(r"[\\/*?:\[\]]", "", str(title)).strip()[:31]
    if not title or title in book.sheetnames:
        raise ValueError("give the new worksheet a name that is not used yet")
    book.create_sheet(title)
    keep(path)
    book.save(path)
    return book.sheetnames
def read_sheet(name, index=0):
    """One worksheet (the first by default) as rows of text; formulas stay formulas."""
    import openpyxl
    book = openpyxl.load_workbook(need(name, "sheet"))
    sheet = book.worksheets[index]
    if sheet.max_row > MAX_ROWS or sheet.max_column > MAX_COLS:
        raise ValueError(f"bigger than {MAX_ROWS} rows by {MAX_COLS} columns: open it in Excel")
    return [["" if c.value is None else str(c.value) for c in row] for row in sheet.iter_rows()]


def put(cell, text):
    text = str(text)[:2000]
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})(\.\d+)?", text.strip()):
        cell.value = float(text) if "." in text else int(text)
    else:
        cell.value = text or None
        # only plain arithmetic may be a formula; anything else (links, web calls) stays text
        if text.startswith("=") and not docs.FORMULA.fullmatch(text):
            cell.data_type = "s"


def write_sheet(name, rows, index=0, formats=None):
    """Save the grid, keeping an existing workbook's formatting and other worksheets."""
    import openpyxl
    if not isinstance(rows, list) or len(rows) > MAX_ROWS or any(not isinstance(r, list) or len(r) > MAX_COLS for r in rows):
        raise ValueError(f"at most {MAX_ROWS} rows and {MAX_COLS} columns")
    path = path_of(name, "sheet")
    docs.DOCS.mkdir(exist_ok=True)
    book = openpyxl.load_workbook(path) if path.exists() else openpyxl.Workbook()
    sheet = book.worksheets[index]
    for r in range(max(len(rows), sheet.max_row)):
        for c in range(max([sheet.max_column] + [len(x) for x in rows])):
            value = rows[r][c] if r < len(rows) and c < len(rows[r]) else ""
            cell = sheet.cell(r + 1, c + 1)
            old = "" if cell.value is None else str(cell.value)
            if old != str(value):
                put(cell, value)
    if formats is not None:
        if not isinstance(formats, dict):
            raise ValueError("formats must be a dictionary")
        for ref, f in formats.items():
            if not re.fullmatch(r"[A-Z]{1,2}[1-9]\d{0,3}", str(ref)):
                raise ValueError("bad cell name in formats")
        for ref in formats:
            sheet[ref]  # a formatted empty cell must exist to be formatted
        if True:
            for cell in list(sheet._cells.values()):  # only cells that exist: iterating a range would grow the sheet
                f = formats.get(cell.coordinate) or {}
                if bool(cell.font.b) != bool(f.get("b")):
                    cell.font = copy(cell.font)
                    cell.font = openpyxl.styles.Font(name=cell.font.name, sz=cell.font.sz, color=cell.font.color, b=bool(f.get("b")))
                want = NUMFMT.get(f.get("n"), "General")
                if cell.number_format != want and (want != "General" or cell.number_format in NUMFMT.values()):
                    cell.number_format = want
    if not path.exists():
        for cell in sheet[1]:
            cell.font = openpyxl.styles.Font(bold=True)
        for i in range(1, sheet.max_column + 1):
            sheet.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 16
    keep(path)
    book.save(path)
    return path


def parse_cells(text):
    """'A1=Rent; B1=900; B3==SUM(B1:B2)' -> [("A1", "Rent"), ...]. One per line or separated by ';'."""
    found = re.findall(r"(?:^|[;\n])\s*([A-Z]{1,2}[1-9]\d{0,3})\s*=\s*([^;\n]*)", text)
    cells = [(ref, value.strip()) for ref, value in found]
    if any(column(re.match(r"[A-Z]+", r)[0]) > MAX_COLS or int(re.search(r"\d+", r)[0]) > MAX_ROWS for r, _ in cells):
        raise ValueError(f"stay within {MAX_ROWS} rows and {MAX_COLS} columns")
    return cells


def set_cells(name, text):
    cells = parse_cells(text)
    if not cells:
        raise ValueError("give cells like A1=Rent; B1=900; B3==SUM(B1:B2)")
    rows = read_sheet(name)
    for ref, value in cells:
        c, r = column(re.match(r"[A-Z]+", ref)[0]) - 1, int(re.search(r"\d+", ref)[0]) - 1
        rows += [[] for _ in range(r + 1 - len(rows))]
        rows[r] += [""] * (c + 1 - len(rows[r]))
        rows[r][c] = value
    write_sheet(name, rows)
    return len(cells)


MONEY = re.compile(r"(?i)income|expense|amount|cost|price|total|balance|saving|spent|budget|revenue|paid")
def polish_sheet(path, chart=""):
    """What Excel users expect of a made sheet: money formats, styled header, filter, fitted columns, an optional native chart."""
    import openpyxl
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.styles import Font, PatternFill
    book = openpyxl.load_workbook(path)
    sheet = book.worksheets[0]
    heads = [c.value or "" for c in sheet[1]]
    for c in sheet[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="D9630A")
    for i, h in enumerate(heads, 1):
        letter = openpyxl.utils.get_column_letter(i)
        width = max(len(str(c.value or "")) for c in sheet[letter][:60])
        sheet.column_dimensions[letter].width = min(max(width + 3, 12), 40)
        if MONEY.search(str(h)):
            for cell in sheet[letter][1:]:
                cell.number_format = "#,##0.00"
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    last = sheet.max_row - (1 if str(sheet.cell(sheet.max_row, 1).value or "").lower().startswith("total") else 0)
    if chart in ("bar", "line") and last > 1:
        numeric = [i for i, h in enumerate(heads, 1) if i > 1 and MONEY.search(str(h)) and not str(h).lower().startswith("total")]
        if numeric:
            ch = BarChart() if chart == "bar" else LineChart()
            for i in numeric:
                ch.add_data(Reference(sheet, min_col=i, min_row=1, max_row=last), titles_from_data=True)
            ch.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=last))
            ch.width, ch.height = 22, 11
            sheet.add_chart(ch, f"{openpyxl.utils.get_column_letter(len(heads) + 2)}2")
    book.calculation.fullCalcOnLoad = True
    book.save(path)
# ---------------------------------------------------------------- slides

IMAGE = re.compile(r"\s*!\[[^\]]*\]\((media/[0-9a-f]{8,}\.png)\)\s*")
def add_image(source):
    """An uploaded picture becomes documents/media/<hash>.png (re-encoded, so it is certainly just a picture)."""
    from PIL import Image
    import hashlib
    with Image.open(source) as im:
        if im.format not in ("PNG", "JPEG", "GIF", "WEBP") or im.width * im.height > 40_000_000:
            raise ValueError("a PNG, JPEG, GIF or WEBP picture under 40 megapixels, please")
        im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
        im.thumbnail((2400, 2400))
        buf = io.BytesIO()
        im.save(buf, "PNG")
    name = hashlib.sha256(buf.getvalue()).hexdigest()[:16] + ".png"
    (docs.DOCS / "media").mkdir(parents=True, exist_ok=True)
    (docs.DOCS / "media" / name).write_bytes(buf.getvalue())
    return f"media/{name}"
def parse_deck(text):
    """Markdown -> [{title, level, lines, table, chart, notes}]. A heading or --- starts a new slide."""
    slides = []

    def new(title="", level=2):
        slides.append({"title": title, "level": level, "lines": [], "table": [], "chart": [], "notes": [], "image": ""})

    for line in THEME_MARK.sub("", text).split("\n"):
        head = re.match(r"(#{1,3})\s+(.*)", line)
        if head:
            if slides and not any(slides[-1][k] for k in ("title", "lines", "table", "chart", "image")):
                slides.pop()
            new(head[2].strip(), len(head[1]))
            continue
        if line.strip() == "---":
            new()
            continue
        if not line.strip():
            continue
        if not slides:
            new()
        slide = slides[-1]
        chart = re.match(r"(?i)\s*chart:\s*(.+)", line)
        note = re.match(r"(?i)\s*notes?:\s*(.*)", line)
        picture = IMAGE.fullmatch(line)
        if picture:
            slide["image"] = picture[1]
        elif chart:
            slide["chart"] = [(k.strip(), float(v)) for k, v in re.findall(r"([^,=]+)=\s*(-?\d+(?:\.\d+)?)", chart[1])][:24]
        elif note:
            slide["notes"].append(note[1])
        elif line.lstrip().startswith("|"):
            if not re.fullmatch(r"[|\s:-]+", line):
                slide["table"].append([c.strip() for c in line.strip().strip("|").split("|")])
        else:
            bullet = re.match(r"(\s*)(?:[-*+]|\d+[.)])\s+(.*)", line)
            depth = 1 if bullet and len(bullet[1]) >= 2 else 0
            slide["lines"].append((depth, re.sub(r"\*\*|__|`", "", bullet[2] if bullet else line.strip())))
    out = []
    for slide in slides:  # too much text for one slide continues on the next
        lines = slide["lines"]
        for i in range(0, max(1, len(lines)), 8):
            part = {**slide, "lines": lines[i:i + 8]}
            if i:
                part.update(title=slide["title"] + " (cont.)", table=[], chart=[], notes=[], image="")
            out.append(part)
    if len(out) > MAX_SLIDES:
        raise ValueError(f"at most {MAX_SLIDES} slides")
    return out


def to_pptx(text):
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches, Pt

    mark = THEME_MARK.match(text)
    back, accent, ink = (RGBColor.from_string(c) for c in THEMES.get(mark[1] if mark else "", THEMES["clean"]))
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)

    def place(shape, left, top, width, height):
        shape.left, shape.top, shape.width, shape.height = Inches(left), Inches(top), Inches(width), Inches(height)

    def paint(frame, size, colour, bold=False):
        frame.word_wrap = True
        for p in frame.paragraphs:
            p.font.size, p.font.color.rgb, p.font.bold = Pt(size), colour, bold

    for number, s in enumerate(parse_deck(text) or [{"title": "Empty", "level": 1, "lines": [], "table": [], "chart": [], "notes": [], "image": ""}]):
        cover = number == 0 and s["level"] == 1 and not s["table"] and not s["chart"] and not s["image"]
        slide = deck.slides.add_slide(deck.slide_layouts[0 if cover else 1])
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = back
        title, body = slide.shapes.title, slide.placeholders[1]
        title.text = s["title"]
        if cover:
            place(title, 0.8, 2.0, 11.7, 1.8)
            place(body, 0.8, 4.1, 11.7, 2.0)
        else:
            place(title, 0.8, 0.4, 11.7, 1.2)
        paint(title.text_frame, 44 if cover else 32, accent, True)
        extra = s["table"] or s["chart"] or s["image"]
        if s["lines"]:
            if not cover:
                place(body, 0.8, 1.8, 5.4 if extra else 11.7, 5.2)
            body.text = "\n".join(line for _, line in s["lines"])
            for p, (depth, _) in zip(body.text_frame.paragraphs, s["lines"]):
                p.level = depth
            paint(body.text_frame, 18 if extra or len(s["lines"]) > 6 else 24, ink)
        else:
            body._element.getparent().remove(body._element)
        left, width = (6.5, 6.0) if s["lines"] else (0.8, 11.7)
        if s["image"]:
            from PIL import Image
            path = docs.DOCS / s["image"]
            if path.is_file():
                with Image.open(path) as im:
                    ratio = im.width / im.height
                box_w, box_h = width, 4.8
                w, h = (box_w, box_w / ratio) if box_w / ratio <= box_h else (box_h * ratio, box_h)
                slide.shapes.add_picture(str(path), Inches(left + (box_w - w) / 2), Inches(1.9), Inches(w), Inches(h))
        elif s["table"]:
            cols = min(8, max(map(len, s["table"])))
            rows = s["table"][:12]
            table = slide.shapes.add_table(len(rows), cols, Inches(left), Inches(1.9), Inches(width), Inches(0.45 * len(rows))).table
            for r, row in enumerate(rows):
                for c in range(cols):
                    cell = table.cell(r, c)
                    cell.text = row[c] if c < len(row) else ""
                    paint(cell.text_frame, 16, RGBColor(0x22, 0x22, 0x22) if r else RGBColor(0xFF, 0xFF, 0xFF), not r)
        elif s["chart"]:
            data = CategoryChartData()
            data.categories = [k for k, _ in s["chart"]]
            data.add_series(s["title"] or "Values", [v for _, v in s["chart"]])
            chart = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(left), Inches(1.9), Inches(width), Inches(4.8), data).chart
            chart.has_legend = False
            chart.font.color.rgb, chart.font.size = ink, Pt(14)
            series = chart.plots[0].series[0].format.fill
            series.solid()
            series.fore_color.rgb = accent
        if s["notes"]:
            slide.notes_slide.notes_text_frame.text = "\n".join(s["notes"])
    buf = io.BytesIO()
    deck.save(buf)
    return buf.getvalue()


def read_deck(name):
    return need(name, "deck").read_text()


def write_deck(name, text, theme=None):
    """documents/<slug>.deck (Markdown) and its .pptx."""
    path = path_of(name, "deck")
    docs.DOCS.mkdir(exist_ok=True)
    mark = THEME_MARK.match(text) or (path.exists() and THEME_MARK.match(path.read_text()))
    theme = theme or (mark[1] if mark else "clean")
    if theme not in THEMES:
        raise ValueError(f"theme must be one of: {', '.join(THEMES)}")
    text = f"<!-- theme: {theme} -->\n{THEME_MARK.sub('', text)}"
    data = to_pptx(text)  # fails before anything is overwritten
    if path.exists() and path.read_text() != text:
        keep(path)
    path.write_text(text)
    path.with_suffix(".pptx").write_bytes(data)
    return path.with_suffix(".pptx")


# ---------------------------------------------------------------- opening other people's files

def pptx_markdown(path):
    from pptx import Presentation
    out = []
    for number, slide in enumerate(Presentation(path).slides):
        title = slide.shapes.title
        out.append(f"{'#' if not number else '##'} {title.text if title is not None else f'Slide {number + 1}'}")
        for shape in slide.shapes:
            if title is not None and shape.shape_id == title.shape_id:
                continue
            if shape.has_text_frame:
                out += [("  " if p.level else "") + "- " + p.text for p in shape.text_frame.paragraphs if p.text.strip()]
            elif shape.has_table:
                out += ["| " + " | ".join(c.text for c in row.cells) + " |" for row in shape.table.rows]
        out.append("")
    return "\n".join(out)


def xlsx_text(path):
    import openpyxl
    book = openpyxl.load_workbook(path, read_only=True)
    out = []
    for sheet in book.worksheets[:5]:
        out.append(f"[sheet {sheet.title}]")
        for row in sheet.iter_rows(max_row=200, max_col=MAX_COLS):
            out.append(",".join("" if c.value is None else str(c.value) for c in row))
    return "\n".join(out)


SOFFICE = "/Applications/LibreOffice.app/Contents/MacOS/soffice"
_lo = threading.Lock()  # one conversion at a time: it is about 300-400 MB while it runs, and nothing when it is done
LEGACY = {".doc": ".docx", ".rtf": ".docx", ".odt": ".docx", ".xls": ".xlsx", ".ods": ".xlsx", ".ppt": ".pptx", ".odp": ".pptx"}
def convert(source, suffix):
    """LibreOffice, headless, only while converting (e.g. docx to pdf, xls to xlsx). Returns the new file's bytes."""
    if not os.path.exists(SOFFICE):
        raise ValueError("LibreOffice is not installed")
    if free_pct() < 15:
        raise ValueError("not enough free memory for a conversion right now; close something and try again")
    with _lo, tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "in" + source.suffix.lower())
        shutil.copy(source, src)
        (ROOT / "run").mkdir(exist_ok=True)
        # an opened file may link to the web or to this network: the converter gets no network at all
        cmd = ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network-outbound (remote ip))", "/usr/bin/nice", "-n", "19", SOFFICE, "--headless", "--norestore", "--nolockcheck", "--nologo",
               f"-env:UserInstallation={(ROOT / 'run' / 'lo-profile').as_uri()}", "--convert-to", suffix.lstrip("."), "--outdir", d, src]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            proc.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            raise ValueError("the conversion took too long and was stopped")
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # nothing of it stays in memory
            except ProcessLookupError:
                pass
        out = os.path.join(d, "in" + suffix)
        if not os.path.exists(out):
            raise ValueError("the conversion failed")
        return open(out, "rb").read()
def import_file(source):
    """An uploaded Word, Excel or PowerPoint file becomes a new item; nothing existing is replaced."""
    import files
    ext = source.suffix.lower()
    if ext in LEGACY:  # old Word, Excel and PowerPoint (and OpenDocument) files are converted first
        with tempfile.TemporaryDirectory() as d:
            modern = Path(d) / (re.sub(r"^[0-9a-f]{8}-", "", source.stem) + LEGACY[ext])
            modern.write_bytes(convert(source, LEGACY[ext]))
            return import_file(modern)
    kind = {".xlsx": "sheet", ".pptx": "deck", ".docx": "doc", ".md": "doc", ".txt": "doc", ".csv": "sheet"}.get(ext)
    if not kind:
        raise ValueError("I can open .docx, .xlsx, .pptx, .csv, .md, .txt and, with LibreOffice, .doc .xls .ppt .rtf .odt .ods .odp")
    stem = re.sub(r"^[0-9a-f]{8}-", "", source.stem) or "imported"
    existing = docs.listing() if kind == "doc" else listing(kind)
    name = docs.path_for(stem).stem
    number = 2
    while name in existing:
        name, number = f"{docs.path_for(stem).stem}-{number}", number + 1
    docs.DOCS.mkdir(exist_ok=True)
    if ext == ".xlsx":
        shutil.copy(source, path_of(name, "sheet"))
        read_sheet(name)
    elif ext == ".csv":
        import csv
        write_sheet(name, [r[:MAX_COLS] for r in csv.reader(io.StringIO(source.read_text(errors="replace")))][:MAX_ROWS])
    elif ext == ".pptx":
        write_deck(name, pptx_markdown(source))
    elif ext == ".docx" and os.path.exists(docs.PANDOC):  # headings, lists, tables, footnotes and pictures survive
        media = docs.DOCS / "media" / name
        md = docs.pandoc(["-f", "docx", "-t", "gfm+footnotes+tex_math_dollars-raw_html", f"--extract-media={media}",
                          str(source)]).decode()
        docs.write(name, md.replace(str(media), f"media/{name}"))
    else:  # text only: Word formatting is not carried over
        docs.write(name, files.extract(source)[1])
    return {"kind": kind, "name": name}
