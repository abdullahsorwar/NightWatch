"""Minimal console page. A frontend is not judged (Problem Statement §2), so this
is one constant HTML string: no templates, no static files, no JS framework."""

INDEX_HTML = b"""<!doctype html><html><head><meta charset="utf-8"><title>Night Watch</title>
<style>body{font:14px monospace;margin:2em;max-width:900px}textarea,pre{width:100%;box-sizing:border-box}
textarea{height:16em}pre{background:#f4f4f4;padding:1em;min-height:4em;white-space:pre-wrap}</style></head>
<body><h2>Night Watch &mdash; rule engine console</h2>
<p>Health: <b id="h">checking&hellip;</b></p>
<p>POST one event to <code>/decide</code>:</p>
<textarea id="ev">{"session_id":"S-1","seq":1,"type":"SESSION_END","ts":"2026-12-10T22:30:00+06:00","received_at":"2026-12-10T22:30:00+06:00"}</textarea>
<p><button onclick="go()">Send</button></p><pre id="out"></pre>
<script>
fetch('/health').then(r=>r.json()).then(j=>h.textContent=j.status).catch(()=>h.textContent='down');
async function go(){const r=await fetch('/decide',{method:'POST',headers:{'Content-Type':'application/json'},body:ev.value});
out.textContent=r.status+'\\n'+JSON.stringify(await r.json(),null,2);}
</script></body></html>"""
