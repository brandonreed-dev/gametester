"""The dashboard: one offline HTML page from the artefacts on disk (FR-10.1, FR-10.3).

Everything here is a file the harness already writes — grounding bench records, OCR records, text-JSON
records, swap measurements, defect reports and the slot resolution. Nothing is recomputed and nothing
is fetched: open the page from disk with no network and every number is the one the last run produced.

The page says where each number came from (`sources`), because a dashboard that cannot be traced back
to a file is a rumour with fonts.
"""
from __future__ import annotations

import base64
import html
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DIRS = {
    "grounding": "bench/results",
    "ocr": "bench/ocr-results",
    "text": "bench/text-results",
    "swap": "bench/swap-results",
    "embeddings": "bench/embeddings-results",
    "systemone": "bench/systemone-results",
    "novelty": "bench/novelty-results",
}


def load_directory(directory: str | Path | None) -> list[dict]:
    if directory is None:
        return []
    root = Path(directory)
    if not root.is_dir():
        return []
    records = []
    for path in sorted(root.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and isinstance(payload.get("name"), str):
            payload["_file"] = str(path)
            records.append(payload)
    return records


def swap_rows(records: list[dict]) -> list[dict]:
    rows = []
    for record in records:
        if record.get("kind") != "swap":
            continue
        swaps = [
            generation["elapsed_s"]
            for generation in record.get("generations", [])[1:]
            if isinstance(generation, dict) and "elapsed_s" in generation
        ]
        ordered = sorted(swaps)
        median = ordered[len(ordered) // 2] if ordered else None
        rows.append(
            {
                "target": record.get("target") or record.get("name"),
                "bootstrap": record.get("bootstrap"),
                "cold_s": record.get("cold_load_s"),
                "median_s": median,
                "worst_s": record.get("worst_swap_s"),
                "swaps": len(swaps),
            }
        )
    rows.sort(key=lambda row: (row["worst_s"] is None, -(row["worst_s"] or 0)))
    return rows


def defect_rows(report: dict | None) -> list[dict]:
    if not report:
        return []
    rows = []
    for case, payload in report.items():
        if not isinstance(payload, dict):
            continue
        for defect in payload.get("defects", []):
            rows.append(
                {
                    "case": case,
                    "severity": defect.get("severity", "?"),
                    "class": defect.get("class", "?"),
                    "title": defect.get("title", ""),
                    "occurrences": defect.get("occurrences", 1),
                }
            )
        for finding in payload.get("ux_findings", []):
            rows.append(
                {
                    "case": case,
                    "severity": finding.get("severity", "?"),
                    "class": "ux",
                    "title": finding.get("title", ""),
                    "occurrences": finding.get("occurrences", 1),
                }
            )
    order = {"blocker": 0, "major": 1, "minor": 2, "info": 3}
    rows.sort(key=lambda row: (order.get(row["severity"], 9), row["case"]))
    return rows


def load_sticks(path: str | Path | None) -> dict | None:
    """A `sim-sticks` report: the paused frame, the proposals and their echo verdicts."""
    if not path:
        return None
    target = Path(path)
    if not target.is_file():
        return None
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("proposed"), list):
        return None
    payload["_file"] = str(target)
    return payload


@dataclass
class Dashboard:
    generated_at: str
    grounding: list[dict] = field(default_factory=list)
    ocr: list[dict] = field(default_factory=list)
    text: list[dict] = field(default_factory=list)
    swaps: list[dict] = field(default_factory=list)
    defects: list[dict] = field(default_factory=list)
    slots: list[dict] = field(default_factory=list)
    embeddings: list[dict] = field(default_factory=list)
    systemone: list[dict] = field(default_factory=list)
    novelty: list[dict] = field(default_factory=list)
    sticks: dict | None = None
    sources: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "generated_at": self.generated_at,
            "grounding": self.grounding,
            "ocr": self.ocr,
            "text": self.text,
            "swaps": self.swaps,
            "defects": self.defects,
            "slots": self.slots,
            "embeddings": self.embeddings,
            "systemone": self.systemone,
            "novelty": self.novelty,
            "sticks": self.sticks,
            "sources": self.sources,
        }


def collect(
    *,
    dirs: dict | None = None,
    defects_path: str | Path | None = None,
    sticks_path: str | Path | None = None,
    slots: list[dict] | None = None,
    now: datetime | None = None,
) -> Dashboard:
    dirs = {**DEFAULT_DIRS, **(dirs or {})}
    sources = []
    grounding = [record for record in load_directory(dirs["grounding"]) if "metrics" in record]
    ocr = [record for record in load_directory(dirs["ocr"]) if record.get("kind") == "ocr"]
    text = [record for record in load_directory(dirs["text"]) if record.get("kind") == "text"]
    embeddings = [
        record for record in load_directory(dirs["embeddings"]) if record.get("kind") == "embeddings"
    ]
    systemone = [
        record for record in load_directory(dirs["systemone"]) if record.get("kind") == "systemone"
    ]
    novelty = [
        record for record in load_directory(dirs["novelty"]) if record.get("kind") == "novelty"
    ]
    swaps = load_directory(dirs["swap"])

    for key in ("grounding", "ocr", "text", "swap", "embeddings", "systemone", "novelty"):
        if Path(dirs[key]).is_dir():
            sources.append(f"{dirs[key]} ({len(load_directory(dirs[key]))} record(s))")

    defects = []
    if defects_path and Path(defects_path).exists():
        try:
            defects = defect_rows(json.loads(Path(defects_path).read_text(encoding="utf-8")))
            sources.append(str(defects_path))
        except (OSError, json.JSONDecodeError):
            defects = []

    sticks = load_sticks(sticks_path)
    if sticks is not None:
        sources.append(str(sticks_path))

    moment = now or datetime.now(timezone.utc)
    return Dashboard(
        generated_at=moment.isoformat(timespec="seconds"),
        grounding=sorted(grounding, key=lambda record: record["name"].lower()),
        ocr=sorted(ocr, key=lambda record: record["name"].lower()),
        text=sorted(text, key=lambda record: record["name"].lower()),
        embeddings=sorted(embeddings, key=lambda record: record["name"].lower()),
        systemone=sorted(systemone, key=lambda record: record["name"].lower()),
        novelty=sorted(novelty, key=lambda record: record["name"].lower()),
        swaps=swap_rows(swaps),
        defects=defects,
        slots=slots or [],
        sticks=sticks,
        sources=sources,
    )


CSS = """
:root { color-scheme: dark; }
body { margin: 0; padding: 32px; background: #14161a; color: #e6e6e6;
       font: 14px/1.5 ui-monospace, SFMono-Regular, Consolas, monospace; }
h1 { font-size: 20px; margin: 0 0 4px; }
h2 { font-size: 15px; margin: 28px 0 8px; color: #9fd0ff; letter-spacing: .04em; }
.meta { color: #8a8f98; margin-bottom: 24px; }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; padding: 4px 10px 4px 0; border-bottom: 1px solid #23262c; }
th { color: #8a8f98; font-weight: normal; }
td.num { text-align: right; font-variant-numeric: tabular-nums; }
.bar { display: inline-block; width: 120px; height: 8px; background: #23262c; border-radius: 4px;
       vertical-align: middle; overflow: hidden; margin-right: 6px; }
.bar > span { display: block; height: 100%; background: #4c9aff; }
.bar.warn > span { background: #e0a03a; }
.bar.bad > span { background: #d9534f; }
.badge { padding: 1px 6px; border-radius: 3px; font-size: 12px; }
.blocker { background: #6b1f1f; color: #ffd7d7; }
.major { background: #6b4a1f; color: #ffe9c9; }
.minor { background: #3c3c22; color: #f1f0c9; }
.info, .ux { background: #23303c; color: #cfe4ff; }
.ok { color: #7ec699; } .bad-text { color: #e08a8a; }
.note { color: #8a8f98; }
.stickstage { position: relative; max-width: 420px; margin: 8px 0 4px; }
.stickstage img { display: block; width: 100%; height: auto; }
.stickstage svg { display: block; width: 100%; height: 100%; position: absolute; inset: 0; }
.picks { display: flex; gap: 18px; flex-wrap: wrap; margin: 8px 0; }
.picks label { color: #cfe4ff; }
footer { margin-top: 32px; color: #6f747c; font-size: 12px; }
"""


def _esc(value) -> str:
    return html.escape("" if value is None else str(value))


def _bar(value, *, warn: float | None = None, bad: float | None = None) -> str:
    if value is None:
        return '<span class="note">-</span>'
    pct = max(0.0, min(1.0, float(value))) * 100
    css = "bar"
    if bad is not None and float(value) <= bad:
        css = "bar bad"
    elif warn is not None and float(value) < warn:
        css = "bar warn"
    return f'<span class="{css}"><span style="width:{pct:.1f}%"></span></span>{pct:.1f}%'


def _table(headers: list[str], rows: list[list[str]]) -> str:
    if not rows:
        return '<p class="note">no data</p>'
    head = "".join(f"<th>{_esc(header)}</th>" for header in headers)
    body = "".join("<tr>" + "".join(cell for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _number(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _embed_frame(path: Path, max_width: int = 420) -> str:
    """A small JPEG data URI: the overlay only needs to locate regions, not preserve pixels.

    The full-resolution PNG stays next to the report for evidence; embedding it raw would turn a
    12 KB page into a 1.7 MB one, which defeats the point of an offline dashboard.
    """
    try:
        import io

        from PIL import Image

        with Image.open(path) as opened:
            image = opened.convert("RGB")
            scale = min(1.0, max_width / float(max(1, image.width)))
            if scale < 1.0:
                image = image.resize(
                    (max(1, int(image.width * scale)), max(1, int(image.height * scale))),
                    Image.LANCZOS,
                )
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=72)
        return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    except (OSError, ImportError, ValueError):
        return ""


def sticks_section(sticks: dict) -> str:
    """The paused frame with its proposals drawn on it, and a checkbox per region.

    This is the human half of FR-13.7: the detector proposes, the page shows what it proposed and why,
    and ticking boxes produces the exact `confirm((...))` call. The page stays offline — the image is
    inlined and the only script is the one syncing the checkboxes to that line.
    """
    frame = sticks.get("frame") or {}
    width = _number(frame.get("width"), 1080.0) or 1080.0
    height = _number(frame.get("height"), 1920.0) or 1920.0
    proposals = sticks.get("proposed") or []
    stroke = max(3.0, height / 260.0)
    font = max(18.0, height / 55.0)

    image = ""
    png = sticks.get("frame_png")
    if png and Path(png).is_file():
        source = _embed_frame(Path(png))
        if source:
            image = f'<img alt="paused frame" src="{source}">'

    marks = []
    rows = []
    checks = []
    for index, proposal in enumerate(proposals):
        x = _number(proposal.get("x"))
        y = _number(proposal.get("y"))
        radius = _number(proposal.get("radius"))
        echo = proposal.get("echo")
        accepted = bool(proposal.get("accepted"))
        colour = "#7ec699" if accepted else "#e08a8a"
        dash = "" if echo else ' stroke-dasharray="14 10"'
        marks.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radius:.1f}" fill="none" '
            f'stroke="{colour}" stroke-width="{stroke:.0f}"{dash}/>'
        )
        marks.append(
            f'<text x="{x - radius * 0.72:.1f}" y="{y - radius * 0.72:.1f}" fill="{colour}" '
            f'font-size="{font:.0f}">#{index}</text>'
        )
        verdict = "accept" if accepted else "reject"
        echo_text = "not probed" if echo is None else f"{_number(echo):.2f}"
        rows.append(
            [
                f"<td>#{index}</td>",
                f"<td class=num>{x:.0f}</td>",
                f"<td class=num>{y:.0f}</td>",
                f"<td class=num>{radius:.0f}</td>",
                f"<td class=num>{_number(proposal.get('support')):.2f}</td>",
                f"<td class=num>{echo_text}</td>",
                f'<td>{"<span class=ok>accept</span>" if accepted else "<span class=bad-text>reject</span>"}</td>',
            ]
        )
        checked = " checked" if accepted else ""
        checks.append(
            f'<label><input type="checkbox" data-index="{index}"{checked}> #{index} {verdict}</label>'
        )

    checked_indices = ", ".join(
        str(index) for index, proposal in enumerate(proposals) if proposal.get("accepted")
    )
    background = "" if image else '<rect width="100%" height="100%" fill="#1b1d22"/>'
    stage = (
        f'<div class="stickstage">{image}<svg viewBox="0 0 {width:.0f} {height:.0f}" '
        f'xmlns="http://www.w3.org/2000/svg">{background}{"".join(marks)}</svg></div>'
    )
    table = _table(["#", "x", "y", "radius", "support", "echo", "verdict"], rows)
    return (
        "<h2>STICK PROPOSALS (FR-13.7)</h2>"
        f"{stage}"
        f'<div class="picks">{"".join(checks)}</div>'
        f'<p class="note">confirmation: <code id="pickline">confirm(({checked_indices}))</code></p>'
        f"{table}"
        "<script>\n"
        "const boxes=[...document.querySelectorAll('[data-index]')];\n"
        "const line=document.getElementById('pickline');\n"
        "function sync(){line.textContent='confirm(('+boxes.filter(b=>b.checked)"
        ".map(b=>b.dataset.index).join(', ')+'))';}\n"
        "boxes.forEach(b=>b.addEventListener('change',sync));sync();\n"
        "</script>"
    )


def render_html(dashboard: Dashboard) -> str:
    grounding_rows = []
    for record in dashboard.grounding:
        metrics = record.get("metrics") or {}
        grounding_rows.append(
            [
                f"<td>{_esc(record['name'])}</td>",
                f"<td>{_esc(metrics.get('verdict', '?'))}</td>",
                f"<td>{_bar(metrics.get('hit_rate'))}</td>",
                f"<td>{_bar(metrics.get('inside_rate'))}</td>",
                f"<td>{_bar(metrics.get('json_validity'))}</td>",
                f"<td class=num>{metrics.get('p95_ms', 0):.0f}</td>",
                f"<td class=num>{metrics.get('items', 0)}</td>",
                f"<td class=num>{metrics.get('errors', 0)}</td>",
            ]
        )

    ocr_rows = []
    for record in dashboard.ocr:
        metrics = record.get("metrics") or {}
        ocr_rows.append(
            [
                f"<td>{_esc(record['name'])}</td>",
                f"<td>{_bar(metrics.get('exact_rate'))}</td>",
                f"<td class=num>{metrics.get('mean_cer', 0):.3f}</td>",
                f"<td>{_bar(metrics.get('line_recall'))}</td>",
                f"<td class=num>{metrics.get('p50_ms', 0):.0f}</td>",
            ]
        )

    text_rows = []
    for record in dashboard.text:
        metrics = record.get("metrics") or {}
        text_rows.append(
            [
                f"<td>{_esc(record['name'])}</td>",
                f"<td>{_bar(metrics.get('valid_rate'))}</td>",
                f"<td>{_bar(metrics.get('actionable_rate'))}</td>",
                f"<td>{_bar(metrics.get('correct_rate'))} <span class=note>of {metrics.get('scored_tasks', 0)}</span></td>",
                f"<td class=num>{metrics.get('p50_ms', 0):.0f}</td>",
            ]
        )

    embedding_rows = []
    for record in dashboard.embeddings:
        metrics = record.get("metrics") or {}
        condition = metrics.get("verdict") or "?"
        embedding_rows.append(
            [
                f"<td>{_esc(record['name'])}</td>",
                f"<td>{_esc(condition)}</td>",
                f"<td>{_bar(metrics.get('top1_rate'))}</td>",
                f"<td class=num>{metrics.get('mean_margin', 0):+.3f}</td>",
                f"<td class=num>{metrics.get('separation', 0):+.3f}</td>",
                f"<td class=num>{metrics.get('dim') or '-'}</td>",
                f"<td class=num>{metrics.get('p50_ms', 0):.0f}</td>",
            ]
        )

    systemone_rows = []
    for record in dashboard.systemone:
        metrics = record.get("metrics") or {}
        brier = metrics.get("brier")
        systemone_rows.append(
            [
                f"<td>{_esc(record['name'])}</td>",
                f"<td>{_bar(metrics.get('correct_rate'))}</td>",
                f"<td class=num>{'-' if brier is None else f'{brier:.4f}'}</td>",
                f"<td class=num>{metrics.get('mean_confidence', 0):.3f}</td>",
                f"<td class=num>{metrics.get('p50_ms', 0):.0f}</td>",
            ]
        )

    novelty_rows = []
    for record in dashboard.novelty:
        metrics = record.get("metrics") or {}
        threshold = record.get("threshold")
        novelty_rows.append(
            [
                f"<td>{_esc(record['name'])}</td>",
                f"<td class=num>{'-' if threshold is None else f'{threshold:.2f}'}</td>",
                f"<td>{_bar(metrics.get('match_rate'))}</td>",
                f"<td>{_bar(metrics.get('novelty_precision'))}</td>",
                f"<td>{_bar(metrics.get('novelty_recall'))}</td>",
                f"<td class=num>{metrics.get('p50_ms', 0):.1f}</td>",
                f"<td class=num>{metrics.get('mean_margin', 0):.3f}</td>",
            ]
        )

    swap_rows_html = []
    for row in dashboard.swaps:
        worst = row.get("worst_s")
        flag = (
            '<span class="ok">within 5s</span>'
            if worst is not None and worst <= 5
            else '<span class="bad-text">over 5s</span>'
            if worst is not None
            else ""
        )
        swap_rows_html.append(
            [
                f"<td>{_esc(row['target'])}</td>",
                f"<td>{_esc(row.get('bootstrap'))}</td>",
                f"<td class=num>{row['cold_s']:.2f}</td>" if row.get("cold_s") is not None else "<td class=num>-</td>",
                f"<td class=num>{row['median_s']:.2f}</td>" if row.get("median_s") is not None else "<td class=num>-</td>",
                f"<td class=num>{worst:.2f}</td>" if worst is not None else "<td class=num>-</td>",
                f"<td>{flag}</td>",
            ]
        )

    slot_rows = []
    for decision in dashboard.slots:
        composition = decision.get("composition") or []
        chosen = decision.get("chosen") or (" + ".join(composition) if composition else "")
        cell = f"<td>{_esc(chosen)}</td>" if chosen else '<td class="bad-text">unresolved</td>'
        refusals = decision.get("rejected") or []
        sample = "; ".join(f"{item['alias']}: {item['reason']}" for item in refusals[:2])
        if len(refusals) > 2:
            sample += f"; +{len(refusals) - 2} more"
        slot_rows.append(
            [
                f"<td>{_esc(decision.get('slot'))}</td>",
                cell,
                f"<td class=num>{len(refusals)}</td>",
                f"<td class=note>{_esc(sample)}</td>",
            ]
        )

    defect_rows_html = []
    for row in dashboard.defects:
        severity = row.get("severity", "info")
        defect_rows_html.append(
            [
                f'<td><span class="badge {_esc(severity)}">{_esc(severity)}</span></td>',
                f"<td>{_esc(row.get('class'))}</td>",
                f"<td>{_esc(row.get('case'))}</td>",
                f"<td>{_esc(row.get('title'))}</td>",
                f"<td class=num>{row.get('occurrences', 1)}</td>",
            ]
        )

    sources = "".join(f"<li>{_esc(source)}</li>" for source in dashboard.sources) or "<li>none</li>"
    sticks_html = sticks_section(dashboard.sticks) if dashboard.sticks else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>GameTester dashboard</title>
<style>{CSS}</style></head><body>
<h1>GameTester</h1>
<p class="meta">generated {_esc(dashboard.generated_at)} · offline · no external assets</p>

<h2>SLOTS</h2>
{_table(["slot", "chosen", "refused", "why"], slot_rows)}

{sticks_html}

<h2>GROUNDING (9-target corpus, 28 px)</h2>
{_table(["bundle", "verdict", "hit", "inside", "json", "p95 ms", "items", "errors"], grounding_rows)}

<h2>OCR (4 HUD crops)</h2>
{_table(["bundle", "exact", "CER", "lines", "p50 ms"], ocr_rows)}

<h2>TEXT JSON (6 tasks)</h2>
{_table(["bundle", "valid", "actionable", "correct", "p50 ms"], text_rows)}

<h2>EMBEDDINGS (9 states, 36 texts)</h2>
{_table(["bundle", "verdict", "top1", "margin", "separation", "dim", "p50 ms"], embedding_rows)}

<h2>SYSTEMONE (8 typed decisions)</h2>
{_table(["bundle", "correct", "Brier", "confidence", "p50 ms"], systemone_rows)}

<h2>NOVELTY (state match · unseen screens)</h2>
{_table(["bundle", "threshold", "match", "precision", "recall", "p50 ms", "mean margin"], novelty_rows)}

<h2>SWAPS (SM-7)</h2>
{_table(["target", "bootstrap", "cold s", "median s", "worst s", "budget"], swap_rows_html)}

<h2>DEFECTS</h2>
{_table(["severity", "class", "case", "title", "x"], defect_rows_html)}

<footer><p>sources</p><ul>{sources}</ul></footer>
</body></html>
"""


def write_dashboard(dashboard: Dashboard, out: str | Path) -> Path:
    target = Path(out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_html(dashboard), encoding="utf-8")
    return target



