"""
tests/test_rbac_and_isolation.py — Verifies fixes for Issues #7, #10, and #18.
"""
import base64
import cv2
import numpy as np

import models_sqlite
import fastapi_app


def _make_blank_b64_image() -> str:
    img = np.zeros((120, 120, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def test_unmapped_teacher_cannot_access_other_classes_or_sessions(client, login_as):
    """Issue #7: A teacher with no mapped classes cannot view/edit/delete students, mark attendance, or stop sessions."""
    admin_tok = login_as("admin", "AdminPass123")
    unmapped_tok = login_as("teacher_unmapped", "TeachPass123")
    cse_tok = login_as("teacher_cse", "TeachPass456")

    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}
    unmapped_hdr = {"Authorization": f"Bearer {unmapped_tok}"}
    cse_hdr = {"Authorization": f"Bearer {cse_tok}"}

    # Start a CSE session as mapped teacher_cse
    subjects = client.get("/api/subjects", headers=admin_hdr).json()
    cs101 = next(s for s in subjects if s["code"] == "CS101")
    ec101 = next(s for s in subjects if s["code"] == "EC101")

    r_start = client.post(
        "/api/session/start",
        headers=cse_hdr,
        json={
            "subject_id": cs101["id"],
            "faculty": "Prof. CSE",
            "course": "B.Tech",
            "department": "CSE",
            "year": "1st Year",
            "academic_year": "2025-2026",
        },
    )
    assert r_start.status_code == 200, r_start.text
    sid = r_start.json()["session_id"]

    # Unmapped teacher gets 0 students in stats
    stats_unmapped = client.get("/api/stats", headers=unmapped_hdr).json()
    assert stats_unmapped["total"] == 0
    assert stats_unmapped["students"] == []

    # Unmapped teacher cannot view, edit, delete, get history/calendar/PDF, or notify student 25CS001
    assert client.get("/api/students/25CS001", headers=unmapped_hdr).status_code == 403
    assert client.put(
        "/api/students/25CS001",
        headers=unmapped_hdr,
        json={"name": "Hacked", "department": "CSE", "year": "1st Year", "academic_year": "2025-2026"},
    ).status_code == 403
    assert client.delete("/api/students/25CS001", headers=unmapped_hdr).status_code == 403
    assert client.get("/api/students/25CS001/history", headers=unmapped_hdr).status_code == 403
    assert client.get("/api/students/25CS001/calendar?month=2026-01", headers=unmapped_hdr).status_code == 403
    assert client.get("/api/reports/pdf?roll_no=25CS001", headers=unmapped_hdr).status_code == 403
    assert client.post("/api/defaulters/notify", headers=unmapped_hdr, json={"roll_no": "25CS001"}).status_code == 403

    # Unmapped teacher cannot mark attendance, inspect roster, or stop another faculty's session
    assert client.post(
        "/api/attendance/manual",
        headers=unmapped_hdr,
        json={"roll_no": "25CS001", "session_id": sid},
    ).status_code == 403
    assert client.get(f"/api/session/{sid}/roster", headers=unmapped_hdr).status_code == 403
    assert client.post("/api/session/stop", headers=unmapped_hdr).status_code == 403

    # Mapped CSE teacher cannot access ECE student (25EC001) or start an ECE session
    assert client.get("/api/students/25EC001", headers=cse_hdr).status_code == 403
    assert client.post(
        "/api/session/start",
        headers=cse_hdr,
        json={
            "subject_id": ec101["id"],
            "department": "ECE",
            "year": "1st Year",
            "academic_year": "2025-2026",
        },
    ).status_code == 403
    # Mapped CSE teacher STILL cannot permanently delete students (admin-only)
    assert client.delete("/api/students/25CS001", headers=cse_hdr).status_code == 403

    # Mapped CSE teacher CAN access own student, mark manual attendance, view roster, and stop own session
    assert client.get("/api/students/25CS001", headers=cse_hdr).status_code == 200
    assert client.post(
        "/api/attendance/manual",
        headers=cse_hdr,
        json={"roll_no": "25CS001", "session_id": sid},
    ).status_code == 200
    assert client.get(f"/api/session/{sid}/roster", headers=cse_hdr).status_code == 200
    assert client.post("/api/session/stop", headers=cse_hdr).status_code == 200


def test_client_frame_cannot_override_antispoofing_or_threshold(client, monkeypatch, login_as):
    """Issue #10: Client requests cannot disable anti_spoofing or weaken threshold per request."""
    admin_tok = login_as("admin", "AdminPass123")
    headers = {"Authorization": f"Bearer {admin_tok}"}

    captured = {}

    def fake_recognize(frame, db, threshold=None, anti_spoofing=None, strictness=None):
        captured["threshold"] = threshold
        captured["anti_spoofing"] = anti_spoofing
        return []

    monkeypatch.setattr(fastapi_app, "recognize_single_frame", fake_recognize)

    # Attempt to turn off anti-spoofing and pass permissive threshold=0.95
    r = client.post(
        "/api/session/client-frame",
        headers=headers,
        json={
            "image": _make_blank_b64_image(),
            "anti_spoofing": False,
            "threshold": 0.95,
        },
    )
    assert r.status_code == 200
    assert captured["anti_spoofing"] is True
    assert captured["threshold"] == 0.53


def test_mark_attendance_enforces_cohort_and_subject_mapping(isolated_env):
    """Issue #18: Subject-mapping and class-cohort checks are genuinely enforced in mark_attendance()."""
    subjects = models_sqlite.get_all_subjects()
    cs101 = next(s for s in subjects if s["code"] == "CS101")
    ec101 = next(s for s in subjects if s["code"] == "EC101")

    # 1. Valid CSE session for CS101 -> Alice CSE allowed, Bob ECE rejected as wrong_class
    sid_cse = models_sqlite.create_session(
        subject_id=cs101["id"], faculty="Prof. CSE",
        department="CSE", year="1st Year", academic_year="2025-2026", course="B.Tech"
    )
    assert models_sqlite.mark_attendance("25EC001", sid_cse) == "wrong_class"
    assert models_sqlite.mark_attendance("25CS001", sid_cse) == "marked"
    assert models_sqlite.mark_attendance("25CS001", sid_cse) == "duplicate"

    # 2. CSE class session created with EC101 (NOT mapped to CSE 1st Year section) -> rejected as unmapped_subject
    sid_unmapped = models_sqlite.create_session(
        subject_id=ec101["id"], faculty="Admin",
        department="CSE", year="1st Year", academic_year="2025-2026", course="B.Tech"
    )
    assert models_sqlite.mark_attendance("25CS001", sid_unmapped, force=False) == "unmapped_subject"
