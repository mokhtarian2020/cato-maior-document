"""Context-window guard (summarize/llm.py): Ollama cuts an over-long prompt without an error, so a
prompt that may not fit is never sent and every answer is checked against Ollama's token counts.
The fake server answers like Ollama 0.32.6 did in a real test (prompt 4,978 tokens, num_ctx 2,048:
prompt_eval_count 1,026, done_reason "stop")."""

import json

import httpx
import pytest

from cmdoc.extract import extract
from cmdoc.summarize.ai_extract import extract_sections
from cmdoc.summarize.llm import LLMContextError, OllamaLLM
from cmdoc.summarize.verify import Verifier
from cmdoc.understand import understand
from cmdoc.understand.pseudonymize import Pseudonymizer
from tests.fixtures import synthetic as s


def _llm(handler, num_ctx=16384, model="qwen3:8b", caps=("completion", "tools", "thinking")):
    def route(req):
        if req.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": list(caps)} if caps is not None else {})
        return handler(req)
    return OllamaLLM(url="http://ollama.test", model=model, num_ctx=num_ctx, transport=httpx.MockTransport(route))


def _answer(content="{}", prompt=1000, output=200, done="stop"):
    return httpx.Response(200, json={"message": {"content": content}, "prompt_eval_count": prompt,
                                     "eval_count": output, "done_reason": done})


def test_a_normal_answer_is_returned_and_the_request_fixes_context_and_output():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return _answer('{"allergie": []}', prompt=900)
    llm = _llm(handler)
    assert llm.extract("sys", "x" * 2500, {}) == {"allergie": []}
    assert seen["options"]["num_ctx"] == 16384 and seen["options"]["num_predict"] == 4096
    assert "keep_alive" not in seen and seen["think"] is False    # the server decides (OLLAMA_KEEP_ALIVE)
    assert llm.calls == [(900, 200)]


def test_keep_alive_is_sent_only_when_set(monkeypatch):
    import dataclasses
    from cmdoc.summarize import llm as llm_module
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return _answer('{"allergie": []}', prompt=900)
    monkeypatch.setattr(llm_module, "settings", dataclasses.replace(llm_module.settings, llm_keep_alive="2m"))
    _llm(handler).extract("sys", "x" * 2500, {})
    assert seen["keep_alive"] == "2m"


@pytest.mark.parametrize("model,caps,think", [
    ("medgemma2:e4b", ("completion", "vision", "audio", "tools", "thinking"), False),   # as Ollama reports it
    ("qwen3:8b", ("completion", "tools"), None),            # capabilities win over the name
    ("some-model:1b", ("completion",), None),
    ("qwen3:8b", None, False),                             # no capabilities reported: name fallback
    ("some-model:1b", None, None),
])
def test_thinking_is_turned_off_only_for_models_that_declare_it(model, caps, think):
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return _answer("{}")
    llm = _llm(handler, model=model, caps=caps)
    llm.extract("sys", "x" * 100, {})
    llm.extract("sys", "x" * 100, {})
    assert [b.get("think") for b in seen] == [think, think]


def test_a_prompt_cut_by_ollama_is_detected():
    llm = _llm(lambda req: _answer(prompt=1026, output=300))           # 13,000 chars cannot be 1,026 tokens
    with pytest.raises(LLMContextError, match="tagliato"):
        llm.extract("sys", "x" * 13000, {})


def test_an_answer_stopped_by_the_limit_is_detected():
    with pytest.raises(LLMContextError, match="interrotta"):
        _llm(lambda req: _answer(done="length")).extract("sys", "x" * 3000, {})
    with pytest.raises(LLMContextError, match="interrotta"):
        _llm(lambda req: _answer(prompt=6000, output=2500), num_ctx=8192).extract("s", "x" * 4000, {})


def test_a_prompt_that_cannot_fit_is_never_sent():
    def handler(req):
        raise AssertionError("must not be called")
    with pytest.raises(LLMContextError, match="troppo lungo"):
        _llm(handler, num_ctx=8192).extract("sys", "x" * 12000, {})       # 4,800 + 4,096 > 8,192


def test_a_chunk_too_long_is_halved_and_both_halves_keep_a_page_marker():
    """A small window: the chunk is split until it fits, and items from every part are found."""
    facts = understand(extract(s.discharge_pdf(), document_id="D1"))
    asked = []

    class Small:
        def extract(self, system, user, schema):
            if len(user) > 1500:
                raise LLMContextError("testo troppo lungo per il contesto del modello AI")
            asked.append(user)
            out = {k: [] for k in schema["properties"]}
            if "allergie" in out and "penicillina" in user:
                out["allergie"] = [{"testo": "Penicillina", "citazione": "allergia alla penicillina (orticaria)",
                                    "pagina": 1, "negato": False}]
            return out

    p = Pseudonymizer(["PROVA ANNA"])
    items = extract_sections(facts, Small(), p, Verifier(p))
    assert len(asked) > 2 and all("=== PAGINA" in u for u in asked)
    assert [i.text for i in items["allergie"]] == ["Penicillina"]
