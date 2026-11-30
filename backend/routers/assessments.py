import os
import uuid
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, status
from sqlalchemy.orm import Session
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from datetime import datetime, timedelta, timezone
from database import get_db
from models import Assessment, Question, AssessmentAttempt
from schemas import AssessmentCreate, AssessmentResponse
from dependencies import get_current_user, require_teacher


router = APIRouter(
    prefix="/assessments",
    tags=["Assessments"],
)


# ==========================================
# HELPER: GET UTC CURRENT TIME
# ==========================================

def get_current_utc():
    return datetime.now(timezone.utc)


# ==========================================
# HELPER: NORMALIZE DATABASE DATETIME
# ==========================================

def make_aware(value):
    if value is None:
        return None

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value


# ==========================================
# CREATE ASSESSMENT - TEACHER ONLY
# ==========================================

@router.post(
    "/",
    response_model=AssessmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_assessment(
    assessment_data: AssessmentCreate,
    current_user: dict = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    start_time = assessment_data.start_time
    end_time = assessment_data.end_time

    if start_time:
        start_time = make_aware(start_time)

    if end_time:
        end_time = make_aware(end_time)

    if start_time and end_time and end_time <= start_time:
        raise HTTPException(
            status_code=400,
            detail="Assessment closing time must be after opening time.",
        )

    new_assessment = Assessment(
        assessment_code=assessment_data.assessment_code,
        title=assessment_data.title,
        subject=assessment_data.subject,
        class_name=assessment_data.class_name,
        description=assessment_data.description,
        modality=assessment_data.modality,
        status="draft",
        duration_minutes=assessment_data.duration_minutes,
        start_time=start_time,
        end_time=end_time,
        teacher_id=current_user["id"],
        total_questions=len(assessment_data.questions),
        questions=[
            Question(**question.model_dump())
            for question in assessment_data.questions
        ],
    )

    try:
        db.add(new_assessment)
        db.commit()
        db.refresh(new_assessment)

        return new_assessment

    except IntegrityError:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Assessment code already exists.",
        )



TEMPLATE_UPLOAD_DIR = os.path.join(
    os.path.dirname(os.path.dirname(__file__)),
    "uploads",
    "templates",
)
os.makedirs(TEMPLATE_UPLOAD_DIR, exist_ok=True)


@router.post(
    "/with-template",
    response_model=AssessmentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_assessment_with_template(
    assessment_code: str = Form(...),
    title: str = Form(...),
    subject: str = Form(...),
    class_name: str = Form(...),
    description: Optional[str] = Form(None),
    modality: str = Form(...),
    duration_minutes: int = Form(30),
    start_time: Optional[datetime] = Form(None),
    end_time: Optional[datetime] = Form(None),
    questions_json: str = Form(...),
    omr_template: Optional[UploadFile] = File(None),
    current_user: dict = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    import json
    from schemas import QuestionCreate

    start_dt = make_aware(start_time)
    end_dt = make_aware(end_time)

    if start_dt and end_dt and end_dt <= start_dt:
        raise HTTPException(
            status_code=400,
            detail="Assessment closing time must be after opening time.",
        )

    try:
        raw_questions = json.loads(questions_json)
        parsed_questions = [QuestionCreate(**q) for q in raw_questions]
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="Invalid questions_json payload.",
        )

    template_url = None
    if omr_template and omr_template.filename:
        ext = os.path.splitext(omr_template.filename)[1] or ".png"
        saved_name = f"omr_tpl_{uuid.uuid4().hex}{ext}"
        saved_path = os.path.join(TEMPLATE_UPLOAD_DIR, saved_name)
        with open(saved_path, "wb") as f:
            f.write(await omr_template.read())
        template_url = f"/uploads/templates/{saved_name}"

    new_assessment = Assessment(
        assessment_code=assessment_code.strip().upper(),
        title=title,
        subject=subject,
        class_name=class_name,
        description=description,
        modality=modality,
        omr_template_url=template_url,
        status="draft",
        duration_minutes=duration_minutes,
        start_time=start_dt,
        end_time=end_dt,
        teacher_id=current_user["id"],
        total_questions=len(parsed_questions),
        questions=[Question(**q.model_dump()) for q in parsed_questions],
    )

    try:
        db.add(new_assessment)
        db.commit()
        db.refresh(new_assessment)
        return new_assessment
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Assessment code already exists.",
        )

# ==========================================
# GET ALL ASSESSMENTS
# ==========================================

@router.get("/", response_model=list[AssessmentResponse])
def get_assessments(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(Assessment)

    if current_user["role"] == "teacher":

        query = query.filter(
            Assessment.teacher_id == current_user["id"]
        )

    else:

        student = current_user["user"]

        query = query.filter(
            Assessment.status == "active",
            func.lower(func.trim(Assessment.class_name))
            == func.lower(func.trim(student.class_name)),
        )

    return query.order_by(Assessment.id.desc()).all()



@router.get("/code/{assessment_code}", response_model=AssessmentResponse)
def get_assessment_by_code(
    assessment_code: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    code = assessment_code.strip().upper()
    query = db.query(Assessment).filter(
        func.upper(func.trim(Assessment.assessment_code)) == code
    )

    if current_user["role"] == "teacher":
        query = query.filter(Assessment.teacher_id == current_user["id"])
    else:
        student = current_user["user"]
        query = query.filter(
            Assessment.status == "active",
            func.lower(func.trim(Assessment.class_name))
            == func.lower(func.trim(student.class_name)),
        )

    assessment = query.first()
    if assessment is None:
        raise HTTPException(
            status_code=404,
            detail="Assessment not found or unavailable.",
        )

    return assessment
# ==========================================
# GET ONE ASSESSMENT
# ==========================================

@router.get("/{assessment_id}", response_model=AssessmentResponse)
def get_assessment(
    assessment_id: int,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(Assessment).filter(
        Assessment.id == assessment_id
    )

    if current_user["role"] == "teacher":

        query = query.filter(
            Assessment.teacher_id == current_user["id"]
        )

    else:

        student = current_user["user"]

        query = query.filter(
            Assessment.status == "active",
            func.lower(func.trim(Assessment.class_name))
            == func.lower(func.trim(student.class_name)),
        )

    assessment = query.first()

    if assessment is None:
        raise HTTPException(
            status_code=404,
            detail="Assessment not found or access denied.",
        )

    return assessment


# ==========================================
# PUBLISH ASSESSMENT - OWNER TEACHER ONLY
# ==========================================

@router.patch(
    "/{assessment_id}/publish",
    response_model=AssessmentResponse,
)
def publish_assessment(
    assessment_id: int,
    current_user: dict = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    assessment = db.query(Assessment).filter(
        Assessment.id == assessment_id,
        Assessment.teacher_id == current_user["id"],
    ).first()

    if assessment is None:
        raise HTTPException(
            status_code=404,
            detail="Assessment not found or you do not own it.",
        )

    if assessment.status == "active":
        raise HTTPException(
            status_code=400,
            detail="Assessment is already published.",
        )

    if assessment.status == "completed":
        raise HTTPException(
            status_code=400,
            detail="Completed assessment cannot be published.",
        )

    if assessment.total_questions <= 0:
        raise HTTPException(
            status_code=400,
            detail="Assessment must contain at least one question.",
        )

    if assessment.start_time and assessment.end_time:

        if make_aware(assessment.end_time) <= make_aware(assessment.start_time):
            raise HTTPException(
                status_code=400,
                detail="Invalid assessment availability window.",
            )

    assessment.status = "active"

    db.commit()
    db.refresh(assessment)

    return assessment


# ==========================================
# START ASSESSMENT - STUDENT ONLY
# ==========================================

@router.post("/{assessment_id}/start")
def start_assessment(
    assessment_id: int,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user["role"] != "student":
        raise HTTPException(
            status_code=403,
            detail="Only students can start assessments.",
        )

    student = current_user["user"]

    assessment = db.query(Assessment).filter(
        Assessment.id == assessment_id,
        Assessment.status == "active",
        func.lower(func.trim(Assessment.class_name))
        == func.lower(func.trim(student.class_name)),
    ).first()

    if not assessment:
        raise HTTPException(
            status_code=404,
            detail="Assessment unavailable.",
        )

    now = get_current_utc()

    # Check assessment opening time
    if assessment.start_time:

        if now < make_aware(assessment.start_time):
            raise HTTPException(
                status_code=403,
                detail="Assessment has not started yet.",
            )

    # Check assessment closing time
    if assessment.end_time:

        if now >= make_aware(assessment.end_time):
            raise HTTPException(
                status_code=403,
                detail="Assessment submission window has closed.",
            )

    # Find existing attempt
    attempt = db.query(AssessmentAttempt).filter(
        AssessmentAttempt.student_id == student.id,
        AssessmentAttempt.assessment_id == assessment.id,
    ).first()

    # Continue an existing attempt if time remains
    if attempt and attempt.status == "in_progress":

        expires_at = make_aware(attempt.expires_at)

        remaining_seconds = max(
            0,
            int((expires_at - now).total_seconds()),
        )

        if remaining_seconds > 0:

            return {
                "message": "Existing attempt retrieved.",
                "attempt_id": attempt.id,
                "status": attempt.status,
                "started_at": attempt.started_at,
                "expires_at": attempt.expires_at,
                "remaining_seconds": remaining_seconds,
            }

        attempt.status = "expired"
        db.commit()

    # Prevent restarting completed assessments
    if attempt and attempt.status in [
        "submitted",
        "evaluated",
        "completed",
    ]:
        raise HTTPException(
            status_code=409,
            detail="You have already completed this assessment.",
        )

    # Calculate the student's individual duration and cap at assessment end_time.
    expires_at = now + timedelta(
        minutes=assessment.duration_minutes
    )

    if assessment.end_time:
        closing_time = make_aware(assessment.end_time)
        expires_at = min(expires_at, closing_time)

    # Reuse an expired attempt record
    if attempt:

        attempt.started_at = now
        attempt.expires_at = expires_at
        attempt.status = "in_progress"

        db.commit()
        db.refresh(attempt)

        return {
            "message": "Assessment restarted successfully.",
            "attempt_id": attempt.id,
            "status": attempt.status,
            "started_at": attempt.started_at,
            "expires_at": attempt.expires_at,
            "remaining_seconds": max(
                0,
                int((make_aware(attempt.expires_at) - now).total_seconds()),
            ),
        }

    # Create new attempt
    new_attempt = AssessmentAttempt(
        student_id=student.id,
        assessment_id=assessment.id,
        started_at=now,
        expires_at=expires_at,
        status="in_progress",
    )

    try:
        db.add(new_attempt)
        db.commit()
        db.refresh(new_attempt)
    except IntegrityError:
        db.rollback()
        existing = db.query(AssessmentAttempt).filter(
            AssessmentAttempt.student_id == student.id,
            AssessmentAttempt.assessment_id == assessment.id,
        ).first()
        if existing:
            return {
                "message": "Existing attempt retrieved.",
                "attempt_id": existing.id,
                "status": existing.status,
                "started_at": existing.started_at,
                "expires_at": existing.expires_at,
                "remaining_seconds": max(
                    0,
                    int((make_aware(existing.expires_at) - get_current_utc()).total_seconds()),
                ),
            }
        raise HTTPException(status_code=409, detail="Attempt already exists.")


# ==========================================
# GET ASSESSMENT ATTEMPT
# ==========================================

@router.get("/{assessment_id}/attempt")
def get_assessment_attempt(
    assessment_id: int,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user["role"] != "student":
        raise HTTPException(
            status_code=403,
            detail="Only students can access attempts.",
        )

    student = current_user["user"]

    attempt = db.query(AssessmentAttempt).filter(
        AssessmentAttempt.student_id == student.id,
        AssessmentAttempt.assessment_id == assessment_id,
    ).first()

    if not attempt:
        raise HTTPException(
            status_code=404,
            detail="No attempt found.",
        )

    now = get_current_utc()

    expires_at = make_aware(attempt.expires_at)

    remaining_seconds = max(
        0,
        int((expires_at - now).total_seconds()),
    )

    if remaining_seconds == 0 and attempt.status == "in_progress":

        attempt.status = "expired"
        db.commit()

    return {
        "attempt_id": attempt.id,
        "assessment_id": assessment_id,
        "status": attempt.status,
        "started_at": attempt.started_at,
        "expires_at": attempt.expires_at,
        "remaining_seconds": remaining_seconds,
    }
