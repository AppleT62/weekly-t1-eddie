from __future__ import annotations
import logging
import re
import shutil
from pathlib import Path

logger = logging.getLogger("ktl_extractor")

_INVALID_CHARS = re.compile(r'[\\/:*?"<>|\n\r\t]')


def _sanitize(s: str) -> str:
    """파일명에 쓸 수 없는 문자를 제거한다."""
    return _INVALID_CHARS.sub("", s).strip().strip(".")


def build_filename(equipment_name: str, management_number: str, calibration_date: str) -> str:
    """
    장비명-관리번호-교정일.pdf 형식 파일명 생성
    예: 항온조-2014A01495-2025-12-30.pdf
    """
    name = _sanitize(equipment_name)
    mgmt = _sanitize(management_number)
    date = _sanitize(calibration_date)
    return f"{name}-{mgmt}-{date}.pdf"


def organize(
    src_pdf: Path,
    equipment_name: str,
    management_number: str,
    calibration_date: str,
    output_base: Path,
) -> Path:
    """
    PDF 파일을 output_base/{management_number}/ 폴더로 이동하고 이름을 바꾼다.
    이미 같은 이름의 파일이 있으면 _2, _3 ... 접미사를 붙인다.
    반환: 이동된 파일의 최종 경로
    """
    dest_dir = output_base / _sanitize(management_number)
    dest_dir.mkdir(parents=True, exist_ok=True)

    filename = build_filename(equipment_name, management_number, calibration_date)
    dest = dest_dir / filename

    # 충돌 방지
    counter = 2
    while dest.exists():
        stem = dest.stem
        dest = dest_dir / f"{stem}_{counter}.pdf"
        counter += 1

    shutil.copy2(str(src_pdf), str(dest))
    logger.info("PDF 정리: %s → %s", src_pdf.name, dest)
    return dest
