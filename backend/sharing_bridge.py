import json, os, re, shutil, subprocess, time
from datetime import datetime
from pathlib import Path
from fastapi import HTTPException
from pydantic import BaseModel

class VenusImportIn(BaseModel):
    bundle: dict

def _get_tunnel_url(log_path: Path) -> str:
    if not log_path.exists():
        return ""
    m = re.findall(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", log_path.read_text(errors="ignore"))
    return m[-1] if m else ""

def register_sharing_routes(app, load_store, save_store, log_operation, BASE_DIR, PROFILES_DIR, _next_port):
    log_path = Path(BASE_DIR) / "cloudflared.log"

    @app.get("/api/tunnel/status")
    def tunnel_status():
        running = subprocess.run(["pgrep", "-f", "cloudflared tunnel"], capture_output=True).returncode == 0
        url = _get_tunnel_url(log_path) if running else ""
        return {"running": running, "url": url}

    @app.post("/api/tunnel/start")
    def tunnel_start():
        running = subprocess.run(["pgrep", "-f", "cloudflared tunnel"], capture_output=True).returncode == 0
        if not running:
            cf = shutil.which("cloudflared") or "/opt/homebrew/bin/cloudflared"
            if not os.path.exists(cf):
                raise HTTPException(400, "cloudflared not installed on host")
            log_path.write_text("")
            target = "http:" + chr(47)*2 + "127.0.0.1:8090"
            f = open(log_path, "a")
            subprocess.Popen([cf, "tunnel", "--url", target], stdin=subprocess.DEVNULL, stdout=f, stderr=f, start_new_session=True)
            for _ in range(20):
                time.sleep(0.35)
                url = _get_tunnel_url(log_path)
                if url:
                    break
        else:
            url = _get_tunnel_url(log_path)
        log_operation("tunnel_start", None, f"Cloudflare tunnel active: {url}")
        return {"ok": True, "running": True, "url": url}

    @app.post("/api/tunnel/stop")
    def tunnel_stop():
        subprocess.run(["pkill", "-f", "cloudflared tunnel"])
        log_operation("tunnel_stop", None, "Stopped Cloudflare tunnel")
        return {"ok": True, "running": False, "url": ""}

    @app.get("/api/profiles/{pid}/export-venus")
    def export_venus(pid: str):
        store = load_store()
        prof = next((p for p in store["profiles"] if p["id"] == pid), None)
        if not prof:
            raise HTTPException(404, "Profile not found")
        cookie_file = Path(prof["path"]) / "cookies.json"
        cookies = cookie_file.read_text(encoding="utf-8") if cookie_file.exists() else "[]"
        safe_prof = {k: v for k, v in prof.items() if k not in ("path", "port", "container_name", "status")}
        return {"venus_version": "1.0", "exported_at": datetime.now().isoformat(), "profile": safe_prof, "cookies": cookies}

    @app.post("/api/profiles/import-venus")
    def import_venus(item: VenusImportIn):
        b = item.bundle
        p = b.get("profile", b)
        store = load_store()
        new_id = "k" + os.urandom(3).hex()
        port = _next_port(store)
        pdir = Path(PROFILES_DIR) / new_id
        pdir.mkdir(parents=True, exist_ok=True)
        cookies = b.get("cookies", "[]")
        if isinstance(cookies, list):
            cookies = json.dumps(cookies)
        (pdir / "cookies.json").write_text(str(cookies), encoding="utf-8")
        new_prof = {
            "id": new_id,
            "name": p.get("name", "Imported Profile"),
            "engine": p.get("engine", "chrome"),
            "device_type": p.get("device_type", "desktop"),
            "group": p.get("group", "Ungrouped"),
            "proxy_url": p.get("proxy_url", ""),
            "startup_url": p.get("startup_url", ""),
            "remember_session": bool(p.get("remember_session", True)),
            "user_agent": p.get("user_agent", ""),
            "timezone": p.get("timezone", "America/Chicago"),
            "language": p.get("language", "en-US"),
            "resolution": p.get("resolution", "1440x900"),
            "webrtc_mode": p.get("webrtc_mode", "disabled"),
            "canvas_noise": bool(p.get("canvas_noise", True)),
            "webgl_noise": bool(p.get("webgl_noise", True)),
            "audio_noise": bool(p.get("audio_noise", True)),
            "camera_mic": bool(p.get("camera_mic", False)),
            "deep_live_cam": bool(p.get("deep_live_cam", False)),
            "android_phone": bool(p.get("android_phone", False)),
            "port": port,
            "container_name": f"browser_{new_id}",
            "path": str(pdir),
            "status": "stopped",
            "trashed": False,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        store["profiles"].append(new_prof)
        save_store(store)
        log_operation("venus_import", new_id, f"Imported .venus profile {new_prof['name']}")
        return new_prof
