from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Document(StrictModel):
    id: str
    filename: str
    size_bytes: int
    status: Literal["awaiting_extraction", "extracted", "matched"]
    created_at: str
    page_count: int | None = None
    error: str | None = None


class Page(StrictModel):
    page: int = Field(gt=0, le=10000, strict=True)
    text: str = Field(max_length=200000)


class Observation(StrictModel):
    name: str = Field(min_length=1, max_length=300)
    value: str = Field(min_length=1, max_length=2000)
    unit: str | None = Field(default=None, max_length=100)
    source_page: int = Field(gt=0, strict=True)
    source_quote: str = Field(min_length=1, max_length=5000)


class Extraction(StrictModel):
    schema_version: Literal["1.0"]
    pages: list[Page] = Field(min_length=1, max_length=1000)
    observations: list[Observation] = Field(default_factory=list, max_length=10000)
    warnings: list[str] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def validate_sources(self):
        pages = {page.page: page.text for page in self.pages}
        if len(pages) != len(self.pages):
            raise ValueError("Page numbers must be unique.")
        for observation in self.observations:
            if observation.source_page not in pages:
                raise ValueError("Observation references an absent page.")
            text = " ".join(pages[observation.source_page].split())
            quote = " ".join(observation.source_quote.split())
            if quote not in text:
                raise ValueError("Observation source quote must appear on its source page.")
        return self


class Evidence(StrictModel):
    guideline_id: str = Field(min_length=1, max_length=300)
    citation: str = Field(min_length=1, max_length=5000)
    source_url: HttpUrl | None = None


class Recommendation(StrictModel):
    id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=1000)
    rationale: str = Field(min_length=1, max_length=10000)
    critical: bool = Field(strict=True)
    evidence: list[Evidence] = Field(min_length=1, max_length=100)


class Matching(StrictModel):
    schema_version: Literal["1.0"]
    recommendations: list[Recommendation] = Field(max_length=1000)

    @model_validator(mode="after")
    def unique_ids(self):
        identifiers = [item.id for item in self.recommendations]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("Recommendation identifiers must be unique.")
        return self


class AnswerRequest(StrictModel):
    answer: Literal["yes", "no", "unknown"]


class ChatRequest(StrictModel):
    message: str = Field(min_length=1, max_length=8000)
    document_id: str | None = Field(default=None, max_length=36)
