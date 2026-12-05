
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Optional

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Candidate directories where ISL_AssessAI might be placed
ISL_CANDIDATE_DIRS = [
    BACKEND_DIR / "isl_assessai",
    BACKEND_DIR / "services" / "isl_assessai",
    BACKEND_DIR.parent / "ISL_AssessAI",
]

CONFIDENCE_THRESHOLD = float(os.getenv("SIGN_CONFIDENCE_THRESHOLD", "0.50"))
REVIEW_CONFIDENCE_FLOOR = float(os.getenv("SIGN_REVIEW_FLOOR", "0.50"))

_isl_root: Optional[Path] = None
_model = None
_classes: Optional[list[str]] = None
_isl_funcs: dict[str, Any] = {}


def _resolve_isl_root() -> Path:
    global _isl_root
    if _isl_root is not None:
        return _isl_root

    for cand in ISL_CANDIDATE_DIRS:
        if (cand / "src" / "isl_common.py").exists():
            _isl_root = cand.resolve()
            break

    if _isl_root is None:
        raise FileNotFoundError(
            "Could not find ISL_AssessAI folder with src/isl_common.py. "
            "Place it under backend/isl_assessai."
        )

    root_str = str(_isl_root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    from src.isl_common import (  # type: ignore
        CLASSES_PATH,
        MODEL_PATH,
        NoHandsDetected,
        clip_features,
        detect_hand_presence,
        load_classes,
        predict_clip,
        suggest_segments,
    )

    _isl_funcs.update(
        {
            "CLASSES_PATH": CLASSES_PATH,
            "MODEL_PATH": MODEL_PATH,
            "NoHandsDetected": NoHandsDetected,
            "clip_features": clip_features,
            "detect_hand_presence": detect_hand_presence,
            "load_classes": load_classes,
            "predict_clip": predict_clip,
            "suggest_segments": suggest_segments,
        }
    )
    return _isl_root


def _get_model_and_classes():
    global _model, _classes
    _resolve_isl_root()

    if _classes is None:
        classes_file = _isl_funcs["CLASSES_PATH"]
        if not Path(classes_file).exists():
            classes_file = _isl_root / "data" / "isl_30word" / "classes.json"
        _classes = _isl_funcs["load_classes"](classes_file)

    if _model is None:
        model_file = _isl_funcs["MODEL_PATH"]
        if not Path(model_file).exists():
            model_file = _isl_root / "models" / "isl_30word" / "isl_30word.keras"
        if not Path(model_file).exists():
            raise FileNotFoundError(f"Trained ISL model not found at: {model_file}")

        import tensorflow as tf  # type: ignore

        _model = tf.keras.models.load_model(str(model_file), compile=False)

    return _model, _classes


def _normalize_word(token: str) -> str:
    return re.sub(r"[^a-z0-9_]", "", (token or "").strip().lower())


def _parse_expected_words(expected_answer: str, classes: list[str]) -> list[str]:
    if not expected_answer:
        return []

    raw = expected_answer.strip()
    if raw.startswith("["):
        try:
            arr = json.loads(raw)
            if isinstance(arr, list):
                return [_normalize_word(str(x)) for x in arr if _normalize_word(str(x))]
        except Exception:
            pass

    class_set = {_normalize_word(c): c for c in classes}
    norm_full = _normalize_word(raw)
    if norm_full in class_set:
        return [norm_full]

    parts = [p for p in re.split(r"[,;\n]+", raw) if p.strip()]
    if len(parts) > 1:
        tokens = [_normalize_word(p) for p in parts]
        return [t for t in tokens if t]

    words = [_normalize_word(w) for w in raw.split() if _normalize_word(w)]
    return words


def _align_sequence(expected: list[str], detected: list[str | None]) -> tuple[list[dict], int]:
    n, m = len(expected), len(detected)

    def sub_cost(e: str, d: str | None) -> int:
        return 0 if (d is not None and _normalize_word(e) == _normalize_word(d)) else 1

    cost = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        cost[i][0] = i
    for j in range(1, m + 1):
        cost[0][j] = j

    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost[i][j] = min(
                cost[i - 1][j - 1] + sub_cost(expected[i - 1], detected[j - 1]),
                cost[i - 1][j] + 1,
                cost[i][j - 1] + 1,
            )

    ops: list[dict[str, Any]] = []
    i, j = n, m
    while i > 0 or j > 0:
        if (
            i > 0
            and j > 0
            and cost[i][j] == cost[i - 1][j - 1] + sub_cost(expected[i - 1], detected[j - 1])
        ):
            e, d = expected[i - 1], detected[j - 1]
            ops.append(
                {
                    "type": "correct" if sub_cost(e, d) == 0 else "wrong",
                    "expected": e,
                    "detected": d,
                }
            )
            i -= 1
            j -= 1
        elif i > 0 and cost[i][j] == cost[i - 1][j] + 1:
            ops.append({"type": "missing", "expected": expected[i - 1], "detected": None})
            i -= 1
        else:
            ops.append({"type": "extra", "expected": None, "detected": detected[j - 1]})
            j -= 1

    ops.reverse()
    correct_count = sum(1 for op in ops if op["type"] == "correct")
    return ops, correct_count


def evaluate_single_video(
    video_path: str,
    expected_answer: str,
    max_marks: float,
    confidence_threshold: float = CONFIDENCE_THRESHOLD,
) -> dict[str, Any]:
    model, classes = _get_model_and_classes()
    NoHandsDetected = _isl_funcs["NoHandsDetected"]
    detect_hand_presence = _isl_funcs["detect_hand_presence"]
    suggest_segments = _isl_funcs["suggest_segments"]
    clip_features = _isl_funcs["clip_features"]
    predict_clip = _isl_funcs["predict_clip"]

    expected_words = _parse_expected_words(expected_answer, classes)
    times, present, duration = detect_hand_presence(video_path, sample_fps=10.0)
    segments = suggest_segments(times, present, duration)

    # Fallback: if no segments passed min_len but hands appeared at least once, evaluate whole clip
    if not segments and len(times) > 0 and any(present):
        segments = [(0.0, round(float(duration), 2))]

    signs: list[dict[str, Any]] = []
    detected_seq: list[str | None] = []
    confidences: list[float] = []
    any_no_hands = False
    any_low_conf = False

    for idx, (start_s, end_s) in enumerate(segments, 1):
        seg_item: dict[str, Any] = {
            "index": idx,
            "start": start_s,
            "end": end_s,
        }
        try:
            feats = clip_features(video_path, start_s, end_s)
            pred_word, conf, top3 = predict_clip(model, feats, classes, top_k=3)
            conf_val = float(conf)
            confidences.append(conf_val)
            is_conf = conf_val >= confidence_threshold
            if not is_conf:
                any_low_conf = True

            norm_pred = _normalize_word(pred_word)
            seg_item.update(
                predicted=pred_word,
                confidence=round(conf_val, 4),
                top3=[{"word": w, "probability": round(float(p), 4)} for w, p in top3],
                word=norm_pred if is_conf else None,
                status="ok" if is_conf else "low_confidence",
            )
            detected_seq.append(norm_pred if is_conf else None)
        except NoHandsDetected:
            any_no_hands = True
            seg_item.update(
                predicted=None,
                confidence=0.0,
                top3=[],
                word=None,
                status="no_hands",
            )
        except Exception as exc:
            any_low_conf = True
            seg_item.update(
                predicted=None,
                confidence=0.0,
                top3=[],
                word=None,
                status="error",
                error=str(exc),
            )

        signs.append(seg_item)

    avg_conf = round(sum(confidences) / len(confidences), 4) if confidences else 0.0
    valid_words = [w for w in detected_seq if w]
    transcript_like = " ".join(valid_words)

    if not signs or (any_no_hands and not valid_words):
        needs_review = True
        status = "Escalated"
        score = 0.0
        ops = []
    else:
        ops, correct_count = _align_sequence(expected_words, detected_seq)
        if expected_words:
            ratio = correct_count / len(expected_words)
            score = round(max(0.0, min(float(max_marks), ratio * float(max_marks))), 2)
        else:
            score = round(float(max_marks), 2) if valid_words else 0.0

        needs_review = (avg_conf < REVIEW_CONFIDENCE_FLOOR) or any_low_conf or any_no_hands
        status = "Escalated" if needs_review else "Accepted"

    primary_pred = signs[0]["predicted"] if signs else None

    return {
        "transcript": transcript_like,
        "predicted_sign": primary_pred,
        "detected_sequence": valid_words,
        "signs": signs,
        "video_duration_s": round(float(duration), 2),
        "segments_found": len(segments),
        "primary_confidence": avg_conf,
        "final_confidence": avg_conf,
        "selected_evaluator": "isl_two_stream_lstm",
        "fallback_triggered": False,
        "needs_review": needs_review,
        "status": status,
        "score": score,
    }


def evaluate_sign_submission(
    media_map: dict[str, str],
    questions: list,
) -> tuple[float, dict, str]:
    """
    media_map: {str(question.id): saved_video_path} or {"_default": saved_video_path}
    Returns: (total_score, sign_answers_dict, submission_status)
    """
    total_score = 0.0
    sign_answers: dict[str, Any] = {}
    any_escalated = False

    for q in questions:
        qid = str(q.id)
        video_path = media_map.get(qid) or media_map.get("_default")

        if not video_path or not os.path.exists(video_path):
            sign_answers[qid] = {
                "transcript": "",
                "predicted_sign": None,
                "detected_sequence": [],
                "score": 0.0,
                "status": "Missing Video",
                "needs_review": True,
            }
            any_escalated = True
            continue

        res = evaluate_single_video(
            video_path=video_path,
            expected_answer=q.correct_answer or "",
            max_marks=float(q.marks or 1.0),
        )
        total_score += res["score"]
        if res.get("status") == "Escalated" or res.get("needs_review"):
            any_escalated = True

        sign_answers[qid] = res

    final_status = "submitted" if any_escalated else "evaluated"
    return round(total_score, 2), sign_answers, final_status