
const API_BASE_URL = "http://127.0.0.1:8000";

// Get the saved access token
const getAuthHeaders = () => {
  const token = localStorage.getItem("access_token");

  return token
    ? { Authorization: `Bearer ${token}` }
    : {};
};

// Common API response handler
const handleResponse = async (response) => {
  const data = await response.json().catch(() => ({}));

  if (!response.ok) {
    throw new Error(
      data.detail || `Request failed (${response.status})`
    );
  }

  return data;
};

// LOGIN USER
export const loginUser = async (loginData) => {
  const response = await fetch(`${API_BASE_URL}/auth/login`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(loginData),
  });

  return handleResponse(response);
};

// GET ALL ASSESSMENTS

export const getAssessments = async () => {
  const response = await fetch(`${API_BASE_URL}/assessments/`, {
    method: "GET",
    headers: {
      ...getAuthHeaders(),
    },
  });

  return handleResponse(response);
};


// GET ONE ASSESSMENT
export const getAssessment = async (assessmentId) => {
  const response = await fetch(
    `${API_BASE_URL}/assessments/${assessmentId}`,
    {
      headers: {
        ...getAuthHeaders(),
      },
    }
  );

  return handleResponse(response);
};


// START ASSESSMENT
export const startAssessment = async (assessmentId) => {
  const response = await fetch(
    `${API_BASE_URL}/assessments/${assessmentId}/start`,
    {
      method: "POST",
      headers: {
        ...getAuthHeaders(),
      },
    }
  );

  return handleResponse(response);
};

// CREATE ASSESSMENT
export const createAssessment = async (assessmentData) => {
  const response = await fetch(`${API_BASE_URL}/assessments/`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(),
    },
    body: JSON.stringify(assessmentData),
  });

  return handleResponse(response);
};

// PUBLISH ASSESSMENT
export const publishAssessment = async (assessmentId) => {
  const response = await fetch(
    `${API_BASE_URL}/assessments/${assessmentId}/publish`,
    {
      method: "PATCH",
      headers: {
        ...getAuthHeaders(),
      },
    }
  );

  return handleResponse(response);
};



export const submitAssessment = async (submissionData) => {
  const response = await fetch(`${API_BASE_URL}/submissions/`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(),
    },
    body: JSON.stringify(submissionData),
  });

  return handleResponse(response);
};

// SUBMIT MULTIMODAL ASSESSMENT (OMR / VERBAL / SIGN)
export const submitMultimodalAssessment = async (formData) => {
  const response = await fetch(`${API_BASE_URL}/submissions/multimodal`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
    },
    body: formData,
  });

  return handleResponse(response);
};
// ==========================================
// GET TEACHER DASHBOARD STATISTICS
// ==========================================
export const getTeacherDashboard = async () => {
  const response = await fetch(`${API_BASE_URL}/teacher/dashboard`, {
    method: "GET",
    headers: {
      ...getAuthHeaders(),
    },
  });

  return handleResponse(response);
};


// ==========================================
// GET STUDENT RESULTS FOR TEACHER
// ==========================================
export const getTeacherResults = async () => {
  const response = await fetch(`${API_BASE_URL}/teacher/results`, {
    method: "GET",
    headers: {
      ...getAuthHeaders(),
    },
  });

  return handleResponse(response);
};



/* ==========================================
   GET TEACHER STUDENTS
========================================== */

export const getTeacherStudents = async () => {
  const response = await fetch(`${API_BASE_URL}/teacher/students`, {
    method: "GET",
    headers: {
      ...getAuthHeaders(),
    },
  });

  return handleResponse(response);
};



// GET STUDENT DASHBOARD
export const getStudentDashboard = async () => {
  const response = await fetch(
    `${API_BASE_URL}/student/dashboard`,
    {
      method: "GET",
      headers: {
        ...getAuthHeaders(),
      },
    }
  );

  return handleResponse(response);
};


// CREATE ASSESSMENT WITH OMR TEMPLATE (MULTIPART)
export const createAssessmentWithTemplate = async (formData) => {
  const response = await fetch(`${API_BASE_URL}/assessments/with-template`, {
    method: "POST",
    headers: {
      ...getAuthHeaders(),
    },
    body: formData,
  });

  return handleResponse(response);
};

// GET ASSESSMENT BY CODE
export const getAssessmentByCode = async (code) => {
  const response = await fetch(
    `${API_BASE_URL}/assessments/code/${encodeURIComponent(code)}`,
    {
      headers: {
        ...getAuthHeaders(),
      },
    }
  );

  return handleResponse(response);
};

// GET SINGLE SUBMISSION DETAIL FOR TEACHER REVIEW (SCREEN 10)
export const getTeacherSubmissionDetail = async (submissionId) => {
  const response = await fetch(
    `${API_BASE_URL}/teacher/submissions/${submissionId}`,
    {
      headers: {
        ...getAuthHeaders(),
      },
    }
  );

  return handleResponse(response);
};

// OVERRIDE SCORES & FINALIZE SUBMISSION (SCREEN 10)
export const reviewSubmissionScores = async (submissionId, payload) => {
  const response = await fetch(
    `${API_BASE_URL}/teacher/submissions/${submissionId}/review`,
    {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
      },
      body: JSON.stringify(payload),
    }
  );

  return handleResponse(response);
};

// GET STUDENT RESULT BY ASSESSMENT ID
// GET STUDENT RESULT BY ASSESSMENT ID
export const getStudentResult = async (assessmentId) => {
  const dashboardData = await getStudentDashboard();

  const lists = [
    dashboardData?.recent_results,
    dashboardData?.completed_assessments,
    dashboardData?.results,
    dashboardData?.submissions,
    dashboardData?.assessments,
  ].filter(Array.isArray);

  for (const list of lists) {
    const match = list.find(
      (item) =>
        String(item.assessment_id ?? item.id) === String(assessmentId)
    );
    if (match) {
      return {
        ...match,
        assessment: {
          title: match.title || "Assessment",
          subject: match.subject || "General",
        },
      };
    }
  }

  throw new Error("Result not found for this assessment.");
};

// REGISTER NEW STUDENT
export const registerStudent = async (studentData) => {
  const response = await fetch(`${API_BASE_URL}/auth/register/student`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(),
    },
    body: JSON.stringify(studentData),
  });

  return handleResponse(response);
};

// REMOVE STUDENT FROM DATABASE
export const deleteStudent = async (studentId) => {
  const response = await fetch(
    `${API_BASE_URL}/teacher/students/${studentId}`,
    {
      method: "DELETE",
      headers: {
        ...getAuthHeaders(),
      },
    }
  );

  return handleResponse(response);
};


export async function registerTeacher(payload) {
  const res = await fetch(`${API_BASE_URL}/auth/register/teacher`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || "Teacher registration failed.");
  return data;
}
