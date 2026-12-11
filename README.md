# VisionTrack AI — Facial Recognition Attendance System

Full-stack AI-powered college attendance management system built with **FastAPI**, **React (Vite)**, **OpenCV YuNet**, **ArcFace**, and **Silent-Face-Anti-Spoofing (MiniFASNetV2 + MiniFASNetV1SE)**.

---

## Key Features

- **Zero Ghost-Box Face Detection:** OpenCV **YuNet** neural face detector (`score_threshold=0.78`) — bounding boxes only appear when a real person is on screen.
- **Neural Anti-Spoofing (Photo & Screen Defense):** Dual-scale **MiniFASNetV2 (2.7x) + MiniFASNetV1SE (4.0x)** CNN ensemble + physical bezel/glare/moiré checks block phone screens, tablets, and printed photos before identity matching runs.
- **Strict Class / Section / Year / Batch Isolation:** Enforces exact matching on **Course + Department/Section + Year (UG/PG) + Academic Year** across both the live camera HUD and SQLite database layer; students from other classes are clearly flagged as **`NOT THIS CLASS / OTHER CLASS`** and never marked.
- **Live Session Command Center:** Real-time **Present / Late / Still Absent** cohort roster with 1-click manual mark, **Security Alerts** audit log (spoof + wrong-class attempts), **Sound On / Muted** toggle, **Auto-Stop** idle protection, **Per-Face Multi-Student Tracking**, and a **Session End Summary** with 1-click CSV export.
- **Role-Based Portals (JWT + RBAC):**
  - **Admin:** Full management (Students + Browser Face Enrollment, Faculty & Class/Subject Mappings, Subjects, Sections, Metadata, Live Session, Manual Attendance, Timetables, Analytics + Defaulter Hub, Logs, CSV/Excel/Summary Exports, PDF Transcripts, Settings, ZIP Backup/Restore).
  - **Faculty:** Scoped strictly to assigned classes and subjects (Live Session, Manual Attendance, Timetables, Analytics, Defaulters -> real urgent Notice Board warnings, Logs, Exports, Reports).
  - **Student:** Personal Dashboard, Notice Board with read tracking, Class Schedule, Subject-wise Attendance, Check-in History, Calendar, and Official PDF Transcript with QR verification.

---

## Project Structure

```text
VisionTrack_Project/
├── fastapi_app.py            # FastAPI backend & REST APIs (serves static/ frontend)
├── detect.py                 # OpenCV YuNet neural face detector (+ Haar fallback)
├── liveness.py               # MiniFASNetV2 + MiniFASNetV1SE neural anti-spoofing
├── recognize.py              # ArcFace embedding extraction & recognition pipeline
├── enroll.py                 # Student face enrollment (browser & local USB camera)
├── face_db.py                # Vectorized BLAS cosine similarity face matcher
├── models.py                 # Storage router (SQLite local / optional Firebase)
├── models_sqlite.py          # SQLite schema, cohort matching, attendance & audit logs
├── pdf_generator.py          # ReportLab official PDF transcript & QR generator
├── auth.py                   # PBKDF2 password hashing & JWT authentication
├── config.py                 # Paths, defaults, JSON settings & auto-backup
├── start_app.bat             # One-click Windows launcher
├── requirements.txt          # Python dependencies
├── .env.example              # Environment variable template
├── next_frontend/            # React 19 + Vite frontend source
├── static/                   # Pre-built production frontend served by FastAPI
└── database/                 # Auto-created SQLite DB, embeddings & YuNet ONNX model
```

---

## Quick Start

### 1. Install Python Dependencies
```bash
pip install -r requirements.txt
```

### 2. (Optional) Configure Environment Variables
Copy `.env.example` to `.env` and set a strong `JWT_SECRET_KEY` before deploying to production.

### 3. Run the Application
- **Windows one-click:** Double-click `start_app.bat`
- **Command line:**
  ```bash
  python fastapi_app.py
  ```
- Open **http://127.0.0.1:8000** in your browser.
- Default initial admin login on a fresh database: `admin` / `admin123` *(change immediately via **Settings -> Change Password**)*.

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
| Reporting | ReportLab PDF + OpenPyXL Excel + CSV |
