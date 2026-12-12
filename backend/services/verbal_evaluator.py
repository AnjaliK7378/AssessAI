import os
import re
import subprocess
import tempfile
from difflib import SequenceMatcher
from typing import Any, Callable, Dict, Optional

import librosa
import numpy as np
import torch
import torch.nn as nn

# Optional Whisper import (graceful fallback if not installed yet)
try:
    import whisper
except ImportError:
    whisper = None

# Optional imageio-ffmpeg fallback so browser .webm/.ogg works without manual PATH setup
try:
    import imageio_ffmpeg
except ImportError:
    imageio_ffmpeg = None


MAX_LEN = 150
N_MFCC = 40
MODEL_WEIGHTS_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "weights", "verbal_cnn.pth")
)

PRIMARY_CONFIDENCE_THRESHOLD = float(os.getenv("VERBAL_CONFIDENCE_THRESHOLD", "0.65"))
REVIEW_CONFIDENCE_FLOOR = float(os.getenv("VERBAL_REVIEW_FLOOR", "0.50"))


def _get_ffmpeg_exe() -> str:
    if imageio_ffmpeg is not None:
        try:
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    return "ffmpeg"


def _ensure_wav_16k_mono(audio_path: str) -> tuple[str, str | None]:
    """
    Converts non-WAV audio (like browser .webm) into a temporary 16kHz mono WAV
    so librosa/soundfile can load it reliably. Returns (path_to_load, temp_file_to_delete).
    """
    ext = os.path.splitext(audio_path)[1].lower()
    if ext == ".wav":
        return audio_path, None

    ffmpeg_exe = _get_ffmpeg_exe()
    tmp_wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp_wav_path = tmp_wav.name
    tmp_wav.close()

    cmd = [
        ffmpeg_exe,
        "-y",
        "-i",
        audio_path,
        "-ar",
        "16000",
        "-ac",
        "1",
        tmp_wav_path,
    ]
    result = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0 or not os.path.exists(tmp_wav_path):
        if os.path.exists(tmp_wav_path):
            os.remove(tmp_wav_path)
        raise RuntimeError(f"Audio conversion to WAV failed: {result.stderr}")

    return tmp_wav_path, tmp_wav_path


def _load_audio_16k(audio_path: str) -> np.ndarray:
    load_path, temp_wav = _ensure_wav_16k_mono(audio_path)
    try:
        audio_array, _ = librosa.load(load_path, sr=16000, mono=True)
    finally:
        if temp_wav and os.path.exists(temp_wav):
            os.remove(temp_wav)
    return audio_array.astype(np.float32)


def _mfcc_tensor_from_audio(audio_array: np.ndarray) -> torch.Tensor:
    if audio_array.size == 0:
        mfcc = np.zeros((N_MFCC, MAX_LEN), dtype=np.float32)
    else:
        mfcc = librosa.feature.mfcc(y=audio_array, sr=16000, n_mfcc=N_MFCC)
        if mfcc.shape[1] < MAX_LEN:
            pad_width = MAX_LEN - mfcc.shape[1]
            mfcc = np.pad(mfcc, ((0, 0), (0, pad_width)), mode="constant")
        else:
            mfcc = mfcc[:, :MAX_LEN]
    return torch.tensor(mfcc, dtype=torch.float32).unsqueeze(0).unsqueeze(0)


class PronunciationCNN(nn.Module):
    def __init__(self):
        super().__init__()
        self.conv_block = nn.Sequential(
            nn.Conv2d(1, 32, kernel_size=(3, 3), padding=1),
            nn.BatchNorm2d(32),
            nn.ReLU(),
            nn.MaxPool2d(kernel_size=(2, 2)),
            nn.Conv2d(32, 64, kernel_size=(3, 3), padding=1),
            nn.BatchNorm2d(64),
            nn.ReLU(),
            nn.MaxPool2d(kernel_size=(2, 2)),
        )
        self.fc_block = nn.Sequential(
            nn.Flatten(),
            nn.Linear(64 * 10 * 37, 128),
            nn.ReLU(),
            nn.Dropout(0.3),
            nn.Linear(128, 1),
        )

    def forward(self, x):
        x = self.conv_block(x)
        x = self.fc_block(x)
        return x.squeeze(-1)


_cnn_model = None
_cnn_has_weights = False
_whisper_model = None


def _get_cnn_model():
    global _cnn_model, _cnn_has_weights
    if _cnn_model is None:
        model = PronunciationCNN()
        if os.path.exists(MODEL_WEIGHTS_PATH):
            state = torch.load(MODEL_WEIGHTS_PATH, map_location="cpu")
            model.load_state_dict(state)
            _cnn_has_weights = True
        _cnn_model = model
    return _cnn_model, _cnn_has_weights


def _get_whisper_model():
    global _whisper_model
    if _whisper_model is None and whisper is not None:
        ffmpeg_exe = _get_ffmpeg_exe()
        if ffmpeg_exe and os.path.isabs(ffmpeg_exe):
            ffmpeg_dir = os.path.dirname(ffmpeg_exe)
            current_path = os.environ.get("PATH", "")
            if ffmpeg_dir not in current_path.split(os.pathsep):
                os.environ["PATH"] = ffmpeg_dir + os.pathsep + current_path
        _whisper_model = whisper.load_model("base")
    return _whisper_model


def _normalize_text(text: str) -> str:
    return re.sub(r"[^a-z0-9\s]", "", (text or "").lower()).strip()


def _semantic_similarity(transcript: str, expected: str) -> float:
    t_norm = _normalize_text(transcript)
    e_norm = _normalize_text(expected)
    if not t_norm or not e_norm:
        return 0.0

    seq_ratio = SequenceMatcher(None, t_norm, e_norm).ratio()
    t_words = set(t_norm.split())
    e_words = set(e_norm.split())
    token_overlap = len(t_words & e_words) / max(len(e_words), 1)
    return round(0.6 * token_overlap + 0.4 * seq_ratio, 4)


def _compute_primary_confidence(
    transcript: str,
    pronunciation_score_10: float,
    uncertainty: float,
    sem_score: float,
) -> float:
    """
    Derives a normalized [0.0, 1.0] primary confidence score from MC Dropout
    uncertainty, pronunciation clarity, and transcript presence.
    """
    if not transcript.strip():
        return 0.05

    # Higher MC Dropout std -> lower confidence (uncertainty ~ 0 => ~1.0, uncertainty ~ 2.0 => ~0.2)
    uncertainty_factor = max(0.0, min(1.0, 1.0 - (uncertainty / 2.5)))
    pron_factor = max(0.0, min(1.0, pronunciation_score_10 / 10.0))
    clarity_factor = 0.65 * uncertainty_factor + 0.35 * pron_factor

    # Slight boost when semantic signal is clear, gentle penalty if borderline pronunciation
    borderline_penalty = 0.15 if 4.0 <= pronunciation_score_10 <= 5.0 else 0.0
    conf = (0.85 * clarity_factor) + (0.15 * sem_score) - borderline_penalty
    return round(max(0.0, min(1.0, conf)), 4)


def _heuristic_fallback_result(
    *,
    reference_answer: str,
    transcript: str,
    max_marks: float,
) -> Dict[str, Any]:
    ref_tokens = {
        w.lower().strip(".,!?")
        for w in (reference_answer or "").split()
        if len(w.strip(".,!?")) > 3
    }
    hyp_tokens = {
        w.lower().strip(".,!?")
        for w in (transcript or "").split()
        if len(w.strip(".,!?")) > 3
    }

    if ref_tokens and hyp_tokens:
        overlap = len(ref_tokens & hyp_tokens) / len(ref_tokens)
        vlm_score = round(
            min(float(max_marks), max(0.0, overlap * 1.15 * float(max_marks))), 2
        )
        vlm_conf = round(min(0.82, 0.55 + 0.35 * overlap), 4)
        reason = f"Fallback keyword semantic overlap={round(overlap, 2)}."
    elif (transcript or "").strip():
        vlm_score = round(0.4 * float(max_marks), 2)
        vlm_conf = 0.55
        reason = "Fallback partial credit for non-empty transcript."
    else:
        vlm_score = 0.0
        vlm_conf = 0.15
        reason = "Fallback could not detect usable speech transcript."

    return {
        "score": vlm_score,
        "confidence": vlm_conf,
        "source": "vlm_fallback_stub",
        "reason": reason,
    }


def _safe_float(value: Any, default: float) -> float:
    if value is None:
        return default
    try:
        parsed = float(value)
        if np.isnan(parsed) or np.isinf(parsed):
            return default
        return parsed
    except (TypeError, ValueError):
        return default


def _evaluate_with_vlm_fallback(
    *,
    question_text: str,
    reference_answer: str,
    transcript: str,
    audio_array: np.ndarray,
    max_marks: float,
    vlm_client: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Evaluates low-confidence cases via VLM/fallback hook.
    If a custom `vlm_client` callable is supplied, it should return a dict with:
    {"score": float, "confidence": float (0..1), "reason": str}.
    Safely falls back to heuristic scoring if the client returns None, non-dict,
    or raises an exception.
    """
    max_marks_f = float(max_marks)

    if callable(vlm_client):
        vlm_err: Optional[str] = None
        vlm_out: Any = None
        try:
            vlm_out = vlm_client(
                question_text=question_text,
                reference_answer=reference_answer,
                transcript=transcript,
                audio_array=audio_array,
                max_marks=max_marks_f,
            )
        except Exception as exc:
            vlm_err = str(exc)

        if isinstance(vlm_out, dict):
            raw_score = _safe_float(vlm_out.get("score", 0.0), 0.0)
            raw_conf = _safe_float(vlm_out.get("confidence", 0.72), 0.72)

            vlm_score = max(0.0, min(max_marks_f, raw_score))
            vlm_conf = max(0.0, min(1.0, raw_conf))
            reason = vlm_out.get("reason")
            if not reason:
                reason = "Evaluated via VLM fallback."

            return {
                "score": round(vlm_score, 2),
                "confidence": round(vlm_conf, 4),
                "source": "vlm_fallback",
                "reason": str(reason),
            }

        heuristic = _heuristic_fallback_result(
            reference_answer=reference_answer,
            transcript=transcript,
            max_marks=max_marks_f,
        )
        detail = f" ({vlm_err})" if vlm_err else ""
        heuristic["reason"] = (
            f"VLM client returned invalid response{detail}; {heuristic['reason']}"
        )
        return heuristic

    return _heuristic_fallback_result(
        reference_answer=reference_answer,
        transcript=transcript,
        max_marks=max_marks_f,
    )


def evaluate_single_audio(
    audio_path: str,
    expected_answer: str,
    max_marks: float,
    question_text: str = "",
    vlm_client: Optional[Callable[..., Dict[str, Any]]] = None,
) -> dict:
    audio_array = _load_audio_16k(audio_path)

    # 1. Whisper ASR Transcription directly from 16kHz mono float32 audio array
    transcript = ""
    w_model = _get_whisper_model()
    if w_model is not None and audio_array.size > 0:
        asr_res = w_model.transcribe(audio_array, fp16=False)
        transcript = (asr_res.get("text") or "").strip()

    # 2. MFCC -> CNN Pronunciation + Fluency Score + MC Dropout Uncertainty
    feature_tensor = _mfcc_tensor_from_audio(audio_array)
    cnn_model, has_weights = _get_cnn_model()

    if has_weights:
        cnn_model.train()  # Enable dropout for Monte Carlo uncertainty
        preds = []
        with torch.no_grad():
            for _ in range(5):
                preds.append(cnn_model(feature_tensor))
        stacked = torch.stack(preds)
        raw_cnn = float(torch.mean(stacked).item())
        uncertainty = float(torch.std(stacked).item())
        pronunciation_score_10 = max(0.0, min(10.0, raw_cnn))
    else:
        # Safe fallback until trained .pth weights are present
        pronunciation_score_10 = 7.5 if transcript else 0.0
        uncertainty = 0.5

    # 3. Primary Semantic Evaluation & Confidence Score
    sem_score = _semantic_similarity(transcript, expected_answer)
    pron_ratio = pronunciation_score_10 / 10.0

    if not transcript:
        primary_marks = 0.0
    else:
        combined_ratio = (0.7 * sem_score) + (0.3 * pron_ratio)
        primary_marks = round(min(max_marks, max(0.0, combined_ratio * max_marks)), 2)

    primary_conf = _compute_primary_confidence(
        transcript=transcript,
        pronunciation_score_10=pronunciation_score_10,
        uncertainty=uncertainty,
        sem_score=sem_score,
    )

    # 4. Confidence Router -> Semantic/VLM Fallback -> max(primary_conf, vlm_conf)
    low_lexical_match = bool(transcript.strip()) and (sem_score < 0.45)
    should_escalate = (
        primary_conf < PRIMARY_CONFIDENCE_THRESHOLD
        or uncertainty > 1.5
        or (4.0 <= pronunciation_score_10 <= 5.0)
        or low_lexical_match
    )

    active_vlm_client = vlm_client
    if active_vlm_client is None:
        try:
            from .semantic_judge import evaluate_semantic_meaning

            active_vlm_client = lambda **kwargs: evaluate_semantic_meaning(
                question_text=kwargs.get("question_text", ""),
                reference_answer=kwargs.get("reference_answer", ""),
                transcript=kwargs.get("transcript", ""),
                max_marks=kwargs.get("max_marks", 1.0),
            )
        except Exception:
            try:
                from services.semantic_judge import evaluate_semantic_meaning

                active_vlm_client = lambda **kwargs: evaluate_semantic_meaning(
                    question_text=kwargs.get("question_text", ""),
                    reference_answer=kwargs.get("reference_answer", ""),
                    transcript=kwargs.get("transcript", ""),
                    max_marks=kwargs.get("max_marks", 1.0),
                )
            except Exception:
                active_vlm_client = None

    vlm_conf = None
    fallback_triggered = False
    selected_evaluator = "primary"
    final_marks = primary_marks
    final_conf = primary_conf
    vlm_reason = None

    if should_escalate:
        fallback_triggered = True
        vlm_res = _evaluate_with_vlm_fallback(
            question_text=question_text,
            reference_answer=expected_answer,
            transcript=transcript,
            audio_array=audio_array,
            max_marks=max_marks,
            vlm_client=active_vlm_client,
        )
        vlm_conf = _safe_float(vlm_res.get("confidence"), 0.0)
        vlm_score = _safe_float(vlm_res.get("score"), 0.0)
        vlm_reason = str(vlm_res.get("reason") or "")

        if vlm_conf > primary_conf:
            final_marks = vlm_score
            final_conf = vlm_conf
            selected_evaluator = str(vlm_res.get("source") or "vlm_fallback")
        else:
            final_marks = primary_marks
            final_conf = primary_conf
            selected_evaluator = "primary"

    needs_review = final_conf < REVIEW_CONFIDENCE_FLOOR
    status = "Escalated" if (should_escalate and needs_review) else "Accepted"

    return {
        "transcript": transcript,
        "pronunciation_score_10": round(pronunciation_score_10, 2),
        "uncertainty": round(uncertainty, 4),
        "semantic_similarity": sem_score,
        "primary_confidence": primary_conf,
        "vlm_confidence": vlm_conf,
        "final_confidence": round(final_conf, 4),
        "selected_evaluator": selected_evaluator,
        "fallback_triggered": fallback_triggered,
        "needs_review": needs_review,
        "vlm_reason": vlm_reason,
        "status": status,
        "score": final_marks,
    }


def evaluate_verbal_submission(
    audio_map: dict[str, str],
    questions: list,
    vlm_client: Optional[Callable[..., Dict[str, Any]]] = None,
) -> tuple[float, dict, str]:
    """
    audio_map: {str(question.id): saved_audio_path} or {"_default": saved_audio_path}
    Returns: (total_score, verbal_answers_dict, submission_status)
    """
    total_score = 0.0
    verbal_answers = {}
    any_escalated = False

    for q in questions:
        qid = str(q.id)
        audio_path = audio_map.get(qid) or audio_map.get("_default")

        if not audio_path or not os.path.exists(audio_path):
            verbal_answers[qid] = {
                "transcript": "",
                "score": 0.0,
                "status": "Missing Audio",
                "needs_review": False,
            }
            continue

        res = evaluate_single_audio(
            audio_path=audio_path,
            expected_answer=q.correct_answer or "",
            max_marks=float(q.marks or 1.0),
            question_text=getattr(q, "question_text", "") or "",
            vlm_client=vlm_client,
        )
        total_score += res["score"]
        if res["status"] == "Escalated" or res.get("needs_review"):
            any_escalated = True

        verbal_answers[qid] = res

    final_status = "submitted" if any_escalated else "evaluated"
    return round(total_score, 2), verbal_answers, final_status