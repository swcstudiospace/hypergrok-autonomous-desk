#!/usr/bin/env python3
"""Render a read-only desk dashboard from the desk root's own files. Stdlib only; no key, no exchange call.

  desk_dashboard.py --desk-root DIR [--out autonomy/dashboard.html] [--serve 8787]

Reads the policy, halt state, engine heartbeat, metrics, universe, strategies (status,
review, paper record), the send ledger, alerts, events and today's journal, and writes
one self-contained HTML page: a stat row, an equity line from the daily start-of-day
files and realised events, and tables. Nothing on the page can act; `--serve` is a
plain file server for the page and the desk's JSON, meant for a private network.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import html
import http.server
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import policy_gate  # noqa: E402
from engine import strategies  # noqa: E402

STYLE = """
<style>
:root { color-scheme: light; --bg:#fcfcfb; --card:#ffffff; --ink:#0b0b0b; --ink2:#52514e; --line:#e6e5e0; --series:#2a78d6;
        --good:#008300; --warn:#eda100; --bad:#e34948; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { color-scheme: dark; --bg:#1a1a19; --card:#232322; --ink:#ffffff; --ink2:#c3c2b7; --line:#3a3a38; --series:#3987e5; --good:#3fbf3f; --warn:#c98500; --bad:#e66767; } }
:root[data-theme="dark"] { color-scheme: dark; --bg:#1a1a19; --card:#232322; --ink:#ffffff; --ink2:#c3c2b7; --line:#3a3a38; --series:#3987e5; --good:#3fbf3f; --warn:#c98500; --bad:#e66767; }
body { margin:0; background:var(--bg); color:var(--ink); font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif; padding:20px; }
h1 { font-size:18px; margin:0 0 4px; } .sub { color:var(--ink2); margin-bottom:16px; }
.tiles { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; margin-bottom:18px; }
.tile { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:12px; }
.tile .k { color:var(--ink2); font-size:12px; } .tile .v { font-size:22px; font-weight:600; margin-top:2px; }
.status-good{color:var(--good)} .status-warn{color:var(--warn)} .status-bad{color:var(--bad)}
section { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:14px; margin-bottom:14px; overflow-x:auto; }
h2 { font-size:14px; margin:0 0 8px; color:var(--ink2); font-weight:600; }
table { border-collapse:collapse; width:100%; font-size:13px; } th,td { text-align:left; padding:5px 8px; border-bottom:1px solid var(--line); white-space:nowrap; } th { color:var(--ink2); font-weight:500; }
svg text { fill:var(--ink2); font-size:11px; } .grid { stroke:var(--line); } .series { stroke:var(--series); fill:none; stroke-width:2; }
.tip { position:absolute; pointer-events:none; background:var(--card); border:1px solid var(--line); border-radius:6px; padding:6px 8px; font-size:12px; display:none; }
pre { margin:0; white-space:pre-wrap; font-size:12px; color:var(--ink); }
</style>
"""


def read_json(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return default


def age_minutes(stamp: str | None) -> float | None:
    if not stamp:
        return None
    try:
        when = dt.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None
    return (dt.datetime.now(dt.timezone.utc) - when).total_seconds() / 60


def esc(value) -> str:
    return html.escape(str(value))


def equity_points(desk_root: str, network: str) -> list[tuple[str, float]]:
    points = []
    for path in sorted(glob.glob(policy_gate.state_path(desk_root, f"day-{network}-*.json"))):
        record = read_json(path, {})
        if record.get("start_equity_usd") is not None:
            points.append((record.get("date", os.path.basename(path)[len(f"day-{network}-"):-5]), float(record["start_equity_usd"])))
    heartbeat = read_json(policy_gate.state_path(desk_root, "engine-heartbeat.json"), {})
    if heartbeat.get("equity") is not None and heartbeat.get("at"):
        points.append((heartbeat["at"][:10] + " now", float(heartbeat["equity"])))
    return points


def equity_svg(points: list[tuple[str, float]]) -> str:
    if len(points) < 2:
        return "<p class='sub'>Equity line appears after two days of start-of-day records.</p>"
    width, height, pad = 720, 200, 36
    values = [v for _, v in points]
    lo, hi = min(values), max(values)
    span = (hi - lo) or max(abs(hi) * 0.02, 1.0)
    lo, hi = lo - span * 0.1, hi + span * 0.1
    xs = [pad + i * (width - 2 * pad) / (len(points) - 1) for i in range(len(points))]
    ys = [height - pad - (v - lo) / (hi - lo) * (height - 2 * pad) for v in values]
    path = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(zip(xs, ys)))
    grid = "".join(f"<line class='grid' x1='{pad}' x2='{width - pad}' y1='{height - pad - k * (height - 2 * pad) / 3:.1f}' y2='{height - pad - k * (height - 2 * pad) / 3:.1f}' />"
                   f"<text x='4' y='{height - pad - k * (height - 2 * pad) / 3 + 4:.1f}'>{lo + k * (hi - lo) / 3:,.0f}</text>" for k in range(4))
    dots = "".join(f"<circle cx='{x:.1f}' cy='{y:.1f}' r='8' fill='transparent' data-label='{esc(label)}: {v:,.2f} USD' />" for (label, v), x, y in zip(points, xs, ys))
    labels = f"<text x='{xs[0]:.1f}' y='{height - 10}'>{esc(points[0][0])}</text><text x='{xs[-1] - 60:.1f}' y='{height - 10}'>{esc(points[-1][0])}</text>"
    return (f"<div style='position:relative'><svg viewBox='0 0 {width} {height}' width='100%' role='img' aria-label='Equity, USD, by day'>{grid}<path class='series' d='{path}' />{dots}{labels}</svg>"
            "<div class='tip' id='tip'></div></div>"
            "<script>document.querySelectorAll('circle[data-label]').forEach(c=>{c.addEventListener('mousemove',e=>{const t=document.getElementById('tip');t.style.display='block';t.textContent=c.dataset.label;"
            "t.style.left=(e.offsetX+12)+'px';t.style.top=(e.offsetY-10)+'px';});c.addEventListener('mouseleave',()=>{document.getElementById('tip').style.display='none';});});</script>")


def table(headers: list[str], rows: list[list]) -> str:
    if not rows:
        return "<p class='sub'>nothing yet</p>"
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def render(desk_root: str) -> str:
    policy = read_json(os.path.join(desk_root, "autonomy.json"), {}) or {}
    mode = policy.get("mode", "off")
    halted = os.path.exists(policy_gate.state_path(desk_root, policy_gate.HALT_FILE))
    halt = read_json(policy_gate.state_path(desk_root, policy_gate.HALT_FILE), {}) if halted else {}
    heartbeat = read_json(policy_gate.state_path(desk_root, "engine-heartbeat.json"), {}) or {}
    cycle = read_json(policy_gate.state_path(desk_root, "heartbeat.json"), {}) or {}
    universe = read_json(policy_gate.state_path(desk_root, "universe.json"), {}) or {}
    hb_age = age_minutes(heartbeat.get("at"))
    now = dt.datetime.now(dt.timezone.utc)
    key = None
    try:
        if os.path.exists(policy_gate.state_path(desk_root, policy_gate.GATE_KEY_FILE)):
            key = policy_gate.gate_key(desk_root)
    except policy_gate.GateError:
        key = None

    tiles = [
        ("Policy mode", mode, "status-warn" if mode == "off" else ""),
        ("Desk", "HALTED" if halted else "running", "status-bad" if halted else "status-good"),
        ("Engine", f"{heartbeat.get('status', 'no heartbeat')}" + (f" ({hb_age:.0f} min ago)" if hb_age is not None else ""), "status-bad" if hb_age is None or hb_age > 10 else ""),
        ("Equity", f"{float(heartbeat.get('equity') or 0):,.2f} USD", ""),
        ("Positions", f"{heartbeat.get('positions', 0)} open, {len(heartbeat.get('unprotected') or [])} unprotected", "status-bad" if heartbeat.get("unprotected") else ""),
        ("Universe", f"{len(universe.get('coins') or [])} coins", ""),
        ("Last cycle", f"{cycle.get('status', 'none')} {cycle.get('finished_at', cycle.get('started_at', ''))}", ""),
    ]
    tiles_html = "".join(f"<div class='tile'><div class='k'>{esc(k)}</div><div class='v {cls}'>{esc(v)}</div></div>" for k, v, cls in tiles)

    strat_rows = []
    root = os.path.join(desk_root, "strategies")
    if os.path.isdir(root):
        for name in sorted(os.listdir(root)):
            folder = os.path.join(root, name)
            if not os.path.isfile(os.path.join(folder, "RULES.md")):
                continue
            with open(os.path.join(folder, "RULES.md"), encoding="utf-8") as handle:
                fm = strategies.parse_frontmatter(handle.read(6000))
            review, why = strategies.load_review(folder, key, now)
            paper = read_json(os.path.join(folder, "paper-record.json"), {}) or {}
            summary = ((review or {}).get("summary") or {}).get("overall") or {}
            strat_rows.append([name, fm.get("status", "draft"), fm.get("share", "1.0"), (review or {}).get("verdict", "-"), why,
                               f"{summary.get('total_return_pct', '-')}% / {summary.get('max_drawdown_pct', '-')}% DD / {summary.get('trades', '-')} trades" if summary else "-",
                               f"{paper.get('verdict', '-')} ({(paper.get('paper') or {}).get('trades', 0)} paper trades)" if paper else "-",
                               (heartbeat.get("strategies") or {}).get(name, {}).get("slots", "-")])

    sends = policy_gate.read_jsonl(policy_gate.state_path(desk_root, policy_gate.SENDS_LEDGER))
    send_rows = [[s.get("sent_at", ""), s.get("id", ""), s.get("kind", ""), s.get("status", ""), ", ".join(o.get("coin", "") for o in s.get("orders", []) if isinstance(o, dict))[:40]] for s in sends[-15:]][::-1]
    alerts_rows = [[a.get("at", ""), a.get("kind", ""), a.get("detail", "")[:120]] for a in policy_gate.read_jsonl(policy_gate.state_path(desk_root, "alerts.jsonl"))[-10:]][::-1]
    events = policy_gate.read_jsonl(policy_gate.state_path(desk_root, policy_gate.EVENTS_LOG))
    realised = [e for e in events if e.get("type") in ("realised_gain", "realised_loss")]
    realised_rows = [[e.get("at", ""), e.get("strategy", ""), e.get("coin", ""), f"{float(e.get('pnl_usd') or 0):+.2f}", e.get("exit", ""), e.get("hold_hours", "")] for e in realised[-15:]][::-1]
    plans = heartbeat.get("plans") or {}
    plan_rows = []
    for name, info in plans.items():
        reg = info.get("regime") or {}
        plan_rows.append([name, f"trend {reg.get('trend', 0):+.3f} vol_pct {reg.get('vol_pct', 0):.2f} gross {reg.get('gross_scale', 1)}", ", ".join(f"{c} {s:+.2f}" for c, s in (info.get("top") or [])[:6]),
                          ", ".join(f"{c}:{s}" for c, s in (info.get("plan") or {}).get("enter", {}).items()) or "-", ", ".join((info.get("plan") or {}).get("exit", {}).keys()) or "-"])
    journal_path = os.path.join(desk_root, "journal", f"{now:%Y-%m-%d}.md")
    journal = ""
    if os.path.exists(journal_path):
        with open(journal_path, encoding="utf-8") as handle:
            journal = handle.read()[-3000:]
    skipped = heartbeat.get("skipped") or {}

    parts = [
        "<meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'><meta http-equiv='refresh' content='60'>",
        "<title>HyperGrok Desk</title>", STYLE,
        f"<h1>HyperGrok desk</h1><div class='sub'>{esc(os.path.abspath(desk_root))} | rendered {now:%Y-%m-%d %H:%M:%S} UTC | read-only; this page cannot act</div>",
        f"<div class='tiles'>{tiles_html}</div>",
        (f"<section><h2>Halt</h2><pre>{esc(json.dumps(halt, indent=1))}</pre></section>" if halted else ""),
        f"<section><h2>Equity (start of day, {esc(mode)})</h2>{equity_svg(equity_points(desk_root, mode))}</section>",
        f"<section><h2>Strategies</h2>{table(['strategy', 'status', 'share', 'review', 'review state', 'backtest', 'paper record', 'slots'], strat_rows)}"
        + (f"<p class='sub'>skipped by the engine: {esc(json.dumps(skipped))}</p>" if skipped else "") + "</section>",
        f"<section><h2>Last decisions</h2>{table(['strategy', 'regime', 'top scores', 'enter', 'exit'], plan_rows)}</section>",
        f"<section><h2>Sends (latest 15)</h2>{table(['sent at', 'id', 'kind', 'status', 'coins'], send_rows)}</section>",
        f"<section><h2>Realised (latest 15)</h2>{table(['at', 'strategy', 'coin', 'pnl USD', 'exit', 'hold h'], realised_rows)}</section>",
        f"<section><h2>Alerts (latest 10)</h2>{table(['at', 'kind', 'detail'], alerts_rows)}</section>",
        f"<section><h2>Universe</h2><div class='sub'>{esc(', '.join(universe.get('coins') or []) or 'not yet written')}</div></section>",
        f"<section><h2>Journal today</h2><pre>{esc(journal) or 'no entry yet'}</pre></section>",
    ]
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desk-root", required=True)
    parser.add_argument("--out", default=None)
    parser.add_argument("--serve", type=int, default=None, help="serve the desk's autonomy folder on this port (read-only, private networks only)")
    args = parser.parse_args(argv)
    desk_root = os.path.abspath(args.desk_root)
    out = args.out or policy_gate.state_path(desk_root, "dashboard.html")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as handle:
        page = render(desk_root)
        cut = page.index("<h1>")
        handle.write("<!doctype html>\n<html><head>" + page[:cut] + "</head><body>" + page[cut:] + "</body></html>\n")
    print(f"dashboard written: {out}")
    if args.serve:
        directory = os.path.dirname(out)

        class Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **kw):
                super().__init__(*a, directory=directory, **kw)

            def do_POST(self):
                self.send_error(405)

            def log_message(self, *a):
                pass

        print(f"serving {directory} read-only on http://127.0.0.1:{args.serve}/dashboard.html (Ctrl-C to stop; re-run the renderer to refresh)")
        http.server.ThreadingHTTPServer(("127.0.0.1", args.serve), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
