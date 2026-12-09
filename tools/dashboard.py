#!/usr/bin/env python3
"""Panel web local del grupo (el equivalente al DApp de Phanes).

Sirve una pagina con el ranking, la tabla de calls y filtros, leyendo calls.db
en solo lectura. No necesita internet ni dependencias.

    python tools/dashboard.py                 # http://127.0.0.1:8787
    python tools/dashboard.py --port 9000
    python tools/dashboard.py --host 0.0.0.0   # accesible desde tu red local
"""

import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import points  # noqa: E402
import tg_bot  # noqa: E402

DB = os.path.join(common.ROOT, "calls.db")


def query(db_path, days=7, caller=None, q=None):
    conn = sqlite3.connect("file:%s?mode=ro" % db_path.replace("\\", "/"), uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = tg_bot.period_rows(conn, days)
        table = tg_bot.user_stats(rows)
        g = tg_bot.group_stats(rows)
        out_calls = []
        for r in sorted(rows, key=lambda r: r["t"] or 0, reverse=True):
            label = tg_bot.label(r)
            if caller and label != caller:
                continue
            if q:
                needle = q.lower()
                hay = " ".join(str(r[k] or "") for k in ("sym", "mint", "username", "name")).lower()
                if needle not in hay:
                    continue
            out_calls.append({
                "id": r["id"], "t": r["t"], "user": label, "sym": r["sym"],
                "name": tg_bot._row(r, "name"), "mint": r["mint"], "mcap0": tg_bot._row(r, "mcap0"),
                "peak_mc": tg_bot._row(r, "peak_mc"), "last_mc": tg_bot._row(r, "last_mc"),
                "peak": round(tg_bot.call_peak(r), 4),
                "now": round(tg_bot.call_mult(r), 4),
                "points": points.points(tg_bot._row(r, "mcap0"), tg_bot.call_peak(r)),
            })
        return {
            "summary": {
                "calls": g["calls"], "callers": g["callers"],
                "median": round(g["median"], 3), "best": round(g["best"], 3),
                "hit": round(g["hit"], 3), "points": round(g["points"], 2),
            },
            "callers": [{"label": s["label"], "points": round(s["points"], 2),
                         "calls": s["calls"], "hit": round(s["hit"], 3),
                         "median": round(s["median"], 3), "best": round(s["best"], 3)}
                        for s in table],
            "calls": out_calls,
        }
    finally:
        conn.close()


PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Saucex Calls · Panel</title>
<style>
:root{--bg:#0d111c;--card:#181e2e;--line:#2b3348;--txt:#eef1f7;--muted:#8f99ad;--accent:#34eb9c;--gold:#ffc857;--red:#ff5667}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(1200px 600px at 80% -10%,#163a30 0,transparent 60%),var(--bg);color:var(--txt);font:15px/1.45 -apple-system,Segoe UI,Roboto,Arial,sans-serif;padding:28px}
h1{font-size:26px;margin:0 0 4px}.sub{color:var(--muted);margin-bottom:22px}
.bar{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:18px;align-items:center}
button,select,input{background:var(--card);color:var(--txt);border:1px solid var(--line);border-radius:10px;padding:8px 12px;font:inherit}
button{cursor:pointer}button.on{border-color:var(--accent);color:var(--accent)}
input{min-width:220px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:22px}
.k{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px}
.k b{display:block;font-size:24px;margin-top:4px}.k span{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.06em}
.wrap{display:grid;grid-template-columns:1fr 320px;gap:18px}
@media(max-width:900px){.wrap{grid-template-columns:1fr}}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden}
th,td{padding:10px 12px;text-align:left;border-bottom:1px solid var(--line);white-space:nowrap}
th{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.05em}
tr:last-child td{border-bottom:none}td.num{font-variant-numeric:tabular-nums}
.g{color:var(--accent)}.r{color:var(--red)}.gold{color:var(--gold)}
.lb{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:8px 0;height:fit-content}
.lb div{display:flex;justify-content:space-between;padding:9px 16px;border-bottom:1px solid var(--line)}
.lb div:last-child{border-bottom:none}.lb small{color:var(--muted)}
.mono{font-family:Consolas,monospace;font-size:12px;color:var(--muted)}
a{color:inherit;text-decoration:none}
</style></head><body>
<h1>Saucex Calls</h1>
<div class="sub">Panel del grupo · se actualiza solo cada 30 s · <span id="stamp"></span></div>
<div class="bar">
  <button data-d="1">1D</button><button data-d="7" class="on">1W</button>
  <button data-d="30">1M</button><button data-d="all">ALL</button>
  <input id="q" placeholder="Buscar token, CA o caller...">
  <select id="caller"><option value="">Todos los callers</option></select>
</div>
<div class="cards" id="cards"></div>
<div class="wrap">
  <div style="overflow:auto"><table>
    <thead><tr><th>Token</th><th>Caller</th><th>Entrada</th><th>ATH</th><th>Ahora</th><th>x ATH</th><th>x ahora</th><th>Puntos</th><th>Hace</th></tr></thead>
    <tbody id="rows"></tbody>
  </table></div>
  <div class="lb" id="lb"></div>
</div>
<script>
let days="7";
const fmt=v=>!v?"s/d":v>=1e6?"$"+(v/1e6).toFixed(2)+"M":v>=1e3?"$"+(v/1e3).toFixed(1)+"K":"$"+Math.round(v);
const ago=t=>{const s=Math.max(0,(Date.now()/1000-t));if(s>86400)return Math.floor(s/86400)+"d";if(s>3600)return Math.floor(s/3600)+"h";return Math.floor(s/60)+"m"};
const mult=v=>(v>=5?"gold":v>=2?"g":v>=1?"":"r");
async function load(){
  const q=document.getElementById("q").value;
  const caller=document.getElementById("caller").value;
  const r=await fetch("/api/calls?days="+days+"&q="+encodeURIComponent(q)+"&caller="+encodeURIComponent(caller));
  const d=await r.json();
  const s=d.summary;
  document.getElementById("cards").innerHTML=[
    ["Calls",s.calls],["Callers",s.callers],["Mediana","x"+s.median],
    ["Mejor","x"+s.best],["Hit 2x",Math.round(s.hit*100)+"%"],["Puntos",s.points]
  ].map(([k,v])=>`<div class="k"><span>${k}</span><b>${v}</b></div>`).join("");
  const sel=document.getElementById("caller");const cur=sel.value;
  sel.innerHTML='<option value="">Todos los callers</option>'+d.callers.map(c=>`<option>${c.label}</option>`).join("");
  sel.value=cur;
  document.getElementById("rows").innerHTML=d.calls.map(c=>`<tr>
    <td><b>${c.sym||c.mint.slice(0,6)}</b><div class="mono">${c.mint.slice(0,10)}…</div></td>
    <td>${c.user}</td><td class="num">${fmt(c.mcap0)}</td><td class="num">${fmt(c.peak_mc)}</td>
    <td class="num">${fmt(c.last_mc)}</td><td class="num ${mult(c.peak)}">x${c.peak.toFixed(2)}</td>
    <td class="num ${mult(c.now)}">x${c.now.toFixed(2)}</td><td class="num">${c.points.toFixed(2)}</td>
    <td>${ago(c.t)}</td></tr>`).join("")||'<tr><td colspan="9">Sin calls con esos filtros.</td></tr>';
  document.getElementById("lb").innerHTML=d.callers.slice(0,10).map((c,i)=>`<div><span>${i+1}. ${c.label}</span><span><b>${c.points}</b> <small>pts · ${c.calls} calls</small></span></div>`).join("")||"<div>Sin calls.</div>";
  document.getElementById("stamp").textContent=new Date().toLocaleTimeString();
}
document.querySelectorAll("[data-d]").forEach(b=>b.onclick=()=>{days=b.dataset.d;document.querySelectorAll("[data-d]").forEach(x=>x.classList.toggle("on",x===b));load()});
document.getElementById("q").oninput=()=>{clearTimeout(window._t);window._t=setTimeout(load,250)};
document.getElementById("caller").onchange=load;
load();setInterval(load,30000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    db_path = DB

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype):
        payload = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if parsed.path == "/api/calls":
            qs = urllib.parse.parse_qs(parsed.query)
            raw = (qs.get("days") or ["7"])[0]
            days = None if raw == "all" else float(raw)
            try:
                data = query(self.db_path, days, (qs.get("caller") or [""])[0] or None,
                             (qs.get("q") or [""])[0] or None)
            except sqlite3.Error as exc:
                return self._send(500, json.dumps({"error": str(exc)}), "application/json")
            return self._send(200, json.dumps(data), "application/json")
        self._send(404, "not found", "text/plain")


def main():
    ap = argparse.ArgumentParser(description="Panel web local de calls.")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--log")
    args = ap.parse_args()
    if args.log:
        fh = open(args.log, "a", encoding="utf-8", buffering=1)
        sys.stdout = fh
        sys.stderr = fh
    Handler.db_path = args.db
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print("panel en http://%s:%s" % (args.host, args.port))
    srv.serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
