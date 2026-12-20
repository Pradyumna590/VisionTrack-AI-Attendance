# VisionTrack AI — Facial Recognition Attendance System

Full-stack AI-powered college attendance management system built with **FastAPI**, **React (Vite)**, **OpenCV YuNet**, **ArcFace**, and **Silent-Face-Anti-Spoofing (MiniFASNetV2 + MiniFASNetV1SE)**.

---

## Key Features

- **Zero Ghost-Box Face Detection:** OpenCV **YuNet** neural face detector (`score_threshold=0.78`) — bounding boxes only appear when a real person is on screen.
- **Fail-Closed Neural Anti-Spoofing (Live & Enrollment):** Dual-scale **MiniFASNetV2 (2.7x) + MiniFASNetV1SE (4.0x)** CNN ensemble + physical bezel/glare/moiré checks block phone screens, tablets, and printed photos during both **live attendance** and **student enrollment**. If the neural anti-spoofing engine is unavailable, liveness checks **fail closed** instead of approving unverified frames.
- **Strict Class / Section / Year / Batch & Subject Isolation:** Enforces exact matching on **Course + Department/Section + Year (UG/PG) + Academic Year** plus section-to-subject mappings across both the live camera HUD and SQLite database layer; students from other classes are clearly flagged as **`NOT THIS CLASS / OTHER CLASS`** and never marked.
- **Live Session Command Center:** Real-time **Present / Late / Still Absent** cohort roster with 1-click manual mark, **Security Alerts** audit log (spoof + wrong-class attempts), **Sound On / Muted** toggle, **Auto-Stop** idle protection, **Per-Face Multi-Student Tracking**, and a **Session End Summary** with 1-click CSV export.
- **Cryptographically Signed PDF Transcripts:** Official attendance transcripts embed an **HMAC-SHA256 signed QR verification URL** verifiable at `GET /api/reports/verify?token=...` (HTML & JSON).
- **Hardened Authentication & Scoped RBAC:**
  - **Admin:** Full institutional management (Students + Browser Face Enrollment, Faculty & Class/Subject Mappings, Subjects, Sections, Metadata, Live Session, Manual Attendance, Timetables, Analytics + Defaulter Hub, Logs, CSV/Excel/Summary Exports, PDF Transcripts, Settings, Validated ZIP Backup/Restore).
  - **Faculty:** Scoped strictly to assigned classes and subjects across student views/edits, live sessions, rosters, manual attendance, defaulters, incidents, logs, exports, and PDF reports. Permanent student deletion is restricted to Admins.
  - **Student:** Personal Dashboard, Notice Board with read tracking, Class Schedule, Subject-wise Attendance, Check-in History, Calendar, and HMAC-SHA256 Verified PDF Transcripts.

---

## Security & Privacy Architecture

- **No Hardcoded Public Secret:** JWT signing keys load from `JWT_SECRET_KEY` (or `.env`); if unset, a unique 256-bit secret is auto-generated locally in gitignored `database/.jwt_secret`.
- **Strict Password Verification & Campus-Safe Rate Limiting:** Constant-time PBKDF2-HMAC-SHA256 password verification (`hmac.compare_digest`), per-account sliding-window login rate limiting (`429 Too Many Requests` after 5 failed attempts on a target account so shared campus Wi-Fi NAT IPs aren't locked out), password complexity enforcement (`>= 8` chars with letter & number), random strong initial passwords for fresh installs & newly enrolled users (with first-login password change prompt), and immediate JWT revocation via `token_version` whenever a password is changed.
- **Protected Media & Camera Streams:** Student face thumbnails (`/api/faces/{roll_no}/{filename}`) and live camera streams (`/video_feed`, `/enrollment_feed`) require valid authentication and role/class authorization.
- **Safe JSON Embeddings & Integrity-Checked Backups:** Face embeddings are stored in validated JSON (`database/embeddings.json`) instead of unsafe `pickle` files. Backup restore strictly allowlists and validates each ZIP member — including running SQLite `PRAGMA integrity_check` and required schema checks before replacing the live DB, JSON embedding schema validation, and image decoding — to prevent Zip Slip, corrupt DB overwrites, and deserialization RCE.
- **Server-Enforced Recognition Policy:** The canonical ArcFace cosine-distance threshold (`0.53`, configurable by Admin in Settings) and anti-spoofing toggle are enforced solely on the server; per-request client overrides are ignored.
- **Biometric Data & Deletion Notice:** Face images (`faces/`) and embeddings (`database/embeddings.json`) are stored locally on disk unencrypted by default and excluded from Git. Deleting a student via Admin Management permanently removes their SQLite record, login credentials, face embeddings, and thumbnail directory. For production deployments, run behind HTTPS, enable disk-level encryption, and collect institutional student consent prior to enrollment.

---

## Known Limitations

- **Single Active Session at a Time:** The current backend tracks one global active live session (`active_session_id`) per server instance; running concurrent classrooms requires separate backend instances or future multi-session partitioning.
- **Recognition & Spoof Accuracy:** Accuracy has not been formally benchmarked on an institutional dataset in this repo and depends on camera resolution, front-facing lighting, and enrollment photo quality. ArcFace cosine threshold defaults to `0.53` (tunable in Admin Settings).

---

## Project Structure

```text
VisionTrack_Project/
├── fastapi_app.py            # FastAPI backend & REST APIs (serves static/ frontend)
├── detect.py                 # OpenCV YuNet neural face detector (+ Haar fallback)
├── liveness.py               # Fail-closed MiniFASNetV2 + MiniFASNetV1SE anti-spoofing
├── recognize.py              # ArcFace embedding extraction & recognition pipeline
├── enroll.py                 # Liveness-gated student face enrollment
├── face_db.py                # JSON embeddings store & vectorized cosine matcher
├── models.py                 # Storage router (SQLite local / optional Firebase)
├── models_sqlite.py          # SQLite schema, cohort & subject-mapping checks, audit logs
├── pdf_generator.py          # ReportLab PDF transcript & HMAC-SHA256 QR generator
├── auth.py                   # PBKDF2 hashing, JWT tokens, token revocation & HMAC QR signing
├── config.py                 # Paths, canonical threshold (0.53), settings & auto-backup
├── tests/                    # Automated pytest security, RBAC, liveness & QR test suite
├── .github/workflows/ci.yml  # GitHub Actions CI (syntax check, pytest, React build)
├── Dockerfile                # Multi-stage container build (Vite + FastAPI)
├── start_app.bat             # One-click Windows launcher
├── requirements.txt          # Python dependencies
├── .env.example              # Environment variable template
├── next_frontend/            # React 19 + Vite frontend source
├── static/                   # Pre-built production frontend served by FastAPI
└── database/                 # Auto-created SQLite DB, embeddings & YuNet ONNX model
```

---

## Quick Start

### 1. Local Python Setup
```bash
pip install -r requirements.txt
```
Copy `.env.example` to `.env` and set a strong `JWT_SECRET_KEY` before deploying.

Run the server:
```bash
python fastapi_app.py
```
Open **http://127.0.0.1:8000** in your browser.
On a fresh database, VisionTrack generates a random strong initial password for `admin` (printed once to the console and saved to gitignored `database/.initial_admin_password`, or set via `ADMIN_INITIAL_PASSWORD`) and prompts for a password change on first sign-in. Newly enrolled students and faculty also receive one-time random strong initial passwords rather than roll numbers or usernames.

### 2. Docker Deployment
```bash
docker build -t visiontrack-ai .
docker run -p 8000:8000 -e JWT_SECRET_KEY="$(openssl rand -hex 32)" visiontrack-ai
```

### 3. Running Automated Tests
```bash
pytest -v
```
Tests run against a fully isolated temporary SQLite database and never modify your local `database/attendance.db`.

### 4. Rebuilding the Frontend (Optional, for UI edits)
```bash
cd next_frontend
npm install
npm run build
```
Then copy `next_frontend/dist/*` into `static/`.

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend API | FastAPI + Uvicorn (Python 3.10+) |
| Frontend UI | React 19 + Vite + Recharts + Lucide Icons |
| Face Detection | OpenCV YuNet ONNX (`cv2.FaceDetectorYN`) |
| Face Recognition | ArcFace (via DeepFace / TensorFlow) |
| Anti-Spoofing | Silent-Face-Anti-Spoofing (`MiniFASNetV2` + `MiniFASNetV1SE` via PyTorch) |
| Database | SQLite (WAL mode) + optional Firebase Firestore |
| Reporting & Verification | ReportLab PDF + HMAC-SHA256 Signed QR + OpenPyXL Excel + CSV |
| Testing & CI | Pytest + FastAPI TestClient + GitHub Actions + Docker |
