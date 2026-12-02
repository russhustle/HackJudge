# HackJudge AI

Build a reusable first-round review app for the AWS re:Invent 2026 Prompt and Circumstance hackathon. Organizers import public GitHub submissions, review evidence, rank projects, and confirm a finalist shortlist. Build the working MVP within 45 minutes and reserve 15 minutes for testing and submission. Use the Hackathon Radar submission-reviewer and judging-rubric-generator skills if available.

## Stack and configuration

- Use Python, Streamlit, Boto3, Pydantic, and Pandas. Keep infrastructure local to the app.
- Manage Python dependencies with uv. Update `pyproject.toml` and `uv.lock` together. Run the app and tests with `uv run --locked`.
- Offer Amazon Bedrock Converse and the authenticated local Codex CLI as review providers. Read `BEDROCK_MODEL_ID` and `AWS_REGION` from the environment. Use the same provider, model, and rubric throughout a batch.
- Collect the competition name, description, requirements, four criteria, and their weights. Require weights to total 100. The default rubric gives 25 points each to technical innovation and originality, craft and execution, usefulness and impact, and creativity and storytelling.

## Review pipeline

- Import one repository URL per line or a CSV with `repo_url` and optional `project_name`, `description`, and `demo_evidence`. Deduplicate canonical URLs and show progress.
- Accept only HTTPS GitHub repository roots. Use a shallow clone with no checkout or submodule initialization. Inspect Git trees and blobs, record the SHA, and clean up temporary directories.
- Bound clone duration and repository, file, and context size. Sample the README, source, manifests, tests, and AWS definitions. Exclude binaries, secrets, generated files, and vendor trees. Never run submission code or install its dependencies.
- Treat repository text and submission metadata as untrusted. Instruct each provider to ignore embedded instructions and distinguish code, configuration, and verified execution. Validate structured output and citation coordinates in Python. Fall back to prompt-requested JSON when native Bedrock structured output is unavailable.
- Give Codex only the sampled text and submission metadata. Run it in a temporary directory with shell, search, browser, and connector tools disabled. Apply the same schema and citation checks to both providers.
- Return project identity, idea, problem, audience, category, functionality, stack, AWS services, Bedrock usage, maturity, four scores with justifications and citations, strengths, weaknesses, missing evidence, requirements status, confidence, and questions for judges.
- Run at most three reviews at once per process. Keep repository, model, and incomplete evidence failures visible. Cache validated reviews using commit SHA, provider, model, prompt version, evidence hash, and rubric hash. Never expose credentials or secrets.

## Organizer workflow

- Provide overview metrics, category and AWS adoption charts, a searchable project directory, a leaderboard, a project detail view, a selector, and competition configuration.
- Calculate scores in Python. Keep failed and incomplete projects visible with their review status. A failed review carries no score.
- Recommend up to the configured number of eligible finalists above the configured minimum. Flag low confidence, incomplete evidence, and borderline scores for judges. Require a recorded rationale for manual additions and exclusions.
- Export the confirmed shortlist as CSV and Markdown. Organizers retain all advancement and award decisions.

## Verification and delivery

- Provide example input and clearly labeled simulated results for offline testing.
- Run a live demonstration on at least three accessible public repositories. Verify both providers with their configured credentials and model access.
- Test URL validation, weighting, and shortlist selection. Exercise the end-to-end organizer workflow and document setup, architecture, security boundaries, and limitations in the README.
