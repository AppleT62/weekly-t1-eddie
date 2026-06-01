from __future__ import annotations
import logging
import os
import time
from pathlib import Path

import anthropic
from dotenv import load_dotenv


def setup_logging(level: str = "INFO") -> logging.Logger:
    numeric = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    return logging.getLogger("ktl_extractor")


def load_api_key() -> str:
    load_dotenv()
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise ValueError(
            "ANTHROPIC_API_KEY not found. Set it in your environment or in a .env file."
        )
    return key


def retry_with_backoff(func, max_retries: int = 3, base_delay: float = 2.0):
    """Wrap a callable with exponential backoff for Anthropic rate/server errors."""
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            return func()
        except (anthropic.RateLimitError, anthropic.APIStatusError) as exc:
            last_exc = exc
            if attempt == max_retries:
                break
            delay = base_delay * (2 ** attempt)
            logging.getLogger("ktl_extractor").warning(
                "API error (%s), retrying in %.0fs...", exc.__class__.__name__, delay
            )
            time.sleep(delay)
    raise last_exc
