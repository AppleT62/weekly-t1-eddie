#!/usr/bin/env python3
"""
교정성적서 자동 동기화 도구

사용법:
  # 1. 스캔 폴더 처리 (1일 1회 실행)
  python sync_certificates.py scan \\
      --input   /path/to/scans \\
      --excel   /path/to/장비관리.xlsx \\
      --output  /path/to/organized_pdfs

  # 2. 검토 항목 확인 및 수정 (알림 후 실행)
  python sync_certificates.py review
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import anthropic

from ktl_extractor import (
    claude_extractor, excel_updater, file_organizer, pdf_converter,
)
from ktl_extractor.models import CertificateData
from ktl_extractor.utils import load_api_key, setup_logging

DEFAULT_STATE_FILE  = "_sync_state.json"
DEFAULT_REVIEW_FILE = "_review.json"


# ───────────────────────── 상태 파일 관리 ─────────────────────────

def _load_state(path: Path) -> dict:
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {"processed": {}}


def _save_state(state: dict, path: Path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, default=str)


def _load_review(path: Path) -> dict | None:
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save_review(data: dict, path: Path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=str)


# ───────────────────────── 단일 PDF 처리 ─────────────────────────

def _process_one(
    client: anthropic.Anthropic,
    pdf_path: Path,
    dpi: int,
    model: str,
    confidence: float,
) -> CertificateData:
    images = pdf_converter.pdf_to_base64_images(pdf_path, dpi)
    cert = claude_extractor.extract(client, images, model, confidence)
    cert.source_file = pdf_path.name
    return cert


def _collect_issues(cert: CertificateData, mgmt_data: dict) -> list[str]:
    """추출 결과에서 사람이 확인해야 할 문제 목록을 반환한다."""
    issues = []

    if cert.extraction_failed:
        issues.append(f"추출 실패: {cert.extraction_notes}")
        return issues

    for field in cert.uncertain_fields:
        issues.append(f"불확실 항목: {field}")

    mgmt = cert.management_number
    if not mgmt or mgmt == "???":
        issues.append("관리번호를 인식할 수 없음")
    elif mgmt not in mgmt_data:
        issues.append(f"관리번호 '{mgmt}'이 관리 파일에 없음 (신규 장비?)")
    elif mgmt_data[mgmt].is_formula:
        issues.append(f"'{mgmt}' 교정일자는 부속품 수식 참조 — 수동 입력 필요")

    if not cert.calibration_date or cert.calibration_date == "???":
        issues.append("교정일자 인식 불가")

    return issues


# ───────────────────────── SCAN 모드 ─────────────────────────────

def cmd_scan(args, logger) -> int:
    state_path  = Path(args.state_file)
    review_path = Path(args.review_file)
    input_folder = Path(args.input)
    excel_path   = Path(args.excel)
    output_dir   = Path(args.output)

    if not input_folder.is_dir():
        logger.error("입력 폴더 없음: %s", input_folder)
        return 1
    if not excel_path.exists():
        logger.error("관리 Excel 파일 없음: %s", excel_path)
        return 1

    state = _load_state(state_path)
    mgmt_data = excel_updater.load_management_data(excel_path)
    logger.info("관리 파일 로드: %d개 장비", len(mgmt_data))

    all_pdfs = sorted(input_folder.glob("*.pdf"))
    new_pdfs = [p for p in all_pdfs if p.name not in state["processed"]]

    if not new_pdfs:
        logger.info("처리할 새 PDF 없음 (이미 처리된 파일: %d개)", len(state["processed"]))
        return 0

    logger.info("새 PDF %d개 발견 → 처리 시작", len(new_pdfs))

    try:
        api_key = args.api_key or load_api_key()
    except ValueError as exc:
        logger.error(str(exc))
        return 1

    client = anthropic.Anthropic(api_key=api_key)
    logger.info("신뢰도 임계값: %.2f", args.confidence)

    review_items = []

    for pdf in new_pdfs:
        logger.info("처리 중: %s", pdf.name)
        try:
            cert = _process_one(client, pdf, args.dpi, args.model, args.confidence)
        except Exception as exc:
            logger.error("  오류: %s", exc)
            cert = CertificateData(
                source_file=pdf.name,
                extraction_failed=True,
                extraction_notes=str(exc),
            )

        issues = _collect_issues(cert, mgmt_data)
        can_auto = bool(
            not cert.extraction_failed
            and not issues
            and cert.management_number
            and cert.calibration_date
        )

        organized_to = None
        excel_updated = False

        if can_auto:
            # Excel 업데이트
            ok, msg = excel_updater.update_calibration_date(
                excel_path,
                cert.management_number,
                cert.calibration_date,
                cert.certificate_number,
            )
            excel_updated = ok
            if not ok:
                issues.append(msg)

            # PDF 정리
            try:
                dest = file_organizer.organize(
                    pdf,
                    cert.equipment_name or cert.management_number,
                    cert.management_number,
                    cert.calibration_date,
                    output_dir,
                )
                organized_to = str(dest)
            except Exception as exc:
                issues.append(f"파일 이동 실패: {exc}")

        # 상태 저장
        state["processed"][pdf.name] = {
            "processed_at": datetime.now().isoformat(),
            "management_number": cert.management_number,
            "organized_to": organized_to,
            "excel_updated": excel_updated,
            "auto_completed": can_auto,
        }
        _save_state(state, state_path)

        if issues:
            review_items.append({
                "source_pdf": str(pdf),
                "cert": cert.model_dump(),
                "issues": issues,
                "organized_to": organized_to,
                "excel_updated": excel_updated,
            })
            logger.warning("  ⚠  검토 필요 (%d건): %s", len(issues), " / ".join(issues[:2]))
        else:
            logger.info(
                "  ✓  완료: [%s] %s → %s",
                cert.management_number, cert.equipment_name, cert.calibration_date,
            )

    # 자동 완료 요약
    auto_done = sum(1 for v in state["processed"].values() if v.get("auto_completed"))
    logger.info("─" * 60)
    logger.info("처리 완료: %d개 (자동 처리 %d개 / 검토 필요 %d개)",
                len(new_pdfs), len(new_pdfs) - len(review_items), len(review_items))

    if review_items:
        review_data = {
            "excel": str(excel_path),
            "output_dir": str(output_dir),
            "confidence": args.confidence,
            "created_at": datetime.now().isoformat(),
            "items": review_items,
        }
        _save_review(review_data, review_path)
        logger.warning("─" * 60)
        logger.warning("⚠  검토 필요 항목 %d건 → %s 저장됨", len(review_items), review_path)
        logger.warning("   확인 후 실행: python sync_certificates.py review")
        logger.warning("─" * 60)

    return 0


# ───────────────────────── REVIEW 모드 ──────────────────────────

def _prompt(label: str, current_value) -> str | None:
    """사용자 입력을 받는다. Enter만 누르면 현재 값 유지, 'skip'이면 None 반환."""
    display = current_value if current_value not in (None, "???") else "(비어 있음)"
    try:
        val = input(f"  {label} [{display}]: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if val.lower() == "skip":
        return None
    return val if val else str(current_value) if current_value and current_value != "???" else None


def cmd_review(args, logger) -> int:
    review_path = Path(args.review_file)
    state_path  = Path(args.state_file)

    review_data = _load_review(review_path)
    if not review_data:
        logger.info("검토할 항목 없음 (%s)", review_path)
        return 0

    items = review_data["items"]
    excel_path = Path(review_data["excel"])
    output_dir = Path(review_data["output_dir"])

    if not excel_path.exists():
        logger.error("관리 Excel 파일 없음: %s", excel_path)
        return 1

    mgmt_data = excel_updater.load_management_data(excel_path)
    state = _load_state(state_path)

    print(f"\n{'='*65}")
    print(f"  교정성적서 검토 — {len(items)}건")
    print(f"  Enter: 현재값 유지  |  새 값 입력: 수정  |  skip: 건너뜀")
    print(f"{'='*65}\n")

    remaining = []

    for idx, item in enumerate(items, 1):
        cert = CertificateData(**item["cert"])
        pdf_path = Path(item["source_pdf"])

        print(f"[{idx}/{len(items)}] {pdf_path.name}")
        print(f"  성적서 번호 : {cert.certificate_number}")
        print(f"  기기명      : {cert.equipment_name}")
        print(f"  관리번호    : {cert.management_number}")
        print(f"  교정일자    : {cert.calibration_date}")
        print(f"  문제 항목   :")
        for issue in item["issues"]:
            print(f"    • {issue}")
        print()

        # 필수 필드 수정
        mgmt_num  = _prompt("관리번호", cert.management_number)
        cal_date  = _prompt("교정일자 (YYYY-MM-DD)", cert.calibration_date)
        equip_name = _prompt("기기명", cert.equipment_name)

        if not mgmt_num or not cal_date:
            print("  → 관리번호/교정일자 미입력 — 건너뜀\n")
            remaining.append(item)
            continue

        # 날짜 형식 검증
        try:
            datetime.strptime(cal_date, "%Y-%m-%d")
        except ValueError:
            print(f"  → 날짜 형식 오류 ({cal_date}) — 건너뜀\n")
            remaining.append(item)
            continue

        # Excel 업데이트
        if not item.get("excel_updated"):
            ok, msg = excel_updater.update_calibration_date(
                excel_path, mgmt_num, cal_date, cert.certificate_number
            )
            print(f"  Excel: {'✓ ' + msg if ok else '✗ ' + msg}")

        # PDF 정리
        if not item.get("organized_to") and pdf_path.exists():
            try:
                dest = file_organizer.organize(
                    pdf_path,
                    equip_name or mgmt_num,
                    mgmt_num,
                    cal_date,
                    output_dir,
                )
                print(f"  PDF : ✓ {dest.name}")
                item["organized_to"] = str(dest)
            except Exception as exc:
                print(f"  PDF : ✗ {exc}")

        # 상태 갱신
        state["processed"][pdf_path.name] = {
            **state["processed"].get(pdf_path.name, {}),
            "management_number": mgmt_num,
            "calibration_date": cal_date,
            "organized_to": item.get("organized_to"),
            "excel_updated": True,
            "auto_completed": False,
            "reviewed_at": datetime.now().isoformat(),
        }
        _save_state(state, state_path)
        print()

    if remaining:
        review_data["items"] = remaining
        review_data["updated_at"] = datetime.now().isoformat()
        _save_review(review_data, review_path)
        print(f"미완료 {len(remaining)}건은 {review_path}에 남아 있습니다.")
    else:
        review_path.unlink(missing_ok=True)
        print("모든 항목 검토 완료.")

    return 0


# ───────────────────────── 진입점 ─────────────────────────────────

def _common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--api-key",   help="Anthropic API 키")
    p.add_argument("--state-file", default=DEFAULT_STATE_FILE, help="처리 상태 파일 경로")
    p.add_argument("--review-file", default=DEFAULT_REVIEW_FILE, help="검토 항목 파일 경로")
    p.add_argument("--log-level", default="INFO")


def main() -> int:
    parser = argparse.ArgumentParser(description="교정성적서 자동 동기화")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # scan 서브커맨드
    p_scan = sub.add_parser("scan", help="스캔 폴더 처리 (1일 1회)")
    _common_args(p_scan)
    p_scan.add_argument("--input",      required=True, help="스캔본 PDF 폴더")
    p_scan.add_argument("--excel",      required=True, help="장비 관리 Excel 파일 경로")
    p_scan.add_argument("--output",     required=True, help="정리된 PDF 저장 폴더")
    p_scan.add_argument("--dpi",        type=int,   default=200)
    p_scan.add_argument("--model",      default="claude-sonnet-4-6")
    p_scan.add_argument("--confidence", type=float, default=0.85, metavar="0.0~1.0",
                        help="신뢰도 임계값 (기본 0.85)")

    # review 서브커맨드
    p_rev = sub.add_parser("review", help="불확실 항목 검토 및 수동 수정")
    _common_args(p_rev)

    args = parser.parse_args()
    logger = setup_logging(args.log_level)

    if args.cmd == "scan":
        return cmd_scan(args, logger)
    elif args.cmd == "review":
        return cmd_review(args, logger)

    return 0


if __name__ == "__main__":
    sys.exit(main())
