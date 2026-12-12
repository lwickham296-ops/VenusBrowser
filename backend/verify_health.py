#!/usr/bin/env python3
import py_compile
import struct
import urllib.request
import zlib
from pathlib import Path

BASE = Path(__file__).parent.resolve()

def ensure_icon():
    icon = BASE / "venus_icon.png"
    if not icon.exists() or icon.stat().st_size < 100:
        w = h = 64
        rows = []
        for y in range(h):
            row = bytearray([0])
            for x in range(w):
                dx = abs(x - 31.5)
                in_v = (16 <= y <= 48) and (abs(dx - (48 - y) * 0.45) < 4.2)
                row.extend((255, 255, 255, 255) if in_v else (249, 115, 22, 255))
            rows.append(bytes(row))
        raw = b"".join(rows)
        def chunk(t, d):
            return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
        icon.write_bytes(png)
        print("[FIXED] Recreated missing venus_icon.png")
    else:
        print("[OK] venus_icon.png present")

def ensure_app_py():
    p = BASE / "app.py"
    lines = p.read_text(encoding="utf-8").splitlines(True)
    changed = False

    # 1. Prevent single-quoted User-Agent flag splitting
    for i, line in enumerate(lines):
        if "--window-size={w},{h}" in line and "user-agent" in line:
            lines[i] = '    flags = [f"--window-size={w},{h}", f"--load-extension={ext_mount}", "--remote-debugging-port=9222", "--no-first-run"]\n'
            changed = True

    text = "".join(lines)

    # 2. Enforce IPv4 127.0.0.1 instead of IPv6-stalling localhost
    if "http://localhost:{prof['port']}" in text:
        text = text.replace("http://localhost:{prof['port']}", "http://127.0.0.1:{prof['port']}")
        changed = True

    # 3. Enforce explicit DNS inside Docker containers
    if 'shm_size="1g",' in text and 'dns=["8.8.8.8", "1.1.1.1"]' not in text:
        text = text.replace('shm_size="1g",', 'shm_size="1g", dns=["8.8.8.8", "1.1.1.1"],')
        changed = True

    # 4. Enforce live Docker status check instead of stale store.json status
    if 'prof.get("status") != "running"' in text:
        text = text.replace('prof.get("status") != "running"', 'get_status(prof["container_name"]) != "running"')
        changed = True

    # 5. Prevent 500 Internal Server Error if Docker daemon is offline
    old_gs = "    except docker.errors.NotFound:\n        return \"stopped\""
    new_gs = "    except Exception:\n        return \"stopped\""
    if old_gs in text:
        text = text.replace(old_gs, new_gs)
        changed = True

    if changed:
        p.write_text(text, encoding="utf-8")
        print("[FIXED] Repaired regressions in app.py")
    else:
        print("[OK] app.py passed all regression checks")

def ensure_app_js():
    p = BASE / "app.js"
    text = p.read_text(encoding="utf-8")
    old_fn = 'async function openBrowserWindow(i){try{const r=await api(`/api/profiles/${i}/open-in-browser`);window.open(r.url,"_blank")}catch(e){toast(e.message)}}'
    new_fn = 'async function openBrowserWindow(i){try{const r=await api(`/api/profiles/${i}/open-in-browser`);const p=(state.profiles||[]).find(x=>x.id===i);const t=p?`${p.name} (${p.id})`:"Isolated Browser";if(window.pywebview&&window.pywebview.api){await window.pywebview.api.open_profile_window(r.url,t)}else{window.open(r.url,"_blank")}}catch(e){toast(e.message)}}'
    if old_fn in text:
        p.write_text(text.replace(old_fn, new_fn), encoding="utf-8")
        print("[FIXED] Wired openBrowserWindow() to native pywebview bridge in app.js")
    else:
        print("[OK] app.js native popup bridge active")

    old_op = 'async function openProfile(i){try{toast("Starting container...");await api(`/api/profiles/${i}/open`,{method:"POST"});await loadState();toast("Profile running")}catch(e){toast("Open failed: "+e.message)}}'
    new_op = 'async function openProfile(i){try{toast("Starting container...");await api(`/api/profiles/${i}/open`,{method:"POST"});await loadState();toast("Profile running");await openBrowserWindow(i)}catch(e){toast("Open failed: "+e.message)}}'
    text2 = p.read_text(encoding="utf-8")
    if old_op in text2:
        p.write_text(text2.replace(old_op, new_op), encoding="utf-8")
        print("[FIXED] Wired openProfile() auto-popup in app.js")

    import re
    m = re.search(r"async function openProfile\(i\)\{[^}]+\}", p.read_text(encoding="utf-8"))
    if m and "openBrowserWindow(i)" not in m.group(0):
        orig = m.group(0)
        patched = orig.replace("}catch(", ";await openBrowserWindow(i)}catch(")
        p.write_text(p.read_text(encoding="utf-8").replace(orig, patched, 1), encoding="utf-8")
        print("[FIXED] Wired openProfile() auto-popup in app.js")

def check_syntax_and_api():
    for py in BASE.glob("*.py"):
        py_compile.compile(str(py), doraise=True)
    print("[OK] All Python files compile without syntax errors")

    try:
        with urllib.request.urlopen("http://127.0.0", timeout=2) as r:
            print(f"[OK] Backend API responding (HTTP {r.status})")
    except Exception as e:
        print(f"[WARN] Backend API not running on 8090 ({e})")

if __name__ == "__main__":
    ensure_icon()
    ensure_app_py()
    ensure_app_js()
    check_syntax_and_api()
