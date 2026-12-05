"""Assessment report building and saving (JSON + CSV)."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
import re

import pandas as pd


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return cleaned or "student"


def build_report(*, student_name: str, student_id: str, teacher_name: str, sentence_label: str,
                 video_name: str, rows: list[dict], comments: str = "") -> dict:
    """rows: dicts with keys sign, start, end, predicted, confidence, top3, status, teacher_verdict."""
    total = len(rows)
    correct = sum(1 for r in rows if r["teacher_verdict"] == "Correct")
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "student_name": student_name,
        "student_id": student_id,
        "teacher_name": teacher_name,
        "sentence": sentence_label,
        "video": video_name,
        "signs_total": total,
        "signs_correct_by_teacher": correct,
        "score_percent": round(100.0 * correct / total, 1) if total else 0.0,
        "teacher_comments": comments,
        "signs": rows,
    }


def save_report(report: dict, reports_dir: Path) -> tuple[Path, Path]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = f"{_slug(report['student_id'] or report['student_name'])}_{stamp}"
    json_path = reports_dir / f"{base}.json"
    csv_path = reports_dir / f"{base}.csv"

    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    frame = pd.DataFrame([
        {
            "student_name": report["student_name"],
            "student_id": report["student_id"],
            "sentence": report["sentence"],
            "sign_no": i + 1,
            "expected_sign": r["sign"],
            "start_s": r["start"],
            "end_s": r["end"],
            "predicted_sign": r["predicted"],
            "confidence": r["confidence"],
            "top3": "; ".join(f"{w} ({p:.2f})" for w, p in r["top3"]),
            "model_status": r["status"],
            "teacher_verdict": r["teacher_verdict"],
        }
        for i, r in enumerate(report["signs"])
    ])
    frame.to_csv(csv_path, index=False, encoding="utf-8-sig")
    return json_path, csv_path
