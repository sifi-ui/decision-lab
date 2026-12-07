"""Render a lab result.json to report.html.

Usage: see ``lab.COMMANDS["render"]``. Every value taken from result.json is escaped;
static prose lives in ``data/report.json``.
"""
import html
import json
import sys
from pathlib import Path

from futurepath_lib import lab

HEAD: str = """<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo:wght@500;700;800&family=Public+Sans:wght@400;600&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>
/* Layout: single reading column, scorecard band, pillar grid that collapses to one column */
:root {
  --bg:#f5f6f4; --surface:#ffffff; --fg:#1b2422; --muted:#5b6865; --rule:#d9dfdc;
  --accent:#0f6e6a; --accent-soft:#e1efed; --warn:#a4501f; --warn-soft:#f6e7dc; --violet:#5a4a9c; --violet-soft:#ebe8f5;
  --display:"Archivo",system-ui,sans-serif; --body:"Public Sans",system-ui,sans-serif; --mono:"IBM Plex Mono",ui-monospace,monospace;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg:#121816; --surface:#1a2220; --fg:#e4ebe8; --muted:#9aa8a4; --rule:#2c3633;
  --accent:#4fbcb4; --accent-soft:#16312e; --warn:#e3925f; --warn-soft:#3a2418; --violet:#a99cf0; --violet-soft:#262140; color-scheme:dark } }
:root[data-theme="dark"] {
  --bg:#121816; --surface:#1a2220; --fg:#e4ebe8; --muted:#9aa8a4; --rule:#2c3633;
  --accent:#4fbcb4; --accent-soft:#16312e; --warn:#e3925f; --warn-soft:#3a2418; --violet:#a99cf0; --violet-soft:#262140; color-scheme:dark }
body { background:var(--bg); color:var(--fg); font:16px/1.6 var(--body); }
.wrap { max-width:1080px; margin:0 auto; padding-block:40px 64px;
  padding-left:max(16px, env(safe-area-inset-left,0px)); padding-right:max(16px, env(safe-area-inset-right,0px));
  display:grid; gap:48px; }
h1,h2,h3 { font-family:var(--display); text-wrap:balance; margin:0; line-height:1.15 }
h1 { font-size:clamp(2rem,5vw,3.1rem); font-weight:800; letter-spacing:-.02em }
h2 { font-size:1.5rem; font-weight:700; margin-bottom:12px }
h3 { font-size:1.05rem; font-weight:700 }
p { margin:0 }
.lede { max-width:68ch; color:var(--muted); font-size:1.08rem; margin-top:14px }
.eyebrow { font:500 .75rem/1 var(--mono); letter-spacing:.08em; text-transform:uppercase; color:var(--accent); margin-bottom:12px }
.prose { max-width:68ch; display:grid; gap:12px }
.score { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:1px; background:var(--rule); border:1px solid var(--rule); border-radius:10px; overflow:hidden }
.score div { background:var(--surface); padding:18px 20px; display:grid; gap:4px }
.score b { font:700 2rem/1 var(--display); font-variant-numeric:tabular-nums }
.score span { font-size:.85rem; color:var(--muted) }
.score .hl b { color:var(--accent) } .score .wn b { color:var(--warn) }
.chart { background:var(--surface); border:1px solid var(--rule); border-radius:10px; padding:16px; overflow-x:auto }
.chart svg { width:100%; min-width:480px; height:auto; display:block }
.grid { stroke:var(--rule); stroke-width:1 } .tick { fill:var(--muted); font:11px var(--mono) }
.area { fill:var(--accent-soft) } .line { fill:none; stroke:var(--accent); stroke-width:2.2 }
.dot { fill:var(--accent) } .dot-rm { fill:var(--warn) }
.legend { font-size:.85rem; color:var(--muted); margin-top:8px }
.legend i { display:inline-block; width:9px; height:9px; border-radius:50%; margin:0 6px 0 12px; vertical-align:middle }
.tbl { overflow-x:auto; border:1px solid var(--rule); border-radius:10px; background:var(--surface) }
table { border-collapse:collapse; width:100%; font-size:.9rem }
th,td { text-align:left; padding:10px 14px; border-bottom:1px solid var(--rule); vertical-align:top }
th { font:500 .72rem var(--mono); text-transform:uppercase; letter-spacing:.06em; color:var(--muted) }
tr:last-child td { border-bottom:0 } td:nth-child(2) { font-variant-numeric:tabular-nums }
td.trap { color:var(--warn) }
.pillars { display:grid; grid-template-columns:repeat(auto-fill,minmax(320px,1fr)); gap:20px; align-items:start }
.pillar { min-width:0; display:grid; gap:10px }
.pillar header { display:flex; gap:10px; align-items:baseline; border-bottom:2px solid var(--fg); padding-bottom:6px }
.pid { font:500 .8rem var(--mono); color:var(--accent) }
.rev { font-size:.88rem; color:var(--muted) }
.pillar ul { list-style:none; padding:0; margin:0; display:grid; gap:10px }
.probe { background:var(--surface); border:1px solid var(--rule); border-radius:8px; padding:14px; display:grid; gap:8px }
.probe.seed { border-style:dashed } .empty { font-size:.88rem; color:var(--muted); font-style:italic }
.q { font-weight:600; line-height:1.45 }
.fals { font-size:.86rem } .fals span { font:500 .7rem var(--mono); text-transform:uppercase; letter-spacing:.05em; color:var(--warn); margin-right:4px }
.basis { font-size:.8rem; color:var(--muted) }
.chips,.mechs { display:flex; flex-wrap:wrap; gap:6px }
.chip { font:500 .7rem/1 var(--mono); padding:4px 7px; border-radius:4px; text-transform:uppercase; letter-spacing:.04em }
.t-evidence { background:var(--accent-soft); color:var(--accent) }
.t-inference { background:var(--warn-soft); color:var(--warn) }
.t-value { background:var(--violet-soft); color:var(--violet) }
.link { border:1px solid var(--rule); color:var(--muted) }
.mech { font:.72rem var(--mono); color:var(--muted) } .mech::before { content:"#" }
.rej { display:grid; gap:8px; padding:0; list-style:none; font-size:.9rem; max-width:80ch }
code { font:.82rem var(--mono); background:var(--accent-soft); color:var(--accent); padding:1px 5px; border-radius:3px; margin-right:6px }
pre { font:.82rem/1.5 var(--mono); background:var(--surface); border:1px solid var(--rule); border-radius:8px; padding:14px; overflow-x:auto; margin:0 }
ol.steps { margin:0; padding-left:1.2em; display:grid; gap:6px; max-width:72ch }
</style>"""


def esc(x: object) -> str:
    """HTML-escape any value, quotes included."""
    return html.escape(str(x), quote=True)


def pct(x: float) -> str:
    """Format a fraction as a whole percentage."""
    return f"{x:.0%}"


def climb_svg(log: list[dict], w: int = 640, h: int = 220, pad: int = 36) -> str:
    """Draw the accepted score path of a hill-climb log as an inline SVG."""
    path: list[dict] = [s for s in log if s.get("outcome", "accepted") in ("start", "accepted")] or log[:1]
    ys: list[float] = [float(s["score"]) for s in path]
    lo: float = min(0.3, int(min(ys) * 10) / 10) if ys else 0.0
    hi: float = 1.0
    n: int = max(len(ys) - 1, 1)

    def x_at(i: int) -> float:
        return pad + (w - 2 * pad) * i / n

    def y_at(v: float) -> float:
        return h - pad - (h - 2 * pad) * (v - lo) / (hi - lo)

    pts: str = " ".join(f"{x_at(i):.1f},{y_at(v):.1f}" for i, v in enumerate(ys))
    area: str = f"{x_at(0):.1f},{y_at(lo):.1f} {pts} {x_at(len(ys) - 1):.1f},{y_at(lo):.1f}"
    grid: str = "".join(
        f'<line x1="{pad}" x2="{w - pad}" y1="{y_at(g):.1f}" y2="{y_at(g):.1f}" class="grid"/>'
        f'<text x="{pad - 6}" y="{y_at(g) + 4:.1f}" class="tick" text-anchor="end">{g:.1f}</text>'
        for g in (0.2, 0.4, 0.6, 0.8, 1.0) if g >= lo)
    dots: str = "".join(
        f'<circle cx="{x_at(i):.1f}" cy="{y_at(float(s["score"])):.1f}" r="3.2" '
        f'class="{"dot-rm" if s.get("move") == "remove" else "dot"}">'
        f'<title>step {esc(s.get("step"))}: {esc(s.get("move"))} {esc(s.get("probe") or "")} '
        f'→ {esc(s["score"])}</title></circle>'
        for i, s in enumerate(path))
    xt: str = "".join(f'<text x="{x_at(i):.1f}" y="{h - pad + 16}" class="tick" text-anchor="middle">{i}</text>'
                      for i in range(0, len(ys), 5))
    label: str = esc(f"Score by hill-climb step, from {ys[0]} to {ys[-1]}") if ys else "Score by hill-climb step"
    return (f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{label}">'
            f'{grid}{xt}<polygon points="{area}" class="area"/><polyline points="{pts}" class="line"/>{dots}'
            f'<text x="{w / 2}" y="{h - 4}" class="tick" text-anchor="middle">step</text></svg>')


def reject_reason(p: dict, covered: set[str], needed: set[str], text: dict) -> tuple[str, str]:
    """Why a pool probe was left out, derived from the probe itself. Returns (kind, sentence)."""
    if not lab.is_valid(p):
        kind = "invalid"
    elif not set(p.get("detects", [])) & needed:
        kind = "empty"
    elif set(p.get("detects", [])) <= covered:
        kind = "redundant"
    else:
        kind = "other"
    return kind, text["reasons"][kind]


def probe_card(p: dict, seed_ids: set[str], text: dict) -> str:
    """One probe of the delivered framework as a list item."""
    seed: bool = p["id"] in seed_ids
    fals: str = (f'<p class="fals"><span>Would be wrong if</span> {esc(p["falsifier"])}</p>'
                 if p.get("falsifier") else "")
    if p.get("basis"):
        basis: str = f'<p class="basis">{esc(p["basis"])}</p>'
    else:
        basis = f'<p class="basis">{esc(text["seed_basis"])}</p>' if seed else ""
    mech: str = "".join(f'<span class="mech">{esc(m)}</span>' for m in p.get("detects", []))
    return (f'<li class="probe{" seed" if seed else ""}"><div class="chips">'
            f'<span class="chip t-{esc(p["type"])}">{esc(p["type"])}</span>'
            f'<span class="chip link">{esc(str(p["link"]).replace("_", " "))}</span></div>'
            f'<p class="q">{esc(p["text"])}</p>{fals}{basis}<div class="mechs">{mech}</div></li>')


def render(r: dict, text: dict) -> str:
    """Build report.html from a lab result and the static report text.

    Parameters
    ----------
    r : dict
        Parsed ``result.json`` written by ``lab.run``.
    text : dict
        Parsed ``data/report.json``.

    Returns
    -------
    str
        The page.
    """
    seed_ids: set[str] = set(r.get("seed_ids", []))
    covered: set[str] = {m for p in r["framework"] for m in p.get("detects", [])}
    needed: set[str] = {m for c in r["cases"] for m in c["mechanisms"]}
    pool_by: dict[str, dict] = {p["id"]: p for p in r["pool"]}

    pillar_html: list[str] = []
    for pl in r["pillars"]:
        items: list[str] = [probe_card(p, seed_ids, text) for p in r["framework"] if p["pillar"] == pl["id"]]
        body: str = "".join(items) or f'<li class="empty">{esc(text["empty_pillar"])}</li>'
        pillar_html.append(f'<section class="pillar"><header><span class="pid">{esc(pl["id"])}</span>'
                           f'<h3>{esc(pl["name"])}</h3></header>'
                           f'<p class="rev">{esc(pl["revision"])}</p><ul>{body}</ul></section>')

    v: dict = r["validation"]
    miss_rows: str = "".join(
        f'<tr><td>{esc(cid)}</td><td>{pct(x["coverage"])}</td>'
        f'<td>{", ".join(esc(m) for m in x["missed"]) or "—"}</td></tr>'
        for cid, x in v["test"]["per_case"].items())
    case_rows: str = "".join(
        f'<tr><td>{esc(c["id"])}</td><td><span class="chip '
        f'{"t-evidence" if c["kind"] == "empirical" else "t-value"}">{esc(c["kind"])}</span></td>'
        f'<td>{esc(c["split"])}</td><td>{esc(c["source"])}</td><td class="trap">{esc(c["trap"])}</td></tr>'
        for c in r["cases"])
    reasons: list[tuple[str, str, str]] = [(pid, *reject_reason(pool_by[pid], covered, needed, text))
                                           for pid in r["rejected"] if pid in pool_by]
    rej_rows: str = "".join(f'<li><code>{esc(pid)}</code> {esc(why)}</li>' for pid, _, why in reasons)
    redundant: list[str] = [pid for pid, kind, _ in reasons if kind == "redundant"]
    b, f = r["baseline"], r["final"]
    n_train: int = sum(1 for c in r["cases"] if c["split"] == "train")
    vetoed: int = sum(1 for s in r.get("log_train", []) if s.get("reason") == "holdout regressed")
    misses: dict[str, list[str]] = {cid: x["missed"] for cid, x in v["test"]["per_case"].items() if x["missed"]}
    if misses:
        missed_tags: list[str] = sorted({m for ms in misses.values() for m in ms})
        heldout_html: str = (
            f"<p>Fitted on the {n_train} training cases, the framework reached {pct(v['train']['coverage'])} "
            f"there and {pct(v['test']['coverage'])} on held-out cases. It missed: "
            + ", ".join(f"<b>{esc(m)}</b>" for m in missed_tags)
            + f". {esc(text['heldout_missed'])}</p><p>{esc(text['heldout_advice'])}</p>")
    else:
        heldout_html = (f"<p>Fitted on the {n_train} training cases, the framework covered every held-out "
                        f"mechanism. {esc(text['heldout_none_missed'])}</p>")
    heldout_html += f"<p>{esc(text['heldout_gate'])} Vetoed moves: {vetoed}.</p>"
    if r.get("undetectable"):
        heldout_html += ("<p><b>No probe in the pool detects:</b> " + ", ".join(esc(m) for m in r["undetectable"])
                         + f". {esc(text['undetectable'])}</p>")

    illustrative: list[str] = [c["id"] for c in r["cases"] if c["split"] == "test" and c["kind"] == "illustrative"]
    limits: list[str] = [f"<p><b>{esc(head)}</b> {esc(body)}</p>" for head, body in text["limits"]]
    if illustrative:
        limits.append(f"<p><b>{esc(text['illustrative_limit'])}</b> {', '.join(esc(c) for c in illustrative)}.</p>")
    redundancy: str = esc(text["redundancy_note"])
    if redundant:
        redundancy += " " + ", ".join(f"<code>{esc(pid)}</code>" for pid in redundant[:3])
    labels: dict = text["score_labels"]
    seed_version: str = esc(r.get("seed_version", ""))
    commands: str = esc("\n".join(lab.COMMANDS.values()))
    next_steps: str = "".join(f"<li>{esc(s)}</li>" for s in text["next_steps"])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{esc(text['title'])}</title>
{HEAD}
</head><body>
<div class="wrap">
<header>
  <p class="eyebrow">{esc(text['eyebrow'])}</p>
  <h1>{esc(text['title'])}</h1>
  <p class="lede">{esc(text['lede'])}</p>
</header>

<section>
  <h2>Result</h2>
  <div class="score">
    <div><b>{pct(b['coverage'])}</b><span>{esc(labels['baseline'].format(n_cases=len(r['cases'])))} ({seed_version})</span></div>
    <div class="hl"><b>{pct(f['coverage'])}</b><span>{esc(labels['final'].format(n_probes=f['n_probes']))}</span></div>
    <div class="wn"><b>{pct(v['test']['coverage'])}</b><span>{esc(labels['heldout'].format(n_train=n_train))}</span></div>
    <div><b>{esc(b['score'])} → {esc(f['score'])}</b><span>{esc(labels['composite'])}</span></div>
  </div>
</section>

<section>
  <h2>The climb</h2>
  <div class="chart">{climb_svg(r['log_final'])}
  <p class="legend"><i style="background:var(--accent)"></i>{esc(text['legend_add'])}<i style="background:var(--warn)"></i>{esc(text['legend_remove'])}</p></div>
</section>

<section class="prose">
  <h2>What the held-out test shows</h2>
  {heldout_html}
</section>
<div class="tbl"><table><thead><tr><th>Held-out case</th><th>Coverage</th><th>Missed mechanisms</th></tr></thead><tbody>{miss_rows}</tbody></table></div>

<section>
  <h2>The delivered framework</h2>
  <p class="lede" style="margin:0 0 20px">Final fit on all {len(r['cases'])} cases. {esc(text['framework_intro'])}</p>
  <div class="pillars">{''.join(pillar_html)}</div>
</section>

<section>
  <h2>Rejected candidates</h2>
  <ul class="rej">{rej_rows}</ul>
  <p class="legend" style="max-width:72ch">{redundancy}</p>
</section>

<section>
  <h2>Benchmark cases</h2>
  <div class="tbl"><table><thead><tr><th>Case</th><th>Kind</th><th>Split</th><th>Source</th><th>Trap to avoid</th></tr></thead><tbody>{case_rows}</tbody></table></div>
</section>

<section class="prose">
  <h2>Limits of this version</h2>
  {''.join(limits)}
</section>

<section class="prose">
  <h2>Next climbs</h2>
  <ol class="steps">{next_steps}</ol>
  <pre>{commands}</pre>
</section>
</div>
</body></html>
"""


def main(argv: list[str] | None = None) -> Path:
    """Render ``<DIR>/result.json`` to ``<DIR>/report.html`` and return the report path."""
    args: list[str] = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        raise ValueError(f"expected one argument, got {len(args)}. Fix: run `{lab.COMMANDS['render']}`.")
    out: Path = Path(args[0])
    src: Path = out / "result.json"
    if not src.is_file():
        raise ValueError(f"{src} does not exist. Fix: run `{lab.COMMANDS['run']}` first.")
    text: dict = json.loads((lab.DATA / "report.json").read_text(encoding="utf-8"))
    page: str = render(json.loads(src.read_text(encoding="utf-8")), text)
    (out / "report.html").write_text(page, encoding="utf-8")
    print(f"wrote {out / 'report.html'}")
    return out / "report.html"


if __name__ == "__main__":
    main()
