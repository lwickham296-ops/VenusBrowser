import hashlib, json, os, shutil, urllib.request, subprocess
from pathlib import Path
from typing import Optional
from fastapi import HTTPException, UploadFile, File
from pydantic import BaseModel

DEVICE_PRESETS = {
    "desktop": {"resolution": "1440x900", "ua": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36", "mobile": False},
    "android": {"resolution": "412x915", "ua": "Mozilla/5.0 (Linux; Android 15; Pixel 9 Pro) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36", "mobile": True},
    "mobile": {"resolution": "393x852", "ua": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1", "mobile": True},
    "ipad": {"resolution": "1024x1366", "ua": "Mozilla/5.0 (iPad; CPU OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1", "mobile": True},
}

SAFARI_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15"

class PasscodeIn(BaseModel):
    passcode: str
    current_passcode: Optional[str] = ""

class ProfileUpdate(BaseModel):
    name: Optional[str] = None
    engine: Optional[str] = None
    group: Optional[str] = None
    proxy_url: Optional[str] = None
    startup_url: Optional[str] = None
    device_type: Optional[str] = None
    user_agent: Optional[str] = None
    timezone: Optional[str] = None
    language: Optional[str] = None
    resolution: Optional[str] = None
    webrtc_mode: Optional[str] = None
    canvas_noise: Optional[bool] = None
    webgl_noise: Optional[bool] = None
    audio_noise: Optional[bool] = None
    cpu_cores: Optional[int] = None
    device_memory: Optional[int] = None
    dnt: Optional[bool] = None
    camera_mic: Optional[bool] = None
    deep_live_cam: Optional[bool] = None
    android_phone: Optional[bool] = None
    persist_session: Optional[bool] = None
    notes: Optional[str] = None

class ProxyCheckIn(BaseModel):
    proxy_url: str

class ClipboardIn(BaseModel):
    text: str

class CookiesIn(BaseModel):
    cookies: str

def _hash(pw: str) -> str:
    return hashlib.sha256(pw.strip().encode("utf-8")).hexdigest()

def register_routes(app, load_store, save_store, log_operation, client, EXTENSIONS_DIR):
    @app.get("/api/auth/status")
    def auth_status():
        return {"has_passcode": bool(load_store().get("settings", {}).get("passcode_hash"))}

    @app.post("/api/auth/set")
    def auth_set(item: PasscodeIn):
        store = load_store()
        saved = store.get("settings", {}).get("passcode_hash")
        if saved and _hash(item.current_passcode or "") != saved:
            raise HTTPException(401, "Current passcode is incorrect")
        if not item.passcode.strip():
            store["settings"].pop("passcode_hash", None)
            save_store(store)
            log_operation("auth_clear", None, "Dashboard passcode disabled")
            return {"ok": True, "has_passcode": False}
        store["settings"]["passcode_hash"] = _hash(item.passcode)
        save_store(store)
        log_operation("auth_set", None, "Dashboard passcode updated")
        return {"ok": True, "has_passcode": True}

    @app.post("/api/auth/verify")
    def auth_verify(item: PasscodeIn):
        saved = load_store().get("settings", {}).get("passcode_hash")
        if not saved:
            raise HTTPException(400, "No passcode configured yet")
        if not item.passcode.strip() or _hash(item.passcode) != saved:
            raise HTTPException(401, "Incorrect password/passcode")
        return {"ok": True}

    @app.put("/api/profiles/{pid}")
    def update_profile(pid: str, item: ProfileUpdate):
        store = load_store()
        prof = next((p for p in store["profiles"] if p["id"] == pid), None)
        if not prof:
            raise HTTPException(404, "Profile not found")
        data = item.model_dump(exclude_none=True)
        if "device_type" in data and data["device_type"] in DEVICE_PRESETS:
            preset = DEVICE_PRESETS[data["device_type"]]
            data.setdefault("resolution", preset["resolution"])
            data.setdefault("user_agent", preset["ua"])
        prof.update(data)
        if prof.get("group") and prof["group"] not in store["groups"]:
            store["groups"].append(prof["group"])
        save_store(store)
        log_operation("update", pid, f"Updated profile {prof['name']}")
        return prof

    @app.post("/api/proxies/check")
    def check_proxy_live(item: ProxyCheckIn):
        px = item.proxy_url.strip()
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": px, "https": px})) if px else urllib.request.build_opener()
            with opener.open("http:" + chr(47)*2 + "ip-api.com" + chr(47) + "json" + chr(47), timeout=6) as resp:
                info = json.loads(resp.read().decode("utf-8"))
            return {"ok": True, "ip": info.get("query", "Unknown"), "country": info.get("country", ""), "city": info.get("city", ""), "timezone": info.get("timezone", "America/Chicago"), "isp": info.get("isp", "")}
        except Exception as e:
            raise HTTPException(400, f"Proxy check failed: {e}")

    @app.post("/api/extensions/upload")
    async def upload_extension(file: UploadFile = File(...)):
        dest = EXTENSIONS_DIR / file.filename
        dest.write_bytes(await file.read())
        if file.filename.endswith(".zip"):
            shutil.unpack_archive(str(dest), str(EXTENSIONS_DIR / file.filename[:-4]))
        log_operation("ext_upload", None, f"Uploaded extension {file.filename}")
        return {"ok": True, "filename": file.filename}

    @app.get("/api/profiles/{pid}/cookies")
    def get_cookies(pid: str):
        prof = next((p for p in load_store()["profiles"] if p["id"] == pid), None)
        if not prof:
            raise HTTPException(404, "Profile not found")
        cfile = Path(prof["path"]) / "exported_cookies.json"
        return {"cookies": cfile.read_text(encoding="utf-8") if cfile.exists() else "[]"}

    @app.post("/api/profiles/{pid}/cookies")
    def save_cookies(pid: str, item: CookiesIn):
        prof = next((p for p in load_store()["profiles"] if p["id"] == pid), None)
        if not prof:
            raise HTTPException(404, "Profile not found")
        try:
            parsed = json.loads(item.cookies)
        except Exception:
            raise HTTPException(400, "Cookies must be valid JSON array")
        (Path(prof["path"]) / "exported_cookies.json").write_text(json.dumps(parsed, indent=2), encoding="utf-8")
        log_operation("cookies_import", pid, f"Imported {len(parsed)} cookies")
        return {"ok": True, "count": len(parsed)}

    @app.post("/api/profiles/{pid}/clipboard")
    def push_clipboard(pid: str, item: ClipboardIn):
        prof = next((p for p in load_store()["profiles"] if p["id"] == pid), None)
        if not prof:
            raise HTTPException(404, "Profile not found")
        text = item.text or subprocess.check_output(["pbpaste"], text=True)
        try:
            c = client.containers.get(prof["container_name"])
            if c.status != "running":
                raise HTTPException(400, "Container must be running")
            safe = text.replace("'", "'\''")
            c.exec_run(["sh", "-c", f"printf %s '{safe}' | DISPLAY=:1 xclip -selection clipboard 2>/dev/null || printf %s '{safe}' > /config/clipboard.txt"])
            log_operation("clipboard_sync", pid, f"Pushed {len(text)} chars to container clipboard")
            return {"ok": True, "length": len(text)}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(500, str(e))

    @app.post("/api/proxies/proxifly")
    def fetch_proxifly(body: dict = {}):
        proto = body.get("protocol", "socks5").lower()
        country = body.get("country", "").upper().strip()
        limit = int(body.get("limit", 15))
        if country and len(country) == 2:
            url = ("https://cdn." + "jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies") + f"/countries/{country}/data.txt"
        elif proto in ("http", "https", "socks4", "socks5"):
            url = ("https://cdn." + "jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies") + f"/protocols/{proto}/data.txt"
        else:
            url = ("https://cdn." + "jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies") + "/all/data.txt"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ContainerBrowser/1.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                lines = [ln.strip() for ln in resp.read().decode("utf-8").splitlines() if ln.strip()]
            sample = lines[:limit]
            if body.get("save_to_pool"):
                store = load_store()
                existing = {p["url"] for p in store["proxies"]}
                added = 0
                for px in sample:
                    if px not in existing:
                        store["proxies"].append({"id": os.urandom(3).hex(), "label": f"Proxifly {country or proto.upper()}", "url": px, "region": country or proto.upper()})
                        added += 1
                save_store(store)
                log_operation("proxifly_import", None, f"Imported {added} {proto} proxies from Proxifly")
            return {"ok": True, "proxies": sample, "total_available": len(lines)}
        except Exception as e:
            raise HTTPException(400, f"Proxifly fetch failed: {e}")

    @app.post("/api/profiles/{pid}/clear-cache")
    def clear_profile_cache(pid: str):
        prof = next((p for p in load_store()["profiles"] if p["id"] == pid), None)
        if not prof:
            raise HTTPException(404, "Profile not found")
        shutil.rmtree(Path(prof["path"]) / "Default" / "Cache", ignore_errors=True)
        log_operation("clear_cache", pid, f"Cleared cache for {prof['name']}")
        return {"ok": True}
