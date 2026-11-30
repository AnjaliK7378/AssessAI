import os
import re
import subprocess
import tempfile
from difflib import SequenceMatcher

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


def evaluate_single_audio(audio_path: str, expected_answer: str, max_marks: float) -> dict:
    audio_array = _load_audio_16k(audio_path)

    # 1. Whisper ASR Transcription directly from 16kHz mono float32 audio array
    transcript = ""
    w_model = _get_whisper_model()
    if w_model is not None and audio_array.size > 0:
        asr_res = w_model.transcribe(audio_array, fp16=False)
        transcript = (asr_res.get("text") or "").strip()

    # 2. MFCC -> 1D-CNN Pronunciation + Fluency Score + MC Dropout Uncertainty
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
        # Safe fallback until Sanavi shares trained .pth weights
        pronunciation_score_10 = 7.5 if transcript else 0.0
        uncertainty = 0.5

    # 3. Confidence Router
    escalate = uncertainty > 1.5 or (4.0 <= pronunciation_score_10 <= 5.0)

    # 4. Semantic Answer Evaluation (70% semantic match + 30% pronunciation/fluency)
    sem_score = _semantic_similarity(transcript, expected_answer)
    pron_ratio = pronunciation_score_10 / 10.0

    if not transcript:
        earned_marks = 0.0
    else:
        combined_ratio = (0.7 * sem_score) + (0.3 * pron_ratio)
        earned_marks = round(min(max_marks, max(0.0, combined_ratio * max_marks)), 2)

    return {
        "transcript": transcript,
        "pronunciation_score_10": round(pronunciation_score_10, 2),
        "uncertainty": round(uncertainty, 4),
        "semantic_similarity": sem_score,
        "status": "Escalated" if escalate else "Accepted",
        "score": earned_marks,
    }


def evaluate_verbal_submission(
    audio_map: dict[str, str],
    questions: list,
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
            }
            continue

        res = evaluate_single_audio(
            audio_path=audio_path,
            expected_answer=q.correct_answer or "",
            max_marks=float(q.marks or 1.0),
        )
        total_score += res["score"]
        if res["status"] == "Escalated":
            any_escalated = True

        verbal_answers[qid] = res

    final_status = "submitted" if any_escalated else "evaluated"
    return round(total_score, 2), verbal_answers, final_status
