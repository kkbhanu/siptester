#!/usr/bin/env python3
"""Build D:\\BMA\\voip\\index.html from data/rfcs.json and docs/*.md.

No third-party dependencies. The output is a single self-contained HTML file:
CSS, JavaScript, RFC data and all chapter content are embedded.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DOCS = [
    "00-learning-roadmap.md",
    "01-sip-fundamentals.md",
    "02-sip-flows.md",
    "03-sip-methods-messages.md",
    "04-freeswitch.md",
    "05-kamailio.md",
    "06-livekit.md",
    "07-queues.md",
    "08-databases.md",
    "09-troubleshooting.md",
    "10-high-availability.md",
    "11-glossary.md",
    "12-labs.md",
    "13-rtp-and-media.md",
]
EXTRA_DOCS = ["repos.md"]


# ----------------------------- markdown -> html -----------------------------

def inline(text: str) -> str:
    text = html.escape(text, quote=False)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", text)
    text = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)",
        r'<a href="\2" target="_blank" rel="noopener">\1</a>',
        text,
    )
    return text


def slug(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return s or "section"


def md_to_html(md: str) -> str:
    lines = md.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    i = 0
    codes: list[str] = []

    def flush_paragraph(buf: list[str]) -> None:
        if buf:
            out.append("<p>" + inline(" ".join(x.strip() for x in buf)) + "</p>")
            buf.clear()

    para: list[str] = []
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # fenced code
        if stripped.startswith("```"):
            flush_paragraph(para)
            lang = stripped[3:].strip()
            body: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                body.append(lines[i])
                i += 1
            i += 1
            cls = f' class="language-{html.escape(lang)}"' if lang else ""
            codes.append(f"<pre><code{cls}>{html.escape(chr(10).join(body))}</code></pre>")
            out.append(f"\u0000CODE{len(codes) - 1}\u0000")
            continue

        # blank
        if not stripped:
            flush_paragraph(para)
            i += 1
            continue

        # headings
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            flush_paragraph(para)
            level = len(m.group(1))
            title = m.group(2).strip()
            out.append(f"<h{level} id=\"{slug(title)}\">{inline(title)}</h{level}>")
            i += 1
            continue

        # horizontal rule
        if re.fullmatch(r"-{3,}|\*{3,}|_{3,}", stripped):
            flush_paragraph(para)
            out.append("<hr>")
            i += 1
            continue

        # table
        if stripped.startswith("|") and i + 1 < len(lines) and re.match(
            r"^\s*\|?[\s:|-]+\|\s*$", lines[i + 1]
        ):
            flush_paragraph(para)
            header = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            out.append('<div class="table-wrap"><table><thead><tr>')
            out.extend(f"<th>{inline(c)}</th>" for c in header)
            out.append("</tr></thead><tbody>")
            for row in rows:
                out.append("<tr>")
                out.extend(f"<td>{inline(c)}</td>" for c in row)
                out.append("</tr>")
            out.append("</tbody></table></div>")
            continue

        # blockquote
        if stripped.startswith(">"):
            flush_paragraph(para)
            quote: list[str] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append("<blockquote>" + inline(" ".join(quote)) + "</blockquote>")
            continue

        # unordered list
        if re.match(r"^[-*]\s+", stripped):
            flush_paragraph(para)
            items: list[str] = []
            while i < len(lines) and re.match(r"^[-*]\s+", lines[i].strip()):
                items.append(re.sub(r"^[-*]\s+", "", lines[i].strip()))
                i += 1
            out.append("<ul>" + "".join(f"<li>{inline(x)}</li>" for x in items) + "</ul>")
            continue

        # ordered list
        if re.match(r"^\d+\.\s+", stripped):
            flush_paragraph(para)
            items = []
            while i < len(lines) and re.match(r"^\d+\.\s+", lines[i].strip()):
                items.append(re.sub(r"^\d+\.\s+", "", lines[i].strip()))
                i += 1
            out.append("<ol>" + "".join(f"<li>{inline(x)}</li>" for x in items) + "</ol>")
            continue

        para.append(line)
        i += 1

    flush_paragraph(para)
    result = "\n".join(out)
    for idx, code in enumerate(codes):
        result = result.replace(f"\u0000CODE{idx}\u0000", code)
    return result


def first_heading(md: str, fallback: str) -> str:
    for line in md.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


# --------------------------- graphical flow diagrams -------------------------

TYPE_COLORS = {
    "request": "#49b3ff",
    "response": "#7ee0b8",
    "media": "#c792ea",
    "note": "#ffcf70",
}


def wrap_label(text: str, max_chars: int) -> list[str]:
    """Wrap a flow label into short lines for SVG text rendering."""
    lines: list[str] = []
    current = ""
    for word in text.split():
        while len(word) > max_chars:
            if current:
                lines.append(current)
                current = ""
            lines.append(word[:max_chars])
            word = word[max_chars:]
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= max_chars:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def render_flow_svg(flow: dict) -> str:
    """Render a sequence-style SVG diagram from a flows.json entry."""
    e = html.escape
    fid = re.sub(r"[^A-Za-z0-9_-]", "", str(flow.get("id", "flow")))
    participants = flow.get("participants", ["Participant"])
    messages = flow.get("messages", [])
    count = max(1, len(participants))
    width = max(920, 220 * count + 220)
    height = 88 + len(messages) * 56 + 30
    left, right = 140, width - 140
    xs = (
        [left + i * (right - left) / (count - 1) for i in range(count)]
        if count > 1
        else [width / 2]
    )

    out: list[str] = [
        f'<svg class="flow-svg" viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" '
        f'role="img" aria-labelledby="flow-title-{fid} flow-desc-{fid}">',
        f'<title id="flow-title-{fid}">{e(str(flow.get("title", "SIP flow")))}</title>',
        f'<desc id="flow-desc-{fid}">Sequence diagram with {count} participants and {len(messages)} messages.</desc>',
        "<defs>",
    ]
    for kind, colour in TYPE_COLORS.items():
        out.append(
            f'<marker id="arrow-{kind}-{fid}" markerWidth="10" markerHeight="8" '
            f'refX="9" refY="4" orient="auto" markerUnits="strokeWidth">'
            f'<path d="M0,0 L10,4 L0,8 z" fill="{colour}"/></marker>'
        )
    out.append("</defs>")

    for x, name in zip(xs, participants):
        cx = round(x, 1)
        out.append(f'<line class="lifeline" x1="{cx}" y1="42" x2="{cx}" y2="{height - 18}"/>')
        out.append(
            f'<rect class="actor-box" x="{cx - 74:.1f}" y="12" width="148" height="28" rx="6"/>'
        )
        out.append(
            f'<text class="actor-text" x="{cx}" y="31" text-anchor="middle">{e(str(name))}</text>'
        )

    for index, message in enumerate(messages):
        y = 88 + index * 56
        kind = str(message.get("type", "request"))
        if kind not in TYPE_COLORS:
            kind = "request"
        colour = TYPE_COLORS[kind]
        label = str(message.get("label", ""))
        src = int(message.get("from", 0))
        dst = int(message.get("to", 0))
        src = min(max(src, 0), count - 1)
        dst = min(max(dst, 0), count - 1)

        if src == dst:
            max_w = min(320, width - 40, 2 * (xs[src] - 12), 2 * (width - 12 - xs[src]))
            box_w = max(140, max_w)
            lines = wrap_label(label, max(18, int((box_w - 24) / 7.1)))
            box_h = len(lines) * 15 + 10
            bx = xs[src] - box_w / 2
            by = y - box_h / 2
            out.append(
                f'<rect class="flow-note-box" x="{bx:.1f}" y="{by:.1f}" '
                f'width="{box_w}" height="{box_h}" rx="6"/>'
            )
            out.append(f'<circle class="flow-dot" cx="{xs[src]:.1f}" cy="{y}" r="3"/>')
            for line_no, line_text in enumerate(lines):
                out.append(
                    f'<text class="flow-note-text" x="{xs[src]:.1f}" '
                    f'y="{by + 15 + line_no * 15:.1f}" text-anchor="middle">{e(line_text)}</text>'
                )
            continue

        x1, x2 = xs[src], xs[dst]
        max_chars = max(22, min(72, int(abs(x2 - x1) / 7) - 4))
        lines = wrap_label(label, max_chars)
        longest = max(len(line) for line in lines)
        box_w = min(440, max(120, int(longest * 7.1) + 20))
        box_h = len(lines) * 14 + 8
        centre = (x1 + x2) / 2
        bx = centre - box_w / 2
        by = y - 12 - box_h
        out.append(
            f'<rect class="flow-label-bg" x="{bx:.1f}" y="{by:.1f}" '
            f'width="{box_w}" height="{box_h}" rx="5"/>'
        )
        for line_no, line_text in enumerate(lines):
            out.append(
                f'<text class="flow-label" x="{centre:.1f}" y="{by + 14 + line_no * 14:.1f}" '
                f'text-anchor="middle">{e(line_text)}</text>'
            )
        direction = 1 if x2 > x1 else -1
        start = x1 + direction * 12
        end = x2 - direction * 12
        out.append(
            f'<line class="flow-line {kind}" x1="{start:.1f}" y1="{y}" '
            f'x2="{end:.1f}" y2="{y}" marker-end="url(#arrow-{kind}-{fid})"/>'
        )
        out.append(f'<circle class="flow-dot" cx="{x1:.1f}" cy="{y}" r="3"/>')

    out.append("</svg>")
    return "\n".join(out)


# ------------------------------- HTML shell ---------------------------------

CSS = r"""
:root{--bg:#0e1117;--panel:#151a23;--panel2:#1b2230;--fg:#e6edf3;--muted:#9aa7b6;--accent:#49b3ff;--accent2:#7ee0b8;--border:#263041;--code:#0b0f16;--warn:#ffcf70}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
header{position:sticky;top:0;z-index:20;background:rgba(14,17,23,.96);border-bottom:1px solid var(--border);padding:14px 22px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header h1{font-size:19px;margin:0;letter-spacing:.3px}
header .sub{color:var(--muted);font-size:12px}
.search{flex:1;min-width:220px;max-width:480px}
.search input{width:100%;padding:9px 12px;border:1px solid var(--border);border-radius:8px;background:var(--panel);color:var(--fg);outline:none}
.search input:focus{border-color:var(--accent)}
.badge{background:var(--panel2);border:1px solid var(--border);border-radius:999px;padding:4px 10px;font-size:12px;color:var(--muted)}
.layout{display:grid;grid-template-columns:245px minmax(0,1fr);gap:0}
nav{position:sticky;top:64px;align-self:start;height:calc(100vh - 64px);overflow:auto;padding:18px 12px 40px;border-right:1px solid var(--border);background:var(--panel)}
nav .group{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:1px;margin:16px 10px 6px}
nav a{display:block;padding:7px 10px;border-radius:6px;color:var(--fg);font-size:13px}
nav a:hover{background:var(--panel2);text-decoration:none}
main{padding:28px 34px 100px;max-width:1200px}
section{scroll-margin-top:80px;margin-bottom:64px}
section>h1{font-size:28px;border-bottom:1px solid var(--border);padding-bottom:10px;margin-top:0}
section>h2{font-size:21px;margin-top:32px;color:var(--accent2)}
section>h3{font-size:17px;margin-top:24px}
p,li{max-width:960px}
code{font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;background:var(--panel2);padding:1px 5px;border-radius:4px;font-size:.9em}
pre{background:var(--code);border:1px solid var(--border);border-radius:8px;padding:14px 16px;overflow:auto;max-height:620px;position:relative}
pre code{background:none;padding:0;font-size:12.5px;line-height:1.5;white-space:pre}
.table-wrap{overflow:auto;max-width:100%;margin:14px 0}
table{border-collapse:collapse;min-width:520px;width:100%;font-size:13.5px}
th,td{border:1px solid var(--border);padding:7px 10px;text-align:left;vertical-align:top}
th{background:var(--panel2);color:var(--accent2)}
tr:nth-child(even){background:rgba(255,255,255,.02)}
blockquote{border-left:3px solid var(--accent);background:var(--panel);margin:14px 0;padding:8px 14px;color:var(--muted)}
hr{border:0;border-top:1px solid var(--border);margin:28px 0}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:12px;margin-top:18px}
details.card{background:var(--panel);border:1px solid var(--border);border-radius:9px;padding:10px 13px}
details.card[open]{border-color:var(--accent)}
details.card summary{cursor:pointer;font-weight:600;list-style:none;display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
details.card summary::-webkit-details-marker{display:none}
details.card summary::before{content:"+";color:var(--accent);font-family:monospace;width:14px}
details.card[open] summary::before{content:"-"}
.rnum{color:var(--accent2);font-family:monospace;font-size:12px}
.cat{font-size:11px;color:var(--warn);border:1px solid var(--warn);border-radius:999px;padding:1px 7px}
.card h4{margin:12px 0 4px;font-size:13px;color:var(--accent2);text-transform:uppercase;letter-spacing:.5px}
.card p,.card li{font-size:13.5px;color:var(--fg)}
.card ul{padding-left:20px;margin:6px 0}
.links{display:flex;gap:12px;margin-top:10px;font-size:12px}
.rfc-source{margin-top:12px;border-top:1px dashed var(--border);padding-top:8px}
.rfc-source .abstract{color:var(--muted);font-size:12.5px;font-style:italic;margin:4px 0 8px}
.hl{margin:6px 0;padding:7px 9px;background:var(--code);border-left:3px solid var(--accent2);border-radius:5px}
.hl b{display:block;font-size:11px;color:var(--warn);text-transform:uppercase;letter-spacing:.4px}
.hl p{margin:3px 0 0;font-size:12.5px;color:var(--fg)}
.flow-wrap{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:14px 16px;margin:16px 0;overflow:auto}
.flow-wrap h3{margin:0 0 8px;font-size:16px}
.flow-svg{width:100%;height:auto;min-width:760px;display:block}
.flow-legend{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--muted);margin:10px 0 0}
.flow-legend span:before{content:"";display:inline-block;width:22px;height:3px;margin-right:6px;vertical-align:middle;background:var(--accent)}
.flow-legend .response:before{background:var(--accent2)}
.flow-legend .media:before{background:#c792ea}
.flow-legend .note:before{background:var(--warn)}
.lifeline{stroke:#33405a;stroke-width:1;stroke-dasharray:4 4}
.actor-box{fill:var(--panel2);stroke:#3d4a63;stroke-width:1.2}
.actor-text{fill:var(--fg);font:600 12px sans-serif}
.flow-dot{fill:#7b8aa3}
.flow-line{stroke-width:2;fill:none}
.flow-line.request{stroke:#49b3ff}
.flow-line.response{stroke:#7ee0b8}
.flow-line.media{stroke:#c792ea;stroke-dasharray:7 4}
.flow-label{font:12.5px sans-serif;fill:var(--fg)}
.flow-label-bg{fill:var(--code);stroke:#33405a;stroke-width:1}
.flow-note-box{fill:#202734;stroke:var(--warn);stroke-width:1.2;stroke-dasharray:5 3}
.flow-note-text{font:12px sans-serif;fill:var(--warn)}
.filters{display:flex;gap:7px;flex-wrap:wrap;margin-top:14px}
.filters button{background:var(--panel);color:var(--fg);border:1px solid var(--border);border-radius:999px;padding:5px 11px;font-size:12px;cursor:pointer}
.filters button.active,.filters button:hover{background:var(--accent);color:#06121d;border-color:var(--accent)}
.hero{background:linear-gradient(135deg,var(--panel),var(--panel2));border:1px solid var(--border);border-radius:12px;padding:22px 24px;margin-bottom:26px}
.hero h2{margin-top:0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}
.tile{background:var(--panel);border:1px solid var(--border);border-radius:9px;padding:14px}
.tile b{display:block;margin-bottom:6px;color:var(--accent2)}
.tile span{font-size:13px;color:var(--muted)}
.hidden{display:none!important}
.note{color:var(--muted);font-size:13px}
.copy{position:absolute;top:6px;right:8px;font-size:11px;background:var(--panel2);color:var(--muted);border:1px solid var(--border);border-radius:5px;padding:2px 7px;cursor:pointer}
.top{position:fixed;right:18px;bottom:18px;background:var(--accent);color:#06121d;border:0;border-radius:50%;width:42px;height:42px;cursor:pointer;font-size:18px}
@media(max-width:820px){.layout{grid-template-columns:1fr}nav{display:none}main{padding:20px 16px 80px}header{padding:10px 14px}}
@media print{nav,header,.copy,.top,.filters{display:none}body{background:#fff;color:#000}main{max-width:none;padding:0}section{page-break-before:always}pre,code{background:#f4f4f4;color:#000;border-color:#ccc}details.card{border:1px solid #aaa}details.card:not([open])>*:not(summary){display:block}}
"""

JS_TEMPLATE = r"""
const RFCS = __RFC_DATA__;
const HIGHLIGHTS = __HIGHLIGHT_DATA__;
const HLMAP = new Map(HIGHLIGHTS.map(h => [h.n, h]));

function esc(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}

function renderRfcs(list){
  const host=document.getElementById('rfc-cards');
  host.innerHTML=list.map(r=>{
    const hl=HLMAP.get(r.n)||{abstract:'',highlights:[]};
    return `
    <details class="card" data-cat="${esc(r.cat)}">
      <summary><span class="rnum">RFC ${r.n}</span><span>${esc(r.title)}</span><span class="cat">${esc(r.cat)}</span></summary>
      <h4>Why it matters</h4><p>${esc(r.why)}</p>
      <h4>Key points</h4><ul>${r.key.map(k=>`<li>${esc(k)}</li>`).join('')}</ul>
      <h4>Operations note</h4><p>${esc(r.ops)}</p>
      <h4>Inline highlights from the RFC itself</h4>
      <div class="rfc-source">
        ${hl.abstract?`<p class="abstract"><b>Abstract excerpt (verbatim):</b> ${esc(hl.abstract)}</p>`:''}
        ${hl.highlights.map(h=>`<div class="hl"><b>${esc(h.section)}</b><p>${esc(h.text)}</p></div>`).join('')}
      </div>
      <div class="links">
        <a href="https://www.rfc-editor.org/rfc/rfc${r.n}.txt" target="_blank" rel="noopener">Full RFC text ↗</a>
        <a href="https://www.rfc-editor.org/info/rfc${r.n}" target="_blank" rel="noopener">RFC info ↗</a>
        <span class="note">${r.year}</span>
      </div>
    </details>`;
  }).join('');
}

const chips=document.getElementById('rfc-filters');
const cats=['All',...Array.from(new Set(RFCS.map(r=>r.cat)))];
chips.innerHTML=cats.map(c=>`<button data-cat="${esc(c)}" class="${c==='All'?'active':''}">${esc(c)}</button>`).join('');
chips.addEventListener('click',e=>{
  const b=e.target.closest('button'); if(!b) return;
  chips.querySelectorAll('button').forEach(x=>x.classList.remove('active'));
  b.classList.add('active'); applyFilters();
});

function applyFilters(){
  const cat=chips.querySelector('.active')?.dataset.cat||'All';
  const q=(document.getElementById('search').value||'').toLowerCase().trim();
  const filtered=RFCS.filter(r=>{
    if(cat!=='All'&&r.cat!==cat) return false;
    if(!q) return true;
    const hl=HLMAP.get(r.n)||{abstract:'',highlights:[]};
    const inline=(hl.highlights||[]).map(h=>`${h.section} ${h.text}`).join(' ');
    return `${r.n} ${r.title} ${r.why} ${r.key.join(' ')} ${r.ops} ${r.cat} ${hl.abstract||''} ${inline}`
      .toLowerCase().includes(q);
  });
  renderRfcs(filtered);
  document.querySelectorAll('#rfc-count,#rfc-count-inline').forEach(el=>{
    el.textContent=`${filtered.length} / ${RFCS.length} RFCs`;
  });

  document.querySelectorAll('main > section.doc').forEach(sec=>{
    if(!q){sec.classList.remove('hidden');return;}
    sec.classList.toggle('hidden',!sec.textContent.toLowerCase().includes(q));
  });
}
document.getElementById('search').addEventListener('input',applyFilters);
renderRfcs(RFCS);
applyFilters();

document.querySelectorAll('pre').forEach(pre=>{
  const b=document.createElement('button'); b.className='copy'; b.textContent='copy';
  b.addEventListener('click',()=>{navigator.clipboard?.writeText(pre.querySelector('code').innerText).then(()=>{b.textContent='copied';setTimeout(()=>b.textContent='copy',1200);});});
  pre.appendChild(b);
});
document.querySelector('.top').addEventListener('click',()=>window.scrollTo({top:0,behavior:'smooth'}));
"""


def build() -> Path:
    rfcs = json.loads((ROOT / "data" / "rfcs.json").read_text(encoding="utf-8"))
    assert len(rfcs) == 50, f"Expected 50 RFCs, got {len(rfcs)}"
    highlights = json.loads((ROOT / "data" / "rfc_highlights.json").read_text(encoding="utf-8"))
    flows = json.loads((ROOT / "data" / "flows.json").read_text(encoding="utf-8"))
    assert len(highlights) == 50, f"Expected 50 RFC highlight sets, got {len(highlights)}"
    assert len(flows) >= 10, f"Expected at least 10 flow diagrams, got {len(flows)}"

    flow_html = "\n".join(
        f'<div class="flow-wrap"><h3>{html.escape(str(flow.get("title", "SIP flow")))}</h3>'
        f'{render_flow_svg(flow)}</div>'
        for flow in flows
    )
    flow_section = f"""
  <section id="flow-diagrams" class="doc">
    <h1>Graphical SIP and media flows</h1>
    <p>These are real sequence diagrams, not just ordered text. Solid blue arrows are requests, green arrows are responses, dashed purple arrows are media, and dotted amber boxes are internal notes. Lifelines show each participant from top to bottom.</p>
    <div class="flow-legend"><span>Request</span><span class="response">Response</span><span class="media">Media</span><span class="note">Note / internal action</span></div>
    {flow_html}
  </section>
"""

    chapters: list[tuple[str, str, str]] = []
    sources = [("docs", name) for name in DOCS] + [("", name) for name in EXTRA_DOCS]
    for folder, rel in sources:
        path = (ROOT / folder / rel).resolve()
        text = path.read_text(encoding="utf-8")
        ident = "doc-" + re.sub(r"[^0-9a-zA-Z]+", "-", path.stem).strip("-").lower()
        title = first_heading(text, path.stem)
        # The chapter wrapper already renders the H1; drop the duplicate source heading.
        body_md = re.sub(r"^#\s+[^\n]*\n+", "", text, count=1)
        chapters.append((ident, title, md_to_html(body_md)))

    nav_items = "\n".join(
        f'<a href="#{ident}">{html.escape(title)}</a>' for ident, title, _ in chapters
    )
    chapter_html = "\n".join(
        f'<section id="{ident}" class="doc"><h1>{html.escape(title)}</h1>{body}</section>'
        for ident, title, body in chapters
    )

    rfc_json = json.dumps(rfcs, ensure_ascii=False).replace("</", "<\\/")
    highlight_json = json.dumps(highlights, ensure_ascii=False).replace("</", "<\\/")
    js = (
        JS_TEMPLATE.replace("__RFC_DATA__", rfc_json)
        .replace("__HIGHLIGHT_DATA__", highlight_json)
    )

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VoIP Engineering Handbook</title>
<meta name="description" content="Self-contained VoIP learning bundle: 50 RFCs with inline highlights, graphical SIP/media flows, RTP, FreeSWITCH, Kamailio, LiveKit, queues, databases, troubleshooting and HA.">
<style>{CSS}</style>
</head>
<body>
<header>
  <div><h1>VoIP Engineering Handbook</h1><div class="sub">Offline bundle · SIP · RTP · FreeSWITCH · Kamailio · LiveKit · Queues · HA</div></div>
  <div class="search"><input id="search" type="search" placeholder="Search all chapters and 50 RFCs…" autocomplete="off"></div>
  <span class="badge" id="rfc-count">50 / 50 RFCs</span>
</header>
<div class="layout">
<nav>
  <div class="group">Start</div>
  <a href="#home">Overview &amp; how to use</a>
  <a href="#rfcs">Top 50 RFC library</a>
  <a href="#flow-diagrams">Graphical flow diagrams</a>
  <div class="group">Chapters</div>
  {nav_items}
</nav>
<main>
  <section id="home">
    <div class="hero">
      <h2>Learn VoIP from first packet to production</h2>
      <p>This page is completely self-contained: no internet required. Use the search box to filter the RFC cards and chapters, expand any RFC card for a plain-English reading plus verbatim inline highlights from the RFC itself, study the graphical SIP/media sequence diagrams, and follow the links to the authoritative full text when online.</p>
      <p class="note">Generated by <code>build.py</code> from <code>data/rfcs.json</code> and the markdown in <code>docs/</code>. Regenerate after editing those files.</p>
    </div>
    <div class="grid">
      <div class="tile"><b>50 RFCs</b><span>Core SIP, media, security, presence, emergency and WebRTC — each with a readable summary, operational notes and inline verbatim highlights.</span></div>
      <div class="tile"><b>Graphical flows</b><span>SVG sequence diagrams for REGISTER, INVITE/BYE, PRACK, CANCEL, PUBLISH, SUBSCRIBE/NOTIFY, REFER, INFO, dispatcher failover and RTP.</span></div>
      <div class="tile"><b>RTP &amp; media</b><span>Packet header, timestamps, RTCP, jitter/loss/MOS, DTMF, codecs, SRTP, NAT/ICE, capture and troubleshooting.</span></div>
      <div class="tile"><b>FreeSWITCH</b><span>Architecture, XML dialplan, applications, modules, ESL and a troubleshooting table.</span></div>
      <div class="tile"><b>Kamailio</b><span>cfg structure, routing blocks, registrar, dispatcher with failover, NAT/TLS and security.</span></div>
      <div class="tile"><b>LiveKit</b><span>SFU concepts, WebRTC protocols, SIP bridge architecture and interop checklist.</span></div>
      <div class="tile"><b>Platform</b><span>RabbitMQ/SQS/Kafka strategies, database schemas, sngrep/tcpdump workflows, keepalived HA and labs.</span></div>
    </div>
    <h2>Suggested first steps</h2>
    <ol>
      <li>Read <a href="#doc-00-learning-roadmap">Learning roadmap</a>.</li>
      <li>Open <a href="#rfcs">RFC library</a> and expand RFC 3261, 3263, 3264 and 3515 to see the inline RFC highlights.</li>
      <li>Study the <a href="#flow-diagrams">graphical flow diagrams</a>, then read the full messages in <a href="#doc-02-sip-flows">SIP flows</a>.</li>
      <li>Read <a href="#doc-13-rtp-and-media">RTP and real-time media</a> before debugging one-way audio or DTMF.</li>
      <li>Run the labs in <a href="#doc-12-labs">Hands-on labs</a> and keep every pcap.</li>
    </ol>
  </section>

  <section id="rfcs">
    <h1>Top 50 VoIP RFCs — readable library</h1>
    <p>Each card summarises the RFC in plain language and embeds short verbatim excerpts from the official RFC (abstract plus relevant sections). Filter by category or use the global search — the search also scans the inline highlights. The links open the full official text at rfc-editor.org when you are online.</p>
    <div class="filters" id="rfc-filters"></div>
    <p class="note" id="rfc-count-inline">50 / 50 RFCs</p>
    <div class="cards" id="rfc-cards"></div>
  </section>

  {flow_section}
  {chapter_html}
</main>
</div>
<button class="top" title="Back to top" aria-label="Back to top">↑</button>
<script>{js}</script>
</body>
</html>
"""
    target = ROOT / "index.html"
    target.write_text(page, encoding="utf-8")
    return target


if __name__ == "__main__":
    out = build()
    print(f"Built {out} ({out.stat().st_size:,} bytes)")
