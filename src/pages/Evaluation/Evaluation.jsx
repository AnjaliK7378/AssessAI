import { useState, useEffect, useCallback } from "react";
import { getTeacherResults } from "../../api";
import "./Evaluation.css";

function Evaluation() {
  const [evaluations, setEvaluations] = useState([]);
  const [selectedEvaluation, setSelectedEvaluation] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const normalizeModality = (modality) => {
    const val = modality?.toLowerCase();
    if (val === "speech") return "verbal";
    if (val === "sign_language") return "sign";
    return val || "other";
  };

  const formatModalityLabel = (modality) => {
    const normalized = normalizeModality(modality);
    const labelMap = {
      mcq: "MCQ",
      omr: "OMR Sheet",
      verbal: "Verbal / Speech",
      sign: "Sign Language",
    };
    return labelMap[normalized] || modality || "Other";
  };

  const mapSubmissionToEvaluation = (item, index) => {
    const rawModality = item.modality || "mcq";
    const normalizedModality = normalizeModality(rawModality);
    const statusLower = (item.status || "pending").toLowerCase();

    const isCompleted = ["evaluated", "finalized", "completed"].includes(
      statusLower
    );

    const numericConfidence =
      typeof item.confidence === "number"
        ? item.confidence <= 1
          ? Math.round(item.confidence * 100)
          : Math.round(item.confidence)
        : parseInt(item.confidence, 10);

    const hasScore =
      item.score !== null &&
      item.score !== undefined &&
      Number(item.total_marks) > 0;

    const scoreRatio = hasScore
      ? Number(item.score) / Number(item.total_marks)
      : null;

    const confidenceValue = !Number.isNaN(numericConfidence)
      ? Math.min(100, Math.max(0, numericConfidence))
      : statusLower === "teacher_review" || statusLower === "under_review"
      ? 48
      : !isCompleted && !hasScore
      ? 0
      : scoreRatio !== null
      ? Math.min(99, Math.max(40, Math.round(scoreRatio * 100)))
      : 85;

    let routing = item.routing || item.decision_route;
    if (!routing) {
      if (statusLower === "teacher_review" || statusLower === "under_review") {
        routing = "Teacher Review";
      } else if (!isCompleted && !hasScore) {
        routing = "Teacher Review";
      } else if (confidenceValue < 80 && normalizedModality !== "mcq") {
        routing = "VLM Escalation";
      } else {
        routing = "Direct Evaluation";
      }
    }

    const vlmUsed =
      typeof item.vlm_used === "boolean"
        ? item.vlm_used
          ? "Yes"
          : "No"
        : item.vlm === "Yes" || routing === "VLM Escalation"
        ? "Yes"
        : "No";

    
    
    

    const predictionText =
      item.ai_prediction ||
      item.prediction ||
      (hasScore
        ? `Score: ${item.score} / ${item.total_marks}`
        : isCompleted
        ? "Evaluated"
        : "Awaiting AI Output");

    return {
      id: item.submission_id ? `SUB-${item.submission_id}` : `EVAL-${index + 1}`,
      submissionId: item.submission_id,
      student: item.student_name || `Student #${item.student_id || index + 1}`,
      assessmentTitle: item.assessment_title || "",
      modality: formatModalityLabel(rawModality),
      modalitySlug: normalizedModality,
      prediction: predictionText,
      confidence: `${confidenceValue}%`,
      confidenceNum: confidenceValue,
      routing,
      vlm: vlmUsed,
      status: isCompleted ? "Completed" : "Pending",
    };
  };

  const fetchEvaluations = useCallback(async () => {
    try {
      setLoading(true);
      setError("");

      const data = await getTeacherResults();
      const list = Array.isArray(data) ? data : [];
      setEvaluations(list.map(mapSubmissionToEvaluation));
    } catch (err) {
      console.error("Evaluation fetch error:", err);
      setError(err.message || "Unable to load evaluation records.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchEvaluations();
  }, [fetchEvaluations]);

  const totalEvaluations = evaluations.length;
  const directCount = evaluations.filter(
    (e) => e.routing === "Direct Evaluation"
  ).length;
  const vlmCount = evaluations.filter(
    (e) => e.routing === "VLM Escalation"
  ).length;
  const teacherCount = evaluations.filter(
    (e) => e.routing === "Teacher Review"
  ).length;

  const getConfidence = (evaluation) => {
    if (typeof evaluation.confidenceNum === "number") {
      return evaluation.confidenceNum;
    }
    return parseInt(evaluation.confidence, 10) || 0;
  };

  const getConfidenceLabel = (confidence) => {
    if (confidence >= 80) return "High Confidence";
    if (confidence >= 60) return "Moderate Confidence";
    return "Low Confidence";
  };

  const getRouteClass = (routing) => {
    if (routing === "Direct Evaluation") return "direct";
    if (routing === "VLM Escalation") return "vlm";
    return "teacher";
  };

  const getModalityIcon = (modality) => {
    const val = normalizeModality(modality);
    if (val === "omr" || modality === "OMR Sheet") return "📄";
    if (val === "verbal" || modality?.toLowerCase().includes("speech")) return "🎤";
    if (val === "sign" || modality?.toLowerCase().includes("sign")) return "🤟";
    return "📝";
  };

  const getRouteIcon = (routing) => {
    if (routing === "Direct Evaluation") return "⚡";
    if (routing === "VLM Escalation") return "🧠";
    return "👨‍🏫";
  };

  const getConfidenceColor = (confidence) => {
    if (confidence >= 80) return "#16a34a";
    if (confidence >= 60) return "#f59e0b";
    return "#ef4444";
  };

  return (
    <div className="evaluation-page">
      {/* HEADER */}
      <div className="evaluation-header">
        <div>
          <div className="evaluation-heading-tag">
            <span className="heading-dot"></span>
            AI INTELLIGENCE CENTER
          </div>
          <h1>AI Evaluation</h1>
          <p>
            Monitor predictions, confidence levels and AI decision pathways.
          </p>
        </div>

        <div style={{ display: "flex", gap: "12px", alignItems: "center" }}>
          <button
            type="button"
            className="evaluation-view-button"
            onClick={fetchEvaluations}
            disabled={loading}
          >
            {loading ? "Refreshing..." : "↻ Refresh"}
          </button>

          <div className="header-ai-badge">
            <span className="ai-badge-icon">✦</span>
            <div>
              <strong>AssessAI Engine</strong>
              <span>Evaluation Monitoring</span>
            </div>
          </div>
        </div>
      </div>

      {/* ERROR BANNER */}
      {error && (
        <div className="results-error" style={{ marginBottom: "20px" }}>
          <span>⚠️ {error}</span>
          <button type="button" onClick={fetchEvaluations}>
            Retry
          </button>
        </div>
      )}

      {/* SUMMARY CARDS */}
      <div className="evaluation-stats">
        <div className="eval-stat-card stat-blue">
          <div className="eval-stat-top">
            <div className="eval-stat-icon">🧠</div>
            <span className="stat-label">OVERVIEW</span>
          </div>
          <h2>{totalEvaluations}</h2>
          <p>Total Evaluations</p>
          <div className="stat-bottom">
            <span className="stat-indicator blue-indicator"></span>
            Responses analyzed
          </div>
        </div>

        <div className="eval-stat-card stat-green">
          <div className="eval-stat-top">
            <div className="eval-stat-icon">⚡</div>
            <span className="stat-label">FAST TRACK</span>
          </div>
          <h2>{directCount}</h2>
          <p>Direct Evaluations</p>
          <div className="stat-bottom">
            <span className="stat-indicator green-indicator"></span>
            High-confidence route
          </div>
        </div>

        <div className="eval-stat-card stat-orange">
          <div className="eval-stat-top">
            <div className="eval-stat-icon">🧠</div>
            <span className="stat-label">AI VERIFICATION</span>
          </div>
          <h2>{vlmCount}</h2>
          <p>VLM Escalations</p>
          <div className="stat-bottom">
            <span className="stat-indicator orange-indicator"></span>
            Semantic verification
          </div>
        </div>

        <div className="eval-stat-card stat-purple">
          <div className="eval-stat-top">
            <div className="eval-stat-icon">👨‍🏫</div>
            <span className="stat-label">HUMAN IN LOOP</span>
          </div>
          <h2>{teacherCount}</h2>
          <p>Teacher Reviews</p>
          <div className="stat-bottom">
            <span className="stat-indicator purple-indicator"></span>
            Manual verification
          </div>
        </div>
      </div>

      {/* AI WORKFLOW */}
      <section className="ai-workflow-section">
        <div className="section-heading">
          <div>
            <span className="section-eyebrow">SYSTEM ARCHITECTURE</span>
            <h2>How AI Evaluation Works</h2>
            <p>From student submission to the final evaluation decision.</p>
          </div>
          <span className="workflow-live-badge">
            <span></span> Workflow
          </span>
        </div>

        <div className="workflow-container">
          <div className="workflow-step input-step">
            <div className="workflow-icon">📥</div>
            <span className="workflow-number">STEP 01</span>
            <h3>Student Input</h3>
            <p>MCQ, OMR sheet, speech or sign response</p>
          </div>

          <div className="workflow-connector">
            <span>→</span>
          </div>

          <div className="workflow-step model-step">
            <div className="workflow-icon">🤖</div>
            <span className="workflow-number">STEP 02</span>
            <h3>AI Model</h3>
            <p>Analyzes the submitted response</p>
          </div>

          <div className="workflow-connector">
            <span>→</span>
          </div>

          <div className="workflow-step confidence-step">
            <div className="workflow-icon">📊</div>
            <span className="workflow-number">STEP 03</span>
            <h3>Confidence</h3>
            <p>Measures prediction reliability</p>
          </div>

          <div className="workflow-connector">
            <span>→</span>
          </div>

          <div className="workflow-step router-step">
            <div className="workflow-icon">🔀</div>
            <span className="workflow-number">STEP 04</span>
            <h3>Confidence Router</h3>
            <p>Chooses the evaluation pathway</p>
          </div>
        </div>

        <div className="workflow-outcomes">
          <div className="outcome-card outcome-direct">
            <div className="outcome-icon">⚡</div>
            <div>
              <h4>Direct Evaluation</h4>
              <p>High confidence → prediction accepted</p>
            </div>
            <span className="outcome-arrow">→</span>
          </div>

          <div className="outcome-card outcome-vlm">
            <div className="outcome-icon">🧠</div>
            <div>
              <h4>VLM Escalation</h4>
              <p>Additional semantic reasoning</p>
            </div>
            <span className="outcome-arrow">→</span>
          </div>

          <div className="outcome-card outcome-teacher">
            <div className="outcome-icon">👨‍🏫</div>
            <div>
              <h4>Teacher Review</h4>
              <p>Human verification when uncertain</p>
            </div>
            <span className="outcome-arrow">→</span>
          </div>
        </div>
      </section>

      {/* EVALUATION RECORDS */}
      <section className="evaluation-records-section">
        <div className="section-heading">
          <div>
            <span className="section-eyebrow">MODEL OUTPUTS</span>
            <h2>Evaluation Records</h2>
            <p>Explore individual AI predictions and decision routes.</p>
          </div>

          <div className="records-count">{evaluations.length} Records</div>
        </div>

        {loading ? (
          <div className="no-assessments">
            <p>Loading evaluation records...</p>
          </div>
        ) : evaluations.length === 0 ? (
          <div className="no-assessments">
            <p>No evaluation records available yet.</p>
          </div>
        ) : (
          <div className="evaluation-cards-grid">
            {evaluations.map((evaluation) => {
              const confidence = getConfidence(evaluation);
              const routeClass = getRouteClass(evaluation.routing);
              const confidenceColor = getConfidenceColor(confidence);

                return (
                  <div className="evaluation-card" key={evaluation.id}>
                    <div className="evaluation-card-header">
                      <div className={`modality-icon ${evaluation.modalitySlug}`}>
                        {getModalityIcon(evaluation.modality)}
                      </div>

                      <div className="evaluation-card-heading">
                        <span className="evaluation-id">{evaluation.id}</span>
                        <h3>{evaluation.student}</h3>
                      </div>

                    <span
                      className={`evaluation-status-badge ${evaluation.status.toLowerCase()}`}
                    >
                      {evaluation.status}
                    </span>
                  </div>

                  <div className="evaluation-modality-row">
                    <span className="modality-label">INPUT TYPE</span>
                    <span className="modality-value">
                      {getModalityIcon(evaluation.modality)} {evaluation.modality}
                    </span>
                  </div>

                  <div className="prediction-box">
                    <span className="prediction-label">AI PREDICTION</span>
                    <h2>{evaluation.prediction}</h2>
                  </div>

                  {/* CONFIDENCE METER */}
                  <div className="confidence-section">
                    <div className="confidence-top">
                      <div>
                        <span className="confidence-title">Model Confidence</span>
                        <small>{getConfidenceLabel(confidence)}</small>
                      </div>
                      <strong style={{ color: confidenceColor }}>
                        {evaluation.confidence}
                      </strong>
                    </div>

                    <div className="confidence-track">
                      <div
                        className="confidence-fill"
                        style={{
                          width: `${confidence}%`,
                          background: confidenceColor,
                        }}
                      ></div>
                    </div>

                    <div className="confidence-scale">
                      <span>0%</span>
                      <span>50%</span>
                      <span>100%</span>
                    </div>
                  </div>

                  {/* ROUTING */}
                  <div className={`routing-box ${routeClass}`}>
                    <div className="routing-icon">
                      {getRouteIcon(evaluation.routing)}
                    </div>
                    <div className="routing-text">
                      <span>DECISION ROUTE</span>
                      <strong>{evaluation.routing}</strong>
                    </div>
                  </div>

                  <div className="evaluation-card-footer">
                    <div className="vlm-indicator">
                      <span
                        className={`vlm-dot ${
                          evaluation.vlm === "Yes"
                            ? "vlm-active"
                            : "vlm-inactive"
                        }`}
                      ></span>
                      VLM {evaluation.vlm === "Yes" ? "Used" : "Not Used"}
                    </div>

                    <button
                      type="button"
                      className="evaluation-view-button"
                      onClick={() => setSelectedEvaluation(evaluation)}
                    >
                      View Details <span>↗</span>
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* DETAIL PANEL */}
      {selectedEvaluation && (
        <div
          className="evaluation-detail-overlay"
          onClick={() => setSelectedEvaluation(null)}
        >
          <div
            className="evaluation-detail-modal"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="detail-modal-header">
              <div>
                <span className="section-eyebrow">EVALUATION INSIGHTS</span>
                <h2>Evaluation Details</h2>
                <p>
                  {selectedEvaluation.id} · {selectedEvaluation.student}
                </p>
              </div>

              <button
                type="button"
                className="detail-close-button"
                onClick={() => setSelectedEvaluation(null)}
              >
                ×
              </button>
            </div>

            {/* DETAIL SUMMARY */}
            <div className="detail-summary-grid">
              <div className="detail-summary-item">
                <span>Student</span>
                <strong>{selectedEvaluation.student}</strong>
              </div>
              <div className="detail-summary-item">
                <span>Response Type</span>
                <strong>
                  {getModalityIcon(selectedEvaluation.modality)}{" "}
                  {selectedEvaluation.modality}
                </strong>
              </div>
              <div className="detail-summary-item">
                <span>Prediction</span>
                <strong>{selectedEvaluation.prediction}</strong>
              </div>
              <div className="detail-summary-item">
                <span>Confidence Score</span>
                <strong>{selectedEvaluation.confidence}</strong>
              </div>
            </div>

            {/* JOURNEY */}
            <div className="detail-journey">
              <h3>Evaluation Journey</h3>
              <p>How this response moved through the AI system</p>

              <div className="journey-list">
                <div className="journey-item completed-step">
                  <div className="journey-marker">✓</div>
                  <div className="journey-content">
                    <strong>Student Response Received</strong>
                    <span>
                      {selectedEvaluation.modality} input received by system
                    </span>
                  </div>
                </div>

                <div className="journey-item completed-step">
                  <div className="journey-marker">✓</div>
                  <div className="journey-content">
                    <strong>AI Model Prediction</strong>
                    <span>
                      Prediction generated: {selectedEvaluation.prediction}
                    </span>
                  </div>
                </div>

                <div className="journey-item completed-step">
                  <div className="journey-marker">✓</div>
                  <div className="journey-content">
                    <strong>Confidence Analysis</strong>
                    <span>
                      Model confidence: {selectedEvaluation.confidence}
                    </span>
                  </div>
                </div>

                <div
                  className={`journey-item ${
                    selectedEvaluation.status === "Completed"
                      ? "completed-step"
                      : "active-step"
                  }`}
                >
                  <div className="journey-marker">
                    {selectedEvaluation.status === "Completed" ? "✓" : "4"}
                  </div>
                  <div className="journey-content">
                    <strong>Routing Decision</strong>
                    <span>{selectedEvaluation.routing}</span>
                  </div>
                </div>

                <div
                  className={`journey-item ${
                    selectedEvaluation.status === "Completed"
                      ? "completed-step"
                      : "pending-step"
                  }`}
                >
                  <div className="journey-marker">
                    {selectedEvaluation.status === "Completed" ? "✓" : "5"}
                  </div>
                  <div className="journey-content">
                    <strong>Final Evaluation</strong>
                    <span>
                      {selectedEvaluation.status === "Completed"
                        ? "Evaluation process completed"
                        : "Awaiting additional review"}
                    </span>
                  </div>
                </div>
              </div>
            </div>

            {/* DECISION EXPLANATION */}
            <div
              className={`detail-decision-box ${getRouteClass(
                selectedEvaluation.routing
              )}`}
            >
              <div className="decision-icon">
                {getRouteIcon(selectedEvaluation.routing)}
              </div>
              <div>
                <h4>{selectedEvaluation.routing}</h4>
                <p>
                  {selectedEvaluation.routing === "Direct Evaluation"
                    ? "The model produced a high-confidence prediction. The result was accepted directly without additional verification."
                    : selectedEvaluation.routing === "VLM Escalation"
                    ? "The response was forwarded for additional semantic analysis to improve evaluation reliability."
                    : "The model was uncertain about the response. Human verification is required before finalizing the result."}
                </p>
              </div>
            </div>

            {/* FINAL STATUS */}
            <div className="detail-final-status">
              <span>FINAL STATUS</span>
              <strong className={selectedEvaluation.status.toLowerCase()}>
                {selectedEvaluation.status === "Completed" ? "✓ " : "◷ "}
                {selectedEvaluation.status}
              </strong>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default Evaluation;