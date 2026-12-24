"""Storage the review miner needs. Each unit of work belongs to one organization."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from foundation.application.ports import JobQueue
from products.review_insight_miner.domain.findings import Brief
from products.review_insight_miner.domain.mining import Mention, Sentiment
from products.review_insight_miner.domain.reviews import Review
from products.review_insight_miner.domain.summary import AspectCounts, Month, Summary


class Status(StrEnum):
    ANALYSING = "analysing"
    READY = "ready"
    READING = "reading"  # The AI reads the reviews.
    WRITING = "writing"  # The AI writes findings.
    FAILED = "failed"


class Source(StrEnum):
    RULES = "rules"
    AI = "ai"


@dataclass(frozen=True)
class SetInfo:
    id: UUID
    name: str
    status: Status
    review_count: int
    created_by: str
    created_at: datetime


@dataclass(frozen=True)
class ReviewSet(SetInfo):
    first: date
    last: date
    source: Source
    run: int
    error: str | None
    without_aspect: int
    read_count: int
    rejected: Sequence[str]
    brief: Brief | None
    ai_by: str | None


@dataclass(frozen=True)
class SavedAspect(AspectCounts):
    id: UUID


@dataclass(frozen=True)
class AspectDetail(SavedAspect):
    trend: Sequence[Month]
    quote_counts: dict[Sentiment, int]


@dataclass(frozen=True)
class Quote:
    id: UUID
    review_id: str
    date: date
    rating: float | None
    sentiment: Sentiment
    quote: str


class ReviewStore(Protocol):
    async def plan(self) -> str: ...

    # Sets
    async def lock_storage(self) -> None: ...
    async def stored_reviews(self) -> int: ...
    async def add_set(self, name: str, actor: str, reviews: Sequence[Review]) -> UUID:
        """`reviews` are in order of date."""

    async def sets(self, before: UUID | None, limit: int) -> list[SetInfo]: ...
    async def set(self, set_id: UUID) -> ReviewSet | None: ...
    async def delete_set(self, set_id: UUID) -> bool: ...
    async def reviews(self, set_id: UUID, skip: int = 0, limit: int | None = None) -> list[Review]: ...

    # Work. Each change needs the run it belongs to, so a stale job cannot overwrite newer work.
    async def start(self, set_id: UUID, status: Status, actor: str) -> int | None:
        """Move a ready set to `status` and return its new run number, or None if it is busy."""

    async def stop(self, found: ReviewSet, error: str, status: Status = Status.READY) -> bool:
        """End the current work without a result. Earlier results stay."""

    async def save_summary(self, found: ReviewSet, source: Source, summary: Summary, rejected: Sequence[str]) -> bool:
        """Replaces the earlier aspects, and the findings that were based on them."""

    async def save_batch(
        self, found: ReviewSet, read_count: int, mentions: Sequence[Mention], rejected: Sequence[str]
    ) -> bool:
        """Keep the AI's opinions of one batch until every batch has been read."""

    async def batches(self, set_id: UUID) -> tuple[list[Mention], list[str]]: ...
    async def discard_batches(self, found: ReviewSet, rejected: Sequence[str]) -> None: ...
    async def save_brief(self, found: ReviewSet, brief: Brief) -> bool: ...

    # Results
    async def aspects(self, set_id: UUID, after: UUID | None, limit: int) -> list[SavedAspect]:
        """Most mentioned first."""

    async def aspect(self, aspect_id: UUID) -> AspectDetail | None: ...
    async def quotes(
        self, aspect_id: UUID, sentiment: Sentiment | None, before: UUID | None, limit: int
    ) -> list[Quote]:
        """Newest review first."""

    async def cited(self, set_id: UUID, review_ids: Collection[str]) -> dict[str, tuple[str, frozenset[str]]]:
        """The text of each review and the aspects it mentions."""


class ReviewUnit(Protocol):
    @property
    def store(self) -> ReviewStore: ...
    @property
    def jobs(self) -> JobQueue: ...


class ReviewUnits(Protocol):
    def __call__(self, org_id: UUID) -> AbstractAsyncContextManager[ReviewUnit]: ...
