"""The model the service uses when nothing is configured: MedGemma 2 since 22 Dec 2026
(docs/MODEL_COMPARISON_RESULTS.md §10). Settings are read once at import, so each case imports
cmdoc.config in a fresh interpreter with a controlled environment."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def _model(extra_env: dict[str, str] | None = None) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CMDOC_")}
    env.update(extra_env or {})
    code = (f"import sys; sys.path.insert(0, {str(SRC)!r}); "
            "from cmdoc.config import settings; print(settings.llm_model)")
    out = subprocess.run([sys.executable, "-I", "-c", code], env=env, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def test_default_model_is_medgemma2():
    assert _model() == "medgemma2:e4b"


def test_environment_still_selects_the_way_back():
    assert _model({"CMDOC_LLM_MODEL": "qwen3:8b"}) == "qwen3:8b"
