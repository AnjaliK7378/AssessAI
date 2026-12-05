"""Shared feature extraction for the ISL assessment prototype.

Pipeline per clip:
  1. Sample FRAMES_PER_CLIP frames evenly across the clip.
  2. MediaPipe Hands -> 134 hand values per frame (left + right hand + presence flags).
  3. MobileNetV2 (ImageNet, average pooled) -> 1280 visual values per frame.

Training (train.py) and the app (app.py) both call clip_features(), so the features
used at inference always match the features the model was trained on.
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
CLASSES_PATH = ROOT / "data" / "isl_30word" / "classes.json"
MODEL_PATH = ROOT / "models" / "isl_30word" / "isl_30word.keras"
REPORTS_DIR = ROOT / "reports"
CACHE_DIR = ROOT / "cache" / "features"
SAMPLE_DIR = ROOT / "sample_videos"

FRAMES_PER_CLIP = 16
IMAGE_SIZE = 160
VISUAL_FEATURES = 1280
# Per hand: 21 landmarks x (x, y, z) expressed relative to the wrist (63 values)
#           + absolute wrist position (x, y, z) (3 values)          = 66 values
# Two hands (left, right) + two presence flags                      = 134 values
HAND_VALUES_PER_HAND = 66
HAND_FEATURES = 2 * HAND_VALUES_PER_HAND + 2
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}


class NoHandsDetected(RuntimeError):
    """Raised when MediaPipe finds no hand in any sampled frame of a clip."""


def load_classes(path: Path = CLASSES_PATH) -> list[str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return list(data["classes"])


# ---------------------------------------------------------------- video I/O
def video_duration(video_path) -> float:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise ValueError(f"Cannot open video: {video_path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    cap.release()
    return float(frames) / float(fps)


def sample_clip(video_path, start_s: float | None = None, end_s: float | None = None) -> list[np.ndarray]:
    """Return FRAMES_PER_CLIP RGB frames evenly spread over [start_s, end_s]."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise ValueError(f"Cannot open video: {video_path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    first = int(round((start_s or 0.0) * fps))
    if end_s is None:
        last = total - 1 if total > 0 else first + int(fps * 2)
    else:
        last = int(round(end_s * fps))
    if total > 0:
        last = min(last, total - 1)
    if last <= first:
        cap.release()
        raise ValueError("The end time must be after the start time.")

    targets = np.linspace(first, last, FRAMES_PER_CLIP).round().astype(int)
    wanted = set(targets.tolist())
    got: dict[int, np.ndarray] = {}
    cap.set(cv2.CAP_PROP_POS_FRAMES, first)
    idx = first
    while idx <= last:
        ok, bgr = cap.read()
        if not ok:
            break
        if idx in wanted:
            got[idx] = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        idx += 1
    cap.release()

    if not got:
        raise ValueError("Could not read any frames from this video segment.")
    keys = np.array(sorted(got))
    frames = []
    for t in targets:
        nearest = int(keys[np.argmin(np.abs(keys - t))])  # fall back to nearest decoded frame
        frames.append(got[nearest])
    return frames


# ---------------------------------------------------------------- hands
def _mediapipe_hands():
    try:
        import mediapipe as mp
    except ImportError as exc:
        raise RuntimeError(
            "MediaPipe is not installed. Use Python 3.10 or 3.11 and run: pip install -r requirements.txt"
        ) from exc
    if not hasattr(mp, "solutions"):
        raise RuntimeError("Installed MediaPipe has no 'solutions' API. Install mediapipe==0.10.14.")
    return mp.solutions.hands


def _hand_vector(hand_landmarks) -> np.ndarray:
    pts = np.array([[lm.x, lm.y, lm.z] for lm in hand_landmarks.landmark], dtype=np.float32)
    wrist = pts[0].copy()
    relative = (pts - wrist).reshape(-1)  # 63 values, translation-invariant
    return np.concatenate([relative, wrist]).astype(np.float32)  # 66 values


class HandTracker:
    """Wraps MediaPipe Hands. Use as a context manager so the graph is released."""

    def __init__(self):
        hands_module = _mediapipe_hands()
        self._hands = hands_module.Hands(
            static_image_mode=False,
            max_num_hands=2,
            min_detection_confidence=0.5,
            min_tracking_confidence=0.5,
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._hands.close()

    def frame_vector(self, rgb: np.ndarray) -> tuple[np.ndarray, bool]:
        """Return (134-value vector, any_hand_found) for one RGB frame."""
        result = self._hands.process(rgb)
        left = np.zeros(HAND_VALUES_PER_HAND, dtype=np.float32)
        right = np.zeros(HAND_VALUES_PER_HAND, dtype=np.float32)
        left_flag = right_flag = 0.0
        if result.multi_hand_landmarks and result.multi_handedness:
            for landmarks, handed in zip(result.multi_hand_landmarks, result.multi_handedness):
                label = handed.classification[0].label
                vec = _hand_vector(landmarks)
                if label == "Left" and left_flag == 0.0:
                    left, left_flag = vec, 1.0
                elif right_flag == 0.0:
                    right, right_flag = vec, 1.0
        vector = np.concatenate([left, right, [left_flag, right_flag]]).astype(np.float32)
        return vector, bool(left_flag or right_flag)


# ---------------------------------------------------------------- visual
_visual_model = None


def _get_visual_model():
    global _visual_model
    if _visual_model is None:
        import tensorflow as tf

        _visual_model = tf.keras.applications.MobileNetV2(
            include_top=False,
            weights="imagenet",
            input_shape=(IMAGE_SIZE, IMAGE_SIZE, 3),
            pooling="avg",
        )
    return _visual_model


def visual_features(frames: list[np.ndarray]) -> np.ndarray:
    import tensorflow as tf

    batch = np.stack([cv2.resize(f, (IMAGE_SIZE, IMAGE_SIZE)) for f in frames]).astype(np.float32)
    batch = tf.keras.applications.mobilenet_v2.preprocess_input(batch)
    return _get_visual_model().predict(batch, verbose=0).astype(np.float32)


# ---------------------------------------------------------------- clip level
def clip_features(video_path, start_s: float | None = None, end_s: float | None = None) -> dict:
    """Features for one sign. Raises NoHandsDetected if no hand is seen in any sampled frame."""
    frames = sample_clip(video_path, start_s, end_s)
    hand_rows, flags = [], []
    with HandTracker() as tracker:
        for frame in frames:
            vec, found = tracker.frame_vector(frame)
            hand_rows.append(vec)
            flags.append(found)
    if not any(flags):
        raise NoHandsDetected("no hands detected")
    return {
        "visual": visual_features(frames),
        "hand": np.stack(hand_rows),
        "hand_frames": int(sum(flags)),
    }


def predict_clip(model, features: dict, classes: list[str], top_k: int = 3):
    """Return (predicted_word, confidence, [(word, prob), ...] top_k)."""
    probs = model.predict(
        {"visual": features["visual"][None, ...], "hand": features["hand"][None, ...]},
        verbose=0,
    )[0]
    order = np.argsort(probs)[::-1]
    top = [(classes[i], float(probs[i])) for i in order[:top_k]]
    return top[0][0], top[0][1], top


# ---------------------------------------------------------------- auto segmentation
def detect_hand_presence(video_path, sample_fps: float = 10.0):
    """Sample the whole video at about sample_fps and record whether a hand is visible.

    Returns (times_in_seconds, hand_present_bool_array, duration_seconds).
    """
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise ValueError(f"Cannot open video: {video_path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, int(round(fps / sample_fps)))
    times, present = [], []
    index = 0
    last_index = -1
    with HandTracker() as tracker:
        while True:
            ok, bgr = cap.read()
            if not ok:
                break
            last_index = index
            if index % step == 0:
                rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                h, w = rgb.shape[:2]
                if w > 480:  # downscale for speed; presence detection does not need full size
                    rgb = cv2.resize(rgb, (480, int(h * 480 / w)))
                _, found = tracker.frame_vector(rgb)
                times.append(index / fps)
                present.append(found)
            index += 1
    cap.release()
    duration = (last_index + 1) / fps
    return np.array(times), np.array(present, dtype=bool), duration


def suggest_segments(times, present, duration: float, min_len: float = 0.4,
                     max_gap: float = 0.3, pad: float = 0.2) -> list[tuple[float, float]]:
    """Group consecutive hand-visible samples into sign segments.

    Gaps shorter than max_gap are bridged, segments shorter than min_len are dropped,
    and each segment is padded by pad seconds. The teacher can always adjust the result.
    """
    segments, start, last = [], None, None
    for t, p in zip(times, present):
        if not p:
            continue
        if start is None:
            start = last = t
        elif t - last > max_gap:
            segments.append((start, last))
            start = t
        last = t
    if start is not None:
        segments.append((start, last))

    out = []
    for s, e in segments:
        if e - s < min_len:
            continue
        out.append((round(max(0.0, s - pad), 2), round(min(duration, e + pad), 2)))
    return out
