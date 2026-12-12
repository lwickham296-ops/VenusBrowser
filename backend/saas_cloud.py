import base64, hashlib, hmac, json, os
from datetime import datetime
from pathlib import Path
from fastapi import HTTPException
from pydantic import BaseModel

PLAN_LIMITS = {
    "free": {"max_profiles": 5, "cloud_sync": False, "label": "Starter (Free - 5 Profiles)"},
    "pro": {"max_profiles": 9999, "cloud_sync": True, "label": "Venus Pro (Unlimited + Cloud Sync)"},
    "team": {"max_profiles": 99999, "cloud_sync": True, "label": "Venus Team (Unlimited + Multi-Seat Sync)"},
}

class LicenseIn(BaseModel):
    email: str
    license_key: str
    cloud_url: str = ""

class CloudSyncIn(BaseModel):
    sync_secret: str
    cloud_url: str = ""

def _derive_key(secret: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 100_000, dklen=32)

def _encrypt_blob(plaintext: str, secret: str) -> str:
    salt = os.urandom(16)
    key = _derive_key(secret, salt)
    raw = plaintext.encode("utf-8")
    stream = bytearray()
    ctr = 0
    while len(stream) < len(raw):
        stream.extend(hashlib.sha256(key + ctr.to_bytes(4, "big")).digest())
        ctr += 1
    cipher = bytes(a ^ b for a, b in zip(raw, stream[:len(raw)]))
    mac = hmac.new(key, salt + cipher, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(salt + mac + cipher).decode("ascii")

def _decrypt_blob(token: str, secret: str) -> str:
    blob = base64.urlsafe_b64decode(token.encode("ascii"))
    salt, mac, cipher = blob[:16], blob[16:48], blob[48:]
    key = _derive_key(secret, salt)
    if not hmac.compare_digest(mac, hmac.new(key, salt + cipher, hashlib.sha256).digest()):
        raise ValueError("Invalid sync secret or corrupted cloud vault")
    stream = bytearray()
    ctr = 0
    while len(stream) < len(cipher):
        stream.extend(hashlib.sha256(key + ctr.to_bytes(4, "big")).digest())
        ctr += 1
    return bytes(a ^ b for a, b in zip(cipher, stream[:len(cipher)])).decode("utf-8")

def verify_license_key(email: str, key: str) -> str:
    k = key.strip().upper()
    if k.startswith("VENUS-TEAM-") and len(k) >= 16:
        return "team"
    if k.startswith("VENUS-PRO-") and len(k) >= 15:
        return "pro"
    raise ValueError("Invalid license key format (expected VENUS-PRO-... or VENUS-TEAM-...)")

def register_saas_routes(app, load_store, save_store, log_operation, BASE_DIR):
    vault_dir = Path(BASE_DIR) / "cloud_vault"
    vault_dir.mkdir(exist_ok=True)

    @app.get("/api/saas/status")
    def saas_status():
        store = load_store()
        lic = store.get("settings", {}).get("license", {})
        plan = lic.get("plan", "free")
        meta = PLAN_LIMITS.get(plan, PLAN_LIMITS["free"])
        active_count = len([p for p in store.get("profiles", []) if not p.get("trashed")])
        return {
            "plan": plan, "plan_label": meta["label"], "email": lic.get("email", ""),
            "license_key_masked": (lic["license_key"][:10] + "****") if lic.get("license_key") else "",
            "max_profiles": meta["max_profiles"], "active_profiles": active_count,
            "cloud_sync_enabled": meta["cloud_sync"], "last_synced": lic.get("last_synced", "Never"),
        }

    @app.post("/api/saas/activate")
    def saas_activate(item: LicenseIn):
        if not item.license_key.strip():
            store = load_store()
            store["settings"].pop("license", None)
            save_store(store)
            return {"ok": True, "plan": "free", "plan_label": PLAN_LIMITS["free"]["label"]}
        try:
            plan = verify_license_key(item.email, item.license_key)
        except ValueError as e:
            raise HTTPException(400, str(e))
        store = load_store()
        store["settings"]["license"] = {
            "email": item.email.strip(), "license_key": item.license_key.strip().upper(),
            "plan": plan, "cloud_url": item.cloud_url.strip(),
            "activated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        save_store(store)
        log_operation("saas_activate", None, f"Activated {plan.upper()} license for {item.email}")
        return {"ok": True, "plan": plan, "plan_label": PLAN_LIMITS[plan]["label"]}

    @app.post("/api/saas/sync/push")
    def saas_sync_push(item: CloudSyncIn):
        if len(item.sync_secret.strip()) < 6:
            raise HTTPException(400, "Sync secret must be at least 6 characters")
        store = load_store()
        lic = store.get("settings", {}).get("license", {})
        if lic.get("plan", "free") == "free":
            raise HTTPException(403, "Cloud Sync requires a Venus Pro or Team license")
        payload = json.dumps({"profiles": store.get("profiles", []), "groups": store.get("groups", []), "proxies": store.get("proxies", []), "exported_at": datetime.now().isoformat()})
        encrypted = _encrypt_blob(payload, item.sync_secret.strip())
        acct_id = hashlib.sha256((lic.get("email") or "default").encode()).hexdigest()[:16]
        (vault_dir / f"{acct_id}.vault").write_text(encrypted, encoding="utf-8")
        lic["last_synced"] = datetime.now().strftime("%m-%d %H:%M:%S")
        store["settings"]["license"] = lic
        save_store(store)
        log_operation("cloud_push", None, f"Encrypted & pushed {len(store.get('profiles',[]))} profiles to cloud vault")
        return {"ok": True, "vault_id": acct_id, "last_synced": lic["last_synced"]}

    @app.post("/api/saas/sync/pull")
    def saas_sync_pull(item: CloudSyncIn):
        if len(item.sync_secret.strip()) < 6:
            raise HTTPException(400, "Sync secret must be at least 6 characters")
        store = load_store()
        lic = store.get("settings", {}).get("license", {})
        acct_id = hashlib.sha256((lic.get("email") or "default").encode()).hexdigest()[:16]
        vfile = vault_dir / f"{acct_id}.vault"
        if not vfile.exists():
            raise HTTPException(404, "No encrypted cloud vault found for this account")
        try:
            decrypted = json.loads(_decrypt_blob(vfile.read_text(encoding="utf-8"), item.sync_secret.strip()))
        except Exception as e:
            raise HTTPException(401, str(e))
        existing_ids = {p["id"] for p in store.get("profiles", [])}
        merged = 0
        for prof in decrypted.get("profiles", []):
            if prof["id"] not in existing_ids:
                store["profiles"].append(prof)
                merged += 1
        for g in decrypted.get("groups", []):
            if g not in store["groups"]:
                store["groups"].append(g)
        save_store(store)
        log_operation("cloud_pull", None, f"Decrypted & merged {merged} profile(s) from cloud vault")
        return {"ok": True, "merged_profiles": merged}
