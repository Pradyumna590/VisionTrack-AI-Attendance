"""
tests/test_auth_and_security.py — Verifies fixes for Critical Issues #1–#6 & High Issues #12–#14.
"""
import io
import json
import os
import zipfile
import cv2
import jwt
import numpy as np

import auth
import fastapi_app


def test_no_username_as_password_or_password123_backdoor(client, login_as):
    """Issues #1 & #2: username-as-password and password123 must NEVER log in."""
    # Admin cannot log in with username as password
    r1 = client.post("/api/auth/login", json={"username": "admin", "password": "admin"})
    assert r1.status_code == 401

    # Teacher cannot log in with username as password or password123
    r2 = client.post("/api/auth/login", json={"username": "teacher_cse", "password": "teacher_cse"})
    assert r2.status_code == 401
    r3 = client.post("/api/auth/login", json={"username": "teacher_cse", "password": "password123"})
    assert r3.status_code == 401

    # Student cannot log in with roll number when real password is set
    r4 = client.post("/api/auth/login", json={"username": "25cs001", "password": "25cs001"})
    assert r4.status_code == 401

    # Real password works
    tok = login_as("admin", "AdminPass123")
    assert tok


def test_jwt_secret_not_public_and_forged_token_rejected(client):
    """Issue #3: Hardcoded public JWT key is removed and forged tokens are rejected."""
    assert auth.SECRET_KEY != "super-secret-visiontrack-key-change-in-production"
    assert len(auth.SECRET_KEY) >= 32

    forged = jwt.encode(
        {"sub": "admin", "role": "admin", "name": "Forged", "tv": 1},
        "super-secret-visiontrack-key-change-in-production",
        algorithm="HS256",
    )
    res = client.get("/api/stats", headers={"Authorization": f"Bearer {forged}"})
    assert res.status_code == 401


def test_face_photos_require_auth_and_rbac(client, isolated_env, login_as):
    """Issue #4: Student face photos require authentication & RBAC, and /faces static mount is gone."""
    # Create a real JPEG face thumbnail for 25CS001
    roll_dir = os.path.join(isolated_env["faces_dir"], "25CS001")
    os.makedirs(roll_dir, exist_ok=True)
    img = np.full((64, 64, 3), 120, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    with open(os.path.join(roll_dir, "0.jpg"), "wb") as f:
        f.write(buf.tobytes())

    # Old unauthenticated static /faces mount must NOT serve the photo
    r_old = client.get("/faces/25CS001/0.jpg")
    assert r_old.status_code in (401, 403, 404)

    # New endpoint requires auth
    assert client.get("/api/faces/25CS001/0.jpg").status_code == 401

    # Unmapped teacher is denied
    t_unmapped = login_as("teacher_unmapped", "TeachPass123")
    assert client.get("/api/faces/25CS001/0.jpg", headers={"Authorization": f"Bearer {t_unmapped}"}).status_code == 403

    # Another student is denied
    s_other = login_as("25ec001", "StudentPass2")
    assert client.get("/api/faces/25CS001/0.jpg", headers={"Authorization": f"Bearer {s_other}"}).status_code == 403

    # Admin, mapped teacher, and the student themselves are allowed
    t_admin = login_as("admin", "AdminPass123")
    t_cse = login_as("teacher_cse", "TeachPass456")
    s_own = login_as("25cs001", "StudentPass1")
    for tok in (t_admin, t_cse, s_own):
        r = client.get("/api/faces/25CS001/0.jpg", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("image/jpeg")

    # Path traversal rejected
    assert client.get("/api/faces/..%2Fdatabase/attendance.db", headers={"Authorization": f"Bearer {t_admin}"}).status_code in (400, 404)


def test_camera_feeds_require_auth(client, login_as):
    """Issue #5: /video_feed and /enrollment_feed require authentication and proper role."""
    assert client.get("/video_feed").status_code == 401
    assert client.get("/enrollment_feed").status_code == 401

    s_tok = login_as("25cs001", "StudentPass1")
    assert client.get("/video_feed", headers={"Authorization": f"Bearer {s_tok}"}).status_code == 403
    assert client.get("/enrollment_feed", headers={"Authorization": f"Bearer {s_tok}"}).status_code == 403

    t_tok = login_as("teacher_cse", "TeachPass456")
    # Enrollment feed is admin-only
    assert client.get("/enrollment_feed", headers={"Authorization": f"Bearer {t_tok}"}).status_code == 403


def test_backup_restore_blocks_zip_slip_and_pickle_rce(client, isolated_env, login_as):
    """Issue #6: Backup restore rejects Zip Slip, .py overwrite, and .pkl pickle payloads."""
    admin_tok = login_as("admin", "AdminPass123")
    headers = {"Authorization": f"Bearer {admin_tok}"}

    # 1. Zip Slip attempt
    z1 = io.BytesIO()
    with zipfile.ZipFile(z1, "w") as zf:
        zf.writestr("../pwned.py", "print('rce')")
    z1.seek(0)
    r1 = client.post("/api/backup/restore", headers=headers, files={"file": ("evil.zip", z1, "application/zip")})
    assert r1.status_code == 400

    # 2. Disallowed Python file inside archive
    z2 = io.BytesIO()
    with zipfile.ZipFile(z2, "w") as zf:
        zf.writestr("fastapi_app.py", "print('overwritten')")
    z2.seek(0)
    r2 = client.post("/api/backup/restore", headers=headers, files={"file": ("evil2.zip", z2, "application/zip")})
    assert r2.status_code == 400

    # 3. Pickle file inside archive (blocked completely)
    z3 = io.BytesIO()
    with zipfile.ZipFile(z3, "w") as zf:
        zf.writestr("database/embeddings.pkl", b"cos\nsystem\n(S'echo pwn'\ntR.")
    z3.seek(0)
    r3 = client.post("/api/backup/restore", headers=headers, files={"file": ("pkl.zip", z3, "application/zip")})
    assert r3.status_code == 400

    # 4. Corrupt SQLite header rejected
    z4 = io.BytesIO()
    with zipfile.ZipFile(z4, "w") as zf:
        zf.writestr("database/attendance.db", b"NOT_A_SQLITE_FILE")
    z4.seek(0)
    r4 = client.post("/api/backup/restore", headers=headers, files={"file": ("bad_db.zip", z4, "application/zip")})
    assert r4.status_code == 400

    # 5. Valid safe JSON backup succeeds
    z_ok = io.BytesIO()
    valid_emb = {
        "25CS001": {
            "roll_no": "25CS001",
            "display_name": "Alice CSE",
            "embeddings": [[0.1] * 8],
            "num_samples": 1,
        }
    }
    img = np.full((32, 32, 3), 80, dtype=np.uint8)
    _, jpg = cv2.imencode(".jpg", img)
    with zipfile.ZipFile(z_ok, "w") as zf:
        zf.writestr("database/embeddings.json", json.dumps(valid_emb))
        zf.writestr("database/system_settings.json", json.dumps({"threshold": 0.53}))
        zf.writestr("faces/25CS001/0.jpg", jpg.tobytes())
    z_ok.seek(0)
    r_ok = client.post("/api/backup/restore", headers=headers, files={"file": ("valid.zip", z_ok, "application/zip")})
    assert r_ok.status_code == 200, r_ok.text


def test_login_rate_limiting_blocks_brute_force(client):
    """Issue #12: Repeated wrong passwords trigger HTTP 429 rate limit."""
    fastapi_app.reset_login_rate_limiter()
    for _ in range(5):
        r = client.post("/api/auth/login", json={"username": "admin", "password": "WrongPassword99"})
        assert r.status_code == 401

    blocked = client.post("/api/auth/login", json={"username": "admin", "password": "WrongPassword99"})
    assert blocked.status_code == 429
    assert "retry-after" in {k.lower() for k in blocked.headers.keys()}


def test_password_change_enforces_strength_and_revokes_old_token(client, login_as):
    """Issues #13 & #14: Weak passwords rejected; password change immediately revokes old JWT tokens."""
    old_token = login_as("admin", "AdminPass123")
    headers = {"Authorization": f"Bearer {old_token}"}

    # Weak passwords rejected
    for weak in ("1234", "short1", "onlyletters", "12345678"):
        r_weak = client.post(
            "/api/auth/change-password",
            headers=headers,
            json={"old_password": "AdminPass123", "new_password": weak},
        )
        assert r_weak.status_code == 400, f"Weak password '{weak}' should be rejected"

    # Strong password accepted and returns rotated token
    r_ok = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"old_password": "AdminPass123", "new_password": "NewStrongPass99"},
    )
    assert r_ok.status_code == 200
    new_token = r_ok.json().get("access_token")
    assert new_token and new_token != old_token

    # Old token is immediately revoked
    assert client.get("/api/stats", headers={"Authorization": f"Bearer {old_token}"}).status_code == 401
    # New rotated token works
    assert client.get("/api/stats", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200
    # Old password no longer logs in; username-as-password still fails
    assert client.post("/api/auth/login", json={"username": "admin", "password": "AdminPass123"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "admin"}).status_code == 401
    # New password logs in cleanly
    assert login_as("admin", "NewStrongPass99")


def test_fresh_install_generates_random_admin_password_not_admin123(tmp_path, monkeypatch):
    """Fresh install must NEVER seed admin123; must generate random password with must_change_password=True."""
    import config
    import models_sqlite
    from fastapi.testclient import TestClient

    fresh_dir = tmp_path / "fresh_db"
    fresh_dir.mkdir(parents=True, exist_ok=True)
    fresh_db = str(fresh_dir / "attendance.db")
    fresh_pw_file = str(fresh_dir / ".initial_admin_password")

    monkeypatch.delenv("ADMIN_INITIAL_PASSWORD", raising=False)
    monkeypatch.setattr(config, "DB_FILE", fresh_db)
    monkeypatch.setattr(config, "INITIAL_ADMIN_PASSWORD_FILE", fresh_pw_file)
    monkeypatch.setattr(models_sqlite, "DB_FILE", fresh_db)
    monkeypatch.setattr(fastapi_app, "DB_FILE", fresh_db)
    monkeypatch.setattr(fastapi_app, "warmup_arcface", lambda: None)
    import liveness
    monkeypatch.setattr(liveness, "warmup_liveness", lambda: None)

    models_sqlite.init_db()
    fastapi_app.reset_login_rate_limiter()

    assert os.path.isfile(fresh_pw_file)
    generated_pwd = open(fresh_pw_file, "r", encoding="utf-8").read().strip()
    assert generated_pwd != "admin123"
    assert len(generated_pwd) >= 12

    with TestClient(fastapi_app.app) as c:
        # admin123 must fail
        assert c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).status_code == 401
        # Generated random password logs in and flags must_change_password
        r_ok = c.post("/api/auth/login", json={"username": "admin", "password": generated_pwd})
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert body["user"]["must_change_password"] is True
        tok = body["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # Server MUST block all normal endpoints (teachers, backup, stats) until password is changed
        assert c.get("/api/teachers", headers=hdr).status_code == 403
        assert c.get("/api/backup/download", headers=hdr).status_code == 403
        assert c.get("/api/stats", headers=hdr).status_code == 403

        # After changing password, must_change_password clears, bootstrap file is deleted, and API unlocks
        r_chg = c.post(
            "/api/auth/change-password",
            headers=hdr,
            json={"old_password": generated_pwd, "new_password": "CustomAdminPass99"},
        )
        assert r_chg.status_code == 200
        assert not os.path.exists(fresh_pw_file)
        new_tok = r_chg.json()["access_token"]
        assert c.get("/api/teachers", headers={"Authorization": f"Bearer {new_tok}"}).status_code == 200

        r_login2 = c.post("/api/auth/login", json={"username": "admin", "password": "CustomAdminPass99"})
        assert r_login2.status_code == 200
        assert r_login2.json()["user"]["must_change_password"] is False


def test_new_student_gets_random_password_not_roll_number(client):
    """Newly created students must NOT have their roll number as password."""
    import models_sqlite

    models_sqlite.add_student(
        "25CS777", "Charlie Random", "charlie@test.edu", "CSE", "1st Year", "2025-2026",
        course="B.Tech", initial_password="VtStuRandom99",
    )
    # Roll number as password must fail
    assert client.post("/api/auth/login", json={"username": "25cs777", "password": "25CS777"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "25cs777", "password": "25cs777"}).status_code == 401
    # Clean-name duplicate user account must not exist
    assert models_sqlite.get_user("charlierandom") is None
    # Assigned random initial password logs in with must_change_password=True
    r_ok = client.post("/api/auth/login", json={"username": "25cs777", "password": "VtStuRandom99"})
    assert r_ok.status_code == 200
    assert r_ok.json()["user"]["must_change_password"] is True
    # Blocked from /api/stats until password is changed
    stu_tok = r_ok.json()["access_token"]
    assert client.get("/api/stats", headers={"Authorization": f"Bearer {stu_tok}"}).status_code == 403


def test_admin_can_reset_student_password_and_revoke_old_sessions(client, login_as):
    """Admin can reset a student's password, revoking old tokens and enforcing password change on next login."""
    old_stu_tok = login_as("25cs001", "StudentPass1")
    assert client.get("/api/stats", headers={"Authorization": f"Bearer {old_stu_tok}"}).status_code == 200

    # Non-admin cannot reset student password
    cse_tok = login_as("teacher_cse", "TeachPass456")
    assert client.post("/api/students/25CS001/reset-password", headers={"Authorization": f"Bearer {cse_tok}"}).status_code == 403

    # Admin resets password -> returns new temporary password and revokes old student token
    admin_tok = login_as("admin", "AdminPass123")
    r_rst = client.post("/api/students/25CS001/reset-password", headers={"Authorization": f"Bearer {admin_tok}"})
    assert r_rst.status_code == 200
    temp_pwd = r_rst.json()["initial_password"]
    assert temp_pwd and temp_pwd != "25CS001"

    assert client.get("/api/stats", headers={"Authorization": f"Bearer {old_stu_tok}"}).status_code == 401
    r_login = client.post("/api/auth/login", json={"username": "25cs001", "password": temp_pwd})
    assert r_login.status_code == 200
    assert r_login.json()["user"]["must_change_password"] is True


def test_corrupt_sqlite_with_valid_header_rejected_without_breaking_app(client, login_as):
    """Corrupt DB file with valid 16-byte SQLite header must fail PRAGMA integrity_check and leave live DB intact."""
    admin_tok = login_as("admin", "AdminPass123")
    headers = {"Authorization": f"Bearer {admin_tok}"}

    z_corrupt = io.BytesIO()
    garbage_db = b"SQLite format 3\x00" + os.urandom(4096)
    with zipfile.ZipFile(z_corrupt, "w") as zf:
        zf.writestr("database/attendance.db", garbage_db)
    z_corrupt.seek(0)

    r_bad = client.post("/api/backup/restore", headers=headers, files={"file": ("corrupt.zip", z_corrupt, "application/zip")})
    assert r_bad.status_code == 400

    # Live database must still work cleanly (no 500 error)
    r_login = client.post("/api/auth/login", json={"username": "admin", "password": "AdminPass123"})
    assert r_login.status_code == 200


def test_rate_limit_is_per_account_and_does_not_lock_out_campus_wifi_ip(client, login_as):
    """20 failed logins on unrelated accounts from the same NAT/campus IP must NOT block a legitimate user."""
    fastapi_app.reset_login_rate_limiter()
    for i in range(20):
        r = client.post("/api/auth/login", json={"username": f"typo_user_{i}", "password": "WrongPassword1"})
        assert r.status_code == 401

    # Legitimate user sharing the same IP can still log in cleanly
    tok = login_as("teacher_cse", "TeachPass456")
    assert tok

    # Targeted brute-force against a single account still locks ONLY that account after 5 failures
    for _ in range(5):
        assert client.post("/api/auth/login", json={"username": "admin", "password": "WrongPassword1"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "WrongPassword1"}).status_code == 429
    # Meanwhile another user on the same IP is STILL unaffected
    assert login_as("25cs001", "StudentPass1")

