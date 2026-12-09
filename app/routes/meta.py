"""Root documentation page (``/``) and the self-test endpoint (``/api/selftest``)."""
import html
import json

from flask import Blueprint, Response, current_app, jsonify, request

from ..apidocs import ERRORS, GROUPS
from ..selftest import runner
from .auth import check_admin_pin

bp = Blueprint("meta", __name__)

_CSS = """
:root{--brand:#2dd4bf;--ink:#e2e8f0;--muted:#94a3b8;--line:#263449;--bg:#0b1220;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;font:15px/1.55 system-ui,Segoe UI,sans-serif;color:var(--ink);background:var(--bg)}
.wrap{display:grid;grid-template-columns:230px 1fr;max-width:1180px;margin:0 auto;gap:2rem;padding:1.5rem}
nav.side{position:sticky;top:1rem;align-self:start;font-size:.9rem}nav.side a{display:block;padding:.2rem 0;color:var(--muted);text-decoration:none}nav.side a:hover{color:var(--brand)}
h1{margin:.2rem 0}h2{margin-top:2.2rem;border-bottom:2px solid var(--line);padding-bottom:.3rem}
code,pre{font-family:ui-monospace,Consolas,monospace;font-size:.85em}code{background:#1e293b;padding:.05rem .3rem;border-radius:4px}
pre{background:#020617;border:1px solid var(--line);color:#e2e8f0;padding:.8rem 1rem;border-radius:8px;overflow:auto;margin:.5rem 0}
.ep{background:#111a2c;border:1px solid var(--line);border-radius:10px;margin:.8rem 0;padding:.2rem 1rem .8rem}
.ep summary{cursor:pointer;padding:.7rem 0;display:flex;gap:.7rem;align-items:center;flex-wrap:wrap;list-style:none}
.ep summary::-webkit-details-marker{display:none}.path{font-family:ui-monospace,Consolas,monospace;font-weight:600}
.m{font-weight:700;font-size:.75rem;padding:.2rem .5rem;border-radius:6px;color:#fff;min-width:3.6rem;text-align:center}
.GET{background:#2563eb}.POST{background:#16a34a}.PUT{background:#d97706}.PATCH{background:#7c3aed}.DELETE{background:#dc2626}.WS{background:#0891b2}
.tag{font-size:.72rem;padding:.1rem .5rem;border-radius:99px;background:#1e293b;color:#cbd5e1}.tag.admin{background:#422006;color:#fcd34d}.tag.buyer{background:#172554;color:#93c5fd}
table{border-collapse:collapse;width:100%;font-size:.88rem}td,th{border-top:1px solid var(--line);padding:.3rem .5rem;text-align:left;vertical-align:top}th{color:var(--muted);font-weight:600}
.muted{color:var(--muted)}.err{color:#f87171}
#status{border-radius:12px;padding:1rem 1.2rem;margin:1rem 0;border:1px solid var(--line);background:#111a2c}
#status.active{background:#052e24;border-color:#0f766e}#status.degraded{background:#3b0d0d;border-color:#b91c1c}
.dot{display:inline-block;width:.8rem;height:.8rem;border-radius:50%;background:#94a3b8;margin-right:.5rem}.active .dot{background:#16a34a;box-shadow:0 0 0 4px #14532d}.degraded .dot{background:#dc2626}
button{font:inherit;padding:.4rem .9rem;border-radius:8px;border:1px solid var(--brand);background:var(--brand);color:#042f2e;font-weight:600;cursor:pointer}button:disabled{opacity:.5}
#checks li{list-style:none;padding:.15rem 0}#checks{padding:0;margin:.6rem 0 0;columns:2}.pass::before{content:"✓ ";color:#16a34a;font-weight:700}.fail::before{content:"✕ ";color:#dc2626;font-weight:700}
@media(max-width:800px){.wrap{grid-template-columns:1fr}nav.side{display:none}#checks{columns:1}}
"""

_JS = """
const $ = (id) => document.getElementById(id);
function render(r) {
  const box = $('status');
  if (r.status === 'running') { box.className = ''; $('headline').textContent = 'Running API tests…'; return; }
  box.className = r.status;
  $('headline').textContent = r.status === 'active'
    ? `API active — all ${r.total} tests passed` : `API degraded — ${r.failed} of ${r.total} tests failed`;
  $('meta').textContent = `Last run ${new Date(r.ran_at).toLocaleString()} · ${r.duration_ms} ms${r.cached ? ' (cached)' : ''}`;
  $('checks').innerHTML = r.checks.map((c) => `<li class="${c.ok ? 'pass' : 'fail'}"><b>${c.group}:</b> ${c.name}` +
    ` <span class="muted">${c.ms} ms</span>${c.ok ? '' : `<br><span class="err">${c.error.replace(/</g, '&lt;')}</span>`}</li>`).join('');
}
async function run(method) {
  const headers = {};
  if (method === 'POST') {
    const pin = prompt('Enter the admin PIN to re-run the tests');
    if (!pin) return;
    headers['X-Admin-Pin'] = pin;
  }
  $('run').disabled = true; $('headline').textContent = 'Running API tests…'; $('status').className = '';
  try { render(await (await fetch('/api/selftest', { method, headers })).json()); }
  catch { $('status').className = 'degraded'; $('headline').textContent = 'Could not reach the API'; }
  $('run').disabled = false;
}
$('run').onclick = () => run('POST');
run('GET');
"""


def _e(text) -> str:
    return html.escape(str(text))


def _endpoint(ep: dict, base: str) -> str:
    auth = ep["auth"]
    label = {"public": "public", "any": "login required", "buyer": "buyer only", "admin": "admin only"}[auth]
    out = [f'<details class="ep" id="{_e(ep["m"])}-{_e(ep["p"])}"><summary><span class="m {ep["m"]}">{ep["m"]}</span>'
           f'<span class="path">{_e(ep["p"])}</span><span class="tag {auth}">{label}</span></summary>',
           f'<p>{ep["s"]}</p>']  # summaries are trusted, hand-written HTML
    if ep.get("fields"):
        rows = "".join(f"<tr><td><code>{_e(n)}</code></td><td>{_e(t)}</td><td class='muted'>{_e(note)}</td></tr>" for n, t, note in ep["fields"])
        title = "Query parameters" if ep["m"] == "GET" else "Body (JSON)"
        out.append(f"<table><tr><th>{title}</th><th>Type</th><th>Notes</th></tr>{rows}</table>")
    if ep["m"] == "WS":
        out.append(f"<pre>{_e(ep['ok'])}</pre>")
        out.append("</details>")
        return "".join(out)
    url = base + ep["p"].replace("<", "{").replace(">", "}")
    cmd = [f"curl -X {ep['m']} '{url}'"] if ep["m"] != "GET" else [f"curl '{url}'"]
    if auth != "public":
        cmd.append("-H 'Authorization: Bearer $TOKEN'")
    if ep.get("ex"):
        cmd.append("-H 'Content-Type: application/json'")
        cmd.append("-d '" + json.dumps(ep["ex"]) + "'")
    out.append("<pre>" + _e(" \\\n  ".join(cmd)) + "</pre>")
    out.append(f"<div><b>Success:</b> <code>{_e(ep['ok'])}</code></div>")
    if ep.get("err"):
        out.append(f"<div class='muted'><b>Errors:</b> {_e(ep['err'])}</div>")
    out.append("</details>")
    return "".join(out)


def render_page(base: str) -> str:
    nav = "".join(f'<a href="#g{i}">{_e(name)}</a>' for i, (name, _, _) in enumerate(GROUPS))
    body = []
    for i, (name, blurb, eps) in enumerate(GROUPS):
        body.append(f'<h2 id="g{i}">{_e(name)}</h2><p class="muted">{blurb}</p>')
        body.extend(_endpoint(ep, base) for ep in eps)
    errors = "".join(f"<tr><td><code>{c}</code></td><td>{_e(t)}</td></tr>" for c, t in ERRORS)
    store = _e(current_app.config["STORE_NAME"])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{store} API</title><style>{_CSS}</style></head><body><div class="wrap">
<nav class="side"><strong>{store} API</strong><a href="#status">Status</a><a href="#start">Getting started</a>{nav}</nav>
<main>
<h1>{store} API</h1><p class="muted">Everything the shop's website uses, documented. Base URL: <code>{_e(base)}</code></p>
<div id="status"><span class="dot"></span><strong id="headline">Running API tests…</strong>
 <div class="muted" id="meta"></div><ul id="checks"></ul><p><button id="run">Run tests again</button></p></div>
<h2 id="start">Getting started</h2>
<ol><li>All bodies and responses are JSON; ids are 24-character hex strings; times are ISO-8601 UTC.</li>
<li>Create an account (<code>POST /api/auth/register</code>) or log in (<code>POST /api/auth/login</code>) and keep the returned <code>token</code>.</li>
<li>Send it on protected calls: <code>Authorization: Bearer &lt;token&gt;</code> (valid 7 days). Browsers use an httpOnly cookie instead.</li>
<li>Errors always look like <code>{{"error": "message"}}</code>. Click an endpoint below to expand it.</li></ol>
<pre>TOKEN=$(curl -s -X POST '{_e(base)}/api/auth/login' -H 'Content-Type: application/json' \\
  -d '{{"identifier":"ada@example.com","password":"Secret#123"}}' | python -c "import sys,json;print(json.load(sys.stdin)['token'])")
curl '{_e(base)}/api/auth/me' -H "Authorization: Bearer $TOKEN"</pre>
<table><tr><th>Status</th><th>Meaning</th></tr>{errors}</table>
{''.join(body)}
<p class="muted" style="margin-top:3rem">"API active" means every test above passed just now against a throw-away database on the live MongoDB server. Your store data is never touched.</p>
</main></div><script>{_JS}</script></body></html>"""


@bp.get("/")
def docs():
    """The API reference page."""
    base = request.host_url.rstrip("/")
    return Response(render_page(base), mimetype="text/html")


@bp.get("/api/selftest")
def selftest_get():
    """Latest self-test report (runs the suite if none is recent)."""
    return jsonify(runner.get(current_app._get_current_object()))


@bp.post("/api/selftest")
def selftest_run():
    """Re-run the self-test suite (needs the admin PIN; at most once per 30 s)."""
    check_admin_pin(request.headers.get("X-Admin-Pin"))
    return jsonify(runner.get(current_app._get_current_object(), force=True))
