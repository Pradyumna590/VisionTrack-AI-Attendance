"""
face_db.py — Unified Safe Face Embedding Database
Uses pure JSON (database/embeddings.json) locally — completely immune to pickle RCE.
Performs safe one-time migration from legacy local embeddings.pkl if present.
Also supports optional Firebase Firestore when config.USE_FIREBASE=True.
"""
import json
import os
import numpy as np
from config import FACE_DB_JSON_PATH, FACE_DB_PATH, DATABASE_DIR, DEFAULT_THRESHOLD, load_settings, USE_FIREBASE

_cache = None
_cache_ts = 0
_CACHE_TTL = 30
_last_mtime = 0


def _firestore_load():
    """Load embeddings from Firestore `embeddings` collection."""
    from firebase_client import get_db
    db = get_db()
    result = {}
    for doc in db.collection("embeddings").stream():
        data = doc.to_dict()
        raw_embs = data.get("embeddings", [])
        data["embeddings"] = [
            np.array(e["data"] if isinstance(e, dict) else e, dtype=np.float32)
            for e in raw_embs if e
        ]
        if "embedding" in data and data["embedding"]:
            data["embedding"] = np.array(data["embedding"], dtype=np.float32)
        result[doc.id] = data
    return result


def _firestore_save(db_local):
    """Write all embeddings to Firestore."""
    from firebase_client import get_db
    db = get_db()
    for roll_no, data in db_local.items():
        serialized = dict(data)
        if "embeddings" in serialized:
            serialized["embeddings"] = [
                {"data": e.tolist() if hasattr(e, "tolist") else list(e)}
                for e in serialized["embeddings"]
            ]
        if "embedding" in serialized and serialized["embedding"] is not None:
            emb = serialized["embedding"]
            serialized["embedding"] = emb.tolist() if hasattr(emb, "tolist") else list(emb)
        db.collection("embeddings").document(roll_no).set(serialized)


def _serialize_db_to_json(db_local: dict) -> dict:
    """Convert numpy embedding arrays into pure JSON-safe dicts of float lists."""
    out = {}
    for roll_no, data in db_local.items():
        if not isinstance(data, dict):
            continue
        embs_raw = data.get("embeddings", [])
        embs_list = []
        for e in embs_raw:
            if e is not None:
                arr = np.array(e, dtype=np.float32).flatten()
                embs_list.append([round(float(x), 6) for x in arr])
        mean_emb = None
        if data.get("embedding") is not None:
            arr = np.array(data["embedding"], dtype=np.float32).flatten()
            mean_emb = [round(float(x), 6) for x in arr]
        elif embs_list:
            arr = np.mean(np.array(embs_list, dtype=np.float32), axis=0)
            mean_emb = [round(float(x), 6) for x in arr]
        out[str(roll_no)] = {
            "roll_no": str(data.get("roll_no", roll_no)),
            "display_name": str(data.get("display_name", roll_no)),
            "embeddings": embs_list,
            "embedding": mean_emb,
            "num_samples": len(embs_list),
        }
    return out


def _deserialize_db_from_json(raw: dict) -> dict:
    """Convert validated JSON dict into runtime numpy float32 embedding dict."""
    result = {}
    if not isinstance(raw, dict):
        return result
    for roll_no, data in raw.items():
        if not isinstance(data, dict):
            continue
        embs = []
        for e in data.get("embeddings", []):
            if isinstance(e, list) and len(e) > 0:
                embs.append(np.array(e, dtype=np.float32))
        mean_e = None
        if isinstance(data.get("embedding"), list) and len(data["embedding"]) > 0:
            mean_e = np.array(data["embedding"], dtype=np.float32)
        result[str(roll_no)] = {
            "roll_no": str(data.get("roll_no", roll_no)),
            "display_name": str(data.get("display_name", roll_no)),
            "embeddings": embs,
            "embedding": mean_e,
            "num_samples": len(embs),
        }
    return result


def validate_embeddings_json(raw: object) -> bool:
    """Strictly validate structure of an embeddings.json payload (e.g. during backup restore)."""
    if not isinstance(raw, dict):
        return False
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, dict):
            return False
        embs = v.get("embeddings", [])
        if not isinstance(embs, list):
            return False
        for vec in embs:
            if not isinstance(vec, list) or not all(isinstance(x, (int, float)) for x in vec):
                return False
    return True


def _migrate_legacy_pkl_once():
    """
    One-time local migration from legacy database/embeddings.pkl -> database/embeddings.json.
    Only runs locally when embeddings.json does not yet exist. Backup restore NEVER loads .pkl.
    """
    if os.path.exists(FACE_DB_JSON_PATH) or not os.path.exists(FACE_DB_PATH):
        return
    try:
        import pickle
        with open(FACE_DB_PATH, "rb") as f:
            legacy = pickle.load(f)
        if isinstance(legacy, dict):
            os.makedirs(DATABASE_DIR, exist_ok=True)
            with open(FACE_DB_JSON_PATH, "w", encoding="utf-8") as out_f:
                json.dump(_serialize_db_to_json(legacy), out_f)
            print(f"[face_db] Migrated {len(legacy)} enrolled face record(s) from embeddings.pkl -> safe embeddings.json")
    except Exception as e:
        print(f"[face_db] Legacy migration skipped: {e}")


def load_face_db(force_refresh=False):
    global _cache, _cache_ts, _last_mtime
    import time

    if not USE_FIREBASE:
        _migrate_legacy_pkl_once()

    mtime = os.path.getmtime(FACE_DB_JSON_PATH) if os.path.exists(FACE_DB_JSON_PATH) else 0

    if not force_refresh and _cache is not None and mtime == _last_mtime:
        return _cache

    _last_mtime = mtime
    if USE_FIREBASE:
        try:
            _cache = _firestore_load()
            _cache_ts = time.time()
            return _cache
        except Exception as e:
            print(f"[face_db] Firestore load failed: {e}. Falling back to local JSON.")

    if os.path.exists(FACE_DB_JSON_PATH):
        try:
            with open(FACE_DB_JSON_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            _cache = _deserialize_db_from_json(raw)
            _cache_ts = time.time()
            return _cache
        except Exception as e:
            print(f"[face_db] JSON load error: {e}")

    _cache = {}
    return _cache


def save_face_db(db_local):
    global _cache, _cache_ts, _last_mtime
    import time
    _cache = db_local
    _cache_ts = time.time()
    clear_matrix_cache()

    if USE_FIREBASE:
        try:
            _firestore_save(db_local)
            return
        except Exception as e:
            print(f"[face_db] Firestore save failed: {e}. Saving locally.")

    os.makedirs(DATABASE_DIR, exist_ok=True)
    tmp_path = FACE_DB_JSON_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(_serialize_db_to_json(db_local), f)
    os.replace(tmp_path, FACE_DB_JSON_PATH)
    _last_mtime = os.path.getmtime(FACE_DB_JSON_PATH)


def delete_face_entry(roll_no):
    global _cache
    clear_matrix_cache()
    db = load_face_db()
    if roll_no in db:
        del db[roll_no]
        save_face_db(db)
        if _cache and roll_no in _cache:
            del _cache[roll_no]
        if USE_FIREBASE:
            try:
                from firebase_client import get_db
                get_db().collection("embeddings").document(roll_no).delete()
            except Exception as e:
                print(f"[face_db] Firestore delete failed: {e}")
        return True
    return False


_matrix_cache = None
_matrix_keys_hash = None


def clear_matrix_cache():
    global _matrix_cache, _matrix_keys_hash
    _matrix_cache = None
    _matrix_keys_hash = None


def _get_db_matrix(db):
    global _matrix_cache, _matrix_keys_hash
    db_signature = tuple(
        (k, len(v.get("embeddings", [])) if isinstance(v, dict) and "embeddings" in v else 1)
        for k, v in sorted(db.items())
    )
    current_hash = hash(db_signature)
    if _matrix_cache is not None and _matrix_keys_hash == current_hash:
        return _matrix_cache

    vectors = []
    meta = []
    for roll_no, data in db.items():
        embs = data.get("embeddings", [])
        if not embs and "embedding" in data and data["embedding"] is not None:
            embs = [data["embedding"]]
        for e in embs:
            if e is not None:
                v = np.array(e, dtype=np.float32).flatten()
                norm = np.linalg.norm(v)
                if norm > 0:
                    vectors.append(v / norm)
                    meta.append((data.get("display_name", "Student"), roll_no))

    if len(vectors) == 0:
        _matrix_cache = (None, [])
        _matrix_keys_hash = current_hash
        return _matrix_cache

    _matrix_cache = (np.array(vectors, dtype=np.float32), meta)
    _matrix_keys_hash = current_hash
    return _matrix_cache


def match_face(query_embedding, db, threshold=None, return_diagnostics=False):
    """
    Match against all stored embeddings using vectorized BLAS matrix dot-product.
    """
    if threshold is None:
        threshold = float(load_settings().get("threshold", DEFAULT_THRESHOLD))

    if query_embedding is None or not db:
        if return_diagnostics:
            return {
                "name": "Unknown",
                "roll_no": None,
                "distance": 1.0,
                "second_name": None,
                "second_roll": None,
                "second_distance": 1.0
            }
        return "Unknown", None, 1.0

    try:
        matrix, meta = _get_db_matrix(db)
        if matrix is None or len(matrix) == 0:
            if return_diagnostics:
                return {
                    "name": "Unknown",
                    "roll_no": None,
                    "distance": 1.0,
                    "second_name": None,
                    "second_roll": None,
                    "second_distance": 1.0
                }
            return "Unknown", None, 1.0

        q_vec = np.array(query_embedding, dtype=np.float32).flatten()
        q_norm = np.linalg.norm(q_vec)
        if q_norm == 0:
            if return_diagnostics:
                return {
                    "name": "Unknown",
                    "roll_no": None,
                    "distance": 1.0,
                    "second_name": None,
                    "second_roll": None,
                    "second_distance": 1.0
                }
            return "Unknown", None, 1.0
        q_vec = q_vec / q_norm

        sims = np.dot(matrix, q_vec)
        sorted_idxs = np.argsort(sims)[::-1]

        best_idx = int(sorted_idxs[0])
        best_sim = float(sims[best_idx])
        best_distance = float(1.0 - best_sim)
        best_name, best_roll = meta[best_idx]

        second_name, second_roll = None, None
        second_distance = 1.0
        for idx in sorted_idxs[1:]:
            name, roll = meta[idx]
            if roll != best_roll:
                second_name, second_roll = name, roll
                second_distance = float(1.0 - sims[idx])
                break

        if return_diagnostics:
            matched_name = best_name if best_distance < threshold else "Unknown"
            matched_roll = best_roll if best_distance < threshold else None
            return {
                "name": matched_name,
                "roll_no": matched_roll,
                "distance": best_distance,
                "best_enrolled_name": best_name,
                "best_enrolled_roll": best_roll,
                "second_name": second_name,
                "second_roll": second_roll,
                "second_distance": second_distance
            }

        if best_distance < threshold:
            return best_name, best_roll, best_distance
    except Exception as e:
        print(f"[match_face] Error: {e}")

    if return_diagnostics:
        return {
            "name": "Unknown",
            "roll_no": None,
            "distance": 1.0 if "best_distance" not in locals() else best_distance,
            "second_name": None,
            "second_roll": None,
            "second_distance": 1.0
        }
    return "Unknown", None, 1.0 if "best_distance" not in locals() else best_distance


def list_enrolled():
    db = load_face_db()
    result = []
    for roll_no, data in db.items():
        embs = data.get("embeddings", [data.get("embedding")])
        result.append({
            "roll_no":      roll_no,
            "display_name": data.get("display_name", roll_no),
            "num_samples":  len([e for e in embs if e is not None]),
        })
    return result
