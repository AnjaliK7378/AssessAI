import {
  getAssessment,
  startAssessment,
  submitAssessment,
  submitMultimodalAssessment,
} from "../../api";

import { useState, useEffect, useRef } from "react";
import { useParams, useNavigate } from "react-router-dom";
import "./StudentTest.css";

function StudentTest() {
  const { assessmentId } = useParams();
  const navigate = useNavigate();

  const [assessment, setAssessment] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [currentQuestion, setCurrentQuestion] = useState(0);
  const [answers, setAnswers] = useState({});
  const [uploadedFile, setUploadedFile] = useState(null); // OMR sheet image

  // Per-question media blobs/files for Verbal (audio) & Sign Language (video)
  const [mediaResponses, setMediaResponses] = useState({});
  const [isRecording, setIsRecording] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);

  const [isCameraOn, setIsCameraOn] = useState(false);
  const [cameraStream, setCameraStream] = useState(null);

  const [submitting, setSubmitting] = useState(false);
  const [remainingSeconds, setRemainingSeconds] = useState(null);

  const timerRef = useRef(null);
  const recordTimerRef = useRef(null);
  const mediaRecorderRef = useRef(null);
  const recordedChunksRef = useRef([]);
  const activeStreamRef = useRef(null);
  const submitLockRef = useRef(false);

  // Load assessment and start/retrieve attempt.
  useEffect(() => {
    let mounted = true;

    const fetchAssessment = async () => {
      try {
        setLoading(true);
        setError("");

        const attempt = await startAssessment(assessmentId);

        if (!attempt || typeof attempt !== "object") {
          throw new Error(
            "This assessment attempt is no longer active or has already been completed."
          );
        }

        if (attempt.status !== "in_progress") {
          throw new Error(
            `Your assessment attempt is ${attempt.status}.`
          );
        }

        if (!mounted) return;

        setRemainingSeconds(attempt.remaining_seconds);

        const data = await getAssessment(assessmentId);

        if (data.status?.toLowerCase() !== "active") {
          throw new Error("This assessment has not been published.");
        }

        const formattedQuestions = (data.questions || []).map((q) => {
          let options = [];

          if (Array.isArray(q.options)) {
            options = q.options;
          } else if (typeof q.options === "string") {
            try {
              const parsed = JSON.parse(q.options);
              options = Array.isArray(parsed) ? parsed : [];
            } catch {
              options = q.options.split(",");
            }
          }

          return {
            ...q,
            options: options
              .map((option) => String(option).trim())
              .filter(Boolean),
          };
        });

        if (!formattedQuestions.length) {
          throw new Error("This assessment has no questions.");
        }

        if (mounted) {
          setAssessment({
            ...data,
            questions: formattedQuestions,
          });
        }
      } catch (err) {
        console.error("Assessment loading error:", err);
        if (mounted) {
          setError(err.message || "Unable to load assessment.");
        }
      } finally {
        if (mounted) setLoading(false);
      }
    };

    fetchAssessment();

    return () => {
      mounted = false;
    };
  }, [assessmentId]);

  // Countdown timer.
  useEffect(() => {
    if (remainingSeconds === null || remainingSeconds <= 0) {
      return;
    }

    timerRef.current = setInterval(() => {
      setRemainingSeconds((previous) => {
        if (previous <= 1) {
          clearInterval(timerRef.current);
          return 0;
        }

        return previous - 1;
      });
    }, 1000);

    return () => clearInterval(timerRef.current);
  }, [remainingSeconds === null]);

  // Automatically handle time expiry.
  useEffect(() => {
    if (remainingSeconds !== 0 || !assessment) return;

    alert("Time is over! Your assessment attempt has expired.");
    navigate("/student/dashboard");
  }, [remainingSeconds, assessment, navigate]);

  // Cleanup camera/mic streams on unmount.
  useEffect(() => {
    return () => {
      clearInterval(recordTimerRef.current);
      if (cameraStream) {
        cameraStream.getTracks().forEach((track) => track.stop());
      }
      if (activeStreamRef.current) {
        activeStreamRef.current.getTracks().forEach((track) => track.stop());
      }
    };
  }, [cameraStream]);

  const formatTime = (seconds) => {
    const minutes = Math.floor(seconds / 60);
    const secs = seconds % 60;

    return `${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  };

  const formatModality = (modality) => {
    const modalityMap = {
      omr: "OMR Sheet",
      verbal: "Verbal / Speech",
      sign: "Sign Language",
      speech: "Verbal / Speech",
      sign_language: "Sign Language",
      mcq: "MCQ",
    };

    return modalityMap[modality?.toLowerCase()] || modality;
  };

  if (loading) {
    return (
      <div className="test-error">
        <h2>Loading Assessment...</h2>
        <p>Please wait while we load your questions.</p>
      </div>
    );
  }

  if (error || !assessment) {
    return (
      <div className="test-error">
        <h2>Assessment Not Available</h2>
        <p>{error || "Assessment could not be found."}</p>

        <button onClick={() => navigate("/student/dashboard")}>
          Back to Dashboard
        </button>
      </div>
    );
  }

  const questions = assessment.questions;
  const question = questions[currentQuestion];
  const rawModality = assessment.modality?.toLowerCase();
  const modality =
    rawModality === "speech"
      ? "verbal"
      : rawModality === "sign_language"
      ? "sign"
      : rawModality;

  const progress = ((currentQuestion + 1) / questions.length) * 100;

  const handleAnswerChange = (answer) => {
    setAnswers((prev) => ({
      ...prev,
      [question.id]: answer,
    }));
  };

  const handleNext = () => {
    if (isRecording) {
      alert("Please stop your current recording before switching questions.");
      return;
    }
    if (currentQuestion < questions.length - 1) {
      setCurrentQuestion((prev) => prev + 1);
    }
  };

  const handlePrevious = () => {
    if (isRecording) {
      alert("Please stop your current recording before switching questions.");
      return;
    }
    if (currentQuestion > 0) {
      setCurrentQuestion((prev) => prev - 1);
    }
  };

  // OMR sheet file upload
  const handleFileChange = (event) => {
    const file = event.target.files?.[0];
    if (!file) return;

    if (!file.type.startsWith("image/")) {
      alert("Please upload a valid image.");
      event.target.value = "";
      return;
    }

    setUploadedFile(file);
  };

  // Start Audio (Verbal) or Video (Sign Language) recording
  const startRecording = async (type) => {
    try {
      const constraints =
        type === "verbal"
          ? { audio: true, video: false }
          : { video: true, audio: false };

      const stream =
        type === "sign" && cameraStream
          ? cameraStream
          : await navigator.mediaDevices.getUserMedia(constraints);

      if (type === "sign" && !cameraStream) {
        setCameraStream(stream);
        setIsCameraOn(true);
      }

      activeStreamRef.current = stream;
      recordedChunksRef.current = [];

      const mimeType =
        type === "verbal"
          ? MediaRecorder.isTypeSupported("audio/webm")
            ? "audio/webm"
            : ""
          : MediaRecorder.isTypeSupported("video/webm")
          ? "video/webm"
          : "";

      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);

      const targetQuestionId = question.id;

      recorder.ondataavailable = (event) => {
        if (event.data && event.data.size > 0) {
          recordedChunksRef.current.push(event.data);
        }
      };

      recorder.onstop = () => {
        const blobType = type === "verbal" ? "audio/webm" : "video/webm";
        const ext = "webm";
        const blob = new Blob(recordedChunksRef.current, { type: blobType });
        const file = new File(
          [blob],
          `q_${targetQuestionId}_${type}.${ext}`,
          { type: blobType }
        );
        const previewUrl = URL.createObjectURL(blob);

        setMediaResponses((prev) => ({
          ...prev,
          [targetQuestionId]: {
            file,
            previewUrl,
            name: file.name,
            type,
          },
        }));

        if (type === "verbal") {
          stream.getTracks().forEach((track) => track.stop());
          activeStreamRef.current = null;
        }
      };

      mediaRecorderRef.current = recorder;
      recorder.start();
      setIsRecording(true);
      setRecordingSeconds(0);

      recordTimerRef.current = setInterval(() => {
        setRecordingSeconds((sec) => sec + 1);
      }, 1000);
    } catch (err) {
      console.error("Recording error:", err);
      alert(
        type === "verbal"
          ? "Unable to access microphone. Please allow microphone permission."
          : "Unable to access camera. Please allow camera permission."
      );
    }
  };

  const stopRecording = () => {
    clearInterval(recordTimerRef.current);
    if (
      mediaRecorderRef.current &&
      mediaRecorderRef.current.state !== "inactive"
    ) {
      mediaRecorderRef.current.stop();
    }
    setIsRecording(false);
  };

  const handleMediaFileUpload = (event, type) => {
    const file = event.target.files?.[0];
    if (!file) return;

    const previewUrl = URL.createObjectURL(file);
    setMediaResponses((prev) => ({
      ...prev,
      [question.id]: {
        file,
        previewUrl,
        name: file.name,
        type,
      },
    }));
  };

  const removeMediaResponse = (questionId) => {
    setMediaResponses((prev) => {
      const updated = { ...prev };
      delete updated[questionId];
      return updated;
    });
  };

  const startCamera = async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: true,
        audio: false,
      });

      setCameraStream(stream);
      setIsCameraOn(true);
    } catch (err) {
      console.error("Camera error:", err);
      alert("Unable to access camera. Please allow camera permission.");
    }
  };

  const stopCamera = () => {
    if (isRecording) stopRecording();
    cameraStream?.getTracks().forEach((track) => track.stop());
    setCameraStream(null);
    setIsCameraOn(false);
  };

  const renderResponseArea = () => {
    switch (modality) {
      case "mcq":
        return (
          <div className="mcq-box">
            <h3>Select an answer</h3>

            <div className="options-grid">
              {question.options.map((option, index) => (
                <button
                  type="button"
                  key={index}
                  className={`option-button ${
                    answers[question.id] === option ? "selected" : ""
                  }`}
                  onClick={() => handleAnswerChange(option)}
                >
                  <span className="option-letter">
                    {String.fromCharCode(65 + index)}
                  </span>
                  <span>{option}</span>
                </button>
              ))}
            </div>
          </div>
        );

      case "omr":
        return (
          <div className="response-box omr-box">
            <div className="response-icon">📷</div>
            <h3>OMR Answer Sheet</h3>

            <p>
              Complete your answer sheet for all {questions.length} question(s)
              and upload one clear image of the completed sheet.
            </p>

            <label className="upload-button">
              📁 Upload OMR Sheet
              <input
                type="file"
                accept="image/*"
                onChange={handleFileChange}
                hidden
              />
            </label>

            {uploadedFile && (
              <div className="omr-preview">
                <p>Selected: {uploadedFile.name}</p>

                <img
                  src={URL.createObjectURL(uploadedFile)}
                  alt="OMR Preview"
                  className="omr-image-preview"
                />

                <button
                  type="button"
                  className="remove-file-button"
                  onClick={() => setUploadedFile(null)}
                >
                  Remove Image
                </button>
              </div>
            )}
          </div>
        );

      case "verbal": {
        const currentAudio = mediaResponses[question.id];
        return (
          <div className="response-box speech-box">
            <div className="response-icon">🎤</div>
            <h3>Verbal / Speech Response</h3>
            <p>Record your spoken answer or upload an audio file.</p>

            <div style={{ display: "flex", gap: "10px", justifyContent: "center", flexWrap: "wrap", marginTop: "12px" }}>
              {!isRecording ? (
                <button
                  type="button"
                  className="camera-button"
                  onClick={() => startRecording("verbal")}
                >
                  🎙️ Start Recording
                </button>
              ) : (
                <button
                  type="button"
                  className="stop-camera-button"
                  onClick={stopRecording}
                >
                  ⏹️ Stop Recording ({formatTime(recordingSeconds)})
                </button>
              )}

              <label className="upload-button" style={{ margin: 0 }}>
                📁 Upload Audio
                <input
                  type="file"
                  accept="audio/*"
                  onChange={(e) => handleMediaFileUpload(e, "verbal")}
                  hidden
                />
              </label>
            </div>

            {currentAudio && (
              <div className="omr-preview" style={{ marginTop: "16px" }}>
                <p>Recorded / Selected: {currentAudio.name}</p>
                <audio controls src={currentAudio.previewUrl} />
                <button
                  type="button"
                  className="remove-file-button"
                  onClick={() => removeMediaResponse(question.id)}
                >
                  Remove Audio
                </button>
              </div>
            )}
          </div>
        );
      }

      case "sign": {
        const currentVideo = mediaResponses[question.id];
        return (
          <div className="response-box sign-box">
            <div className="response-icon">🤟</div>
            <h3>Sign Language Response</h3>
            <p>Record your sign language response via camera or upload a video clip.</p>

            {!isCameraOn ? (
              <div style={{ display: "flex", gap: "10px", justifyContent: "center", flexWrap: "wrap", marginTop: "12px" }}>
                <button
                  type="button"
                  className="camera-button"
                  onClick={startCamera}
                >
                  📹 Enable Camera
                </button>

                <label className="upload-button" style={{ margin: 0 }}>
                  📁 Upload Video
                  <input
                    type="file"
                    accept="video/*"
                    onChange={(e) => handleMediaFileUpload(e, "sign")}
                    hidden
                  />
                </label>
              </div>
            ) : (
              <>
                <div className="camera-preview-container">
                  <video
                    autoPlay
                    playsInline
                    muted
                    ref={(video) => {
                      if (video && cameraStream && video.srcObject !== cameraStream) {
                        video.srcObject = cameraStream;
                      }
                    }}
                    className="camera-preview"
                  />
                </div>

                <div style={{ display: "flex", gap: "10px", justifyContent: "center", flexWrap: "wrap", marginTop: "12px" }}>
                  {!isRecording ? (
                    <button
                      type="button"
                      className="camera-button"
                      onClick={() => startRecording("sign")}
                    >
                      ⏺️ Record Sign Answer
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="stop-camera-button"
                      onClick={stopRecording}
                    >
                      ⏹️ Stop Recording ({formatTime(recordingSeconds)})
                    </button>
                  )}

                  <button
                    type="button"
                    className="stop-camera-button"
                    onClick={stopCamera}
                  >
                    Turn Off Camera
                  </button>
                </div>
              </>
            )}

            {currentVideo && (
              <div className="omr-preview" style={{ marginTop: "16px" }}>
                <p>Recorded / Selected: {currentVideo.name}</p>
                <video
                  controls
                  src={currentVideo.previewUrl}
                  className="camera-preview"
                  style={{ maxHeight: "220px" }}
                />
                <button
                  type="button"
                  className="remove-file-button"
                  onClick={() => removeMediaResponse(question.id)}
                >
                  Remove Video
                </button>
              </div>
            )}
          </div>
        );
      }

      default:
        return (
          <div className="response-box">
            <h3>Response Method Not Available</h3>
          </div>
        );
    }
  };

  const handleSubmit = async () => {
    if (submitting || submitLockRef.current) return;

    if (isRecording) {
      alert("Please stop recording before submitting the assessment.");
      return;
    }

    if (remainingSeconds <= 0) {
      alert("Assessment time has expired.");
      navigate("/student/dashboard");
      return;
    }

    // 1. MCQ (existing working JSON submission)
    if (modality === "mcq") {
      const unanswered = questions.filter((q) => !answers[q.id]);

      if (unanswered.length > 0) {
        alert(
          `Please answer all questions. ${unanswered.length} question(s) remain unanswered.`
        );
        return;
      }

      try {
        submitLockRef.current = true;
        setSubmitting(true);

        const result = await submitAssessment({
          assessment_id: Number(assessmentId),
          answers,
        });

        alert(
          result.status === "evaluated"
            ? `Assessment submitted successfully!\nYour Score: ${result.score} / ${result.total_marks}`
            : "Assessment submitted successfully!"
        );

        navigate("/student/dashboard");
      } catch (err) {
        console.error("Submission error:", err);
        alert(err.message || "Failed to submit assessment.");
      } finally {
        submitLockRef.current = false;
        setSubmitting(false);
      }
      return;
    }

    // 2. OMR Sheet (multipart image upload)
    if (modality === "omr") {
      if (!uploadedFile) {
        alert("Please upload your completed OMR answer sheet.");
        return;
      }

      try {
        submitLockRef.current = true;
        setSubmitting(true);

        const formData = new FormData();
        formData.append("assessment_id", String(assessmentId));
        formData.append("modality", "omr");
        formData.append("omr_sheet", uploadedFile);

        await submitMultimodalAssessment(formData);

        alert("OMR sheet submitted successfully! It is queued for evaluation.");
        navigate("/student/dashboard");
      } catch (err) {
        console.error("OMR submission error:", err);
        alert(err.message || "Failed to submit OMR sheet.");
      } finally {
        submitLockRef.current = false;
        setSubmitting(false);
      }
      return;
    }

    // 3. Verbal / Speech or Sign Language (multipart per-question audio/video files)
    if (modality === "verbal" || modality === "sign") {
      const missing = questions.filter((q) => !mediaResponses[q.id]?.file);
      if (missing.length > 0) {
        alert(
          `Please record or upload a response for all questions. ${missing.length} question(s) remaining.`
        );
        return;
      }

      try {
        submitLockRef.current = true;
        setSubmitting(true);

        const formData = new FormData();
        formData.append("assessment_id", String(assessmentId));
        formData.append("modality", modality);

        questions.forEach((q) => {
          const item = mediaResponses[q.id];
          if (item?.file) {
            formData.append(`file_${q.id}`, item.file);
          }
        });

        await submitMultimodalAssessment(formData);

        alert(
          `${formatModality(modality)} assessment submitted successfully! It is queued for evaluation.`
        );
        navigate("/student/dashboard");
      } catch (err) {
        console.error("Multimodal submission error:", err);
        alert(err.message || "Failed to submit assessment.");
      } finally {
        submitLockRef.current = false;
        setSubmitting(false);
      }
    }
  };

  return (
    <div className="student-test-page">
      <header className="test-header">
        <div className="test-logo">
          <h2>AssessAI</h2>
          <p>Learner Assessment</p>
        </div>

        <div className="test-title">
          <h3>{assessment.title}</h3>
          <p>{formatModality(modality)} Assessment</p>
        </div>

        <div className="timer-box">
          <span>Time Remaining</span>
          <strong>
            {remainingSeconds === null
              ? "--:--"
              : formatTime(remainingSeconds)}
          </strong>
        </div>
      </header>

      <main className="test-main">
        <div className="progress-section">
          <div className="progress-info">
            <span>
              Question {currentQuestion + 1} of {questions.length}
            </span>
            <span>{Math.round(progress)}%</span>
          </div>

          <div className="progress-bar">
            <div
              className="progress-fill"
              style={{ width: `${progress}%` }}
            />
          </div>
        </div>

        <section className="question-card">
          <div className="question-number">
            Question {currentQuestion + 1}
          </div>

          <h1 className="question-text">{question.question_text}</h1>

          {renderResponseArea()}
        </section>

        <div className="question-navigation">
          <button
            className="previous-button"
            onClick={handlePrevious}
            disabled={currentQuestion === 0 || submitting}
          >
            ← Previous
          </button>

          <div className="question-dots">
            {questions.map((q, index) => {
              const isAnswered =
                modality === "mcq"
                  ? Boolean(answers[q.id])
                  : modality === "omr"
                  ? Boolean(uploadedFile)
                  : Boolean(mediaResponses[q.id]?.file);

              return (
                <span
                  key={q.id}
                  className={
                    index === currentQuestion
                      ? "dot active"
                      : isAnswered
                      ? "dot answered"
                      : "dot"
                  }
                >
                  {index + 1}
                </span>
              );
            })}
          </div>

          {currentQuestion < questions.length - 1 ? (
            <button
              className="next-button"
              onClick={handleNext}
              disabled={submitting}
            >
              Next →
            </button>
          ) : (
            <button
              className="next-button"
              onClick={handleSubmit}
              disabled={submitting || remainingSeconds <= 0}
            >
              {submitting ? "Submitting..." : "Submit Assessment"}
            </button>
          )}
        </div>
      </main>
    </div>
  );
}

export default StudentTest;