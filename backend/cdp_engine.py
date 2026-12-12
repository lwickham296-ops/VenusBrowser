import json, subprocess, time
from typing import Any, Dict, List, Optional
from fastapi import HTTPException
from pydantic import BaseModel

class SyncBroadcastIn(BaseModel):
    profile_ids: List[str]
    action: str = "navigate"
    url: Optional[str] = ""
    text: Optional[str] = ""
    press_enter: bool = False
    x: int = 400
    y: int = 300
    delta_y: int = 400

class RpaRunIn(BaseModel):
    profile_id: str
    steps: List[Dict[str, Any]]

INNER_CDP_SCRIPT = '''import json, os, socket, struct, sys, time, urllib.request
payload = json.loads(sys.argv[1])
targets = json.loads(urllib.request.urlopen("http:" + chr(47)*2 + "127.0.0.1:9222/json", timeout=3).read().decode())
page = next((t for t in targets if t.get("type") == "page"), None)
if not page:
    print("NO_PAGE_TARGET")
    sys.exit(0)
ws_url = page["webSocketDebuggerUrl"]
host_port, path = ws_url.replace("ws:" + chr(47)*2, "").split("/", 1)
host, port = host_port.split(":")
s = socket.create_connection((host, int(port)), timeout=4)
key = "dGhlIHNhbXBsZSBub25jZQ=="
req = "\\r\\n".join([f"GET /{path} HTTP/1.1", f"Host: {host}:{port}", "Upgrade: websocket", "Connection: Upgrade", f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13", "", ""])
s.sendall(req.encode())
resp = b""
while bytes([13, 10, 13, 10]) not in resp:
    resp += s.recv(1024)

def send_cdp(mid, method, params=None):
    msg = json.dumps({"id": mid, "method": method, "params": params or {}}).encode()
    mask = os.urandom(4)
    ln = len(msg)
    hdr = bytearray([0x81])
    if ln < 126:
        hdr.append(0x80 | ln)
    elif ln < 65536:
        hdr.append(0x80 | 126)
        hdr.extend(struct.pack("!H", ln))
    else:
        hdr.append(0x80 | 127)
        hdr.extend(struct.pack("!Q", ln))
    hdr.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(msg))
    s.sendall(bytes(hdr) + masked)
    time.sleep(0.12)

mid = 1
for cmd in payload:
    act = cmd.get("action")
    if act == "navigate":
        send_cdp(mid, "Page.navigate", {"url": cmd.get("url", "https://example.com")})
    elif act == "reload":
        send_cdp(mid, "Page.reload", {"ignoreCache": True})
    elif act == "click":
        if cmd.get("selector"):
            jse = f"(()=>{{const el=document.querySelector({json.dumps(cmd['selector']) });if(el){{el.focus();el.click();return true}}return false}})()"
            send_cdp(mid, "Runtime.evaluate", {"expression": jse})
        else:
            x, y = int(cmd.get("x", 400)), int(cmd.get("y", 300))
            send_cdp(mid, "Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
            mid += 1
            send_cdp(mid, "Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
    elif act == "type":
        if cmd.get("selector"):
            jse = f"()=>{{const el=document.querySelector({json.dumps(cmd['selector'])});if(el){{el.focus();}}}})()"
            send_cdp(mid, "Runtime.evaluate", {"expression": jse})
            mid += 1
        send_cdp(mid, "Input.insertText", {"text": cmd.get("text", "")})
        if cmd.get("press_enter"):
            mid += 1
            send_cdp(mid, "Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
            mid += 1
            send_cdp(mid, "Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
    elif act == "scroll":
        dy = int(cmd.get("delta_y", 400))
        send_cdp(mid, "Runtime.evaluate", {"expression": f"window.scrollBy({{top:{dy},behavior:'smooth'}})"})
    elif act == "eval":
        send_cdp(mid, "Runtime.evaluate", {"expression": cmd.get("expression", "document.title")})
    mid += 1
    d = float(cmd.get("delay", 0))
    if d > 0:
        time.sleep(min(d, 10.0))
s.close()
print("CDP_OK")
'''

def exec_cdp_in_container(client, container_name: str, commands: List[Dict[str, Any]]):
    c = client.containers.get(container_name)
    if c.status != "running":
        raise RuntimeError(f"Container {container_name} is not running")
    res = c.exec_run(["python3", "-c", INNER_CDP_SCRIPT, json.dumps(commands)])
    out = (res.output or b"").decode("utf-8", errors="ignore").strip()
    if res.exit_code != 0:
        raise RuntimeError(out or "CDP execution error")
    return out

def register_cdp_routes(app, load_store, save_store, log_operation, client):
    @app.post("/api/sync/broadcast")
    def cdp_sync_broadcast(item: SyncBroadcastIn):
        store = load_store()
        results = []
        cmd = {"action": item.action, "url": item.url, "text": item.text, "press_enter": item.press_enter, "x": item.x, "y": item.y, "delta_y": item.delta_y}
        for pid in item.profile_ids:
            prof = next((p for p in store["profiles"] if p["id"] == pid), None)
            if not prof:
                continue
            if item.action == "navigate" and item.url:
                prof["platform_url"] = item.url
            try:
                out = exec_cdp_in_container(client, prof["container_name"], [cmd])
                results.append({"id": pid, "name": prof["name"], "status": "synced", "detail": out})
            except Exception as e:
                results.append({"id": pid, "name": prof["name"], "status": "queued_or_stopped", "detail": str(e)})
        save_store(store)
        log_operation("cdp_sync", None, f"Broadcast {item.action} to {len(item.profile_ids)} profile(s)")
        return {"ok": True, "action": item.action, "results": results}

    @app.post("/api/profiles/{pid}/rpa/execute-cdp")
    def cdp_rpa_run(pid: str, item: RpaRunIn):
        store = load_store()
        prof = next((p for p in store["profiles"] if p["id"] == pid), None)
        if not prof:
            raise HTTPException(404, "Profile not found")
        normalized = []
        for s in item.steps:
            act = s.get("action") or s.get("type") or "navigate"
            normalized.append({"action": act, "url": s.get("url", ""), "selector": s.get("selector", ""), "text": s.get("text", ""), "press_enter": bool(s.get("press_enter", False)), "x": s.get("x", 400), "y": s.get("y", 300), "delta_y": s.get("delta_y", 400), "expression": s.get("expression", ""), "delay": s.get("delay", 0.3) })
        try:
            out = exec_cdp_in_container(client, prof["container_name"], normalized)
            log_operation("cdp_rpa", pid, f"Executed {len(normalized)} live CDP RPA step(s)")
            return {"ok": True, "steps_executed": len(normalized), "output": out}
        except Exception as e:
            raise HTTPException(400, f"RPA execution failed: { e }")
