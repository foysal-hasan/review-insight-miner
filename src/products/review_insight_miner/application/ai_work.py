"""The two AI tasks: reading the reviews again, and writing findings. A set does one of them at a time."""

from __future__ import annotations

import asyncio
from uuid import UUID

from foundation.application.ports import LanguageModel
from foundation.domain.errors import Conflict, InvalidInput, LimitReached, NotFound, Unavailable
from products.review_insight_miner.domain import findings, reading
from products.review_insight_miner.domain.mining import Lexicon, Sentiment
from products.review_insight_miner.domain.summary import summarise

from .ports import ReviewSet, ReviewUnits, Source, Status

PRODUCT = "review-insight-miner"
READ_JOB = "review_miner.read"
WRITE_JOB = "review_miner.write"
NOTHING_VERIFIED = "No opinion from the AI could be verified. The earlier results are unchanged."


class AiWork:
    def __init__(self, units: ReviewUnits, model: LanguageModel, lexicon: Lexicon):
        self._units, self._model, self._known = units, model, tuple(lexicon.aspects)

    async def start_reading(self, org_id: UUID, set_id: UUID, actor: str) -> ReviewSet:
        """Continues after the last batch if an earlier reading stopped."""
        found = await self._get(org_id, set_id)
        if found.review_count > reading.MAX_AI_REVIEWS:
            raise InvalidInput(f"The AI reads at most {reading.MAX_AI_REVIEWS} reviews per set.")
        return await self._start(org_id, set_id, Status.READING, actor)

    async def start_writing(self, org_id: UUID, set_id: UUID, actor: str) -> ReviewSet:
        await self._get(org_id, set_id)
        return await self._start(org_id, set_id, Status.WRITING, actor)

    async def read(self, org_id: UUID, set_id: UUID, run: int, skip: int) -> None:
        """Reads one batch per job, because all of them can take longer than a job may."""
        async with self._units(org_id) as unit:
            found = await unit.store.set(set_id)
            if found is None or found.status is not Status.READING or (found.run, found.read_count) != (run, skip):
                return
            batch = await unit.store.reviews(set_id, skip, reading.BATCH)
            plan = await unit.store.plan()
        if not batch:
            await self._finish_reading(org_id, found)
            return
        try:
            answer = await self._model.structured(
                org_id=org_id, plan=plan, product=PRODUCT, system=reading.INSTRUCTIONS,
                prompt=reading.build_prompt(batch, self._known), schema=reading.Opinions,
            )
        except (LimitReached, Unavailable) as e:
            await self._stop(org_id, found, e.message)
            return
        mentions, rejected = reading.check(answer, batch, self._known)
        done = skip + len(batch)
        async with self._units(org_id) as unit:
            if await unit.store.save_batch(found, done, mentions, rejected):
                await unit.jobs.add(READ_JOB, {"set_id": str(set_id), "run": run, "skip": done}, org_id)

    async def write(self, org_id: UUID, set_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            found = await unit.store.set(set_id)
            if found is None or found.status is not Status.WRITING or found.run != run:
                return
            aspects = await unit.store.aspects(set_id, None, findings.MAX_ASPECTS)
            # The newest quotes of each kind, so one kind cannot crowd out the other.
            quotes = [
                [
                    findings.QuotedReview(q.review_id, q.sentiment, q.quote)
                    for kind in (Sentiment.NEGATIVE, Sentiment.POSITIVE)
                    for q in await unit.store.quotes(a.id, kind, None, findings.QUOTES_PER_KIND)
                ]
                for a in aspects
            ]
            plan = await unit.store.plan()
        try:
            answer = await self._model.structured(
                org_id=org_id, plan=plan, product=PRODUCT, system=findings.INSTRUCTIONS,
                prompt=findings.build_prompt(list(zip(aspects, quotes, strict=True))), schema=findings.Findings,
            )
        except (LimitReached, Unavailable) as e:
            await self._stop(org_id, found, e.message)
            return
        async with self._units(org_id) as unit:
            cited = await unit.store.cited(set_id, {e.review_id for f in answer.findings for e in f.evidence})
            await unit.store.save_brief(found, findings.check(answer, aspects, cited))

    async def give_up(self, org_id: UUID, set_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            found = await unit.store.set(set_id)
        if found and found.run == run and found.status in (Status.READING, Status.WRITING):
            await self._stop(org_id, found, "The app failed during the AI's work.")

    async def _start(self, org_id: UUID, set_id: UUID, status: Status, actor: str) -> ReviewSet:
        async with self._units(org_id) as unit:
            run = await unit.store.start(set_id, status, actor)
            if run is None:
                raise Conflict("This set is being worked on already. Wait until that is done.")
            started = await unit.store.set(set_id)
            assert started is not None  # noqa: S101
            job: dict[str, object] = {"set_id": str(set_id), "run": run}
            if status is Status.READING:
                await unit.jobs.add(READ_JOB, job | {"skip": started.read_count}, org_id)
            else:
                await unit.jobs.add(WRITE_JOB, job, org_id)
        return started

    async def _finish_reading(self, org_id: UUID, found: ReviewSet) -> None:
        async with self._units(org_id) as unit:
            mentions, rejected = await unit.store.batches(found.id)
            reviews = await unit.store.reviews(found.id)
        if mentions:
            summary = await asyncio.to_thread(summarise, reviews, mentions)
            async with self._units(org_id) as unit:
                await unit.store.save_summary(found, Source.AI, summary, rejected)
            return
        async with self._units(org_id) as unit:
            if await unit.store.stop(found, NOTHING_VERIFIED):
                await unit.store.discard_batches(found, rejected)

    async def _get(self, org_id: UUID, set_id: UUID) -> ReviewSet:
        async with self._units(org_id) as unit:
            found = await unit.store.set(set_id)
        if found is None:
            raise NotFound("There is no such review set.")
        return found

    async def _stop(self, org_id: UUID, found: ReviewSet, error: str) -> None:
        async with self._units(org_id) as unit:
            await unit.store.stop(found, error)
