import os, re, shutil, subprocess
from pathlib import Path
from typing import Optional
from fastapi import HTTPException
from pydantic import BaseModel

ACTIVE_STREAMS = {}

class CameraStartIn(BaseModel):
    source_type: str = "mac_cam"   # mac_cam | deep_live_cam | obs_cam | android_adb | android_ip
    device_index: str = "0"
    ip_url: Optional[str] = ""

def list_mac_cameras():
    cams = []
    ffmpeg = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    if not os.path.exists(ffmpeg):
        return cams
    p = subprocess.run([ffmpeg, "-f", "avfoundation", "-list_devices", "true", "-i", ""], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    in_video = False
    for line in (p.stderr or "").splitlines():
        if "AVFoundation video devices:" in line:
            in_video = True
            continue
        if "AVFoundation audio devices:" in line:
            break
        if in_video:
            m = re.search(r"\[(\d+)\]\s+(.+)$", line)
            if m:
                cams.append({"index": m.group(1), "name": m.group(2).strip()})
    return cams

def list_android_devices():
    phones = []
    adb = shutil.which("adb") or "/opt/homebrew/bin/adb"
    if not os.path.exists(adb):
        return phones
    p = subprocess.run([adb, "devices", "-l"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    for line in (p.stdout or "").splitlines()[1:]:
        if "	device" in line or " device " in line:
            parts = line.split()
            serial = parts[0]
            model = next((x.split(":")[1] for x in parts if x.startswith("model:")), "Android Phone")
            phones.append({"serial": serial, "model": model})
    return phones

def capture_y4m_clip(prof_path: str, source_type: str, device_index: str = "0", ip_url: str = ""):
    ffmpeg = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    out_file = str(Path(prof_path) / "cam_feed.y4m")
    if not os.path.exists(ffmpeg):
        raise RuntimeError("ffmpeg not found on host")

    if source_type == "android_ip" and ip_url:
        cmd = [ffmpeg, "-y", "-i", ip_url, "-t", "4", "-vf", "scale=640:480,format=yuv420p", "-r", "24", out_file]
    else:
        idx = device_index
        cams = list_mac_cameras()
        if source_type == "deep_live_cam":
            match = next((c["index"] for c in cams if "deep" in c["name"].lower() or "virtual" in c["name"].lower()), None)
            if match is not None:
                idx = match
        elif source_type == "obs_cam":
            match = next((c["index"] for c in cams if "obs" in c["name"].lower()), None)
            if match is not None:
                idx = match
        cmd = [ffmpeg, "-y", "-f", "avfoundation", "-framerate", "30", "-video_size", "640x480", "-i", f"{idx}:none", "-t", "3", "-pix_fmt", "yuv420p", out_file]

    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=12)
    if res.returncode != 0 or not os.path.exists(out_file):
        raise RuntimeError(f"Camera capture failed: {res.stderr[-200:]}")
    return "/config/cam_feed.y4m"

def register_camera_routes(app, load_store, save_store, log_operation):
    @app.get("/api/hardware/cameras")
    def get_hardware_cameras():
        return {
            "mac_cameras": list_mac_cameras(),
            "android_devices": list_android_devices(),
            "ffmpeg_ready": bool(shutil.which("ffmpeg") or os.path.exists("/opt/homebrew/bin/ffmpeg")),
            "adb_ready": bool(shutil.which("adb") or os.path.exists("/opt/homebrew/bin/adb")),
        }

    @app.post("/api/profiles/{pid}/camera/capture")
    def start_profile_camera(pid: str, item: CameraStartIn):
        store = load_store()
        prof = next((p for p in store["profiles"] if p["id"] == pid), None)
        if not prof:
            raise HTTPException(404, "Profile not found")
        try:
            container_path = capture_y4m_clip(prof["path"], item.source_type, item.device_index, item.ip_url or "")
            prof["camera_mic"] = True
            prof["camera_source"] = item.source_type
            prof["camera_device_index"] = item.device_index
            prof["camera_ip_url"] = item.ip_url or ""
            save_store(store)
            log_operation("camera_bridge", pid, f"Captured {item.source_type} feed -> {container_path}")
            return {"ok": True, "container_path": container_path}
        except Exception as e:
            raise HTTPException(400, str(e))
