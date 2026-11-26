from datetime import timedelta

from app.utils.helpers import local_today

NOTES = {
    "yesterday_work": "- Debugged subgraph failure\n- Investigated authentication issue",
    "today_plan": "- Merge Dependabot PRs\n- Redeploy changes",
    "blockers": "none",
}


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/api/v1/health").status_code == 200


def test_endpoints_require_auth(client):
    for method, path in [("get", "/api/v1/updates"), ("get", "/api/v1/settings"), ("post", "/api/v1/automation/run"),
                         ("post", "/api/v1/automation/submit/00000000-0000-0000-0000-000000000000"), ("get", "/api/v1/history")]:
        assert getattr(client, method)(path).status_code == 401, path


def test_login_failure_and_csrf(client):
    assert client.post("/api/v1/auth/login", json={"username": "admin", "password": "nope"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-admin-password"}).status_code == 200
    # cookie set, but state-changing request without the CSRF header is refused
    assert client.post("/api/v1/updates", json=NOTES).status_code == 403
    r = client.get("/api/v1/auth/me")
    assert r.status_code == 200 and r.json()["username"] == "admin"


def test_update_crud_and_generation(auth_client):
    r = auth_client.post("/api/v1/updates", json={**NOTES, "generate": True})
    assert r.status_code == 201, r.text
    upd = r.json()
    assert upd["status"] == "draft" and upd["update_date"] == local_today().isoformat()
    assert upd["final_content"].startswith("Yesterday:\n- Debugged subgraph failure.")
    assert upd["final_content"].endswith("Blockers:\n- None.")

    # one update per day
    assert auth_client.post("/api/v1/updates", json=NOTES).status_code == 409

    r = auth_client.put(f"/api/v1/updates/{upd['id']}", json={"final_content": "Edited " * 10})
    assert r.status_code == 200 and r.json()["final_content"].startswith("Edited")

    # Regenerating keeps the user's hand edit
    r = auth_client.post("/api/v1/updates/generate", json={**NOTES, "update_id": upd["id"]})
    assert r.json()["update"]["final_content"].startswith("Edited")

    assert auth_client.get(f"/api/v1/updates/{upd['id']}").status_code == 200
    lst = auth_client.get("/api/v1/updates").json()
    assert lst["total"] == 1
    assert auth_client.get("/api/v1/updates/today").json()["id"] == upd["id"]

    assert auth_client.delete(f"/api/v1/updates/{upd['id']}").status_code == 204
    assert auth_client.get(f"/api/v1/updates/{upd['id']}").status_code == 404


def test_generate_without_saving(auth_client):
    r = auth_client.post("/api/v1/updates/generate", json={"yesterday_work": "a", "today_plan": "b", "blockers": ""})
    assert r.status_code == 200 and r.json()["method"] == "deterministic" and r.json()["update"] is None


def test_approval_rules(auth_client):
    upd = auth_client.post("/api/v1/updates", json={**NOTES, "final_content": "too short"}).json()
    r = auth_client.post(f"/api/v1/updates/{upd['id']}/approve")
    assert r.status_code == 409 and "50" in r.json()["detail"]

    auth_client.put(f"/api/v1/updates/{upd['id']}", json={"final_content": "x" * 60})
    r = auth_client.post(f"/api/v1/updates/{upd['id']}/approve")
    assert r.status_code == 200 and r.json()["status"] == "approved"

    # Editing approved content revokes approval
    r = auth_client.put(f"/api/v1/updates/{upd['id']}", json={"final_content": "y" * 60})
    assert r.json()["status"] == "draft" and r.json()["approved_at"] is None


def test_submit_preconditions(auth_client, db):
    upd = auth_client.post("/api/v1/updates", json={**NOTES, "final_content": "x" * 60}).json()
    r = auth_client.post(f"/api/v1/automation/submit/{upd['id']}")
    assert r.status_code == 409 and "Approve" in r.json()["detail"]

    auth_client.post(f"/api/v1/updates/{upd['id']}/approve")
    r = auth_client.post(f"/api/v1/automation/submit/{upd['id']}")
    assert r.status_code == 409 and "mapping is not verified" in r.json()["detail"]

    # Past-dated update can't be submitted (ShiftTrack records the current day)
    old = auth_client.post("/api/v1/updates", json={**NOTES, "final_content": "x" * 60,
                                                    "update_date": (local_today() - timedelta(days=1)).isoformat()}).json()
    auth_client.put("/api/v1/settings", json={"field_mapping_verified": True})
    auth_client.post(f"/api/v1/updates/{old['id']}/approve")
    r = auth_client.post(f"/api/v1/automation/submit/{old['id']}")
    assert r.status_code == 409 and "today" in r.json()["detail"]


def test_settings_do_not_leak_secrets(auth_client):
    r = auth_client.get("/api/v1/settings")
    body = r.text
    assert r.status_code == 200
    assert "mock-password" not in body and "test-secret-key" not in body and "test-admin-password" not in body
    assert r.json()["shifttrack_username_hint"].endswith("@example.com")
    assert r.json()["auto_submit_effective"] is False

    assert r.json()["automation_enabled"] is False  # off until the user enables it
    assert auth_client.put("/api/v1/settings", json={"tracker_end_window": "18:30-18:00"}).status_code == 422
    assert auth_client.put("/api/v1/settings", json={"fallback_update_text": "too short"}).status_code == 422
    r = auth_client.put("/api/v1/settings", json={"tracker_start_window": "09:45-09:55", "tracker_min_work_minutes": 480,
                                                  "tracker_work_days": [1, 2, 3, 4, 5, 6], "automation_enabled": True})
    j = r.json()
    assert (j["tracker_start_window"], j["tracker_min_work_minutes"], j["tracker_work_days"], j["automation_enabled"]) == \
        ("09:45-09:55", 480, [1, 2, 3, 4, 5, 6], True)
    sk = auth_client.post("/api/v1/automation/tracker/skip-today", json={"skip": True})
    assert sk.status_code == 200 and auth_client.get("/api/v1/automation/status").json()["workday_today"] is False
    auth_client.post("/api/v1/automation/tracker/skip-today", json={"skip": False})

    # Changing the mapping resets verification
    auth_client.put("/api/v1/settings", json={"field_mapping_verified": True})
    mapping = r.json()["field_mapping"]
    mapping["notes"] = "changed"
    r = auth_client.put("/api/v1/settings", json={"field_mapping": mapping})
    assert r.json()["field_mapping_verified"] is False
    bad = {**mapping, "fields": "nope"}
    assert auth_client.put("/api/v1/settings", json={"field_mapping": bad}).status_code == 422

    r = auth_client.get("/api/v1/shifttrack/config")
    assert "mock-password" not in r.text


def test_status_and_history_empty(auth_client):
    st = auth_client.get("/api/v1/automation/status").json()
    assert st["busy"] is False and st["connection"] == "unknown" and st["auto_submit_effective"] is False
    assert st["automation_enabled"] is False and st["min_work_minutes"] == 510 and st["start_window"] == "09:50-10:00"
    assert auth_client.get("/api/v1/history").json() == {"items": [], "total": 0}
