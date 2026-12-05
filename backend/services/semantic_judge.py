import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

try:
    from google import genai as _genai_client
except Exception:
    _genai_client = None


DEFAULT_GEMINI_MODEL = os.getenv("GEMINI_SEMANTIC_MODEL", "gemini-2.5-flash")


def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    if not raw_text:
        return None

    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except Exception:
                return None
    return None


def _call_gemini_text(prompt: str, api_key: str, model_name: str) -> Optional[str]:
    if _genai_client is not None:
        try:
            client = _genai_client.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
            )
            text = getattr(resp, "text", None)
            if text and text.strip():
                return text.strip()
        except Exception:
            pass

    url = (
        f"[https://generativelanguage.googleapis.com/v1beta/models/](https://generativelanguage.googleapis.com/v1beta/models/)"
        f"{model_name}:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        url=url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        candidates = body.get("candidates") or []
        if not candidates:
            return None
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        texts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")]
        joined = "\n".join(texts).strip()
        return joined or None
    except (urllib.error.URLError, TimeoutError, Exception):
        return None


def evaluate_semantic_meaning(
    *,
    question_text: str,
    reference_answer: str,
    transcript: str,
    max_marks: float = 1.0,
) -> Optional[Dict[str, Any]]:
    """
    Evaluates conceptual/meaning equivalence even when the student uses
    different phrasing or synonyms than the reference answer.
    Returns {"score": float, "confidence": float, "reason": str} or None if unavailable.
    """
    clean_transcript = (transcript or "").strip()
    if not clean_transcript:
        return {
            "score": 0.0,
            "confidence": 0.15,
            "reason": "No speech transcript available for semantic evaluation.",
        }

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    prompt = (
        "You are an academic answer evaluator. Grade the student's spoken transcript "
        "against the reference answer based on conceptual meaning, NOT exact word matching. "
        "If the student expresses the same core meaning using different words or synonyms, "
        "award full or high marks accordingly.\n\n"
        f"Question: {question_text or 'N/A'}\n"
        f"Reference Answer: {reference_answer or 'N/A'}\n"
        f"Student Transcript: {clean_transcript}\n"
        f"Max Marks: {float(max_marks)}\n\n"
        "Respond ONLY with valid JSON in this exact format:\n"
        '{"score": <number between 0 and max_marks>, '
        '"confidence": <number between 0.0 and 1.0>, '
        '"reason": "<brief 1-sentence explanation>"}'
    )

    raw_output = _call_gemini_text(prompt, api_key=api_key, model_name=DEFAULT_GEMINI_MODEL)
    parsed = _extract_json_object(raw_output or "")
    if not parsed:
        return None

    try:
        score = float(parsed.get("score", 0.0))
        confidence = float(parsed.get("confidence", 0.75))
    except (TypeError, ValueError):
        return None

    score = max(0.0, min(float(max_marks), round(score, 2)))
    confidence = max(0.0, min(1.0, round(confidence, 4)))
    reason = str(parsed.get("reason") or "Evaluated meaning via semantic judge.").strip()

    return {
        "score": score,
        "confidence": confidence,
        "source": "vlm_semantic_judge",
        "reason": reason,
    }