"""End-to-end pipeline: video -> detected sign sequence (JSON) -> cross-check against the expected answer.

Steps:
  1. extract_signs():  find sign segments in the video (hand visibility), classify each
                       with the hybrid model, return a JSON-ready dict.
  2. cross_check():    align the detected word sequence with the expected answer, so one
                       missed or extra sign does not shift every later word.
"""
from __future__ import annotations

from src.isl_common import (
    NoHandsDetected, clip_features, detect_hand_presence, predict_clip, suggest_segments,
)

UNSURE = None  # used when the model's confidence is below the threshold


def extract_signs(video_path, model, classes: list[str], threshold: float = 0.5,
                  top_k: int = 3, sample_fps: float = 10.0, progress=None) -> dict:
    times, present, duration = detect_hand_presence(video_path, sample_fps=sample_fps)
    segments = suggest_segments(times, present, duration)

    signs = []
    for i, (start, end) in enumerate(segments, 1):
        item = {"index": i, "start": start, "end": end}
        try:
            feats = clip_features(video_path, start, end)
            pred, conf, top = predict_clip(model, feats, classes, top_k=top_k)
            confident = conf >= threshold
            item.update(
                predicted=pred,
                confidence=round(float(conf), 4),
                top3=[{"word": w, "probability": round(float(p), 4)} for w, p in top],
                word=pred if confident else UNSURE,
                status="ok" if confident else "low_confidence",
            )
        except NoHandsDetected:
            item.update(predicted=None, confidence=0.0, top3=[], word=UNSURE, status="no_hands")
        except Exception as exc:  # one bad segment should not stop the whole video
            item.update(predicted=None, confidence=0.0, top3=[], word=UNSURE,
                        status="error", error=str(exc))
        signs.append(item)
        if progress:
            progress(i, len(segments))

    return {
        "video_duration_s": round(float(duration), 2),
        "segments_found": len(segments),
        "confidence_threshold": threshold,
        # segments with no hands or errors are not signs, so they stay out of the sequence
        "detected_sequence": [s["word"] for s in signs if s["status"] in ("ok", "low_confidence")],
        "signs": signs,
    }


def align(expected: list[str], detected: list[str | None]):
    """Edit-distance alignment. Returns (operations, number_of_correct_signs).

    Operation types: correct, wrong (substituted or unsure), missing (expected but not detected),
    extra (detected but not expected).
    """
    n, m = len(expected), len(detected)

    def sub_cost(e, d):
        return 0 if (d is not None and e == d) else 1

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

    ops = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and cost[i][j] == cost[i - 1][j - 1] + sub_cost(expected[i - 1], detected[j - 1]):
            e, d = expected[i - 1], detected[j - 1]
            ops.append({"type": "correct" if sub_cost(e, d) == 0 else "wrong", "expected": e, "detected": d})
            i, j = i - 1, j - 1
        elif i > 0 and cost[i][j] == cost[i - 1][j] + 1:
            ops.append({"type": "missing", "expected": expected[i - 1], "detected": None})
            i -= 1
        else:
            ops.append({"type": "extra", "expected": None, "detected": detected[j - 1]})
            j -= 1
    ops.reverse()
    correct = sum(1 for op in ops if op["type"] == "correct")
    return ops, correct


def cross_check(expected: list[str], extraction: dict) -> dict:
    detected = extraction["detected_sequence"]
    ops, correct = align(expected, detected)
    total = len(expected)
    return {
        "expected": expected,
        "detected_sequence": detected,
        "alignment": ops,
        "correct": correct,
        "total_expected": total,
        "score_percent": round(100.0 * correct / total, 1) if total else 0.0,
        "missing": sum(1 for op in ops if op["type"] == "missing"),
        "wrong": sum(1 for op in ops if op["type"] == "wrong"),
        "extra": sum(1 for op in ops if op["type"] == "extra"),
    }
