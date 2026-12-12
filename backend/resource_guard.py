import os, subprocess, threading, time
from datetime import datetime
from pathlib import Path
from pydantic import BaseModel

class IdleConfigIn(BaseModel):
    idle_timeout_mins: int = 30

def get_docker_stats():
    stats = {}
    try:
        p = subprocess.run(["sh", "-c", "docker stats --no-stream --format '{{.Name}}|^{{.CPUPerc}}|^{{.MemUsage}}'"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=6)
        for line in (p.stdout or "").splitlines():
            if "|^" not in line:
                continue
            name, cpu, mem = line.split("|^", 2)
            mem_used = mem.split("/")[0].strip()
            stats[name.strip()] = {"cpu": cpu.strip(), "mem": mem_used}
    except Exception:
        pass
    return stats

def register_resource_routes(app, load_store, save_store, log_operation, client):
    @app.get("/api/resources/stats")
    def resource_stats():
        store = load_store()
        raw = get_docker_stats()
        per_profile = {}
        running_count = 0
        total_mb = 0.0
        for p in store.get("profiles", []):
            cn = p.get("container_name", "")
            if cn in raw:
                running_count += 1
                per_profile[p["id"]] = raw[cn]
                m = raw[cn]["mem"]
                try:
                    if m.endswith("GiB"):
                        total_mb += float(m[:-3]) * 1024
                    elif m.endswith("MiB"):
                        total_mb += float(m[:-3])
                except Exception:
                    pass
        idle_mins = int(store.get("settings", {}).get("idle_timeout_mins", 30))
        return {"running_count": running_count, "total_mem_mb": round(total_mb, 1), "idle_timeout_mins": idle_mins, "per_profile": per_profile}

    @app.post("/api/resources/idle-config")
    def set_idle_config(item: IdleConfigIn):
        store = load_store()
        store.setdefault("settings", {})["idle_timeout_mins"] = max(0, int(item.idle_timeout_mins))
        save_store(store)
        return {"ok": True, "idle_timeout_mins": store["settings"]["idle_timeout_mins"]}

    @app.post("/api/profiles/stop-all")
    def stop_all_profiles():
        store = load_store()
        stopped = 0
        for p in store.get("profiles", []):
            try:
                c = client.containers.get(p["container_name"])
                if c.status == "running":
                    c.stop(timeout=3)
                    stopped += 1
            except Exception:
                pass
            p["status"] = "stopped"
        save_store(store)
        log_operation("stop_all", None, f"Stopped all {stopped} running container(s)")
        return {"ok": True, "stopped": stopped}

    def _idle_watchdog():
        while True:
            time.sleep(60)
            try:
                store = load_store()
                timeout_mins = int(store.get("settings", {}).get("idle_timeout_mins", 30))
                if timeout_mins <= 0:
                    continue
                now = time.time()
                changed = False
                for p in store.get("profiles", []):
                    if p.get("status") != "running":
                        continue
                    last_ts = float(p.get("last_active_ts") or now)
                    if (now - last_ts) > timeout_mins * 60:
                        try:
                            client.containers.get(p["container_name"]).stop(timeout=3)
                        except Exception:
                            pass
                        p["status"] = "stopped"
                        changed = True
                        log_operation("auto_stop_idle", p["id"], f"Auto-stopped idle container after {timeout_mins} m")
                if changed:
                    save_store(store)
            except Exception:
                pass

    threading.Thread(target=_idle_watchdog, daemon=True).start()
