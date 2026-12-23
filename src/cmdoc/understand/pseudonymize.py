"""Identifiers out before any AI call, back in the final summary (SRS LX-FR-13).

Replaced: codici fiscali, the patient's full name (either order, as LexiCare rag_context.deidentify),
phone numbers and e-mails (LexiCare anonymizer patterns), street addresses written as
"Via Nome Cognome 12 -" (LexiCare report_segmenter pattern). LexiCare's general address pattern is
NOT used: it would also take "via biliare principale", a clinical term.
Each distinct value gets its own token, so restoring is exact.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

from ..lexicare.anonymizer import EMAIL_PATTERN, PHONE_PATTERN
from ..lexicare.rag_context import CF_RE
from ..lexicare.report_segmenter import _ADDRESS_SPAN


# LexiCare's PHONE_PATTERN misses "Tel. 081 …" (a full stop after the label).
_PHONE_DOT = re.compile(r"\b(?:Tel|Telefono|Cell|Cellulare|Fax)\.?\s*:?\s*\+?\d[\d\s\-/.]{5,15}\d", re.I)


class Pseudonymizer:
    def __init__(self, patient_names: Iterable[Optional[str]] = ()):
        self._forward: dict[str, str] = {}
        self._counts: dict[str, int] = {}
        self._names = []
        for n in patient_names:
            words = [w for w in re.split(r"\s+", (n or "").strip()) if len(w) >= 2]
            if len(words) >= 2:
                self._names.append(words)

    def _token(self, kind: str, value: str) -> str:
        if value not in self._forward:
            self._counts[kind] = self._counts.get(kind, 0) + 1
            self._forward[value] = f"[{kind}_{self._counts[kind]}]"
        return self._forward[value]

    def apply(self, text: str) -> str:
        out = CF_RE.sub(lambda m: self._token("CF", m.group(0)), text or "")
        for words in self._names:
            for seq in (words, list(reversed(words))):
                rx = re.compile(r"\b" + r"\s+".join(re.escape(w) for w in seq) + r"\b", re.I)
                out = rx.sub(lambda m: self._token("PAZIENTE", m.group(0)), out)
        out = EMAIL_PATTERN.sub(lambda m: self._token("EMAIL", m.group(0)), out)
        out = PHONE_PATTERN.sub(lambda m: self._token("TELEFONO", m.group(0)), out)
        out = _PHONE_DOT.sub(lambda m: self._token("TELEFONO", m.group(0)), out)
        out = _ADDRESS_SPAN.sub(lambda m: self._token("INDIRIZZO", m.group(0)), out)
        return out

    def restore(self, text: str) -> str:
        for value, token in self._forward.items():
            text = text.replace(token, value)
        return text
