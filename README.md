# 🎓 Multi-Modal Assessment & Intelligent Evaluation Platform

**One Unified Platform for MCQ, Template-Free Dynamic OMR, Verbal (Speech), and Sign Language Assessments**

---

## 📖 Table of Contents

1. [What Is This Project?](#-what-is-this-project)
2. [What Was Previous vs. What We Have Done](#-what-was-previous-vs-what-we-have-done)
3. [Visual Architecture & Processing Pipelines](#-visual-architecture--processing-pipelines)
4. [What Our Project Has (Core Modules & Capabilities)](#-what-our-project-has-core-modules--capabilities)
5. [How & Where This Project Is Helpful](#-how--where-this-project-is-helpful)
6. [How a New Person Can Use This Project (Step-by-Step Guide)](#-how-a-new-person-can-use-this-project-step-by-step-guide)
7. [Data Storage, Security & Safeguards](#-data-storage-security--safeguards)
8. [Project Folder Structure](#-project-folder-structure)

---

## 🌟 What Is This Project?

Traditional online exam systems force every student into a single rigid format—usually clicking radio buttons on a screen or scanning fixed-layout paper sheets.

This **Multi-Modal Assessment Platform** breaks that limitation by combining **four distinct assessment modalities** inside one unified web application:

1. **📝 MCQ (Standard Digital Quiz):** Classic online multiple-choice tests with instant scoring.
2. **📄 Dynamic OMR (Computer Vision Sheet Reader):** Upload a photo of a bubble sheet (5 to 300 questions, 4 options `A–D`) without needing rigid templates—OpenCV detects, straightens, reads, grades, and annotates it automatically.
3. **🎙️ Verbal (Spoken Assessment):** Students record/upload spoken audio answers per question, which are transcribed and evaluated for **semantic meaning** against reference answers.
4. **🤟 Sign Language (Video Assessment):** Students record/upload sign language video responses per question, evaluated automatically with review safeguards.

---

## 🔄 What Was Previous vs. What We Have Done

Understanding how this platform evolved shows why its design is practical and resilient:

| Area | ❌ What Was Previous (Limitations) | ✅ What We Have Done (Our Upgrades) |
| :--- | :--- | :--- |
| **Assessment Modes** | Siloed/separate tools for online quizzes, offline OMR sheets, and oral/accessible tests. | Built a single unified submission & grading pipeline (`POST /submissions/` & `POST /submissions/multimodal`) supporting MCQ, OMR, Verbal, and Sign Language together. |
| **OMR Question Count** | Hardcoded to 30 questions (`QUESTIONS = 30`); testing 5, 10, or 100 questions required editing code constants. | Integrated `run_omr_dynamic.py`, dynamically detecting 5 to 300 questions directly from the sheet layout without hardcoded counts. |
| **OMR Sheet Orientation & Layout** | Sensitive to fixed grid positions, tilt, or upside-down scans. | Added multi-scale bubble detection, flat-field shadow removal, perspective/tilt alignment, and automatic upside-down orientation correction. |
| **Error & Edge-Case Handling** | Unreadable images, blurry bubbles, or mismatched question counts could break evaluation. | Implemented graceful fallback routing (`IMAGE_REVIEW`, `LAYOUT_REVIEW`, `KEY_MISMATCH`, `BLANK`, `MULTI`) that safely marks submissions `"submitted"` with diagnostic metadata for teacher review instead of crashing. |
| **Visual Verification** | Teachers had no visual proof of what the OMR scanner detected on a student's sheet. | Automatically generates `<filename>_annotated.jpg` showing detected bubbles, chosen options, and status overlays saved alongside the original upload. |
| **Spoken & Accessible Grading** | Keyword matching failed when students phrased valid answers differently. | Integrated semantic meaning evaluation (`evaluate_semantic_meaning`) for verbal answers and dedicated video pipelines for sign language responses. |

---

## 📊 Visual Architecture & Processing Pipelines

> **Note for GitHub Setup:** Save the two generated diagram images into a `docs/` folder in your repository root (`docs/architecture.png` and `docs/omr_pipeline.png`) so they render directly on GitHub.

### 1. System Architecture Diagram

![Multi-Modal Assessment System Architecture](docs/architecture.png)

### 2. Dynamic OMR Processing Pipeline (Before vs. After)

![Dynamic OMR Evaluation Pipeline](docs/omr_pipeline.png)

---

## 🧩 What Our Project Has (Core Modules & Capabilities)

* **🔐 Role & Attempt Lifecycle Management (`submissions.py`):**
  * Ensures only authenticated `student` users can submit assessments matching their `class_name`.
  * Enforces active attempt status (`in_progress`) and dual deadline checks (`attempt.expires_at` and `assessment.end_time`).
  * Uses atomic database commits with rollback protection so attempts and submissions never go out of sync.
* **👁️ Template-Free Dynamic OMR Engine (`run_omr_dynamic.py` + `omr_evaluator.py`):**
  * Works across multi-column or single-column layouts (`1x10`, `2x15`, `3x10`, etc.) for **5 to 300 questions** (`A–D`).
  * Reconstructs missing bubbles from neighboring rows/columns and adapts fill thresholds per sheet to handle light pencil or pen marks.
  * Supports multiple valid answers per question in the database (e.g., `A/C`) and outputs detailed `_omr_meta` diagnostics.
* **🗣️ Semantic Verbal Assessment (`verbal_evaluator.py` + `semantic_judge.py`):**
  * Accepts per-question or single audio uploads (`file_<question_id>` / `audio_<question_id>`), evaluates semantic equivalence against reference answers, and tracks `needs_review_count` and `fallback_triggered_count`.
* **🤟 Sign Language Assessment (`sign_evaluator.py`):**
  * Accepts per-question sign video recordings, scores responses, and flags uncertain predictions for human review.

---

## 🎯 How & Where This Project Is Helpful

| Use Case / Environment | How It Solves Real Problems |
| :--- | :--- |
| **🏫 Schools & Coaching Institutes** | Conduct pen-and-paper bubble tests without buying expensive optical scanner hardware—teachers or students simply snap a photo and get instant results + annotated sheets. |
| **🎓 Colleges & Universities** | Run quick class quizzes (5, 10, 20, or 100 questions) without reconfiguring templates, alongside oral/viva-style verbal assessments. |
| **♿ Inclusive & Accessible Education** | Empowers students with speech, hearing, or motor accessibility needs to take exams via **Sign Language** or **Verbal** responses instead of being forced into text-only tests. |
| **🌍 Low-Resource / Hybrid Classrooms** | Works seamlessly when students don't all have laptops—paper OMR sheets or basic phone mics/cameras are enough to participate. |

---

## 🚀 How a New Person Can Use This Project (Step-by-Step Guide)

Whether you are a developer setting it up locally or an instructor testing it for the first time, follow these simple steps:

### Step 1: Clone & Install Dependencies

```bash
# 1. Clone the repository
git clone <your-github-repo-url>
cd <your-project-folder>
```

**Start the Backend (FastAPI):**

```bash
cd backend
python -m venv venv

# Activate virtual environment:
# On Windows:
venv\Scripts\activate
# On macOS / Linux:
source venv/bin/activate

# Install required packages
pip install fastapi uvicorn sqlalchemy pydantic opencv-python numpy openpyxl python-multipart

# Run the backend server (runs on http://localhost:8000)
uvicorn main:app --reload
```

*(Note: Make sure any speech/sign model packages and `.env` variables configured in your environment are installed.)*

**Start the Frontend (React + Vite):**

```bash
# Open a new terminal in the project root
cd frontend
npm install

# Run the frontend dev server (runs on http://localhost:5173)
npm run dev
```

### Step 2: How a Teacher Creates & Runs an Assessment

1. **Log in as a Teacher** on `http://localhost:5173`.
2. **Create a New Assessment:**
   * Choose the target **Class Name** (must match the student's `class_name`).
   * Select the **Modality**: `mcq`, `omr`, `verbal`, or `sign`.
   * Add your questions, marks per question, and correct/reference answers.
   * *For OMR:* Add **at least 5 questions** (`A–D` options) matching the exact number of questions printed on your physical OMR sheet.
3. **Publish / Activate** the assessment so students in that class can see it.

### Step 3: How a Student Takes & Submits the Test

1. **Log in as a Student** on `http://localhost:5173` and start the active assessment.
2. **Complete the Test Based on Modality:**
   * **MCQ:** Select options on screen and click **Submit**.
   * **OMR:** Fill bubbles cleanly on paper (5–300 questions, `A–D`), take a clear photo in good lighting, upload the image, and click **Submit**.
   * **Verbal / Sign:** Record or upload your audio/video response for each question and click **Submit**.
3. **View Instant Results:**
   * Once evaluated, the result screen displays **Questions**, **Answered**, **Score %**, **Marks Obtained**, and **Evaluation Status** (`EVALUATED` or `SUBMITTED` if flagged for teacher review).

---

## 💾 Data Storage, Security & Safeguards

* **Lightweight Database Design:** Raw images, audio, and video files are **never stored as heavy binary blobs in the database**—they are saved on disk (`backend/uploads/submissions/`) with randomized UUID filenames (`sub_<aid>_<sid>_<hex>.<ext>`), while SQLAlchemy stores clean JSON references and evaluation metadata (`_uploaded_file`, `_omr_meta`, `_evaluation_meta`).
* **Built-In Safeguards:**
  * Student role verification (`403` for non-students) and class-name matching.
  * Strict server-side deadline enforcement (`expires_at` & `end_time`).
  * Safe fallback status (`submitted`) whenever OMR grid detection or question count matching needs human verification.

---

## 📁 Project Folder Structure

```text
project-root/
├── docs/
│   ├── architecture.png            # System Architecture diagram
│   └── omr_pipeline.png            # Dynamic OMR Before vs. After diagram
├── backend/
│   ├── routes/
│   │   └── submissions.py          # Standard & multimodal submission APIs
│   ├── services/
│   │   ├── run_omr_dynamic.py      # Template-free dynamic OMR engine (OpenCV)
│   │   ├── omr_evaluator.py        # OMR grading, mismatch checks & annotation saver
│   │   ├── verbal_evaluator.py     # Verbal/speech evaluation pipeline
│   │   ├── semantic_judge.py       # Semantic meaning evaluator for spoken answers
│   │   └── sign_evaluator.py       # Sign language video evaluation pipeline
│   ├── uploads/
│   │   └── submissions/            # Uploaded student media & *_annotated.jpg files
│   ├── models.py                   # Database tables (Assessment, Attempt, Question, Submission)
│   ├── schemas.py                  # Pydantic validation schemas
│   ├── dependencies.py             # Auth & role dependencies
│   └── database.py                 # SQLAlchemy connection setup
├── frontend/                       # React + Vite Teacher & Student UI
└── README.md                       # Project documentation
```