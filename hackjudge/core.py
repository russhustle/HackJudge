"""Competition configuration, evaluation data, and deterministic ranking."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Text = Annotated[str, Field(min_length=1, max_length=1500)]
Score = Annotated[int, Field(strict=True, ge=0, le=100)]
Confidence = Literal["low", "medium", "high"]
Maturity = Literal["concept", "prototype", "functional", "operational", "unclear"]
ReviewStatus = Literal["complete", "incomplete", "failed"]
ReviewProvider = Literal["bedrock", "codex"]
ReviewSource = Literal["bedrock", "codex", "simulated"]
PROVIDER_NAMES = {"bedrock": "Amazon Bedrock", "codex": "Local Codex", "simulated": "Simulated"}


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class Criterion(Record):
    label: Annotated[str, Field(min_length=1, max_length=120)]
    weight: Score
    description: Annotated[str, Field(max_length=800)] = ""


DEFAULT_CRITERIA = (
    Criterion(
        label="Technical innovation and originality", weight=25,
        description="25: familiar approach with little visible distinction. 50: a distinct technique is partly implemented. "
        "75: a distinct approach is implemented and materially affects the workflow. "
        "100: an original contribution is clearly central and supported by multiple concrete examples.",
    ),
    Criterion(
        label="Craft and execution", weight=25,
        description="25: disconnected stubs or a largely described workflow. 50: parts of the main path are implemented. "
        "75: source supports a coherent main path and some error handling or tests. "
        "100: code covers the main path and important edge cases with clear supporting tests.",
    ),
    Criterion(
        label="Usefulness and impact", weight=25,
        description="25: a broad need with little evidence of fit. 50: a concrete audience and partial workflow. "
        "75: the main workflow addresses a clear problem for a defined audience. "
        "100: concrete examples or documented outcomes substantiate meaningful value.",
    ),
    Criterion(
        label="Creativity and storytelling", weight=25,
        description="25: generic pitch with no concrete user journey. 50: a clear narrative or distinctive interaction appears. "
        "75: the experience and supporting materials explain a representative user journey. "
        "100: an inventive experience has a clear, well-supported story that shows how and why it works.",
    ),
)

class Competition(Record):
    name: Annotated[str, Field(min_length=1, max_length=160)] = "AWS re:Invent 2026 · Prompt and Circumstance"
    description: Annotated[str, Field(max_length=2000)] = "First-round technical review of hackathon submissions."
    requirements: tuple[Annotated[str, Field(min_length=1, max_length=400)], ...] = Field(default=(), max_length=12)
    organizer_checks: tuple[Annotated[str, Field(min_length=1, max_length=400)], ...] = Field(default=(), max_length=12)
    criteria: tuple[Criterion, Criterion, Criterion, Criterion] = DEFAULT_CRITERIA

    @model_validator(mode="after")
    def validate_rubric(self) -> "Competition":
        if sum(item.weight for item in self.criteria) != 100:
            raise ValueError("Criterion weights must add up to 100.")
        if len({item.label.casefold() for item in self.criteria}) != 4:
            raise ValueError("Criterion names must be distinct.")
        return self

    def review_rubric(self) -> dict:
        return self.model_dump(mode="json", exclude={"organizer_checks"})


class Submission(Record):
    url: str
    name: Annotated[str, Field(max_length=160)] = ""
    description: Annotated[str, Field(max_length=2000)] = ""
    demo_evidence: Annotated[str, Field(max_length=1500)] = ""

    @property
    def display_name(self) -> str:
        return self.name or self.url.rsplit("/", 1)[-1]


class Citation(Record):
    path: Annotated[str, Field(min_length=1, max_length=320)]
    start_line: Annotated[int, Field(strict=True, ge=1)]
    end_line: Annotated[int, Field(strict=True, ge=1)]
    kind: Literal["implementation", "configuration", "documentation", "test_source"]


class CriterionResult(Record):
    criterion: Annotated[int, Field(strict=True, ge=1, le=4)]
    score: Score
    justification: Text
    evidence: tuple[Citation, ...] = Field(max_length=4)


class RequirementResult(Record):
    requirement: Annotated[int, Field(strict=True, ge=1, le=12)]
    status: Literal["met", "unmet", "insufficient_evidence"]
    explanation: Text
    evidence: tuple[Citation, ...] = Field(max_length=4)


class Evaluation(Record):
    project_name: Annotated[str, Field(min_length=1, max_length=160)]
    idea: Text
    problem: Text
    audience: Text
    category: Literal[
        "AI & Data", "Developer Tools", "Education", "Health", "Security",
        "Productivity", "Sustainability", "Community", "Creative Tools", "Other",
    ]
    functionality: tuple[Text, ...] = Field(max_length=10)
    technologies: tuple[Text, ...] = Field(max_length=12)
    aws_services: tuple[Text, ...] = Field(max_length=15)
    bedrock_usage: Text
    maturity: Maturity
    criteria: tuple[CriterionResult, CriterionResult, CriterionResult, CriterionResult]
    strengths: tuple[Text, ...] = Field(max_length=8)
    weaknesses: tuple[Text, ...] = Field(max_length=8)
    missing_evidence: tuple[Text, ...] = Field(max_length=8)
    requirements: tuple[RequirementResult, ...] = Field(max_length=12)
    confidence: Confidence
    judge_questions: tuple[Text, ...] = Field(max_length=8)

    @model_validator(mode="after")
    def validate_criterion_ids(self) -> "Evaluation":
        if {item.criterion for item in self.criteria} != {1, 2, 3, 4}:
            raise ValueError("Return exactly one result for each criterion.")
        return self

    @property
    def scores(self) -> tuple[int, ...]:
        return tuple(item.score for item in sorted(self.criteria, key=lambda item: item.criterion))


class Review(Record):
    submission: Submission
    source: ReviewSource = "bedrock"
    status: ReviewStatus
    commit: str = ""
    model_id: str = ""
    evaluation: Evaluation | None = None
    notes: tuple[str, ...] = ()
    cached: bool = False

    @property
    def name(self) -> str:
        return self.evaluation.project_name if self.evaluation else self.submission.display_name


def weighted_total(scores: tuple[int, ...], competition: Competition) -> float:
    if len(scores) != 4 or any(type(score) is not int or not 0 <= score <= 100 for score in scores):
        raise ValueError("Provide four integer scores between 0 and 100.")
    units = sum(score * criterion.weight for score, criterion in zip(scores, competition.criteria))
    return units / 100


@dataclass(frozen=True)
class RankedProject:
    url: str
    score: float | None
    confidence: Confidence | None
    eligible: bool
    tie_score: int | None = None


def _rank_order(project: RankedProject) -> tuple[bool, float, int, str]:
    return project.score is None, -(project.score or 0), -(project.tie_score or 0), project.url


def ranked_projects(
    reviews: list[Review], competition: Competition, confirmed: frozenset[str] = frozenset(),
) -> list[RankedProject]:
    projects = []
    innovation = next(
        (index for index, criterion in enumerate(competition.criteria)
         if criterion.label.casefold() == DEFAULT_CRITERIA[0].label.casefold()),
        None,
    )
    for review in reviews:
        evaluation = review.evaluation
        scores = evaluation.scores if evaluation else None
        eligible = (
            review.submission.url in confirmed if competition.organizer_checks
            else bool(evaluation and all(item.status == "met" for item in evaluation.requirements))
        )
        projects.append(RankedProject(
            review.submission.url,
            weighted_total(scores, competition) if scores else None,
            evaluation.confidence if evaluation else None,
            review.status == "complete" and evaluation is not None and eligible,
            scores[innovation] if scores and innovation is not None else None,
        ))
    return sorted(projects, key=_rank_order)


def recommendations(projects: list[RankedProject], count: int, minimum: float) -> tuple[str, ...]:
    eligible = [
        item for item in projects
        if item.eligible and item.confidence in {"high", "medium"}
        and item.score is not None and item.score >= minimum
    ]
    eligible.sort(key=_rank_order)
    return tuple(item.url for item in eligible[:count])


def review_flags(
    project: RankedProject, review: Review, minimum: float, cutoff: float | None,
) -> tuple[str, ...]:
    flags = []
    if review.status != "complete":
        flags.append(review.status.capitalize())
    if project.confidence == "low":
        flags.append("Low confidence")
    if review.evaluation and any(item.status != "met" for item in review.evaluation.requirements):
        flags.append("Requirements need review")
    if project.score is not None:
        if abs(project.score - minimum) <= 3:
            flags.append("Near minimum score")
        if cutoff is not None and abs(project.score - cutoff) <= 3:
            flags.append("Near finalist cutoff")
    return tuple(flags)
