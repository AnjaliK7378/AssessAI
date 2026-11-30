import os
from pathlib import Path
from typing import Any
import cv2

# Tanvi's run_omr module import (agar backend/services/run_omr.py mein rakha hai)
import services.run_omr as omr


def evaluate_omr_submission(
    image_path: str,
    questions: list[Any],
    numbering: str = "col",
) -> tuple[float | None, dict[str, Any], str]:
    """
    Evaluates an uploaded OMR sheet against the assessment's database Question objects.
    Returns: (score, answers_dict, submission_status)
    """
    n_questions = len(questions)
    if n_questions == 0:
        return 0.0, {}, "evaluated"

    # Dynamically match the assessment's question count (default in Tanvi's script is 30)
    original_questions_const = omr.QUESTIONS
    omr.QUESTIONS = n_questions

    try:
        image = cv2.imread(str(image_path), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("Could not read uploaded OMR image.")

        best, why_last = None, "no result"
        for scale in omr.SCALE_TRIES:
            res, why = omr.analyse_at_scale(image, scale, numbering)
            if res is None:
                why_last = why
                continue
            if best is None or res["info"]["bubbles_found"] > best["info"]["bubbles_found"]:
                best = res
            if best["info"]["bubbles_found"] >= omr.GOOD_ENOUGH * n_questions * omr.N_OPT:
                break

        if best is None or best["info"]["bubbles_found"] < omr.MIN_ACCEPT * n_questions * omr.N_OPT:
            # Grid detect nahi hua to crash mat karo—teacher review ke liye 'submitted' rakho
            return None, {
                "_omr_status": "IMAGE_REVIEW",
                "_omr_error": f"Could not read the {n_questions}-question answer grid ({why_last}).",
            }, "submitted"

        # Save annotated sheet alongside uploaded image for teacher/student debugging
        annotated_img = omr.annotate(best)
        p = Path(image_path)
        annotated_path = p.with_name(f"{p.stem}_annotated.jpg")
        cv2.imwrite(str(annotated_path), annotated_img, [cv2.IMWRITE_JPEG_QUALITY, 92])

        records = best["records"]
        score = 0.0
        answers_payload: dict[str, Any] = {}
        needs_review = False

        for idx, question in enumerate(questions):
            rec = records[idx] if idx < len(records) else {"Answer": "BLANK", "Status": "BLANK"}
            detected = (rec.get("Answer") or "BLANK").strip().upper()
            q_status = rec.get("Status") or "DETECTED"

            answers_payload[str(question.id)] = detected
            if q_status != "DETECTED":
                needs_review = True

            correct = (question.correct_answer or "").strip().upper()
            accepted = [opt.strip() for opt in correct.split("/") if opt.strip()]

            if detected in accepted:
                score += float(question.marks or 0.0)

        answers_payload["_omr_annotated_file"] = annotated_path.name
        answers_payload["_omr_meta"] = {
            "bubbles_found": best["info"]["bubbles_found"],
            "bubbles_total": best["info"]["bubbles_total"],
            "rotation_deg": best["info"]["rotation_deg"],
            "needs_review": needs_review,
            "warnings": best["info"]["warnings"],
        }

        return round(score, 2), answers_payload, "evaluated"

    finally:
        omr.QUESTIONS = original_questions_const