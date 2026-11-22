import json
from datetime import datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from app.models.prospecting import CrawlerJob


class CrawlerJobInput(BaseModel):
    """Bounded handoff payload; contains no credentials or arbitrary options."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: UUID
    tenant_id: UUID
    company_id: UUID
    website_url: str = Field(min_length=8, max_length=500)
    idempotency_key: str = Field(min_length=8, max_length=128)
    lease_token: UUID | None = None
    attempt_id: UUID | None = None
    worker_id: UUID | None = None


class CrawlerJobStoredResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["verified", "reachable_non_html", "http_error"]
    status_code: int = Field(ge=100, le=599)
    checked_at: datetime
    emails: list[str] = Field(default_factory=list, max_length=10)
    phones: list[str] = Field(default_factory=list, max_length=10)


class CrawlerJobResult(CrawlerJobStoredResult):
    """New child result; historical stored results retain their read contract."""

    @model_validator(mode="after")
    def fits_ipc_response(self) -> "CrawlerJobResult":
        # The UUID width is fixed. Keep every model-valid result serializable
        # within the v1 response cap, including JSON escaping and UTF-8 bytes.
        envelope = {
            "version": 1, "attempt_id": str(UUID(int=0)), "kind": "result",
            "result": self.model_dump(mode="json"),
        }
        wire = (json.dumps(envelope, separators=(",", ":"), ensure_ascii=False)
                + "\n").encode("utf-8")
        if len(wire) > 8192:
            raise ValueError("crawler result exceeds IPC response limit")
        return self


class CrawlerJobView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    status: str
    result: CrawlerJobStoredResult | None = None
    failure_code: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


def validate_job_input(payload: CrawlerJobInput) -> CrawlerJobInput:
    """Apply URL syntax validation before a payload crosses the process boundary."""
    parsed = HttpUrl(payload.website_url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("crawler job URL must use http or https")
    return payload


def build_crawler_job(
    *,
    tenant_id: UUID,
    company_id: UUID,
    actor_user_id: UUID,
    website_url: str,
    idempotency_key: str,
) -> CrawlerJob:
    """Build a minimal durable job and a stable fingerprint for idempotent submission."""
    fingerprint = sha256(
        json.dumps(
            {"company_id": str(company_id), "website_url": website_url}, sort_keys=True
        ).encode()
    ).hexdigest()
    return CrawlerJob(
        tenant_id=tenant_id,
        company_id=company_id,
        created_by_user_id=actor_user_id,
        website_url=website_url,
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
    )
