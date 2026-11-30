import { useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";

import "../App.css";

function MainLayout() {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const navigate = useNavigate();

  const closeSidebar = () => {
    setSidebarOpen(false);
  };

  const handleLogout = () => {
    localStorage.removeItem("access_token");
    localStorage.removeItem("user");
    localStorage.removeItem("role");
    sessionStorage.clear();
    setSidebarOpen(false);
    navigate("/login", { replace: true });
  };

  return (
    <div className="app">

      {/* Mobile Header */}
      <header className="mobile-header">
        <button
          className="menu-button"
          onClick={() => setSidebarOpen(!sidebarOpen)}
        >
          ☰
        </button>

        <div className="mobile-logo">
          <strong>AssessAI</strong>
          <span>Learner Assessment</span>
        </div>
      </header>

      {/* Overlay */}
      {sidebarOpen && (
        <div
          className="sidebar-overlay"
          onClick={closeSidebar}
        ></div>
      )}

      {/* Sidebar */}
      <aside className={`sidebar ${sidebarOpen ? "sidebar-open" : ""}`}>

        <div className="logo">
          <h2>AssessAI</h2>
          <p>Learner Assessment</p>
        </div>

        <nav>

          <NavLink
            to="/teacher/dashboard"
            className={({ isActive }) =>
              `nav-item ${isActive ? "active" : ""}`
            }
            onClick={closeSidebar}
          >
            Dashboard
          </NavLink>

          <NavLink
            to="/teacher/students"
            className={({ isActive }) =>
              `nav-item ${isActive ? "active" : ""}`
            }
            onClick={closeSidebar}
          >
            Students
          </NavLink>

          <NavLink
            to="/teacher/assessments"
            className={({ isActive }) =>
              `nav-item ${isActive ? "active" : ""}`
            }
            onClick={closeSidebar}
          >
            Assessments
          </NavLink>

          <NavLink
            to="/teacher/responses"
            className={({ isActive }) =>
              `nav-item ${isActive ? "active" : ""}`
            }
            onClick={closeSidebar}
          >
            Responses
          </NavLink>

          <NavLink
            to="/teacher/evaluation"
            className={({ isActive }) =>
              `nav-item ${isActive ? "active" : ""}`
            }
            onClick={closeSidebar}
          >
            AI Evaluation
          </NavLink>

          <NavLink
            to="/teacher/results"
            className={({ isActive }) =>
              `nav-item ${isActive ? "active" : ""}`
            }
            onClick={closeSidebar}
          >
            Results
          </NavLink>

          <NavLink
            to="/teacher/reports"
            className={({ isActive }) =>
              `nav-item ${isActive ? "active" : ""}`
            }
            onClick={closeSidebar}
          >
            Reports
          </NavLink>

        </nav>

        <div className="sidebar-bottom">
          <NavLink
            to="/teacher/settings"
            className={({ isActive }) =>
              `nav-item ${isActive ? "active" : ""}`
            }
            onClick={closeSidebar}
          >
            ⚙️ Settings
          </NavLink>

          <button
            type="button"
            className="nav-item"
            onClick={handleLogout}
            style={{
              width: "100%",
              textAlign: "left",
              background: "transparent",
              border: "none",
              cursor: "pointer",
              color: "#dc2626",
              fontWeight: 600,
              marginTop: "6px",
            }}
          >
            🚪 Logout
          </button>
        </div>

      </aside>

      {/* Main Content */}
      <main className="main-content">
        <Outlet />
      </main>

    </div>
  );
}

export default MainLayout;