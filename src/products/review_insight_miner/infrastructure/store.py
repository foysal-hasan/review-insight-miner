"""Review miner storage in Postgres. Every query names `org_id`, and row-level security enforces it again."""

from __future__ import annotations

from collections.abc import AsyncIterator, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from itertools import batched
from uuid import UUID

from psycopg.types.json import Jsonb

from foundation.infrastructure.database import Database, Row
from foundation.infrastructure.jobs import PostgresJobs
from foundation.infrastructure.organization_store import OrganizationStore
from products.review_insight_miner.application.ports import (
    AspectDetail,
    Quote,
    ReviewSet,
    SavedAspect,
    SetInfo,
    Source,
    Status,
)
from products.review_insight_miner.domain.findings import Brief
from products.review_insight_miner.domain.mining import Mention, Sentiment
from products.review_insight_miner.domain.reviews import Review
from products.review_insight_miner.domain.summary import Aspect, Change, Direction, Month, Summary

INFO = "id, name, status, review_count, created_by, created_at"
ASPECT = "id, name, reviews, positive, negative, mixed, neutral, rating, change"
ROWS = 5000  # per INSERT, so one statement stays well below the time limit


class PostgresReviews(OrganizationStore):
    async def _new_id(self, sql: str, **values: object) -> UUID:
        row = await self._one(sql, **values)
        assert row is not None  # noqa: S101
        return row["id"]

    # Sets

    async def lock_storage(self) -> None:
        await self._one("SELECT pg_advisory_xact_lock(hashtextextended('review_miner:' || %(org)s::text, 0))")

    async def stored_reviews(self) -> int:
        row = await self._one(
            "SELECT coalesce(sum(review_count), 0)::int AS n FROM review_miner_sets WHERE org_id = %(org)s"
        )
        return row["n"] if row else 0

    async def add_set(self, name: str, actor: str, reviews: Sequence[Review]) -> UUID:
        set_id = await self._new_id(
            """INSERT INTO review_miner_sets (org_id, name, created_by, review_count, first_day, last_day)
               VALUES (%(org)s, %(name)s, %(actor)s, %(count)s, %(first)s, %(last)s) RETURNING id""",
            name=name, actor=actor, count=len(reviews), first=reviews[0].date, last=reviews[-1].date,
        )
        await self._changed(
            """INSERT INTO review_miner_reviews (org_id, set_id, position, id, day, rating, body)
               SELECT %(org)s, %(set)s, r.position, r.id, r.day, r.rating, r.body
               FROM unnest(%(ids)s::text[], %(days)s::date[], %(ratings)s::float8[], %(bodies)s::text[])
                    WITH ORDINALITY AS r (id, day, rating, body, position)""",
            set=set_id, ids=[r.id for r in reviews], days=[r.date for r in reviews],
            ratings=[r.rating for r in reviews], bodies=[r.text for r in reviews],
        )
        return set_id

    async def sets(self, before: UUID | None, limit: int) -> list[SetInfo]:
        rows = await self._all(
            f"""SELECT {INFO} FROM review_miner_sets WHERE org_id = %(org)s
                AND (%(before)s::uuid IS NULL OR id < %(before)s) ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            before=before, limit=limit,
        )
        return [SetInfo(**_with_status(r)) for r in rows]

    async def set(self, set_id: UUID) -> ReviewSet | None:
        row = await self._one(
            f"""SELECT {INFO}, first_day AS first, last_day AS last, source, run, error, without_aspect, read_count,
                       rejected, brief, ai_by
                FROM review_miner_sets WHERE org_id = %(org)s AND id = %(id)s""",  # noqa: S608
            id=set_id,
        )
        if row is None:
            return None
        values: Row = _with_status(row) | {
            "source": Source(row["source"]),
            "brief": Brief.model_validate(row["brief"]) if row["brief"] else None,
        }
        return ReviewSet(**values)

    async def delete_set(self, set_id: UUID) -> bool:
        return await self._changed("DELETE FROM review_miner_sets WHERE org_id = %(org)s AND id = %(id)s", id=set_id)

    async def reviews(self, set_id: UUID, skip: int = 0, limit: int | None = None) -> list[Review]:
        rows = await self._all(
            """SELECT id, day AS date, rating, body AS text FROM review_miner_reviews
               WHERE org_id = %(org)s AND set_id = %(set)s AND position > %(skip)s
               ORDER BY position LIMIT %(limit)s""",
            set=set_id, skip=skip, limit=limit,
        )
        return [Review(**r) for r in rows]

    # Work

    async def start(self, set_id: UUID, status: Status, actor: str) -> int | None:
        row = await self._one(
            """UPDATE review_miner_sets SET status = %(status)s, run = run + 1, error = NULL, ai_by = %(actor)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'ready' RETURNING run""",
            id=set_id, status=status.value, actor=actor,
        )
        return row["run"] if row else None

    async def _finish(self, found: ReviewSet, change: str, **values: object) -> bool:
        """Applies `change` only if the set still does the work that `found` was doing."""
        return await self._changed(
            f"""UPDATE review_miner_sets SET {change}
                WHERE org_id = %(org)s AND id = %(id)s AND run = %(run)s AND status = %(was)s
                AND read_count = %(seen)s""",  # noqa: S608
            id=found.id, run=found.run, was=found.status.value, seen=found.read_count, **values,
        )

    async def stop(self, found: ReviewSet, error: str, status: Status = Status.READY) -> bool:
        return await self._finish(found, "status = %(status)s, error = %(error)s", status=status.value, error=error)

    async def save_summary(self, found: ReviewSet, source: Source, summary: Summary, rejected: Sequence[str]) -> bool:
        if not await self._finish(
            found,
            """status = 'ready', source = %(source)s, without_aspect = %(without)s, rejected = %(rejected)s,
               brief = NULL, read_count = 0, read_mentions = '[]', read_rejected = '[]'""",
            source=source.value, without=summary.without_aspect, rejected=Jsonb(list(rejected)),
        ):
            return False
        await self._changed("DELETE FROM review_miner_aspects WHERE org_id = %(org)s AND set_id = %(id)s", id=found.id)
        for aspect in summary.aspects:  # In this order, because the ids sort by time of insertion.
            await self._add_aspect(found.id, aspect)
        return True

    async def _add_aspect(self, set_id: UUID, aspect: Aspect) -> None:
        aspect_id = await self._new_id(
            """INSERT INTO review_miner_aspects
                   (org_id, set_id, name, reviews, positive, negative, mixed, neutral, rating, change, trend)
               VALUES (%(org)s, %(set)s, %(name)s, %(reviews)s, %(positive)s, %(negative)s, %(mixed)s, %(neutral)s,
                       %(rating)s, %(change)s, %(trend)s) RETURNING id""",
            set=set_id, name=aspect.name, reviews=aspect.reviews, positive=aspect.positive, negative=aspect.negative,
            mixed=aspect.mixed, neutral=aspect.neutral, rating=aspect.rating,
            change=Jsonb(asdict(aspect.change)) if aspect.change else None,
            trend=Jsonb([asdict(m) for m in aspect.trend]),
        )
        for rows in batched(aspect.mentions, ROWS, strict=False):
            await self._changed(
                """INSERT INTO review_miner_mentions (org_id, set_id, aspect_id, review_id, sentiment, quote)
                   SELECT %(org)s, %(set)s, %(aspect)s, m.review_id, m.sentiment, m.quote
                   FROM unnest(%(reviews)s::text[], %(sentiments)s::text[], %(quotes)s::text[])
                        WITH ORDINALITY AS m (review_id, sentiment, quote, number) ORDER BY m.number""",
                set=set_id, aspect=aspect_id, reviews=[m.review_id for m in rows],
                sentiments=[m.sentiment.value for m in rows], quotes=[m.quote for m in rows],
            )

    async def save_batch(
        self, found: ReviewSet, read_count: int, mentions: Sequence[Mention], rejected: Sequence[str]
    ) -> bool:
        return await self._finish(
            found,
            """read_mentions = read_mentions || %(mentions)s, read_rejected = read_rejected || %(rejected)s,
               read_count = %(after)s""",
            after=read_count, mentions=Jsonb([asdict(m) for m in mentions]),
            rejected=Jsonb(list(rejected)),
        )

    async def batches(self, set_id: UUID) -> tuple[list[Mention], list[str]]:
        row = await self._one(
            "SELECT read_mentions, read_rejected FROM review_miner_sets WHERE org_id = %(org)s AND id = %(id)s",
            id=set_id,
        )
        if row is None:
            return [], []
        mentions = [Mention(**_with_sentiment(m)) for m in row["read_mentions"]]
        return mentions, row["read_rejected"]

    async def discard_batches(self, found: ReviewSet, rejected: Sequence[str]) -> None:
        await self._changed(
            """UPDATE review_miner_sets SET read_count = 0, read_mentions = '[]', read_rejected = '[]',
               rejected = %(rejected)s WHERE org_id = %(org)s AND id = %(id)s AND run = %(run)s""",
            id=found.id, run=found.run, rejected=Jsonb(list(rejected)),
        )

    async def save_brief(self, found: ReviewSet, brief: Brief) -> bool:
        return await self._finish(found, "status = 'ready', brief = %(brief)s", brief=Jsonb(brief.model_dump()))

    # Results

    async def aspects(self, set_id: UUID, after: UUID | None, limit: int) -> list[SavedAspect]:
        rows = await self._all(
            f"""SELECT {ASPECT} FROM review_miner_aspects WHERE org_id = %(org)s AND set_id = %(set)s
                AND (%(after)s::uuid IS NULL OR id > %(after)s) ORDER BY id LIMIT %(limit)s""",  # noqa: S608
            set=set_id, after=after, limit=limit,
        )
        return [SavedAspect(**_with_change(r)) for r in rows]

    async def aspect(self, aspect_id: UUID) -> AspectDetail | None:
        row = await self._one(
            f"SELECT {ASPECT}, trend FROM review_miner_aspects WHERE org_id = %(org)s AND id = %(id)s",  # noqa: S608
            id=aspect_id,
        )
        if row is None:
            return None
        found = await self._all(
            """SELECT sentiment, count(*) AS n FROM review_miner_mentions
               WHERE org_id = %(org)s AND aspect_id = %(id)s GROUP BY sentiment""",
            id=aspect_id,
        )
        quotes = dict.fromkeys(Sentiment, 0) | {Sentiment(r["sentiment"]): r["n"] for r in found}
        values: Row = _with_change(row) | {"trend": [Month(**m) for m in row["trend"]], "quote_counts": quotes}
        return AspectDetail(**values)

    async def quotes(
        self, aspect_id: UUID, sentiment: Sentiment | None, before: UUID | None, limit: int
    ) -> list[Quote]:
        filters = " AND m.sentiment = %(sentiment)s" if sentiment else ""
        filters += " AND m.id < %(before)s" if before else ""
        rows = await self._all(
            f"""SELECT m.id, m.review_id, r.day AS date, r.rating, m.sentiment, m.quote
                FROM review_miner_mentions m
                JOIN review_miner_reviews r ON r.set_id = m.set_id AND r.id = m.review_id AND r.org_id = %(org)s
                WHERE m.org_id = %(org)s AND m.aspect_id = %(aspect)s{filters}
                ORDER BY m.id DESC LIMIT %(limit)s""",  # noqa: S608
            aspect=aspect_id, sentiment=sentiment.value if sentiment else None, before=before, limit=limit,
        )
        return [Quote(**_with_sentiment(r)) for r in rows]

    async def cited(self, set_id: UUID, review_ids: Collection[str]) -> dict[str, tuple[str, frozenset[str]]]:
        rows = await self._all(
            """SELECT r.id, r.body, ARRAY(
                   SELECT DISTINCT a.name FROM review_miner_mentions m JOIN review_miner_aspects a ON a.id = m.aspect_id
                   WHERE m.org_id = %(org)s AND m.set_id = r.set_id AND m.review_id = r.id) AS aspects
               FROM review_miner_reviews r
               WHERE r.org_id = %(org)s AND r.set_id = %(set)s AND r.id = ANY(%(ids)s::text[])""",
            set=set_id, ids=list(review_ids),
        )
        return {r["id"]: (r["body"], frozenset(r["aspects"])) for r in rows}


def _with_status(row: Row) -> Row:
    return row | {"status": Status(row["status"])}


def _with_sentiment(row: Row) -> Row:
    return row | {"sentiment": Sentiment(row["sentiment"])}


def _with_change(row: Row) -> Row:
    change = row["change"]
    return row | {"change": Change(**change | {"direction": Direction(change["direction"])}) if change else None}


@dataclass(frozen=True)
class ReviewSession:
    store: PostgresReviews
    jobs: PostgresJobs


class PostgresReviewUnits:
    def __init__(self, database: Database):
        self._database = database

    @asynccontextmanager
    async def __call__(self, org_id: UUID) -> AsyncIterator[ReviewSession]:
        async with self._database.transaction(org_id) as connection:
            yield ReviewSession(PostgresReviews(connection, org_id), PostgresJobs(connection))
