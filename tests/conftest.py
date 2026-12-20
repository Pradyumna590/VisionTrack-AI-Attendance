"""
tests/conftest.py — Isolated test fixtures for VisionTrack Security & Functional Test Suite.
Uses temporary directories for SQLite DB, face photos, embeddings.json, and system_settings.json
so running pytest NEVER touches or modifies the user's real local database.
"""
import json
import os
import sys
import pytest
from fastapi.testclient import TestClient

# Ensure VisionTrack_Project root is importable
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
import models_sqlite
import face_db
import fastapi_app
from auth import get_password_hash


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    """Provide a completely isolated SQLite DB, faces dir, embeddings.json, and settings file."""
    db_dir = tmp_path / "database"
    faces_dir = tmp_path / "faces"
    backup_dir = db_dir / "backups"
    export_dir = tmp_path / "exports"
    db_dir.mkdir(parents=True, exist_ok=True)
    faces_dir.mkdir(parents=True, exist_ok=True)
    backup_dir.mkdir(parents=True, exist_ok=True)
    export_dir.mkdir(parents=True, exist_ok=True)

    db_file = str(db_dir / "attendance.db")
    emb_json = str(db_dir / "embeddings.json")
    emb_pkl = str(db_dir / "embeddings.pkl")
    settings_file = str(db_dir / "system_settings.json")
    init_admin_pw_file = str(db_dir / ".initial_admin_password")

    with open(emb_json, "w", encoding="utf-8") as f:
        json.dump({}, f)
    with open(settings_file, "w", encoding="utf-8") as f:
        json.dump(config.DEFAULT_SETTINGS, f)

    monkeypatch.setattr(config, "DATABASE_DIR", str(db_dir))
    monkeypatch.setattr(config, "BACKUP_DIR", str(backup_dir))
    monkeypatch.setattr(config, "FACES_DIR", str(faces_dir))
    monkeypatch.setattr(config, "DB_FILE", db_file)
    monkeypatch.setattr(config, "FACE_DB_JSON_PATH", emb_json)
    monkeypatch.setattr(config, "FACE_DB_PATH", emb_pkl)
    monkeypatch.setattr(config, "SETTINGS_FILE", settings_file)
    monkeypatch.setattr(config, "INITIAL_ADMIN_PASSWORD_FILE", init_admin_pw_file)
    monkeypatch.setattr(config, "EXPORT_DIR", str(export_dir))

    monkeypatch.setattr(models_sqlite, "DB_FILE", db_file)
    monkeypatch.setattr(models_sqlite, "EXPORT_DIR", str(export_dir))
    monkeypatch.setattr(face_db, "FACE_DB_JSON_PATH", emb_json)
    monkeypatch.setattr(face_db, "FACE_DB_PATH", emb_pkl)
    import enroll
    monkeypatch.setattr(enroll, "FACES_DIR", str(faces_dir))

    monkeypatch.setattr(fastapi_app, "DATABASE_DIR", str(db_dir))
    monkeypatch.setattr(fastapi_app, "FACES_DIR", str(faces_dir))
    monkeypatch.setattr(fastapi_app, "DB_FILE", db_file)
    monkeypatch.setattr(fastapi_app, "FACE_DB_JSON_PATH", emb_json)
    monkeypatch.setattr(fastapi_app, "SETTINGS_FILE", settings_file)

    # Prevent lifespan from warming up heavy ML models during fast API unit tests
    monkeypatch.setattr(fastapi_app, "warmup_arcface", lambda: None)
    import liveness
    monkeypatch.setattr(liveness, "warmup_liveness", lambda: None)

    models_sqlite.init_db()
    fastapi_app.reset_login_rate_limiter()
    with fastapi_app._lock:
        fastapi_app._state["active_session_id"] = None
        fastapi_app._state["db"] = {}
        fastapi_app._state["last_marked"] = {}
        fastapi_app._state["cam"] = None

    # Seed clean test entities (update pre-seeded admin password for deterministic tests)
    models_sqlite.update_user("admin", {"password_hash": get_password_hash("AdminPass123"), "name": "System Admin", "must_change_password": 0})
    models_sqlite.add_user("teacher_unmapped", get_password_hash("TeachPass123"), "teacher", "Unmapped Faculty")
    models_sqlite.add_user(
        "teacher_cse",
        get_password_hash("TeachPass456"),
        "teacher",
        "Prof. CSE",
        subjects=["CS101"],
        classes=[{"dept": "CSE", "year": "1st Year", "academic_year": "2025-2026"}],
    )

    models_sqlite.add_subject("CS101", "Data Structures", "CSE")
    models_sqlite.add_subject("EC101", "Digital Electronics", "ECE")
    models_sqlite.add_section("CSE", "1st Year", "2025-2026", ["CS101"], course="B.Tech")
    models_sqlite.add_section("ECE", "1st Year", "2025-2026", ["EC101"], course="B.Tech")

    models_sqlite.add_student("25CS001", "Alice CSE", "alice@test.edu", "CSE", "1st Year", "2025-2026", course="B.Tech")
    if not models_sqlite.add_user("25cs001", get_password_hash("StudentPass1"), "student", "Alice CSE", reference_id="25CS001"):
        models_sqlite.update_user("25cs001", {"password_hash": get_password_hash("StudentPass1"), "must_change_password": 0})
    models_sqlite.update_user("25CS001", {"password_hash": get_password_hash("StudentPass1"), "must_change_password": 0})

    models_sqlite.add_student("25EC001", "Bob ECE", "bob@test.edu", "ECE", "1st Year", "2025-2026", course="B.Tech")
    if not models_sqlite.add_user("25ec001", get_password_hash("StudentPass2"), "student", "Bob ECE", reference_id="25EC001"):
        models_sqlite.update_user("25ec001", {"password_hash": get_password_hash("StudentPass2"), "must_change_password": 0})
    models_sqlite.update_user("25EC001", {"password_hash": get_password_hash("StudentPass2"), "must_change_password": 0})

    return {
        "tmp_path": tmp_path,
        "db_file": db_file,
        "faces_dir": str(faces_dir),
        "emb_json": emb_json,
        "settings_file": settings_file,
    }


@pytest.fixture()
def client(isolated_env):
    with TestClient(fastapi_app.app) as c:
        yield c


@pytest.fixture()
def login_as(client):
    def _login(username: str, password: str) -> str:
        res = client.post("/api/auth/login", json={"username": username, "password": password})
        assert res.status_code == 200, f"Login failed for {username}: {res.text}"
        return res.json()["access_token"]
    return _login
