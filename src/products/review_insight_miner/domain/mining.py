"""Finds opinions with word lists. Every mention keeps its exact quote."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from foundation.domain.errors import InvalidInput

from .reviews import Review, plain

MAX_MENTIONS = 200_000
NEGATION_REACH = 3
WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
# Clause ends: sentence punctuation, commas, and contrast words. One space, not a run of them, because
# a long run of spaces would take quadratic time; the pieces are stripped anyway.
SPLIT = re.compile(r"[.!?;\n]+|,\s|\s(?=(?:but|although|however|though|while|yet)\b)", re.I)
AND = re.compile(r"\s(?=and\b)", re.I)


class Sentiment(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"


@dataclass(frozen=True)
class Mention:
    review_id: str
    aspect: str
    sentiment: Sentiment
    quote: str


class Lexicon:
    def __init__(self, lists: Mapping[str, Any]):
        self.aspects = {
            name: re.compile(rf"\b(?:{'|'.join(map(re.escape, words))})\b") for name, words in lists["aspects"].items()
        }
        self._positive, self._negative = set(lists["positive"]), set(lists["negative"])
        self._negators = set(lists["negators"])

    def sentiment(self, text: str) -> Sentiment:
        words, score = WORD.findall(plain(text)), 0
        for i, word in enumerate(words):
            value = (word in self._positive) - (word in self._negative)
            near = range(max(0, i - NEGATION_REACH), i)
            if value and any(words[k] in self._negators and words[k + 1] != "only" for k in near):
                value = -value
            score += value
        return Sentiment.POSITIVE if score > 0 else Sentiment.NEGATIVE if score < 0 else Sentiment.NEUTRAL

    def found(self, text: str) -> list[str]:
        clean = plain(text)
        return [name for name, pattern in self.aspects.items() if pattern.search(clean)]


def clauses(text: str, lexicon: Lexicon) -> list[str]:
    """Exact slices of the review. "and" splits only when both sides judge an aspect."""
    parts = []
    for piece in filter(None, (p.strip() for p in SPLIT.split(text))):
        halves = [half.strip() for half in AND.split(piece, maxsplit=1)]
        if len(halves) == 2 and all(lexicon.found(h) and lexicon.sentiment(h) != Sentiment.NEUTRAL for h in halves):
            parts += halves
        else:
            parts.append(piece)
    return parts


def extract(reviews: Iterable[Review], lexicon: Lexicon) -> Sequence[Mention]:
    mentions: list[Mention] = []
    for review in reviews:
        for clause in clauses(review.text, lexicon):
            if aspects := lexicon.found(clause):
                sentiment = lexicon.sentiment(clause)
                mentions += [Mention(review.id, aspect, sentiment, clause) for aspect in aspects]
        if len(mentions) > MAX_MENTIONS:
            raise InvalidInput(f"These reviews hold more than {MAX_MENTIONS:,} opinions. Split them into smaller sets.")
    return mentions
