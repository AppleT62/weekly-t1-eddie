from __future__ import annotations
import base64
from pathlib import Path

import fitz  # PyMuPDF


DEFAULT_DPI = 200


def pdf_to_base64_images(pdf_path: Path, dpi: int = DEFAULT_DPI) -> list[str]:
    """Convert every page of a PDF to a base64-encoded PNG string."""
    doc = fitz.open(str(pdf_path))
    images: list[str] = []
    matrix = fitz.Matrix(dpi / 72, dpi / 72)
    for page in doc:
        pixmap = page.get_pixmap(matrix=matrix, colorspace=fitz.csRGB)
        png_bytes = pixmap.tobytes("png")
        images.append(base64.standard_b64encode(png_bytes).decode("utf-8"))
    doc.close()
    return images
