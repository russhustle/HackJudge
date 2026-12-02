"""Offline UI fixtures and a command to review three public repositories."""

import argparse
import sys
from pathlib import Path

from hackjudge.batch import review_batch
from hackjudge.core import Citation, Competition, CriterionResult, Evaluation, RequirementResult, Review, Submission, weighted_total
from hackjudge.evaluation import EvaluationError
from hackjudge.inputs import parse_submissions
from hackjudge.providers import create_reviewer
from hackjudge.sessions import session_competition

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "submissions.csv"
PUBLIC_EXAMPLES = EXAMPLES.with_name("public-repositories.csv")

FIXTURES = (
    ("GridScout", "Sustainability", "Helps neighborhood energy teams spot abnormal power demand.", ("Amazon Bedrock", "AWS Lambda", "Amazon DynamoDB"), (93, 90, 92, 84), "high", "functional"),
    ("FieldNotes", "Productivity", "Turns field interviews into searchable notes for research teams.", ("Amazon Bedrock", "Amazon S3"), (80, 87, 89, 90), "high", "functional"),
    ("Patchwork", "Developer Tools", "Summarizes pull requests for developers joining a codebase.", ("Amazon Bedrock", "AWS Lambda"), (79, 82, 84, 85), "medium", "prototype"),
    ("StudioKit", "Creative Tools", "Helps small design teams assemble campaign concepts.", ("Amazon Bedrock", "Amazon S3"), (81, 78, 77, 90), "medium", "prototype"),
    ("Trailwise", "Sustainability", "Collects accessibility notes about public trails.", ("AWS Lambda", "Amazon DynamoDB"), (68, 76, 86, 85), "medium", "prototype"),
    ("Clinic Atlas", "Health", "Organizes clinic handoff notes for care coordinators.", ("Amazon Bedrock",), (76, 67, 90, 79), "low", "concept"),
)


def simulation() -> tuple[Competition, list[Review]]:
    competition = session_competition(2).model_copy(update={"organizer_checks": ()})
    reviews = []
    for name, category, idea, services, scores, confidence, maturity in FIXTURES:
        submission = Submission(url=f"https://github.com/hackjudge-demo/{name.lower().replace(' ', '-')}", name=name)
        citation = (Citation(path="app.py", start_line=12, end_line=28, kind="implementation"),)
        evidence = Evaluation(
            project_name=name, idea=idea,
            problem="The team currently spends time consolidating scattered information before acting.",
            audience="Small teams coordinating work with a shared dataset.",
            category=category,
            functionality=("Collects example inputs", "Presents a prioritized list", "Records reviewer feedback"),
            technologies=("Python", "Streamlit", "Boto3"), aws_services=services,
            bedrock_usage="The sample code calls Converse to summarize submitted text." if "Amazon Bedrock" in services
            else "The sample contains no Bedrock integration.",
            maturity=maturity, confidence=confidence,
            criteria=tuple(CriterionResult(
                criterion=i + 1, score=score,
                justification=(
                    "The sample code implements the primary workflow.",
                    "The sample has clear entry points and a functional prototype.",
                    "The workflow addresses a specific user need and reduces manual steps.",
                    "The sample presentation follows one concrete user journey.",
                )[i], evidence=citation,
            ) for i, score in enumerate(scores)),
            strengths=("Clear user workflow", "Focused interface"),
            weaknesses=("Limited handling of unusual inputs",),
            missing_evidence=("Execution recording", "Performance measurements"),
            requirements=(RequirementResult(
                requirement=1,
                status="met" if "Amazon Bedrock" in services else "unmet",
                explanation="The simulated app calls Amazon Bedrock." if "Amazon Bedrock" in services
                else "The simulated app uses AWS services without a Bedrock model call.",
                evidence=citation,
            ),),
            judge_questions=("Can you run the workflow with an input that differs from the examples?",),
        )
        incomplete = name == "Clinic Atlas"
        reviews.append(Review(
            submission=submission, source="simulated", status="incomplete" if incomplete else "complete",
            evaluation=evidence, notes=("The simulated sample has limited evidence.",) if incomplete else (),
        ))
    reviews.append(Review(
        submission=Submission(url="https://github.com/hackjudge-demo/relay", name="Relay"),
        source="simulated", status="failed", notes=("Simulated GitHub clone failure.",),
    ))
    return competition, reviews


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("bedrock", "codex"), default="bedrock")
    args = parser.parse_args()
    try:
        reviewer = create_reviewer(args.provider)
    except EvaluationError as error:
        print(error, file=sys.stderr)
        return 2
    competition = session_competition(2)
    submissions, errors = parse_submissions("", EXAMPLES.read_text(encoding="utf-8"))
    if errors or len(submissions) != 3:
        print("The demo requires three distinct example submissions.", file=sys.stderr)
        return 2
    print(f"Provider {reviewer.source} · Model {reviewer.model_id}", flush=True)

    def report(done: int, total: int, review: Review) -> None:
        score = weighted_total(review.evaluation.scores, competition) if review.evaluation else None
        print(
            f"[{done}/{total}] {review.submission.url}  {review.commit or 'no commit'}  "
            f"{review.status}  {'unscored' if score is None else f'{score:.2f}/100'}"
            f"{'  (cached)' if review.cached else ''}",
            flush=True,
        )
        for note in review.notes:
            print(f"  {note}", flush=True)

    results = review_batch(submissions, competition, reviewer, on_progress=report)
    return 0 if all(review.status == "complete" for review in results) else 1


if __name__ == "__main__":
    sys.exit(main())
