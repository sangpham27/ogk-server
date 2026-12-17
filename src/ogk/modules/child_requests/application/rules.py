"""Input rules the child_requests use cases share (task T432; research R-100).

The parent's optional note follows the character rules of policy rule reasons (Contract Pack
v1.8.0 ``DecisionRequest.note``): 1 - 200 characters after NFC normalisation, Basic Multilingual
Plane only, stored NFC. The check is the policies module's, through its public interface.
"""

from __future__ import annotations

import unicodedata

from ogk.modules.policies.public import reason_issue
from ogk.shared.domain.errors import InvalidValue


def decision_note(note: str | None) -> str | None:
    """The note as stored, or ``None`` when the parent sent none; 422 ``note`` otherwise."""
    if note is None:
        return None
    issue = reason_issue(note)
    if issue is not None:
        raise InvalidValue("note", issue)
    return unicodedata.normalize("NFC", note)
