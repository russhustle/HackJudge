"""Run bounded reviews and reuse validated results for identical inputs."""

import hashlib
import json
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from tempfile import NamedTemporaryFile

from filelock import FileLock, Timeout
from pydantic import ValidationError

from hackjudge.core import Competition, Review, Submission
from hackjudge.evaluation import PROMPT_VERSION, EvaluationError, Reviewer
from hackjudge.repository import Evidence, RepositoryError, inspect_repository

_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="hackjudge")


def _digest(data: object) -> str:
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def cache_key(
    submission: Submission, evidence: Evidence, competition: Competition, reviewer: Reviewer,
) -> str:
    return _digest({
        "commit": evidence.commit,
        "provider": reviewer.source,
        "model": reviewer.model_id,
        "scope": reviewer.cache_scope,
        "prompt_version": PROMPT_VERSION,
        "evidence_hash": _digest([evidence.prompt_data(), submission.model_dump(mode="json")]),
        "rubric_hash": _digest(competition.review_rubric()),
    })


def _cached_review(path: Path) -> Review | None:
    try:
        result = Review.model_validate_json(path.read_bytes())
        if result.status == "complete" and result.evaluation is not None:
            return result.model_copy(update={"cached": True})
    except (FileNotFoundError, ValidationError):
        pass
    return None


def _save(path: Path, review: Review) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            output.write(review.model_dump_json())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _review_project(
    submission: Submission, competition: Competition, reviewer: Reviewer, cache_dir: Path,
) -> Review:
    commit = ""
    review_origin = {"source": reviewer.source, "model_id": reviewer.model_id}
    try:
        evidence = inspect_repository(submission.url)
        commit = evidence.commit
        if not evidence.files:
            return Review(submission=submission, **review_origin, commit=commit, status="incomplete",
                          notes=("Git inspection found no eligible text excerpts.",))
        path = cache_dir / f"{cache_key(submission, evidence, competition, reviewer)}.json"
        with FileLock(str(path.with_suffix(".lock")), timeout=900):
            cached = _cached_review(path)
            if cached is not None:
                return cached
            evaluation, notes = reviewer.evaluate(submission, evidence, competition)
            review = Review(
                submission=submission, **review_origin, commit=commit,
                status="incomplete" if notes else "complete", evaluation=evaluation, notes=notes,
            )
            if review.status == "complete":
                try:
                    _save(path, review)
                except OSError:
                    review = review.model_copy(update={"notes": ("Could not write the evaluation cache.",)})
            return review
    except (RepositoryError, EvaluationError) as error:
        note = str(error)
    except Timeout:
        note = "A matching review is still in progress. Retry later."
    except OSError:
        note = "The local evaluation cache could not be accessed."
    return Review(submission=submission, **review_origin, commit=commit, status="failed", notes=(note,))


def review_batch(
    submissions: list[Submission],
    competition: Competition,
    reviewer: Reviewer,
    on_progress: Callable[[int, int, Review], None] | None = None,
    cache_dir: Path | None = None,
) -> list[Review]:
    submissions = list({item.url: item for item in submissions}.values())
    if not submissions:
        return []
    cache_dir = cache_dir or Path(os.getenv("HACKJUDGE_CACHE_DIR", ".hackjudge/cache"))
    cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    results = {}
    pending = {
        _POOL.submit(_review_project, item, competition, reviewer, cache_dir): item
        for item in submissions
    }
    for done, future in enumerate(as_completed(pending), 1):
        submission = pending[future]
        try:
            result = future.result()
        except Exception:
            result = Review(submission=submission, source=reviewer.source, model_id=reviewer.model_id, status="failed",
                            notes=("An unexpected review error occurred. Retry or review this project manually.",))
        results[submission.url] = result
        if on_progress is not None:
            on_progress(done, len(submissions), result)
    return [results[item.url] for item in submissions]
