from __future__ import annotations
import json
import logging
from typing import Any

import anthropic

from .models import CertificateData, CalibrationPoint, ReferencePoint
from .utils import retry_with_backoff

logger = logging.getLogger("ktl_extractor")

# Scalar fields eligible for per-field confidence scoring
SCALAR_FIELDS = [
    "certificate_number", "client", "equipment_name", "manufacturer_model",
    "serial_number", "management_number", "calibration_date", "issue_date",
    "calibration_location", "env_temperature", "env_humidity",
    "reference_equipment", "calibration_cycle_months",
]

SYSTEM_PROMPT = """\
You are a data extraction assistant specializing in Korean laboratory calibration certificates \
(교정성적서) issued by institutions such as KTL (Korea Testing Laboratory / 한국산업기술시험원).

You will receive one or two page images of a calibration certificate. Extract all structured \
data and return ONLY a valid JSON object matching the exact schema below.
Do NOT include any explanation, markdown fences, or extra text — only the raw JSON.

Rules:
- Dates: convert Korean dates (e.g. "2025년 12월 30일") to ISO format "YYYY-MM-DD".
- Numbers: return as JSON numbers (not strings). Blank or illegible cells → null.
- Page 2 contains TWO distinct tables — keep them separate:
  * "교정 결과" table has 5 columns: 설정값, 기준값, 지시값, 보정값, 측정불확도
    → goes into "calibration_points"
  * "참고 결과" table has 4 columns: 설정값, 기준값, 안정도, 균일도
    → goes into "reference_points"
- If page 2 is absent, leave calibration_points and reference_points as empty arrays.
- For EVERY field and every table row, assign a confidence score (0.0–1.0):
  * 1.0  = perfectly legible, unambiguous
  * 0.8–0.99 = legible with minor uncertainty (smudge, watermark partially covering)
  * 0.5–0.79 = partially obscured or ambiguous
  * 0.0–0.49 = mostly illegible or highly uncertain

JSON schema (return exactly this structure):
{
  "certificate_number": "<string or null>",
  "client": "<string or null>",
  "equipment_name": "<string or null>",
  "manufacturer_model": "<string or null>",
  "serial_number": "<string or null>",
  "management_number": "<string or null>",
  "calibration_date": "<YYYY-MM-DD or null>",
  "issue_date": "<YYYY-MM-DD or null>",
  "calibration_location": "<string or null>",
  "env_temperature": "<string or null>",
  "env_humidity": "<string or null>",
  "reference_equipment": "<string or null>",
  "calibration_cycle_months": <integer or null>,
  "calibration_points": [
    {
      "set_value": <number or null>,
      "reference_value": <number or null>,
      "indicated_value": <number or null>,
      "correction": <number or null>,
      "uncertainty": <number or null>,
      "confidence": <0.0–1.0>
    }
  ],
  "reference_points": [
    {
      "set_value": <number or null>,
      "reference_value": <number or null>,
      "stability": <number or null>,
      "uniformity": <number or null>,
      "confidence": <0.0–1.0>
    }
  ],
  "confidence_scores": {
    "certificate_number": <0.0–1.0>,
    "client": <0.0–1.0>,
    "equipment_name": <0.0–1.0>,
    "manufacturer_model": <0.0–1.0>,
    "serial_number": <0.0–1.0>,
    "management_number": <0.0–1.0>,
    "calibration_date": <0.0–1.0>,
    "issue_date": <0.0–1.0>,
    "calibration_location": <0.0–1.0>,
    "env_temperature": <0.0–1.0>,
    "env_humidity": <0.0–1.0>,
    "reference_equipment": <0.0–1.0>,
    "calibration_cycle_months": <0.0–1.0>
  },
  "extraction_notes": "<string or null>"
}
"""


def _build_user_content(page_images: list[str]) -> list[dict]:
    content: list[dict] = []
    for i, b64 in enumerate(page_images[:2]):
        content.append({"type": "text", "text": f"Page {i + 1} of the calibration certificate:"})
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": b64},
        })
    content.append({"type": "text", "text": "Extract all data and return the JSON."})
    return content


def apply_confidence_threshold(cert: CertificateData, threshold: float) -> CertificateData:
    """Replace values whose confidence score is below threshold with '???'."""
    uncertain: list[str] = []

    # Scalar fields
    for field in SCALAR_FIELDS:
        score = cert.confidence_scores.get(field, 1.0)
        if score < threshold:
            setattr(cert, field, "???")
            uncertain.append(f"{field} (신뢰도: {score:.2f})")

    # Table rows — replace entire row if row confidence is below threshold
    for i, pt in enumerate(cert.calibration_points):
        row_conf = pt.confidence if pt.confidence is not None else 1.0
        if row_conf < threshold:
            label = f"교정 포인트 {i + 1}행"
            if pt.set_value is not None:
                label += f" (설정값: {pt.set_value})"
            uncertain.append(f"{label} (신뢰도: {row_conf:.2f})")
            cert.calibration_points[i] = CalibrationPoint(
                set_value="???", reference_value="???",
                indicated_value="???", correction="???", uncertainty="???",
                confidence=row_conf,
            )

    for i, pt in enumerate(cert.reference_points):
        row_conf = pt.confidence if pt.confidence is not None else 1.0
        if row_conf < threshold:
            label = f"참고 결과 {i + 1}행"
            if pt.set_value is not None:
                label += f" (설정값: {pt.set_value})"
            uncertain.append(f"{label} (신뢰도: {row_conf:.2f})")
            cert.reference_points[i] = ReferencePoint(
                set_value="???", reference_value="???",
                stability="???", uniformity="???",
                confidence=row_conf,
            )

    cert.uncertain_fields = uncertain
    return cert


def extract(
    client: anthropic.Anthropic,
    page_images: list[str],
    model: str = "claude-sonnet-4-6",
    confidence_threshold: float = 0.85,
) -> CertificateData:
    """Call Claude vision API, parse the response, and apply confidence filtering."""

    def _call():
        return client.messages.create(
            model=model,
            max_tokens=2048,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": _build_user_content(page_images)}],
        )

    response = retry_with_backoff(_call)
    raw = response.content[0].text.strip()

    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
        raw = raw.rsplit("```", 1)[0].strip()

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning("JSON parse failed: %s | raw response: %.200s", exc, raw)
        return CertificateData(
            source_file="",
            extraction_failed=True,
            extraction_notes=f"JSON parse error: {exc} | raw: {raw[:200]}",
        )

    try:
        cert = CertificateData(source_file="", **data)
    except Exception as exc:
        logger.warning("Pydantic validation failed: %s", exc)
        return CertificateData(
            source_file="",
            extraction_failed=True,
            extraction_notes=f"Validation error: {exc}",
        )

    return apply_confidence_threshold(cert, confidence_threshold)
