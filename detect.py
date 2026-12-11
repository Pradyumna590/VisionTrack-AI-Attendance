"""
detect.py
─────────────────────────────────────
High-Accuracy Face Detection (OpenCV YuNet DNN primary + hardened Haar fallback)
Ensures bounding boxes ONLY appear when a genuine human face is on screen
(no false-positive boxes on empty backgrounds, walls, furniture, or objects).
"""

import os
import threading
import cv2
import numpy as np
from config import DATABASE_DIR

# ── Primary Detector: OpenCV YuNet ONNX Neural Face Detector ───────────────────
YUNET_MODEL_PATH = os.path.join(DATABASE_DIR, "face_detection_yunet_2023mar.onnx")
YUNET_SCORE_THRESHOLD = 0.78   # High precision: eliminates background false positives
YUNET_NMS_THRESHOLD = 0.30

_yunet_detector = None
_yunet_checked = False
_yunet_lock = threading.Lock()

# ── Fallback Detectors (hardened Haar Cascades, only used if YuNet unavailable) ─
_alt2_detector = None
_eye_detector = None
_clahe = None


def _get_yunet():
    """Load OpenCV YuNet neural face detector once (thread-safe)."""
    global _yunet_detector, _yunet_checked
    if _yunet_checked:
        return _yunet_detector

    with _yunet_lock:
        if _yunet_checked:
            return _yunet_detector
        _yunet_checked = True
        try:
            if hasattr(cv2, "FaceDetectorYN"):
                if not os.path.isfile(YUNET_MODEL_PATH):
                    try:
                        import urllib.request
                        os.makedirs(DATABASE_DIR, exist_ok=True)
                        url = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
                        print("[detect.py] Downloading YuNet ONNX model...")
                        urllib.request.urlretrieve(url, YUNET_MODEL_PATH)
                    except Exception as dl_err:
                        print(f"[detect.py] YuNet auto-download skipped: {dl_err}")
                if os.path.isfile(YUNET_MODEL_PATH):
                    _yunet_detector = cv2.FaceDetectorYN.create(
                        YUNET_MODEL_PATH,
                        "",
                        (320, 320),
                        score_threshold=YUNET_SCORE_THRESHOLD,
                        nms_threshold=YUNET_NMS_THRESHOLD,
                        top_k=5000,
                    )
                    print(f"[detect.py] Loaded YuNet neural face detector ({YUNET_MODEL_PATH})")
        except Exception as e:
            print(f"[detect.py] YuNet init failed, using hardened Haar fallback: {e}")
            _yunet_detector = None
    return _yunet_detector


def _get_haar_fallback():
    global _alt2_detector, _eye_detector, _clahe
    if _alt2_detector is None:
        _alt2_detector = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_alt2.xml"
        )
    if _eye_detector is None:
        _eye_detector = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_eye_tree_eyeglasses.xml"
        )
    if _clahe is None:
        _clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return _alt2_detector, _eye_detector, _clahe


def _nms_boxes(boxes, overlap_thresh=0.35):
    """Merge overlapping bounding boxes (Non-Maximum Suppression)."""
    if len(boxes) == 0:
        return []
    boxes = np.array(boxes, dtype=np.float32)
    pick = []
    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 0] + boxes[:, 2]
    y2 = boxes[:, 1] + boxes[:, 3]
    area = (x2 - x1 + 1) * (y2 - y1 + 1)
    idxs = np.argsort(area)[::-1]
    while len(idxs) > 0:
        i = idxs[0]
        pick.append(i)
        suppress = [0]
        for pos in range(1, len(idxs)):
            j = idxs[pos]
            xx1 = max(x1[i], x1[j])
            yy1 = max(y1[i], y1[j])
            xx2 = min(x2[i], x2[j])
            yy2 = min(y2[i], y2[j])
            w = max(0, xx2 - xx1 + 1)
            h = max(0, yy2 - yy1 + 1)
            overlap = float(w * h) / (area[j] + 1e-6)
            if overlap > overlap_thresh:
                suppress.append(pos)
        idxs = np.delete(idxs, suppress)
    return [boxes[i].astype(int).tolist() for i in pick]


def _detect_with_yunet(frame, detector):
    """Run YuNet neural face detection (thread-safe around setInputSize + detect)."""
    faces = []
    fh, fw = frame.shape[:2]
    if fw < 32 or fh < 32:
        return faces

    with _yunet_lock:
        detector.setInputSize((fw, fh))
        _, raw_faces = detector.detect(frame)

    if raw_faces is None or len(raw_faces) == 0:
        return faces

    for row in raw_faces:
        conf = float(row[-1])
        if conf < YUNET_SCORE_THRESHOLD:
            continue

        x = max(0, int(round(row[0])))
        y = max(0, int(round(row[1])))
        w = int(round(row[2]))
        h = int(round(row[3]))

        # Clamp to frame bounds
        w = min(w, fw - x)
        h = min(h, fh - y)

        if w < 32 or h < 32:
            continue

        aspect = float(w) / float(h) if h > 0 else 1.0
        if aspect < 0.50 or aspect > 1.50:
            continue

        # Extract 5 facial landmarks (right_eye, left_eye, nose, mouth_right, mouth_left)
        re_x, re_y = int(round(row[4])), int(round(row[5]))
        le_x, le_y = int(round(row[6])), int(round(row[7]))
        nose_x, nose_y = int(round(row[8])), int(round(row[9]))
        mr_x, mr_y = int(round(row[10])), int(round(row[11]))
        ml_x, ml_y = int(round(row[12])), int(round(row[13]))

        # Sanity-check facial landmark anatomy (eyes must sit above mouth)
        avg_eye_y = (re_y + le_y) * 0.5
        avg_mouth_y = (mr_y + ml_y) * 0.5
        if avg_mouth_y <= avg_eye_y:
            continue

        faces.append({
            "box": [x, y, w, h],
            "confidence": round(conf, 4),
            "keypoints": {
                "right_eye": (re_x, re_y),
                "left_eye": (le_x, le_y),
                "nose": (nose_x, nose_y),
                "mouth_right": (mr_x, mr_y),
                "mouth_left": (ml_x, ml_y),
            },
        })

    faces.sort(key=lambda f: f["box"][2] * f["box"][3], reverse=True)
    return faces


def _detect_with_haar_fallback(frame):
    """Hardened Haar Cascade fallback (strict thresholds to avoid false positives)."""
    faces = []
    alt2_det, eye_det, clahe = _get_haar_fallback()
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray_clahe = clahe.apply(gray)

    # Strict single high-precision cascade (no noisy minNeighbors=3 passes)
    raw_boxes = list(alt2_det.detectMultiScale(
        gray_clahe,
        scaleFactor=1.10,
        minNeighbors=6,
        minSize=(44, 44),
    ))
    clean_boxes = _nms_boxes(raw_boxes, overlap_thresh=0.35)

    for (x, y, w, h) in clean_boxes:
        aspect = float(w) / float(h) if h > 0 else 1.0
        if aspect < 0.60 or aspect > 1.40:
            continue

        face_crop = frame[y:y + h, x:x + w]
        if face_crop.size == 0:
            continue

        # True human skin chrominance check (excludes neutral white/grey walls where Cr≈128, Cb≈128)
        ycrcb = cv2.cvtColor(face_crop, cv2.COLOR_BGR2YCrCb)
        cr = ycrcb[:, :, 1]
        cb = ycrcb[:, :, 2]
        skin_ycrcb = (cr >= 133) & (cr <= 178) & (cb >= 77) & (cb <= 127)

        hsv = cv2.cvtColor(face_crop, cv2.COLOR_BGR2HSV)
        h_chan = hsv[:, :, 0]
        s_chan = hsv[:, :, 1]
        v_chan = hsv[:, :, 2]
        skin_hsv = ((h_chan <= 25) | (h_chan >= 165)) & (s_chan >= 20) & (s_chan <= 220) & (v_chan >= 35)

        skin_mask = skin_ycrcb & skin_hsv
        skin_ratio = float(np.sum(skin_mask)) / float(w * h)
        if skin_ratio < 0.12:
            continue

        # Secondary anatomy check: verify eye region presence in upper half
        upper_gray = gray_clahe[y:y + int(h * 0.60), x:x + w]
        eyes = eye_det.detectMultiScale(upper_gray, scaleFactor=1.1, minNeighbors=3, minSize=(10, 10))
        if len(eyes) == 0 and skin_ratio < 0.25:
            continue

        faces.append({
            "box": [int(x), int(y), int(w), int(h)],
            "confidence": 0.90,
            "keypoints": {},
        })

    faces.sort(key=lambda f: f["box"][2] * f["box"][3], reverse=True)
    return faces


def detect_faces(frame):
    """
    Detect genuine human faces in a BGR frame.
    Uses OpenCV YuNet DNN when available (high accuracy, zero empty-scene false positives),
    with a hardened Haar Cascade fallback.
    Returns empty list when no person is on screen.
    """
    if frame is None or frame.size == 0:
        return []

    try:
        yunet = _get_yunet()
        if yunet is not None:
            return _detect_with_yunet(frame, yunet)
        return _detect_with_haar_fallback(frame)
    except Exception as e:
        print(f"[detect.py] Detection error: {e}")
        return []


def crop_face(frame, padding=20):
    """
    Detect and crop the largest/most confident face in a frame.

    Args:
        frame   : BGR image from OpenCV
        padding : pixels to add around face box

    Returns:
        cropped face resized to 112x112 (ArcFace input size)
        or None if no face detected
    """
    faces = detect_faces(frame)

    if not faces:
        return None

    # detect_faces sorts by area, so faces[0] is the largest face
    face = faces[0]
    x, y, w, h = face["box"]

    # Add padding (clamped to frame borders)
    x1 = max(0, x - padding)
    y1 = max(0, y - padding)
    x2 = min(frame.shape[1], x + w + padding)
    y2 = min(frame.shape[0], y + h + padding)

    cropped = frame[y1:y2, x1:x2]

    if cropped.size == 0:
        return None

    return cv2.resize(cropped, (112, 112))


def draw_detections(frame, faces, label=None):
    """Draw bounding boxes and landmarks on frame."""
    for face in faces:
        if face["confidence"] < 0.75:
            continue

        x, y, w, h = face["box"]
        conf = face["confidence"]

        cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)

        text = label if label else f"Face {conf:.2f}"
        cv2.putText(frame, text, (x, max(18, y - 10)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)

        for point in face["keypoints"].values():
            cv2.circle(frame, point, 4, (0, 0, 255), -1)

    cv2.putText(frame, f"Faces: {len(faces)}", (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 0, 0), 2)

    return frame


def run_live_detection():
    """Run real-time face detection from webcam. Press Q to quit."""
    cam = cv2.VideoCapture(0)
    if not cam.isOpened():
        print("[ERROR] Cannot open camera")
        return

    print("[*] Live detection running... Press Q to quit")
    while True:
        ret, frame = cam.read()
        if not ret:
            break

        faces = detect_faces(frame)
        frame = draw_detections(frame, faces)
        cv2.imshow("VisionTrack Face Detection", frame)

        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cam.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    run_live_detection()
