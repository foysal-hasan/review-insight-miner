import time
from datetime import date

import pytest

from foundation.domain.errors import InvalidInput
from products.review_insight_miner.domain import findings, mining, reading
from products.review_insight_miner.domain.mining import Lexicon, Sentiment, clauses, extract
from products.review_insight_miner.domain.reviews import Review, check_reviews, months, read_reviews
from products.review_insight_miner.domain.summary import Direction, fisher, summarise
from products.review_insight_miner.module import DATA, load_lexicon

WORDS: Lexicon = load_lexicon()
SAMPLE = read_reviews((DATA / "sample_reviews.csv").read_bytes())


def review(text: str, key: str = "1", day: str = "2026-01-05", rating: float | None = None) -> Review:
    return Review(key, date.fromisoformat(day), rating, text)


@pytest.mark.parametrize(("text", "expected"), [
    ("Great sound but the battery is terrible.", {"sound": "positive", "battery": "negative"}),
    ("The battery is great and the app crashes.", {"battery": "positive", "app": "negative"}),
    ("The battery is not bad at all", {"battery": "positive"}),
    ("Support wasn\u2019t helpful", {"support": "negative"}),
    ("Not only great sound but a solid hinge", {"sound": "positive", "build": "positive"}),
    ("It has a battery.", {"battery": "neutral"}),
    ("Happy application day", {}),
])
def test_aspects_and_sentiment(text: str, expected: dict[str, str]) -> None:
    assert {m.aspect: m.sentiment for m in extract([review(text)], WORDS)} == expected


def test_quotes_are_exact_slices() -> None:
    for r in SAMPLE:
        assert all(c in r.text for c in clauses(r.text, WORDS))


def test_long_runs_of_spaces_stay_fast() -> None:
    started = time.process_time()
    assert clauses("Great battery" + " " * 19_000 + "but bad app", WORDS) == ["Great battery", "but bad app"]
    assert time.process_time() - started < 0.5


def test_a_mixed_review_counts_once() -> None:
    r = review("Battery is great. Later the battery died.")
    [a] = summarise([r], extract([r], WORDS)).aspects
    assert (a.reviews, a.mixed, a.positive, a.negative) == (1, 1, 0, 0)


def test_trends_in_the_sample() -> None:
    summary = summarise(SAMPLE, extract(SAMPLE, WORDS))
    aspects = {a.name: a for a in summary.aspects}
    battery, sound = aspects["battery"], aspects["sound"]
    assert (battery.reviews, battery.positive, battery.negative) == (22, 9, 13)
    assert battery.change and battery.change.direction is Direction.WORSE and battery.change.since == "2026-04"
    assert sound.change and sound.change.direction is Direction.STEADY
    assert aspects["price"].change is None


def test_fisher_matches_known_values_and_handles_large_counts() -> None:
    assert fisher(1, 9, 11, 3) == pytest.approx(0.002759, abs=1e-6)
    assert fisher(0, 5, 0, 5) == pytest.approx(1)
    started = time.process_time()
    assert fisher(5000, 5000, 5000, 5000) == pytest.approx(1)
    assert time.process_time() - started < 1


def test_months_include_empty_ones() -> None:
    assert months(date(2025, 11, 30), date(2026, 2, 1)) == ["2025-11", "2025-12", "2026-01", "2026-02"]


@pytest.mark.parametrize("data", [
    b"text\nhi\n", b"date,text\n", b"date,text\n31/05/2026,hi\n", b"date,rating,text\n2026-01-01,9,hi\n", b"",
    b"date,rating,text\n2026-01-01,nan,hi\n", b"id,date,text\n1,2026-01-01,a\n1,2026-01-01,b\n",
    b"date,text\n2026-01-01,a\x00b\n", b"date,text\n2026-01-01,\xff\n", b"date,text\n2026-01-01," + b"x" * 20_001,
    b"date,text\n0001-01-01,a\n9999-12-31,b\n",
])
def test_bad_csv(data: bytes) -> None:
    with pytest.raises(InvalidInput):
        read_reviews(data)


def test_an_unnamed_first_column_is_not_a_rating() -> None:
    """Spreadsheet exports often start with an unnamed row number."""
    rows = b"".join(b"%d,2026-01-01,Great battery\n" % n for n in range(8))
    reviews = read_reviews(b",date,text\n" + rows)
    assert {r.rating for r in reviews} == {None} and reviews[0].id == "R1"


def test_too_many_opinions_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mining, "MAX_MENTIONS", 10)
    with pytest.raises(InvalidInput):
        extract([review("app. " * 11)], WORDS)


def test_ai_reading_keeps_only_real_quotes() -> None:
    answer = reading.Opinions.model_validate({"opinions": [
        {"review_id": "R-047", "aspect": "Connection", "sentiment": "negative", "quote": "another afternoon of"},
        {"review_id": "R-047", "aspect": "battery", "sentiment": "negative", "quote": "the battery exploded"},
        {"review_id": "R-999", "aspect": "battery", "sentiment": "negative", "quote": "battery"},
        {"review_id": "R-001", "aspect": "<b>1</b>", "sentiment": "positive", "quote": "Very happy"},
    ]})
    kept, rejected = reading.check(answer, SAMPLE, WORDS.aspects)
    assert [(m.review_id, m.aspect, m.sentiment) for m in kept] == [("R-047", "connection", Sentiment.NEGATIVE)]
    assert sum("not found" in r for r in rejected) == 2 and sum("not usable" in r for r in rejected) == 1


def test_findings_are_checked_and_counts_come_from_code() -> None:
    aspects = summarise(SAMPLE, extract(SAMPLE, WORDS)).aspects
    quote = {"review_id": "R-043", "quote": "Battery is useless now"}
    invented = {"review_id": "R-043", "quote": "never seen"}
    answer = findings.Findings.model_validate({"findings": [
        {"aspect": aspect, "claim": claim, "evidence": evidence, "next_step": "Check the update."}
        for aspect, claim, evidence in (
            ("battery", "Buyers say the battery got worse.", [quote, invented]),
            ("battery", "80% dislike the battery.", [quote]),
            ("battery", "Invented.", [invented]),
            ("sound", "Quote about something else.", [quote]),
            ("smell", "Unknown.", [quote]),
        )
    ]})
    text = next(r.text for r in SAMPLE if r.id == "R-043")
    brief = findings.check(answer, aspects, {"R-043": (text, frozenset({"battery", "support"}))})
    assert [f.dropped_quotes for f in brief.findings] == [1] and brief.findings[0].counts.negative == 13
    assert len(brief.rejected) == 4


def test_reviews_are_put_in_order_of_date() -> None:
    found = check_reviews([review("b", "2", "2026-02-01"), review("a", "1", "2026-01-01")])
    assert [r.id for r in found] == ["1", "2"]


def test_more_aspects_need_stronger_evidence() -> None:
    """One aspect with p = 0.03 is a change. The same aspect among nine others can be chance."""
    days = [f"2026-0{1 + 5 * (i >= 10)}-05" for i in range(20)]
    reviews = [review("x", str(i), day) for i, day in enumerate(days)]
    bad = {"battery": {8, *range(10, 17)}}
    names = ["battery", *(f"other {n}" for n in range(9))]
    mentions = {
        name: [
            mining.Mention(str(i), name, Sentiment.NEGATIVE if i in bad.get(name, ()) else Sentiment.POSITIVE, "x")
            for i in range(20)
        ]
        for name in names
    }
    [alone] = summarise(reviews, mentions["battery"]).aspects
    everything = summarise(reviews, [m for found in mentions.values() for m in found])
    among = next(a for a in everything.aspects if a.name == "battery")
    assert alone.change and among.change and 0.005 < alone.change.p == among.change.p < 0.05
    assert (alone.change.direction, among.change.direction) == (Direction.WORSE, Direction.STEADY)


def test_a_very_small_p_is_not_reported_as_zero() -> None:
    battery = summarise(SAMPLE, extract(SAMPLE, WORDS)).aspects[0]
    assert battery.change and 0 < battery.change.p < 0.0001
