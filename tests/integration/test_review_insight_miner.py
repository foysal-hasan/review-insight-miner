import asyncio
import json
from typing import Any

import httpx
import pytest

from foundation.domain.errors import LimitReached, Unavailable
from foundation.infrastructure.jobs import MAX_ATTEMPTS
from products.review_insight_miner.application import sets
from products.review_insight_miner.domain import mining, reading
from tests.conftest import World

pytestmark = [pytest.mark.anyio, pytest.mark.integration]
BASE = "/api/v1/review-insight-miner"
TABLES = ("sets", "reviews", "aspects", "mentions")
QUOTE = {"review_id": "R-043", "quote": "Battery is useless now"}
FINDINGS = {"findings": [
    {"aspect": "battery", "claim": "Buyers say the battery got worse.", "evidence": [QUOTE], "next_step": "Look."},
    {"aspect": "battery", "claim": "80% dislike it.", "evidence": [QUOTE], "next_step": "x"},
]}
NOTHING = {"opinions": []}
BAD = {"opinions": [{"review_id": "R-001", "aspect": "battery", "sentiment": "negative", "quote": "it exploded"}]}
GOOD = {"opinions": [{
    "review_id": "R-047", "aspect": "patience", "sentiment": "negative", "quote": "another afternoon of pairing",
}]}


async def analysed(world: World, client: httpx.AsyncClient) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    made = await client.post(f"{BASE}/sets/sample")
    assert made.status_code == 202 and made.json()["status"] == "analysing"
    await world.work()
    url = f"{BASE}/sets/{made.json()['id']}"
    return url, (await client.get(url)).json(), (await client.get(f"{url}/aspects")).json()


async def after(world: World, client: httpx.AsyncClient, url: str, task: str) -> dict[str, Any]:
    assert (await client.post(f"{url}/{task}")).status_code == 202
    await world.work()
    return (await client.get(url)).json()


async def test_from_reviews_to_findings(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url, found, aspects = await analysed(world, client)
    assert (found["status"], found["source"], found["review_count"]) == ("ready", "rules", 48)
    assert (found["first"], found["last"]) == ("2026-01-04", "2026-06-27")
    battery = aspects[0]
    assert (battery["name"], battery["negative"], battery["change"]["direction"]) == ("battery", 13, "worse")
    detail = (await client.get(f"{BASE}/aspects/{battery['id']}")).json()
    assert len(detail["trend"]) == 6 and sum(m["negative"] for m in detail["trend"]) == 13
    quotes_url = f"{BASE}/aspects/{battery['id']}/quotes"
    first = (await client.get(f"{quotes_url}?sentiment=negative&limit=5")).json()
    rest = (await client.get(f"{quotes_url}?sentiment=negative&limit=100&before={first[-1]['id']}")).json()
    days = [q["date"] for q in first + rest]
    assert days == sorted(days, reverse=True) and len(days) == detail["quote_counts"]["negative"]

    world.model.answers = [FINDINGS]
    found = await after(world, client, url, "brief")
    assert [f["claim"] for f in found["brief"]["findings"]] == ["Buyers say the battery got worse."]
    assert found["brief"]["findings"][0]["counts"]["negative"] == 13 and len(found["brief"]["rejected"]) == 1
    assert found["ai_by"] == "sam@example.com"


async def test_ai_reading_replaces_the_results_with_verified_opinions(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url, _, _ = await analysed(world, client)
    world.model.answers = [FINDINGS]
    await after(world, client, url, "brief")
    world.model.answers = [BAD, GOOD]  # Two batches: 48 reviews.
    found = await after(world, client, url, "ai-read")
    assert (found["status"], found["source"], found["brief"], found["read_count"]) == ("ready", "ai", None, 0)
    assert len(found["rejected"]) == 1 and found["without_aspect"] == 47
    aspects = (await client.get(f"{url}/aspects")).json()
    assert [a["name"] for a in aspects] == ["patience"]


async def test_an_interrupted_reading_continues_without_paying_twice(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url, _, before = await analysed(world, client)
    world.model.answers = [NOTHING, Unavailable("The AI service is busy.")]
    found = await after(world, client, url, "ai-read")
    assert (found["status"], found["source"], found["read_count"]) == ("ready", "rules", 25)
    assert found["error"] == "The AI service is busy."
    assert (await client.get(f"{url}/aspects")).json() == before
    world.model.answers, world.model.prompts = [GOOD], []
    found = await after(world, client, url, "ai-read")
    assert found["source"] == "ai" and found["error"] is None and len(world.model.prompts) == 1
    sent = json.loads(world.model.prompts[0].split("\n")[1])["reviews"]
    assert len(sent) == 23 and sent[-1]["review_id"] == "R-048"


async def test_an_unverified_reading_changes_nothing(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url, _, before = await analysed(world, client)
    world.model.answers = [BAD, NOTHING]
    found = await after(world, client, url, "ai-read")
    assert found["source"] == "rules" and "could be verified" in found["error"] and found["read_count"] == 0
    assert len(found["rejected"]) == 1 and (await client.get(f"{url}/aspects")).json() == before


async def test_without_ai_the_counts_still_work(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url, _, _ = await analysed(world, client)
    for task in ("brief", "ai-read"):
        found = await after(world, client, url, task)
        assert found["status"] == "ready" and "not switched on" in found["error"]
    world.model.answers = [FINDINGS, LimitReached("Your AI budget is used up.")]
    await after(world, client, url, "brief")
    found = await after(world, client, url, "brief")
    assert found["brief"]["findings"] and found["error"] == "Your AI budget is used up."


async def test_only_one_ai_task_runs_at_a_time(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    url, _, _ = await analysed(world, client)
    answers = await asyncio.gather(*(client.post(f"{url}/{t}") for t in ("brief", "ai-read", "brief", "ai-read")))
    assert sorted(r.status_code for r in answers) == [202, 409, 409, 409]


async def test_customers_cannot_reach_each_other(world: World) -> None:
    ann, bob = await world.sign_up("ann@example.com", "A"), await world.sign_up("bob@example.com", "B")
    url, _, aspects = await analysed(world, ann)
    aspect = f"{BASE}/aspects/{aspects[0]['id']}"
    attempts = [
        bob.get(url), bob.delete(url), bob.get(f"{url}/aspects"), bob.post(f"{url}/ai-read"), bob.post(f"{url}/brief"),
        bob.get(aspect), bob.get(f"{aspect}/quotes"),
    ]
    assert [r.status_code for r in await asyncio.gather(*attempts)] == [404] * len(attempts)
    assert (await bob.get(f"{BASE}/sets")).json() == []


async def test_the_database_itself_separates_customers(world: World) -> None:
    await analysed(world, await world.sign_up("sam@example.com"))
    async with world.services.database.transaction() as db:
        org = (await (await db.execute("SELECT id FROM organizations")).fetchone())["id"]
    for org_id, expected in ((None, False), (org, True)):
        async with world.services.database.transaction(org_id) as db:
            for table in TABLES:
                row = await (await db.execute(f"SELECT count(*) AS n FROM review_miner_{table}")).fetchone()
                assert bool(row["n"]) is expected, table


async def test_plan_limits_stored_reviews_even_in_parallel(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    body = {"reviews": [{"id": str(i), "date": "2026-05-01", "text": "Great battery"} for i in range(250)]}
    answers = await asyncio.gather(*(client.post(f"{BASE}/sets", json=body) for _ in range(4)))
    assert sorted(r.status_code for r in answers) == [202, 202, 402, 402]
    first = (await client.get(f"{BASE}/sets?limit=1")).json()
    second = (await client.get(f"{BASE}/sets?limit=1&before={first[0]['id']}")).json()
    assert first[0]["id"] > second[0]["id"]
    assert (await client.delete(f"{BASE}/sets/{first[0]['id']}")).status_code == 204
    assert (await client.post(f"{BASE}/sets", json=body)).status_code == 202


async def test_bad_input(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    for data in (b"a\n1\n", b"\xff\xfe\x00", b"date,text\n2026-13-01,hi\n"):
        assert (await client.post(f"{BASE}/sets/csv", files={"reviews": ("r.csv", data)})).status_code == 422
    good = {"id": "1", "date": "2026-05-01", "text": "Great battery"}
    for reviews in ([good, good], [good | {"rating": 9}], [good | {"text": "a\x00b"}], [good | {"text": "  "}], []):
        assert (await client.post(f"{BASE}/sets", json={"reviews": reviews})).status_code == 422
    made = await client.post(f"{BASE}/sets", json={"name": "May", "reviews": [good]})
    assert made.status_code == 202 and made.json()["name"] == "May"
    assert (await client.post(f"{BASE}/sets/{made.json()['id']}/brief")).status_code == 409


async def test_the_ai_reads_only_small_sets(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    url, _, _ = await analysed(world, client)
    monkeypatch.setattr(reading, "MAX_AI_REVIEWS", 47)
    refused = await client.post(f"{url}/ai-read")
    assert refused.status_code == 422 and "at most 47" in refused.json()["message"]


async def test_failures_are_reported(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    url, _, _ = await analysed(world, client)
    monkeypatch.setattr(mining, "MAX_MENTIONS", 1)
    _, crowded, _ = await analysed(world, client)
    assert crowded["status"] == "failed" and "Split them" in crowded["error"]

    def broken(*_: Any) -> None:
        raise RuntimeError("bug")

    monkeypatch.setattr(sets, "extract", broken)
    made = (await client.post(f"{BASE}/sets/sample")).json()
    world.model.answers = [RuntimeError("bug")] * MAX_ATTEMPTS
    await client.post(f"{url}/brief")
    for _ in range(MAX_ATTEMPTS):
        await world.work()
        async with world.services.database.transaction() as db:
            await db.execute("UPDATE jobs SET run_at = now() WHERE failed_at IS NULL")
    failed = (await client.get(f"{BASE}/sets/{made['id']}")).json()
    assert failed["status"] == "failed" and "app failed" in failed["error"]
    found = (await client.get(url)).json()
    assert found["status"] == "ready" and "app failed" in found["error"]
