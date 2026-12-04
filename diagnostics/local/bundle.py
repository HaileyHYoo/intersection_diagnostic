"""One HTML file for a report-audit folder, to send on its own (4 Dec 2026).

index.html links summary.html, <period>/red.html, <period>/amber.html and by_site.html by relative paths, so it is
useless without the folder. This writes report_bundle.html: everything in one self-contained page (no external file,
script or font), with a contents list, a search box over site names and numbers, and every site report folded under
its name.

    python main.py bundle-report out/report_audit/20261204_1537            -> <folder>/report_bundle.html
    python main.py bundle-report out/report_audit/20261204_1537 --amber    also the Amber evidence pages (much larger)

Built from the Markdown pages the audit writes (summary.md, by_site.md, <period>/red.md, <period>/amber.md); the
audit also calls it at the end of each run (Red reports and the by-site page, without Amber).
"""
from __future__ import annotations

import html
import re
from pathlib import Path

from .examples import STYLE, md_body

ORDER = ["weekday_am_peak", "weekday_midday", "weekday_pm_peak", "weekday_night", "saturday_midday", "sunday_evening"]

EXTRA_STYLE = (
    "nav{position:sticky;top:0;background:#fff;border-bottom:1px solid #ccd;padding:8px 0;z-index:2}"
    "nav a{margin-right:12px}nav input{margin-left:8px;padding:3px 6px;width:220px}"
    "details.site{border:1px solid #dde;border-radius:4px;margin:6px 0;padding:2px 10px}"
    "details.site>summary{font-weight:600;padding:4px 0}details.site[open]{background:#fcfcfe}"
    "section{margin-bottom:40px}.muted{color:#667}.hidden{display:none}button{margin-left:8px}")

SCRIPT = """
function filterSites(q){q=q.toLowerCase();document.querySelectorAll('details.site').forEach(function(d){
d.classList.toggle('hidden',q&&d.querySelector('summary').textContent.toLowerCase().indexOf(q)<0);});}
function openAll(open){document.querySelectorAll('details.site:not(.hidden)').forEach(function(d){d.open=open;});}
"""


def _sites(md: str) -> tuple[str, list[tuple[str, str]]]:
    """(text before the first site, [(site heading, its Markdown)]) of a page whose sites start with '## '."""
    parts = re.split(r"(?m)^## ", md)
    head, out = parts[0], []
    for p in parts[1:]:
        title, _, body = p.partition("\n")
        out.append((title.strip(), body))
    return head, out


def _title(md: str) -> str:
    m = re.search(r"(?m)^# (.+)$", md)
    return m.group(1).strip() if m else ""


def _folded(md: str, anchor: str) -> str:
    head, sites = _sites(md)
    head = re.sub(r"(?m)^# .+$", "", head)              # the page title becomes the section heading
    out = [md_body(head)]
    for title, body in sites:
        out.append(f"<details class=site><summary>{html.escape(title)}</summary>{md_body(body)}</details>")
    if not sites:
        out.append("<p class=muted>No site in this period.</p>")
    return "\n".join(out)


def build(folder: str | Path, amber: bool = False) -> str:
    folder = Path(folder)
    periods = sorted([p for p in folder.iterdir() if p.is_dir() and (p / "red.md").exists()],
                     key=lambda p: (ORDER.index(p.name) if p.name in ORDER else len(ORDER), p.name))
    nav, sections = [], []
    if (folder / "summary.md").exists():
        nav.append("<a href='#summary'>Summary</a>")
        sections.append("<section id=summary><details><summary><b>Summary of the run</b> (click to show)</summary>"
                        + md_body((folder / "summary.md").read_text(encoding="utf-8")) + "</details></section>")
    if (folder / "by_site.md").exists():
        nav.append("<a href='#by-site'>By site</a>")
        sections.append("<section id=by-site><h2>Chosen sites in every period</h2>"
                        + _folded((folder / "by_site.md").read_text(encoding="utf-8"), "by-site") + "</section>")
    for p in periods:
        red = (p / "red.md").read_text(encoding="utf-8")
        label = _title(red).replace(" - Red reports", "") or p.name
        n = len(_sites(red)[1])
        nav.append(f"<a href='#{p.name}'>{html.escape(label)} ({n})</a>")
        sections.append(f"<section id={p.name}><h2>{html.escape(label)}: Red reports ({n})</h2>"
                        + _folded(red, p.name) + "</section>")
        if amber and (p / "amber.md").exists():
            am = (p / "amber.md").read_text(encoding="utf-8")
            sections.append(f"<section id={p.name}-amber><h2>{html.escape(label)}: Amber evidence "
                            f"({len(_sites(am)[1])})</h2>" + _folded(am, p.name + "-amber") + "</section>")
    title = f"Intersections Diagnostics - report audit {folder.name}"
    controls = ("<input type=search placeholder='Find a site (name or SCATS number)' oninput='filterSites(this.value)'>"
                "<button onclick='openAll(true)'>Open all</button><button onclick='openAll(false)'>Close all</button>")
    return (f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,"
            f"initial-scale=1'><title>{html.escape(title)}</title><style>{STYLE}{EXTRA_STYLE}</style>"
            f"<script>{SCRIPT}</script><body><h1>{html.escape(title)}</h1>"
            "<p class=muted>One file: open it in any browser. Click a site to open its report.</p>"
            f"<nav>{' '.join(nav)}{controls}</nav>" + "\n".join(sections) + "</body></html>")


def save(folder: str | Path, amber: bool = False, out: str | Path | None = None) -> Path:
    path = Path(out) if out else Path(folder) / "report_bundle.html"
    path.write_text(build(folder, amber), encoding="utf-8")
    return path
