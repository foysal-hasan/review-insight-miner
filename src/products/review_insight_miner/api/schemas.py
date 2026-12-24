"""Request and response shapes."""

from __future__ import annotations

import datetime as dt
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from foundation.api.text import Text
from products.review_insight_miner.application.ports import Source, Status
from products.review_insight_miner.domain.findings import Brief
from products.review_insight_miner.domain.mining import Sentiment
from products.review_insight_miner.domain.reviews import MAX_ID, MAX_REVIEWS, MAX_TEXT, Review
from products.review_insight_miner.domain.summary import Direction


class ReviewIn(BaseModel):
    id: Text = Field(min_length=1, max_length=MAX_ID)
    date: dt.date
    rating: float | None = Field(default=None, ge=0, le=5)
    text: Text = Field(min_length=1, max_length=MAX_TEXT)

    def review(self) -> Review:
        return Review(self.id, self.date, self.rating, self.text)


class SetIn(BaseModel):
    name: Text = Field(default="Untitled", max_length=100)
    reviews: list[ReviewIn] = Field(min_length=1, max_length=MAX_REVIEWS)


class SetInfoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    status: Status
    review_count: int
    created_by: str
    created_at: dt.datetime


class SetOut(SetInfoOut):
    first: dt.date
    last: dt.date
    source: Source = Field(description="Whether word lists or the AI read the reviews")
    error: str | None = Field(description="Why the last task did not finish. Earlier results stay.")
    without_aspect: int = Field(description="Reviews that mention none of the aspects")
    read_count: int = Field(description="Reviews the AI has read so far in an unfinished reading")
    rejected: list[str] = Field(description="AI opinions that failed verification")
    brief: Brief | None = Field(description="AI findings. Claims without a verified quote are in `rejected`.")
    ai_by: str | None = Field(description="Who started the last AI task")


class ChangeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    since: str
    before: float = Field(description="Share of complaints before `since`")
    after: float
    before_n: int
    after_n: int
    p: float = Field(description="Two-sided Fisher exact test, for this aspect alone")
    direction: Direction = Field(
        description="Steady unless p, times the number of aspects with enough opinions to compare, is below 0.05"
    )


class AspectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    reviews: int
    positive: int = Field(description="Reviews with only praise for this aspect")
    negative: int = Field(description="Reviews with only complaints about it")
    mixed: int = Field(description="Reviews with both")
    neutral: int
    rating: float | None
    change: ChangeOut | None = Field(description="Null when there are too few opinions to compare")


class MonthOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    month: str
    positive: int
    negative: int
    reviews: int


class AspectDetailOut(AspectOut):
    trend: list[MonthOut]
    quote_counts: dict[Sentiment, int]


class QuoteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    review_id: str
    date: dt.date
    rating: float | None
    sentiment: Sentiment
    quote: str
