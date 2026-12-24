"""Connects the review miner's parts and hands them to the service."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from foundation.infrastructure.jobs import Job
from foundation.services import ProductModule, Services

from .api.routes import build_router
from .application.ai_work import PRODUCT, READ_JOB, WRITE_JOB, AiWork
from .application.sets import ANALYSE_JOB, Sets
from .domain.mining import Lexicon
from .infrastructure.store import PostgresReviewUnits

DATA = Path(__file__).parent / "data"


def load_lexicon() -> Lexicon:
    return Lexicon(json.loads((DATA / "lexicon.json").read_text(encoding="utf-8")))


def create(services: Services) -> ProductModule:
    units, lexicon = PostgresReviewUnits(services.database), load_lexicon()
    sets, ai = Sets(units, lexicon), AiWork(units, services.model, lexicon)

    async def analyse(job: Job) -> None:
        await sets.analyse(*_target(job))

    async def give_up_analysis(job: Job) -> None:
        await sets.give_up(*_target(job))

    async def read(job: Job) -> None:
        await ai.read(*_target(job), job.payload["skip"])

    async def write(job: Job) -> None:
        await ai.write(*_target(job))

    async def give_up_ai(job: Job) -> None:
        await ai.give_up(*_target(job))

    return ProductModule(
        slug=PRODUCT,
        name="Review insight miner",
        summary="Turn product reviews into praise and complaints per aspect, with the quotes behind every number.",
        router=build_router(sets, ai, (DATA / "sample_reviews.csv").read_bytes()),
        jobs={ANALYSE_JOB: analyse, READ_JOB: read, WRITE_JOB: write},
        failed_jobs={ANALYSE_JOB: give_up_analysis, READ_JOB: give_up_ai, WRITE_JOB: give_up_ai},
    )


def _target(job: Job) -> tuple[UUID, UUID, int]:
    if job.org_id is None:
        raise ValueError(f"{job.kind} needs an organization")
    return job.org_id, UUID(job.payload["set_id"]), job.payload["run"]
