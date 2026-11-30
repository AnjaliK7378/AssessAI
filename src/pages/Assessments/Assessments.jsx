import { useState, useEffect, useCallback } from "react";
import {
  getAssessments,
  createAssessment,
  createAssessmentWithTemplate,
  publishAssessment,
} from "../../api";
import "./Assessments.css";

function Assessments() {
  const [showForm, setShowForm] = useState(false);
  const [assessments, setAssessments] = useState([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [publishingId, setPublishingId] = useState(null);
  const [error, setError] = useState("");
  const [omrTemplateFile, setOmrTemplateFile] = useState(null);

  // Get current local date/time in datetime-local format.
  const getLocalDateTime = () => {
    const now = new Date();
    const localDate = new Date(
      now.getTime() - now.getTimezoneOffset() * 60000
    );

    return localDate.toISOString().slice(0, 16);
  };

  // Create an empty question.
  const createEmptyQuestion = () => ({
    id: Date.now() + Math.random(),
    question: "",
    correctAnswer: "",
    options: ["", "", "", ""],
    maxDurationSec: 30,
  });

  // Form data.
  const [formData, setFormData] = useState({
    title: "",
    subject: "",
    className: "",
    description: "",
    modality: "", // "mcq" | "omr" | "verbal" | "sign"
    durationMinutes: 30,
    startTime: "",
    endTime: "",
    questions: [createEmptyQuestion()],
  });

  // Format backend assessment data.
  const formatAssessments = (data) => {
    return data.map((item) => {
      const mod = item.modality?.toLowerCase();
      let modalityLabel = item.modality?.toUpperCase() || "Unknown";
      if (mod === "mcq") modalityLabel = "MCQ";
      else if (mod === "omr") modalityLabel = "OMR Sheet";
      else if (mod === "verbal" || mod === "speech")
        modalityLabel = "Verbal / Speech";
      else if (mod === "sign" || mod === "sign_language")
        modalityLabel = "Sign Language";

      return {
        dbId: item.id,
        id: item.assessment_code,
        referenceCode: item.reference_code || item.assessment_code,
        title: item.title,
        subject: item.subject,
        className: item.class_name,
        questions: item.total_questions,
        startTime: item.start_time,
        endTime: item.end_time,
        durationMinutes: item.duration_minutes,
        omrTemplateUrl: item.omr_template_url || null,
        modality: modalityLabel,
        status:
          item.status?.toLowerCase() === "active"
            ? "Published"
            : item.status?.charAt(0).toUpperCase() +
              item.status?.slice(1),
      };
    });
  };

  // Fetch assessments from backend.
  const fetchAssessments = useCallback(async () => {
    try {
      setLoading(true);
      setError("");

      const data = await getAssessments();
      setAssessments(formatAssessments(data));
    } catch (err) {
      console.error("Error fetching assessments:", err);
      setError(err.message || "Could not fetch assessments.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchAssessments();
  }, [fetchAssessments]);

  // Handle basic form inputs.
  const handleBasicChange = (e) => {
    const { name, value } = e.target;

    setFormData((prev) => ({
      ...prev,
      [name]: value,
    }));

    if (name === "modality" && value !== "omr") {
      setOmrTemplateFile(null);
    }
  };

  // Handle question text changes.
  const handleQuestionChange = (questionId, value) => {
    setFormData((prev) => ({
      ...prev,
      questions: prev.questions.map((question) =>
        question.id === questionId
          ? { ...question, question: value }
          : question
      ),
    }));
  };

  // Handle expected answer changes.
  const handleCorrectAnswerChange = (questionId, value) => {
    setFormData((prev) => ({
      ...prev,
      questions: prev.questions.map((question) =>
        question.id === questionId
          ? { ...question, correctAnswer: value }
          : question
      ),
    }));
  };

  // Handle max recording duration for Verbal / Sign Language questions.
  const handleMaxDurationChange = (questionId, value) => {
    setFormData((prev) => ({
      ...prev,
      questions: prev.questions.map((question) =>
        question.id === questionId
          ? { ...question, maxDurationSec: Number(value) || 30 }
          : question
      ),
    }));
  };

  // Handle option changes (MCQ).
  const handleOptionChange = (questionId, optionIndex, value) => {
    setFormData((prev) => ({
      ...prev,
      questions: prev.questions.map((question) => {
        if (question.id !== questionId) return question;

        const updatedOptions = [...question.options];
        updatedOptions[optionIndex] = value;

        return {
          ...question,
          options: updatedOptions,
        };
      }),
    }));
  };

  // Add a question.
  const addQuestion = () => {
    setFormData((prev) => ({
      ...prev,
      questions: [...prev.questions, createEmptyQuestion()],
    }));
  };

  // Remove a question.
  const removeQuestion = (questionId) => {
    if (formData.questions.length === 1) {
      alert("An assessment must contain at least one question.");
      return;
    }

    setFormData((prev) => ({
      ...prev,
      questions: prev.questions.filter(
        (question) => question.id !== questionId
      ),
    }));
  };

  // Generate next assessment ID.
  const getNextAssessmentId = () => {
    const numbers = assessments
      .map((assessment) => {
        const match = assessment.id?.match(/\d+/);
        return match ? parseInt(match[0], 10) : 0;
      })
      .filter((number) => !Number.isNaN(number));

    const nextNumber =
      numbers.length > 0 ? Math.max(...numbers) + 1 : 1;

    return `ASM${String(nextNumber).padStart(3, "0")}`;
  };

  // Reset form.
  const resetForm = () => {
    setFormData({
      title: "",
      subject: "",
      className: "",
      description: "",
      modality: "",
      durationMinutes: 30,
      startTime: "",
      endTime: "",
      questions: [createEmptyQuestion()],
    });
    setOmrTemplateFile(null);
  };

  const isMcq = formData.modality === "mcq";
  const isOmr = formData.modality === "omr";
  const isAudioOrVideo =
    formData.modality === "verbal" || formData.modality === "sign";

  // Validate assessment schedule.
  const validateSchedule = () => {
    if (!formData.startTime || !formData.endTime) {
      return "Please select both opening and closing date/time.";
    }

    const start = new Date(formData.startTime);
    const end = new Date(formData.endTime);

    if (
      Number.isNaN(start.getTime()) ||
      Number.isNaN(end.getTime())
    ) {
      return "Please enter valid date and time values.";
    }

    if (start.getTime() <= Date.now()) {
      return "Opening date/time must be in the future.";
    }

    if (end.getTime() <= start.getTime()) {
      return "Closing date/time must be later than opening date/time.";
    }

    const duration = Number(formData.durationMinutes);

    if (
      !Number.isInteger(duration) ||
      duration <= 0 ||
      duration > 300
    ) {
      return "Duration must be between 1 and 300 minutes.";
    }

    return "";
  };

  // Create assessment.
  const handleSubmit = async (e) => {
    e.preventDefault();

    if (submitting) return;

    if (!formData.modality) {
      alert("Please select an answer modality.");
      return;
    }

    const scheduleError = validateSchedule();
    if (scheduleError) {
      alert(scheduleError);
      return;
    }

    // Validate questions per modality.
    for (let i = 0; i < formData.questions.length; i++) {
      const question = formData.questions[i];

      if (!question.question.trim()) {
        alert(`Please enter Question ${i + 1}.`);
        return;
      }

      if (isMcq) {
        if (question.options.some((option) => !option.trim())) {
          alert(`Please complete all options for Question ${i + 1}.`);
          return;
        }

        const normalizedOptions = question.options.map((option) =>
          option.trim().toLowerCase()
        );

        if (new Set(normalizedOptions).size !== normalizedOptions.length) {
          alert(`Duplicate options found in Question ${i + 1}.`);
          return;
        }

        if (!question.correctAnswer.trim()) {
          alert(`Please select the correct answer for Question ${i + 1}.`);
          return;
        }

        if (
          !question.options.some(
            (option) =>
              option.trim() === question.correctAnswer.trim()
          )
        ) {
          alert(`Please select a valid answer for Question ${i + 1}.`);
          return;
        }
      } else if (isOmr) {
        if (!["A", "B", "C", "D"].includes(question.correctAnswer.trim().toUpperCase())) {
          alert(`Please select the correct OMR bubble key (A, B, C, or D) for Question ${i + 1}.`);
          return;
        }
      } else if (!question.correctAnswer.trim()) {
        alert(`Please enter the expected answer for Question ${i + 1}.`);
        return;
      }
    }

    const formattedQuestions = formData.questions.map((question, index) => {
      if (isMcq) {
        return {
          question_number: index + 1,
          question_text: question.question.trim(),
          question_type: "mcq",
          options: JSON.stringify(
            question.options.map((option) => option.trim())
          ),
          correct_answer: question.correctAnswer.trim(),
          marks: 1,
        };
      }

      if (isOmr) {
        const cleanOptions = question.options.map((opt, idx) =>
          opt.trim() || `Option ${String.fromCharCode(65 + idx)}`
        );
        return {
          question_number: index + 1,
          question_text: question.question.trim(),
          question_type: "omr",
          options: JSON.stringify(cleanOptions),
          correct_answer: question.correctAnswer.trim().toUpperCase(),
          marks: 1,
        };
      }

      // Verbal / Speech or Sign Language
      return {
        question_number: index + 1,
        question_text: question.question.trim(),
        question_type: formData.modality,
        options: JSON.stringify([]),
        correct_answer: question.correctAnswer.trim(),
        marks: 1,
      };
    });

    const modalityConstraints = isAudioOrVideo
      ? JSON.stringify({
          max_duration_per_question_sec: formData.questions.map(
            (q) => q.maxDurationSec || 30
          ),
        })
      : null;

    const assessmentPayload = {
      assessment_code: getNextAssessmentId(),
      title: formData.title.trim(),
      subject: formData.subject.trim(),
      class_name: formData.className.trim(),
      description: formData.description.trim(),
      modality: formData.modality,
      modality_constraints: modalityConstraints,
      status: "draft",
      start_time: new Date(formData.startTime).toISOString(),
      end_time: new Date(formData.endTime).toISOString(),
      duration_minutes: Number(formData.durationMinutes),
      questions: formattedQuestions,
    };

    try {
      setSubmitting(true);
      setError("");

      let result;
      if (isOmr && omrTemplateFile) {
        const multipartData = new FormData();
        multipartData.append("assessment_code", assessmentPayload.assessment_code);
        multipartData.append("title", assessmentPayload.title);
        multipartData.append("subject", assessmentPayload.subject);
        multipartData.append("class_name", assessmentPayload.class_name);
        if (assessmentPayload.description) {
          multipartData.append("description", assessmentPayload.description);
        }
        multipartData.append("modality", assessmentPayload.modality);
        multipartData.append(
          "duration_minutes",
          String(assessmentPayload.duration_minutes)
        );
        multipartData.append("start_time", assessmentPayload.start_time);
        multipartData.append("end_time", assessmentPayload.end_time);
        multipartData.append(
          "questions_json",
          JSON.stringify(assessmentPayload.questions)
        );
        multipartData.append("omr_template", omrTemplateFile);

        result = await createAssessmentWithTemplate(multipartData);
      } else {
        result = await createAssessment(assessmentPayload);
      }

      await fetchAssessments();

      alert(
        `Assessment ${result.assessment_code} created successfully!

Status: Draft
Opening: ${new Date(result.start_time).toLocaleString()}
Closing: ${new Date(result.end_time).toLocaleString()}
Duration: ${result.duration_minutes} minutes

Click Publish when you are ready.`
      );

      resetForm();
      setShowForm(false);
    }catch (err) {
      console.error("Error creating assessment:", err);
      const detail = err?.response?.data?.detail ?? err?.detail;
      const readableError = Array.isArray(detail)
        ? detail
            .map((item) =>
              typeof item === "string"
                ? item
                : `${(item.loc || []).slice(1).join(".")}: ${item.msg}`
            )
            .join("\n")
        : typeof detail === "string"
        ? detail
        : err?.message || "Could not create assessment.";

      setError(readableError);
      alert(`Could not create assessment:\n${readableError}`);
    } finally {
      setSubmitting(false);
    }
  };

  // Publish assessment.
  const handlePublish = async (assessment) => {
    const confirmed = window.confirm(
      `Publish "${assessment.title}"?

Students will be able to access this assessment during its scheduled availability window.`
    );

    if (!confirmed) return;

    try {
      setPublishingId(assessment.dbId);
      setError("");

      await publishAssessment(assessment.dbId);
      await fetchAssessments();

      alert(`${assessment.title} published successfully!`);
    } catch (err) {
      console.error("Error publishing assessment:", err);
      setError(err.message || "Could not publish assessment.");
      alert(`Publishing failed: ${err.message}`);
    } finally {
      setPublishingId(null);
    }
  };

  // Copy student assessment code & link.
  const handleCopyLink = async (assessment) => {
    const studentLink = `${window.location.origin}/student/instructions/${assessment.dbId}`;
    const shareText = `Assessment Code: ${assessment.referenceCode || assessment.id}\nLink: ${studentLink}`;

    try {
      await navigator.clipboard.writeText(shareText);
      alert(`Assessment code & link copied!\n\n${shareText}`);
    } catch {
      alert(`Share this with students:\n\n${shareText}`);
    }
  };

  // Format date/time for table.
  const formatDate = (value) => {
    if (!value) return "Not set";

    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "Invalid date";

    return date.toLocaleString();
  };

  // Assessment table content.
  let assessmentTableContent;

  if (loading) {
    assessmentTableContent = (
      <tr>
        <td colSpan="12">Loading assessments...</td>
      </tr>
    );
  } else if (error && assessments.length === 0) {
    assessmentTableContent = (
      <tr>
        <td colSpan="12">Error: {error}</td>
      </tr>
    );
  } else if (assessments.length === 0) {
    assessmentTableContent = (
      <tr>
        <td colSpan="12">No assessments found.</td>
      </tr>
    );
  } else {
    assessmentTableContent = assessments.map((assessment) => (
      <tr key={assessment.dbId}>
        <td>{assessment.id}</td>
        <td>{assessment.title}</td>
        <td>{assessment.subject}</td>
        <td>{assessment.className}</td>
        <td>{assessment.questions}</td>
        <td>{assessment.modality}</td>
        <td>{formatDate(assessment.startTime)}</td>
        <td>{formatDate(assessment.endTime)}</td>
        <td>{assessment.durationMinutes} min</td>
        <td>
          <span
            className={`assessment-status ${assessment.status?.toLowerCase()}`}
          >
            {assessment.status}
          </span>
        </td>
        <td>
          {assessment.status === "Published" ? (
            <button
              type="button"
              className="student-link-button"
              onClick={() => handleCopyLink(assessment)}
            >
              Copy Code & Link
            </button>
          ) : (
            <span>Not available yet</span>
          )}
        </td>
        <td>
          {assessment.status === "Draft" ? (
            <button
              type="button"
              className="publish-button"
              onClick={() => handlePublish(assessment)}
              disabled={publishingId === assessment.dbId}
            >
              {publishingId === assessment.dbId
                ? "Publishing..."
                : "Publish"}
            </button>
          ) : (
            <span className="published-label">Published ✓</span>
          )}
        </td>
      </tr>
    ));
  }

  return (
    <div className="page-container">
      {/* PAGE HEADER */}
      <div className="page-header">
        <div>
          <h1>Assessments</h1>
          <p>Create, publish and manage learner assessments</p>
        </div>

        <button
          className="primary-button"
          type="button"
          onClick={() => {
            if (showForm) resetForm();
            setShowForm((prev) => !prev);
          }}
          disabled={submitting}
        >
          {showForm ? "Close Form" : "+ Create Assessment"}
        </button>
      </div>

      {/* ERROR MESSAGE */}
      {error && <div className="assessment-error">{error}</div>}

      {/* CREATE ASSESSMENT FORM */}
      {showForm && (
        <div className="assessment-form-card">
          <div className="form-card-header">
            <div>
              <h2>Create New Assessment</h2>
              <p>Configure assessment details, schedule and questions.</p>
            </div>
          </div>

          <form onSubmit={handleSubmit}>
            {/* ASSESSMENT DETAILS */}
            <div className="section-title">
              <h3>Assessment Details</h3>
            </div>

            <div className="form-grid">
              <div className="form-group">
                <label htmlFor="title">Assessment Title</label>
                <input
                  type="text"
                  id="title"
                  name="title"
                  value={formData.title}
                  onChange={handleBasicChange}
                  placeholder="e.g. Science - Human Body"
                  required
                />
              </div>

              <div className="form-group">
                <label htmlFor="subject">Subject</label>
                <input
                  type="text"
                  id="subject"
                  name="subject"
                  value={formData.subject}
                  onChange={handleBasicChange}
                  placeholder="e.g. Science"
                  required
                />
              </div>

              <div className="form-group">
                <label htmlFor="className">Class</label>
                <input
                  type="text"
                  id="className"
                  name="className"
                  value={formData.className}
                  onChange={handleBasicChange}
                  placeholder="e.g. Class 7"
                  required
                />
              </div>
            </div>

            <div className="form-group" style={{ marginTop: "12px" }}>
              <label htmlFor="description">
                Instructions / Description (Optional)
              </label>
              <textarea
                id="description"
                name="description"
                value={formData.description}
                onChange={handleBasicChange}
                placeholder="Instructions shown to students before starting the assessment"
                rows="2"
              />
            </div>

            {/* ASSESSMENT SCHEDULE */}
            <div className="section-title">
              <h3>Assessment Schedule</h3>
              <p>Set when students can access and complete this assessment.</p>
            </div>

            <div className="form-grid">
              <div className="form-group">
                <label htmlFor="startTime">Opening Date & Time</label>
                <input
                  type="datetime-local"
                  id="startTime"
                  name="startTime"
                  value={formData.startTime}
                  onChange={handleBasicChange}
                  min={getLocalDateTime()}
                  required
                />
                <small>
                  Students can start the assessment from this time.
                </small>
              </div>

              <div className="form-group">
                <label htmlFor="endTime">Submission Deadline</label>
                <input
                  type="datetime-local"
                  id="endTime"
                  name="endTime"
                  value={formData.endTime}
                  onChange={handleBasicChange}
                  min={formData.startTime || getLocalDateTime()}
                  required
                />
                <small>
                  Students cannot start or submit after this deadline.
                </small>
              </div>

              <div className="form-group">
                <label htmlFor="durationMinutes">Duration (minutes)</label>
                <input
                  type="number"
                  id="durationMinutes"
                  name="durationMinutes"
                  min="1"
                  max="300"
                  value={formData.durationMinutes}
                  onChange={handleBasicChange}
                  required
                />
                <small>Time allowed for each student after starting.</small>
              </div>
            </div>

            {/* ANSWER MODALITY */}
            <div className="section-title modality-title">
              <h3>Answer Modality</h3>
              <p>Choose how students will provide answers.</p>
            </div>

            <div className="modality-options">
              {[
                [
                  "mcq",
                  "📝 MCQ",
                  "Student selects one option from multiple choices.",
                ],
                [
                  "omr",
                  "🖼️ OMR Sheet",
                  "Student uploads a filled OMR sheet image.",
                ],
                [
                  "verbal",
                  "🎤 Verbal / Speech",
                  "Student records or uploads a spoken audio answer.",
                ],
                [
                  "sign",
                  "🤟 Sign Language",
                  "Student records or uploads a sign-language video.",
                ],
              ].map(([value, label, description]) => (
                <label
                  key={value}
                  className={`modality-option ${
                    formData.modality === value ? "selected" : ""
                  }`}
                >
                  <input
                    type="radio"
                    name="modality"
                    value={value}
                    checked={formData.modality === value}
                    onChange={handleBasicChange}
                    required
                  />
                  <div>
                    <strong>{label}</strong>
                    <span>{description}</span>
                  </div>
                </label>
              ))}
            </div>

            {/* OPTIONAL OMR TEMPLATE UPLOAD */}
            {isOmr && (
              <div className="form-group" style={{ marginTop: "16px" }}>
                <label htmlFor="omrTemplate">
                  Blank / Reference OMR Template Image (Optional)
                </label>
                <input
                  type="file"
                  id="omrTemplate"
                  accept="image/*"
                  onChange={(e) =>
                    setOmrTemplateFile(e.target.files?.[0] || null)
                  }
                />
                <small>
                  {omrTemplateFile
                    ? `Selected: ${omrTemplateFile.name}`
                    : "Upload a sample OMR sheet if students need to download/print it."}
                </small>
              </div>
            )}

            {/* QUESTIONS SECTION */}
            <div className="questions-section">
              <div className="questions-header">
                <div>
                  <h3>Questions</h3>
                  <p>{formData.questions.length} question(s) added</p>
                </div>

                <button
                  type="button"
                  className="add-question-button"
                  onClick={addQuestion}
                  disabled={submitting}
                >
                  + Add Question
                </button>
              </div>

              {formData.questions.map((question, index) => (
                <div className="question-builder" key={question.id}>
                  <div className="question-builder-header">
                    <h4>Question {index + 1}</h4>

                    {formData.questions.length > 1 && (
                      <button
                        type="button"
                        className="remove-question-button"
                        onClick={() => removeQuestion(question.id)}
                        disabled={submitting}
                      >
                        Remove
                      </button>
                    )}
                  </div>

                  {/* QUESTION TEXT */}
                  <div className="form-group">
                    <label htmlFor={`question-${question.id}`}>
                      Question Text / Prompt
                    </label>
                    <textarea
                      id={`question-${question.id}`}
                      value={question.question}
                      onChange={(e) =>
                        handleQuestionChange(question.id, e.target.value)
                      }
                      placeholder="Enter the question"
                      rows="3"
                      required
                    />
                  </div>

                  {/* 1. MCQ OPTIONS */}
                  {isMcq && (
                    <div className="choice-question-area">
                      <label className="question-label">Answer Options</label>

                      <div className="options-list">
                        {question.options.map((option, optionIndex) => (
                          <div
                            className="option-input-row"
                            key={optionIndex}
                          >
                            <span className="option-letter">
                              {String.fromCharCode(65 + optionIndex)}
                            </span>
                            <input
                              type="text"
                              value={option}
                              onChange={(e) =>
                                handleOptionChange(
                                  question.id,
                                  optionIndex,
                                  e.target.value
                                )
                              }
                              placeholder={`Option ${String.fromCharCode(
                                65 + optionIndex
                              )}`}
                              required
                            />
                          </div>
                        ))}
                      </div>

                      <div className="form-group correct-answer-group">
                        <label htmlFor={`correct-${question.id}`}>
                          Correct Answer
                        </label>
                        <select
                          id={`correct-${question.id}`}
                          value={question.correctAnswer}
                          onChange={(e) =>
                            handleCorrectAnswerChange(
                              question.id,
                              e.target.value
                            )
                          }
                          required
                        >
                          <option value="">Select correct answer</option>
                          {question.options.map((option, optionIndex) => (
                            <option
                              key={optionIndex}
                              value={option}
                              disabled={!option.trim()}
                            >
                              {String.fromCharCode(65 + optionIndex)} - {option}
                            </option>
                          ))}
                        </select>
                      </div>
                    </div>
                  )}

                  {/* 2. OMR BUBBLE KEY */}
                  {isOmr && (
                    <div className="form-group correct-answer-group">
                      <label htmlFor={`omr-key-${question.id}`}>
                        Correct OMR Bubble Key
                      </label>
                      <select
                        id={`omr-key-${question.id}`}
                        value={question.correctAnswer}
                        onChange={(e) =>
                          handleCorrectAnswerChange(
                            question.id,
                            e.target.value
                          )
                        }
                        required
                      >
                        <option value="">Select correct bubble (A–D)</option>
                        <option value="A">A</option>
                        <option value="B">B</option>
                        <option value="C">C</option>
                        <option value="D">D</option>
                      </select>
                    </div>
                  )}

                  {/* 3. VERBAL / SPEECH OR SIGN LANGUAGE EXPECTED ANSWER */}
                  {isAudioOrVideo && (
                    <>
                      <div className="form-group correct-answer-group">
                        <label htmlFor={`answer-${question.id}`}>
                          {formData.modality === "verbal"
                            ? "Expected Spoken Answer / Reference Text"
                            : "Expected Sign Gloss / Reference Answer"}
                        </label>
                        <textarea
                          id={`answer-${question.id}`}
                          value={question.correctAnswer}
                          onChange={(e) =>
                            handleCorrectAnswerChange(
                              question.id,
                              e.target.value
                            )
                          }
                          placeholder={
                            formData.modality === "verbal"
                              ? "Enter the expected spoken phrase or reference answer"
                              : "Enter the expected sign word/sentence"
                          }
                          rows="3"
                          required
                        />
                      </div>

                      <div className="form-group">
                        <label htmlFor={`max-dur-${question.id}`}>
                          Max Recording Duration (seconds)
                        </label>
                        <input
                          type="number"
                          id={`max-dur-${question.id}`}
                          min="5"
                          max="300"
                          value={question.maxDurationSec}
                          onChange={(e) =>
                            handleMaxDurationChange(
                              question.id,
                              e.target.value
                            )
                          }
                        />
                      </div>
                    </>
                  )}
                </div>
              ))}
            </div>

            {/* FORM ACTIONS */}
            <div className="form-actions">
              <button
                type="button"
                className="cancel-button"
                onClick={() => {
                  resetForm();
                  setShowForm(false);
                }}
                disabled={submitting}
              >
                Cancel
              </button>

              <button
                type="submit"
                className="primary-button"
                disabled={submitting}
              >
                {submitting ? "Saving..." : "Create Assessment"}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* ASSESSMENTS TABLE */}
      <div className="table-container">
        <table>
          <thead>
            <tr>
              <th>Assessment ID</th>
              <th>Title</th>
              <th>Subject</th>
              <th>Class</th>
              <th>Questions</th>
              <th>Modality</th>
              <th>Opening Time</th>
              <th>Closing Time</th>
              <th>Duration</th>
              <th>Status</th>
              <th>Student Access</th>
              <th>Action</th>
            </tr>
          </thead>

          <tbody>{assessmentTableContent}</tbody>
        </table>
      </div>
    </div>
  );
}

export default Assessments;