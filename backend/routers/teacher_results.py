from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func, delete

from database import get_db
from models import (
    Teacher,
    Student,
    Assessment,
    Question,
    Submission,
    SubmissionResponseItem,
)
from schemas import SubmissionReviewRequest
from dependencies import require_teacher

router = APIRouter(
    prefix="/teacher",
    tags=["Teacher Results"],
)


# ==========================================
# TEACHER DASHBOARD STATISTICS
# ==========================================

@router.get("/dashboard")
def get_teacher_dashboard(
    current_user: dict = Depends(require_teacher),
    db: Session = Depends(get_db),
):

    teacher_id = current_user["id"]

    # Assessments created by this teacher
    total_assessments = db.query(Assessment).filter(
        Assessment.teacher_id == teacher_id
    ).count()

    # Submissions belonging only to this teacher's assessments
    submissions_query = (
        db.query(Submission)
        .join(
            Assessment,
            Submission.assessment_id == Assessment.id
        )
        .filter(
            Assessment.teacher_id == teacher_id
        )
    )

    total_submissions = submissions_query.count()

    scored_statuses = ["evaluated", "finalized"]

    evaluated_submissions = submissions_query.filter(
        Submission.status.in_(scored_statuses)
    ).count()

    pending_submissions = submissions_query.filter(
        ~Submission.status.in_(scored_statuses)
    ).count()

    # Calculate average percentage from evaluated/finalized submissions
    evaluated_results = submissions_query.filter(
        Submission.status.in_(scored_statuses),
        Submission.score.isnot(None),
        Submission.total_marks > 0,
    ).all()

    if evaluated_results:
        average_score_percentage = round(
            sum(
                (submission.score / submission.total_marks) * 100
                for submission in evaluated_results
            ) / len(evaluated_results),
            2,
        )
    else:
        average_score_percentage = 0

    # Count unique students who submitted to this teacher
    total_students = (
        db.query(func.count(func.distinct(Submission.student_id)))
        .join(
            Assessment,
            Submission.assessment_id == Assessment.id
        )
        .filter(
            Assessment.teacher_id == teacher_id
        )
        .scalar()
    )

    return {
        "total_students": total_students or 0,
        "total_assessments": total_assessments,
        "total_submissions": total_submissions,
        "evaluated_submissions": evaluated_submissions,
        "pending_submissions": pending_submissions,
        "average_score_percentage": average_score_percentage,
    }


# ==========================================
# ALL STUDENT RESULTS
# ==========================================

@router.get("/results")
def get_teacher_results(
    current_user: dict = Depends(require_teacher),
    db: Session = Depends(get_db),
):

    teacher_id = current_user["id"]

    results = (
        db.query(
            Submission.id.label("submission_id"),
            Student.id.label("student_id"),
            Student.full_name.label("student_name"),
            Student.class_name.label("class_name"),
            Student.roll_number.label("roll_number"),
            Assessment.id.label("assessment_id"),
            Assessment.title.label("assessment_title"),
            Assessment.subject.label("subject"),
            Assessment.modality.label("modality"),
            Submission.score.label("score"),
            Submission.total_marks.label("total_marks"),
            Submission.status.label("status"),
            Submission.submitted_at.label("submitted_at"),
        )
        .join(
            Student,
            Submission.student_id == Student.id
        )
        .join(
            Assessment,
            Submission.assessment_id == Assessment.id
        )
        .filter(
            Assessment.teacher_id == teacher_id
        )
        .order_by(
            Submission.submitted_at.desc()
        )
        .all()
    )

    return [
        {
            "submission_id": row.submission_id,
            "student_id": row.student_id,
            "student_name": row.student_name,
            "class_name": row.class_name,
            "roll_number": row.roll_number,
            "assessment_id": row.assessment_id,
            "assessment_title": row.assessment_title,
            "subject": row.subject,
            "modality": row.modality,
            "score": row.score,
            "total_marks": row.total_marks,
            "status": row.status,
            "submitted_at": row.submitted_at,
        }
        for row in results
    ]



# ==========================================
# ALL STUDENTS FOR TEACHER
# ==========================================

@router.get("/students")
def get_teacher_students(
    current_user: dict = Depends(require_teacher),
    db: Session = Depends(get_db),
):

    teacher_id = current_user["id"]

    assessment_count = (
        db.query(func.count(Submission.id))
        .join(
            Assessment,
            Submission.assessment_id == Assessment.id,
        )
        .filter(
            Submission.student_id == Student.id,
            Assessment.teacher_id == teacher_id,
        )
        .correlate(Student)
        .scalar_subquery()
    )

    students = (
        db.query(
            Student.id,
            Student.full_name,
            Student.email,
            Student.class_name,
            Student.roll_number,
            Student.created_at,
            assessment_count.label("assessment_count"),
        )
        .order_by(Student.id.asc())
        .all()
    )

    return [
        {
            "id": student.id,
            "full_name": student.full_name,
            "email": student.email,
            "class_name": student.class_name,
            "roll_number": student.roll_number,
            "created_at": student.created_at,
            "assessment_count": student.assessment_count or 0,
        }
        for student in students
    ]



# ==========================================
# REMOVE STUDENT (DASHBOARD + DATABASE)
# ==========================================

@router.delete("/students/{student_id}")
def delete_student(
    student_id: int,
    current_user: dict = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    student = db.query(Student).filter(Student.id == student_id).first()
    if not student:
        raise HTTPException(
            status_code=404,
            detail="Student not found.",
        )

    # Remove linked response items and submissions first to avoid FK errors
    submission_ids = [
        row.id
        for row in db.query(Submission.id)
        .filter(Submission.student_id == student_id)
        .all()
    ]

    if submission_ids:
        db.execute(
            delete(SubmissionResponseItem).where(
                SubmissionResponseItem.submission_id.in_(submission_ids)
            )
        )
        db.execute(
            delete(Submission).where(Submission.id.in_(submission_ids))
        )

    db.delete(student)
    db.commit()

    return {
        "message": "Student removed successfully.",
        "student_id": student_id,
    }

# ==========================================
# SINGLE SUBMISSION DETAIL (SCREEN 10)
# ==========================================

@router.get("/submissions/{submission_id}")
def get_teacher_submission_detail(
    submission_id: int,
    current_user: dict = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    teacher_id = current_user["id"]

    row = (
        db.query(Submission, Student, Assessment)
        .join(Student, Submission.student_id == Student.id)
        .join(Assessment, Submission.assessment_id == Assessment.id)
        .filter(
            Submission.id == submission_id,
            Assessment.teacher_id == teacher_id,
        )
        .first()
    )

    if not row:
        raise HTTPException(
            status_code=404,
            detail="Submission not found or access denied.",
        )

    submission, student, assessment = row

    items = (
        db.query(SubmissionResponseItem, Question)
        .join(Question, SubmissionResponseItem.question_id == Question.id)
        .filter(SubmissionResponseItem.submission_id == submission.id)
        .order_by(Question.question_number.asc())
        .all()
    )

    responses_data = []
    for resp_item, question in items:
        effective_score = (
            resp_item.teacher_override_score
            if resp_item.teacher_override_score is not None
            else resp_item.ai_score
        )
        responses_data.append(
            {
                "response_id": resp_item.id,
                "question_id": question.id,
                "question_number": question.question_number,
                "question_text": question.question_text,
                "expected_answer": question.correct_answer,
                "max_marks": question.marks,
                "modality": resp_item.modality,
                "media_url": resp_item.media_url,
                "raw_output": resp_item.raw_output,
                "ai_score": resp_item.ai_score,
                "teacher_override_score": resp_item.teacher_override_score,
                "effective_score": effective_score,
                "confidence_score": resp_item.confidence_score,
                "is_low_confidence": resp_item.is_low_confidence,
                "ai_feedback": resp_item.ai_feedback,
                "teacher_comment": resp_item.teacher_comment,
            }
        )

    return {
        "submission_id": submission.id,
        "reference_code": submission.reference_code,
        "student_id": student.id,
        "student_name": student.full_name,
        "student_email": student.email,
        "class_name": student.class_name,
        "roll_number": student.roll_number,
        "assessment_id": assessment.id,
        "assessment_title": assessment.title,
        "assessment_description": assessment.description,
        "subject": assessment.subject,
        "score": submission.score,
        "total_marks": submission.total_marks,
        "status": submission.status,
        "submitted_at": submission.submitted_at,
        "low_confidence_count": sum(
            1 for item in responses_data if item["is_low_confidence"]
        ),
        "responses": responses_data,
    }


# ==========================================
# OVERRIDE SCORES & FINALIZE (SCREEN 10)
# ==========================================

@router.patch("/submissions/{submission_id}/review")
def review_submission_scores(
    submission_id: int,
    payload: SubmissionReviewRequest,
    current_user: dict = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    teacher_id = current_user["id"]

    row = (
        db.query(Submission, Assessment)
        .join(Assessment, Submission.assessment_id == Assessment.id)
        .filter(
            Submission.id == submission_id,
            Assessment.teacher_id == teacher_id,
        )
        .first()
    )

    if not row:
        raise HTTPException(
            status_code=404,
            detail="Submission not found or access denied.",
        )

    submission, _assessment = row

    override_map = {
        item.response_id: item for item in payload.overrides
    }

    response_items = (
        db.query(SubmissionResponseItem)
        .filter(SubmissionResponseItem.submission_id == submission.id)
        .all()
    )

    new_total = 0.0
    for resp_item in response_items:
        if resp_item.id in override_map:
            override_input = override_map[resp_item.id]
            resp_item.teacher_override_score = override_input.teacher_override_score
            resp_item.teacher_comment = override_input.teacher_comment
            resp_item.is_low_confidence = False

        effective = (
            resp_item.teacher_override_score
            if resp_item.teacher_override_score is not None
            else resp_item.ai_score
        )
        new_total += effective

    if response_items:
        submission.score = round(new_total, 2)

    if payload.finalize:
        submission.status = "finalized"

    db.commit()
    db.refresh(submission)

    return {
        "submission_id": submission.id,
        "score": submission.score,
        "total_marks": submission.total_marks,
        "status": submission.status,
    }