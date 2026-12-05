import json
import os
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy import func
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile as StarletteUploadFile
from services.semantic_judge import evaluate_semantic_meaning
from database import get_db
from dependencies import get_current_user
from models import Assessment, AssessmentAttempt, Question, Submission
from schemas import SubmissionCreate, SubmissionResponse
from services.omr_evaluator import evaluate_omr_submission
from services.verbal_evaluator import evaluate_verbal_submission
from services.sign_evaluator import evaluate_sign_submission

router = APIRouter(
    prefix="/submissions",
    tags=["Submissions"],
)

SUBMISSIONS_UPLOAD_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "uploads", "submissions")
)
os.makedirs(SUBMISSIONS_UPLOAD_DIR, exist_ok=True)


# Convert database datetime into timezone-aware UTC.
def to_utc(value):
    if value is None:
        return None

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def normalize_modality(raw_modality: str | None) -> str:
    mod = (raw_modality or "").strip().lower()
    if mod == "speech":
        return "verbal"
    if mod == "sign_language":
        return "sign"
    return mod


@router.post(
    "/",
    response_model=SubmissionResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_assessment(
    submission_data: SubmissionCreate,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Only students can submit assessments.
    if current_user["role"] != "student":
        raise HTTPException(
            status_code=403,
            detail="Only students can submit assessments.",
        )

    student = current_user["user"]
    now = datetime.now(timezone.utc)

    # Find the assessment.
    assessment = (
        db.query(Assessment)
        .filter(
            Assessment.id == submission_data.assessment_id,
            Assessment.status == "active",
            func.lower(func.trim(Assessment.class_name))
            == func.lower(func.trim(student.class_name)),
        )
        .first()
    )

    if not assessment:
        raise HTTPException(
            status_code=404,
            detail="Assessment not found or unavailable.",
        )

    # Fetch the student's active attempt for this assessment.
    attempt = (
        db.query(AssessmentAttempt)
        .filter(
            AssessmentAttempt.student_id == student.id,
            AssessmentAttempt.assessment_id == assessment.id,
        )
        .order_by(AssessmentAttempt.id.desc())
        .first()
    )

    if not attempt:
        raise HTTPException(
            status_code=404,
            detail="No assessment attempt found for this assessment.",
        )

    # Check effective assessment deadline (earliest of attempt expiry or assessment end_time).
    deadlines = []

    if attempt.expires_at:
        deadlines.append(to_utc(attempt.expires_at))

    if assessment.end_time:
        deadlines.append(to_utc(assessment.end_time))

    if deadlines:
        effective_deadline = min(deadlines)

        if now >= effective_deadline:
            attempt.status = "expired"
            db.commit()

            raise HTTPException(
                status_code=403,
                detail="Assessment submission deadline has expired.",
            )

    if attempt.status != "in_progress":
        raise HTTPException(
            status_code=403,
            detail="Your assessment attempt is no longer active.",
        )

    # Fetch assessment questions.
    questions = (
        db.query(Question)
        .filter(Question.assessment_id == assessment.id)
        .all()
    )

    if not questions:
        raise HTTPException(
            status_code=400,
            detail="Assessment contains no questions.",
        )

    # Validate submitted question IDs.
    question_ids = {str(question.id) for question in questions}

    for submitted_question_id in submission_data.answers:
        if submitted_question_id not in question_ids:
            raise HTTPException(
                status_code=400,
                detail="Invalid question ID in submitted answers.",
            )

    # Require all answers for MCQ assessments.
    modality = normalize_modality(assessment.modality or "mcq")

    if modality == "mcq":
        unanswered = question_ids - set(submission_data.answers.keys())

        if unanswered:
            raise HTTPException(
                status_code=400,
                detail="Please answer all questions before submitting.",
            )

    # Evaluate MCQ answers.
    score = 0.0
    total_marks = sum(question.marks for question in questions)

    if modality == "mcq":
        for question in questions:
            student_answer = submission_data.answers.get(str(question.id), "")
            correct_answer = question.correct_answer or ""

            if (
                student_answer.strip().casefold()
                == correct_answer.strip().casefold()
            ):
                score += question.marks

        submission_status = "evaluated"
    else:
        # Multimodal assessments are evaluated via /submissions/multimodal.
        submission_status = "submitted"

    answers_json = json.dumps(submission_data.answers)

    new_submission = Submission(
        student_id=student.id,
        assessment_id=assessment.id,
        answers=answers_json,
        score=score if modality == "mcq" else None,
        total_marks=total_marks,
        status=submission_status,
    )

    # Complete attempt and save submission together.
    try:
        db.add(new_submission)
        attempt.status = "completed"
        attempt.completed_at = now

        db.commit()
        db.refresh(new_submission)
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Unable to save submission.",
        )

    return new_submission


@router.post(
    "/multimodal",
    response_model=SubmissionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def submit_multimodal_assessment(
    request: Request,
    assessment_id: int = Form(...),
    answers: str = Form("{}"),
    file: UploadFile | None = File(default=None),
    omr_image: UploadFile | None = File(default=None),
    image: UploadFile | None = File(default=None),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user["role"] != "student":
        raise HTTPException(
            status_code=403,
            detail="Only students can submit assessments.",
        )

    student = current_user["user"]
    now = datetime.now(timezone.utc)

    assessment = (
        db.query(Assessment)
        .filter(
            Assessment.id == assessment_id,
            Assessment.status == "active",
            func.lower(func.trim(Assessment.class_name))
            == func.lower(func.trim(student.class_name)),
        )
        .first()
    )

    if not assessment:
        raise HTTPException(
            status_code=404,
            detail="Assessment not found or unavailable.",
        )

    attempt = (
        db.query(AssessmentAttempt)
        .filter(
            AssessmentAttempt.student_id == student.id,
            AssessmentAttempt.assessment_id == assessment.id,
        )
        .order_by(AssessmentAttempt.id.desc())
        .first()
    )

    if not attempt:
        raise HTTPException(
            status_code=404,
            detail="No assessment attempt found for this assessment.",
        )

    deadlines = []
    if attempt.expires_at:
        deadlines.append(to_utc(attempt.expires_at))
    if assessment.end_time:
        deadlines.append(to_utc(assessment.end_time))

    if deadlines and now >= min(deadlines):
        attempt.status = "expired"
        db.commit()
        raise HTTPException(
            status_code=403,
            detail="Assessment submission deadline has expired.",
        )

    if attempt.status != "in_progress":
        raise HTTPException(
            status_code=403,
            detail="Your assessment attempt is no longer active.",
        )

    questions = (
        db.query(Question)
        .filter(Question.assessment_id == assessment.id)
        .order_by(Question.id.asc())
        .all()
    )

    if not questions:
        raise HTTPException(
            status_code=400,
            detail="Assessment contains no questions.",
        )

    modality = normalize_modality(assessment.modality)
    saved_file_path = None
    audio_map: dict[str, str] = {}
    saved_files_list: list[str] = []

    # Collect all uploaded files from multipart form (supports single OMR/audio or per-question media files)
    form_data = await request.form()
    seen_uploads = set()

    candidate_items: list[tuple[str, UploadFile | StarletteUploadFile]] = []
    for field_name, value in form_data.multi_items():
        if isinstance(value, (UploadFile, StarletteUploadFile)) and value.filename:
            candidate_items.append((field_name, value))
            seen_uploads.add(id(value))

    for fallback_name, fallback_file in [
        ("file", file),
        ("omr_image", omr_image),
        ("image", image),
    ]:
        if fallback_file and fallback_file.filename and id(fallback_file) not in seen_uploads:
            candidate_items.append((fallback_name, fallback_file))

    for field_name, upload in candidate_items:
        default_ext = ".webm" if modality in {"verbal", "sign"} else ".png"
        ext = os.path.splitext(upload.filename)[1] or default_ext
        unique_name = f"sub_{assessment.id}_{student.id}_{uuid.uuid4().hex[:8]}{ext}"
        file_path = os.path.join(SUBMISSIONS_UPLOAD_DIR, unique_name)

        content = await upload.read()
        if not content:
            continue

        with open(file_path, "wb") as f:
            f.write(content)

        saved_files_list.append(os.path.basename(file_path))
        if not saved_file_path:
            saved_file_path = file_path

        # Map media files by question ID (e.g., "file_15", "audio_15", or "15") or fallback "_default"
        digits = "".join(ch for ch in field_name if ch.isdigit())
        if digits:
            audio_map[digits] = file_path
        elif "_default" not in audio_map:
            audio_map["_default"] = file_path

    try:
        parsed_answers = json.loads(answers) if answers else {}
        if not isinstance(parsed_answers, dict):
            parsed_answers = {}
    except Exception:
        parsed_answers = {}

    total_marks = sum(question.marks for question in questions)
    score = None
    submission_status = "submitted"

    if modality == "omr":
        if not saved_file_path:
            raise HTTPException(
                status_code=400,
                detail="Please upload an OMR sheet image before submitting.",
            )
        omr_score, omr_answers, submission_status = evaluate_omr_submission(
            saved_file_path,
            questions,
        )
        score = omr_score
        parsed_answers.update(omr_answers)

    elif modality == "verbal":
        if not audio_map:
            raise HTTPException(
                status_code=400,
                detail="Please record or upload your spoken audio answer before submitting.",
            )
        verbal_score, verbal_answers, submission_status = evaluate_verbal_submission(
            audio_map,
            questions,
            vlm_client=lambda **kwargs: evaluate_semantic_meaning(
                question_text=kwargs.get("question_text", ""),
                reference_answer=kwargs.get("reference_answer", ""),
                transcript=kwargs.get("transcript", ""),
                max_marks=kwargs.get("max_marks", 1.0),
            ),
        )
        score = verbal_score
        parsed_answers.update(verbal_answers)
        parsed_answers["_evaluation_meta"] = {
            "modality": "verbal",
            "fallback_triggered_count": sum(
                1
                for item in verbal_answers.values()
                if isinstance(item, dict) and item.get("fallback_triggered")
            ),
            "needs_review_count": sum(
                1
                for item in verbal_answers.values()
                if isinstance(item, dict) and item.get("needs_review")
            ),
        }

    elif modality == "sign":
     if not audio_map:
         raise HTTPException(
             status_code=400,
             detail="Please upload or record your sign language video before submitting.",
         )
     sign_score, sign_answers, submission_status = evaluate_sign_submission(
         audio_map,
         questions,
     )
     score = sign_score
     parsed_answers.update(sign_answers)
     parsed_answers["_evaluation_meta"] = {
         "modality": "sign",
         "fallback_triggered_count": 0,
         "needs_review_count": sum(
             1
             for item in sign_answers.values()
             if isinstance(item, dict) and item.get("needs_review")
         ),
     }

    if saved_file_path:
        parsed_answers["_uploaded_file"] = os.path.basename(saved_file_path)
    if len(saved_files_list) > 1:
        parsed_answers["_uploaded_files"] = saved_files_list

    new_submission = Submission(
        student_id=student.id,
        assessment_id=assessment.id,
        answers=json.dumps(parsed_answers),
        score=score,
        total_marks=total_marks,
        status=submission_status,
    )

    try:
        db.add(new_submission)
        attempt.status = "completed"
        attempt.completed_at = now
        db.commit()
        db.refresh(new_submission)
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Unable to save multimodal submission.",
        )

    return new_submission