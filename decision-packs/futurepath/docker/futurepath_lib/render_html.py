"""Render a lab result.json to report.html.

Usage: python -m futurepath_lib.render_html RESULT_DIR
"""
import html
import json
import sys
from pathlib import Path

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
r = json.loads((OUT / "result.json").read_text(encoding="utf-8"))
e = html.escape


def pct(x):
    return f"{x:.0%}"


def climb_svg(log, w=640, h=220, pad=36):
    ys = [s["score"] for s in log]
    lo, hi = 0.3, 1.0
    n = len(ys) - 1
    X = lambda i: pad + (w - 2 * pad) * i / n
    Y = lambda v: h - pad - (h - 2 * pad) * (v - lo) / (hi - lo)
    pts = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(ys))
    area = f"{X(0):.1f},{Y(lo):.1f} {pts} {X(n):.1f},{Y(lo):.1f}"
    grid = "".join(
        f'<line x1="{pad}" x2="{w-pad}" y1="{Y(g):.1f}" y2="{Y(g):.1f}" class="grid"/>'
        f'<text x="{pad-6}" y="{Y(g)+4:.1f}" class="tick" text-anchor="end">{g:.1f}</text>'
        for g in (0.4, 0.6, 0.8, 1.0))
    dots = "".join(
        f'<circle cx="{X(i):.1f}" cy="{Y(s["score"]):.1f}" r="3.2" class="{"dot-rm" if s["move"]=="remove" else "dot"}">'
        f'<title>step {s["step"]}: {s["move"]} {s["probe"] or ""} → {s["score"]}</title></circle>'
        for i, s in enumerate(log))
    xt = "".join(f'<text x="{X(i):.1f}" y="{h-pad+16}" class="tick" text-anchor="middle">{i}</text>'
                 for i in range(0, n + 1, 5))
    return (f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Score by hill-climb step, from {ys[0]} to {ys[-1]}">'
            f'{grid}{xt}<polygon points="{area}" class="area"/><polyline points="{pts}" class="line"/>{dots}'
            f'<text x="{w/2}" y="{h-4}" class="tick" text-anchor="middle">step</text></svg>')


final_ids = {p["id"] for p in r["framework"]}
covered = {m for p in r["framework"] for m in p["detects"]}
pool = r["pool"]
pool_by = {p["id"]: p for p in pool}


def reject_reason(pid):
    p = pool_by[pid]
    if p["basis"].startswith("Decoy"):
        if p["type"] == "inference" and not p.get("falsifier"):
            return "Unfalsifiable: it claims broad coverage but names no condition under which it would be wrong, so it counts for nothing."
        return "No diagnostic content: it surfaces none of the benchmark mechanisms."
    if set(p["detects"]) <= covered:
        return "Redundant under the current benchmark: probes already selected cover all of its mechanisms."
    return "Not selected."


pillar_html = []
for pl in r["pillars"]:
    ps = [p for p in r["framework"] if p["pillar"] == pl["id"]]
    items = []
    for p in ps:
        seed = p["id"].startswith("seed_")
        fals = f'<p class="fals"><span>Would be wrong if</span> {e(p["falsifier"])}</p>' if p.get("falsifier") else ""
        basis = f'<p class="basis">{e(p["basis"])}</p>' if p.get("basis") else (
            '<p class="basis">Original 2024 component, kept for pillar and link coverage; it detects few mechanisms.</p>' if seed else "")
        mech = "".join(f'<span class="mech">{e(m)}</span>' for m in p["detects"])
        items.append(
            f'<li class="probe{" seed" if seed else ""}"><div class="chips"><span class="chip t-{p["type"]}">{p["type"]}</span>'
            f'<span class="chip link">{e(p["link"].replace("_", " "))}</span></div>'
            f'<p class="q">{e(p["text"])}</p>{fals}{basis}<div class="mechs">{mech}</div></li>')
    body = "".join(items) if items else '<li class="empty">No probe selected. This pillar is a gap in the benchmark, not evidence that it doesn\'t matter.</li>'
    pillar_html.append(f'<section class="pillar"><header><span class="pid">{pl["id"]}</span><h3>{e(pl["name"])}</h3></header>'
                       f'<p class="rev">{e(pl["revision"])}</p><ul>{body}</ul></section>')

v = r["validation"]
miss_rows = "".join(
    f'<tr><td>{e(cid)}</td><td>{pct(x["coverage"])}</td><td>{", ".join(e(m) for m in x["missed"]) or "—"}</td></tr>'
    for cid, x in v["test"]["per_case"].items())
case_rows = "".join(
    f'<tr><td>{e(c["id"])}</td><td><span class="chip {"t-evidence" if c["kind"]=="empirical" else "t-value"}">{c["kind"]}</span></td>'
    f'<td>{c["split"]}</td><td>{e(c["source"])}</td><td class="trap">{e(c["trap"])}</td></tr>' for c in r["cases"])
rej_rows = "".join(f'<li><code>{e(pid)}</code> {e(reject_reason(pid))}</li>' for pid in r["rejected"])
b, f = r["baseline"], r["final"]
n_train = sum(1 for c in r["cases"] if c["split"] == "train")
misses = {cid: x["missed"] for cid, x in v["test"]["per_case"].items() if x["missed"]}
if misses:
    missed_tags = sorted({m for ms in misses.values() for m in ms})
    heldout_html = (f"<p>Fitted on the {n_train} training cases, the framework reached {pct(v['train']['coverage'])} there "
                    f"and {pct(v['test']['coverage'])} on held-out cases. It missed: "
                    + ", ".join(f"<b>{e(m)}</b>" for m in missed_tags)
                    + ". No training case required these mechanisms, so the climber never paid for them.</p>"
                    "<p>A framework tuned on the failures it already knows under-weights the ones it has not met. "
                    "Grow the benchmark with cases chosen to break the current framework.</p>")
else:
    heldout_html = (f"<p>Fitted on the {n_train} training cases, the framework covered every held-out mechanism. "
                    "The held-out cases are not hard enough yet; add cases chosen to break it.</p>")
if r.get("undetectable"):
    heldout_html += ("<p><b>No probe in the pool detects:</b> " + ", ".join(e(m) for m in r["undetectable"])
                     + ". The pool needs new probes before the climber can cover these.</p>")

page = f"""<title>FuturePath Lab</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo:wght@500;700;800&family=Public+Sans:wght@400;600&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>
/* Layout: single reading column, scorecard band, pillar grid that collapses to one column */
:root {{
  --bg:#f5f6f4; --surface:#ffffff; --fg:#1b2422; --muted:#5b6865; --rule:#d9dfdc;
  --accent:#0f6e6a; --accent-soft:#e1efed; --warn:#a4501f; --warn-soft:#f6e7dc; --violet:#5a4a9c; --violet-soft:#ebe8f5;
  --display:"Archivo",system-ui,sans-serif; --body:"Public Sans",system-ui,sans-serif; --mono:"IBM Plex Mono",ui-monospace,monospace;
}}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{
  --bg:#121816; --surface:#1a2220; --fg:#e4ebe8; --muted:#9aa8a4; --rule:#2c3633;
  --accent:#4fbcb4; --accent-soft:#16312e; --warn:#e3925f; --warn-soft:#3a2418; --violet:#a99cf0; --violet-soft:#262140; color-scheme:dark }} }}
:root[data-theme="dark"] {{
  --bg:#121816; --surface:#1a2220; --fg:#e4ebe8; --muted:#9aa8a4; --rule:#2c3633;
  --accent:#4fbcb4; --accent-soft:#16312e; --warn:#e3925f; --warn-soft:#3a2418; --violet:#a99cf0; --violet-soft:#262140; color-scheme:dark }}
body {{ background:var(--bg); color:var(--fg); font:16px/1.6 var(--body); }}
.wrap {{ max-width:1080px; margin:0 auto; padding-block:40px 64px;
  padding-left:max(16px, env(safe-area-inset-left,0px)); padding-right:max(16px, env(safe-area-inset-right,0px));
  display:grid; gap:48px; }}
h1,h2,h3 {{ font-family:var(--display); text-wrap:balance; margin:0; line-height:1.15 }}
h1 {{ font-size:clamp(2rem,5vw,3.1rem); font-weight:800; letter-spacing:-.02em }}
h2 {{ font-size:1.5rem; font-weight:700; margin-bottom:12px }}
h3 {{ font-size:1.05rem; font-weight:700 }}
p {{ margin:0 }}
.lede {{ max-width:68ch; color:var(--muted); font-size:1.08rem; margin-top:14px }}
.eyebrow {{ font:500 .75rem/1 var(--mono); letter-spacing:.08em; text-transform:uppercase; color:var(--accent); margin-bottom:12px }}
.prose {{ max-width:68ch; display:grid; gap:12px }}
.score {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:1px; background:var(--rule); border:1px solid var(--rule); border-radius:10px; overflow:hidden }}
.score div {{ background:var(--surface); padding:18px 20px; display:grid; gap:4px }}
.score b {{ font:700 2rem/1 var(--display); font-variant-numeric:tabular-nums }}
.score span {{ font-size:.85rem; color:var(--muted) }}
.score .hl b {{ color:var(--accent) }} .score .wn b {{ color:var(--warn) }}
.chart {{ background:var(--surface); border:1px solid var(--rule); border-radius:10px; padding:16px; overflow-x:auto }}
.chart svg {{ width:100%; min-width:480px; height:auto; display:block }}
.grid {{ stroke:var(--rule); stroke-width:1 }} .tick {{ fill:var(--muted); font:11px var(--mono) }}
.area {{ fill:var(--accent-soft) }} .line {{ fill:none; stroke:var(--accent); stroke-width:2.2 }}
.dot {{ fill:var(--accent) }} .dot-rm {{ fill:var(--warn) }}
.legend {{ font-size:.85rem; color:var(--muted); margin-top:8px }}
.legend i {{ display:inline-block; width:9px; height:9px; border-radius:50%; margin:0 6px 0 12px; vertical-align:middle }}
.tbl {{ overflow-x:auto; border:1px solid var(--rule); border-radius:10px; background:var(--surface) }}
table {{ border-collapse:collapse; width:100%; font-size:.9rem }}
th,td {{ text-align:left; padding:10px 14px; border-bottom:1px solid var(--rule); vertical-align:top }}
th {{ font:500 .72rem var(--mono); text-transform:uppercase; letter-spacing:.06em; color:var(--muted) }}
tr:last-child td {{ border-bottom:0 }} td:nth-child(2) {{ font-variant-numeric:tabular-nums }}
td.trap {{ color:var(--warn) }}
.pillars {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(320px,1fr)); gap:20px; align-items:start }}
.pillar {{ min-width:0; display:grid; gap:10px }}
.pillar header {{ display:flex; gap:10px; align-items:baseline; border-bottom:2px solid var(--fg); padding-bottom:6px }}
.pid {{ font:500 .8rem var(--mono); color:var(--accent) }}
.rev {{ font-size:.88rem; color:var(--muted) }}
.pillar ul {{ list-style:none; padding:0; margin:0; display:grid; gap:10px }}
.probe {{ background:var(--surface); border:1px solid var(--rule); border-radius:8px; padding:14px; display:grid; gap:8px }}
.probe.seed {{ border-style:dashed }} .empty {{ font-size:.88rem; color:var(--muted); font-style:italic }}
.q {{ font-weight:600; line-height:1.45 }}
.fals {{ font-size:.86rem }} .fals span {{ font:500 .7rem var(--mono); text-transform:uppercase; letter-spacing:.05em; color:var(--warn); margin-right:4px }}
.basis {{ font-size:.8rem; color:var(--muted) }}
.chips,.mechs {{ display:flex; flex-wrap:wrap; gap:6px }}
.chip {{ font:500 .7rem/1 var(--mono); padding:4px 7px; border-radius:4px; text-transform:uppercase; letter-spacing:.04em }}
.t-evidence {{ background:var(--accent-soft); color:var(--accent) }}
.t-inference {{ background:var(--warn-soft); color:var(--warn) }}
.t-value {{ background:var(--violet-soft); color:var(--violet) }}
.link {{ border:1px solid var(--rule); color:var(--muted) }}
.mech {{ font:.72rem var(--mono); color:var(--muted) }} .mech::before {{ content:"#" }}
.rej {{ display:grid; gap:8px; padding:0; list-style:none; font-size:.9rem; max-width:80ch }}
code {{ font:.82rem var(--mono); background:var(--accent-soft); color:var(--accent); padding:1px 5px; border-radius:3px; margin-right:6px }}
pre {{ font:.82rem/1.5 var(--mono); background:var(--surface); border:1px solid var(--rule); border-radius:8px; padding:14px; overflow-x:auto; margin:0 }}
ol.steps {{ margin:0; padding-left:1.2em; display:grid; gap:6px; max-width:72ch }}
</style>
<div class="wrap">
<header>
  <p class="eyebrow">FuturePath · test → hill-climb → deliver</p>
  <h1>FuturePath Lab</h1>
  <p class="lede">The 2024 FuturePath framework treated as a hypothesis and tested against cases drawn from Chinese institutional research, African political economy and the Huang–Li debate. Each case records the mechanism a competent review must surface and the naive conclusion it must avoid. A hill-climber searches a pool of candidate diagnostic probes. Results are checked on held-out cases before the final framework is fitted.</p>
</header>

<section>
  <h2>Result</h2>
  <div class="score">
    <div><b>{pct(b['coverage'])}</b><span>Mechanisms the 2024 framework surfaces, all {len(r['cases'])} cases</span></div>
    <div class="hl"><b>{pct(f['coverage'])}</b><span>Mechanisms the climbed framework surfaces ({f['n_probes']} probes)</span></div>
    <div class="wn"><b>{pct(v['test']['coverage'])}</b><span>Held-out coverage when fitted on the {n_train} train cases only</span></div>
    <div><b>{b['score']} → {f['score']}</b><span>Composite score (coverage, links, pillars, validity, parsimony)</span></div>
  </div>
</section>

<section>
  <h2>The climb</h2>
  <div class="chart">{climb_svg(r['log_final'])}
  <p class="legend"><i style="background:var(--accent)"></i>probe added<i style="background:var(--warn)"></i>generic 2024 question removed</p></div>
</section>

<section class="prose">
  <h2>What the held-out test shows</h2>
  {heldout_html}
</section>
<div class="tbl"><table><thead><tr><th>Held-out case</th><th>Coverage</th><th>Missed mechanisms</th></tr></thead><tbody>{miss_rows}</tbody></table></div>

<section>
  <h2>The delivered framework</h2>
  <p class="lede" style="margin:0 0 20px">Final fit on all {len(r['cases'])} cases. Each probe is typed as <span class="chip t-evidence">evidence</span>, <span class="chip t-inference">inference</span> or <span class="chip t-value">value</span>, which keeps what the evidence shows separate from what we infer and what we value. Each probe is tied to a link in the Conversion Framework. Inference probes must state what would prove them wrong. Dashed cards are original 2024 questions that survived only because they cover a pillar or link.</p>
  <div class="pillars">{''.join(pillar_html)}</div>
</section>

<section>
  <h2>Rejected candidates</h2>
  <ul class="rej">{rej_rows}</ul>
  <p class="legend" style="max-width:72ch">Redundancy here only means redundant for this benchmark. Probes such as <code>remedy_route</code> and <code>independent_cause_definition</code> were dropped because another probe carries the same tag. That is a weakness of a tag-based evaluator, and it is listed below.</p>
</section>

<section>
  <h2>Benchmark cases</h2>
  <div class="tbl"><table><thead><tr><th>Case</th><th>Kind</th><th>Split</th><th>Source</th><th>Trap to avoid</th></tr></thead><tbody>{case_rows}</tbody></table></div>
</section>

<section class="prose">
  <h2>Limits of this version</h2>
  <p><b>The evaluator checks coverage, not correctness.</b> Mechanism tags on cases and probes are hand-assigned from the sources as summarised in our discussion. A probe gets credit for naming a mechanism, not for producing a right verdict on real data.</p>
  <p><b>Three held-out cases are illustrative.</b> The formalisation programme, industrial park and agricultural processing cases are hypotheticals from our earlier discussion. They test reasoning, not empirical fit.</p>
  <p><b>Weights are judgements.</b> Coverage carries 60% of the score. The rest goes to Conversion-link coverage, pillar coverage, falsifiability and a small per-probe parsimony cost. Change them in <code>lab.py</code> and rerun.</p>
  <p><b>Set-cover bias.</b> Steepest ascent with a parsimony cost picks the smallest set of probes that covers the tags. Probes that matter for reasons the tags don't capture can be dropped.</p>
</section>

<section class="prose">
  <h2>Next climbs</h2>
  <ol class="steps">
    <li>Add adversarial cases that break the current framework: African budget-execution data, a Chinese local-debt restructuring, a decentralisation reversal.</li>
    <li>Swap tag matching for a judged run. Apply the framework to a real case file and score its verdict against an expert panel or an LLM judge with a fixed rubric.</li>
    <li>Report leave-one-case-out generalisation instead of a single split.</li>
    <li>Let probes earn credit for the trap they defuse, not only for the mechanism they name.</li>
  </ol>
  <pre>python -m futurepath_lib.lab run --out DIR [--extra-cases F ...] [--extra-probes F ...]
python -m futurepath_lib.lab check-case proposed_cases.json
python -m futurepath_lib.render_html DIR</pre>
</section>
</div>
"""
(OUT / "report.html").write_text(page, encoding="utf-8")
print(f"wrote {OUT / 'report.html'}")
