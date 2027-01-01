#!/usr/bin/env python3
"""Fetch authoritative RFC text and extract readable inline highlights.

Writes data/rfc_highlights.json. Uses only the Python standard library.

For every RFC in data/rfcs.json we keep:
  - a short excerpt of the official Abstract
  - 2-3 short excerpts from substantive sections, chosen by keyword relevance

The stored text is verbatim RFC text with line wrapping normalised to spaces.
Run this when you want to refresh highlights; build.py embeds the result.
"""

from __future__ import annotations

import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RFCS = ROOT / "data" / "rfcs.json"
OUT = ROOT / "data" / "rfc_highlights.json"

STOP = {
    "the", "and", "for", "with", "this", "that", "from", "are", "was", "were",
    "into", "over", "using", "used", "such", "protocol", "session", "initiation",
    "specification", "document", "memo", "ietf", "rfc", "extension", "framework",
    "based", "their", "its", "they", "these", "those", "can", "may", "must",
    "not", "any", "all", "one", "two", "new", "via", "per", "has", "have",
}

CATEGORY_WORDS = {
    "Core SIP": ["method", "dialog", "transaction", "header", "response", "request", "register", "invite", "ack"],
    "Routing & Identity": ["dns", "route", "routing", "uri", "proxy", "contact", "nat", "identity", "asserted"],
    "Events & Presence": ["subscribe", "notify", "event", "presence", "publish", "subscription", "pidf"],
    "Media & Codecs": ["payload", "rtp", "codec", "media", "packet", "sdp", "audio", "video", "sampling", "timestamp"],
    "Security": ["security", "encrypt", "authentication", "digest", "tls", "srtp", "key", "fingerprint", "credential"],
    "Interop & Emergency": ["emergency", "location", "isup", "cause", "psap", "urn", "gateway", "interworking"],
    "WebRTC & Transport": ["websocket", "webrtc", "ice", "stun", "tls", "video", "codec", "browser", "connection"],
}

SKIP_HEADING = re.compile(
    r"^\s*(?:table of contents|status of this memo|abstract|introduction|"
    r"conventions|terminology|scope|references|acknowledg|authors?|"
    r"security considerations|iana considerations|copyright|overview of|"
    r"changes|summary of changes|full copyright|legal)",
    re.I,
)


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def clean_raw(raw: str) -> str:
    raw = raw.replace("\f", "\n")
    keep = []
    for line in raw.splitlines():
        if "[Page " in line or "Copyright Notice" in line:
            continue
        if re.match(r"^\s*[A-Z][a-zA-Z\-']*(?:,| et al\.)", line) and "[Page" in raw:
            # conservative: only drop obvious running-header lines with page refs elsewhere
            if re.search(r"\[Page \d+\]", raw) and len(line) < 100:
                continue
        keep.append(line.rstrip())
    return "\n".join(keep)


def pull_abstract(text: str) -> str:
    m = re.search(
        r"(?im)^\s*Abstract\s*$([\s\S]*?)(?=^\s*(?:Status of This Memo|Table of Contents|\d+\s*\.?\s+[A-Z][^\n]{2,90})\s*$)",
        text,
    )
    if not m:
        return ""
    paragraphs = [norm(p) for p in re.split(r"\n\s*\n", m.group(1)) if len(norm(p)) > 60]
    if not paragraphs:
        return ""
    out = " ".join(paragraphs[:2])
    return cut_sentence(out, 520)


def cut_sentence(text: str, limit: int) -> str:
    text = norm(text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    m = list(re.finditer(r"[.;:]\s+", cut))
    ended_cleanly = False
    if m and m[-1].end() > limit * 0.55:
        cut = cut[: m[-1].end()]
        ended_cleanly = bool(re.search(r"[.;:]$", cut.strip()))
    if ended_cleanly:
        return cut.strip()
    return cut.rstrip(" ;:,") + "…"


def split_sections(text: str) -> list[tuple[str, str]]:
    pattern = re.compile(r"(?m)^(\d+(?:\.\d+)*\.?)\s+([^\n]{3,90})\s*$")
    matches = [m for m in pattern.finditer(text) if "...." not in m.group(2) and not re.search(r"\s\d{1,3}$", m.group(2))]
    sections: list[tuple[str, str]] = []
    for i, m in enumerate(matches):
        head = norm(f"{m.group(1)} {m.group(2)}")
        if SKIP_HEADING.match(m.group(2)):
            continue
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():end]
        sections.append((head, body))
    return sections


def keywords_for(rfc: dict) -> set[str]:
    words = set(CATEGORY_WORDS.get(rfc["cat"], []))
    for source in [rfc["title"], rfc["why"], " ".join(rfc["key"])]:
        words.update(w.lower() for w in re.findall(r"[A-Za-z][A-Za-z\-]{3,}", source))
    return {w for w in words if w not in STOP and len(w) > 2}


def pick_sections(sections: list[tuple[str, str]], words: set[str]) -> list[tuple[str, str]]:
    scored = []
    for head, body in sections:
        head_l = head.lower()
        sample = body[:2500].lower()
        score = sum((3 if w in head_l else 0) + min(sample.count(w), 3) for w in words)
        if score > 0:
            scored.append((score, head, body))
    scored.sort(key=lambda x: -x[0])
    if not scored:
        scored = [(0, h, b) for h, b in sections]

    chosen, used = [], set()
    for _, head, body in scored:
        base = re.sub(r"^\d+(\.\d+)*\.?\s*", "", head).lower()
        if base in used:
            continue
        used.add(base)
        snippet = first_paragraphs(body)
        if len(snippet) > 70:
            chosen.append((head, snippet))
        if len(chosen) == 3:
            break
    return chosen


def first_paragraphs(body: str) -> str:
    paragraphs = []
    for p in re.split(r"\n\s*\n", body):
        p = norm(p)
        if (
            len(p) < 60
            or p.startswith("o ")
            or re.match(r"^\d+\.\d*\s", p)
            or re.match(r"^(?:the\s+)?key\s+words\b", p, re.I)
        ):
            continue
        if p.count(" ") < 8:
            continue
        diagram_chars = sum(p.count(c) for c in "+-|_")
        if diagram_chars / max(len(p), 1) > 0.12:
            continue
        paragraphs.append(p)
        if sum(len(x) for x in paragraphs) > 380:
            break
    return cut_sentence(" ".join(paragraphs), 460)


def extract(rfc: dict) -> dict:
    url = f"https://www.rfc-editor.org/rfc/rfc{rfc['n']}.txt"
    req = urllib.request.Request(url, headers={"User-Agent": "voip-learning-bundle/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    text = clean_raw(raw)
    words = keywords_for(rfc)
    highlights = [
        {"section": head, "text": text_snippet}
        for head, text_snippet in pick_sections(split_sections(text), words)
    ]
    return {
        "n": rfc["n"],
        "abstract": pull_abstract(text),
        "highlights": highlights,
    }


def main() -> None:
    rfcs = json.loads(RFCS.read_text(encoding="utf-8"))
    results: dict[int, dict] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(extract, r): r["n"] for r in rfcs}
        for future in as_completed(futures):
            n = futures[future]
            try:
                results[n] = future.result()
                print(f"RFC {n}: {len(results[n]['highlights'])} highlights")
            except Exception as exc:  # keep going; report at the end
                print(f"RFC {n}: FAILED {exc}")
    ordered = [results[r["n"]] for r in rfcs if r["n"] in results]
    OUT.write_text(json.dumps(ordered, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {OUT} with {len(ordered)} RFCs")


if __name__ == "__main__":
    main()
