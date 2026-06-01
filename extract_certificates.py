#!/usr/bin/env python3
"""
교정성적서 자동 추출 도구
사용법: python extract_certificates.py <input_folder> [옵션]
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import anthropic

from ktl_extractor import claude_extractor, excel_writer, pdf_converter
from ktl_extractor.models import CertificateData
from ktl_extractor.utils import load_api_key, setup_logging


def process_one(
    client: anthropic.Anthropic,
    pdf_path: Path,
    dpi: int,
    model: str,
    confidence_threshold: float,
) -> CertificateData:
    images = pdf_converter.pdf_to_base64_images(pdf_path, dpi)
    cert = claude_extractor.extract(client, images, model, confidence_threshold)
    cert.source_file = pdf_path.name
    return cert


def save_progress(results: list[CertificateData], path: Path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump([r.model_dump() for r in results], f, ensure_ascii=False, indent=2)


def load_progress(path: Path) -> dict[str, CertificateData]:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        items = json.load(f)
    return {item["source_file"]: CertificateData(**item) for item in items}


def print_uncertainty_report(results: list[CertificateData], logger) -> int:
    """Print a summary of all uncertain fields. Returns total count."""
    total = 0
    for cert in results:
        if not cert.uncertain_fields:
            continue
        total += len(cert.uncertain_fields)
        logger.warning(
            "⚠  불확실 항목 발견 [%s] — %d개 항목이 '???'으로 표기됨:",
            cert.source_file, len(cert.uncertain_fields),
        )
        for field in cert.uncertain_fields:
            logger.warning("     • %s", field)
    return total


def main() -> int:
    parser = argparse.ArgumentParser(
        description="교정성적서 PDF → Excel 자동 변환",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
신뢰도 임계값(--confidence) 가이드:
  0.95  엄격 — 조금만 흐려도 ??? 처리 (스캔 상태 좋을 때 권장)
  0.85  기본 — 대부분의 스캔에 적합 (기본값)
  0.70  완화 — 워터마크/도장이 많아도 최대한 추출
  0.50  최대 허용 — 판독 불가 수준만 ??? 처리
        """,
    )
    parser.add_argument("input", help="PDF 파일이 있는 폴더 경로")
    parser.add_argument("--api-key", help="Anthropic API 키 (환경변수 ANTHROPIC_API_KEY 대신 사용 가능)")
    parser.add_argument("--output", help="출력 Excel 경로 (기본: output_YYYYMMDD_HHMMSS.xlsx)")
    parser.add_argument("--dpi", type=int, default=200, help="이미지 변환 DPI (기본: 200)")
    parser.add_argument("--model", default="claude-sonnet-4-6", help="Claude 모델 ID")
    parser.add_argument("--workers", type=int, default=3, help="동시 처리 스레드 수 (기본: 3)")
    parser.add_argument(
        "--confidence", type=float, default=0.85, metavar="0.0~1.0",
        help="신뢰도 임계값 — 이 값 미만이면 ??? 처리 (기본: 0.85)",
    )
    parser.add_argument("--resume", help="이전 작업 재개용 progress JSON 경로")
    parser.add_argument("--log-level", default="INFO", help="로그 레벨 (기본: INFO)")
    args = parser.parse_args()

    if not 0.0 <= args.confidence <= 1.0:
        print("오류: --confidence 값은 0.0~1.0 사이여야 합니다.", file=sys.stderr)
        return 1

    logger = setup_logging(args.log_level)

    input_folder = Path(args.input)
    if not input_folder.is_dir():
        logger.error("입력 경로가 존재하지 않거나 폴더가 아닙니다: %s", input_folder)
        return 1

    pdf_files = sorted(input_folder.glob("*.pdf"))
    if not pdf_files:
        logger.warning("PDF 파일을 찾을 수 없습니다: %s", input_folder)
        return 0

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = Path(args.output) if args.output else Path(f"output_{timestamp}.xlsx")
    progress_path = Path(args.resume) if args.resume else Path(f"_progress_{timestamp}.json")

    try:
        api_key = args.api_key or load_api_key()
    except ValueError as exc:
        logger.error(str(exc))
        logger.error("API 키를 설정하세요: --api-key 옵션 또는 .env 파일에 ANTHROPIC_API_KEY=sk-ant-... 추가")
        return 1

    client = anthropic.Anthropic(api_key=api_key)
    logger.info("신뢰도 임계값: %.2f (이 값 미만 항목은 '???'으로 표기)", args.confidence)

    completed = load_progress(progress_path) if args.resume else {}
    pending = [f for f in pdf_files if f.name not in completed]
    results: list[CertificateData] = list(completed.values())

    logger.info("총 %d개 PDF | 완료: %d | 처리 예정: %d", len(pdf_files), len(completed), len(pending))

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {
            pool.submit(process_one, client, pdf, args.dpi, args.model, args.confidence): pdf
            for pdf in pending
        }
        for future in as_completed(futures):
            pdf = futures[future]
            try:
                cert = future.result()
                status = "완료" if not cert.extraction_failed else "추출 실패"
            except Exception as exc:
                logger.error("처리 오류 [%s]: %s", pdf.name, exc)
                cert = CertificateData(
                    source_file=pdf.name,
                    extraction_failed=True,
                    extraction_notes=f"처리 오류: {exc}",
                )
                status = "오류"

            results.append(cert)
            save_progress(results, progress_path)
            uncertain_count = len(cert.uncertain_fields)
            suffix = f" | ⚠ 불확실 {uncertain_count}개" if uncertain_count else ""
            logger.info("[%s] %s → %s%s", status, pdf.name, cert.certificate_number or "(번호 없음)", suffix)

    # Uncertainty report
    total_uncertain = print_uncertainty_report(results, logger)
    if total_uncertain:
        logger.warning("─" * 60)
        logger.warning("총 %d개 항목이 '???'으로 표기되었습니다. Excel에서 직접 확인·수정하세요.", total_uncertain)
        logger.warning("임계값을 낮추려면: --confidence 0.70")
        logger.warning("─" * 60)

    excel_writer.write_workbook(results, output_path)
    logger.info("Excel 저장 완료: %s (%d건)", output_path, len(results))

    failed = sum(1 for r in results if r.extraction_failed)
    if failed:
        logger.warning("추출 실패: %d건 (Excel에 포함됨)", failed)

    return 0


if __name__ == "__main__":
    sys.exit(main())
