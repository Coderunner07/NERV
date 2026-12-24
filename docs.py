"""School documents: Markdown files in ./documents, each with a Word copy next to it. Standard library only."""
import json, subprocess, os, csv, io, re, shutil, time, zipfile
from xml.sax.saxutils import escape
from common import ROOT
from tools import ToolError, apply_edit

DOCS = ROOT / "documents"
# font, size (half points), line spacing (240 = single), heading colour, centred title
STYLES = {"essay": ("Times New Roman", 24, 480, "000000", True),   # double spaced, the usual school hand-in
          "report": ("Arial", 22, 300, "1F4E79", True),
          "notes": ("Arial", 20, 240, "7A3D0C", False)}
MARK = re.compile(r"\A<!-- style: (\w+) -->\n?")  # first line of the Markdown, so the style travels with the file


def split_style(text):
    m = MARK.match(text)
    return (m[1] if m and m[1] in STYLES else "essay"), MARK.sub("", text)


def path_for(name):
    """documents/<slug>.md for a title or file name; never leaves the folder."""
    slug = re.sub(r"[^\w-]+", "-", re.sub(r"\.(md|docx)$", "", str(name).strip().lower())).strip("-")[:60]
    if not slug:
        raise ValueError("give the document a title")
    return DOCS / f"{slug}.md"


def listing():
    return [p.stem for p in sorted(DOCS.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)]


def read(name):
    path = path_for(name)
    if not path.exists():
        raise ValueError(f"no document {name!r}; there are: {', '.join(listing()) or 'none'}")
    return path.read_text()


def comments(name):
    path = path_for(name).with_suffix(".comments.json")
    return json.loads(path.read_text()) if path.exists() else []


def comment(name, action, text="", quote="", cid=0):
    """Margin notes for a document: add (on a quote), resolve (toggle) or delete. Kept beside it, never inside the text."""
    items, path = comments(name), path_for(name).with_suffix(".comments.json")
    if action == "add":
        if not str(text).strip() or len(items) >= 200:
            raise ValueError("write the comment first (at most 200 per document)")
        items.append({"id": max([c["id"] for c in items] + [0]) + 1, "text": str(text).strip()[:1000],
                      "quote": str(quote)[:200], "time": time.strftime("%Y-%m-%d %H:%M"), "done": False})
    elif action == "resolve":
        for c in items:
            c["done"] = (not c["done"]) if c["id"] == cid else c["done"]
    elif action == "delete":
        items = [c for c in items if c["id"] != cid]
    else:
        raise ValueError("unknown action")
    if not path_for(name).exists():
        raise ValueError("save the document first")
    path.write_text(json.dumps(items))
    return items


def versions(name):
    """Earlier saved versions, newest first, as timestamps."""
    stem = path_for(name).stem
    return sorted((m[1] for p in (DOCS / "history").glob(f"{stem}-*.md") if (m := re.fullmatch(re.escape(stem) + r"-(\d{8}-\d{6})\.md", p.name))), reverse=True)


def version_text(name, stamp):
    if not re.fullmatch(r"\d{8}-\d{6}", str(stamp)) or stamp not in versions(name):
        raise ValueError("no such version")
    return (DOCS / "history" / f"{path_for(name).stem}-{stamp}.md").read_text()


PANDOC = shutil.which("pandoc") or "/opt/homebrew/bin/pandoc"
RICH = re.compile(r"!\[[^\]]*\]\([^)]+\)|\[\^[^\]]+\]|(?<!\\)\$[^$\n]+\$|^\[TOC\]\s*$", re.M)  # what the small built-in writer lacks
def pandoc(args, data=None, timeout=60):
    """Run the open-source converter (about 70-110 MB for a second). Never raw HTML or LaTeX from the text."""
    r = subprocess.run([PANDOC, *args], input=data, capture_output=True, timeout=timeout, cwd=DOCS)
    if r.returncode:
        raise ValueError("conversion failed: " + r.stderr.decode(errors="replace")[:300])
    return r.stdout
def pandoc_docx(markdown):
    def only_here(m):  # an image may come from documents/ only, never from elsewhere on the disk
        path = (DOCS / m[2]).resolve()
        return m[0] if path.is_relative_to(DOCS.resolve()) and path.is_file() else m[1] or "image"
    text = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)[^)]*\)", lambda m: only_here((m[0], m[1], m[2])), markdown)
    toc = ["--toc"] if re.search(r"(?m)^\[TOC\]\s*$", text) else []
    text = re.sub(r"(?m)^\[TOC\]\s*$", "", text)
    out = DOCS / f".tmp-{os.getpid()}.docx"
    try:
        pandoc(["-f", "markdown-raw_html-raw_tex-raw_attribute+footnotes+tex_math_dollars", "-t", "docx", *toc,
                "-o", str(out)], text.encode())
        return out.read_bytes()
    finally:
        out.unlink(missing_ok=True)
def write(name, text, style=None):
    """Save Markdown and its .docx. The previous version is kept in documents/history."""
    path = path_for(name)
    DOCS.mkdir(exist_ok=True)
    if style and style not in STYLES:
        raise ValueError(f"style must be one of: {', '.join(STYLES)}")
    if not style and not MARK.match(text) and path.exists():  # a rewrite keeps the style it had
        style = split_style(path.read_text())[0]
    if style:
        text = f"<!-- style: {style} -->\n{split_style(text)[1]}"
    if path.exists() and path.read_text() != text:
        (DOCS / "history").mkdir(exist_ok=True)
        shutil.copy(path, DOCS / "history" / f"{path.stem}-{time.strftime('%Y%m%d-%H%M%S')}.md")
    path.write_text(text)
    body = split_style(text)[1]
    try:
        docx = pandoc_docx(body) if RICH.search(body) and os.path.exists(PANDOC) else to_docx(text)
    except (ValueError, OSError, subprocess.SubprocessError):
        docx = to_docx(text)  # the converter is a bonus; the document is saved either way
    path.with_suffix(".docx").write_bytes(docx)
    return path


def append(name, text):
    return write(name, read(name).rstrip() + "\n\n" + text.strip() + "\n")


def edit(name, old, new):
    try:
        return write(name, apply_edit(read(name), old, new))
    except ToolError as e:
        raise ValueError(str(e))


# ---------------------------------------------------------------- Markdown -> Word

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
INLINE = re.compile(r"(\*\*.+?\*\*|__.+?__|\*[^*\s][^*]*?\*|`[^`]+`|\[[^\]]+\]\([^)]+\))")


def _run(text, props=""):
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)  # not allowed in XML
    return f'<w:r>{f"<w:rPr>{props}</w:rPr>" if props else ""}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _runs(text, base=""):
    out = []
    for part in INLINE.split(text):
        if not part:
            continue
        if part[:2] in ("**", "__") and len(part) > 4:
            out.append(_run(part[2:-2], base + "<w:b/>"))
        elif part[0] == "*" and len(part) > 2 and part[-1] == "*":
            out.append(_run(part[1:-1], base + "<w:i/>"))
        elif part[0] == "`" and len(part) > 2:
            out.append(_run(part[1:-1], base + '<w:rFonts w:ascii="Menlo" w:hAnsi="Menlo"/>'))
        elif part[0] == "[" and "](" in part:
            label, url = part[1:-1].split("](", 1)
            out.append(_run(f"{label} ({url})", base))
        else:
            out.append(_run(part, base))
    return "".join(out)


def _para(text, style="", base=""):
    props = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{props}{_runs(text, base)}</w:p>"


def _table(rows):
    border = "".join(f'<w:{side} w:val="single" w:sz="4" w:color="888888"/>'
                     for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    cells = [r for r in cells if not all(re.fullmatch(r":?-+:?", c) for c in r)]
    width = max(len(r) for r in cells)
    body = "".join("<w:tr>" + "".join(
        f"<w:tc><w:p>{_runs(c, '<w:b/>' if i == 0 else '')}</w:p></w:tc>" for c in r + [""] * (width - len(r))) + "</w:tr>"
        for i, r in enumerate(cells))
    return (f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{border}</w:tblBorders></w:tblPr>'
            f'<w:tblGrid>{"<w:gridCol/>" * width}</w:tblGrid>{body}</w:tbl><w:p/>')


def _body(markdown):
    lines, out, i, paragraph = markdown.splitlines(), [], 0, []

    def flush():
        if paragraph:
            out.append(_para(" ".join(paragraph)))
            paragraph.clear()

    while i < len(lines):
        line = lines[i].rstrip()
        heading = re.match(r"(#{1,3})\s+(.*)", line)
        item = re.match(r"\s*([-*+]|\d+[.)])\s+(.*)", line)
        if line.startswith("```"):
            flush()
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                out.append(f'<w:p><w:pPr><w:pStyle w:val="Code"/></w:pPr>{_run(lines[i])}</w:p>')
                i += 1
        elif line.lstrip().startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(lines[i])
                i += 1
            out.append(_table(rows))
            continue
        elif heading:
            flush()
            out.append(_para(heading[2], f"Heading{len(heading[1])}"))
        elif item:
            flush()
            out.append(_para(item[2], "ListNumber" if item[1][0].isdigit() else "ListBullet"))
        elif line.startswith(">"):
            flush()
            out.append(_para(line.lstrip("> "), "Quote"))
        elif not line.strip():
            flush()
        else:
            paragraph.append(line.strip())
        i += 1
    flush()
    return "".join(out)


def _styles(look):
    font, size, line, colour, centred = STYLES[look]
    def style(ident, name, run="", para=""):
        return (f'<w:style w:type="paragraph" w:styleId="{ident}"><w:name w:val="{name}"/>'
                f'<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr>{para}</w:pPr><w:rPr>{run}</w:rPr></w:style>')

    centre = '<w:jc w:val="center"/>' if centred else ""
    heading = lambda n, extra: style(
        f"Heading{n}", f"heading {n}", f'<w:b/><w:color w:val="{colour}"/><w:sz w:val="{size + extra}"/>',
        f'<w:keepNext/><w:spacing w:before="240" w:after="120"/>{centre if n == 1 else ""}'
        f'<w:outlineLvl w:val="{n - 1}"/>')
    listed = lambda ident, name, num: style(ident, name, para=f'<w:numPr><w:numId w:val="{num}"/></w:numPr>')
    return (f'<w:styles {W}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="{font}" w:hAnsi="{font}"/>'
            f'<w:sz w:val="{size}"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="160" w:line="{line}" w:lineRule="auto"/>'
            '</w:pPr></w:pPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
            + heading(1, 8) + heading(2, 4) + heading(3, 0) + listed("ListBullet", "List Bullet", 1)
            + listed("ListNumber", "List Number", 2) + style("Quote", "Quote", "<w:i/>", '<w:ind w:left="720"/>')
            + style("Code", "Code", '<w:rFonts w:ascii="Menlo" w:hAnsi="Menlo"/><w:sz w:val="20"/>', '<w:spacing w:after="0"/>')
            + "</w:styles>")


def _numbering():
    def level(ident, fmt, text):
        return (f'<w:abstractNum w:abstractNumId="{ident}"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/>'
                f'<w:lvlText w:val="{text}"/><w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>')

    return (f'<w:numbering {W}>{level(0, "bullet", "•")}{level(1, "decimal", "%1.")}'
            '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num><w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>'
            "</w:numbering>")


# ---------------------------------------------------------------- CSV -> Excel

# only arithmetic on this sheet: a formula must not be able to link out or call the web
FORMULA = re.compile(r"=(?:SUM|AVERAGE|MIN|MAX|COUNT|ROUND|ABS|IF|[A-Z]{1,2}[0-9]{1,4}|[0-9.]+|[-+*/():,<> ])+")


def _column(i):
    return (_column(i // 26 - 1) if i >= 26 else "") + chr(65 + i % 26)


def to_xlsx(rows):
    def cell(ref, value, head):
        value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value.strip())
        if not value:
            return ""
        style = ' s="1"' if head else ' s="2"'
        if value.startswith("=") and FORMULA.fullmatch(value):
            return f'<c r="{ref}"{style}><f>{escape(value[1:])}</f></c>'
        if not head and re.fullmatch(r"-?\d+(\.\d+)?", value):
            return f'<c r="{ref}"{style}><v>{value}</v></c>'
        return f'<c r="{ref}"{style if head else ""} t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>'

    data = "".join(f'<row r="{r}">' + "".join(cell(f"{_column(c)}{r}", v, r == 1) for c, v in enumerate(row)) + "</row>"
                   for r, row in enumerate(rows, 1))
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006"
    ct = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    return _zip({
        "[Content_Types].xml": f'<Types xmlns="{pkg}/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{ct}.sheet.main+xml"/>'
            f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{ct}.worksheet+xml"/>'
            f'<Override PartName="/xl/styles.xml" ContentType="{ct}.styles+xml"/></Types>',
        "_rels/.rels": f'<Relationships xmlns="{pkg}/relationships"><Relationship Id="rId1" '
            f'Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{pkg}/relationships">'
            f'<Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{rel}/styles" Target="styles.xml"/></Relationships>',
        "xl/workbook.xml": f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/>'
            '</sheets><calcPr fullCalcOnLoad="1"/></workbook>',
        "xl/styles.xml": f'<styleSheet xmlns="{main}"><fonts count="2"><font><sz val="12"/><name val="Calibri"/></font>'
            '<font><b/><sz val="12"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border/></borders>'
            '<cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="3"><xf/><xf fontId="1" applyFont="1"/>'
            '<xf numFmtId="4" applyNumberFormat="1"/></cellXfs></styleSheet>',
        "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{main}"><sheetViews><sheetView workbookViewId="0">'
            '<pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews>'
            f'<cols><col min="1" max="{max(map(len, rows))}" width="18" customWidth="1"/></cols><sheetData>{data}</sheetData></worksheet>',
    })


MONTHS = ("January February March April May June July August September October November December").split()
SUMMABLE = re.compile(r"(?i)income|expense|amount|cost|price|total|balance|saving|spent|budget|hours|revenue|paid")


def sheet_rows(columns, rows):
    """Header + rows, with the formulas a small model gets wrong added here: Balance and a Total row."""
    parse = lambda text: [r for r in csv.reader(io.StringIO(text.strip()), skipinitialspace=True) if r]
    head = (parse(columns) or [[]])[0]
    body = [[m] for m in MONTHS] if rows.strip().lower() == "months" else parse(rows.replace(";", "\n"))
    if not head:
        raise ValueError("give the column names, comma separated")
    find = lambda pattern: next((i for i, name in enumerate(head) if re.search(pattern, name, re.I)), None)
    income, expense = find("income|revenue"), find("expense|cost|spent")
    balance = find("balance")
    if income is not None and expense is not None and balance is None:
        head, balance = head + ["Balance"], len(head)
    body = [(r + [""] * len(head))[:len(head)] for r in body]
    if None not in (income, expense, balance):
        for n, r in enumerate(body, 2):
            r[balance] = r[balance] or f"={_column(income)}{n}-{_column(expense)}{n}"
    sums = [i for i in range(1, len(head)) if SUMMABLE.search(head[i])]
    if body and sums and not body[-1][0].lower().startswith("total"):
        last = len(body) + 1
        body.append(["Total"] + [f"=SUM({_column(i)}2:{_column(i)}{last})" if i in sums else "" for i in range(1, len(head))])
    return [head] + body


def write_sheet(name, columns, rows=""):
    """documents/<slug>.xlsx"""
    rows = sheet_rows(columns, rows)
    if len(rows) > 2000 or max(map(len, rows)) > 60:
        raise ValueError("at most 2000 rows and 60 columns")
    path = path_for(name).with_suffix(".xlsx")
    DOCS.mkdir(exist_ok=True)
    if path.exists():  # never lose figures you typed into an earlier one
        (DOCS / "history").mkdir(exist_ok=True)
        shutil.copy(path, DOCS / "history" / f"{path.stem}-{time.strftime('%Y%m%d-%H%M%S')}.xlsx")
    path.write_bytes(to_xlsx(rows))
    return path


def write_chart(name, labels, values, kind="bar"):
    """documents/<slug>.svg: a bar or line chart. labels and values are comma separated."""
    names = [x.strip() for x in str(labels).split(",")]
    try:
        nums = [float(x) for x in str(values).split(",")]
    except ValueError:
        raise ValueError("values must be numbers separated by commas")
    if not 0 < len(nums) == len(names) <= 40:
        raise ValueError("give the same number of labels and values, at most 40")
    low, high = min(0, *nums), max(0, *nums)
    y = lambda v: 360 - (v - low) / ((high - low) or 1) * 300
    slot = 720 / len(nums)
    x = lambda i: 40 + slot * (i + 0.5)
    text = lambda px, py, s, size=13: (f'<text x="{px:.0f}" y="{py:.0f}" font-size="{size}" text-anchor="middle">'
                                       f'{escape(re.sub(r"[^ -~\u00a0-\ud7ff]", "", s)[:40])}</text>')
    body = [text(400, 30, str(name), 20), f'<line x1="40" x2="760" y1="{y(0):.0f}" y2="{y(0):.0f}" stroke="#888"/>']
    if kind == "line":
        points = " ".join(f"{x(i):.0f},{y(v):.0f}" for i, v in enumerate(nums))
        body.append(f'<polyline points="{points}" fill="none" stroke="#d9630a" stroke-width="3"/>')
    for i, (label, v) in enumerate(zip(names, nums)):
        if kind == "line":
            body.append(f'<circle cx="{x(i):.0f}" cy="{y(v):.0f}" r="4" fill="#d9630a"/>')
        else:
            body.append(f'<rect x="{x(i) - slot * 0.35:.1f}" y="{min(y(v), y(0)):.1f}" width="{slot * 0.7:.1f}" '
                        f'height="{abs(y(v) - y(0)):.1f}" fill="#d9630a"/>')
        body.append(text(x(i), min(y(v), y(0)) - 6, f"{v:g}", 11))
        body.append(text(x(i), 385, label[:int(slot / 7) or 1], 11))
    path = path_for(name).with_suffix(".svg")
    DOCS.mkdir(exist_ok=True)
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 400" font-family="Arial">'
                    '<rect width="800" height="400" fill="#fff"/>' + "".join(body) + "</svg>")
    return path


def _zip(parts):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, xml in parts.items():
            z.writestr(name, '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' + xml)
    return buf.getvalue()


def to_docx(markdown):
    look, markdown = split_style(markdown)
    ct = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    parts = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            + "".join(f'<Override PartName="/word/{n}.xml" ContentType="{ct}.{t}+xml"/>'
                      for n, t in (("document", "document.main"), ("styles", "styles"), ("numbering", "numbering"), ("footer", "footer")))
            + "</Types>",
        "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{rel}/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/_rels/document.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{rel}/styles" Target="styles.xml"/>'
            f'<Relationship Id="rId2" Type="{rel}/numbering" Target="numbering.xml"/>'
            f'<Relationship Id="rId3" Type="{rel}/footer" Target="footer.xml"/></Relationships>',
        "word/document.xml": f'<w:document {W}><w:body>{_body(markdown)}<w:sectPr>'
            f'<w:footerReference xmlns:r="{rel}" w:type="default" r:id="rId3"/><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body></w:document>',
        "word/styles.xml": _styles(look),
        "word/footer.xml": f'<w:ftr {W}><w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
            '<w:fldSimple w:instr="PAGE"><w:r><w:t>1</w:t></w:r></w:fldSimple></w:p></w:ftr>',
        "word/numbering.xml": _numbering(),
    }
    return _zip(parts)
