"""Resume-first agent inputs; no professional taxonomy and no inferred experience."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_serializer, model_validator

from career_scout.context_models import FactRule
from career_scout.models import Model, Source
from career_scout.search_config import (
    FilterPolicy,
    RuntimeSettings,
    SearchConfig,
    SearchSettings,
    SourceSettings,
    plan,
)


class ResumeInput(Model):
    id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")
    title: str = Field(min_length=1, max_length=500)
    text: str = Field(min_length=1, max_length=2_000_000)
    provenance: dict = Field(default_factory=dict)

    @field_validator("title", "text")
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError("empty_resume")
        return value


class Preference(Model):
    statement: str = Field(min_length=1, max_length=20000)
    priority: Literal["required", "preferred", "avoid"] = "preferred"
    provenance: dict = Field(default_factory=dict)
    structured: dict = Field(default_factory=dict)

    @field_validator("statement")
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError("empty_preference")
        return value


class ContextInput(Model):
    resumes: list[ResumeInput] = Field(min_length=1, max_length=100)
    goals: str = Field(default="", max_length=100000)
    preferences: list[Preference | str] = Field(default_factory=list, max_length=1000)
    attributes: dict = Field(default_factory=dict)
    interaction_mode: Literal["unattended"] = "unattended"
    fact_rules: list[FactRule] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def unique_resumes(self):
        if len({r.id for r in self.resumes}) != len(self.resumes):
            raise ValueError("duplicate_resume_id")
        if len({r.id for r in self.fact_rules}) != len(self.fact_rules):
            raise ValueError("duplicate_rule_id")
        if any(isinstance(p, str) and not p.strip() for p in self.preferences):
            raise ValueError("empty_preference")
        return self


def unrestricted_policy():
    return FilterPolicy(
        allowed_grades=["intern", "junior", "middle", "senior", "lead", "head"],
        allowed_experience=["no_experience", "one_to_three", "three_to_six", "over_six"],
        max_required_years=None,
        domain_terms=[],
    )


Query = Annotated[str, Field(min_length=1, max_length=2000, pattern=r"\S")]
QueryList = Annotated[list[Query], Field(min_length=1, max_length=1000)]
DirectionName = Annotated[str, Field(min_length=1, max_length=500, pattern=r"\S")]


class SearchPlanInput(Model):
    model_config = {
        "json_schema_extra": {"oneOf": [{"required": ["queries"]}, {"required": ["directions"]}]}
    }

    sources: list[Source] = Field(min_length=1, max_length=4)
    queries: QueryList = Field(default_factory=list)
    directions: dict[DirectionName, QueryList] = Field(
        default_factory=dict,
        min_length=1,
        max_length=1000,
        json_schema_extra={"additionalProperties": False},
        description="At most 1000 query entries across all directions, including duplicates.",
    )
    days: int = Field(default=14, ge=1, le=3650, strict=True)
    per_page: int = Field(default=100, ge=1, le=100, strict=True)
    source_options: dict[Source, SourceSettings] = Field(default_factory=dict)
    area_ids: list[str] = Field(default_factory=list)
    collection_policy: FilterPolicy = Field(default_factory=unrestricted_policy)

    @model_serializer(mode="wrap")
    def serialize_plan(self, handler):
        # Keep the inactive input absent, including in stored request receipts.
        document = handler(self)
        document.pop("queries" if self.directions else "directions", None)
        return document

    @model_validator(mode="after")
    def valid_plan(self):
        if len(set(self.sources)) != len(self.sources):
            raise ValueError("duplicate_source")
        if bool(self.queries) == bool(self.directions):
            raise ValueError("expected_queries_or_directions")
        if sum(map(len, self.directions.values())) > 1000:
            raise ValueError("too_many_queries")
        if any(s not in self.sources for s in self.source_options):
            raise ValueError("unused_source_options")
        if any(not self.source_options.get(s, SourceSettings()).enabled for s in self.sources):
            raise ValueError("source_disabled")
        return self

    def compile(self, mode="initial", *, now=None):
        now = (now or datetime.now(UTC)).replace(microsecond=0)
        sources = {s: self.source_options.get(s, SourceSettings()) for s in self.sources}
        if "habr" in sources and sources["habr"].interval is None:
            sources["habr"] = sources["habr"].model_copy(update={"interval": 3})
        config = SearchConfig(
            schema_version=2,
            search=SearchSettings(
                days=self.days,
                per_page=self.per_page,
                focused_queries=False,
                focus_terms=[],
                area_ids=self.area_ids,
            ),
            runtime=RuntimeSettings(),
            sources=sources,
            families=self.directions or {"agent": self.queries},
            filters=self.collection_policy,
        )
        result = []
        for source in self.sources:
            frozen = plan(
                config,
                source=source,
                queries=self.queries or None,
                named_directions=bool(self.directions),
                now=now,
            )
            if self.directions:
                frozen["named_directions"] = True
            frozen.update(
                append_only=True,
                collection_mode=mode,
                publication_start=frozen["start"],
                publication_end=frozen["end"],
                lookback_days=self.days,
            )
            result.append(frozen)
        return result


class RunLimits(Model):
    max_requests: int = Field(default=200, ge=1, le=1_000_000, strict=True)
    chunk_requests: int = Field(default=50, ge=1, le=10000, strict=True)
    max_rounds: int = Field(default=1, ge=1, le=100, strict=True)
