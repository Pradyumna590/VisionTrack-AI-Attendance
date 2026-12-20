"""
reset_data.py — Data Reset Script for VisionTrack Attendance System
Clears all students, attendance logs, sessions, timetables, subjects, notices,
security incidents, and face embeddings, then cleanly re-seeds via init_db().
"""
import os
import json
import shutil
import sqlite3
from config import BASE_DIR, DATABASE_DIR, FACES_DIR, DB_FILE, FACE_DB_JSON_PATH


def reset_all_data():
    print("[RESET] Wiping face image files...")
    if os.path.exists(FACES_DIR):
        for item in os.listdir(FACES_DIR):
            item_path = os.path.join(FACES_DIR, item)
            try:
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path)
                else:
                    os.remove(item_path)
            except Exception as e:
                print(f"[RESET] Error deleting {item_path}: {e}")

    print("[RESET] Wiping face embeddings...")
    for ext in ["embeddings.pkl", "embeddings.json", "face_db.pkl", "face_db.json"]:
        p = os.path.join(DATABASE_DIR, ext)
        if os.path.exists(p):
            try:
                os.remove(p)
            except Exception as e:
                print(f"[RESET] Error removing {p}: {e}")

    try:
        os.makedirs(DATABASE_DIR, exist_ok=True)
        with open(FACE_DB_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump({}, f)
    except Exception as e:
        print(f"[RESET] Error initializing empty embeddings.json: {e}")

    print("[RESET] Clearing SQLite database tables...")
    if os.path.exists(DB_FILE):
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()

        tables = [
            "notice_reads", "notices", "security_incidents",
            "attendance", "sessions", "schedules", "sections",
            "subjects", "students", "users",
            "departments", "academic_years", "courses",
        ]
        for table in tables:
            try:
                cursor.execute(f"DELETE FROM {table}")
            except Exception as e:
                print(f"[RESET] Table {table} clear warning: {e}")

        try:
            cursor.execute("DELETE FROM sqlite_sequence")
        except Exception:
            pass

        conn.commit()
        conn.close()

    # Re-seed clean default admin, courses, departments, academic years, and curriculum
    from models import init_db
    init_db()

    print("[RESET] Wiping exported reports...")
    export_dir = os.path.join(BASE_DIR, "exports")
    if os.path.exists(export_dir):
        for item in os.listdir(export_dir):
            item_path = os.path.join(export_dir, item)
            try:
                if os.path.isfile(item_path):
                    os.remove(item_path)
            except Exception:
                pass

    print("[RESET] All data successfully reset!")


if __name__ == "__main__":
    reset_all_data()
