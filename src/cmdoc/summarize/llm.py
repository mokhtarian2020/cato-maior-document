"""Local model through Ollama (no cloud: NFR-05 met with no external provider).

Output is constrained to a JSON schema; temperature 0 and a fixed seed.

Context window: when a prompt is longer than num_ctx, Ollama (checked on 0.32.6) does not fail. It
keeps the first 4 tokens and the end, drops the rest (instructions included), answers with
done_reason "stop" and only its server log says "truncating input prompt". So a prompt that may not
fit is never sent, and every answer is checked against Ollama's own token counts.
Measured on Italian reports: 2.6–2.9 characters per token (2.5 is used as the safe bound).

Thinking: models that can think (qwen3, gemma4/MedGemma 2, ...) are asked not to (think=False), so the
answer is the JSON only and no time is spent on hidden reasoning. Whether a model can think is read
once from Ollama's /api/show "capabilities", not guessed from its name.
"""

from __future__ import annotations

import json
import logging
from typing import Optional

import httpx

from ..config import settings
from ..models import ModelInfo

logger = logging.getLogger(__name__)


CHARS_PER_TOKEN_MIN = 2.5      # fewer characters per token would mean more tokens: the safe bound
CHARS_PER_TOKEN_CUT = 6.0      # an answer counting fewer prompt tokens than chars/6 had its prompt cut
THINKING_FAMILIES = {"qwen3", "deepseek-r1", "qwq", "medgemma2", "gemma4"}   # fallback only


class LLMError(RuntimeError):
    pass


class LLMContextError(LLMError):
    """The prompt or the answer does not fit the model's context window."""


class OllamaLLM:
    def __init__(self, url: Optional[str] = None, model: Optional[str] = None,
                 timeout_s: Optional[float] = None, num_ctx: Optional[int] = None,
                 transport: Optional[httpx.BaseTransport] = None):
        self.url = (url or settings.ollama_url).rstrip("/")
        self.model = model or settings.llm_model
        self.num_ctx = num_ctx or settings.llm_num_ctx
        self.max_output = settings.llm_max_output_tokens
        self.calls: list[tuple[int, int]] = []          # (prompt tokens, output tokens): counts only
        self._client = httpx.Client(timeout=timeout_s or settings.llm_timeout_s, transport=transport)
        self._can_think: Optional[bool] = None

    def info(self) -> ModelInfo:
        version = "sconosciuta"
        try:
            r = self._client.get(f"{self.url}/api/tags")
            r.raise_for_status()
            for m in r.json().get("models", []):
                if m.get("name") == self.model or m.get("model") == self.model:
                    det = m.get("details") or {}
                    version = f"{m.get('digest', '')[:12]} {det.get('parameter_size', '')} {det.get('quantization_level', '')}".strip()
        except httpx.HTTPError as e:
            raise LLMError(f"Servizio AI non raggiungibile ({type(e).__name__}).") from e
        return ModelInfo(name=self.model, version=version)

    def can_think(self) -> bool:
        """True when the model declares the "thinking" capability (asked once, then cached)."""
        if self._can_think is None:
            caps = None
            try:
                r = self._client.post(f"{self.url}/api/show", json={"model": self.model})
                r.raise_for_status()
                caps = r.json().get("capabilities")
            except (httpx.HTTPError, ValueError):
                pass
            if isinstance(caps, list):
                self._can_think = "thinking" in caps
            else:                      # server too old to report capabilities: known thinking families
                self._can_think = self.model.split(":")[0].lower() in THINKING_FAMILIES
        return self._can_think

    def extract(self, system: str, user: str, schema: dict) -> dict:
        chars = len(system) + len(user)
        if chars / CHARS_PER_TOKEN_MIN + self.max_output > self.num_ctx:
            raise LLMContextError("testo troppo lungo per il contesto del modello AI")
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "format": schema,
            "stream": False,
            "options": {"temperature": 0, "seed": 42, "num_ctx": self.num_ctx, "num_predict": self.max_output},
        }
        if settings.llm_keep_alive:    # otherwise the server's OLLAMA_KEEP_ALIVE applies (config.py)
            body["keep_alive"] = settings.llm_keep_alive
        if self.can_think():
            body["think"] = False
        try:
            r = self._client.post(f"{self.url}/api/chat", json=body)
            r.raise_for_status()
            data = r.json()
            content = data["message"]["content"]
        except (httpx.HTTPError, KeyError, ValueError) as e:
            raise LLMError(f"Chiamata al modello AI fallita ({type(e).__name__}).") from e
        prompt, output = int(data.get("prompt_eval_count") or 0), int(data.get("eval_count") or 0)
        self.calls.append((prompt, output))
        if data.get("done_reason") == "length" or prompt + output >= self.num_ctx:
            raise LLMContextError("risposta del modello AI interrotta dal limite di contesto")
        if prompt and prompt < chars / CHARS_PER_TOKEN_CUT:
            raise LLMContextError("testo tagliato dal limite di contesto del modello AI")
        logger.debug("AI call: %d prompt tokens, %d output tokens, context %d", prompt, output, self.num_ctx)
        try:
            return json.loads(content)
        except json.JSONDecodeError as e:
            raise LLMError("Risposta del modello AI non in formato JSON.") from e
