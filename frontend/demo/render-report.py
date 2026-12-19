"""Render EVAL_REPORT.md to a plain HTML page for the demo recording (no extra dependencies)."""

import html
import re
import sys
from pathlib import Path

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
out, table, inlist = [], [], False


def inline(s: str) -> str:
    s = html.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    return re.sub(r"`(.+?)`", r"<code>\1</code>", s)


def flush_table():
    global table
    if table:
        rows = [r for r in table if not re.fullmatch(r"\|[\s\-|:]+\|", r)]
        cells = [[c.strip() for c in r.strip("|").split("|")] for r in rows]
        out.append("<table><tr>" + "".join(f"<th>{inline(c)}</th>" for c in cells[0]) + "</tr>"
                   + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in cells[1:])
                   + "</table>")
        table = []


for line in src.read_text(encoding="utf-8").splitlines():
    if line.startswith("|"):
        table.append(line)
        continue
    flush_table()
    if inlist and not line.startswith("- "):
        out.append("</ul>")
        inlist = False
    if m := re.match(r"(#+) (.*)", line):
        n = len(m.group(1))
        anchor = re.sub(r"[^a-z0-9]+", "-", m.group(2).lower()).strip("-")
        out.append(f'<h{n} id="{anchor}">{inline(m.group(2))}</h{n}>')
    elif line.startswith("- "):
        if not inlist:
            out.append("<ul>")
            inlist = True
        out.append(f"<li>{inline(line[2:])}</li>")
    elif line.strip():
        out.append(f"<p>{inline(line)}</p>")
flush_table()

dst.write_text(
    "<!doctype html><meta charset=utf-8><title>EVAL_REPORT.md</title><style>"
    "body{font:15px/1.5 system-ui;max-width:1050px;margin:24px auto;color:#1e293b}"
    "table{border-collapse:collapse;margin:8px 0 16px}td,th{border:1px solid #cbd5e1;padding:4px 10px;text-align:left}"
    "th{background:#f1f5f9}h1{font-size:26px}h2{font-size:20px;margin-top:28px}code{background:#f1f5f9;padding:0 4px}"
    "</style>" + "\n".join(out), encoding="utf-8")
