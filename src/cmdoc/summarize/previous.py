"""The previous summary the client sends back with the new documents (PLAN §1.1).

The service keeps nothing: the client stores the last summary and returns it with the next
documents. What comes back is trusted as it is, edited by the doctor or not (decision of
18 Dec 2026): it is only checked to be a valid summary of this schema, never against documents
the service no longer has. The AI never sees it and never rewrites it.
"""

from __future__ import annotations

import re
from typing import Optional, Union

from pydantic import ValidationError

from ..config import settings
from ..extract import DocumentError
from ..models import SCHEMA_VERSION, PatientSummary

_DOC_ID = re.compile(r"^D(\d+)$")


def load_previous(data: Union[bytes, str, PatientSummary, None]) -> Optional[PatientSummary]:
    """bytes/str of the JSON we sent → PatientSummary. Raises DocumentError with a safe message
    (the reason, never the content)."""
    if data is None or isinstance(data, PatientSummary):
        return data
    raw = data.encode("utf-8") if isinstance(data, str) else data
    if len(raw) > settings.max_previous_summary_bytes:
        raise DocumentError(f"Sintesi precedente di {len(raw) / 1048576:.1f} MB oltre il limite di "
                            f"{settings.max_previous_summary_bytes // 1048576} MB.")
    try:
        prev = PatientSummary.model_validate_json(raw)
    except ValidationError as e:
        where = sorted({".".join(str(p) for p in err["loc"][:2]) for err in e.errors()})[:3]
        raise DocumentError("La sintesi precedente non è nel formato di questo servizio"
                            + (f" (campi: {', '.join(where)})." if where else ".")) from None
    if prev.schema_version.split(".")[0] != SCHEMA_VERSION.split(".")[0]:
        raise DocumentError(f"Versione della sintesi precedente non supportata ({prev.schema_version[:10]}).")
    return prev


def next_document_number(prev: Optional[PatientSummary]) -> int:
    """New documents continue the numbering (D1… in the first summary, then D4…), so every source
    keeps pointing at the right document across updates."""
    if prev is None:
        return 1
    ids = [d.document_id for d in prev.documents]
    ids += [s.document_id for sec in prev.sections for it in sec.items for s in it.sources]
    nums = [int(m.group(1)) for m in map(_DOC_ID.match, ids) if m]
    return max(nums, default=len(prev.documents)) + 1


def known_hashes(prev: Optional[PatientSummary]) -> set[str]:
    return {d.sha256 for d in prev.documents} if prev else set()
