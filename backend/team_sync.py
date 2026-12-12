import hashlib, json, urllib.error, urllib.request
from datetime import datetime
from typing import List
from fastapi import HTTPException
from pydantic import BaseModel

class TeamSetupIn(BaseModel):
    team_name: str = "Venus Team"
    team_id: str = ""
    member_email: str = ""

class SeatIn(BaseModel):
    email: str
    role: str = "operator"
    allowed_groups: List[str] = ["*"]

def _sb_cfg(store: dict):
    lic = store.get("settings", {}).get("license", {})
    u = "https://ruzterlxneuqwnjrdbpi.supabase.co"
    k = (lic.get("supabase_key") or "sb_publishable__1G3qmh-EHTrNIv-1qtyeg_hckeNaVo").strip()
    return u, k, lic

def _sb_req(u: str, k: str, path: str, method: str = "GET", body=None, prefer: str = ""):
    hdr = {"apikey": k, "Content-Type": "application/json", "Accept": "application/json"}
    if k.startswith("eyJ"):
        hdr["Authorization"] = "Bearer " + k
    if prefer:
        hdr["Prefer"] = prefer
    req = urllib.request.Request(
        u + "/rest/v1/" + path,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        method=method,
        headers=hdr,
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            raw = r.read().decode("utf-8").strip()
            return json.loads(raw) if raw else []
    except urllib.error.HTTPError as e:
        raise HTTPException(502, f"Supabase {e.code} ({path}): {e.read().decode('utf-8', errors='ignore')}")

def register_team_routes(app, load_store, save_store, log_operation):
    @app.get("/api/team/status")
    def team_status():
        store = load_store()
        u, k, lic = _sb_cfg(store)
        tm = store.get("settings", {}).get("team", {})
        tid = tm.get("team_id", "")
        me = (tm.get("member_email") or lic.get("email") or "").strip().lower()
        if tid:
            try:
                rows = _sb_req(u, k, f"venus_teams?team_id=eq.{tid}&select=*")
                if rows:
                    tm.update({
                        "team_name": rows[0].get("team_name", tm.get("team_name", "Venus Team")),
                        "owner_email": rows[0].get("owner_email", ""),
                        "seats": rows[0].get("seats", []),
                    })
                    store["settings"]["team"] = tm
                    save_store(store)
            except Exception:
                pass
        seats = tm.get("seats", [])
        my_seat = next((x for x in seats if x.get("email", "").lower() == me), None)
        role = "owner" if (me and me == tm.get("owner_email", "").lower()) else (my_seat.get("role", "operator") if my_seat else "owner")
        allowed = ["*"] if role in ("owner", "admin") else (my_seat.get("allowed_groups", ["*"]) if my_seat else ["*"])
        return {
            "configured": bool(tid),
            "team_id": tid,
            "team_name": tm.get("team_name", "Venus Team"),
            "owner_email": tm.get("owner_email", ""),
            "member_email": me,
            "role": role,
            "allowed_groups": allowed,
            "seats": seats,
        }

    @app.post("/api/team/workspace")
    def team_workspace(item: TeamSetupIn):
        store = load_store()
        u, k, lic = _sb_cfg(store)
        me = (item.member_email or lic.get("email") or "").strip().lower()
        if not me:
            raise HTTPException(400, "Set your email in Venus Cloud or enter member email first")
        if item.team_id.strip():
            tid = item.team_id.strip()
            rows = _sb_req(u, k, f"venus_teams?team_id=eq.{tid}&select=*")
            if not rows:
                raise HTTPException(404, "Team Workspace ID not found in Supabase")
            row = rows[0]
            seats = row.get("seats", [])
            if me != row.get("owner_email", "").lower() and not any(x.get("email", "").lower() == me for x in seats):
                raise HTTPException(403, f"{me} is not invited to this Team Workspace yet")
            tm = {"team_id": tid, "team_name": row.get("team_name", "Venus Team"), "owner_email": row.get("owner_email", ""), "member_email": me, "seats": seats}
        else:
            tid = "team-" + hashlib.sha256(me.encode()).hexdigest()[:10]
            seats = [{"email": me, "role": "owner", "allowed_groups": ["*"]}]
            row = {"team_id": tid, "owner_email": me, "team_name": item.team_name.strip() or "Venus Team", "seats": seats, "updated_at": datetime.now().isoformat()}
            _sb_req(u, k, "venus_teams?on_conflict=team_id", "POST", [row], "resolution=merge-duplicates,return=minimal")
            tm = {"team_id": tid, "team_name": row["team_name"], "owner_email": me, "member_email": me, "seats": seats}
        store["settings"]["team"] = tm
        save_store(store)
        log_operation("team_sync", None, f"Connected to Team Workspace {tid} as {me}")
        return {"ok": True, **tm}

    @app.post("/api/team/seats")
    def team_add_seat(item: SeatIn):
        store = load_store()
        u, k, _ = _sb_cfg(store)
        tm = store.get("settings", {}).get("team", {})
        tid = tm.get("team_id")
        if not tid:
            raise HTTPException(400, "Create or join a Team Workspace first")
        em = item.email.strip().lower()
        if not em:
            raise HTTPException(400, "Seat email is required")
        seats = [x for x in tm.get("seats", []) if x.get("email", "").lower() != em]
        seats.append({"email": em, "role": item.role if item.role in ("admin", "operator", "viewer") else "operator", "allowed_groups": item.allowed_groups or ["*"]})
        _sb_req(u, k, f"venus_teams?team_id=eq.{tid}", "PATCH", {"seats": seats, "updated_at": datetime.now().isoformat()})
        tm["seats"] = seats
        store["settings"]["team"] = tm
        save_store(store)
        log_operation("team_seat_add", None, f"Invited {em} ({item.role}) to {tid}")
        return {"ok": True, "seats": seats}

    @app.delete("/api/team/seats/{email}")
    def team_remove_seat(email: str):
        store = load_store()
        u, k, _ = _sb_cfg(store)
        tm = store.get("settings", {}).get("team", {})
        tid = tm.get("team_id")
        if not tid:
            raise HTTPException(400, "No Team Workspace active")
        seats = [x for x in tm.get("seats", []) if x.get("email", "").lower() != email.strip().lower()]
        _sb_req(u, k, f"venus_teams?team_id=eq.{tid}", "PATCH", {"seats": seats, "updated_at": datetime.now().isoformat()})
        tm["seats"] = seats
        store["settings"]["team"] = tm
        save_store(store)
        log_operation("team_seat_del", None, f"Removed seat {email}")
        return {"ok": True, "seats": seats}

    @app.get("/api/team/locks")
    def team_list_locks():
        store = load_store()
        u, k, _ = _sb_cfg(store)
        tid = store.get("settings", {}).get("team", {}).get("team_id", "")
        if not tid:
            return {"locks": {}}
        try:
            rows = _sb_req(u, k, f"venus_locks?team_id=eq.{tid}&select=profile_id,locked_by,locked_at")
            return {"locks": {r["profile_id"]: r for r in rows}}
        except Exception:
            return {"locks": {}}

    @app.post("/api/team/locks/{pid}/acquire")
    def team_acquire_lock(pid: str):
        store = load_store()
        u, k, lic = _sb_cfg(store)
        tm = store.get("settings", {}).get("team", {})
        tid = tm.get("team_id", "")
        me = (tm.get("member_email") or lic.get("email") or "").strip().lower()
        if not tid or not me:
            return {"ok": True, "locked": False}
        rows = _sb_req(u, k, f"venus_locks?profile_id=eq.{pid}&select=*")
        if rows and rows[0].get("locked_by", "").lower() != me:
            raise HTTPException(409, f"Profile is currently locked & in use by {rows[0]['locked_by']}")
        _sb_req(u, k, "venus_locks?on_conflict=profile_id", "POST", [{"profile_id": pid, "team_id": tid, "locked_by": me, "locked_at": datetime.now().isoformat()}], "resolution=merge-duplicates,return=minimal")
        return {"ok": True, "locked_by": me}

    @app.post("/api/team/locks/{pid}/release")
    def team_release_lock(pid: str):
        store = load_store()
        u, k, lic = _sb_cfg(store)
        tm = store.get("settings", {}).get("team", {})
        me = (tm.get("member_email") or lic.get("email") or "").strip().lower()
        if tm.get("team_id") and me:
            try:
                _sb_req(u, k, f"venus_locks?profile_id=eq.{pid}&locked_by=eq.{me}", "DELETE")
            except Exception:
                pass
        return {"ok": True}
