"""
liveness.py — VisionTrack Neural + Multi-Cue Anti-Spoofing & Liveness Detection Engine
───────────────────────────────────────────────────────────────────────────────────────
Accurately discriminates genuine 3D living faces from 2D presentation attacks (photos,
phone/tablet screens, replay attacks, paper prints) using:
  0. Primary Neural Engine: Silent-Face-Anti-Spoofing Ensemble
     (2.7x MiniFASNetV2 + 4.0x MiniFASNetV1SE CNN trained specifically on live vs photo/screen spoofs)
  1. Engine 1: Eye Region Anatomy & Micro-Dynamics (Haar Cascades + Eyelid Slit Aspect Ratio)
  2. Engine 2: Color Space Naturalness & Specular Screen Glare (HSV Overexposure + YCrCb Skin Spread)
  3. Engine 3: Biological Skin Micro-Texture vs 2D Flat Paper (Laplacian Variance)
  4. Engine 4: 2D Fourier Spectral Peak & Subpixel Grid Analysis (SPAR + Axis Energy Ratio)
  5. Engine 5: Physical Screen Chassis & Bezel Border Detection (Full-Frame Geometric Context)
"""

import cv2
import numpy as np
import threading
import time
from collections import defaultdict, deque

# ── Primary Neural Anti-Spoofing Engine (MiniFASNetV2 + MiniFASNetV1SE) ───────
_fasnet_lock = threading.Lock()
_fasnet_client = None
_fasnet_init_tried = False


def _get_fasnet():
    """Lazily load and cache DeepFace's Silent-Face-Anti-Spoofing ensemble (thread-safe)."""
    global _fasnet_client, _fasnet_init_tried
    if _fasnet_init_tried:
        return _fasnet_client

    with _fasnet_lock:
        if _fasnet_init_tried:
            return _fasnet_client
        _fasnet_init_tried = True
        try:
            from deepface.models.spoofing import FasNet
            _fasnet_client = FasNet.Fasnet()
            print("[liveness.py] Loaded MiniFASNetV2 + MiniFASNetV1SE neural anti-spoofing ensemble.")
        except Exception as e:
            print(f"[liveness.py] MiniFASNet unavailable, falling back to physical cues only: {e}")
            _fasnet_client = None
    return _fasnet_client


def warmup_liveness():
    """Pre-load MiniFASNet weights in background thread so first camera frame is instant."""
    def _do_warm():
        _get_fasnet()
    threading.Thread(target=_do_warm, daemon=True).start()


def run_neural_antispoof(full_frame: np.ndarray, face_box: list) -> dict:
    """
    Run Silent-Face-Anti-Spoofing (2.7x MiniFASNetV2 + 4.0x MiniFASNetV1SE) on full BGR frame.
    Returns dict with:
      available: bool
      label: int (1 = real live face; 0 or 2 = photo/screen/paper spoof)
      real_prob: float in [0, 1]
      spoof_prob: float in [0, 1]
      p_27: float (real prob from 2.7x close-context model)
      p_40: float (real prob from 4.0x wide-context model)
    """
    fas = _get_fasnet()
    if fas is None or full_frame is None or face_box is None or len(face_box) < 4:
        return {"available": False, "label": 0, "real_prob": 0.0, "spoof_prob": 1.0, "p_27": 0.0, "p_40": 0.0}

    try:
        import torch
        import torch.nn.functional as F
        from deepface.models.spoofing.FasNet import crop, Compose, ToTensor

        x, y, w, h = [int(v) for v in face_box[:4]]
        fh, fw = full_frame.shape[:2]
        x = max(0, min(x, fw - 2))
        y = max(0, min(y, fh - 2))
        w = max(2, min(w, fw - x))
        h = max(2, min(h, fh - y))

        first_img = crop(full_frame, (x, y, w, h), 2.7, 80, 80)
        second_img = crop(full_frame, (x, y, w, h), 4.0, 80, 80)

        tf = Compose([ToTensor()])
        t1 = tf(first_img).unsqueeze(0).to(fas.device)
        t2 = tf(second_img).unsqueeze(0).to(fas.device)

        with _fasnet_lock:
            with torch.no_grad():
                p1 = F.softmax(fas.first_model.forward(t1), dim=1).cpu().numpy()[0]
                p2 = F.softmax(fas.second_model.forward(t2), dim=1).cpu().numpy()[0]

        avg = (p1 + p2) / 2.0
        label = int(np.argmax(avg))
        real_prob = float(avg[1])
        spoof_prob = float(1.0 - real_prob)

        return {
            "available": True,
            "label": label,
            "real_prob": round(real_prob, 4),
            "spoof_prob": round(spoof_prob, 4),
            "p_27": round(float(p1[1]), 4),
            "p_40": round(float(p2[1]), 4),
            "class_probs": [round(float(avg[0]), 4), round(float(avg[1]), 4), round(float(avg[2]), 4)],
        }
    except Exception as e:
        print(f"[liveness.py] MiniFASNet inference error: {e}")
        return {"available": False, "label": 0, "real_prob": 0.0, "spoof_prob": 1.0, "p_27": 0.0, "p_40": 0.0}


# ── Haar Eye Cascade Setup ───────────────────────────────────────────
EYE_CASCADE_PATH = cv2.data.haarcascades + 'haarcascade_eye_tree_eyeglasses.xml'
EYE_FALLBACK_PATH = cv2.data.haarcascades + 'haarcascade_eye.xml'
_eye_cascade = None
_eye_fallback = None


def _get_eye_cascades():
    global _eye_cascade, _eye_fallback
    if _eye_cascade is None:
        _eye_cascade = cv2.CascadeClassifier(EYE_CASCADE_PATH)
    if _eye_fallback is None:
        _eye_fallback = cv2.CascadeClassifier(EYE_FALLBACK_PATH)
    return _eye_cascade, _eye_fallback


# ── Engine 1: Eye Aspect Ratio & Eye Region Dynamics ───────────────────
def calculate_eye_aspect_ratio(face_crop: np.ndarray) -> tuple:
    """Engine 1: Eye Region Micro-Dynamics & Eye Presence Verification."""
    if face_crop is None or face_crop.size == 0:
        return True, 0.28, 0.75

    try:
        h, w = face_crop.shape[:2]
        eye_y1, eye_y2 = int(h * 0.14), int(h * 0.56)
        eye_x1, eye_x2 = int(w * 0.06), int(w * 0.94)
        eye_roi = face_crop[eye_y1:eye_y2, eye_x1:eye_x2]

        if eye_roi.size == 0:
            return True, 0.28, 0.75

        gray_eye = cv2.cvtColor(eye_roi, cv2.COLOR_BGR2GRAY) if len(eye_roi.shape) == 3 else eye_roi.copy()
        gray_eye = cv2.equalizeHist(gray_eye)

        grad_y = cv2.Sobel(gray_eye, cv2.CV_64F, 0, 1, ksize=3)
        eye_var = float(np.var(grad_y))

        eye_casc, eye_fb = _get_eye_cascades()
        detected_eyes = list(eye_casc.detectMultiScale(
            gray_eye,
            scaleFactor=1.08,
            minNeighbors=2,
            minSize=(max(8, int(w * 0.08)), max(6, int(h * 0.06)))
        ))

        if len(detected_eyes) == 0:
            detected_eyes = list(eye_fb.detectMultiScale(
                gray_eye,
                scaleFactor=1.08,
                minNeighbors=2,
                minSize=(max(8, int(w * 0.08)), max(6, int(h * 0.06)))
            ))

        if len(detected_eyes) >= 2:
            detected_eyes.sort(key=lambda e: e[0])
            ears = [float(eh) / float(ew) for (ex, ey, ew, eh) in detected_eyes[:2] if ew > 0]
            avg_ear = float(np.mean(ears)) if ears else 0.30
            ear_val = round(avg_ear, 3)
            ear_score = 0.95 if (0.12 <= avg_ear <= 0.65) else 0.72
            return True, ear_val, ear_score
        elif len(detected_eyes) == 1:
            ex, ey, ew, eh = detected_eyes[0]
            ear_val = round(float(eh) / float(ew), 3) if ew > 0 else 0.30
            ear_score = 0.88 if (0.12 <= ear_val <= 0.65) else 0.68
            return True, ear_val, ear_score
        else:
            if eye_var > 2500.0:
                return False, 0.0, 0.15
            elif eye_var > 30.0:
                return True, 0.30, 0.72
            elif eye_var > 12.0:
                return True, 0.28, 0.62
            else:
                return False, 0.15, 0.35
    except Exception:
        return True, 0.28, 0.75


# ── Engine 2: Color Space Naturalness & Specular Screen Glare ──────────
def check_color_and_screen_glare(face_crop: np.ndarray) -> tuple:
    """Engine 2: Color Space Naturalness & Screen Specular Glare Detection."""
    if face_crop is None or face_crop.size == 0:
        return 0.5, 0.0, 0.80, False

    try:
        h, w = face_crop.shape[:2]
        total_px = float(w * h)

        hsv = cv2.cvtColor(face_crop, cv2.COLOR_BGR2HSV)
        ycrcb = cv2.cvtColor(face_crop, cv2.COLOR_BGR2YCrCb)

        inner = face_crop[int(h * 0.12):int(h * 0.88), int(w * 0.12):int(w * 0.88)]
        inner_hsv = cv2.cvtColor(inner, cv2.COLOR_BGR2HSV) if inner.size > 0 else hsv
        v_chan = inner_hsv[:, :, 2]
        s_chan = inner_hsv[:, :, 1]

        glare_mask = (v_chan > 250) & (s_chan < 12)
        inner_px = float(inner.shape[0] * inner.shape[1]) if inner.size > 0 else total_px
        glare_ratio = float(np.sum(glare_mask)) / inner_px

        cr = ycrcb[:, :, 1]
        cb = ycrcb[:, :, 2]
        skin_mask = (cr >= 110) & (cr <= 195) & (cb >= 50) & (cb <= 155)
        skin_ratio = float(np.sum(skin_mask)) / total_px

        color_std = float(np.std(cr) + np.std(cb))
        glare_detected = glare_ratio > 0.22

        if glare_ratio > 0.22:
            color_score = 0.22
        elif glare_ratio > 0.14:
            color_score = 0.48
        elif skin_ratio < 0.05:
            color_score = 0.18
        elif color_std > 28.0 and skin_ratio > 0.08:
            color_score = min(0.95, 0.75 + skin_ratio * 0.20)
        else:
            color_score = min(0.92, 0.68 + skin_ratio * 0.22)

        return round(skin_ratio, 3), round(glare_ratio, 3), round(color_score, 3), glare_detected
    except Exception:
        return 0.5, 0.0, 0.82, False


# ── Engine 3: Biological Skin Micro-Texture vs Planar Print/Screen ─────
def calculate_texture_variance(face_crop: np.ndarray) -> tuple:
    """Engine 3: Biological Skin Micro-Texture & Laplacian Variance Analysis."""
    if face_crop is None or face_crop.size == 0:
        return 50.0, 0.80

    try:
        gray = cv2.cvtColor(face_crop, cv2.COLOR_BGR2GRAY) if len(face_crop.shape) == 3 else face_crop.copy()
        std_patch = cv2.resize(gray, (96, 96))
        var = float(cv2.Laplacian(std_patch, cv2.CV_64F, ksize=3).var())

        if var < 6.0:
            score = 0.15
        elif var < 15.0:
            score = 0.45
        elif var > 2800.0:
            score = 0.08
        elif var > 1800.0:
            score = 0.28
        else:
            score = min(0.95, max(0.70, 0.70 + (min(var, 1500.0) / 1500.0) * 0.25))

        return round(var, 1), round(score, 3)
    except Exception:
        return 50.0, 0.80


# ── Engine 4: 2D Fourier Spectral Energy & Screen Moiré Frequency ──────
def calculate_moire_frequency_score(face_crop: np.ndarray) -> tuple:
    """Engine 4: 2D Fourier Spectral Energy Distribution & Screen Moiré Peak Analysis (SPAR)."""
    if face_crop is None or face_crop.size == 0:
        return 2.50, 0.88, False

    try:
        gray = cv2.cvtColor(face_crop, cv2.COLOR_BGR2GRAY) if len(face_crop.shape) == 3 else face_crop.copy()
        resized = cv2.resize(gray, (96, 96))
        f = np.fft.fft2(resized)
        fshift = np.fft.fftshift(f)
        mag = np.log(np.abs(fshift) + 1e-6)

        cy, cx = 48, 48
        y_idx, x_idx = np.ogrid[:96, :96]
        dist = np.sqrt((x_idx - cx) ** 2 + (y_idx - cy) ** 2)

        hf_mask = (dist > 22) & (dist <= 46)
        hf_vals = mag[hf_mask]
        hf_mean = float(np.mean(hf_vals))
        hf_std = float(np.std(hf_vals))
        hf_max = float(np.max(hf_vals))

        spar = float((hf_max - hf_mean) / (hf_std + 1e-5))

        h_band = mag[44:52, :]
        v_band = mag[:, 44:52]
        diag_band = np.diag(mag)[:len(hf_vals) // 4]

        h_energy = float(np.mean(h_band))
        v_energy = float(np.mean(v_band))
        d_energy = float(np.mean(diag_band)) if len(diag_band) > 0 else h_energy
        axis_ratio = (h_energy + v_energy) / (2.0 * (d_energy + 1e-5))

        moire_detected = spar > 4.5 and axis_ratio > 1.25

        if moire_detected:
            moire_score = 0.25
        elif spar > 4.0:
            moire_score = 0.55
        elif spar > 3.5:
            moire_score = 0.75
        else:
            moire_score = 0.92

        return round(spar, 3), round(moire_score, 3), moire_detected
    except Exception:
        return 2.50, 0.88, False


# ── Engine 5: Physical Screen & Phone Bezel Border Detection ───────────
def check_phone_screen_bezel(full_frame: np.ndarray, face_box: list) -> tuple:
    """Engine 5: Detects rectangular phone bezels, display borders, and paper margins surrounding face."""
    if full_frame is None or face_box is None or len(face_box) < 4:
        return 0, False

    try:
        fx, fy, fw, fh = [int(v) for v in face_box[:4]]
        fh_full, fw_full = full_frame.shape[:2]

        bx1 = max(0, fx - int(fw * 0.70))
        by1 = max(0, fy - int(fh * 0.70))
        bx2 = min(fw_full, fx + int(fw * 1.70))
        by2 = min(fh_full, fy + int(fh * 1.70))

        surround = full_frame[by1:by2, bx1:bx2]
        if surround.size == 0 or len(surround.shape) < 3:
            return 0, False

        s_gray = cv2.cvtColor(surround, cv2.COLOR_BGR2GRAY)
        s_edges = cv2.Canny(s_gray, 60, 160)
        lines = cv2.HoughLinesP(
            s_edges,
            rho=1,
            theta=np.pi / 180,
            threshold=45,
            minLineLength=int(min(fw, fh) * 0.55),
            maxLineGap=10
        )

        bezel_lines = 0
        if lines is not None:
            for line in lines:
                lx1, ly1, lx2, ly2 = line[0]
                dx = abs(lx2 - lx1)
                dy = abs(ly2 - ly1)
                length = np.sqrt(dx * dx + dy * dy)
                if length > min(fw, fh) * 0.50:
                    if dx <= 4 or dy <= 4:
                        bezel_lines += 1

        phone_detected = bezel_lines >= 8
        return bezel_lines, phone_detected
    except Exception:
        return 0, False


# ── Master Composite Liveness Decision Function ───────────────────────
def check_face_liveness(face_crop: np.ndarray, strictness: str = "medium", full_frame: np.ndarray = None, face_box: list = None) -> dict:
    """
    Master Neural + Multi-Cue Anti-Spoofing Assessment.

    Primary decision uses Silent-Face-Anti-Spoofing CNN ensemble (2.7x MiniFASNetV2 + 4.0x MiniFASNetV1SE)
    on the full frame, accurately rejecting phone screens, tablets, printed photos, and replay attacks
    while smoothly accepting genuine live 3D faces across lighting conditions.
    Physical cues (bezel, moiré, glare, flatness) act as secondary confirmation & diagnostics.
    """
    if face_crop is None or face_crop.size == 0:
        return {
            "is_live": False,
            "score": 0.0,
            "neural_real_prob": None,
            "texture_var": 0.0,
            "ear": 0.0,
            "skin_ratio": 0.0,
            "glare_ratio": 0.0,
            "fft_ratio": 0.0,
            "moire_score": 0.0,
            "bezel_lines": 0,
            "reason": "No face crop provided (fail-closed)"
        }

    h, w = face_crop.shape[:2]

    if w < 28 or h < 28:
        return {
            "is_live": False,
            "score": 0.20,
            "neural_real_prob": 0.0,
            "texture_var": 0.0,
            "ear": 0.0,
            "skin_ratio": 0.0,
            "glare_ratio": 0.0,
            "fft_ratio": 0.0,
            "moire_score": 0.0,
            "bezel_lines": 0,
            "reason": "Face too small. Please align closer to camera."
        }

    # ── Primary Engine: Deep Neural Anti-Spoofing (MiniFASNetV2 + MiniFASNetV1SE) ──
    neural = run_neural_antispoof(full_frame, face_box) if (full_frame is not None and face_box is not None) else {"available": False}

    # ── Secondary Physical Cues & Diagnostics ──
    has_eyes, ear_val, ear_score = calculate_eye_aspect_ratio(face_crop)
    skin_ratio, glare_ratio, color_score, glare_detected = check_color_and_screen_glare(face_crop)
    tex_var, tex_score = calculate_texture_variance(face_crop)
    flat_blur_detected = tex_var < 6.0
    spar_val, moire_score, moire_detected = calculate_moire_frequency_score(face_crop)
    bezel_lines, phone_detected = check_phone_screen_bezel(full_frame, face_box)

    attack_signals = 0
    if phone_detected:
        attack_signals += 2
    if flat_blur_detected:
        attack_signals += 1
    if glare_detected:
        attack_signals += 1
    if moire_detected:
        attack_signals += 1

    strict_key = str(strictness or "medium").lower()

    if neural.get("available"):
        # Strictness thresholds on MiniFASNet ensemble real-face probability
        neural_cutoffs = {
            "low": 0.45,
            "medium": 0.55,
            "high": 0.72,
        }
        cutoff = neural_cutoffs.get(strict_key, 0.55)
        real_prob = float(neural["real_prob"])
        neural_label = int(neural["label"])

        # Neural network says live ONLY when class 1 (real) wins AND exceeds threshold
        neural_is_live = (neural_label == 1) and (real_prob >= cutoff)

        # Also block if BOTH crop scales strongly disagree with realness or strong physical attack overrides
        physical_override = (attack_signals >= 3) or (attack_signals >= 2 and real_prob < 0.75)

        is_live = neural_is_live and (not physical_override)
        composite_score = round(min(real_prob, 0.30) if physical_override else real_prob, 3)

        if is_live:
            reason = "Genuine Live 3D Face (Neural Verified)"
        else:
            if phone_detected:
                reason = f"Photo / Phone Screen Detected (Bezel + Neural {int((1.0 - real_prob) * 100)}% spoof)"
            elif glare_detected:
                reason = f"Screen Reflection / Photo Detected ({int((1.0 - real_prob) * 100)}% spoof)"
            elif moire_detected:
                reason = f"Screen Pixel Grid / Moiré Detected ({int((1.0 - real_prob) * 100)}% spoof)"
            elif flat_blur_detected:
                reason = f"Flat Paper Photo Detected ({int((1.0 - real_prob) * 100)}% spoof)"
            else:
                reason = f"Photo / Screen Presentation Attack Detected ({int((1.0 - real_prob) * 100)}% spoof)"

        return {
            "is_live": is_live,
            "score": composite_score,
            "neural_real_prob": round(real_prob, 3),
            "neural_p27": neural.get("p_27", 0.0),
            "neural_p40": neural.get("p_40", 0.0),
            "texture_var": tex_var,
            "ear": ear_val,
            "skin_ratio": skin_ratio,
            "glare_ratio": glare_ratio,
            "fft_ratio": spar_val,
            "moire_score": moire_score,
            "bezel_lines": bezel_lines,
            "reason": reason
        }

    # ── Fail-Closed when Neural Anti-Spoofing (MiniFASNet) is unavailable ──
    # Weak image heuristics alone can be tricked by synthetic noise or high-res photos,
    # so when anti-spoofing is active and the neural model did not load or no full frame
    # context was supplied, we fail closed rather than silently approving unverified frames.
    return {
        "is_live": False,
        "score": 0.0,
        "neural_real_prob": None,
        "texture_var": tex_var,
        "ear": ear_val,
        "skin_ratio": skin_ratio,
        "glare_ratio": glare_ratio,
        "fft_ratio": spar_val,
        "moire_score": moire_score,
        "bezel_lines": bezel_lines,
        "reason": "Anti-spoofing neural engine unavailable (fail-closed)"
    }


def are_eyes_open(frame: np.ndarray, face_box=None) -> bool:
    """Detect if eyes are visible/open in face crop."""
    has_eyes, _, _ = calculate_eye_aspect_ratio(frame)
    return has_eyes


class TemporalEyeTracker:
    """Tracks Eye Aspect Ratio (EAR) over consecutive frames per person/face."""
    def __init__(self):
        self.history = defaultdict(lambda: deque(maxlen=12))
        self.verified_faces = defaultdict(bool)
        self.last_seen = defaultdict(float)

    def update(self, key: str, ear_val: float, has_eyes: bool) -> bool:
        if not key:
            return False

        now = time.time()
        self.last_seen[key] = now

        stale = [k for k, t in self.last_seen.items() if now - t > 30.0]
        for k in stale:
            self.history.pop(k, None)
            self.verified_faces.pop(k, None)
            self.last_seen.pop(k, None)

        if has_eyes and ear_val > 0:
            self.history[key].append(ear_val)

        ear_samples = list(self.history[key])

        if self.verified_faces[key]:
            return True

        if len(ear_samples) >= 3:
            min_ear = min(ear_samples)
            max_ear = max(ear_samples)
            ear_delta = max_ear - min_ear

            if (min_ear <= 0.22 and max_ear >= 0.25) or ear_delta >= 0.030:
                self.verified_faces[key] = True
                return True

        return False


_eye_tracker = TemporalEyeTracker()


def track_eye_movement(key: str, ear_val: float, has_eyes: bool) -> bool:
    """Track eye aspect ratio and return True if eye movement/blink has occurred."""
    return _eye_tracker.update(key, ear_val, has_eyes)
