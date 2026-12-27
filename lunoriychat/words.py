"""Markdown for a chat: splits an answer into blocks and turns the text into Pango markup."""
import re

from gi.repository import GLib

FENCE = re.compile(r"^\s*(```+|~~~+)\s*([\w+#.-]*)")
RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
ITEM = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)")
CELLS = re.compile(r"^\s*\|?[\s:|-]*-[\s:|-]*\|[\s:|-]*$")
LINK = re.compile(r"!?\[([^\]]+)\]\((https?://[^\s)]+)(?:\s+\"[^\"]*\")?\)|(https?://[^\s<>()\[\]\x00]+[^\s<>()\[\]\x00.,;:!?'\"])")


def around(tag):
    """Puts a tag around what was found, but never across the edge of another one."""
    def put(m):
        inner, deep = next(g for g in m.groups() if g), 0
        for t in re.findall(r"<(/?)[bis]>", inner):
            deep += -1 if t else 1
            if deep < 0:
                return m[0]
        return m[0] if deep else f"<{tag}>{inner}</{tag}>"
    return put


def inline(s):
    """Everything is escaped first; what is code or a link is put aside so that nothing changes it."""
    kept = []

    def keep(markup):
        kept.append(markup)
        return f"\x00{len(kept) - 1}\x01"

    def link(m):
        url = m[2] or m[3]
        return keep(f'<a href="{GLib.markup_escape_text(url)}">{GLib.markup_escape_text(m[1] or url)}</a>')
    s = s.replace("\x00", "").replace("\x01", "")
    s = re.sub(r"(`+)(.+?)\1", lambda m: keep(f'<span font_family="monospace" size="92%" background="#ffffff" background_alpha="13%">{GLib.markup_escape_text(m[2].strip() or m[2])}</span>'), s)
    s = GLib.markup_escape_text(LINK.sub(link, s).replace("\x00", "\ue000").replace("\x01", "\ue001"))
    s = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*|(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)", around("b"), s)
    s = re.sub(r"(?<![*\w])\*(?=[^\s*])([^*]+?)(?<=[^\s*])\*(?![*\w])|(?<!\w)_(?=[^\s_])([^_]+?)(?<=[^\s_])_(?!\w)", around("i"), s)
    s = re.sub(r"~~(?=\S)(.+?)(?<=\S)~~", around("s"), s)
    for _ in range(3):   # code inside a link and the like
        s = re.sub("\ue000(\\d+)\ue001", lambda m: kept[int(m[1])].replace("\x00", "\ue000").replace("\x01", "\ue001") if int(m[1]) < len(kept) else "", s)
    return s


def cells(line):
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().removeprefix("|").removesuffix("|"))]


def blocks(source):
    """(kind, content): text (markup), head, quote (markup), code (language, text), table (rows of markup), rule"""
    out, para, lines, i = [], [], source.split("\n"), 0

    def flush():
        if para:
            out.append(("text", "\n".join(para)))
            para.clear()
    while i < len(lines):
        line = lines[i]
        if m := FENCE.match(line):
            flush()
            body, i, end = [], i + 1, re.compile(r"^\s*" + re.escape(m[1][0]) + "{" + str(len(m[1])) + r",}\s*$")
            while i < len(lines) and not end.match(lines[i]):
                body.append(lines[i])
                i += 1
            out.append(("code", (m[2], "\n".join(body))))
        elif m := re.match(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*$", line):
            flush()
            out.append(("head", (len(m[1]), inline(m[2]))))
        elif RULE.match(line):
            flush()
            out.append(("rule", ""))
        elif "|" in line and i + 1 < len(lines) and CELLS.match(lines[i + 1]):
            flush()
            rows, i = [cells(line)], i + 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(cells(lines[i]))
                i += 1
            wide = len(rows[0])
            out.append(("table", tuple(tuple(inline(c) for c in (r + [""] * wide)[:wide]) for r in rows)))
            continue
        elif line.lstrip().startswith(">"):
            flush()
            said = []
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                said.append(inline(lines[i].lstrip()[1:].strip()))
                i += 1
            out.append(("quote", "\n".join(said)))
            continue
        elif m := ITEM.match(line):
            deep = len(m[1].expandtabs(4)) // 2
            box = re.match(r"\[([ xX])\]\s+(.*)", m[3])
            sign = ("☑" if box[1] in "xX" else "☐") if box else "•" if not m[2][0].isdigit() else m[2]
            para.append("\u2003" * min(deep, 5) + f"{sign}\u2002" + inline(box[2] if box else m[3]))
        elif not line.strip():
            following = next((x for x in lines[i + 1:] if x.strip()), "")
            if not (para and ITEM.match(following) and re.match(r"^[\u2003]*(•|☑|☐|\d+[.)])", para[-1])):   # a loose list stays one block
                flush()
        else:
            para.append(inline(line.strip()))
        i += 1
    flush()
    return out
