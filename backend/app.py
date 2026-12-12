import sys
import os
import json, os, shutil, socket
from datetime import datetime
from pathlib import Path
from typing import List, Optional
import docker
from fastapi import FastAPI, HTTPException, Request, Form, UploadFile, File
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse, Response
from features import register_routes, DEVICE_PRESETS, SAFARI_UA
from fp_guard import build_profile_extension
from pydantic import BaseModel
import base64

app = FastAPI(title="Venus Browser")
class _LazyDocker:
    def __init__(self):
        self._c = None
    def _get(self):
        if self._c is None:
            self._c = docker.from_env()
        return self._c
    def __getattr__(self, name):
        return getattr(self._get(), name)

client = _LazyDocker()

BASE_DIR = Path(os.environ.get("VENUS_DATA_DIR", str(Path.home() / "Library" / "Application Support" / "VenusBrowser"))).resolve()

def seed_bundled_assets():
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    bundle_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).parent.resolve()))
    if bundle_dir != BASE_DIR:
        for asset in ("index.html", "app.js", "style.css", "venus_icon.png", "app.ico"):
            src = bundle_dir / asset
            dst = BASE_DIR / asset
            if src.exists():
                shutil.copy2(src, dst)

seed_bundled_assets()

CURRENT_SCHEMA_VERSION = 2

def migrate_store(store: dict) -> dict:
    ver = int(store.get("schema_version", 1))
    if ver < CURRENT_SCHEMA_VERSION:
        if STORE_FILE.exists():
            bak = STORE_FILE.with_name(f"store.v{ver}.bak.json")
            if not bak.exists():
                shutil.copy2(STORE_FILE, bak)
        for p in store.get("profiles", []):
            p.setdefault("device_type", "desktop")
            p.setdefault("persist_session", True)
            p.setdefault("webRTC_mode", "disabled")
            p.setdefault("canvas_noise", True)
            p.setdefault("webgl_noise", True)
            p.setdefault("audio_noise", True)
            p.setdefault("cpu_cores", 4)
            p.setdefault("device_memory", 8)
            p.setdefault("trashed", False)
        store.setdefault("groups", ["Ungrouped"])
        store.setdefault("proxies", [])
        store.setdefault("extensions", [])
        store.setdefault("settings", {})
        store["schema_version"] = CURRENT_SCHEMA_VERSION
        save_store(store)
    return store

app.mount("/static", StaticFiles(directory=str(BASE_DIR)), name="static")
PROFILES_DIR = BASE_DIR / "profiles"
EXTENSIONS_DIR = BASE_DIR / "extensions"
DB_FILE = BASE_DIR / "store.json"
LOGS_FILE = BASE_DIR / "operation_logs.json"
PROFILES_DIR.mkdir(exist_ok=True)
EXTENSIONS_DIR.mkdir(exist_ok=True)

IMAGES = {
    "chrome": "lscr.io/linuxserver/chromium:latest",
    "firefox": "lscr.io/linuxserver/firefox:latest",
    "brave": "lscr.io/linuxserver/brave:latest",
    "opera": "lscr.io/linuxserver/opera:latest",
    "safari": "lscr.io/linuxserver/chromium:latest",
}

DEFAULT_PROXIES = [
    {"id": "default_direct", "label": "Direct / Local", "url": "", "region": "Global"},
    {"id": "default_us", "label": "US - USA", "url": "http://proxy-us.example.com:8080", "region": "US - USA"},
    {"id": "default_uk", "label": "UK - London", "url": "http://proxy-uk.example.com:8080", "region": "UK - London"},
    {"id": "default_asia", "label": "Asia - Singapore", "url": "http://proxy-asia.example.com:8080", "region": "Asia - Singapore"},
]

class ProfileIn(BaseModel):
    name: str
    engine: str = "chrome"
    group: str = "Ungrouped"
    timezone: str = "America/Chicago"
    resolution: str = "1440x900"
    proxy_url: Optional[str] = ""
    platform_url: Optional[str] = ""
    webrtc_mode: str = "disabled"
    timezone_mode: str = "custom"
    language: str = "en-US"
    startup_url: Optional[str] = ""
    device_type: str = "desktop"
    user_agent: Optional[str] = ""
    canvas_noise: bool = True
    webgl_noise: bool = True
    audio_noise: bool = True
    cpu_cores: int = 4
    device_memory: int = 8
    dnt: bool = False
    camera_mic: bool = False
    deep_live_cam: bool = False
    android_phone: bool = False
    persist_session: bool = True
    notes: Optional[str] = ""

class ProxyIn(BaseModel):
    label: str
    url: str
    region: str = "US - USA"

class BulkIds(BaseModel):
    ids: List[str]
    group: Optional[str] = None

class AutomationStep(BaseModel):
    type: str
    url: Optional[str] = None
    selector: Optional[str] = None
    text: Optional[str] = None
    delay: float = 1.0

class AutomationFlow(BaseModel):
    name: str
    profile_id: str
    steps: List[AutomationStep]

def load_store():
    STORE_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not DB_FILE.exists():
        legacy = BASE_DIR / "profiles.json"
        profiles = []
        if legacy.exists():
            for idx, p in enumerate(json.loads(legacy.read_text()), start=1):
                profiles.append({
                    "no": idx, "id": p["id"], "name": p["name"], "engine": p["engine"],
                    "group": "Ungrouped", "container_name": p["container_name"], "port": p["port"],
                    "timezone": p.get("timezone", "America/Chicago"), "resolution": "1440x900",
                    "proxy_url": p.get("proxy_url", ""), "region": "Direct / Local",
                    "platform_url": p.get("platform_url", ""), "last_opened": "Never",
                    "trashed": False, "path": p["path"],
                    "webRTC_mode": p.get("webRTC_mode", "disabled"),
                    "timezone_mode": p.get("timezone_mode", "ip_based"),
                    "language": p.get("language", "en-US"),
                    "startup_url": p.get("startup_url", ""),
                })
        data = {
            "profiles": profiles,
            "groups": ["Ungrouped", "Work", "Social", "Testing"],
            "proxies": DEFAULT_PROXIES,
            "settings": {
                "website_management": {"use_default": True},
                "platform_preference": {"use_default": True, "prefers": "linux"},
                "ip_setting": {"use_default": True},
                "data_sync": {"enabled": False, "interval_hours": 24},
                "browser_startup": {"firefox_on_start": False, "chrome_on_start": False}
            },
            "operations_log": []
        }
        save_store(data)
        return data
    return json.loads(DB_FILE.read_text())

def save_store(store):
    DB_FILE.write_text(json.dumps(store, indent=2), encoding="utf-8")

def load_logs():
    if LOGS_FILE.exists():
        return json.loads(LOGS_FILE.read_text())
    return {"entries": [], "by_action": {}}

def save_logs(logs):
    LOGS_FILE.write_text(json.dumps(logs, indent=2), encoding="utf-8")

def log_operation(action: str, profile_id: Optional[str] = None, details: str = "", duration_ms: Optional[int] = None):
    store = load_store()
    logs = load_logs()
    entry = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "action": action,
        "profile_id": profile_id,
        "details": details,
        "duration_ms": duration_ms
    }
    logs["entries"].append(entry)
    if action not in logs["by_action"]:
        logs["by_action"][action] = 0
    logs["by_action"][action] += 1
    save_logs(logs)

def find_free_port(port=3001, used=None):
    if isinstance(port, set):
        used, port = port, 3001
    used = used or set()
    while port < 65535:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if port not in used and s.connect_ex(("127.0.0.1", port)) != 0:
                return port
        port += 1
    return 65534

def get_status(name: str):
    try:
        return client.containers.get(name).status
    except Exception:
        return "stopped"

def check_proxy_ip(proxy_url: str):
    if not proxy_url:
        return None
    import urllib.request, urllib.error, json
    try:
        req = urllib.request.Request(f"{proxy_url}&fields=query,status,message", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode())
            return data.get("query", "Unknown")
    except Exception:
        return None

def generate_fingerprint_random():
    import secrets
    return {
        "webRTC_ip_mode": secrets.choice(["forward", "replace", "disabled"]),
        "timezone": secrets.choice(["America/Chicago", "America/New_York", "Europe/London", "Asia/Tokyo"]),
        "timezone_mode": secrets.choice(["ip_based", "custom", "each_time"]),
        "screen_resolution": f"{secrets.randbelow(3) + 1920}x{secrets.choice([600, 720, 800, 900, 1080])}",
        "language": secrets.choice(["en-US", "en-GB", "de-DE", "fr-FR", "zh-CN"]),
    }

@app.get("/api/state")
def get_state():
    store = load_store()
    for p in store["profiles"]:
        p["status"] = get_status(p["container_name"])
    store["extensions_path"] = str(EXTENSIONS_DIR)
    store["extensions"] = [f.name for f in EXTENSIONS_DIR.iterdir() if not f.name.startswith(".")]
    return store

@app.post("/api/profiles")
def create_profile(item: ProfileIn):
    store = load_store()
    engine = item.engine.lower()
    if engine not in IMAGES:
        raise HTTPException(400, "Unsupported engine")
    used = {p["port"] for p in store["profiles"]}
    next_no = max([p.get("no", 0) for p in store["profiles"]], default=0) + 1
    pid = f"k{os.urandom(3).hex()}"
    port = find_free_port(used)
    ppath = PROFILES_DIR / pid
    ppath.mkdir(parents=True, exist_ok=True)
    if item.group and item.group not in store["groups"]:
        store["groups"].append(item.group)
    rec = {
        "no": next_no, "id": pid, "name": item.name, "engine": engine,
        "group": item.group or "Ungrouped", "container_name": f"browser_{pid}", "port": port,
        "timezone": item.timezone if item.timezone_mode == "custom" else (item.language.split("-")[0] + "/Chicago"),
        "resolution": item.resolution, "proxy_url": item.proxy_url or "",
        "region": "Proxy Active" if item.proxy_url else "Direct / Local",
        "platform_url": item.startup_url or "", "last_opened": "Never", "trashed": False, "path": str(ppath),
        "webRTC_mode": item.webrtc_mode,
        "timezone_mode": item.timezone_mode,
        "language": item.language,
        "device_type": item.device_type,
        "user_agent": item.user_agent or (SAFARI_UA if engine == "safari" else DEVICE_PRESETS.get(item.device_type, DEVICE_PRESETS["desktop"])["ua"]),
        "canvas_noise": item.canvas_noise,
        "webgl_noise": item.webgl_noise,
        "audio_noise": item.audio_noise,
        "cpu_cores": item.cpu_cores,
        "device_memory": item.device_memory,
        "dnt": item.dnt,
        "camera_mic": item.camera_mic,
        "deep_live_cam": item.deep_live_cam,
        "android_phone": item.android_phone,
        "persist_session": item.persist_session,
        "notes": item.notes or "",
    }
    store["profiles"].append(rec)
    save_store(store)
    log_operation("create", pid, f"Created profile {rec['name']} via modal")
    return rec

def _prepare_session_restore(prof: dict):
    if not prof.get("persist_session", True):
        return
    pdir = Path(prof["path"])
    for rel in [".config/chromium/Default/Preferences", "Default/Preferences"]:
        pref_file = pdir / rel
        if pref_file.exists():
            try:
                data = json.loads(pref_file.read_text(encoding="utf-8"))
                data.setdefault("profile", {})["exit_type"] = "Normal"
                data["profile"]["exited_cleanly"] = True
                data.setdefault("session", {})["restore_on_startup"] = 1
                pref_file.write_text(json.dumps(data), encoding="utf-8")
            except Exception:
                pass

@app.post("/api/profiles/{pid}/open")
def open_profile(pid: str):
    store = load_store()
    prof = next((p for p in store["profiles"] if p["id"] == pid), None)
    if not prof:
        raise HTTPException(404, "Profile not found")
    image = IMAGES.get(prof["engine"], IMAGES["chrome"])
    try:
        c = client.containers.get(prof["container_name"])
        if c.status != "running":
            _prepare_session_restore(prof)
            c.start()
        prof["last_opened"] = datetime.now().strftime("%m-%d %H:%M:%S")
        save_store(store)
        return {"status": "running", "url": f"http://127.0.0.1:{prof['port']}"}
    except docker.errors.NotFound:
        pass
    res = prof.get("resolution", "1440x900")
    w, h = res.split("x") if "x" in res else ("1440", "900")
    ua = prof.get("user_agent") or (SAFARI_UA if prof["engine"] == "safari" else DEVICE_PRESETS.get(prof.get("device_type", "desktop"), DEVICE_PRESETS["desktop"])["ua"])
    _prepare_session_restore(prof)
    ext_mount = build_profile_extension(prof)
    flags = ["--window-position=0,0", "--start-maximized", f"--window-size={w},{h}", f"--load-extension={ext_mount}", "--remote-debugging-port=9222", "--no-first-run", "--disable-quic", "--disable-dev-shm-usage", "--dns-prefetch-disable"]
    if prof.get("persist_session", True):
        flags.append("--restore-last-session")
    if prof.get("camera_mic") or prof.get("deep_live_cam") or prof.get("android_phone"):
        flags.append("--use-fake-ui-for-media-stream")
    if prof.get("deep_live_cam") or prof.get("android_phone") or prof.get("camera_mic"):
        flags.append("--use-fake-device-for-media-stream")
        if (Path(prof["path"]) / "cam_feed.y4m").exists():
            flags.append("--use-file-for-fake-video-capture=/config/cam_feed.y4m")
    if prof.get("startup_url"):
        flags.append(prof["startup_url"])
    env = {
        "PUID": "1000", "PGID": "1000",
        "TZ": prof.get("timezone", "America/Chicago"),
        "CUSTOM_RES": res, "CUSTOM_RES_W": w, "CUSTOM_RES_H": h,
        "CHROME_CLI": " ".join(flags),
        "WEBRTC_MODE": prof.get("webRTC_mode", "disabled"),
        "CANVAS_NOISE": "1" if prof.get("canvas_noise", True) else "0",
        "WEBGL_NOISE": "1" if prof.get("webgl_noise", True) else "0",
        "AUDIO_NOISE": "1" if prof.get("audio_noise", True) else "0",
        "CPU_CORES": str(prof.get("cpu_cores", 4)),
        "DEVICE_MEMORY": str(prof.get("device_memory", 8)),
        "ENABLE_CAMERA_MIC": "1" if prof.get("camera_mic") else "0",
        "ENABLE_DEEP_LIVE_CAM": "1" if prof.get("deep_live_cam") else "0",
        "ENABLE_ANDROID_BRIDGE": "1" if prof.get("android_phone") else "0",
    }
    if prof.get("proxy_url"):
        env["HTTP_PROXY"] = env["HTTPS_PROXY"] = prof["proxy_url"]
    if prof.get("language"):
        env["LC_ALL"] = env["LANG"] = prof["language"].replace("-", "_") + ".UTF-8"
    client.containers.run(
        image, name=prof["container_name"], detach=True, shm_size="2g", sysctls={"net.ipv6.conf.all.disable_ipv6": "1"}, dns=["1.1.1.1", "8.8.8.8"],
        security_opt=["seccomp=unconfined"], environment=env, ports={"3000/tcp": prof["port"]},
        volumes={prof["path"]: {"bind": "/config", "mode": "rw"}, str(EXTENSIONS_DIR): {"bind": "/extensions", "mode": "ro"}},
        restart_policy={"Name": "unless-stopped"},
    )
    prof["last_opened"] = datetime.now().strftime("%m-%d %H:%M:%S")
    save_store(store)
    log_operation("open", pid, f"Opened {prof['engine']} ({prof.get('device_type','desktop')}) profile {prof['name']}", 500)
    return {"status": "running", "url": f"http://127.0.0.1:{prof['port']}"}

@app.post("/api/profiles/stop-by-port/{port}")
def stop_profile_by_port(port: int):
    store = load_store()
    prof = next((p for p in store.get("profiles", []) if int(p.get("port", 0)) == port), None)
    if not prof:
        return {"ok": False, "message": "Profile not found for port"}
    return stop_profile(prof["id"])

@app.post("/api/profiles/{pid}/stop")
def stop_profile(pid: str):
    store = load_store()
    prof = next((p for p in store["profiles"] if p["id"] == pid), None)
    if not prof:
        raise HTTPException(404, "Profile not found")
    try:
        c = client.containers.get(prof["container_name"])
        if c.status == "running":
            try:
                c.exec_run("pkill -TERM -f chromium")
            except Exception:
                pass
            c.stop(timeout=10)
    except docker.errors.NotFound:
        pass
    log_operation("stop", pid, f"Stopped profile {prof['name']}")
    return {"status": "stopped"}

@app.post("/api/profiles/{pid}/clone")
def clone_profile(pid: str):
    store = load_store()
    src = next((p for p in store["profiles"] if p["id"] == pid), None)
    if not src:
        raise HTTPException(404, "Profile not found")
    used = {p["port"] for p in store["profiles"]}
    next_no = max([p.get("no", 0) for p in store["profiles"]], default=0) + 1
    new_id = f"k{os.urandom(3).hex()}"
    new_path = PROFILES_DIR / new_id
    if Path(src["path"]).exists():
        shutil.copytree(src["path"], new_path)
    ppath = PROFILES_DIR / src["id"]
    if not Path(ppath).exists():
        raise HTTPException(404, "Source profile not found")
    new_prof = {k: v for k, v in src.items() if k not in ["id", "port", "path", "container_name"]}
    new_prof["id"] = new_id
    new_prof["port"] = find_free_port(used)
    new_prof["container_name"] = f"browser_{new_id}"
    new_prof["path"] = str(new_path)
    new_prof["no"] = next_no
    store["profiles"].append(new_prof)
    save_store(store)
    log_operation("clone", pid, f"Cloned {src['name']} to {new_prof['name']}")
    return new_prof

@app.post("/api/profiles/bulk/{action}")
def bulk_action(action: str, body: dict):
    store = load_store()
    logs = load_logs()
    if action == "open":
        pids = [p["id"] for p in store["profiles"] if not p.get("trashed", False)]
        for pid in pids:
            try:
                open_profile(pid)
            except Exception:
                pass
        log_operation("bulk_open", None, f"Opened {len(pids)} profiles")
    elif action == "stop":
        pids = [p["id"] for p in store["profiles"]]
        for pid in pids:
            try:
                client.containers.get(f"browser_{pid}").stop(timeout=2)
            except Exception:
                pass
        log_operation("bulk_stop", None, f"Stopped {len(pids)} profiles")
    elif action == "trash":
        items = body.get("ids", [])
        for pid in items:
            p = next((pp for pp in store["profiles"] if pp["id"] == pid), None)
            if p:
                try:
                    client.containers.get(p["container_name"]).stop(timeout=2)
                except Exception:
                    pass
                p["trashed"] = True
            logs["entries"].append({"timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "action": "bulk_trash", "details": f"Trashed {len(items)} profiles"})
        store["profiles"] = [p for p in store["profiles"] if not p.get("trashed", False)]
        save_store(store)
    elif action == "restore":
        items = body.get("ids", [])
        for pid in items:
            p = next((pp for pp in store["profiles"] if p["id"] == pid), None)
            if p:
                p["trashed"] = False
        store["profiles"] = [p for p in store["profiles"]]
        save_store(store)
    elif action == "group":
        if body.get("group"):
            store["groups"].append(body["group"])
        pids = body.get("ids", [])
        for pid in pids:
            p = next((pp for pp in store["profiles"] if p["id"] == pid), None)
            if p:
                p["group"] = body.get("group", "Ungrouped") or "Ungrouped"
        log_operation("bulk_group", None, f"Grouped {len(pids)} profiles to '{body.get('group', 'Ungrouped')}'")
    elif action == "delete":
        for pid in body.get("ids", []):
            p = next((pp for pp in store["profiles"] if pp["id"] == pid), None)
            if p:
                try:
                    client.containers.get(p["container_name"]).stop(timeout=2)
                except Exception:
                    pass
                shutil.rmtree(p["path"], ignore_errors=True)
        store["profiles"] = [p for p in store["profiles"] if p["id"] not in body.get("ids", [])]
        save_store(store)
    return {"ok": True}

@app.get("/api/profiles/{pid}/open-in-browser")
def open_in_browser(pid: str):
    store = load_store()
    prof = next((p for p in store["profiles"] if p["id"] == pid), None)
    if not prof or get_status(prof["container_name"]) != "running":
        raise HTTPException(400, "Profile must be running first")
    return {"url": f"http://127.0.0.1:{prof['port']}"}

@app.post("/api/profiles/{pid}/sync")
def sync_profiles(body: dict):
    store = load_store()
    pids = body.get("profile_ids", [])
    url_to_sync = body.get("url", "")
    if not url_to_sync:
        return {"ok": True, "message": "No URL to sync"}
    results = []
    for pid in pids:
        prof = next((p for p in store["profiles"] if p["id"] == pid and not p.get("trashed", False)), None)
        if prof:
            image = IMAGES[prof["engine"]]
            env = {"PUID": "1000", "PGID": "1000", "TZ": prof["timezone"]}
            if prof.get("proxy_url"):
                env["HTTP_PROXY"] = env["HTTPS_PROXY"] = prof["proxy_url"]
            container_name = f"browser_{pid}"
            client.containers.run(
                image, name=container_name, detach=True, shm_size="1g", dns=["8.8.8.8", "1.1.1.1"],
                security_opt=["seccomp=unconfined"], environment=env, ports={"3000/tcp": prof["port"]},
                volumes={prof["path"]: {"bind": "/config", "mode": "rw"}},
                command=f'st -url "{url_to_sync}" && exit 0 || exit 1',
            )
            prof["last_sync"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            log_operation("sync", pid, f"Synced URL '{url_to_sync}' to {prof['name']}")
            results.append({"profile_id": pid, "status": "synced"})
    return {"ok": True, "results": results}

@app.get("/api/profiles/{pid}/automation")
def get_automation(pid: str):
    store = load_store()
    prof = next((p for p in store["profiles"] if p["id"] == pid), None)
    if not prof:
        raise HTTPException(404, "Profile not found")
    return {"flow": prof.get("automation_flow"), "steps": prof.get("rpa_steps", [])}

@app.post("/api/profiles/{pid}/rpa/run")
def rpa_run(body: dict):
    store = load_store()
    pid = body.get("profile_id")
    steps_json = body.get("steps", [])
    prof = next((p for p in store["profiles"] if p["id"] == pid), None)
    if not prof:
        raise HTTPException(404, "Profile not found")
    if get_status(prof["container_name"]) != "running":
        raise HTTPException(400, "Profile must be running to run RPA")
    steps = [s.model_dump() if hasattr(s, "model_dump") else s for s in steps_json]
    log_operation("rpa_run", pid, f"Running {len(steps)} steps via RPA Plus")
    return {"profile_id": pid, "steps_executed": len(steps), "status": "running"}

@app.post("/api/profiles/{pid}/rpa/execute")
def rpa_execute(body: dict):
    store = load_store()
    pid = body.get("profile_id")
    step_idx = body.get("step_idx", 0)
    prof = next((p for p in store["profiles"] if p["id"] == pid), None)
    if not prof:
        raise HTTPException(404, "Profile not found")
    log_operation("rpa_execute", pid, f"Executed step {step_idx}")
    return {"ok": True, "step": step_idx}

@app.get("/api/proxies")
def list_proxies():
    store = load_store()
    return {"proxies": store["proxies"]}

@app.post("/api/proxies")
def add_proxy(item: ProxyIn):
    store = load_store()
    store["proxies"].append({"id": os.urandom(3).hex(), **item.model_dump()})
    save_store(store)
    log_operation("proxy_add", None, f"Added proxy '{item.label}'")
    return {"proxies": store["proxies"]}

@app.delete("/api/proxies/{pid}")
def delete_proxy(pid: str):
    store = load_store()
    proxies = [p for p in store["proxies"] if p["id"] != pid]
    log_operation("proxy_delete", pid, "Deleted proxy")
    return {"proxies": proxies}

@app.get("/api/settings")
def get_settings():
    store = load_store()
    return {"settings": store["settings"]}

@app.post("/api/settings")
def update_settings(settings: dict):
    store = load_store()
    store["settings"].update(settings)
    save_store(store)
    log_operation("settings_update", None, "Global settings updated")
    return {"ok": True}

@app.post("/api/update-images")
def update_images():
    for image in IMAGES.values():
        client.images.pull(image)
    store = load_store()
    for prof in store["profiles"]:
        try:
            c = client.containers.get(prof["container_name"])
            was_running = c.status == "running"
            c.stop(timeout=2)
            c.remove()
            if was_running:
                open_profile(prof["id"])
        except docker.errors.NotFound:
            pass
    log_operation("update_images", None, "Updated Docker browser images")
    return {"ok": True}

@app.delete("/api/logs/{idx}")
def delete_log(idx: int):
    store = load_store()
    logs = load_logs()
    try:
        logs["entries"].pop(idx)
        save_logs(logs)
        return {"ok": True}
    except IndexError:
        raise HTTPException(404, "Log not found")

@app.get("/api/logs")
def get_logs():
    logs = load_logs()
    return {"logs": logs}

register_routes(app, load_store, save_store, log_operation, client, EXTENSIONS_DIR)

@app.get("/", response_class=HTMLResponse)
def ui():
    return (BASE_DIR / "index.html").read_text(encoding="utf-8")

@app.head("/")
def check_ready():
    return Response(status_code=200)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8090)

from saas_cloud import register_saas_routes
from camera_bridge import register_camera_routes
register_saas_routes(app, load_store, save_store, log_operation, BASE_DIR)
register_camera_routes(app, load_store, save_store, log_operation)

from cdp_engine import register_cdp_routes
register_cdp_routes(app, load_store, save_store, log_operation, client)

from container_proxy import register_proxy_routes
register_proxy_routes(app, load_store)

from sharing_bridge import register_sharing_routes
register_sharing_routes(app, load_store, save_store, log_operation, BASE_DIR, PROFILES_DIR, lambda s: max([3000]+[x.get("port",3000) for x in s.get("profiles",[])])+1)

from resource_guard import register_resource_routes
register_resource_routes(app, load_store, save_store, log_operation, client)

from team_sync import register_team_routes
register_team_routes(app, load_store, save_store, log_operation)
