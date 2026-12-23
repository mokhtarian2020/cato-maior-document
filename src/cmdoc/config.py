"""Settings, read from the environment once. No secret is ever logged."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    ollama_url: str = os.getenv("CMDOC_OLLAMA_URL", os.getenv("OLLAMA_HOST", "http://localhost:11434"))
    # MedGemma 2 since 22 Dec 2026 (docs/MODEL_COMPARISON_RESULTS.md §10). It "thinks" unless told not to:
    # summarize/llm.py sends think=False (an empty answer otherwise). Way back: CMDOC_LLM_MODEL=qwen3:8b.
    llm_model: str = os.getenv("CMDOC_LLM_MODEL", "medgemma2:e4b")
    llm_timeout_s: float = float(os.getenv("CMDOC_LLM_TIMEOUT_S", "600"))
    llm_num_ctx: int = int(os.getenv("CMDOC_LLM_NUM_CTX", "16384"))
    llm_chunk_chars: int = int(os.getenv("CMDOC_LLM_CHUNK_CHARS", "12000"))
    llm_max_output_tokens: int = int(os.getenv("CMDOC_LLM_MAX_OUTPUT_TOKENS", "4096"))   # num_predict
    # Not sent unless set (22 Dec 2026): the Ollama server decides (OLLAMA_KEEP_ALIVE), as for LexiCare, so a server
    # shared with LexiCare keeps one rule (there -1, always loaded; this machine's cmdoc-ollama 2m). A value set here
    # overrides the server's for Cato's requests.
    llm_keep_alive: str = os.getenv("CMDOC_LLM_KEEP_ALIVE", "")

    # SRS §4.3 limits
    max_documents: int = 3
    max_total_bytes: int = 10 * 1024 * 1024
    # the last summary the client sends back with the new documents (PLAN §1.1)
    max_previous_summary_bytes: int = 2 * 1024 * 1024
    # parser limits (PLAN §7)
    max_pages: int = int(os.getenv("CMDOC_MAX_PAGES", "200"))
    max_image_pixels: int = int(os.getenv("CMDOC_MAX_IMAGE_PIXELS", str(50_000_000)))
    max_docx_uncompressed: int = 50 * 1024 * 1024
    max_docx_ratio: int = 100
    ocr_lang: str = os.getenv("PYTESSERACT_LANG", "ita")
    ocr_min_page_chars: int = 50       # a PDF page with less text than this (and images) is OCR'd


settings = Settings()
