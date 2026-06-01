from __future__ import annotations
import logging
from datetime import datetime
from pathlib import Path

import openpyxl

logger = logging.getLogger("ktl_extractor")

# 관리용 시트 컬럼 인덱스 (1-based)
COL_MGMT_NUM = 3    # C: 관리번호
COL_NAME     = 4    # D: 장비명
COL_CAL_DATE = 6    # F: 교정일자
COL_NEXT_CAL = 10   # J: 차기교정일자 (=F{row}+364 수식)
COL_CYCLE    = 24   # X: 교정주기 (1년/2년)

SHEET_NAME = "관리용"


class ManagementRow:
    def __init__(self, row_num: int, name: str, is_formula: bool):
        self.row_num = row_num
        self.name = name
        self.is_formula = is_formula  # True면 부속품 MIN() 참조 → 직접 업데이트 불가


def load_management_data(excel_path: Path) -> dict[str, ManagementRow]:
    """관리용 시트에서 관리번호 → 행 정보 매핑을 로드한다."""
    wb = openpyxl.load_workbook(str(excel_path))
    ws = wb[SHEET_NAME]
    result: dict[str, ManagementRow] = {}
    for row in ws.iter_rows(min_row=3, values_only=False):
        mgmt_cell = row[COL_MGMT_NUM - 1]
        name_cell  = row[COL_NAME - 1]
        date_cell  = row[COL_CAL_DATE - 1]
        mgmt_num   = mgmt_cell.value
        if not mgmt_num or not str(mgmt_num).strip():
            continue
        mgmt_num = str(mgmt_num).strip()
        is_formula = date_cell.data_type == "f"
        result[mgmt_num] = ManagementRow(
            row_num=mgmt_cell.row,
            name=str(name_cell.value or "").strip(),
            is_formula=is_formula,
        )
    wb.close()
    return result


def update_calibration_date(
    excel_path: Path,
    management_number: str,
    calibration_date_str: str,
    certificate_number: str | None = None,
) -> tuple[bool, str]:
    """
    관리번호 행의 교정일자를 업데이트한다.
    Returns (success, message)
    """
    mgmt_data = load_management_data(excel_path)

    if management_number not in mgmt_data:
        return False, f"관리번호 '{management_number}'를 관리용 시트에서 찾을 수 없음"

    row_info = mgmt_data[management_number]

    if row_info.is_formula:
        return False, (
            f"'{management_number}' 교정일자는 부속품 리스트 수식 참조 — "
            "부속품 교정리스트 시트를 직접 업데이트하세요"
        )

    try:
        cal_date = datetime.strptime(calibration_date_str, "%Y-%m-%d")
    except ValueError:
        return False, f"날짜 형식 오류: {calibration_date_str!r} (YYYY-MM-DD 필요)"

    wb = openpyxl.load_workbook(str(excel_path))
    ws = wb[SHEET_NAME]

    row = row_info.row_num
    ws.cell(row=row, column=COL_CAL_DATE).value = cal_date

    # 비고란에 성적서 번호 기록 (선택)
    if certificate_number:
        note_cell = ws.cell(row=row, column=7)  # G: 비고
        existing = note_cell.value or ""
        tag = f"[성적서:{certificate_number}]"
        if tag not in str(existing):
            note_cell.value = f"{existing} {tag}".strip()

    wb.save(str(excel_path))
    wb.close()
    logger.info("Excel 업데이트: [%s] %s → %s", management_number, row_info.name, calibration_date_str)
    return True, f"교정일자 업데이트 완료: {row_info.name} ({calibration_date_str})"
