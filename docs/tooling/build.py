"""Builds the PP document series and the portfolio PDF.

    python docs/tooling/build.py            # HTML for PP-02 to PP-06, then every PDF
    python docs/tooling/build.py --html     # HTML only

PP-01 is written by hand. PP-02, PP-04 and PP-05 are hand-written bodies in docs/architecture/src
wrapped in the shared cover. PP-03 is generated from docs/adr/*.md and PP-06 from
infra/terraform/controls/matrix.yaml, so neither can disagree with what it documents.
PDFs are rendered by render.js (Chromium) and the portfolio is PP-01 to PP-06 in one file.
"""
from __future__ import annotations

import datetime
import html
import io
import os
import pathlib
import re
import subprocess
import sys

import markdown
import yaml
from pypdf import PdfReader, PdfWriter

ROOT = pathlib.Path(__file__).resolve().parents[2]
ARCH = ROOT / "docs" / "architecture"
PDF = ROOT / "docs" / "pdf"
TOOLING = ROOT / "docs" / "tooling"
DATE = "2026-11-12"
AUTHOR = "Guillermo (Bill) Cuevas"

BADGE = """<svg class="badge" viewBox="0 0 64 72" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" fill="none">
  <path d="M32 3 L58 12 V34 C58 52 46 63.5 32 69 C18 63.5 6 52 6 34 V12 Z" stroke="#1e3a6e" stroke-width="2.6" stroke-linejoin="round"/>
  <path d="M16 24 C24 24 26 35 32 35 M16 35 H32 M16 46 C24 46 26 35 32 35 M32 35 H46 M41 30 L46 35 L41 40" stroke="#2f5ea8" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="16" cy="24" r="2.4" fill="#2f5ea8"/><circle cx="16" cy="35" r="2.4" fill="#2f5ea8"/><circle cx="16" cy="46" r="2.4" fill="#2f5ea8"/>
</svg>"""

DOCS = {
    "PP-01": ("Technical Architecture", "PP-01-Technical-Architecture"),
    "PP-02": ("Reference Architecture and Diagrams", "PP-02-Reference-Architecture"),
    "PP-03": ("Architecture Decision Records", "PP-03-Architecture-Decision-Records"),
    "PP-04": ("Enterprise Standard", "PP-04-Enterprise-Standard"),
    "PP-05": ("PCI and Vault Research", "PP-05-PCI-and-Vault-Research"),
    "PP-06": ("Compliance Controls Matrix", "PP-06-Compliance-Controls-Matrix"),
}


def shell(code: str, subtitle: str, tag: str, meta: str, body: str) -> str:
    title = DOCS[code][0]
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{code} · {title} · Payment Orchestrator</title>
<link rel="stylesheet" href="../tooling/style.css">
<style>
  :root {{ --doc-code: "{code} · {title}"; }}
  @page {{ @top-left {{ content: "{code} · {title}"; }} }}
  @page :first {{ @top-left {{ content: none; border: none; }} @top-right {{ content: none; border: none; }} @bottom-center {{ content: none; }} }}
  .mono {{ font-family: "DejaVu Sans Mono", monospace; font-size: 8pt; }}
  .small {{ font-size: 8.6pt; color: var(--muted); }}
  td.ids {{ font-family: "DejaVu Sans Mono", monospace; font-size: 7.4pt; line-height: 1.45; }}
  table.matrix td, table.matrix th {{ vertical-align: top; }}
</style>
</head>
<body>
<div class="cover">
  <div></div>
  <div class="cv-mid">
    {BADGE}
    <div class="series">P A Y M E N T &nbsp; O R C H E S T R A T O R</div>
    <div class="rule"></div>
    <h1>{title}</h1>
    <div class="code">{code} · {subtitle}</div>
    <div class="tag">{tag}</div>
    <div class="by">Payment Orchestrator · Reference implementation<br>Prepared by {AUTHOR} · {DATE}</div>
  </div>
  <div class="cv-foot">Documentation series PP-01 through PP-06 · Vendor neutral · Apache-2.0</div>
</div>
<div class="pagetitle">
  <h1>Payment Orchestrator: {title}</h1>
  <div class="meta">{meta}</div>
</div>
{body}
</body>
</html>
"""


def esc(s: str) -> str:
    return html.escape(str(s), quote=False)


# ---------------------------------------------------------------- PP-03 from the ADRs

def pp03() -> str:
    adrs = sorted((ROOT / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md"))
    index_rows = []
    sections = []
    for i, path in enumerate(adrs):
        src = path.read_text()
        m = re.match(r"# (\d+)\. (.+)\n", src)
        num, title = m.group(1), m.group(2)
        status = re.search(r"## Status\s+(\w+)", src).group(1)
        index_rows.append(f"<tr><td class='c'>{num}</td><td>{esc(title)}</td><td>{status}</td><td class='mono'>docs/adr/{path.name}</td></tr>")
        body = markdown.markdown(src[m.end():], extensions=["tables", "fenced_code"])
        body = body.replace("<h2>", "<h3>").replace("</h2>", "</h3>")
        cls = "first" if i == 0 else "pb"
        sections.append(f"""<section class="{cls}">
  <div class="eyebrow">ADR {int(num):02d}</div>
  <h2>{esc(title)}</h2>
  {body}
</section>""")
    intro = f"""<section class="first">
  <div class="eyebrow">INDEX</div>
  <h2>Decisions on record</h2>
  <p class="lede">Every choice that would take more than a sprint to reverse, or that changes a contract, the PCI scope or the store of record, is written down with its context and consequences. This document is generated from <code>docs/adr</code>; the markdown files are the source.</p>
  <table><thead><tr><th class="c">#</th><th>Decision</th><th>Status</th><th>Source</th></tr></thead><tbody>
  {''.join(index_rows)}
  </tbody></table>
  <p class="small">A decision is superseded by a new ADR that links back to it; the old one stays. Disagreement is recorded in the consequences rather than lost in a thread.</p>
</section>"""
    sections[0] = sections[0].replace('class="first"', 'class="pb"', 1)
    return shell("PP-03", "Why the platform is shaped the way it is", "CONTEXT &nbsp;·&nbsp; DECISION &nbsp;·&nbsp; CONSEQUENCES",
                 f"{len(adrs)} decisions · generated from docs/adr", intro + "\n".join(sections))


# ---------------------------------------------------------------- PP-06 from the matrix

FRAMEWORKS = [("pci", "PCI DSS v4.0.1"), ("soc2", "SOC 2"), ("iso27001", "ISO 27001:2022"), ("hipaa", "HIPAA Security Rule")]


def pp06() -> str:
    data = yaml.safe_load((ROOT / "infra/terraform/controls/matrix.yaml").read_text())
    controls = data["controls"]
    counts = {k: len({r for c in controls.values() for r in c.get(k, [])}) for k, _ in FRAMEWORKS}
    by_impl: dict[str, int] = {}
    for c in controls.values():
        for i in c.get("implemented_by", []):
            by_impl[i] = by_impl.get(i, 0) + 1

    summary = "".join(f"<tr><td class='lab'>{name}</td><td class='c'>{counts[k]}</td></tr>" for k, name in FRAMEWORKS)
    impl = "".join(f"<tr><td class='lab'>{k}</td><td class='c'>{v}</td></tr>" for k, v in sorted(by_impl.items()))

    rows = []
    for cid, c in controls.items():
        refs = "".join(f"<td class='ids'>{'<br>'.join(esc(x) for x in c.get(k, [])) or '·'}</td>" for k, _ in FRAMEWORKS)
        rows.append(f"<tr class='keep'><td><b>{esc(c['title'])}</b><br><span class='mono'>{cid}</span></td>{refs}<td class='small'>{esc(', '.join(c.get('implemented_by', [])))}</td></tr>")

    evidence = []
    for cid, c in controls.items():
        evidence.append(f"<tr class='keep'><td class='mono'>{cid}</td><td>{esc(c.get('evidence', ''))}</td></tr>")

    # Reverse index: requirement to controls, per framework.
    reverse = []
    for k, name in FRAMEWORKS:
        idx: dict[str, list[str]] = {}
        for cid, c in controls.items():
            for r in c.get(k, []):
                idx.setdefault(r, []).append(cid)
        def key(r: str):
            return [int(x) if x.isdigit() else x for x in re.split(r"[.()]", r)]
        try:
            ordered = sorted(idx, key=key)
        except TypeError:
            ordered = sorted(idx)
        items = "".join(f"<tr><td class='ids'>{esc(r)}</td><td class='mono'>{', '.join(idx[r])}</td></tr>" for r in ordered)
        reverse.append(f"""<h3>{name}</h3>
<table><thead><tr><th style="width:26%">Requirement</th><th>Controls</th></tr></thead><tbody>{items}</tbody></table>""")

    src = (ARCH / "src" / "PP-06.intro.html").read_text()
    body = f"""{src}
<section class="pb">
  <div class="eyebrow">SECTION 02</div>
  <h2>Coverage at a glance</h2>
  <div class="two">
    <table><thead><tr><th>Framework</th><th class="c">Requirements supported</th></tr></thead><tbody>{summary}</tbody></table>
    <table><thead><tr><th>Evidence source</th><th class="c">Controls</th></tr></thead><tbody>{impl}</tbody></table>
  </div>
  <p class="small">{len(controls)} controls, matrix version {esc(data.get('version', ''))}. Evidence sources: <b>terraform</b> is this repository's infrastructure code, <b>ci</b> the pipelines, <b>app</b> service code, <b>process</b> people and procedures.</p>
</section>
<section class="pb">
  <div class="eyebrow">SECTION 03</div>
  <h2>The matrix</h2>
  <table class="matrix"><thead><tr><th style="width:30%">Control</th><th>PCI DSS</th><th>SOC 2</th><th>ISO 27001</th><th>HIPAA</th><th>Evidence</th></tr></thead><tbody>
  {''.join(rows)}
  </tbody></table>
</section>
<section class="pb">
  <div class="eyebrow">SECTION 04</div>
  <h2>Where the evidence lives</h2>
  <table><thead><tr><th style="width:24%">Control</th><th>Evidence</th></tr></thead><tbody>{''.join(evidence)}</tbody></table>
</section>
<section class="pb">
  <div class="eyebrow">SECTION 05</div>
  <h2>From a requirement to its controls</h2>
  <p>An assessor usually starts from a requirement. These tables invert the matrix.</p>
  {''.join(reverse)}
</section>"""
    return shell("PP-06", "One control set, four frameworks, generated from the code", "PCI DSS &nbsp;·&nbsp; SOC 2 &nbsp;·&nbsp; ISO 27001 &nbsp;·&nbsp; HIPAA",
                 f"Generated from infra/terraform/controls/matrix.yaml · version {esc(data.get('version', ''))} · {len(controls)} controls", body)


# ---------------------------------------------------------------- hand-written bodies

HAND = {
    "PP-02": ("Context, flows, deployment and scope in pictures", "SYSTEM &nbsp;·&nbsp; SEQUENCE &nbsp;·&nbsp; DEPLOYMENT &nbsp;·&nbsp; SCOPE",
              "Figures for PP-01 · AWS primary, GCP edge, Azure mapped"),
    "PP-04": ("Conventions every language follows", "ONE PLATFORM &nbsp;·&nbsp; FIVE LANGUAGES &nbsp;·&nbsp; ONE STANDARD",
              "Kotlin · Go · Rust · Python · TypeScript · applies to every service and every pull request"),
    "PP-05": ("Scope, the vault, and the options a tenant has", "SMALLEST SCOPE &nbsp;·&nbsp; FORWARD, NOT DETOKENIZE &nbsp;·&nbsp; NO SAQ CLAIMS",
              "PCI DSS v4.0.1 service provider · Rust vault · KMS and HSM options"),
}


def write(code: str, content: str) -> pathlib.Path:
    out = ARCH / f"{DOCS[code][1]}.html"
    out.write_text(content)
    return out


def build_html() -> list[pathlib.Path]:
    subprocess.run([sys.executable, str(ARCH / "src" / "pp02.py")], check=True)
    outs = [write("PP-03", pp03()), write("PP-06", pp06())]
    for code, (sub, tag, meta) in HAND.items():
        body = (ARCH / "src" / f"{code}.body.html").read_text()
        outs.append(write(code, shell(code, sub, tag, meta, body)))
    for p in outs:
        text = re.sub(r"<[^>]+>", " ", re.sub(r"<(style|svg)[^>]*>.*?</\1>", " ", p.read_text(), flags=re.S))
        if "—" in text or re.search(r"(?<![-<!])--(?![->])", text):
            sys.exit(f"{p.name}: em dash or double hyphen in prose")
    return outs


def render_pdfs() -> None:
    PDF.mkdir(exist_ok=True)
    env = dict(os.environ)
    node_path = ROOT / "apps" / "admin-dashboard" / "node_modules"
    env.setdefault("NODE_PATH", str(node_path))
    for code, (_, stem) in DOCS.items():
        subprocess.run(["node", str(TOOLING / "render.js"), str(ARCH / f"{stem}.html"), str(PDF / f"{stem}.pdf")], check=True, env=env)
        print("rendered", stem)
    # Portfolio: a cover and contents, then every document in order.
    pages = {code: len(PdfReader(PDF / f"{stem}.pdf").pages) for code, (_, stem) in DOCS.items()}
    start, rows = 3, []
    for code, (title, _) in DOCS.items():
        rows.append(f"<tr><td class='lab'>{code}</td><td>{title}</td><td class='c'>{start}</td></tr>")
        start += pages[code]
    cover = ARCH / "portfolio-cover.html"
    cover.write_text(f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Payment Orchestrator · Architecture Portfolio</title>
<link rel="stylesheet" href="../tooling/style.css"><style>@page :first {{ @top-left {{ content: none; border: none; }} @top-right {{ content: none; border: none; }} @bottom-center {{ content: none; }} }}</style></head><body>
<div class="cover"><div></div><div class="cv-mid">{BADGE}
<div class="series">P A Y M E N T &nbsp; O R C H E S T R A T O R</div><div class="rule"></div>
<h1>Architecture Portfolio</h1><div class="code">PP-01 to PP-06 · A polyglot, multi-tenant payments platform</div>
<div class="tag">CONTRACT FIRST &nbsp;·&nbsp; CORRECT BY CONSTRUCTION &nbsp;·&nbsp; COMPLIANCE AS CODE</div>
<div class="by">Payment Orchestrator · Reference implementation<br>Prepared by {AUTHOR} · {DATE}</div></div>
<div class="cv-foot">Vendor neutral · Apache-2.0</div></div>
<section class="first"><div class="eyebrow">CONTENTS</div><h2>The series</h2>
<table><thead><tr><th>Document</th><th>Title</th><th class="c">Page</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<p>Each document also stands alone in <code>docs/pdf</code>. PP-03 is generated from the ADRs and PP-06 from the control matrix, so both always match the repository.</p></section>
</body></html>""")
    cover_pdf = PDF / "_cover.pdf"
    subprocess.run(["node", str(TOOLING / "render.js"), str(cover), str(cover_pdf)], check=True, env=env)
    w = PdfWriter()
    for part in [cover_pdf] + [PDF / f"{stem}.pdf" for _, stem in DOCS.values()]:
        w.append(str(part))
    w.add_metadata({"/Title": "Payment Orchestrator · Architecture Portfolio", "/Author": AUTHOR})
    with open(PDF / "Payment-Orchestrator-Architecture-Portfolio.pdf", "wb") as f:
        w.write(f)
    cover_pdf.unlink()
    cover.unlink()
    print("portfolio", sum(pages.values()) + 2, "pages")


if __name__ == "__main__":
    build_html()
    if "--html" not in sys.argv:
        render_pdfs()
