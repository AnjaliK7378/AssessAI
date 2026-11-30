import { useState, useEffect, useCallback, useMemo } from "react";
import {
  getTeacherStudents,
  registerStudent,
  deleteStudent,
} from "../../api";
import "./Students.css";

function Students() {
  const [students, setStudents] = useState([]);
  const [searchTerm, setSearchTerm] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState("");

  // Add Student Modal state
  const [showAddModal, setShowAddModal] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState("");
  const [deletingId, setDeletingId] = useState(null);

  const [formData, setFormData] = useState({
    full_name: "",
    email: "",
    password: "",
    class_name: "",
    roll_number: "",
  });

  const fetchStudents = useCallback(async () => {
    try {
      setLoading(true);
      setError("");

      const data = await getTeacherStudents();
      setStudents(Array.isArray(data) ? data : []);
    } catch (err) {
      console.error("Students loading error:", err);
      setError(err.message || "Failed to load students.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchStudents();
  }, [fetchStudents]);

  const filteredStudents = useMemo(() => {
    const search = searchTerm.toLowerCase().trim();

    return students.filter((student) =>
      [
        student.full_name,
        student.email,
        student.class_name,
        student.roll_number,
        student.id,
      ]
        .filter(Boolean)
        .some((value) => String(value).toLowerCase().includes(search))
    );
  }, [students, searchTerm]);

  const totalAssessments = students.reduce(
    (total, student) => total + (student.assessment_count || 0),
    0
  );

  const classCount = new Set(
    students.map((student) => student.class_name).filter(Boolean)
  ).size;

  const getInitials = (name) => {
    return (name || "Student")
      .trim()
      .split(/\s+/)
      .slice(0, 2)
      .map((word) => word[0]?.toUpperCase())
      .join("");
  };

  const handleFormChange = (e) => {
    const { name, value } = e.target;
    setFormData((prev) => ({ ...prev, [name]: value }));
  };

  const handleAddStudent = async (e) => {
    e.preventDefault();
    setFormError("");
    setFeedback("");

    if (!formData.full_name.trim() || !formData.email.trim() || !formData.password) {
      setFormError("Full name, email, and password are required.");
      return;
    }

    try {
      setSubmitting(true);
      await registerStudent({
        full_name: formData.full_name.trim(),
        email: formData.email.trim(),
        password: formData.password,
        class_name: formData.class_name.trim() || null,
        roll_number: formData.roll_number.trim() || null,
      });

      setFormData({
        full_name: "",
        email: "",
        password: "",
        class_name: "",
        roll_number: "",
      });
      setShowAddModal(false);
      setFeedback("Student added successfully.");
      await fetchStudents();
    } catch (err) {
      setFormError(err.message || "Failed to add student.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleRemoveStudent = async (student) => {
    const confirmed = window.confirm(
      `Remove ${student.full_name} (${student.email}) from the database?`
    );
    if (!confirmed) return;

    try {
      setDeletingId(student.id);
      setError("");
      setFeedback("");
      await deleteStudent(student.id);
      setFeedback(`${student.full_name} removed successfully.`);
      await fetchStudents();
    } catch (err) {
      setError(err.message || "Failed to remove student.");
    } finally {
      setDeletingId(null);
    }
  };

  if (loading) {
    return (
      <div className="students-page">
        <div className="students-loading">
          <div className="students-spinner"></div>
          <h2>Loading students...</h2>
          <p>Fetching student records from your database.</p>
        </div>
      </div>
    );
  }

  return (
    <div className="students-page">
      {/* Header */}
      <header className="students-header">
        <div>
          <span className="students-eyebrow">
            <span className="students-live-dot"></span>
            LEARNER MANAGEMENT
          </span>

          <h1>Students</h1>

          <p>
            Manage learners and monitor their assessment participation.
          </p>
        </div>

        <div style={{ display: "flex", gap: "10px" }}>
          <button
            type="button"
            className="students-refresh-btn"
            onClick={() => {
              setFormError("");
              setShowAddModal(true);
            }}
          >
            + Add Student
          </button>

          <button
            type="button"
            className="students-refresh-btn"
            onClick={fetchStudents}
          >
            ↻ Refresh
          </button>
        </div>
      </header>

      {/* Feedback */}
      {feedback && (
        <div
          style={{
            padding: "12px 16px",
            borderRadius: "10px",
            backgroundColor: "#ecfdf5",
            color: "#065f46",
            border: "1px solid #a7f3d0",
            marginBottom: "16px",
          }}
        >
          ✓ {feedback}
        </div>
      )}

      {/* Error */}
      {error && (
        <div className="students-error">
          <span>⚠️ {error}</span>
          <button type="button" onClick={fetchStudents}>
            Retry
          </button>
        </div>
      )}

      {/* Summary cards */}
      <div className="students-stats-grid">
        <div className="students-stat-card">
          <div className="students-stat-icon blue">👨‍🎓</div>
          <div className="students-stat-info">
            <span>Total Students</span>
            <h2>{students.length}</h2>
            <small>Registered learners</small>
          </div>
        </div>

        <div className="students-stat-card">
          <div className="students-stat-icon purple">🏫</div>
          <div className="students-stat-info">
            <span>Total Classes</span>
            <h2>{classCount}</h2>
            <small>Classes represented</small>
          </div>
        </div>

        <div className="students-stat-card">
          <div className="students-stat-icon green">📝</div>
          <div className="students-stat-info">
            <span>Assessment Submissions</span>
            <h2>{totalAssessments}</h2>
            <small>Participation records</small>
          </div>
        </div>
      </div>

      {/* Students table */}
      <section className="students-card">
        <div className="students-card-header">
          <div>
            <h2>Student Directory</h2>
            <p>Student records retrieved from your database</p>
          </div>

          <div className="students-search">
            <span>⌕</span>
            <input
              type="text"
              placeholder="Search name, email, class or roll no..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
            />

            {searchTerm && (
              <button
                type="button"
                onClick={() => setSearchTerm("")}
                title="Clear search"
              >
                ✕
              </button>
            )}
          </div>
        </div>

        <div className="students-table-wrapper">
          <table className="students-table">
            <thead>
              <tr>
                <th>Student</th>
                <th>Student ID</th>
                <th>Class</th>
                <th>Roll Number</th>
                <th>Assessments</th>
                <th>Registration</th>
                <th>Action</th>
              </tr>
            </thead>

            <tbody>
              {filteredStudents.length > 0 ? (
                filteredStudents.map((student) => (
                  <tr key={student.id}>
                    <td>
                      <div className="students-user-cell">
                        <div className="students-avatar">
                          {getInitials(student.full_name)}
                        </div>

                        <div className="students-user-info">
                          <strong>{student.full_name}</strong>
                          <small>{student.email}</small>
                        </div>
                      </div>
                    </td>

                    <td>
                      <span className="students-id">
                        STU{String(student.id).padStart(3, "0")}
                      </span>
                    </td>

                    <td>
                      <span className="students-class-badge">
                        {student.class_name || "—"}
                      </span>
                    </td>

                    <td>{student.roll_number || "—"}</td>

                    <td>
                      <span className="students-assessment-count">
                        {student.assessment_count ?? 0}
                      </span>
                    </td>

                    <td>
                      <span className="students-status">
                        <span className="students-status-dot"></span>
                        Registered
                      </span>
                    </td>

                    <td>
                      <button
                        type="button"
                        disabled={deletingId === student.id}
                        onClick={() => handleRemoveStudent(student)}
                        style={{
                          padding: "6px 12px",
                          borderRadius: "6px",
                          border: "1px solid #fecaca",
                          backgroundColor: "#fef2f2",
                          color: "#dc2626",
                          fontWeight: 600,
                          cursor: "pointer",
                        }}
                      >
                        {deletingId === student.id ? "Removing..." : "Remove"}
                      </button>
                    </td>
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan="7">
                    <div className="students-empty">
                      <div className="students-empty-icon">🔍</div>

                      <h3>
                        {searchTerm
                          ? "No matching students"
                          : "No students registered yet"}
                      </h3>

                      <p>
                        {searchTerm
                          ? "Try searching with another name, email, class or roll number."
                          : "Registered students will appear here automatically."}
                      </p>

                      {searchTerm && (
                        <button
                          type="button"
                          onClick={() => setSearchTerm("")}
                        >
                          Clear Search
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        <div className="students-table-footer">
          <span>
            Showing <strong>{filteredStudents.length}</strong> of{" "}
            <strong>{students.length}</strong> students
          </span>

          <span className="students-database-indicator">
            <span></span>
            Live database data
          </span>
        </div>
      </section>

      {/* Add Student Modal */}
      {showAddModal && (
        <div
          onClick={() => !submitting && setShowAddModal(false)}
          style={{
            position: "fixed",
            inset: 0,
            backgroundColor: "rgba(15, 23, 42, 0.5)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 1000,
            padding: "16px",
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              backgroundColor: "#fff",
              borderRadius: "12px",
              padding: "24px",
              width: "100%",
              maxWidth: "440px",
            }}
          >
            <h2 style={{ marginTop: 0 }}>Add Student</h2>

            <form
              onSubmit={handleAddStudent}
              style={{ display: "flex", flexDirection: "column", gap: "12px" }}
            >
              <div>
                <label>Full Name *</label>
                <input
                  type="text"
                  name="full_name"
                  value={formData.full_name}
                  onChange={handleFormChange}
                  required
                  style={{ width: "100%", padding: "8px 10px", marginTop: "4px" }}
                />
              </div>

              <div>
                <label>Email *</label>
                <input
                  type="email"
                  name="email"
                  value={formData.email}
                  onChange={handleFormChange}
                  required
                  style={{ width: "100%", padding: "8px 10px", marginTop: "4px" }}
                />
              </div>

              <div>
                <label>Password *</label>
                <input
                  type="password"
                  name="password"
                  value={formData.password}
                  onChange={handleFormChange}
                  required
                  style={{ width: "100%", padding: "8px 10px", marginTop: "4px" }}
                />
              </div>

              <div>
                <label>Class Name</label>
                <input
                  type="text"
                  name="class_name"
                  placeholder="e.g. TY-CSE-A"
                  value={formData.class_name}
                  onChange={handleFormChange}
                  style={{ width: "100%", padding: "8px 10px", marginTop: "4px" }}
                />
              </div>

              <div>
                <label>Roll Number</label>
                <input
                  type="text"
                  name="roll_number"
                  placeholder="e.g. 24"
                  value={formData.roll_number}
                  onChange={handleFormChange}
                  style={{ width: "100%", padding: "8px 10px", marginTop: "4px" }}
                />
              </div>

              {formError && (
                <div style={{ color: "#dc2626", fontSize: "0.9rem" }}>
                  {formError}
                </div>
              )}

              <div
                style={{
                  display: "flex",
                  justifyContent: "flex-end",
                  gap: "10px",
                  marginTop: "8px",
                }}
              >
                <button
                  type="button"
                  disabled={submitting}
                  onClick={() => setShowAddModal(false)}
                  style={{ padding: "8px 14px", cursor: "pointer" }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  style={{ padding: "8px 14px", cursor: "pointer" }}
                >
                  {submitting ? "Saving..." : "Save Student"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

export default Students;