"""HTTP routes. They translate between JSON and the use cases, and nothing else."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, UploadFile

from foundation.api.dependencies import PrincipalDep
from products.review_insight_miner.application.ai_work import AiWork
from products.review_insight_miner.application.sets import Sets
from products.review_insight_miner.domain.mining import Sentiment

from .schemas import AspectDetailOut, AspectOut, QuoteOut, SetIn, SetInfoOut, SetOut

Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[UUID | None, Query(description="Return items older than this id")]
After = Annotated[UUID | None, Query(description="Return items that follow this id")]


def build_router(sets: Sets, ai: AiWork, sample: bytes) -> APIRouter:
    router = APIRouter(tags=["Review insight miner"])

    @router.get("/sets")
    async def list_sets(who: PrincipalDep, before: Before = None, limit: Limit = 50) -> list[SetInfoOut]:
        """Your review sets, newest first."""
        return [SetInfoOut.model_validate(s) for s in await sets.list(who.org_id, before, limit)]

    @router.post("/sets", status_code=202)
    async def add_set(body: SetIn, who: PrincipalDep) -> SetOut:
        """Add reviews. The analysis runs in the background. Read the set until its status is no longer `analysing`."""
        reviews = [r.review() for r in body.reviews]
        return SetOut.model_validate(await sets.add(who.org_id, who.actor, body.name, reviews))

    @router.post("/sets/csv", status_code=202)
    async def add_csv(
        reviews: Annotated[UploadFile, File(description="Columns: date and text, optionally id and rating")],
        who: PrincipalDep,
        name: Annotated[str, Form(max_length=100)] = "Untitled",
    ) -> SetOut:
        """A UTF-8 CSV file of up to 5 MB."""
        return SetOut.model_validate(await sets.add_csv(who.org_id, who.actor, name, await reviews.read()))

    @router.post("/sets/sample", status_code=202)
    async def add_sample(who: PrincipalDep) -> SetOut:
        """Invented reviews of earbuds, to try the product with."""
        return SetOut.model_validate(await sets.add_csv(who.org_id, who.actor, "Example earbuds", sample))

    @router.get("/sets/{set_id}")
    async def get_set(set_id: UUID, who: PrincipalDep) -> SetOut:
        """The status of a set, its period and AI findings."""
        return SetOut.model_validate(await sets.get(who.org_id, set_id))

    @router.delete("/sets/{set_id}", status_code=204)
    async def delete_set(set_id: UUID, who: PrincipalDep) -> None:
        """Delete a set with its reviews, counts, quotes and findings."""
        await sets.delete(who.org_id, set_id)

    @router.post("/sets/{set_id}/ai-read", status_code=202)
    async def ai_read(set_id: UUID, who: PrincipalDep) -> SetOut:
        """The AI replaces the word lists' opinions. Only verified quotes are kept. Up to 500 reviews."""
        return SetOut.model_validate(await ai.start_reading(who.org_id, set_id, who.actor))

    @router.post("/sets/{set_id}/brief", status_code=202)
    async def write_brief(set_id: UUID, who: PrincipalDep) -> SetOut:
        """The AI writes up to five findings. Claims without a verified quote are rejected."""
        return SetOut.model_validate(await ai.start_writing(who.org_id, set_id, who.actor))

    @router.get("/sets/{set_id}/aspects")
    async def list_aspects(set_id: UUID, who: PrincipalDep, after: After = None, limit: Limit = 50) -> list[AspectOut]:
        """Aspects of a set, most mentioned first."""
        return [AspectOut.model_validate(a) for a in await sets.aspects(who.org_id, set_id, after, limit)]

    @router.get("/aspects/{aspect_id}")
    async def get_aspect(aspect_id: UUID, who: PrincipalDep) -> AspectDetailOut:
        """An aspect with its counts by month, and the number of quotes of each kind."""
        return AspectDetailOut.model_validate(await sets.aspect(who.org_id, aspect_id))

    @router.get("/aspects/{aspect_id}/quotes")
    async def list_quotes(
        aspect_id: UUID,
        who: PrincipalDep,
        sentiment: Sentiment | None = None,
        before: Before = None,
        limit: Limit = 50,
    ) -> list[QuoteOut]:
        """Quotes of an aspect, newest review first."""
        found = await sets.quotes(who.org_id, aspect_id, sentiment, before, limit)
        return [QuoteOut.model_validate(q) for q in found]

    return router
