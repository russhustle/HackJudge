"""Configure the review provider and invoke the signed-in local Codex CLI."""

import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from typing import BinaryIO

from hackjudge.core import Competition, Evaluation, ReviewProvider, Submission
from hackjudge.evaluation import (
    OUTPUT_SCHEMA, SYSTEM, BedrockReviewer, BedrockSettings, EvaluationError, Reviewer,
    review_payload, validated_evaluation,
)
from hackjudge.repository import Evidence

CODEX_TIMEOUT = 180
CODEX_OUTPUT_LIMIT = 64_000
CODEX_EVENT_LIMIT = 1_000_000
CODEX_FEATURES_OFF = (
    "shell_tool", "unified_exec", "view_image", "apps", "plugins", "browser_use",
    "computer_use", "in_app_browser", "multi_agent", "multi_agent_v2", "skill_search",
    "skill_mcp_dependency_install", "auth_elicitation",
)


def codex_model_default() -> str:
    configured = os.getenv("CODEX_MODEL_ID", "").strip()
    if configured:
        return configured
    home = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex").expanduser()
    try:
        with (home / "config.toml").open("rb") as file:
            model = tomllib.load(file).get("model", "")
    except (OSError, tomllib.TOMLDecodeError):
        return ""
    return model.strip() if isinstance(model, str) else ""


class CodexReviewer:
    source: ReviewProvider = "codex"
    cache_scope = "codex-cli"

    def __init__(self, model_id: str):
        executable = shutil.which("codex")
        if not executable:
            raise EvaluationError("Install the Codex CLI and put codex on PATH.")
        model_id = model_id.strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", model_id):
            raise EvaluationError("Enter a valid Codex model ID or set CODEX_MODEL_ID.")
        self.model_id = model_id
        self.executable = str(Path(executable).resolve())

    def evaluate(
        self, submission: Submission, evidence: Evidence, competition: Competition,
    ) -> tuple[Evaluation, tuple[str, ...]]:
        prompt = review_payload(submission, evidence, competition)
        text = self._run(prompt)
        try:
            return validated_evaluation(text, evidence, competition)
        except EvaluationError as error:
            reason = str(error)
        return validated_evaluation(self._run(prompt, reason), evidence, competition)

    def _run(self, prompt: str, retry_reason: str = "") -> str:
        instructions = SYSTEM + "\nReturn the review directly using only the input. Do not use tools."
        if retry_reason:
            instructions += "\nCorrect this validation issue in the new response. " + retry_reason
        with (TemporaryDirectory(prefix="hackjudge-codex-") as temp,
              TemporaryFile() as log, TemporaryFile() as events):
            directory = Path(temp).resolve()
            schema = directory / "schema.json"
            output = directory / "review.json"
            schema.write_text(json.dumps(OUTPUT_SCHEMA), encoding="utf-8")
            command = [
                self.executable, "exec", "--ephemeral", "--ignore-user-config", "--ignore-rules",
                "--skip-git-repo-check", "--strict-config", "--color=never", "--json",
                f"--model={self.model_id}", "--output-schema", str(schema),
                "--output-last-message", str(output),
                "-c", 'approval_policy="never"',
                "-c", 'default_permissions="hackjudge"',
                "-c", 'permissions.hackjudge.filesystem={":minimal"="read"}',
                "-c", "permissions.hackjudge.network.enabled=false",
                "-c", 'web_search="disabled"',
                "-c", "project_doc_max_bytes=0",
                "-c", "mcp_servers={}",
                "-c", "features.skip_host_skill_discovery=true",
                "-c", "suppress_unstable_features_warning=true",
                "-c", "developer_instructions=" + json.dumps(instructions),
            ]
            for feature in CODEX_FEATURES_OFF:
                command.extend(("--disable", feature))
            command.append("-")
            env = {
                key: os.environ[key] for key in (
                    "HOME", "USERPROFILE", "PATH", "SYSTEMROOT", "WINDIR", "CODEX_HOME",
                    "TMPDIR", "TEMP", "LANG", "LC_ALL", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR",
                ) if key in os.environ
            }
            try:
                completed = subprocess.run(
                    command, input=prompt.encode("utf-8"), cwd=directory, env=env,
                    stdout=events, stderr=log, timeout=CODEX_TIMEOUT, check=False,
                )
            except subprocess.TimeoutExpired:
                raise EvaluationError("The local Codex review timed out.") from None
            except OSError:
                raise EvaluationError("Could not start the local Codex CLI.") from None
            if completed.returncode:
                log.seek(max(0, log.tell() - 32_000))
                raise _codex_failure(log.read().decode("utf-8", errors="replace").casefold())
            _verify_codex_events(events)
            try:
                with output.open("rb") as file:
                    raw = file.read(CODEX_OUTPUT_LIMIT + 1)
                if len(raw) > CODEX_OUTPUT_LIMIT:
                    raise EvaluationError("Codex returned an oversized review.")
                return raw.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                raise EvaluationError("Codex returned no readable review JSON.") from None


def _codex_failure(log: str) -> EvaluationError:
    if any(term in log for term in ("rate limit", "usage limit", "rate_limit", "quota")):
        return EvaluationError("Codex reached an account or model usage limit.")
    if any(term in log for term in ("unauthorized", "not logged in", "invalid token", "401")):
        return EvaluationError("Codex could not authenticate. Run codex login in your terminal.")
    if "unsupported" in log and "model" in log:
        return EvaluationError("The configured model is unavailable to this Codex login.")
    return EvaluationError("The local Codex review failed. Check your CLI version, login, model, and network.")


def _verify_codex_events(events: BinaryIO) -> None:
    if events.tell() > CODEX_EVENT_LIMIT:
        raise EvaluationError("The Codex review exceeded the activity log limit.")
    events.seek(0)
    completed = False
    try:
        for raw in events:
            event = json.loads(raw)
            if event["type"].startswith("item.") and event["item"]["type"] not in {"reasoning", "agent_message"}:
                raise EvaluationError("Codex reported activity outside a text-only review.")
            completed |= event["type"] == "turn.completed"
    except (ValueError, KeyError, TypeError, AttributeError):
        raise EvaluationError("Codex returned an unreadable activity log.") from None
    if not completed:
        raise EvaluationError("Codex did not report a completed review.")


def create_reviewer(
    provider: ReviewProvider, codex_model: str = "", *, bedrock_settings: BedrockSettings | None = None,
) -> Reviewer:
    if provider == "codex":
        return CodexReviewer(codex_model or codex_model_default())
    return BedrockReviewer(bedrock_settings or BedrockSettings.resolve())
