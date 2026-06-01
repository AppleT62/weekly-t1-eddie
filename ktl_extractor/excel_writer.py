from __future__ import annotations
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

from .models import CertificateData

_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill(fill_type="solid", fgColor="2E5FA3")
_UNCERTAIN_FILL = PatternFill(fill_type="solid", fgColor="FFE699")  # 노란색 — ??? 셀 강조
_UNCERTAIN_FONT = Font(bold=True, color="FF0000")

_SUMMARY_HEADERS = [
    ("source_file",              "파일명"),
    ("certificate_number",       "성적서 번호"),
    ("client",                   "의뢰자"),
    ("equipment_name",           "기기명"),
    ("manufacturer_model",       "제작회사 / 형식"),
    ("serial_number",            "기기번호"),
    ("management_number",        "관리번호"),
    ("calibration_date",         "교정 일자"),
    ("issue_date",               "발행일"),
    ("calibration_location",     "교정 장소"),
    ("env_temperature",          "교정 환경 온도"),
    ("env_humidity",             "교정 환경 습도"),
    ("reference_equipment",      "표준장비"),
    ("calibration_cycle_months", "교정 주기 (개월)"),
    ("extraction_notes",         "추출 비고"),
]

_POINTS_HEADERS = [
    "성적서 번호", "파일명", "포인트 번호",
    "설정값", "기준값", "지시값", "보정값", "측정불확도",
]

_REF_HEADERS = [
    "성적서 번호", "파일명", "포인트 번호",
    "설정값", "기준값", "안정도 (±)", "균일도 (±)",
]


def _style_header_row(ws, headers: list[str]) -> None:
    for col, label in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col, value=label)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")


def _write_cell(ws, row: int, col: int, value) -> None:
    """Write a value and highlight '???' cells in yellow/red."""
    cell = ws.cell(row=row, column=col, value=value)
    if value == "???":
        cell.fill = _UNCERTAIN_FILL
        cell.font = _UNCERTAIN_FONT


def _autofit(ws) -> None:
    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=0)
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(max_len + 4, 50)


def write_workbook(results: list[CertificateData], output_path: Path) -> None:
    wb = Workbook()

    # --- Sheet 1: Summary ---
    ws_summary = wb.active
    ws_summary.title = "Summary"
    _style_header_row(ws_summary, [h for _, h in _SUMMARY_HEADERS])
    ws_summary.freeze_panes = "A2"

    for data_row_idx, cert in enumerate(results, start=2):
        for col_idx, (field, _) in enumerate(_SUMMARY_HEADERS, start=1):
            _write_cell(ws_summary, data_row_idx, col_idx, getattr(cert, field, None))

    _autofit(ws_summary)

    # --- Sheet 2: Calibration Points ---
    ws_pts = wb.create_sheet("교정 포인트")
    _style_header_row(ws_pts, _POINTS_HEADERS)
    ws_pts.freeze_panes = "A2"

    pts_row = 2
    for cert in results:
        for idx, pt in enumerate(cert.calibration_points, start=1):
            values = [
                cert.certificate_number, cert.source_file, idx,
                pt.set_value, pt.reference_value, pt.indicated_value,
                pt.correction, pt.uncertainty,
            ]
            for col_idx, val in enumerate(values, start=1):
                _write_cell(ws_pts, pts_row, col_idx, val)
            pts_row += 1

    _autofit(ws_pts)

    # --- Sheet 3: Reference Points ---
    ws_ref = wb.create_sheet("참고 결과")
    _style_header_row(ws_ref, _REF_HEADERS)
    ws_ref.freeze_panes = "A2"

    ref_row = 2
    for cert in results:
        for idx, pt in enumerate(cert.reference_points, start=1):
            values = [
                cert.certificate_number, cert.source_file, idx,
                pt.set_value, pt.reference_value, pt.stability, pt.uniformity,
            ]
            for col_idx, val in enumerate(values, start=1):
                _write_cell(ws_ref, ref_row, col_idx, val)
            ref_row += 1

    _autofit(ws_ref)

    wb.save(str(output_path))
