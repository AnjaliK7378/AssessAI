import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { registerStudent, registerTeacher } from "../../api";
import "./Register.css";

function Register() {
  const navigate = useNavigate();

  const [role, setRole] = useState("student");
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [subject, setSubject] = useState("");
  const [className, setClassName] = useState("");
  const [rollNumber, setRollNumber] = useState("");

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const handleRegister = async (e) => {
    e.preventDefault();
    setError("");
    setSuccess("");

    if (!fullName.trim() || !email.trim() || !password) {
      setError("Full name, email, and password are required.");
      return;
    }

    if (password.length < 6) {
      setError("Password must be at least 6 characters long.");
      return;
    }

    if (password !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }

    try {
      setLoading(true);

      if (role === "teacher") {
        await registerTeacher({
          full_name: fullName.trim(),
          email: email.trim(),
          password,
          subject: subject.trim() || null,
        });
      } else {
        await registerStudent({
          full_name: fullName.trim(),
          email: email.trim(),
          password,
          class_name: className.trim() || null,
          roll_number: rollNumber.trim() || null,
        });
      }

      setSuccess("Account created successfully! Redirecting to login...");
      setTimeout(() => {
        navigate("/login");
      }, 1200);
    } catch (err) {
      console.error("Registration error:", err);
      setError(err.message || "Unable to register. Please try again.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="register-page">
      <div className="register-card">
        <div className="register-header">
          <h1>AssessAI</h1>
          <p>Learner Assessment System</p>
        </div>

        <div className="register-title">
          <h2>Create Account</h2>
          <p>Register as a student or teacher to get started</p>
        </div>

        <div className="role-selection">
          <button
            type="button"
            className={`role-card ${role === "student" ? "selected" : ""}`}
            onClick={() => {
              setRole("student");
              setError("");
            }}
          >
            <div className="role-icon">👨‍🎓</div>
            <strong>Student</strong>
            <span>Take assessments</span>
          </button>

          <button
            type="button"
            className={`role-card ${role === "teacher" ? "selected" : ""}`}
            onClick={() => {
              setRole("teacher");
              setError("");
            }}
          >
            <div className="role-icon">👨‍🏫</div>
            <strong>Teacher</strong>
            <span>Manage assessments</span>
          </button>
        </div>

        <form onSubmit={handleRegister}>
          <label>Full Name *</label>
          <input
            type="text"
            placeholder="Enter your full name"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            required
          />

          <label>Email Address *</label>
          <input
            type="email"
            placeholder="Enter your email address"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />

          {role === "student" ? (
            <div className="register-row">
              <div>
                <label>Class Name</label>
                <input
                  type="text"
                  placeholder="e.g. TY-CSE-A"
                  value={className}
                  onChange={(e) => setClassName(e.target.value)}
                />
              </div>

              <div>
                <label>Roll Number</label>
                <input
                  type="text"
                  placeholder="e.g. 24"
                  value={rollNumber}
                  onChange={(e) => setRollNumber(e.target.value)}
                />
              </div>
            </div>
          ) : (
            <>
              <label>Subject / Department</label>
              <input
                type="text"
                placeholder="e.g. Computer Networks"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
              />
            </>
          )}

          <label>Password *</label>
          <input
            type="password"
            placeholder="Create a password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />

          <label>Confirm Password *</label>
          <input
            type="password"
            placeholder="Re-enter your password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            required
          />

          {error && <div className="register-error">{error}</div>}
          {success && <div className="register-success">{success}</div>}

          <button
            type="submit"
            className="register-button"
            disabled={loading}
          >
            {loading ? "Creating Account..." : "Register"}
          </button>
        </form>

        <p className="register-footer-text">
          Already have an account? <Link to="/login">Login here</Link>
        </p>
      </div>
    </div>
  );
}

export default Register;