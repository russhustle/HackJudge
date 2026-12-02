# HackJudge AI

HackJudge AI helps organizers review public GitHub submissions for the AWS re:Invent 2026 Prompt and Circumstance hackathon. It assesses sampled repository evidence against a fixed rubric using Amazon Bedrock or the signed-in local Codex CLI. Organizers can inspect the results and confirm their own shortlist.

## Run locally

Install Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). Run these commands from the repository root. uv uses Python 3.12 and installs the versions in `uv.lock`.

```sh
uv sync --locked
uv run --locked streamlit run app.py --server.address 127.0.0.1
```

Open the local URL printed by Streamlit. Select **Load simulated batch** to try the project gallery, leaderboard, review details, and finalist selector without AWS or GitHub access. The seven fictional projects include an incomplete review and a failed clone. The app labels simulated views and exports. [Screenshot walkthrough](docs/walkthrough.md)

## Configure Amazon Bedrock

Open **Import & review** and select **Amazon Bedrock**. Enter the Bedrock region and the model or inference profile ID. To use a named AWS profile, enter the name of a profile configured on the machine running HackJudge. For a local AWS IAM Identity Center profile, sign in with `aws sso login --profile YOUR_PROFILE`.

If you already configured the app with environment variables, leave the fields blank to use those settings. A blank **AWS profile** uses Boto3's default credential lookup, which can use `AWS_PROFILE`, an assigned role, or temporary credentials. To configure the environment, set these variables in the shell that starts Streamlit.

```sh
export AWS_PROFILE='YOUR_PROFILE'
export AWS_REGION='YOUR_REGION'
export BEDROCK_MODEL_ID='YOUR_MODEL_OR_INFERENCE_PROFILE_ID'
```

Choose a model or inference profile available to your AWS account that supports Converse with text input, system prompts, and at least 3,800 output tokens. Grant the identity `bedrock:InvokeModel` for the selected resource and any destination model resources required by the inference profile. HackJudge uses native structured output when Bedrock accepts it. The fallback requests JSON through the prompt and applies the same Python validation. [Converse API](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html) · [Bedrock structured outputs](https://docs.aws.amazon.com/bedrock/latest/userguide/structured-output.html)

Restart Streamlit after changing shell variables. The fields in **Import & review** apply to the next review in the current Streamlit session. The app submits sampled repository text and submission metadata through the configured Bedrock region.

## Configure local Codex

Install the Codex CLI and run `codex login` if needed. HackJudge AI was verified with Codex CLI 0.172.0. Choose **Local Codex** on **Import & review** and enter a model available to your login. The field uses `CODEX_MODEL_ID` or the top-level `model` setting from the Codex configuration when present.

The CLI runs on your machine and sends sampled repository text and submission metadata to OpenAI for inference. This provider uses your Codex account's model access and usage limits. [Codex CLI reference](https://developers.openai.com/codex/cli/reference)

## Review a batch

1. Open **Configuration**. Day 2, **Prompt and Circumstance**, is the default. To change sessions, pick a **Builder Loft session** and select **Load session rules**. Days 1–3 use four equal weights. Day 4 weights innovation, execution, impact, and storytelling at 30, 20, 20, and 30 points. The supplied Day 3 rules leave the required AWS services TBD. Confirm the services with the organizer before recording Day 3 eligibility.
2. Open **Import & review**. Paste one HTTPS GitHub repository URL per line, upload a CSV, or use both. The CSV needs a `repo_url` column. It can also have `project_name`, `description`, and `demo_evidence`. Select **Stage 24 public examples** to add AWS sample repositories to the staged list. [Bulk sample CSV](examples/public-repositories.csv)
3. Choose a review provider and select **Stage submissions**, then **Review repositories**. The batch retains the rubric, provider, and model chosen at review time. Each result shows its review status and analyzed commit when available.
4. Use **Project gallery** to browse staged repositories and open review cards. Use **Project directory** for a searchable table and **Leaderboard** to compare criteria and totals. Open **Project review** to inspect justifications and fixed-commit evidence links.
5. In **Finalist selector**, open **Verify organizer eligibility** for a Builder Loft batch. Check the entry records and live demo, then record a decision and reason. Set the slot count and minimum recommended score. Review any overrides, confirm the first-round shortlist, and download CSV or Markdown.

Each criterion is scored out of 100. Python computes the total by multiplying each score by its point weight, dividing by 100, and adding the four contributions. Equal totals are ordered by technical innovation and originality when that criterion is present. Canonical repository URLs give any remaining ties a stable display order.

Recommendations require a complete review and medium or high confidence. A Builder Loft project also needs organizer-confirmed eligibility before it can enter the shortlist, including by manual inclusion. For batches with no organizer checks, recommendations require all repository requirements to be marked met. Scores within three points of the minimum or the last available recommended slot are flagged. Organizers decide who advances and who wins.

The default criteria use anchored scoring bands. Review summaries frame evidence gaps as neutral questions for judges. [Hackathon Radar rubric guidance](https://www.hackathonradar.com/skills/judging-rubric-generator) · [Hackathon Radar submission review guidance](https://github.com/Hackathon-Radar/skills/blob/main/skills/submission-reviewer/SKILL.md)

## Verify the live review path

Run the same pipeline on the three example repositories after configuring either provider. The command prints the provider, model, commit, review status, and score where available. It exits successfully only when all three reviews complete.

```sh
uv run --locked python -m hackjudge.demo --provider bedrock
uv run --locked python -m hackjudge.demo --provider codex
```

The app reuses valid cached results by default. To capture a fresh run, point `HACKJUDGE_CACHE_DIR` at a new directory. Scores are specific to the chosen provider and model.

Run the local checks without AWS access.

```sh
uv run --locked python -m unittest discover -s tests
```

## Architecture

Streamlit manages the workflow. Pandas supplies tables and chart data. Git reads a shallow bare clone in a temporary directory. A review provider sends the sampled evidence and fixed rubric to Bedrock Converse through Boto3 or to the local Codex CLI. Pydantic validates the response shape. Python checks scoring bounds, required IDs, and citation coordinates. A shared pool processes up to three submissions at a time in each app process.

Completed reviews are cached in `.hackjudge/cache`. The key includes the analyzed commit, provider, model, Bedrock region when applicable, prompt version, evidence and submission metadata hash, and rubric hash. A file lock prevents simultaneous calls for the same key, and cache writes use an atomic replacement.

## Security and limitations

- The Git inspector accepts exact `github.com` repository roots over HTTPS. Git redirects, interactive authentication, inherited Git settings, hooks, submodules, and checkout are disabled. The app reads trees and blobs. It never runs project code or installs project dependencies.
- Each clone has a 30-second deadline and a monitored 48 MiB storage limit. Individual blobs are capped at 48 KB. The app samples at most 22 files and sends at most 64 KB of serialized repository evidence. Large repositories, binaries, common credential formats, generated files, and dependency trees are omitted or rejected. Credential filtering is pattern-based.
- Repository files and submission metadata are untrusted. Each provider receives instructions to ignore embedded requests. The app validates citation coordinates, which establishes that the cited lines were supplied. Judges still need to check whether those lines support the claim.
- The Codex CLI starts an ephemeral session in a temporary directory after the Git clone has been cleaned up. HackJudge disables shell, web search, browser, agents, and connector tools, restricts tool filesystem and network permissions, and rejects responses that report tool activity.
- Static evidence can support implementation and configuration claims. The app does not run tests, follow demo links, or verify deployment and live execution. Evidence may be missing from the sample.
- The dashboard has no authentication and is intended for a trusted local organizer. Batch configuration, review navigation, and manual decisions live in the browser session. Export the confirmed shortlist before closing it. Keep the local cache private if submission metadata is sensitive.
