"""Read-only loopback web console for Chengxu."""
import json
import os
import subprocess
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

BASE = Path(__file__).resolve().parent
LOGS = BASE / "logs"
PORT = 8090
HOST = "127.0.0.1"
HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>承序 · 本机控制台</title>
<style>
:root{color-scheme:dark;--bg:#0b1020;--panel:#121c30;--line:#293a56;--text:#e8efff;--muted:#9aabc7;--green:#5ed6a0;--amber:#f5c56b;--red:#ff7d86}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(900px 500px at 10% -10%,#1b3158,transparent 60%),var(--bg);color:var(--text);font:15px/1.6 "Segoe UI","Microsoft YaHei",sans-serif}
main{max-width:1100px;margin:auto;padding:28px 18px 60px}.top{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}
h1{margin:0;font-size:28px}.sub{color:var(--muted);font-size:12px;letter-spacing:.12em}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px;margin:22px 0}
.card{background:linear-gradient(145deg,#17243b,#10192a);border:1px solid var(--line);border-radius:16px;padding:18px}
.name{color:var(--muted);font-size:13px}.state{font-size:23px;font-weight:650;margin:7px 0}.ok{color:var(--green)}.bad{color:var(--red)}.warn{color:var(--amber)}
small{color:var(--muted)}h2{font-size:17px;margin:0 0 12px}
.logs{background:#080e19;border:1px solid var(--line);border-radius:14px;padding:14px;white-space:pre-wrap;overflow-wrap:anywhere;min-height:160px;color:#cbd9f2;font:12px/1.6 Consolas,monospace}
button{background:#243c62;color:#fff;border:1px solid #3a5884;padding:9px 14px;border-radius:9px;cursor:pointer}
.note{color:var(--muted);font-size:12px;margin-top:20px}
</style></head><body><main>
<div class="top"><div><div class="sub">CHENGXU DESKTOP AGENT</div><h1>承序 · 本机控制台</h1><small>只读监控 · Loopback only · 127.0.0.1:8090</small></div><button onclick="refresh()">立即刷新</button></div>
<div class="grid">
<section class="card"><div class="name">MCP Relay</div><div id="relay" class="state">检查中</div><small>127.0.0.1:8765</small></section>
<section class="card"><div class="name">Windows Agent A</div><div id="agent" class="state">检查中</div><small id="agentDetail">device-a</small></section>
<section class="card"><div class="name">Secure Tunnel</div><div id="tunnel" class="state">检查中</div><small>127.0.0.1:8088</small></section>
<section class="card"><div class="name">最后刷新</div><div id="updated" class="state">--</div><small>自动每 5 秒刷新</small></section>
</div>
<section class="card"><h2>运行日志</h2><div id="logs" class="logs">正在读取日志…</div></section>
<div class="note">此页面当前仅提供只读状态与日志。不会执行命令、修改文件、启停服务或改变授权。授权与高权限操作仍由 Agent 本机审批机制管理。</div>
</main><script>
async function refresh(){try{const r=await fetch('/api/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);const d=await r.json();for(const k of ['relay','agent','tunnel']){const e=document.getElementById(k);e.textContent=d[k].state;e.className='state '+(d[k].ok?'ok':'bad')}document.getElementById('agentDetail').textContent=d.agent.detail||'device-a';document.getElementById('logs').textContent=d.logs||'暂无日志';document.getElementById('updated').textContent=new Date().toLocaleTimeString()}catch(e){document.getElementById('logs').textContent='读取状态失败：'+e}}
refresh();setInterval(refresh,5000);
</script></body></html>"""


def probe(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Chengxu-Local-Console"})
        with urllib.request.urlopen(req, timeout=1.5) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False


def agent_process():
    command = (
        "$p=Get-CimInstance Win32_Process | Where-Object { "
        "$_.Name -eq 'pythonw.exe' -and $_.CommandLine -match 'agent.py.*--device device-a' "
        "} | Select-Object -First 1; "
        "if($p){ '{0}|{1}' -f $p.ProcessId,$p.CreationDate }"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, text=True, timeout=3, shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        value = result.stdout.strip()
        return value if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def tail_logs():
    candidates = [LOGS / "manager.log", LOGS / "agent-a.log", LOGS / "relay.stderr.log"]
    rows = []
    for path in candidates:
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-12:]
            rows.extend("[" + path.name + "] " + line for line in lines)
        except OSError:
            continue
    return "\n".join(rows[-36:])[-12000:]


class Handler(BaseHTTPRequestHandler):
    server_version = "ChengxuConsole/0.1"

    def send_bytes(self, code, body, content_type):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        route = urlparse(self.path).path
        if route == "/":
            return self.send_bytes(200, HTML, "text/html")
        if route == "/api/status":
            relay = probe("http://127.0.0.1:8765/healthz")
            tunnel = probe("http://127.0.0.1:8088/healthz")
            agent = agent_process()
            payload = {
                "relay": {"ok": relay, "state": "ONLINE" if relay else "OFFLINE"},
                "tunnel": {"ok": tunnel, "state": "ONLINE" if tunnel else "OFFLINE"},
                "agent": {
                    "ok": bool(agent),
                    "state": "ONLINE" if agent else "OFFLINE",
                    "detail": ("PID " + agent.split("|", 1)[0]) if agent else "device-a",
                },
                "logs": tail_logs(),
                "timestamp": datetime.now().isoformat(timespec="seconds"),
            }
            return self.send_bytes(200, json.dumps(payload, ensure_ascii=False), "application/json")
        return self.send_bytes(404, '{"error":"not found"}', "application/json")

    def do_POST(self):
        return self.send_bytes(405, '{"error":"read-only console"}', "application/json")

    def log_message(self, fmt, *args):
        return


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    print("Chengxu read-only console: http://127.0.0.1:8090/", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
