"""``/api/v1/transcripts`` — one student's transcript of records.

The router is wiring only: the derivation lives in
``app.services.transcript_service``. Two choices are deliberate.

* **The guard is a role enumeration, not a capability.** ``grades:read`` cannot
  express the contract (accounting does not hold it) and adding
  ``transcripts:read`` would be a shared-file edit. ``students:read`` and
  ``enrollment:read`` are held by all three staff roles today, but neither means
  "read academic history", so borrowing either would tie transcript access to a
  capability owned by another feature. The contract's sentence is a list of
  roles, and PROTOCOL's conventions name ``require_role(...)`` for exactly that
  case; the allow-list fails closed for any role outside the three.
* **The path id is bounded at both ends of SQLite's range.** Pydantic accepts
  unbounded ints, but a bind past 64 bits raises ``OverflowError`` and would
  surface as a plain-text 500 instead of the contract's 422.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path

from app.dependencies import DbSession, require_role
from app.models.user import User
from app.schemas.transcript import SQLITE_INT_MAX, Transcript
from app.services import transcript_service

router = APIRouter()

_PROBLEM: dict[str, Any] = {"content": {"application/problem+json": {}}}
_NOT_FOUND_ERRORS: dict[int | str, dict[str, Any]] = {
    401: _PROBLEM,
    403: _PROBLEM,
    404: _PROBLEM,
    422: _PROBLEM,
}

TranscriptReader = Annotated[
    User, Depends(require_role("administrator", "registrar", "accounting"))
]

_ID_MIN = -(2**63)
StudentId = Annotated[int, Path(ge=_ID_MIN, le=SQLITE_INT_MAX)]


@router.get(
    "/students/{student_id}",
    response_model=Transcript,
    responses=_NOT_FOUND_ERRORS,
)
async def student_transcript(
    student_id: StudentId,
    db: DbSession,
    actor: TranscriptReader,
) -> Transcript:
    """Every year ever recorded for one student, oldest first."""
    return await transcript_service.build_transcript(db, student_id=student_id)
