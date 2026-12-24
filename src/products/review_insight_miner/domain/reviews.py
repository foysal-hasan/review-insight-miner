"""Reviews and their intake. Uploads are untrusted, so everything is bounded."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from foundation.domain.errors import InvalidInput
from foundation.domain.files import read_table

MAX_REVIEWS = 20_000
MAX_MONTHS = 240
MAX_ID, MAX_TEXT = 100, 20_000


@dataclass(frozen=True)
class Review:
    id: str  # the customer's own id
    date: date
    rating: float | None
    text: str


def plain(text: str) -> str:
    for curly, straight in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"')):
        text = text.replace(curly, straight)
    return " ".join(text.split()).casefold()


def month_of(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def months(first: date, last: date) -> list[str]:
    """Every month from the first to the last, also those without reviews."""
    start, end = first.year * 12 + first.month - 1, last.year * 12 + last.month - 1
    return [month_of(date(month // 12, month % 12 + 1, 1)) for month in range(start, end + 1)]


def check_reviews(reviews: Sequence[Review]) -> list[Review]:
    """Reviews in order of date. Raises InvalidInput when they cannot be used."""
    if not reviews:
        raise InvalidInput("There are no reviews with text.")
    if len(reviews) > MAX_REVIEWS:
        raise InvalidInput(f"Too many reviews. The limit is {MAX_REVIEWS:,} at a time.")
    seen: set[str] = set()
    for r in reviews:
        if len(r.id) > MAX_ID or len(r.text) > MAX_TEXT:
            raise InvalidInput(f"Review “{r.id[:40]}” has an id or text that is too long.")
        if "\x00" in r.id + r.text or not r.text.strip():
            raise InvalidInput(f"Review “{r.id[:40]}” has no readable text.")
        if r.rating is not None and not 0 <= r.rating <= 5:
            raise InvalidInput(f"Review “{r.id[:40]}”: ratings must be between 0 and 5.")
        if r.id in seen:
            raise InvalidInput(f"The review id {r.id} appears more than once.")
        seen.add(r.id)
    ordered = sorted(reviews, key=lambda r: (r.date, r.id))
    first, last = ordered[0].date, ordered[-1].date
    if (last.year - first.year) * 12 + last.month - first.month >= MAX_MONTHS:
        raise InvalidInput(f"The dates run from {first} to {last}. A set can cover at most {MAX_MONTHS // 12} years.")
    return ordered


def read_reviews(data: bytes) -> list[Review]:
    """Read a CSV with date and text columns, and optional id and rating."""
    columns, rows = read_table(data)
    if not {"date", "text"} <= columns:
        raise InvalidInput("The CSV needs 'date' and 'text' columns. 'id' and 'rating' are optional.")
    reviews = [_review(number, row) for number, row in enumerate(rows, 1) if row["text"]]
    return check_reviews(reviews)


def _review(number: int, cells: dict[str, str]) -> Review:
    rating = cells.get("rating")
    try:
        day, stars = date.fromisoformat(cells["date"][:10]), float(rating) if rating else None
    except ValueError as e:
        raise InvalidInput(f"Review {number}: use dates like 2026-05-31 and numbers for ratings.") from e
    return Review(cells.get("id") or f"R{number}", day, stars, cells["text"])
