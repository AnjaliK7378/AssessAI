
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


# -------------------------
# Question Schemas
# -------------------------
class QuestionCreate(BaseModel):
    question_number: int = Field(gt=0)
    question_text: str = Field(min_length=1)
    question_type: str = "descriptive"
    options: Optional[str] = None
    correct_answer: Optional[str] = None
    marks: float = Field(default=1.0, gt=0)
    modality_constraints: Optional[str] = None


class QuestionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    assessment_id: int
    question_number: int
    question_text: str
    question_type: str
    options: Optional[str] = None
    correct_answer: Optional[str] = None
    marks: float
    modality_constraints: Optional[str] = None


# -------------------------
# Assessment Schemas
# -------------------------

class AssessmentCreate(BaseModel):
    assessment_code: str = Field(min_length=1, max_length=20)
    title: str = Field(min_length=1, max_length=200)
    subject: str = Field(min_length=1, max_length=100)
    class_name: str = Field(min_length=1, max_length=50)
    description: Optional[str] = None

    modality: str = Field(min_length=1, max_length=100)
    omr_template_url: Optional[str] = None
    status: str = "draft"

    # Assessment timing settings
    duration_minutes: int = Field(default=30, gt=0)
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None

    questions: list[QuestionCreate] = Field(default_factory=list)


class AssessmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    assessment_code: str
    title: str
    subject: str
    class_name: str
    description: Optional[str] = None
    modality: str
    omr_template_url: Optional[str] = None
    status: str
    total_questions: int

    # Assessment timing settings
    duration_minutes: int
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None

    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    questions: list[QuestionResponse] = Field(default_factory=list)


# -------------------------
# AUTHENTICATION SCHEMAS
# -------------------------

from pydantic import EmailStr


class TeacherRegister(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    subject: Optional[str] = None


class StudentRegister(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    class_name: str = Field(min_length=1, max_length=50)
    roll_number: Optional[str] = None


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    role: str


class AuthResponse(BaseModel):
    message: str
    access_token: str
    token_type: str
    role: str
    user: dict


# -------------------------
# SUBMISSION SCHEMAS
# -------------------------

class SubmissionCreate(BaseModel):
    assessment_id: int
    answers: dict[str, str]


class SubmissionResponseItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    question_id: int
    modality: str
    media_url: Optional[str] = None
    raw_output: Optional[str] = None
    ai_score: float
    confidence_score: float
    is_low_confidence: bool
    ai_feedback: Optional[str] = None
    teacher_override_score: Optional[float] = None
    teacher_comment: Optional[str] = None


class SubmissionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    student_id: int
    assessment_id: int
    reference_code: Optional[str] = None
    answers: str
    score: Optional[float] = None
    total_marks: float
    status: str
    submitted_at: Optional[datetime] = None
    responses: list[SubmissionResponseItemOut] = Field(default_factory=list)


# -------------------------
# TEACHER REVIEW & OVERRIDE SCHEMAS (SCREEN 10)
# -------------------------

class ResponseOverrideInput(BaseModel):
    response_id: int
    teacher_override_score: float = Field(ge=0)
    teacher_comment: Optional[str] = None


class SubmissionReviewRequest(BaseModel):
    overrides: list[ResponseOverrideInput] = Field(default_factory=list)
    finalize: bool = True
