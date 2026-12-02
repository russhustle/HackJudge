"""Parse and normalize public GitHub submissions."""

import csv
import io
import re

from pydantic import ValidationError

from hackjudge.core import Submission
from hackjudge.security import redact

MAX_PROJECTS = 100
MAX_INPUT_BYTES = 512_000
REPO_URL = re.compile(
    r"https://github\.com/(?P<owner>[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?)/"
    r"(?P<repo>[a-z0-9_.-]{1,100})/?",
    re.ASCII | re.IGNORECASE,
)
CSV_FIELDS = {"repo_url", "project_name", "description", "demo_evidence"}


def canonical_repo_url(value: str) -> str:
    match = REPO_URL.fullmatch(value.strip(" \t"))
    if not match or "--" in match["owner"]:
        raise ValueError("Use an HTTPS github.com/owner/repository URL.")
    repo = match["repo"].lower().removesuffix(".git")
    if not repo or repo in {".", ".."} or repo.endswith(".git"):
        raise ValueError("The repository name is invalid.")
    return f"https://github.com/{match['owner'].lower()}/{repo}"


def parse_submissions(
    urls: str, csv_text: str = "",
) -> tuple[list[Submission], list[str]]:
    if len(urls.encode("utf-8")) + len(csv_text.encode("utf-8")) > MAX_INPUT_BYTES:
        return [], ["Submission input exceeds 512 KB."]
    submissions: dict[str, Submission] = {}
    errors = []

    def collect(where: str, url: str, **metadata: str) -> None:
        try:
            canonical = canonical_repo_url(url)
            new = Submission(url=canonical, **{key: redact(value) for key, value in metadata.items()})
        except ValidationError:
            errors.append(f"{where}: Submission metadata exceeds its allowed length.")
            return
        except ValueError as error:
            errors.append(f"{where}: {error}")
            return
        existing = submissions.get(canonical)
        if existing:
            new = Submission(
                url=canonical, name=existing.name or new.name,
                description=existing.description or new.description,
                demo_evidence=existing.demo_evidence or new.demo_evidence,
            )
        submissions[canonical] = new

    for number, url in enumerate(urls.splitlines(), 1):
        if url.strip():
            collect(f"URL line {number}", url)
    if csv_text.strip():
        try:
            rows = csv.DictReader(io.StringIO(csv_text), strict=True)
            if (
                not rows.fieldnames or "repo_url" not in rows.fieldnames
                or len(set(rows.fieldnames)) != len(rows.fieldnames)
                or set(rows.fieldnames) - CSV_FIELDS
            ):
                errors.append("CSV needs a repo_url column. Optional columns are project_name, description, and demo_evidence.")
            else:
                for row in rows:
                    if None in row:
                        errors.append(f"CSV line {rows.line_num}: Too many columns.")
                        continue
                    collect(
                        f"CSV line {rows.line_num}", row["repo_url"] or "",
                        name=row.get("project_name") or "", description=row.get("description") or "",
                        demo_evidence=row.get("demo_evidence") or "",
                    )
        except csv.Error:
            errors.append("CSV could not be parsed. Check field lengths and quoting.")
    if len(submissions) > MAX_PROJECTS:
        return [], [f"A batch can contain up to {MAX_PROJECTS} distinct repositories."]
    return list(submissions.values()), errors
