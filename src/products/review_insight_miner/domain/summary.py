"""Counts and trends per aspect."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from .mining import Mention, Sentiment
from .reviews import Review, month_of, months

MIN_SIDE = 5  # opinions needed in each half before a change is reported
LIKELY = 0.05  # divided by the number of aspects compared, or many aspects would bring false alarms
MIXED = "mixed"


class Direction(StrEnum):
    STEADY = "steady"
    WORSE = "worse"
    BETTER = "better"


@dataclass(frozen=True)
class Month:
    month: str
    positive: int
    negative: int
    reviews: int


@dataclass(frozen=True)
class Change:
    since: str
    before: float  # share of complaints
    after: float
    before_n: int
    after_n: int
    p: float
    direction: Direction


@dataclass(frozen=True)
class AspectCounts:
    name: str
    reviews: int
    positive: int
    negative: int
    mixed: int
    neutral: int
    rating: float | None
    change: Change | None


@dataclass(frozen=True)
class Aspect(AspectCounts):
    trend: Sequence[Month]
    mentions: Sequence[Mention]  # oldest review first


@dataclass(frozen=True)
class Summary:
    aspects: Sequence[Aspect]
    without_aspect: int


def fisher(a: int, b: int, c: int, d: int) -> float:
    """Two-sided Fisher exact test for the table [[a, b], [c, d]]. Logarithms keep it fast for large counts."""
    row, col, n = a + b, a + c, a + b + c + d

    def choose(total: int, picked: int) -> float:
        return math.lgamma(total + 1) - math.lgamma(picked + 1) - math.lgamma(total - picked + 1)

    def chance(x: int) -> float:
        return math.exp(choose(row, x) + choose(n - row, col - x) - choose(n, col))

    limit = chance(a) * (1 + 1e-7)
    possible = range(max(0, col - (n - row)), min(row, col) + 1)
    return min(1.0, math.fsum(p for p in map(chance, possible) if p <= limit))


def summarise(reviews: Sequence[Review], mentions: Iterable[Mention]) -> Summary:
    """Counts reviews, not mentions, so one long complaint counts once. `reviews` are in order of date."""
    periods, place = months(reviews[0].date, reviews[-1].date), {r.id: i for i, r in enumerate(reviews)}
    grouped: defaultdict[str, defaultdict[str, list[Mention]]] = defaultdict(lambda: defaultdict(list))
    for m in sorted(mentions, key=lambda m: place[m.review_id]):
        grouped[m.aspect][m.review_id].append(m)
    aspects = [
        _aspect(name, [(reviews[place[i]], found) for i, found in per_review.items()], periods)
        for name, per_review in grouped.items()
    ]
    compared = sum(a.change is not None for a in aspects)
    aspects = [replace(a, change=replace(a.change, direction=_direction(a.change, compared))) if a.change else a
               for a in aspects]
    covered = {review_id for per_review in grouped.values() for review_id in per_review}
    return Summary(sorted(aspects, key=lambda a: (-a.reviews, a.name)), len(reviews) - len(covered))


def _aspect(name: str, found: Sequence[tuple[Review, Sequence[Mention]]], periods: Sequence[str]) -> Aspect:
    verdicts = [(month_of(review.date), _verdict(mentions)) for review, mentions in found]
    totals, by_month = Counter(v for _, v in verdicts), Counter(verdicts)
    reviews = Counter(month for month, _ in verdicts)
    trend = [
        Month(p, by_month[p, Sentiment.POSITIVE], by_month[p, Sentiment.NEGATIVE], reviews[p]) for p in periods
    ]
    ratings = [review.rating for review, _ in found if review.rating is not None]
    return Aspect(
        name=name,
        reviews=len(found),
        positive=totals[Sentiment.POSITIVE],
        negative=totals[Sentiment.NEGATIVE],
        mixed=totals[MIXED],
        neutral=totals[Sentiment.NEUTRAL],
        rating=round(sum(ratings) / len(ratings), 2) if ratings else None,
        trend=trend,
        change=_change(trend),
        mentions=[m for _, mentions in found for m in mentions],
    )


def _verdict(mentions: Iterable[Mention]) -> str:
    kinds = {m.sentiment for m in mentions} - {Sentiment.NEUTRAL}
    return MIXED if len(kinds) == 2 else kinds.pop() if kinds else Sentiment.NEUTRAL


def _change(trend: Sequence[Month]) -> Change | None:
    """Compares the two halves of the period. None when either has too few opinions. The direction follows later."""
    middle = len(trend) // 2
    (bad0, good0), (bad1, good1) = (
        (sum(m.negative for m in half), sum(m.positive for m in half)) for half in (trend[:middle], trend[middle:])
    )
    if min(bad0 + good0, bad1 + good1) < MIN_SIDE:
        return None
    before, after = bad0 / (bad0 + good0), bad1 / (bad1 + good1)
    p = fisher(bad0, good0, bad1, good1)
    return Change(
        trend[middle].month, round(before, 3), round(after, 3), bad0 + good0, bad1 + good1, float(f"{p:.2g}"),
        Direction.STEADY,
    )


def _direction(change: Change, compared: int) -> Direction:
    if change.p * compared >= LIKELY:
        return Direction.STEADY
    return Direction.WORSE if change.after > change.before else Direction.BETTER

