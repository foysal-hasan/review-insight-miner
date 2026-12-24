"""Adding review sets, and the background job that counts what they say."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from uuid import UUID

from foundation.domain.errors import InvalidInput, LimitReached, NotFound
from foundation.domain.plans import PLANS
from products.review_insight_miner.domain.mining import Lexicon, Sentiment, extract
from products.review_insight_miner.domain.reviews import Review, check_reviews, read_reviews
from products.review_insight_miner.domain.summary import Summary, summarise

from .ports import AspectDetail, Quote, ReviewSet, ReviewUnits, SavedAspect, SetInfo, Source, Status

ANALYSE_JOB = "review_miner.analyse"
MAX_NAME = 100
GAVE_UP = "The app failed while analysing these reviews. Delete this set and add the reviews again."


class Sets:
    def __init__(self, units: ReviewUnits, lexicon: Lexicon):
        self._units, self._lexicon = units, lexicon

    async def add(self, org_id: UUID, actor: str, name: str, reviews: Sequence[Review]) -> ReviewSet:
        reviews = check_reviews(reviews)
        name = name.strip() or "Untitled"
        if len(name) > MAX_NAME or "\x00" in name:
            raise InvalidInput(f"Use a name of at most {MAX_NAME} characters.")
        async with self._units(org_id) as unit:
            await unit.store.lock_storage()
            limit = PLANS[await unit.store.plan()].storage_items
            if await unit.store.stored_reviews() + len(reviews) > limit:
                raise LimitReached(f"Your plan stores {limit:,} reviews. Delete a set or upgrade.")
            set_id = await unit.store.add_set(name, actor, reviews)
            await unit.jobs.add(ANALYSE_JOB, {"set_id": str(set_id), "run": 1}, org_id)
        return await self.get(org_id, set_id)

    async def add_csv(self, org_id: UUID, actor: str, name: str, data: bytes) -> ReviewSet:
        return await self.add(org_id, actor, name, await asyncio.to_thread(read_reviews, data))

    async def list(self, org_id: UUID, before: UUID | None, limit: int) -> list[SetInfo]:
        async with self._units(org_id) as unit:
            return await unit.store.sets(before, limit)

    async def get(self, org_id: UUID, set_id: UUID) -> ReviewSet:
        async with self._units(org_id) as unit:
            found = await unit.store.set(set_id)
        if found is None:
            raise NotFound("There is no such review set.")
        return found

    async def delete(self, org_id: UUID, set_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete_set(set_id):
                raise NotFound("There is no such review set.")

    async def aspects(self, org_id: UUID, set_id: UUID, after: UUID | None, limit: int) -> Sequence[SavedAspect]:
        await self.get(org_id, set_id)
        async with self._units(org_id) as unit:
            return await unit.store.aspects(set_id, after, limit)

    async def aspect(self, org_id: UUID, aspect_id: UUID) -> AspectDetail:
        async with self._units(org_id) as unit:
            aspect = await unit.store.aspect(aspect_id)
        if aspect is None:
            raise NotFound("There is no such aspect. The reviews may have been read again.")
        return aspect

    async def quotes(
        self, org_id: UUID, aspect_id: UUID, sentiment: Sentiment | None, before: UUID | None, limit: int
    ) -> Sequence[Quote]:
        await self.aspect(org_id, aspect_id)
        async with self._units(org_id) as unit:
            return await unit.store.quotes(aspect_id, sentiment, before, limit)

    async def analyse(self, org_id: UUID, set_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            found = await unit.store.set(set_id)
            if found is None or found.status is not Status.ANALYSING or found.run != run:
                return
            reviews = await unit.store.reviews(set_id)
        try:
            summary = await asyncio.to_thread(self._summarise, reviews)
        except InvalidInput as e:
            async with self._units(org_id) as unit:
                await unit.store.stop(found, e.message, Status.FAILED)
            return
        async with self._units(org_id) as unit:
            await unit.store.save_summary(found, Source.RULES, summary, [])

    async def give_up(self, org_id: UUID, set_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            found = await unit.store.set(set_id)
            if found and found.status is Status.ANALYSING and found.run == run:
                await unit.store.stop(found, GAVE_UP, Status.FAILED)

    def _summarise(self, reviews: Sequence[Review]) -> Summary:
        return summarise(reviews, extract(reviews, self._lexicon))
