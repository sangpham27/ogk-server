"""``GET /domain-categories`` and ``GET /domain-classifications/{domain}`` (tasks T134).

A parent or administrator session lists the categories; only a parent looks a domain up
(contract ``x-authorization``). The lookup takes any hostname and answers with the registrable
domain it is classified under; the use case checks the value, so a malformed host gets ``field``
``domain`` and ``issue`` ``INVALID_HOSTNAME``.
"""

from __future__ import annotations

from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends
from pydantic import Field

from ogk.modules.classification.application.use_cases import ClassificationServices
from ogk.platform.web.auth_guards import SessionPrincipal, require_session
from ogk.platform.web.responses import ResponseBody, Timestamp
from ogk.platform.web.timestamps import api_timestamp

CategoryCode = Literal[
    "EDUCATION", "ENTERTAINMENT", "SOCIAL_NETWORKING", "GAMING", "AGE_INAPPROPRIATE", "UNCLASSIFIED"
]
AnySession = Annotated[SessionPrincipal, Depends(require_session("PARENT", "ADMIN"))]
ParentSession = Annotated[SessionPrincipal, Depends(require_session("PARENT"))]


class Category(ResponseBody):
    code: CategoryCode
    label: str
    classified_domains: int


class Classification(ResponseBody):
    domain: str
    category: CategoryCode
    updated_at: Timestamp | None = Field(default=None)


def build_classification_router(services: ClassificationServices) -> APIRouter:
    router = APIRouter(tags=["policies"])

    @router.get("/domain-categories")
    def list_categories(principal: AnySession) -> list[Category]:
        del principal
        return [
            Category(
                code=cast(CategoryCode, c.code),
                label=c.label,
                classified_domains=c.classified_domains,
            )
            for c in services.list_categories.execute()
        ]

    @router.get("/domain-classifications/{domain}", response_model_exclude_none=True)
    def lookup_classification(domain: str, principal: ParentSession) -> Classification:
        del principal
        found = services.lookup.execute(domain)
        return Classification(
            domain=found.domain,
            category=cast(CategoryCode, found.category),
            updated_at=None if found.updated_at is None else api_timestamp(found.updated_at),
        )

    return router
