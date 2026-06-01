from __future__ import annotations
from typing import Optional, Union
from pydantic import BaseModel, Field

# Numeric fields may hold "???" when confidence is below threshold
MaybeNum = Optional[Union[float, str]]


class CalibrationPoint(BaseModel):
    set_value: MaybeNum = None
    reference_value: MaybeNum = None
    indicated_value: MaybeNum = None
    correction: MaybeNum = None
    uncertainty: MaybeNum = None
    confidence: Optional[float] = None  # 0.0–1.0, scored by Claude


class ReferencePoint(BaseModel):
    set_value: MaybeNum = None
    reference_value: MaybeNum = None
    stability: MaybeNum = None
    uniformity: MaybeNum = None
    confidence: Optional[float] = None  # 0.0–1.0, scored by Claude


class CertificateData(BaseModel):
    source_file: str
    certificate_number: Optional[str] = None
    client: Optional[str] = None
    equipment_name: Optional[str] = None
    manufacturer_model: Optional[str] = None
    serial_number: Optional[str] = None
    management_number: Optional[str] = None
    calibration_date: Optional[str] = None
    issue_date: Optional[str] = None
    calibration_location: Optional[str] = None
    env_temperature: Optional[str] = None
    env_humidity: Optional[str] = None
    reference_equipment: Optional[str] = None
    calibration_cycle_months: Optional[Union[int, str]] = None
    calibration_points: list[CalibrationPoint] = Field(default_factory=list)
    reference_points: list[ReferencePoint] = Field(default_factory=list)
    # Per-field confidence scores returned by Claude (0.0–1.0)
    confidence_scores: dict[str, float] = Field(default_factory=dict)
    extraction_notes: Optional[str] = None
    extraction_failed: bool = False
    # Fields that were replaced with "???" after threshold filtering
    uncertain_fields: list[str] = Field(default_factory=list)
