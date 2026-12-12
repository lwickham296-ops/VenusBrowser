import json, subprocess, urllib.request, urllib.error

BASE = "http://127.0.0.1:8090"

def req(path, method="GET", body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw.startswith("{") else raw)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")

results = []
def check(name, cond, detail=""):
    results.append((name, cond, detail))
    tag = "PASS" if cond else "FAIL"; print(f"[{tag}] {name} {detail}")

# 1. Static & JS Syntax
for p in ["/", "/static/style.css", "/static/app.js"]:
    st, _ = req(p)
    check(f"GET {p}", st == 200, f"HTTP {st}")
js_ok = subprocess.run(["node", "--check", "app.js"]).returncode == 0
check("JS Syntax (node --check)", js_ok)

# 2. State & Auth Guard
st, state = req("/api/state")
check("GET /api/state", st == 200 and "profiles" in state)

st, auth_st = req("/api/auth/status")
check("GET /api/auth/status", st == 200)
if not auth_st.get("has_passcode"):
    st1, _ = req("/api/auth/set", "POST", {"passcode": "TestPass123"})
    st_bad, _ = req("/api/auth/verify", "POST", {"passcode": "WrongPass"})
    st_ok, _ = req("/api/auth/verify", "POST", {"passcode": "TestPass123"})
    st_clr, _ = req("/api/auth/set", "POST", {"passcode": "", "current_passcode": "TestPass123"})
    check("Passcode Lock Rejects Wrong & Accepts Exact", st1 == 200 and st_bad == 401 and st_ok == 200 and st_clr == 200)
else:
    st_bad, _ = req("/api/auth/verify", "POST", {"passcode": "__definitely_wrong__"})
    check("Existing Passcode Rejects Wrong Password", st_bad == 401)

# 3. Profile Create (Android + Safari/Chrome), Edit, Cookies, Cache, Clone & Cleanup
st, prof = req("/api/profiles", "POST", {"name": "__TEST_BOT__", "engine": "safari", "device_type": "android", "camera_mic": True, "deep_live_cam": True, "android_phone": True})
pid = prof.get("id") if isinstance(prof, dict) else None
check("Create Profile (Safari + Android + HW Bridges)", st == 200 and bool(pid), f"id={pid}")

if pid:
    st_u, upd = req(f"/api/profiles/{pid}", "PUT", {"name": "__TEST_BOT_EDITED__", "device_type": "ipad"})
    check("Edit Profile (PUT /api/profiles/{pid})", st_u == 200 and upd.get("device_type") == "ipad")

    st_c1, _ = req(f"/api/profiles/{pid}/cookies", "POST", {"cookies": json.dumps([{"name": "sid", "value": "abc"}])})
    st_c2, cdata = req(f"/api/profiles/{pid}/cookies")
    check("Isolated Cookies Import/Export", st_c1 == 200 and "abc" in cdata.get("cookies", ""))

    st_cc, _ = req(f"/api/profiles/{pid}/clear-cache", "POST")
    check("Clear Profile Cache", st_cc == 200)

    st_cl, cloned = req(f"/api/profiles/{pid}/clone", "POST")
    cid = cloned.get("id") if isinstance(cloned, dict) else None
    check("Clone Profile", st_cl == 200 and bool(cid))

    del_ids = [x for x in [pid, cid] if x]
    st_del, _ = req("/api/profiles/bulk/delete", "POST", {"ids": del_ids})
    check("Bulk Delete Test Profiles (Cleanup)", st_del == 200)

from fp_guard import build_profile_extension
import pathlib, shutil
ext_test_dir = pathlib.Path("profiles/__fp_unit_test")
ext_test_dir.mkdir(parents=True, exist_ok=True)
build_profile_extension({"id": "__fp_unit_test", "path": str(ext_test_dir), "device_type": "android"})
fp_ok = (ext_test_dir / "venus_fp_ext" / "manifest.json").exists() and "Adreno (TM) 750" in (ext_test_dir / "venus_fp_ext" / "inject.js").read_text()
shutil.rmtree(ext_test_dir, ignore_errors=True)
check("Fingerprint Guard Extension Generator (Canvas/WebGL/Audio)", fp_ok)

# 4. Proxifly Live SOCKS5 & Live IP Check
st_pf, pf = req("/api/proxies/proxifly", "POST", {"protocol": "socks5", "limit": 5, "save_to_pool": False})
px_list = pf.get("proxies", []) if isinstance(pf, dict) else []; check("Proxifly Live SOCKS5 Fetch", st_pf == 200 and len(px_list) > 0, f"status={st_pf} detail={str(pf)[:80]}")

st_ip, ipd = req("/api/proxies/check", "POST", {"proxy_url": ""})
check("Live IP & Timezone Detector", st_ip == 200 and "ip" in ipd, f"ip={ipd.get('ip') if isinstance(ipd, dict) else ipd}")

# 5. Logs & Settings
st_lg, _ = req("/api/logs")
st_sg, _ = req("/api/settings")
check("Logs & Global Settings Endpoints", st_lg == 200 and st_sg == 200)

# 6. SaaS License & Encrypted Cloud Sync
st_a1, _ = req("/api/saas/activate", "POST", {"email": "test@venus.local", "license_key": "VENUS-PRO-TEST-2026"})
st_p1, _ = req("/api/saas/sync/push", "POST", {"sync_secret": "SuperSecretVault99"})
st_p2, _ = req("/api/saas/sync/pull", "POST", {"sync_secret": "SuperSecretVault99"})
st_a0, _ = req("/api/saas/activate", "POST", {"email": "", "license_key": ""})
check("SaaS License & Encrypted Cloud Sync", st_a1 == 200 and st_p1 == 200 and st_p2 == 200 and st_a0 == 200)

st_sy, syd = req("/api/sync/broadcast", "POST", {"profile_ids": [], "action": "navigate", "url": "https://example.com"})
check("CDP Synchronizer Broadcast Endpoint", st_sy == 200 and syd.get("ok") is True)

st_px, _ = req("/view/__nonexistent_pid__/")
check("Single-Port Container Reverse Proxy Route", st_px == 404)

st_v1, vp = req("/api/profiles", "POST", {"name": "__VENUS_BUNDLE_TEST__", "engine": "brave", "device_type": "iphone"})
vpid = vp["id"]
st_ex, bundle = req(f"/api/profiles/{vpid}/export-venus")
st_im, imp_p = req("/api/profiles/import-venus", "POST", {"bundle": bundle})
imp_id = imp_p.get("id") if isinstance(imp_p, dict) else None
req("/api/profiles/bulk/delete", "POST", {"ids": [x for x in [vpid, imp_id] if x]})
check("Single-Profile .venus Export & Import", st_ex == 200 and st_im == 200 and bool(imp_id))

st_ts, _ = req("/api/tunnel/status")
check("Remote Tunnel Status Endpoint", st_ts == 200)

st_rs, rsd = req("/api/resources/stats")
st_id, idd = req("/api/resources/idle-config", "POST", {"idle_timeout_mins": 30})
check("Container RAM/CPU Monitor & Idle Watchdog", st_rs == 200 and st_id == 200 and "total_mem_mb" in rsd)

# 7. Hardware Camera & Android Discovery
st_hw, hwd = req("/api/hardware/cameras")
check("Hardware Camera & Android Discovery", st_hw == 200 and "mac_cameras" in hwd, f"status={st_hw} cams={len(hwd.get('mac_cameras',[])) if isinstance(hwd, dict) else 0}")

failed = [r for r in results if not r[1]]
print(f"\n=== SUMMARY: {len(results)-len(failed)}/{len(results)} PASSED ===")
if failed:
    exit(1)
