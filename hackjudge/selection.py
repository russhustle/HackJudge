"""Resolve organizer decisions and export the confirmed shortlist."""

import csv
import io
import re
from dataclasses import dataclass
from typing import Literal

from hackjudge.core import PROVIDER_NAMES, RankedProject, Review


@dataclass(frozen=True)
class Override:
    action: Literal["include", "exclude"]
    reason: str


def selected_urls(
    projects: list[RankedProject], recommended: tuple[str, ...], overrides: dict[str, Override],
) -> tuple[str, ...]:
    if not overrides:
        return recommended
    selected = set(recommended)
    for url, decision in overrides.items():
        if decision.action == "include":
            selected.add(url)
        else:
            selected.discard(url)
    return tuple(project.url for project in projects if project.url in selected)


def _cell(value: str) -> str:
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value


def _md(value: str) -> str:
    return re.sub(r"([\\`*_{}\[\]()<>#+!|&~-])", r"\\\1", " ".join(value.split()))


def exports(
    selected: tuple[str, ...], reviews: dict[str, Review], projects: list[RankedProject],
    overrides: dict[str, Override], competition_name: str,
) -> tuple[str, str]:
    scores = {project.url: project.score for project in projects}
    simulated = bool(selected) and reviews[selected[0]].source == "simulated"
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(("project", "repository", "score", "review_status", "decision", "reason", "commit", "source", "model"))
    markdown = [f"# {_md(competition_name)}", "", "## Confirmed first-round shortlist", ""]
    if simulated:
        markdown += ["**Simulated results for offline testing.**", ""]
    elif selected:
        origin = reviews[selected[0]]
        markdown += [f"Review provider {_md(PROVIDER_NAMES[origin.source])} · Model {_md(origin.model_id)}", ""]
    for url in selected:
        review = reviews[url]
        override = overrides.get(url)
        decision = "Manual inclusion" if override else "Recommended"
        reason = override.reason if override else ""
        score = "" if scores[url] is None else f"{scores[url]:.2f}"
        writer.writerow(tuple(_cell(value) for value in (
            review.name, url, score, review.status, decision, reason, review.commit, review.source, review.model_id,
        )))
        score_label = f"{score}/100" if score else "Unscored"
        markdown.append(
            f"- **{_md(review.name)}** · {score_label} · {review.status.capitalize()} · {decision}"
        )
        if not simulated:
            markdown.append(f"  - [Repository]({url})" + (f" · Commit `{review.commit}`" if review.commit else ""))
        if reason:
            markdown.append(f"  - {_md(reason)}")
    return output.getvalue(), "\n".join(markdown) + "\n"
