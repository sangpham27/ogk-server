"""Response bodies (task T300; Constitution IV).

Every JSON route declares a ``response_model`` named like its contracts/openapi.yaml schema.
FastAPI validates the handler's answer against it and serializes only the declared fields, so a
field outside the contract (a hash, a token, an internal id) never reaches the client, and an
answer that misses a required field fails on the server instead of reaching it.

Timestamps stay strings formatted by :func:`ogk.platform.web.timestamps.api_timestamp`, so the
wire format (``2026-11-29T08:15:00.000Z``) is exactly the one the contract tests check.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Timestamp = Annotated[str, Field(json_schema_extra={"format": "date-time"})]


class ResponseBody(BaseModel):
    """Base of every response model: undeclared fields are dropped, never serialized."""

    model_config = ConfigDict(extra="ignore")


class HealthStatus(ResponseBody):
    status: Literal["ok", "unavailable"]
