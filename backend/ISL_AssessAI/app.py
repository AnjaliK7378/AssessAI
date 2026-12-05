"""ISL assessment app (Streamlit).

Flow: upload or pick a signer video -> mark or auto-detect sign timings ->
analyse each sign -> teacher reviews the predictions -> save JSON/CSV report.

Run:  streamlit run app.py
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from src.isl_common import (
    MODEL_PATH, NoHandsDetected, SAMPLE_DIR, REPORTS_DIR, VIDEO_EXTENSIONS,
    clip_features, detect_hand_presence, load_classes, predict_clip, suggest_segments,
    video_duration,
)
from src.pipeline import cross_check, extract_signs
from src.report import build_report, save_report
import json
from datetime import datetime

st.set_page_config(page_title="ISL Sign Assessment", layout="wide")

PRESET_SENTENCES = {
    "Sentence 1: HELLO → FRIEND": ["hello", "friend"],
    "Sentence 2: YOU → GO → SCHOOL → TODAY": ["you", "go", "school", "today"],
    "Sentence 3: THANK YOU → TEACHER": ["thank you", "teacher"],
}
STATUS_LABELS = {
    "match": "Match",
    "mismatch": "Mismatch",
    "low_confidence": "Low confidence – review",
    "no_hands": "No hands detected",
    "error": "Error",
}


@st.cache_resource(show_spinner="Loading model…")
def load_model():
    import tensorflow as tf

    return tf.keras.models.load_model(MODEL_PATH)


def save_upload(uploaded) -> Path:
    suffix = Path(uploaded.name).suffix.lower()
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(uploaded.getbuffer())
        return Path(tmp.name)


def bump(name: str):
    st.session_state[name] = st.session_state.get(name, 0) + 1


def main():
    classes = load_classes()

    st.title("ISL Sign Assessment")
    st.caption("Word-level Indian Sign Language recognition with teacher verification.")

    if not MODEL_PATH.exists():
        st.error(
            f"Model not found at `{MODEL_PATH}`. Train it first: `python train.py --dataset data/isl`, "
            "then refresh this page."
        )
        st.stop()
    try:
        import mediapipe  # noqa: F401
        from src.isl_common import _mediapipe_hands
        _mediapipe_hands()
    except RuntimeError as exc:
        st.error(f"Hand tracking is not available: {exc}")
        st.stop()
    model = load_model()

    # ------------------------------------------------------------ sidebar
    with st.sidebar:
        st.header("Student and session")
        student_name = st.text_input("Student name")
        student_id = st.text_input("Student ID")
        teacher_name = st.text_input("Teacher name")
        threshold = st.slider("Low-confidence threshold", 0.0, 1.0, 0.50, 0.05,
                              help="Predictions below this are flagged for teacher review.")

    # ------------------------------------------------------------ step 1: video
    st.header("1. Signer video")
    source = st.radio("Video source", ["Upload a video", "Use a sample video"], horizontal=True)
    video_path: Path | None = None
    video_label = ""
    if source == "Upload a video":
        uploaded = st.file_uploader("MP4, MOV, AVI", type=[e.lstrip(".") for e in VIDEO_EXTENSIONS])
        if uploaded is not None:
            key = f"upload::{uploaded.name}::{uploaded.size}"
            if st.session_state.get("upload_key") != key:
                st.session_state["upload_key"] = key
                st.session_state["upload_path"] = str(save_upload(uploaded))
                st.session_state.pop("results", None)
                bump("seg_version")
            video_path = Path(st.session_state["upload_path"])
            video_label = uploaded.name
    else:
        samples = sorted(p for p in SAMPLE_DIR.glob("*") if p.suffix.lower() in VIDEO_EXTENSIONS)
        if samples:
            choice = st.selectbox("Sample", samples, format_func=lambda p: p.name)
            video_path, video_label = choice, choice.name
        else:
            st.info("No sample videos found in the sample_videos folder.")

    if video_path is None:
        st.info("Upload a video or choose a sample to continue.")
        st.stop()

    try:
        duration = video_duration(video_path)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()
    st.video(str(video_path))
    st.caption(f"{video_label} · duration {duration:.1f} s")

    # ------------------------------------------------------------ step 2: sentence & timings
    st.header("2. Sentence and sign timings")
    sentence_mode = st.radio("Sentence", ["Preset", "Custom"], horizontal=True)
    if sentence_mode == "Preset":
        sentence_label = st.selectbox("Choose a sentence", list(PRESET_SENTENCES))
        expected = PRESET_SENTENCES[sentence_label]
    else:
        sentence_label = "Custom sentence"
        raw = st.text_input("Expected signs, in order, separated by commas (must be trained words)",
                            placeholder="hello, friend")
        expected = [w.strip().lower() for w in raw.split(",") if w.strip()]
        unknown = [w for w in expected if w not in classes]
        if unknown:
            st.error(f"Not in the 30-word vocabulary: {', '.join(unknown)}")
            st.stop()
        if not expected:
            st.info("Enter the expected signs to continue.")
            st.stop()

    seg_key = f"seg_{st.session_state.get('seg_version', 0)}"
    if st.session_state.get("seg_sentence") != (sentence_label, tuple(expected), str(video_path)):
        st.session_state["seg_sentence"] = (sentence_label, tuple(expected), str(video_path))
        bump("seg_version")
        seg_key = f"seg_{st.session_state['seg_version']}"
        st.session_state["segments"] = pd.DataFrame({
            "Sign": expected,
            "Start (s)": [0.0] * len(expected),
            "End (s)": [min(duration, 1.0)] * len(expected),
        })
        st.session_state.pop("results", None)

    col_a, col_b = st.columns([1, 3])
    if col_a.button("Auto-detect sign timings", help="Uses hand visibility to suggest start and end times."):
        try:
            with st.spinner("Scanning video for hands…"):
                times, present, dur = detect_hand_presence(video_path)
                segments = suggest_segments(times, present, dur)
        except Exception as exc:
            st.error(f"Auto-detect failed: {exc}. Enter the times manually.")
            segments = []
        if segments and len(segments) != len(expected):
            col_b.warning(
                f"Found {len(segments)} hand-visible segments but the sentence has {len(expected)} signs. "
                "Check the times below and adjust them by hand."
            )
        if segments:
            rows = []
            for i, word in enumerate(expected):
                s, e = segments[i] if i < len(segments) else (0.0, min(duration, 1.0))
                rows.append({"Sign": word, "Start (s)": float(s), "End (s)": float(e)})
            st.session_state["segments"] = pd.DataFrame(rows)
            bump("seg_version")
            seg_key = f"seg_{st.session_state['seg_version']}"
            st.session_state.pop("results", None)

    timings = st.data_editor(
        st.session_state["segments"], key=seg_key, hide_index=True, use_container_width=True,
        disabled=["Sign"], num_rows="fixed",
        column_config={
            "Start (s)": st.column_config.NumberColumn(min_value=0.0, max_value=float(duration), step=0.1, format="%.2f"),
            "End (s)": st.column_config.NumberColumn(min_value=0.0, max_value=float(duration), step=0.1, format="%.2f"),
        },
    )
    bad = timings[(timings["End (s)"] <= timings["Start (s)"])]
    if not bad.empty:
        st.error("End time must be after start time for: " + ", ".join(bad["Sign"]))

    # ------------------------------------------------------------ step 3: analyse
    # ------------------------------------------------------------ automatic extraction + cross-check
    st.header("3. Automatic extraction and cross-check")
    st.caption("Finds every sign in the video, writes the detected words as JSON, and checks them against the expected answer.")
    if st.button("Extract signs and cross-check"):
        bar = st.progress(0.0, text="Detecting signs…")

        def _progress(done, total):
            bar.progress(done / total if total else 1.0, text=f"Classifying sign {done}/{total}")

        try:
            extraction = extract_signs(video_path, model, classes, threshold=threshold, progress=_progress)
            check = cross_check(expected, extraction)
            output = {
                "student_name": student_name.strip(),
                "student_id": student_id.strip(),
                "sentence": sentence_label,
                "video": video_label,
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "extraction": extraction,
                "cross_check": check,
            }
            REPORTS_DIR.mkdir(parents=True, exist_ok=True)
            out_path = REPORTS_DIR / f"auto_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            out_path.write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
            st.session_state["auto"] = {"video": str(video_path), "expected": expected,
                                        "output": output, "path": out_path}
        except Exception as exc:
            st.error(f"Extraction failed: {exc}")
        bar.empty()

    auto = st.session_state.get("auto")
    if auto and auto["video"] == str(video_path) and auto["expected"] == expected:
        check = auto["output"]["cross_check"]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Score", f"{check['correct']}/{check['total_expected']}", f"{check['score_percent']}%")
        c2.metric("Missing", check["missing"])
        c3.metric("Wrong / unsure", check["wrong"])
        c4.metric("Extra", check["extra"])
        label = {"correct": "Correct", "wrong": "Wrong / unsure", "missing": "Missing", "extra": "Extra"}
        st.dataframe(pd.DataFrame([{
            "Expected": op["expected"] or "—",
            "Detected": op["detected"] or ("unsure" if op["type"] == "wrong" else "—"),
            "Result": label[op["type"]],
        } for op in check["alignment"]]), hide_index=True, use_container_width=True)
        st.json(auto["output"])
        st.download_button("Download detected-sign JSON", json.dumps(auto["output"], indent=2, ensure_ascii=False),
                           auto["path"].name, "application/json")
        st.caption(f"Saved to `{auto['path'].name}` in the reports folder.")

    st.header("3. Recognition")
    if st.button("Analyse signs", type="primary", disabled=not bad.empty):
        results = []
        progress = st.progress(0.0, text="Analysing…")
        for i, row in timings.reset_index(drop=True).iterrows():
            sign, s, e = row["Sign"], float(row["Start (s)"]), float(row["End (s)"])
            entry = {"sign": sign, "start": s, "end": e, "predicted": "", "confidence": 0.0,
                     "top3": [], "status": "", "teacher_verdict": "Incorrect"}
            try:
                feats = clip_features(video_path, s, e)
                pred, conf, top = predict_clip(model, feats, classes, top_k=3)
                entry.update(predicted=pred, confidence=round(conf, 4), top3=top)
                if conf < threshold:
                    entry["status"] = "low_confidence"
                else:
                    entry["status"] = "match" if pred == sign else "mismatch"
                entry["teacher_verdict"] = "Correct" if pred == sign else "Incorrect"
            except NoHandsDetected:
                entry["status"] = "no_hands"
                entry["teacher_verdict"] = "Incorrect"
            except Exception as exc:  # keep going so one bad segment does not stop the session
                entry["status"] = "error"
                entry["error"] = str(exc)
            results.append(entry)
            progress.progress((i + 1) / len(timings), text=f"Analysed {i + 1}/{len(timings)}")
        progress.empty()
        st.session_state["results"] = results
        st.session_state["sentence_label"] = sentence_label
        bump("res_version")

    results = st.session_state.get("results")
    if not results:
        st.info("Set the timings and press **Analyse signs**.")
        st.stop()

    table = pd.DataFrame([{
        "Sign": r["sign"],
        "Predicted": r["predicted"] or "—",
        "Confidence": f"{r['confidence'] * 100:.1f}%" if r["predicted"] else "—",
        "Top-3 alternatives": ", ".join(f"{w} ({p * 100:.0f}%)" for w, p in r["top3"]) or "—",
        "Model status": STATUS_LABELS.get(r["status"], r["status"]),
        "Teacher verdict": r["teacher_verdict"],
    } for r in results])

    # ------------------------------------------------------------ step 4: teacher review
    st.header("4. Teacher review")
    st.caption("The model is about 55% accurate on its test set. Check each prediction and set the verdict.")
    res_key = f"res_{st.session_state.get('res_version', 0)}"
    reviewed = st.data_editor(
        table, key=res_key, hide_index=True, use_container_width=True,
        disabled=[c for c in table.columns if c != "Teacher verdict"],
        column_config={"Teacher verdict": st.column_config.SelectboxColumn(options=["Correct", "Incorrect"])},
    )
    correct = int((reviewed["Teacher verdict"] == "Correct").sum())
    st.metric("Score", f"{correct}/{len(reviewed)}", f"{100 * correct / len(reviewed):.0f}%")
    comments = st.text_area("Teacher comments", placeholder="Optional")

    # ------------------------------------------------------------ step 5: save
    st.header("5. Approve and save")
    if st.button("Approve and save report"):
        if not student_name.strip():
            st.error("Enter the student name in the sidebar first.")
            st.stop()
        rows = []
        for r, verdict in zip(results, reviewed["Teacher verdict"]):
            rows.append({**{k: r[k] for k in ("sign", "start", "end", "predicted", "confidence", "top3", "status")},
                         "teacher_verdict": verdict})
        report = build_report(
            student_name=student_name.strip(), student_id=student_id.strip(),
            teacher_name=teacher_name.strip(), sentence_label=st.session_state.get("sentence_label", sentence_label),
            video_name=video_label, rows=rows, comments=comments.strip(),
        )
        json_path, csv_path = save_report(report, REPORTS_DIR)
        st.success(f"Report saved: `{json_path.name}` and `{csv_path.name}` in the reports folder.")
        st.session_state["last_report"] = (json_path, csv_path)

    if st.session_state.get("last_report"):
        json_path, csv_path = st.session_state["last_report"]
        if json_path.exists() and csv_path.exists():
            c1, c2 = st.columns(2)
            c1.download_button("Download JSON", json_path.read_bytes(), json_path.name, "application/json")
            c2.download_button("Download CSV", csv_path.read_bytes(), csv_path.name, "text/csv")


if __name__ == "__main__":
    main()
