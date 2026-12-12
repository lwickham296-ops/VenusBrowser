import os, re, signal, subprocess, sys, time, urllib.request
import webview

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HOST = "127.0.0.1"
PORT = 8090
URL = f"http://{HOST}:{PORT}"

def server_ready():
    try:
        with urllib.request.urlopen(URL + "/api/state", timeout=1) as r:
            return r.status == 200
    except Exception:
        return False

def ensure_server():
    if server_ready():
        return None
    env = os.environ.copy()
    if os.name != "nt":
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + env.get("PATH", "")
    log = open(os.path.join(BASE_DIR, "uvicorn.log"), "a")
    kwargs = {"cwd": BASE_DIR, "env": env, "stdin": subprocess.DEVNULL, "stdout": log, "stderr": log}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--host", HOST, "--port", str(PORT)], **kwargs)
    for _ in range(30):
        if server_ready():
            break
        time.sleep(0.25)
    return proc

def stop_profile_by_id(pid):
    if not pid:
        return
    try:
        req = urllib.request.Request(f"{URL}/api/profiles/{pid}/stop", data=b"", method="POST")
        urllib.request.urlopen(req, timeout=8)
    except Exception:
        pass

class ApiBridge:
    def open_profile_window(self, target_url, title="Isolated Browser"):
        target_url = target_url.replace("localhost", "127.0.0.1")
        for _ in range(25):
            try:
                with urllib.request.urlopen(target_url, timeout=1) as r:
                    if r.status < 500:
                        break
            except Exception:
                time.sleep(0.3)

        port_tag = target_url.rsplit(":", 1)[-1].split("/")[0]
        pid_file = os.path.join(BASE_DIR, f"popup_{port_tag}.pid")
        if os.path.exists(pid_file):
            try:
                old_pid = int(open(pid_file).read().strip())
                if old_pid != os.getpid():
                    os.kill(old_pid, signal.SIGTERM)
            except Exception:
                pass

        log_f = open(os.path.join(BASE_DIR, "popup.log"), "a")
        proc = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "--popup", target_url, title],
            cwd=BASE_DIR,
            stdin=subprocess.DEVNULL,
            stdout=log_f,
            stderr=log_f,
            close_fds=True,
            start_new_session=True,
        )
        open(pid_file, "w").write(str(proc.pid))
        return True

if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--popup":
        popup_url = sys.argv[2]
        popup_title = sys.argv[3]
        m = re.search(r"\(([a-zA-Z0-9_-]+)\)\s*$", popup_title)
        pid = m.group(1) if m else ""

        webview.create_window(popup_title, popup_url, width=1280, height=840, resizable=True, background_color="#141518")
        webview.start(private_mode=False)

        stop_profile_by_id(pid)
        os._exit(0)

    import verify_health
    verify_health.ensure_icon()
    verify_health.ensure_app_py()
    verify_health.ensure_app_js()
    ensure_server()
    bridge = ApiBridge()
    webview.create_window("Venus Browser", URL, width=1360, height=860, min_size=(1024, 680), background_color="#141518", js_api=bridge)
    webview.start(private_mode=False)
