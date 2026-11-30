import { useEffect, useState, useCallback } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { getStudentResult } from "../../api";
import "./StudentResult.css";

function StudentResult() {
  const navigate = useNavigate();
  const { assessmentId } = useParams();
  const location = useLocation();

  const initialState = location.state || {};

  const [record, setRecord] = useState(initialState.result || null);
  const [loading, setLoading] = useState(Boolean(assessmentId));
  const [error, setError] = useState("");
  const [showDetailedResult, setShowDetailedResult] = useState(false);

  const loadResult = useCallback(async () => {
    if (!assessmentId) {
      setLoading(false);
      return;
    }

    try {
      setLoading(true);
      setError("");
      const data = await getStudentResult(assessmentId);
      console.log("[RESULT DEBUG]", {
      answered_count: data?.answered_count,
      questions_count: data?.questions_count,
      total_questions: data?.total_questions,
      answers: data?.answers,
      fullData: data,
      });
      setRecord(data);
    } catch (err) {
      setError(err.message || "Unable to load assessment result.");
    } finally {
      setLoading(false);
    }
  }, [assessmentId]);

  useEffect(() => {
    void loadResult();
  }, [loadResult]);

  const assessment = record?.assessment ||
    initialState.assessment || {
      title: record?.assessment_title || record?.title || "Assessment",
      subject: record?.subject || "General",
    };

  const parsedAnswers = (() => {
    const raw = record?.answers ?? initialState.answers;
    if (!raw) return null;
    if (typeof raw === "string") {
      try {
        return JSON.parse(raw);
      } catch {
        return null;
      }
    }
    return typeof raw === "object" ? raw : null;
  })();

  // Ignore internal metadata keys like _uploaded_file, _uploaded_files
  const questionEntries = parsedAnswers
    ? Object.entries(parsedAnswers).filter(([key]) => !key.startsWith("_"))
    : [];

  const obtainedScore =
    record?.score !== null && record?.score !== undefined
      ? Number(record.score)
      : null;

  const totalMarks =
    record?.total_marks !== null && record?.total_marks !== undefined
      ? Number(record.total_marks)
      : null;

  const totalQuestions =
    (record?.total_questions ??
      record?.questions_count ??
      initialState.totalQuestions ??
      (questionEntries.length > 0 ? questionEntries.length : 0)) ||
    (totalMarks ?? 0);

  const computedAnsweredCount = questionEntries.filter(([, val]) => {
  if (val === null || val === undefined) return false;
  if (typeof val === "object") {
    const st = String(val.status || "").toLowerCase();
    if (["missing audio", "unanswered", "skipped"].includes(st)) {
      return false;
    }
    return (
      Boolean(val.transcript && String(val.transcript).trim() !== "") ||
      Boolean(val.text && String(val.text).trim() !== "") ||
      Number(val.score || 0) > 0 ||
      Boolean(val.status)
    );
  }
  return String(val).trim() !== "";
}).length;

  const answeredCount =
  record?.answered_count ??
  initialState.answeredCount ??
  (questionEntries.length > 0
    ? questionEntries.filter(([, val]) => {
        if (val === null || val === undefined) return false;
        if (typeof val === "object") {
          const st = String(val.status || "").toLowerCase();
          if (["missing audio", "unanswered", "skipped"].includes(st)) {
            return false;
          }
          return (
            Boolean(val.transcript && String(val.transcript).trim() !== "") ||
            Boolean(val.text && String(val.text).trim() !== "") ||
            Number(val.score || 0) > 0 ||
            Boolean(val.status)
          );
        }
        return String(val).trim() !== "";
      }).length
    : obtainedScore !== null && totalQuestions > 0
    ? totalQuestions
    : 0);
    
  const completionPercent =
    totalQuestions > 0
      ? Math.min(100, Math.round((answeredCount / totalQuestions) * 100))
      : 0;

  const scorePercentage =
    obtainedScore !== null && totalMarks && totalMarks > 0
      ? Math.round((obtainedScore / totalMarks) * 100)
      : null;

  const statusText = record?.status || "submitted";

  return (
    <div className="result-page">
      <div className="result-card">
        <div className="result-icon">✓</div>

        <h1>Assessment Submitted!</h1>

        <p className="result-message">
          Your assessment has been successfully submitted.
        </p>

        <div className="result-assessment">
          <span>{assessment.subject || "General"}</span>
          <h2>{assessment.title || "Assessment"}</h2>
        </div>

        {loading && <p className="result-message">Loading latest result...</p>}

        {error && !loading && (
          <p className="result-message" style={{ color: "#dc2626" }}>
            {error}
          </p>
        )}

        <div className="result-stats">
          <div className="result-stat">
            <span>Questions</span>
            <strong>{totalQuestions}</strong>
          </div>

          <div className="result-stat">
            <span>Answered</span>
            <strong>{answeredCount}</strong>
          </div>

          <div className="result-stat">
            <span>{scorePercentage !== null ? "Score %" : "Completion"}</span>
            <strong>
              {scorePercentage !== null
                ? `${scorePercentage}%`
                : `${completionPercent}%`}
            </strong>
          </div>
        </div>

        <div className="ai-message">
          <span>🤖</span>
          <div>
            <strong>
              Evaluation Status:{" "}
              {String(statusText).replace("_", " ").toUpperCase()}
            </strong>
            <p>
              {obtainedScore !== null
                ? `Score: ${obtainedScore}${
                    totalMarks !== null ? ` / ${totalMarks}` : ""
                  }${scorePercentage !== null ? ` (${scorePercentage}%)` : ""}`
                : "Your responses have been submitted for evaluation. Detailed scores will appear once evaluation or teacher review is completed."}
            </p>
          </div>
        </div>

        {showDetailedResult && (
          <div
            style={{
              marginTop: "16px",
              padding: "14px",
              borderRadius: "10px",
              background: "#f8fafc",
              textAlign: "left",
            }}
          >
            <h3 style={{ marginBottom: "8px" }}>Detailed Performance</h3>
            <p>
              <strong>Status:</strong> {statusText}
            </p>
            <p>
              <strong>Marks Obtained:</strong>{" "}
              {obtainedScore !== null
                ? `${obtainedScore}${
                    totalMarks !== null ? ` / ${totalMarks}` : ""
                  }`
                : "Pending evaluation"}
            </p>
            {scorePercentage !== null && (
              <p>
                <strong>Accuracy / Score:</strong> {scorePercentage}%
              </p>
            )}
            {record?.teacher_remarks && (
              <p>
                <strong>Teacher Remarks:</strong> {record.teacher_remarks}
              </p>
            )}
            {questionEntries.length > 0 && (
              <div style={{ marginTop: "10px" }}>
                <strong>Submitted Responses:</strong>
                <ul style={{ marginTop: "6px", paddingLeft: "18px" }}>
                  {questionEntries.map(([qId, ans]) => {
                    if (ans && typeof ans === "object") {
                      return (
                        <li key={qId} style={{ marginBottom: "10px" }}>
                          <div>
                            <strong>Question ID {qId}:</strong>{" "}
                            {ans.score !== undefined ? `${ans.score} marks` : ""}{" "}
                            {ans.status ? `(${ans.status})` : ""}
                          </div>
                          <div>
                            <strong>Transcript:</strong>{" "}
                            {ans.transcript ? `"${ans.transcript}"` : "(Empty / No speech detected)"}
                          </div>
                          {ans.semantic_similarity !== undefined && (
                            <div>
                              <strong>Semantic Match:</strong>{" "}
                              {Math.round(Number(ans.semantic_similarity) * 100)}% |{" "}
                              <strong>Pronunciation:</strong>{" "}
                              {ans.pronunciation_score_10 ?? "—"}/10
                            </div>
                          )}
                        </li>
                      );
                    }

                    return (
                      <li key={qId}>
                        Q{qId}: {String(ans ?? "—")}
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
          </div>
        )}

        <div className="result-actions">
          <button
            type="button"
            className="dashboard-button"
            onClick={() => navigate("/student/dashboard")}
          >
            Back to Dashboard
          </button>

          <button
            type="button"
            className="result-button"
            onClick={() => {
              setShowDetailedResult((prev) => !prev);
              void loadResult();
            }}
          >
            {showDetailedResult ? "Hide Result" : "View Result"}
          </button>
        </div>
      </div>
    </div>
  );
}

export default StudentResult;