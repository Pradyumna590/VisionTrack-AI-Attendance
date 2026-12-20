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
