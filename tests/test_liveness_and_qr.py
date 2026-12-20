"""
tests/test_liveness_and_qr.py — Verifies fixes for Issues #8, #9, #11, and #17.
"""
import numpy as np

import auth
import config
import enroll
import liveness
from pdf_generator import create_attendance_pdf


def test_liveness_fails_closed_when_neural_model_unavailable(monkeypatch):
    """Issue #9: Anti-spoofing must fail closed (never approve random noise) when MiniFASNet is unavailable."""
    monkeypatch.setattr(liveness, "_get_fasnet", lambda: None)

    rng = np.random.default_rng(42)
    noise_frame = rng.integers(0, 256, size=(240, 240, 3), dtype=np.uint8)
    noise_crop = noise_frame[40:180, 40:180]

    res = liveness.check_face_liveness(
        noise_crop,
        strictness="medium",
        full_frame=noise_frame,
        face_box=[40, 40, 140, 140],
    )
    assert res["is_live"] is False
    assert res["score"] == 0.0
    assert "fail-closed" in res["reason"].lower()

    # Secondary texture & color metrics should also rate pure random noise very low
    _, tex_score = liveness.calculate_texture_variance(noise_crop)
    assert tex_score <= 0.15


def test_enrollment_rejects_spoof_photos(isolated_env, monkeypatch):
    """Issue #11: Enrollment runs liveness check and rejects photo/screen spoofs."""
    fake_frame = np.full((240, 240, 3), 128, dtype=np.uint8)

    monkeypatch.setattr(enroll, "detect_faces", lambda img: [{"box": [50, 50, 100, 100], "confidence": 0.99}])
    monkeypatch.setattr(
        enroll,
        "check_face_liveness",
        lambda crop, strictness="medium", full_frame=None, face_box=None: {
            "is_live": False,
            "score": 0.08,
            "reason": "Photo / Phone Screen Detected",
        },
    )

    status_code, message = enroll.enroll_student_from_images(
        name="Spoof Attempt",
        roll_no="25CS999",
        image_list=[fake_frame, fake_frame],
        force=False,
    )
    assert status_code == "failed"
    assert "liveness" in message.lower() or "spoof" in message.lower()


def test_enrollment_respects_liveness_strictness_setting(isolated_env, monkeypatch):
    """Enrollment must read 'liveness_strictness' (not 'spoof_strictness') from settings."""
    config.save_settings({"anti_spoofing": True, "liveness_strictness": "high"})
    fake_frame = np.full((240, 240, 3), 128, dtype=np.uint8)
    observed = {}

    monkeypatch.setattr(enroll, "detect_faces", lambda img: [{"box": [50, 50, 100, 100], "confidence": 0.99}])

    def spy_liveness(crop, strictness="medium", full_frame=None, face_box=None):
        observed["strictness"] = strictness
        return {"is_live": False, "score": 0.1, "reason": "Spoof"}

    monkeypatch.setattr(enroll, "check_face_liveness", spy_liveness)
    enroll.enroll_student_from_images("Strict Test", "25CS888", [fake_frame], force=False)
    assert observed.get("strictness") == "high"


def test_qr_transcript_signing_and_verification_endpoint(client, isolated_env, login_as):
    """Issue #8: PDF transcripts use real HMAC-SHA256 tokens verified by /api/reports/verify."""
    claims = {
        "roll_no": "25CS001",
        "name": "Alice CSE",
        "dept": "CSE",
        "pct": 92.5,
        "att": 37,
        "tot": 40,
        "elig": True,
        "iat": "2026-12-20T00:00:00Z",
    }
    token = auth.sign_transcript_payload(claims)

    # Valid token verifies via JSON API and HTML webpage
    r_json = client.get(f"/api/reports/verify?token={token}&format=json")
    assert r_json.status_code == 200
    body = r_json.json()
    assert body["valid"] is True
    assert body["claims"]["roll_no"] == "25CS001"
    assert body["claims"]["pct"] == 92.5

    r_html = client.get(f"/api/reports/verify?token={token}")
    assert r_html.status_code == 200
    assert "AUTHENTIC HMAC-SHA256 VERIFIED" in r_html.text

    # Tampered payload or signature must fail verification
    tampered_token = token[:-4] + "AAAA"
    r_bad = client.get(f"/api/reports/verify?token={tampered_token}&format=json")
    assert r_bad.status_code == 400
    assert r_bad.json()["valid"] is False

    # PDF generation endpoint works end-to-end for authorized user
    admin_tok = login_as("admin", "AdminPass123")
    r_pdf = client.get("/api/reports/pdf?roll_no=25CS001", headers={"Authorization": f"Bearer {admin_tok}"})
    assert r_pdf.status_code == 200
    assert r_pdf.content.startswith(b"%PDF-")


def test_canonical_threshold_consistency():
    """Issue #17: Single canonical match threshold (0.53) is used across config defaults."""
    assert config.DEFAULT_THRESHOLD == 0.53
    assert config.DEFAULT_SETTINGS["threshold"] == 0.53
