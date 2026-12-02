# Walk through HackJudge AI

Use 24 public AWS sample repositories to try bulk import. Then use the simulated batch to inspect scores, evidence, and the finalist workflow without service credentials.

## 1. Stage a batch

1. Open **Import & review** and select **Stage 24 public examples**. The staged list shows 24 repositories in a new session.
2. To stage your own entries, paste one GitHub repository URL per line or upload a CSV with a `repo_url` column. Select **Stage submissions** to build the staged list. The app combines both inputs and removes duplicate repository URLs. A batch can contain up to 100 distinct repositories.

The public examples are also available as a CSV. [Download the 24-repository CSV](../examples/public-repositories.csv)

![Import screen with 24 staged public GitHub repositories](screenshots/bulk-import.png)

## 2. Browse the project gallery

Select **Browse staged repositories**. Search by project name, summary, or repository URL. Use **Page** to browse nine cards at a time. **View on GitHub** opens the public repository.

![Gallery of staged AWS sample repositories](screenshots/public-gallery.png)

## 3. Inspect scored projects

To review the full example batch, select Amazon Bedrock or Local Codex on **Import & review**. Select **Review 24 repositories**. The app reads sampled repository files, sends that evidence and the rubric to the chosen provider, and validates the response and its citation coordinates. Python calculates each weighted score. [Provider setup](../README.md#configure-amazon-bedrock)

To continue offline, select **Load simulated batch** in the sidebar. Open **Project gallery** and choose **Review results** if both project lists are available. Filter by review status and select **Open review** on a card. An incomplete review can have a provisional score. A failed review is unscored.

![Simulated project gallery with weighted scores and review statuses](screenshots/review-gallery.png)

## 4. Check evidence and choose finalists

In **Project review**, open **Rubric & evidence** to see each criterion’s score, justification, and cited file and line range. In a live review, the citation opens at the analyzed Git commit.

![Project review showing a criterion score, justification, and citation](screenshots/evidence.png)

In **Finalist selector**, set the slot count and minimum recommended score. Use **Add or change a manual decision** to record any override and its reason. Select **Confirm first-round shortlist** to make the CSV and Markdown exports available.

![Finalist selector showing recommendations, review flags, and the confirmation action](screenshots/shortlist.png)

[See the gallery on a phone](screenshots/gallery-mobile.png).
