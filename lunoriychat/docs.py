"""Reads documents without an office program: Word, Excel, PowerPoint, OpenDocument, PDF, tables and plain text become Markdown."""
import csv
import datetime
import io
import os
import re
import zipfile
from xml.etree import ElementTree

PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp")   # what both services take as a picture
SHOWN = PICTURES + (".svg", ".avif", ".heic", ".jxl", ".bmp", ".tif", ".tiff", ".ico")
FILMS = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".mp3", ".flac", ".ogg", ".opus", ".wav", ".m4a")
PAPERS = (".docx", ".xlsx", ".xlsm", ".pptx", ".odt", ".csv", ".tsv")
LARGE = 60_000_000


class Unreadable(Exception):
    """The message is for the user."""


def kind(path):
    end = os.path.splitext(path)[1].lower()
    if os.path.isdir(path):
        return "folder"
    if end in SHOWN:
        return "picture"
    if end in FILMS:
        return "film"
    if end == ".pdf":
        return "pdf"
    if end in PAPERS:
        return "paper"
    if end in (".md", ".markdown"):
        return "note"
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        if b"\0" in head:
            return "other"
        head.decode("utf-8", "strict" if len(head) < 4096 else "ignore")
        return "text"
    except (OSError, UnicodeDecodeError):
        return "other"


def words(path, rows=5000):
    """The text of a file as Markdown."""
    end = os.path.splitext(path)[1].lower()
    try:
        if end == ".pdf":
            return pdf(path)
        if end in (".csv", ".tsv"):
            return sheet(path, rows)
        if end in PAPERS:
            with zipfile.ZipFile(path) as z:
                return {".docx": docx, ".pptx": pptx, ".odt": odt}.get(end, xlsx)(z, rows)
        with open(path, encoding="utf-8") as f:
            return f.read()
    except UnicodeDecodeError:
        raise Unreadable("This kind of file cannot be read as text")
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, ValueError, IndexError, csv.Error, RuntimeError, NotImplementedError):
        raise Unreadable("This document is damaged or protected with a password")
    except OSError as e:
        raise Unreadable(e.strerror or "This file cannot be opened")


def pdf(path):
    import gi
    gi.require_version("Poppler", "0.18")
    from gi.repository import Gio, GLib, Poppler
    try:
        d = Poppler.Document.new_from_gfile(Gio.File.new_for_path(path), None, None)
    except GLib.Error:
        raise Unreadable("This document is damaged or protected with a password")
    said = "\n\n".join((d.get_page(i).get_text() or "").strip() for i in range(d.get_n_pages())).strip()
    if not said:
        raise Unreadable("This PDF has no text in it, only pictures of pages")
    return said


# ---- small helpers for the XML inside office files
def tree(z, name):
    if z.getinfo(name).file_size > LARGE:
        raise Unreadable("This document is too large")
    return ElementTree.fromstring(z.read(name))


def tag(e):
    return e.tag.rpartition("}")[2] if isinstance(e.tag, str) else ""


def attr(e, name):
    return next((v for k, v in e.attrib.items() if k.rpartition("}")[2] == name), "") if e is not None else ""


def child(e, name):
    return next((c for c in e if tag(c) == name), None) if e is not None else None


def grid(rows):
    """Rows of texts as a Markdown table"""
    wide = max((len(r) for r in rows), default=0)
    if not wide:
        return ""
    line = ["| " + " | ".join(re.sub(r"\s*\n\s*", " ", c).replace("|", "\\|") for c in r + [""] * (wide - len(r))) + " |" for r in rows]
    return "\n".join([line[0], "|" + " --- |" * wide, *line[1:]])


def cut(rows, limit):
    return grid(rows[:limit]) + (f"\n\n*Only the first {limit} rows are shown.*" if len(rows) > limit else "")


def marked(s, sign):
    """Signs belong around the words, not around the space next to them."""
    core = s.strip()
    return s if not core or sign in core else s.replace(core, sign + core + sign, 1)


def docx(z, rows):
    def paragraph(p):
        said, look = "", child(p, "pPr")
        for r in p.iter():
            if tag(r) != "r":
                continue
            t = "".join(c.text or "" if tag(c) == "t" else "\t" if tag(c) == "tab" else "\n" if tag(c) in ("br", "cr") else "" for c in r)
            how = child(r, "rPr")
            on = {tag(c) for c in how if attr(c, "val") not in ("0", "false")} if how is not None else set()
            said += marked(marked(t, "**") if "b" in on else t, "*") if "i" in on else marked(t, "**") if "b" in on else t
        said = said.replace("****", "")
        style = attr(child(look, "pStyle"), "val").lower()
        if said.strip() and (m := re.match(r"(?:heading|.?berschrift)\s*(\d)", style)):
            return "#" * min(6, int(m[1])) + " " + said.replace("**", "").replace("\n", " ")
        if said.strip() and style in ("title", "titel"):
            return "# " + said.replace("**", "").replace("\n", " ")
        number = child(look, "numPr")
        if said.strip() and (number is not None or style.startswith("list")):
            deep = attr(child(number, "ilvl"), "val")
            return "  " * int(deep or 0) + "- " + said.replace("\n", " ")
        return said

    def walk(e):
        out = []
        for c in e:
            if tag(c) == "p":
                out.append(paragraph(c))
            elif tag(c) == "tbl":
                out.append(cut([["\n".join(walk(cell)).strip() for cell in r if tag(cell) == "tc"] for r in c if tag(r) == "tr"], rows))
            elif tag(c) in ("sdt", "sdtContent"):
                out += walk(c)
        return out
    return "\n\n".join(x for x in walk(child(tree(z, "word/document.xml"), "body")) if x.strip())


def odt(z, rows):
    def plain(e):
        said = e.text or ""
        for c in e:
            said += {"tab": "\t", "line-break": "\n", "s": " " * int(attr(c, "c") or 1)}.get(tag(c)) or ("" if tag(c) in ("annotation", "note") else plain(c))
            said += c.tail or ""
        return said

    def walk(e, deep=-1):
        out = []
        for c in e:
            if tag(c) == "h":
                out.append("#" * min(6, int(attr(c, "outline-level") or 1)) + " " + plain(c))
            elif tag(c) == "p":
                out.append(("  " * deep + "- " if deep >= 0 else "") + plain(c))
            elif tag(c) == "list":
                out += walk(c, deep + 1)
            elif tag(c) == "table":
                out.append(cut([["\n".join(walk(cell)) for cell in r if tag(cell) == "table-cell"] for r in c.iter() if tag(r) == "table-row"], rows))
            elif tag(c) in ("section", "list-item", "list-header"):
                out += walk(c, deep)
        return out
    return "\n\n".join(x for x in walk(child(child(tree(z, "content.xml"), "body"), "text")) if x.strip())


def pptx(z, _rows):
    out = []
    for name in sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[-1])):
        out.append(f"## Slide {len(out) + 1}")
        said = [("".join(t.text or "" for t in p.iter() if tag(t) == "t")).strip() for p in tree(z, name).iter() if tag(p) == "p"]
        out[-1] += "".join("\n\n" + s for s in said if s)
    return "\n\n".join(out)


def xlsx(z, rows):
    names = set(z.namelist())
    shared = ["".join(t.text or "" for t in si.iter() if tag(t) == "t") for si in tree(z, "xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in names else []
    days = []   # which cell styles are dates
    if "xl/styles.xml" in names:
        s = tree(z, "xl/styles.xml")
        own = {attr(f, "numFmtId") for f in s.iter() if tag(f) == "numFmt" and re.search(r"[ymdh]", re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", attr(f, "formatCode")).lower())}
        for x in child(s, "cellXfs") if child(s, "cellXfs") is not None else []:
            n = attr(x, "numFmtId")
            days.append(n in own or n.isdigit() and (14 <= int(n) <= 22 or 45 <= int(n) <= 47))

    def value(c):
        how, v = attr(c, "t"), child(c, "v")
        if how == "inlineStr":
            return "".join(t.text or "" for t in c.iter() if tag(t) == "t")
        v = v.text or "" if v is not None else ""
        if how == "s":
            return shared[int(v)] if v else ""
        if how == "b":
            return "Yes" if v == "1" else "No"
        if how or not v:
            return v
        n, look = float(v), int(attr(c, "s") or 0)
        if look < len(days) and days[look] and 0 <= n < 2_900_000:
            t = datetime.datetime(1899, 12, 30) + datetime.timedelta(seconds=round(n * 86400))
            return t.strftime("%H:%M" if n < 1 else "%Y-%m-%d" if n == int(n) else "%Y-%m-%d %H:%M")
        return f"{n:.12g}"

    links = {attr(r, "Id"): attr(r, "Target") for r in tree(z, "xl/_rels/workbook.xml.rels")}
    out = []
    for s in tree(z, "xl/workbook.xml").iter():
        if tag(s) != "sheet":
            continue
        where = links.get(s.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id", ""), "")
        name = where.lstrip("/") if where.startswith("/") else "xl/" + where
        if name not in names or "worksheets" not in name:
            continue
        table = []
        for r in tree(z, name).iter():
            if tag(r) != "row":
                continue
            line = {}
            for c in r:
                if tag(c) == "c":
                    at = 0
                    for letter in re.match(r"[A-Z]*", attr(c, "r"))[0]:
                        at = at * 26 + ord(letter) - 64
                    at = at - 1 if at else len(line)
                    if at < 60 and (v := value(c)):
                        line[at] = v
            if line:
                table.append([line.get(i, "") for i in range(max(line) + 1)])
            if len(table) > rows:
                break
        out.append(f"## {attr(s, 'name')}\n\n" + (cut(table, rows) or "*Empty*"))
    return "\n\n".join(out)


def sheet(path, rows):
    with open(path, "rb") as f:
        raw = f.read(LARGE)
    try:
        said = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        said = raw.decode("cp1252", "replace")   # how Excel saves it
    first = said.partition("\n")[0]
    by = max("\t;,|", key=first.count)
    table = []
    for r in csv.reader(io.StringIO(said, newline=""), delimiter=by):
        if any(r):
            table.append(r[:60])
        if len(table) > rows:
            break
    return cut(table, rows)
