from pathlib import Path
from typing import Any
import cv2

import services.run_omr as omr


def evaluate_omr_submission(
    image_path: str,
    questions: list[Any],
    numbering: str = "auto",
) -> tuple[float | None, dict[str, Any], str]:
    """
    Evaluates an uploaded OMR sheet dynamically (any question count 5..300, 4 or 5 options)
    against the assessment's database Question objects.
    Returns: (score, answers_dict, submission_status)
    """
    n_questions = len(questions)
    if n_questions == 0:
        return 0.0, {}, "evaluated"

    try:
        # Automatically handles multi-scale tries, tilt, upside-down flip,
        # dynamic question count (5..300), and 4 vs 5 options (A-D / A-E)
        best = omr.process_image(
            Path(image_path),
            numbering=numbering,
            assume_upright=False,
        )
    except omr.LayoutReview as exc:
        return None, {
            "_omr_status": "LAYOUT_REVIEW",
            "_omr_error": str(exc),
        }, "submitted"
    except Exception as exc:
        return None, {
            "_omr_status": "IMAGE_REVIEW",
            "_omr_error": str(exc),
        }, "submitted"

    info = best["info"]
    detected_q = info["questions"]
    detected_opt = info["options"]

    # Save annotated sheet alongside uploaded image for teacher/student review
    annotated_img = omr.annotate(best)
    p = Path(image_path)
    annotated_path = p.with_name(f"{p.stem}_annotated.jpg")
    cv2.imwrite(str(annotated_path), annotated_img, [cv2.IMWRITE_JPEG_QUALITY, 92])

    # Guard if detected question count does not match assessment questions
    if detected_q != n_questions:
        return None, {
            "_omr_status": "KEY_MISMATCH",
            "_omr_error": (
                f"Detected {detected_q} questions on OMR sheet, "
                f"but assessment has {n_questions} questions."
            ),
            "_omr_annotated_file": annotated_path.name,
            "_omr_meta": {
                "detected_questions": detected_q,
                "expected_questions": n_questions,
                "detected_options": detected_opt,
                "bubbles_found": info["bubbles_found"],
                "bubbles_total": info["bubbles_total"],
                "rotation_deg": info["rotation_deg"],
                "upside_down_fixed": info["upside_down"],
                "needs_review": True,
                "warnings": info["warnings"],
                "layout_review": info["layout_review"],
            },
        }, "submitted"

    records = best["records"]
    score = 0.0
    answers_payload: dict[str, Any] = {}
    needs_review = bool(info["layout_review"])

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
        "detected_questions": detected_q,
        "detected_options": detected_opt,
        "layout": info["layout"],
        "numbering": info["numbering"],
        "bubbles_found": info["bubbles_found"],
        "bubbles_total": info["bubbles_total"],
        "rotation_deg": info["rotation_deg"],
        "upside_down_fixed": info["upside_down"],
        "needs_review": needs_review,
        "warnings": info["warnings"],
        "layout_review": info["layout_review"],
    }

    return round(score, 2), answers_payload, "evaluated"