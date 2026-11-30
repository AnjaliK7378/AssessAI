import { useEffect, useState, useCallback } from "react";
import {
  getTeacherDashboard,
  getTeacherResults,
  getTeacherStudents,
} from "../../api";
import "./Reports.css";

const MODALITY_CONFIG = [
  {
    key: "mcq",
    aliases: ["mcq", "multiple choice", "objective", "quiz"],
    modality: "MCQ",
    icon: "☑️",
    color: "green",
    description: "Objective multiple-choice evaluation",
  },
  {
    key: "omr",
    aliases: ["omr", "image", "omr / image"],
    modality: "OMR / Image",
    icon: "📷",
    color: "blue",
    description: "Image-based answer evaluation",
  },
  {
    key: "verbal",
    aliases: ["verbal", "speech", "voice", "audio"],
    modality: "Speech",
    icon: "🎤",
    color: "purple",
    description: "Voice response evaluation",
  },
  {
    key: "sign",
    aliases: ["sign", "sign language", "gesture"],
    modality: "Sign Language",
    icon: "🤟",
    color: "orange",
    description: "Visual gesture recognition",
  },
];

function normalizeModality(rawModality) {
  return String(rawModality || "").trim().toLowerCase();
}

function Reports() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [statsData, setStatsData] = useState({
    totalStudents: 0,
    averageScore: 0,
    aiEvaluations: 0,
    pendingReviews: 0,
  });
  const [modalityReports, setModalityReports] = useState(
    MODALITY_CONFIG.map((m) => ({
      ...m,
      evaluations: 0,
      accuracy: 0,
    }))
  );

  const loadReportsData = useCallback(async () => {
    try {
      setLoading(true);
      setError("");

      const [dashboardRes, studentsRes, resultsRes] = await Promise.all([
        getTeacherDashboard().catch(() => null),
        getTeacherStudents().catch(() => null),
        getTeacherResults().catch(() => null),
      ]);

      const studentsList = Array.isArray(studentsRes)
        ? studentsRes
        : studentsRes?.students || [];

      const resultsList = Array.isArray(resultsRes)
        ? resultsRes
        : resultsRes?.results || resultsRes?.submissions || [];

      const totalStudents =
        dashboardRes?.total_students ??
        dashboardRes?.students_count ??
        studentsList.length ??
        0;

      const scoredItems = resultsList.filter(
        (item) =>
          item.score !== null &&
          item.score !== undefined &&
          Number(item.total_marks) > 0
      );

      const computedAvgScore =
        scoredItems.length > 0
          ? Math.round(
              scoredItems.reduce(
                (acc, item) =>
                  acc + (Number(item.score) / Number(item.total_marks)) * 100,
                0
              ) / scoredItems.length
            )
          : 0;

      const averageScore =
        dashboardRes?.average_score !== undefined &&
        dashboardRes?.average_score !== null
          ? Math.round(Number(dashboardRes.average_score))
          : computedAvgScore;

      const evaluatedItems = resultsList.filter((item) => {
        const st = String(item.status || "").toLowerCase();
        return (
          st === "evaluated" ||
          st === "reviewed" ||
          st === "finalized" ||
          (item.score !== null && item.score !== undefined)
        );
      });

      const aiEvaluations =
        dashboardRes?.ai_evaluations ??
        dashboardRes?.evaluated_count ??
        evaluatedItems.length ??
        0;

      const pendingItems = resultsList.filter((item) => {
        const st = String(item.status || "").toLowerCase();
        return (
          st === "pending_review" ||
          st === "submitted" ||
          st === "ai_evaluated"
        );
      });

      const pendingReviews =
        dashboardRes?.pending_reviews ??
        dashboardRes?.teacher_reviews ??
        pendingItems.length ??
        0;

      setStatsData({
        totalStudents,
        averageScore,
        aiEvaluations,
        pendingReviews,
      });

      const builtModalities = MODALITY_CONFIG.map((cfg) => {
        const matching = resultsList.filter((item) => {
          const mod = normalizeModality(
            item.modality || item.assessment_modality || item.type
          );
          return cfg.aliases.some((alias) => mod.includes(alias));
        });

        const evaluations = matching.length;

        const validScores = matching.filter(
          (item) =>
            item.score !== null &&
            item.score !== undefined &&
            Number(item.total_marks) > 0
        );

        const accuracy =
          validScores.length > 0
            ? Math.round(
                validScores.reduce(
                  (sum, item) =>
                    sum +
                    (Number(item.score) / Number(item.total_marks)) * 100,
                  0
                ) / validScores.length
              )
            : 0;

        return {
          ...cfg,
          evaluations,
          accuracy,
        };
      });

      setModalityReports(builtModalities);
    } catch (err) {
      setError(err.message || "Unable to load live report analytics.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadReportsData();
  }, [loadReportsData]);

  const reportStats = [
    {
      title: "Total Students",
      value: String(statsData.totalStudents),
      description: "Registered learners",
      icon: "👥",
      color: "blue",
      trend: "Student database",
    },
    {
      title: "Average Score",
      value: `${statsData.averageScore}%`,
      description: "Across all assessments",
      icon: "🎯",
      color: "green",
      trend: "Overall performance",
    },
    {
      title: "AI Evaluations",
      value: String(statsData.aiEvaluations),
      description: "Responses evaluated",
      icon: "🤖",
      color: "purple",
      trend: "AI processed responses",
    },
    {
      title: "Teacher Reviews",
      value: String(statsData.pendingReviews),
      description: "Pending verification",
      icon: "📝",
      color: "orange",
      trend: "Manual review queue",
    },
  ];

  const totalEvaluations = modalityReports.reduce(
    (sum, item) => sum + item.evaluations,
    0
  );

  const activeModalities = modalityReports.filter(
    (item) => item.evaluations > 0
  );

  const averageAccuracy =
    activeModalities.length > 0
      ? Math.round(
          activeModalities.reduce((sum, item) => sum + item.accuracy, 0) /
            activeModalities.length
        )
      : 0;

  const highestModality =
    activeModalities.length > 0
      ? [...activeModalities].sort((a, b) => b.accuracy - a.accuracy)[0]
      : null;

  const handleDownloadReport = () => {
    let csvContent = "AssessAI - Assessment Report\n\n";

    csvContent += "Overall Statistics\n";
    csvContent += "Category,Value,Description\n";

    reportStats.forEach((stat) => {
      csvContent += `"${stat.title}","${stat.value}","${stat.description}"\n`;
    });

    csvContent += "\nModality-wise Performance\n";
    csvContent += "Modality,Total Evaluations,Accuracy\n";

    modalityReports.forEach((report) => {
      csvContent += `"${report.modality}","${report.evaluations}","${report.accuracy}%"\n`;
    });

    csvContent += `\nTotal Evaluations,${totalEvaluations}\n`;
    csvContent += `Average Modality Accuracy,${averageAccuracy}%\n`;

    const blob = new Blob([csvContent], {
      type: "text/csv;charset=utf-8;",
    });

    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");

    link.href = url;
    link.download = "AssessAI_Performance_Report.csv";

    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);

    URL.revokeObjectURL(url);
  };

  return (
    <div className="reports-page">
      {/* Header */}
      <div className="reports-header">
        <div>
          <div className="reports-eyebrow">ANALYTICS OVERVIEW</div>
          <h1>Reports & Analytics</h1>
          <p>
            Monitor student performance, AI evaluation activity and assessment
            insights.
          </p>
        </div>

        <button
          type="button"
          className="reports-download-btn"
          onClick={handleDownloadReport}
        >
          <span>↓</span> Download Report
        </button>
      </div>

      {loading && <p>Loading live analytics...</p>}
      {error && !loading && <p style={{ color: "#dc2626" }}>{error}</p>}

      {/* Statistics */}
      <section className="reports-stat-grid">
        {reportStats.map((stat) => (
          <div
            className={`reports-stat-card ${stat.color}`}
            key={stat.title}
          >
            <div className="reports-stat-top">
              <div className="reports-stat-icon">{stat.icon}</div>
              <span className="reports-stat-label">{stat.title}</span>
            </div>

            <h2>{stat.value}</h2>
            <p>{stat.description}</p>

            <div className="reports-stat-footer">
              <span className="reports-stat-dot"></span>
              {stat.trend}
            </div>
          </div>
        ))}
      </section>

      {/* Performance Overview */}
      <section className="reports-performance-card">
        <div className="reports-section-header">
          <div>
            <h2>Evaluation Performance</h2>
            <p>Accuracy comparison across AI evaluation modalities</p>
          </div>

          <div className="reports-chart-legend">
            <span className="legend-dot"></span>
            Accuracy
          </div>
        </div>

        <div className="reports-chart">
          {modalityReports.map((report) => (
            <div className="reports-chart-item" key={report.modality}>
              <div className="reports-chart-label">
                <span>{report.icon}</span>
                <strong>{report.modality}</strong>
              </div>

              <div className="reports-chart-track">
                <div
                  className={`reports-chart-bar ${report.color}`}
                  style={{
                    width: `${Math.min(100, Math.max(0, report.accuracy))}%`,
                  }}
                >
                  <span>{report.accuracy}%</span>
                </div>
              </div>
            </div>
          ))}
        </div>

        <div className="reports-chart-summary">
          <div>
            <span>Total Evaluations</span>
            <strong>{totalEvaluations}</strong>
          </div>

          <div>
            <span>Average Modality Accuracy</span>
            <strong>{averageAccuracy}%</strong>
          </div>

          <div>
            <span>Highest Accuracy</span>
            <strong>
              {highestModality
                ? `${highestModality.modality} · ${highestModality.accuracy}%`
                : "N/A"}
            </strong>
          </div>
        </div>
      </section>

      {/* Modality cards */}
      <section className="reports-modality-section">
        <div className="reports-section-header">
          <div>
            <h2>Modality-wise Performance</h2>
            <p>Detailed breakdown of each AI evaluation method</p>
          </div>
        </div>

        <div className="reports-modality-grid">
          {modalityReports.map((report) => (
            <div
              className={`reports-modality-card ${report.color}`}
              key={report.modality}
            >
              <div className="reports-modality-top">
                <div className="reports-modality-icon">
                  {report.icon}
                </div>

                <span className="reports-modality-tag">
                  AI Modality
                </span>
              </div>

              <h3>{report.modality}</h3>
              <p>{report.description}</p>

              <div className="reports-modality-metrics">
                <div>
                  <span>Evaluations</span>
                  <strong>{report.evaluations}</strong>
                </div>

                <div>
                  <span>Accuracy</span>
                  <strong>{report.accuracy}%</strong>
                </div>
              </div>

              <div className="reports-mini-track">
                <div
                  className="reports-mini-fill"
                  style={{
                    width: `${Math.min(100, Math.max(0, report.accuracy))}%`,
                  }}
                ></div>
              </div>

              <div className="reports-modality-bottom">
                <span>Model performance</span>
                <strong>{report.accuracy}%</strong>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Report export section */}
      <section className="reports-export-card">
        <div className="reports-export-icon">📊</div>

        <div className="reports-export-content">
          <h3>Export Assessment Summary</h3>
          <p>
            Download the overall statistics and modality-wise evaluation
            performance as a CSV file for further analysis.
          </p>
        </div>

        <button
          type="button"
          className="reports-export-secondary"
          onClick={handleDownloadReport}
        >
          Export CSV <span>↗</span>
        </button>
      </section>
    </div>
  );
}

export default Reports;