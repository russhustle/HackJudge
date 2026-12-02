"""Streamlit entry point for HackJudge AI."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from hackjudge.batch import review_batch
from hackjudge.core import (
    DEFAULT_CRITERIA, PROVIDER_NAMES, Citation, Competition, Criterion, RankedProject, Review, Submission, ranked_projects,
    recommendations, review_flags,
)
from hackjudge.demo import PUBLIC_EXAMPLES, simulation
from hackjudge.evaluation import BedrockSettings, EvaluationError
from hackjudge.inputs import MAX_INPUT_BYTES, MAX_PROJECTS, parse_submissions
from hackjudge.providers import codex_model_default, create_reviewer
from hackjudge.security import has_secret
from hackjudge.selection import Override, exports, selected_urls
from hackjudge.sessions import SESSION_NAMES, session_competition

NAVIGATION = {
    "Overview": "space_dashboard",
    "Import & review": "upload_file",
    "Project gallery": "grid_view",
    "Project directory": "folder_open",
    "Leaderboard": "leaderboard",
    "Project review": "fact_check",
    "Finalist selector": "checklist",
    "Configuration": "settings",
}
CRITERION_HEADINGS = dict(zip(
    (criterion.label for criterion in DEFAULT_CRITERIA),
    ("Innovation", "Execution", "Impact", "Storytelling"),
))

st.set_page_config(page_title="HackJudge AI", page_icon="⚖️", layout="wide")
st.html(Path(__file__).resolve().parent / "hackjudge" / "ui.css")


@dataclass
class SavedBatch:
    competition: Competition
    reviews: list[Review]
    overrides: dict[str, Override] = field(default_factory=dict)
    override_log: list[dict[str, str]] = field(default_factory=list)
    confirmed: tuple[int, int, tuple[str, ...], tuple[tuple[str, Override], ...]] | None = None
    eligibility: dict[str, tuple[Literal["Confirmed", "Ineligible"], str]] = field(default_factory=dict)


def confirmed_eligibility(batch: SavedBatch) -> frozenset[str]:
    return frozenset(url for url, (status, _) in batch.eligibility.items() if status == "Confirmed")


def init_state() -> None:
    defaults = {
        "config": session_competition(2), "queue": [], "batch_index": 0,
        "page": "Overview", "shortlist_count": 3, "shortlist_minimum": 75,
        "review_provider": "bedrock",
        "bedrock_profile": "", "bedrock_region": "", "bedrock_model_id": "",
    }
    persistent_widgets = {
        "shortlist_count", "shortlist_minimum", "review_provider",
        "bedrock_profile", "bedrock_region", "bedrock_model_id",
    }
    for key, value in defaults.items():
        if key not in st.session_state or key in persistent_widgets:
            st.session_state[key] = st.session_state.get(key, value)

    if "review_batches" not in st.session_state:
        reviews = st.session_state.pop("reviews", [])
        competition = st.session_state.pop("batch_rubric", None) or st.session_state.config
        overrides = st.session_state.pop("overrides", {})
        override_log = st.session_state.pop("override_log", [])
        confirmed = st.session_state.pop("confirmed", None)
        st.session_state.review_batches = (
            [SavedBatch(competition, reviews, overrides, override_log, confirmed)] if reviews else []
        )
    for batch in st.session_state.review_batches:
        if not hasattr(batch, "eligibility"):
            batch.eligibility = {}


def go(page: str) -> None:
    st.session_state.page = page


def open_project(url: str) -> None:
    st.session_state.selected_project = url
    go("Project review")


def open_staged_gallery() -> None:
    st.session_state.gallery_source = "Staged repositories"
    go("Project gallery")


def save_reviews(competition: Competition, reviews: list[Review]) -> int:
    if not reviews:
        return 0
    source = reviews[0].source
    model_id = reviews[0].model_id
    for index, batch in enumerate(st.session_state.review_batches):
        first = batch.reviews[0]
        if (batch.competition, first.source, first.model_id) == (competition, source, model_id):
            by_url = {review.submission.url: review for review in batch.reviews}
            for review in reviews:
                previous = by_url.get(review.submission.url)
                if previous and (previous.commit, previous.submission) != (review.commit, review.submission):
                    batch.eligibility.pop(review.submission.url, None)
            by_url.update((review.submission.url, review) for review in reviews)
            updated = list(by_url.values())
            if batch.reviews != updated:
                batch.reviews = updated
                batch.confirmed = None
            st.session_state.batch_index = index
            return len(updated)

    st.session_state.batch_index = len(st.session_state.review_batches)
    st.session_state.review_batches.append(SavedBatch(competition, reviews))
    return len(reviews)


def active_batch() -> SavedBatch | None:
    batches = st.session_state.review_batches
    return batches[st.session_state.batch_index] if batches else None


def load_simulation() -> None:
    save_reviews(*simulation())
    go("Overview")


def simulated_batch() -> bool:
    batch = active_batch()
    return bool(batch and batch.reviews[0].source == "simulated")


def show_batch_picker() -> None:
    batches = st.session_state.review_batches
    if len(batches) < 2:
        return

    def label(index: int) -> str:
        batch = batches[index]
        review = batch.reviews[0]
        origin = PROVIDER_NAMES[review.source]
        if review.model_id:
            origin = f"{origin} · {review.model_id}"
        return f"{index + 1}. {origin} ({len(batch.reviews)})"

    def select_batch() -> None:
        st.session_state.batch_index = st.session_state.batch_picker

    st.session_state.batch_picker = st.session_state.batch_index
    st.sidebar.selectbox("Review batch", range(len(batches)), index=None, key="batch_picker", format_func=label,
                         on_change=select_batch, help="Switch between review batches kept in this session.")


def page_header(title: str, caption: str = "") -> None:
    description = f"<p>{escape(caption)}</p>" if caption else ""
    st.html(f'<div class="hj-page-heading"><h1>{escape(title)}</h1>{description}</div>')


def empty_page(message: str) -> None:
    st.info(message)
    st.button("Import submissions", type="primary", on_click=go, args=("Import & review",))


def app_sidebar() -> None:
    with st.sidebar:
        st.html("""
            <div class="hj-brand">
              <span aria-hidden="true" class="hj-mark"><i></i><i></i><i></i></span>
              <div><strong>HackJudge AI</strong><small>Hackathon judging</small></div>
            </div>
            <p class="hj-nav-label">Workspace</p>
        """)
        st.radio(
            "Workspace", list(NAVIGATION), key="page", label_visibility="collapsed",
            format_func=lambda page: f":material/{NAVIGATION[page]}: {page}", width="stretch",
        )
        st.divider()
        st.button("Load simulated batch", icon=":material/science:", on_click=load_simulation, width="stretch")
        st.caption("Explore sample reviews offline.")


def masthead(competition: Competition, simulated: bool) -> None:
    status = '<span class="hj-status">Simulated batch</span>' if simulated else ""
    st.html(f"""
        <div class="hj-masthead">
          <span class="hj-event">{escape(competition.name)}</span>
          {status}
        </div>
    """)


def rubric_rows(competition: Competition) -> str:
    return "".join(
        f"<li><span>{escape(criterion.label)}</span><strong>{criterion.weight}</strong></li>"
        for criterion in competition.criteria
    )


def overview_intro(reviews: list[Review], competition: Competition) -> None:
    with st.container(key="hj-overview"):
        intro, ledger = st.columns([5, 4], gap="medium", vertical_alignment="center")
        with intro:
            st.html("""
                <div class="hj-intro">
                  <h1>First-round review</h1>
                  <p>Review GitHub submissions against a shared rubric and choose which projects advance.</p>
                </div>
            """)
            with st.container(key="hj-overview-actions", horizontal=True):
                st.button("Import submissions", type="primary", on_click=go, args=("Import & review",))
                if reviews:
                    st.button("View leaderboard", on_click=go, args=("Leaderboard",))
                else:
                    st.button("Explore simulated results", on_click=load_simulation)
        ledger.html(f"""
            <aside class="hj-ledger" aria-labelledby="overview-rubric">
              <div class="hj-ledger-head">
                <strong id="overview-rubric">Judging rubric</strong>
                <span>100 points</span>
              </div>
              <ol>{rubric_rows(competition)}</ol>
            </aside>
        """)


def distribution(title: str, counts: Counter[str], key: str, color: str, empty: str) -> None:
    with st.container(border=True, key=key):
        st.header(title, anchor=False)
        if not counts:
            st.caption(empty)
            return
        frame = pd.DataFrame(counts.most_common(10), columns=["Name", "Projects"])
        st.vega_lite_chart(frame, {
            "height": max(152, len(frame) * 28),
            "config": {
                "background": "#FFFFFF",
                "view": {"stroke": None},
                "axis": {"labelColor": "#526358", "domain": False, "gridColor": "#E2E9DF"},
            },
            "mark": {"type": "bar", "color": color, "size": 15, "cornerRadiusEnd": 3},
            "encoding": {
                "x": {"field": "Projects", "type": "quantitative", "title": None,
                      "axis": {"tickMinStep": 1, "tickCount": 5}},
                "y": {"field": "Name", "type": "nominal", "title": None,
                      "sort": frame["Name"].tolist(), "axis": {"labelLimit": 145, "labelPadding": 8, "ticks": False}},
                "tooltip": [{"field": "Name", "title": title}, {"field": "Projects"}],
            },
        }, theme=None, width="stretch")


def overview(reviews: list[Review], competition: Competition, confirmed: frozenset[str]) -> None:
    overview_intro(reviews, competition)

    scored = ranked_projects(reviews, competition, confirmed)
    evaluated = [review.evaluation for review in reviews if review.evaluation]
    categories = Counter(item.category for item in evaluated)
    services = Counter(service for item in evaluated for service in set(item.aws_services))
    by_url = {review.submission.url: review for review in reviews}
    count = st.session_state.shortlist_count
    minimum = st.session_state.shortlist_minimum
    recommended = recommendations(scored, count, minimum)
    cutoff = finalist_cutoff(scored, recommended, count)
    metrics = (
        ("Submissions", len(reviews) if reviews else len(st.session_state.queue)),
        ("Reviews complete", sum(review.status == "complete" for review in reviews)),
        ("Flagged for judges", sum(
            bool(review_flags(item, by_url[item.url], minimum, cutoff))
            or (bool(competition.organizer_checks) and item.url not in confirmed) for item in scored
        )),
        ("Recommended", len(recommended)),
    )
    with st.container(key="hj-metrics"):
        for column, (label, value) in zip(st.columns(4), metrics):
            column.metric(label, value, border=True)

    with st.container(key="hj-charts"):
        category_col, service_col = st.columns(2)
        with category_col:
            distribution("Project categories", categories, "hj-category-chart", "#47755F", "No project categories yet.")
        with service_col:
            distribution("AWS service adoption", services, "hj-service-chart", "#657E42", "No AWS services identified.")


def configuration() -> None:
    current = st.session_state.config
    page_header("Competition configuration", "Changes apply to the next batch. Existing reviews keep their original rubric.")
    with st.container(horizontal=True, vertical_alignment="bottom"):
        day = st.selectbox("Builder Loft session", range(1, 5), index=1,
                           format_func=lambda number: f"Day {number} · {SESSION_NAMES[number - 1]}")
        st.button("Load session rules", on_click=load_session_rules, args=(day,))
    with st.form("competition"):
        st.subheader("Competition details", anchor=False)
        name = st.text_input("Hackathon name", current.name, max_chars=160)
        details, rules = st.columns(2)
        description = details.text_area("Description", current.description, max_chars=2000)
        requirements = rules.text_area("Repository requirements (one per line)", "\n".join(current.requirements), max_chars=4900)
        organizer_checks = st.text_area(
            "Organizer eligibility checks (one per line)", "\n".join(current.organizer_checks),
            help="A judge must confirm these checks before a project can enter the shortlist.", max_chars=4900,
        )
        st.divider()
        st.subheader("Judging rubric", anchor=False)
        st.caption("The four weights must add up to 100 points.")
        items = []
        for index, criterion in enumerate(current.criteria, 1):
            col, points = st.columns([3, 1])
            label = col.text_input(f"Criterion {index}", criterion.label, max_chars=120)
            weight = points.number_input(f"Weight {index}", 0, 100, criterion.weight, step=1)
            explanation = st.text_area(f"Criterion {index} guidance", criterion.description, height=90, max_chars=800)
            items.append(dict(label=label, weight=weight, description=explanation))
        if st.form_submit_button("Save competition", type="primary"):
            if has_secret([name, description, requirements, organizer_checks, items]):
                st.error("Remove potential credentials from the competition configuration.")
                return
            try:
                st.session_state.config = Competition(
                    name=name, description=description,
                    requirements=tuple(line.strip() for line in requirements.splitlines() if line.strip()),
                    organizer_checks=tuple(line.strip() for line in organizer_checks.splitlines() if line.strip()),
                    criteria=tuple(Criterion(**item) for item in items),
                )
            except ValidationError as error:
                for issue in error.errors(include_input=False, include_url=False):
                    st.error(issue["msg"].removeprefix("Value error, "))
            else:
                st.success("Competition saved.")


def load_session_rules(day: int) -> None:
    st.session_state.config = session_competition(day)


def import_review() -> None:
    config = st.session_state.config
    page_header("Import & review", f"Paste public GitHub URLs or upload a CSV of up to {MAX_PROJECTS} repositories.")
    with st.container(key="hj-import-layout"):
        left, right = st.columns([3, 2])
    with left:
        with st.form("import"):
            st.subheader("Submissions", anchor=False)
            urls = st.text_area("GitHub repository URLs", placeholder="https://github.com/owner/repository",
                                help="Enter one repository URL per line.", height=135)
            file = st.file_uploader("Submission CSV", type="csv", help="Required column repo_url. Optional columns project_name, description, and demo_evidence.")
            stage = st.form_submit_button("Stage submissions", type="primary")
        if stage:
            try:
                if file and file.size > MAX_INPUT_BYTES:
                    st.session_state.queue = []
                    st.error("The CSV exceeds 512 KB.")
                else:
                    submissions, errors = parse_submissions(urls, file.getvalue().decode("utf-8-sig") if file else "")
                    for error in errors[:10]:
                        st.error(error)
                    if len(errors) > 10:
                        st.error(f"{len(errors) - 10} more invalid rows.")
                    if submissions:
                        st.session_state.queue = submissions
                        st.success(f"Staged {len(submissions)} distinct repositories.")
                    else:
                        st.session_state.queue = []
                        if not errors:
                            st.warning("Enter a repository URL or upload a submission CSV.")
            except UnicodeDecodeError:
                st.session_state.queue = []
                st.error("Save the CSV as UTF-8 and upload it again.")
        examples_csv = PUBLIC_EXAMPLES.read_text(encoding="utf-8")
        samples, _ = parse_submissions("", examples_csv)
        with st.container(border=True, key="hj-public-examples"):
            st.subheader("Public GitHub examples", anchor=False)
            st.caption("Add AWS sample repositories to the staged list.")
            with st.container(horizontal=True):
                load_examples = st.button(f"Stage {len(samples)} public examples", icon=":material/library_add:")
                st.download_button("Download sample CSV", examples_csv, PUBLIC_EXAMPLES.name, "text/csv")
            if load_examples:
                staged = {item.url: item for item in st.session_state.queue}
                previous_count = len(staged)
                for item in samples:
                    staged.setdefault(item.url, item)
                if len(staged) > MAX_PROJECTS:
                    st.error(f"Adding the public examples would exceed the {MAX_PROJECTS}-repository limit.")
                else:
                    st.session_state.queue = list(staged.values())
                    added = len(staged) - previous_count
                    if added:
                        st.success(f"Added {added} public repositories. {len(staged)} staged in total.")
                    else:
                        st.info("The public examples are already staged.")
    with right.container(border=True, key="hj-batch-settings"):
        st.subheader("Batch settings", anchor=False)
        provider = st.radio("Review provider", ["bedrock", "codex"], key="review_provider",
                            format_func=PROVIDER_NAMES.__getitem__)
        codex_model = ""
        provider_error = ""
        bedrock_settings = None
        if provider == "codex":
            codex_model = st.text_input("Codex model ID", value=codex_model_default(), max_chars=160)
            st.caption("The signed-in local Codex CLI sends sampled evidence to OpenAI.")
        else:
            profile = st.text_input("AWS profile", key="bedrock_profile", max_chars=256, placeholder="e.g. hackjudge",
                                    help="Use a profile configured on the machine running HackJudge. Leave blank to use its default AWS credentials.")
            region = st.text_input("Bedrock region", key="bedrock_region", max_chars=64, placeholder="e.g. us-east-1",
                                   help="Leave blank to use AWS_REGION.")
            model_id = st.text_input("Bedrock model or inference profile ID", key="bedrock_model_id", max_chars=2048,
                                     placeholder="e.g. us.amazon.nova-2-lite-v1:0", help="Leave blank to use BEDROCK_MODEL_ID.")
            try:
                bedrock_settings = BedrockSettings.resolve(model_id=model_id, region=region, profile=profile)
                st.caption(f"Bedrock region {bedrock_settings.region}")
            except EvaluationError as error:
                provider_error = str(error)
                st.info(provider_error)
        st.html(f"""
            <div class="hj-rubric-preview">
              <div class="hj-ledger-head"><strong>Judging rubric</strong><span>100 points</span></div>
              <ol>{rubric_rows(config)}</ol>
            </div>
        """)
        st.button("Edit competition", on_click=go, args=("Configuration",))
        if config.organizer_checks:
            with st.expander("Session rules"):
                st.text(config.description)
                for check in config.organizer_checks:
                    st.text(f"• {check}")

    queue = st.session_state.queue
    if queue:
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.subheader(f"Staged repositories · {len(queue)}", anchor=False)
            st.button("Browse staged repositories", on_click=open_staged_gallery)
        st.dataframe(
            pd.DataFrame([{"Project": item.display_name, "Repository": item.url} for item in queue]),
            column_config={"Repository": st.column_config.LinkColumn(display_text=r"https://github.com/(.*)")},
            hide_index=True, width="stretch",
        )
        repository_label = "repository" if len(queue) == 1 else "repositories"
        if st.button(f"Review {len(queue)} {repository_label}", type="primary", disabled=bool(provider_error)):
            bar = st.progress(0, text="Starting repository reviews")
            try:
                reviewer = (
                    create_reviewer(provider, bedrock_settings=bedrock_settings)
                    if bedrock_settings else create_reviewer(provider, codex_model)
                )

                def progress(done: int, total: int, review: Review) -> None:
                    bar.progress(done / total, text=f"{done} of {total} reviewed · {review.status}")

                results = review_batch(queue, config, reviewer, on_progress=progress)
            except (EvaluationError, OSError) as error:
                bar.empty()
                st.error(str(error) if isinstance(error, EvaluationError) else "The local review cache is unavailable.")
            else:
                total = save_reviews(config, results)
                completed = sum(item.status == "complete" for item in results)
                st.success(f"{completed} of {len(results)} reviews completed this run. "
                           f"The review batch now has {total} projects.")
                st.button("Open leaderboard", on_click=go, args=("Leaderboard",))


def gallery_card(submission: Submission, review: Review | None, score: float | None) -> None:
    result = review.evaluation if review else None
    name = review.name if review else submission.display_name
    summary = result.idea if result else submission.description
    label = submission.url.removeprefix("https://github.com/").partition("/")[0]
    if review:
        label = result.category if result else "Unclassified"
    status = review.status if review else "staged"
    if score is not None:
        score_text = f'<strong>{score:.2f}</strong> <span>/ 100{" · provisional" if status == "incomplete" else ""}</span>'
    else:
        score_text = "Unscored" if review else ""
    st.html(f"""
        <div class="hj-gallery-card">
          <div class="hj-gallery-meta">
            <span>{escape(label)}</span>
            <span class="hj-gallery-status hj-gallery-{status}">{status.capitalize()}</span>
          </div>
          <h2>{escape(name)}</h2>
          <p>{escape(summary)}</p>
          <div class="hj-gallery-score">{score_text}</div>
        </div>
    """)
    if review:
        st.button("Open review", key=f"gallery-{submission.url}", on_click=open_project, args=(submission.url,))
    else:
        st.link_button("View on GitHub", submission.url, icon=":material/open_in_new:")


def project_gallery(reviews: list[Review], competition: Competition, queue: list[Submission]) -> None:
    page_header("Project gallery", "Browse staged repositories or open a project’s review and evidence.")
    if not reviews and not queue:
        empty_page("Stage repositories or load the simulated batch to see project cards.")
        return

    show_reviews = bool(reviews)
    if reviews and queue:
        source = st.radio("Projects to show", ["Review results", "Staged repositories"],
                          horizontal=True, key="gallery_source", width="stretch")
        show_reviews = source == "Review results"
    scores: dict[str, float | None] = {}
    by_url: dict[str, Review] = {}
    if show_reviews:
        by_url = {review.submission.url: review for review in reviews}
        scores = {project.url: project.score for project in ranked_projects(reviews, competition)}
        submissions = [by_url[url].submission for url in scores]
    else:
        submissions = sorted(queue, key=lambda item: item.display_name.casefold())

    search, filters = st.columns([3, 2])
    query = search.text_input("Search projects", placeholder="Project name, summary, or repository").strip().casefold()
    status = filters.selectbox("Review status", ["All statuses", "Complete", "Incomplete", "Failed"]) if show_reviews else "All statuses"
    matches = []
    for submission in submissions:
        review = by_url.get(submission.url)
        if review and status != "All statuses" and review.status.capitalize() != status:
            continue
        result = review.evaluation if review else None
        name = review.name if review else submission.display_name
        idea = result.idea if result else submission.description
        if query in f"{name} {idea} {submission.url}".casefold():
            matches.append(submission)

    page_size = 9
    page_count = (len(matches) + page_size - 1) // page_size
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.caption(f"{len(matches)} of {len(submissions)} projects")
        page = st.selectbox("Page", range(1, page_count + 1), width=120) if page_count > 1 else 1
    if not matches:
        st.info("No projects match the current filters.")
        return

    visible = matches[(page - 1) * page_size : page * page_size]
    with st.container(horizontal=True, key="hj-gallery-grid"):
        for submission in visible:
            with st.container(border=True):
                gallery_card(submission, by_url.get(submission.url), scores.get(submission.url))


def project_directory(reviews: list[Review]) -> None:
    page_header("Project directory", "Find submissions by project name, category, or AWS service.")
    if not reviews:
        empty_page("Reviewed submissions will appear here.")
        return
    term, category, sort = st.columns([3, 2, 2])
    query = term.text_input("Search projects", placeholder="Name, idea, AWS service or repository").strip().casefold()
    categories = sorted({review.evaluation.category for review in reviews if review.evaluation})
    match_category = category.selectbox("Category", ["All categories", *categories, "Unclassified"])
    sort_by = sort.selectbox("Sort by", ["Project name", "Category", "Review status"])
    rows = []
    for review in reviews:
        result = review.evaluation
        data = {
            "Project": review.name,
            "Idea": result.idea if result else review.submission.description,
            "Category": result.category if result else "Unclassified",
            "AWS services": ", ".join(result.aws_services) if result else "",
            "Maturity": result.maturity.capitalize() if result else "",
            "Review status": review.status.capitalize(),
            "Repository": review.submission.url if review.source != "simulated" else "",
        }
        if query not in " ".join((*data.values(), review.submission.url)).casefold():
            continue
        if match_category != "All categories" and data["Category"] != match_category:
            continue
        rows.append((review.submission.url, data))
    st.caption(f"{len(rows)} of {len(reviews)} projects")
    if not rows:
        st.info("No projects match the current search.")
        return
    sort_column = "Project" if sort_by == "Project name" else sort_by
    rows.sort(key=lambda item: (item[1][sort_column].casefold(), item[1]["Project"].casefold()))
    inspectable = {url: row["Project"] for url, row in rows}
    st.dataframe(
        pd.DataFrame([row for _, row in rows]), width="stretch", hide_index=True,
        column_order=("Project", "Review status", "Category", "Idea", "AWS services", "Maturity", "Repository"),
        column_config={
            "Project": st.column_config.TextColumn(width=156),
            "Review status": st.column_config.TextColumn(width=110),
            "Category": st.column_config.TextColumn(width=128),
            "Idea": st.column_config.TextColumn(width="large"),
            "Repository": None if simulated_batch() else st.column_config.LinkColumn(display_text="GitHub"),
        },
    )
    with st.container(horizontal=True, vertical_alignment="bottom"):
        project = st.selectbox("Open project review", list(inspectable), format_func=inspectable.get)
        st.button("Open review", on_click=open_project, args=(project,))


def leaderboard(reviews: list[Review], competition: Competition) -> None:
    page_header("Leaderboard", "Scores use the rubric saved with this batch. Incomplete reviews may have provisional scores.")
    if not reviews:
        empty_page("Run a batch to see projects ranked by score.")
        return
    projects = ranked_projects(reviews, competition)
    by_url = {review.submission.url: review for review in reviews}
    labels = [f"{i}. {item.label} ({item.weight}%)" for i, item in enumerate(competition.criteria, 1)]
    data = []
    for rank, item in enumerate(projects, 1):
        review = by_url[item.url]
        scores = review.evaluation.scores if review.evaluation else (None,) * 4
        data.append({
            "Rank": rank if item.score is not None else None, "Project": review.name,
            "Total": item.score, **dict(zip(labels, scores)), "Confidence": (item.confidence or "").capitalize(),
            "Status": review.status.capitalize(),
        })
    st.dataframe(
        pd.DataFrame(data), hide_index=True, width="stretch",
        column_order=("Rank", "Project", "Total", "Status", "Confidence", *labels),
        column_config={
            "Rank": st.column_config.NumberColumn(format="%d", width=65),
            "Project": st.column_config.TextColumn(width=160),
            "Total": st.column_config.ProgressColumn("Score / 100", min_value=0, max_value=100, format="%.2f", width=134),
            "Status": st.column_config.TextColumn(width=100),
            "Confidence": st.column_config.TextColumn(width=108),
            **{
                label: st.column_config.NumberColumn(
                    CRITERION_HEADINGS.get(criterion.label, f"Criterion {index}"), help=label, width=104, format="%d",
                )
                for index, (label, criterion) in enumerate(zip(labels, competition.criteria), 1)
            },
        },
    )
    with st.expander("Rubric legend"):
        for label in labels:
            st.text(label)
    with st.container(horizontal=True, vertical_alignment="bottom"):
        url = st.selectbox("Project", list(by_url), format_func=lambda key: by_url[key].name)
        st.button("Open project review", on_click=open_project, args=(url,))
        st.button("Open finalist selector", type="primary", on_click=go, args=("Finalist selector",))


def bullet_section(title: str, items: tuple[str, ...]) -> None:
    st.subheader(title)
    if not items:
        st.caption("No items reported.")
    for item in items:
        st.text(f"•  {item}")


def citation_links(review: Review, citations: tuple[Citation, ...]) -> None:
    for citation in citations:
        coords = f"L{citation.start_line}-L{citation.end_line}"
        label = f"{citation.path} · {coords} · {citation.kind.replace('_', ' ')}"
        if review.commit and review.source != "simulated":
            path = quote(citation.path, safe="/")
            st.link_button(label, f"{review.submission.url}/blob/{review.commit}/{path}#{coords}")
        else:
            st.text(label)


def project_review(reviews: list[Review], competition: Competition) -> None:
    page_header("Project review")
    if not reviews:
        empty_page("Run a batch to inspect a project’s rubric scores and evidence.")
        return
    by_url = {review.submission.url: review for review in reviews}
    if st.session_state.get("selected_project") not in by_url:
        st.session_state.selected_project = next(iter(by_url))
    url = st.selectbox("Project", list(by_url), key="selected_project", format_func=lambda key: by_url[key].name)
    review = by_url[url]
    result = review.evaluation
    with st.container(border=True, key="hj-project-summary"):
        st.html(f"<h2>{escape(review.name)}</h2>")
        header, links = st.columns([4, 1])
        origin = PROVIDER_NAMES[review.source]
        header.caption(f"{review.status.capitalize()} review · {origin}" + (" · Cached" if review.cached else ""))
        if result:
            header.text(result.idea)
        elif review.submission.description:
            header.text(review.submission.description)
        if review.source != "simulated":
            links.link_button("GitHub repository", url)
        if review.commit or review.model_id:
            with st.container(key="hj-revision"):
                if review.commit:
                    st.text(f"Analyzed commit  {review.commit}")
                if review.model_id:
                    st.text(f"Review model  {review.model_id}")
    for note in review.notes:
        st.warning(note)
    if not result:
        st.info("This project is unscored and available for manual selection.")
        return
    ranked = ranked_projects([review], competition)[0]
    metrics = (
        ("Weighted score" if review.status == "complete" else "Provisional score", f"{ranked.score:.2f}"),
        ("Confidence", result.confidence.capitalize()), ("Maturity", result.maturity.capitalize()),
        ("Category", result.category),
    )
    with st.container(key="hj-review-metrics"):
        for tile, (label, value) in zip(st.columns(4), metrics):
            tile.metric(label, value, border=True)

    score_tab, project_tab, judge_tab = st.tabs(["Rubric & evidence", "Project summary", "Human review"])
    with score_tab:
        for score in sorted(result.criteria, key=lambda item: item.criterion):
            criterion = competition.criteria[score.criterion - 1]
            with st.container(border=True, key=f"hj-score-{score.criterion}"):
                st.html(f"<h3>{escape(criterion.label)}</h3>")
                st.caption(f"{criterion.weight} points available · {score.score * criterion.weight / 100:.2f} points earned")
                st.progress(score.score, text=f"Criterion score {score.score}/100")
                st.text(score.justification)
                citation_links(review, score.evidence)
        st.caption("Evidence links point to the analyzed commit. Source inspection cannot verify deployment, test results, or live execution.")
    with project_tab:
        st.subheader("Problem")
        st.text(result.problem)
        st.subheader("Audience")
        st.text(result.audience)
        bullet_section("Core functionality", result.functionality)
        bullet_section("Technology stack", result.technologies)
        bullet_section("AWS services", result.aws_services)
        st.subheader("Bedrock usage")
        st.text(result.bedrock_usage)
        if review.submission.demo_evidence:
            st.subheader("Submitted demo evidence")
            st.caption("Organizer-provided evidence · unverified")
            st.text(review.submission.demo_evidence)
    with judge_tab:
        bullet_section("Strengths", result.strengths)
        bullet_section("Weaknesses", result.weaknesses)
        bullet_section("Missing evidence", result.missing_evidence)
        st.subheader("Repository requirements")
        if not result.requirements:
            st.caption("This batch has no configured repository requirements.")
        for item in sorted(result.requirements, key=lambda item: item.requirement):
            st.text(f"{competition.requirements[item.requirement - 1]} · {item.status.replace('_', ' ').capitalize()}")
            st.text(item.explanation)
            citation_links(review, item.evidence)
        if competition.organizer_checks:
            st.caption("Record organizer eligibility in Finalist selector.")
        bullet_section("Questions for judges", result.judge_questions)


def finalist_cutoff(projects: list[RankedProject], suggested: tuple[str, ...], count: int) -> float | None:
    if len(suggested) < count:
        return None
    return next(project.score for project in projects if project.url == suggested[-1])


def eligibility_form(batch: SavedBatch, by_url: dict[str, Review]) -> None:
    with st.expander("Verify organizer eligibility"):
        st.caption("Confirm every check against organizer records and the live demo before marking a project eligible.")
        for check in batch.competition.organizer_checks:
            st.text(f"• {check}")
        with st.form("organizer_eligibility"):
            url = st.selectbox("Project to verify", list(by_url), format_func=lambda key: by_url[key].name)
            status = st.selectbox("Eligibility decision", ["Confirmed", "Ineligible", "Pending"])
            reason = st.text_area("Eligibility reason", max_chars=600,
                                  help="Record what the organizer verified. Leave out personal identifiers.")
            if st.form_submit_button("Record eligibility"):
                if status != "Pending" and not reason.strip():
                    st.error("Enter a reason for the eligibility decision.")
                elif has_secret(reason):
                    st.error("Remove potential credentials from the eligibility reason.")
                else:
                    if status == "Pending":
                        batch.eligibility.pop(url, None)
                    else:
                        batch.eligibility[url] = (status, reason.strip())
                    batch.confirmed = None
                    st.rerun()


def finalist_selector(batch: SavedBatch | None) -> None:
    page_header("Finalist selector", "Review the recommendations and confirm which projects advance.")
    if batch is None:
        empty_page("Run a batch to see recommendations and select finalists.")
        return
    reviews = batch.reviews
    competition = batch.competition
    needs_confirmation = bool(competition.organizer_checks)
    confirmed = confirmed_eligibility(batch)
    projects = ranked_projects(reviews, competition, confirmed)
    by_url = {review.submission.url: review for review in reviews}
    with st.container(horizontal=True):
        count = st.number_input("Finalist slots", min_value=1, max_value=100, step=1, key="shortlist_count", width=172)
        minimum = st.number_input("Minimum recommended score", min_value=0, max_value=100, step=1,
                                  key="shortlist_minimum", width=225)
    suggested = recommendations(projects, count, minimum)
    cutoff = finalist_cutoff(projects, suggested, count)
    overrides = batch.overrides
    selected = selected_urls(projects, suggested, overrides)
    if needs_confirmation:
        selected = tuple(url for url in selected if url in confirmed)
    summary = st.columns(3)
    flags = {item.url: review_flags(item, by_url[item.url], minimum, cutoff) for item in projects}
    pending = {item.url for item in projects if item.url not in batch.eligibility} if needs_confirmation else set()
    summary[0].metric("Recommended", len(suggested), border=True)
    summary[1].metric("Flagged for judges", sum(bool(items) or url in pending for url, items in flags.items()), border=True)
    summary[2].metric("Selected for confirmation", len(selected), border=True)
    st.dataframe(pd.DataFrame([{
        "Project": by_url[item.url].name, "Score": item.score,
        **({"Eligibility": batch.eligibility.get(item.url, ("Pending", ""))[0]} if needs_confirmation else {}),
        "Recommendation": "Recommend" if item.url in suggested else "",
        "Shortlist": "Selected" if item.url in selected else "",
        "Review flags": " · ".join(flags[item.url]),
        "Override reason": overrides[item.url].reason if item.url in overrides else "",
        **({"Eligibility reason": batch.eligibility.get(item.url, ("Pending", ""))[1]} if needs_confirmation else {}),
    } for item in projects]), hide_index=True, width="stretch",
        column_config={
            "Project": st.column_config.TextColumn(width=155),
            "Score": st.column_config.NumberColumn(format="%.2f", width=76),
            "Recommendation": st.column_config.TextColumn(width=139),
            "Shortlist": st.column_config.TextColumn(width=100),
            "Review flags": st.column_config.TextColumn(width="large"),
        })

    if needs_confirmation:
        eligibility_form(batch, by_url)

    with st.expander("Add or change a manual decision"):
        with st.form("manual_override"):
            url = st.selectbox("Project", list(by_url), format_func=lambda key: by_url[key].name)
            decision = st.selectbox("Decision", ["Include", "Exclude", "Follow recommendation"])
            reason = st.text_area("Reason for this decision", max_chars=600)
            if st.form_submit_button("Record decision"):
                if not reason.strip():
                    st.error("Enter a reason for the decision.")
                elif has_secret(reason):
                    st.error("Remove potential credentials from the decision reason.")
                elif decision == "Include" and needs_confirmation and url not in confirmed:
                    st.error("Confirm organizer eligibility before including this project.")
                else:
                    if decision == "Follow recommendation":
                        overrides.pop(url, None)
                    else:
                        overrides[url] = Override("include" if decision == "Include" else "exclude", reason.strip())
                    batch.override_log.append({
                        "Time (UTC)": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                        "Project": by_url[url].name, "Repository": url,
                        "Decision": decision, "Reason": reason.strip(),
                    })
                    batch.confirmed = None
                    st.rerun()
    if batch.override_log:
        with st.expander("Manual decision history"):
            st.dataframe(pd.DataFrame(batch.override_log), hide_index=True, width="stretch")
    if len(selected) > count:
        st.warning("The selection exceeds the available slots. Exclude a project or increase the slot count.")
    signature = (count, minimum, selected, tuple(sorted(overrides.items())))
    if st.button("Confirm first-round shortlist", type="primary", disabled=not selected or len(selected) > count):
        batch.confirmed = signature
    if batch.confirmed == signature:
        st.success(f"Confirmed {len(selected)} projects for the first-round shortlist.")
        csv_data, markdown_data = exports(selected, by_url, projects, overrides, competition.name)
        basename = "simulated-finalists" if simulated_batch() else "finalists"
        with st.container(horizontal=True):
            st.download_button("Download CSV", csv_data, f"{basename}.csv", "text/csv", icon=":material/download:")
            st.download_button("Download Markdown", markdown_data, f"{basename}.md", "text/markdown",
                               icon=":material/download:")


init_state()
app_sidebar()
active = st.session_state.page
saved_batch = active_batch()
batch = saved_batch.reviews if saved_batch else []
rubric = saved_batch.competition if saved_batch else st.session_state.config
editing = active in {"Configuration", "Import & review"}
staged_gallery = (
    active == "Project gallery" and st.session_state.queue
    and st.session_state.get("gallery_source") == "Staged repositories"
)
masthead(st.session_state.config if editing or staged_gallery else rubric,
         simulated_batch() and not editing and not staged_gallery)
if active == "Overview":
    overview(batch, rubric, confirmed_eligibility(saved_batch) if saved_batch else frozenset())
elif active == "Import & review":
    import_review()
elif active == "Project gallery":
    project_gallery(batch, rubric, st.session_state.queue)
elif active == "Project directory":
    project_directory(batch)
elif active == "Leaderboard":
    leaderboard(batch, rubric)
elif active == "Project review":
    project_review(batch, rubric)
elif active == "Finalist selector":
    finalist_selector(saved_batch)
else:
    configuration()
show_batch_picker()
