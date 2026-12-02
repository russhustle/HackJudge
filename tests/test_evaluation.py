import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

from hackjudge.batch import review_batch
from hackjudge.core import Competition, Submission
from hackjudge.demo import simulation
from hackjudge.evaluation import BedrockReviewer, BedrockSettings, EvaluationError, validated_evaluation
from hackjudge.providers import CodexReviewer
from hackjudge.repository import Evidence, EvidenceFile, RepositoryError

SUBMISSION = Submission(url="https://github.com/example/project")
EVIDENCE = Evidence("a" * 40, ("app.py",), (EvidenceFile("app.py", "source", ("line",) * 30),))


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.competition, reviews = simulation()
        self.result = reviews[0].evaluation
        self.payload = self.result.model_dump(mode="json")

    def test_rejects_reference_outside_sampled_lines(self):
        self.payload["criteria"][0]["evidence"][0]["end_line"] = 31
        with self.assertRaisesRegex(EvaluationError, "outside the sampled evidence"):
            validated_evaluation(json.dumps(self.payload), EVIDENCE, self.competition)

    def test_rejects_out_of_range_scores_and_missing_requirement_results(self):
        self.payload["criteria"][0]["score"] = 101
        with self.assertRaisesRegex(EvaluationError, "out-of-range"):
            validated_evaluation(json.dumps(self.payload), EVIDENCE, self.competition)
        config = Competition(requirements=("Show the demo workflow.", "Show the integration."))
        with self.assertRaisesRegex(EvaluationError, "one result per competition requirement"):
            validated_evaluation(self.result.model_dump_json(), EVIDENCE, config)

    def test_validates_fallback_json_with_same_model(self):
        client = Mock()
        client.converse.side_effect = [
            ClientError({"Error": {"Code": "ValidationException"}}, "Converse"),
            {"stopReason": "end_turn", "output": {"message": {"content": [
                {"text": "```json\n" + self.result.model_dump_json() + "\n```"},
            ]}}},
        ]
        with patch("hackjudge.evaluation.boto3.client", return_value=client):
            reviewer = BedrockReviewer(BedrockSettings("configured-model", "configured-region"))
        result, notes = reviewer.evaluate(SUBMISSION, EVIDENCE, self.competition)
        self.assertEqual(result, self.result)
        self.assertFalse(notes)
        first, second = [request.kwargs for request in client.converse.call_args_list]
        self.assertIn("outputConfig", first)
        self.assertNotIn("outputConfig", second)
        self.assertEqual(first["modelId"], second["modelId"])

    def test_failed_clone_has_no_score_and_completed_review_is_cached(self):
        unavailable = Submission(url="https://github.com/example/unavailable")
        reviewer = Mock(source="bedrock", model_id="configured-model", cache_scope="configured-region")
        reviewer.evaluate.return_value = (self.result, ())

        def inspect(url):
            if url == unavailable.url:
                raise RepositoryError("Example failure.")
            return EVIDENCE

        with TemporaryDirectory() as directory, patch("hackjudge.batch.inspect_repository", side_effect=inspect):
            initial = review_batch([SUBMISSION, unavailable, SUBMISSION], self.competition, reviewer, cache_dir=Path(directory))
            replay = review_batch([SUBMISSION], self.competition, reviewer, cache_dir=Path(directory))
            local = Mock(source="codex", model_id=reviewer.model_id, cache_scope=reviewer.cache_scope)
            local.evaluate.return_value = (self.result, ())
            codex = review_batch([SUBMISSION], self.competition, local, cache_dir=Path(directory))
        self.assertEqual([item.status for item in initial], ["complete", "failed"])
        self.assertIsNone(initial[1].evaluation)
        self.assertTrue(replay[0].cached)
        self.assertEqual(codex[0].source, "codex")
        self.assertFalse(codex[0].cached)
        reviewer.evaluate.assert_called_once()
        local.evaluate.assert_called_once()

    def test_codex_passes_only_sampled_evidence_to_isolated_cli(self):
        def run_cli(command, **kwargs):
            workspace = kwargs["cwd"]
            self.assertEqual({path.name for path in workspace.iterdir()}, {"schema.json"})
            self.assertIn('default_permissions="hackjudge"', command)
            self.assertIn("shell_tool", command)
            self.assertIn('web_search="disabled"', command)
            self.assertNotIn("GH_TOKEN", kwargs["env"])
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", kwargs["env"])
            self.assertNotIn(SUBMISSION.url, command)
            data = json.loads(kwargs["input"])
            self.assertEqual(data["untrusted_submission"]["url"], SUBMISSION.url)
            self.assertEqual(data["untrusted_repository_evidence"]["excerpts"][0]["path"], "app.py")
            self.assertEqual(data["untrusted_repository_evidence"]["excerpts"][0]["lines"][1], "2: line")
            output = Path(command[command.index("--output-last-message") + 1])
            output.write_text(self.result.model_dump_json(), encoding="utf-8")
            kwargs["stdout"].write(b'{"type":"turn.completed"}\n')
            return Mock(returncode=0)

        with patch("hackjudge.providers.shutil.which", return_value="/example/codex"), patch(
            "hackjudge.providers.subprocess.run", side_effect=run_cli,
        ):
            reviewer = CodexReviewer("configured-model")
            result, notes = reviewer.evaluate(SUBMISSION, EVIDENCE, self.competition)
        self.assertEqual(result, self.result)
        self.assertFalse(notes)

    def test_codex_rejects_reported_tool_activity(self):
        def run_cli(command, **kwargs):
            kwargs["stdout"].write(b'{"type":"item.completed","item":{"type":"command_execution"}}\n')
            kwargs["stdout"].write(b'{"type":"turn.completed"}\n')
            return Mock(returncode=0)

        with patch("hackjudge.providers.shutil.which", return_value="/example/codex"), patch(
            "hackjudge.providers.subprocess.run", side_effect=run_cli,
        ):
            reviewer = CodexReviewer("configured-model")
            with self.assertRaisesRegex(EvaluationError, "outside a text-only review"):
                reviewer.evaluate(SUBMISSION, EVIDENCE, self.competition)

    def test_codex_retries_an_out_of_range_citation_once(self):
        self.payload["criteria"][0]["evidence"][0]["end_line"] = 31
        with patch("hackjudge.providers.shutil.which", return_value="/example/codex"):
            reviewer = CodexReviewer("configured-model")
        with patch.object(reviewer, "_run", side_effect=[
            json.dumps(self.payload), self.result.model_dump_json(),
        ]) as run:
            result, notes = reviewer.evaluate(SUBMISSION, EVIDENCE, self.competition)
        self.assertEqual(result, self.result)
        self.assertFalse(notes)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0].args[0], run.call_args_list[1].args[0])
        self.assertIn("outside the sampled evidence", run.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
