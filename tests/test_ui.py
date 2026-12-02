import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

from hackjudge.demo import simulation
from hackjudge.repository import Evidence, EvidenceFile


class OfflineWorkflowTests(unittest.TestCase):
    def test_simulated_batch_through_manual_selection(self):
        app = AppTest.from_file("../app.py", default_timeout=30).run()

        def button(label):
            return next(widget for widget in app.button if widget.label == label)

        def navigate(page):
            app.radio(key="page").set_value(page).run()
            self.assertFalse(app.exception)

        button("Explore simulated results").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.metric[0].value, "7")
        self.assertEqual(len(app.get("vega_lite_chart")), 2)

        navigate("Project directory")
        app.text_input[0].set_value("GridScout").run()
        self.assertEqual(list(app.dataframe[0].value["Project"]), ["GridScout"])
        button("Open review").click().run()
        self.assertIn("Rubric & evidence", [tab.label for tab in app.tabs])
        self.assertEqual(len(app.get("progress")), 4)

        navigate("Leaderboard")
        leaderboard = app.dataframe[0].value
        self.assertEqual(leaderboard.iloc[0]["Project"], "GridScout")
        self.assertTrue(leaderboard["Total"].isna().iloc[-1])
        self.assertEqual(leaderboard.iloc[-1]["Status"], "Failed")

        navigate("Finalist selector")
        app.number_input(key="shortlist_count").set_value(4).run()
        app.selectbox[0].set_value("https://github.com/hackjudge-demo/relay")
        app.selectbox[1].set_value("Include")
        app.text_area[0].set_value("Judges reviewed the demo separately.")
        button("Record decision").click().run()
        self.assertTrue(button("Confirm first-round shortlist").disabled)
        app.number_input(key="shortlist_count").set_value(5)
        app.number_input(key="shortlist_minimum").set_value(85).run()
        button("Confirm first-round shortlist").click().run()
        self.assertEqual(len(app.get("download_button")), 2)
        self.assertIn("Judges reviewed the demo separately.", app.dataframe[0].value["Override reason"].to_list())
        navigate("Overview")
        navigate("Finalist selector")
        self.assertEqual(app.number_input(key="shortlist_count").value, 5)
        self.assertEqual(app.number_input(key="shortlist_minimum").value, 85)
        self.assertEqual(len(app.get("download_button")), 2)

    def test_public_examples_can_be_staged_twice_and_browsed_without_reviews(self):
        app = AppTest.from_file("../app.py", default_timeout=30).run()
        app.radio(key="page").set_value("Import & review").run()

        def click(label):
            next(widget for widget in app.button if widget.label == label).click().run()
            self.assertFalse(app.exception)

        app.text_area[0].set_value("https://github.com/AWS-Samples/amazon-bedrock-rag.git")
        click("Stage submissions")
        click("Stage 24 public examples")
        self.assertEqual(len(app.dataframe[0].value), 24)
        click("Stage 24 public examples")
        self.assertEqual(len(app.dataframe[0].value), 24)
        click("Browse staged repositories")
        self.assertEqual(len(app.get("link_button")), 9)
        app.selectbox[0].set_value(3).run()
        self.assertEqual(len(app.get("link_button")), 6)
        app.text_input[0].set_value("bedrock-audio").run()
        links = app.get("link_button")
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0].proto.url, "https://github.com/aws-samples/amazon-bedrock-audio-summarizer")
        click("Load simulated batch")
        app.radio(key="page").set_value("Import & review").run()
        click("Browse staged repositories")
        self.assertEqual(app.radio(key="gallery_source").value, "Staged repositories")
        self.assertEqual(len(app.get("link_button")), 9)
        app.radio(key="gallery_source").set_value("Review results").run()
        self.assertFalse(app.exception)
        self.assertEqual(sum(widget.label == "Open review" for widget in app.button), 7)

    def test_review_gallery_filters_and_opens_the_project(self):
        app = AppTest.from_file("../app.py", default_timeout=30).run()
        next(widget for widget in app.button if widget.label == "Explore simulated results").click().run()
        app.radio(key="page").set_value("Project gallery").run()
        app.selectbox[0].set_value("Failed").run()
        reviews = [widget for widget in app.button if widget.label == "Open review"]
        self.assertEqual(len(reviews), 1)
        reviews[0].click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any(note.value == "Simulated GitHub clone failure." for note in app.warning))

    def test_reviewing_two_repositories_separately_keeps_both_on_the_leaderboard(self):
        _, reviews = simulation()
        sample = reviews[0].evaluation
        evidence = Evidence("a" * 40, ("app.py",), (EvidenceFile("app.py", "source", ("line",) * 30),))
        reviewer = Mock(source="codex", model_id="judge-model", cache_scope="codex-cli")
        reviewer.evaluate.side_effect = (
            lambda submission, *_: (sample.model_copy(update={"project_name": submission.display_name}), ())
        )
        with TemporaryDirectory() as directory, patch.dict("os.environ", {"HACKJUDGE_CACHE_DIR": directory}), patch(
            "hackjudge.providers.create_reviewer", return_value=reviewer,
        ), patch("hackjudge.batch.inspect_repository", return_value=evidence):
            app = AppTest.from_file("../app.py", default_timeout=30).run()
            app.radio(key="page").set_value("Import & review").run()
            app.radio(key="review_provider").set_value("codex").run()
            for repository in ("first", "second", "FIRST.git"):
                app.text_area[0].set_value(f"https://github.com/example/{repository}")
                next(widget for widget in app.button if widget.label == "Stage submissions").click().run()
                next(widget for widget in app.button if widget.label == "Review 1 repository").click().run()
                self.assertFalse(app.exception)
                if repository == "first":
                    app.radio(key="page").set_value("Finalist selector").run()
                    next(widget for widget in app.selectbox if widget.label == "Decision").set_value("Exclude")
                    next(widget for widget in app.text_area if widget.label == "Reason for this decision").set_value(
                        "The organizer recorded a decision for the first project."
                    )
                    next(widget for widget in app.button if widget.label == "Record decision").click().run()
                    app.radio(key="page").set_value("Import & review").run()

            app.radio(key="page").set_value("Leaderboard").run()
            self.assertEqual(list(app.dataframe[0].value["Project"]), ["first", "second"])
            app.radio(key="page").set_value("Finalist selector").run()
            self.assertIn("The organizer recorded a decision for the first project.",
                          app.dataframe[0].value["Override reason"].to_list())
            self.assertEqual(app.metric[0].value, "0")
            self.assertEqual(list(app.dataframe[0].value["Eligibility"]), ["Pending", "Pending"])

            next(widget for widget in app.selectbox if widget.label == "Decision").set_value("Include")
            next(widget for widget in app.text_area if widget.label == "Reason for this decision").set_value("Include by request.")
            next(widget for widget in app.button if widget.label == "Record decision").click().run()
            self.assertIn("Confirm organizer eligibility", app.error[0].value)

            next(widget for widget in app.selectbox if widget.label == "Project to verify").set_value(
                "https://github.com/example/second"
            )
            next(widget for widget in app.text_area if widget.label == "Eligibility reason").set_value(
                "Organizer verified the entry records and witnessed a Bedrock model call in the live demo."
            )
            next(widget for widget in app.button if widget.label == "Record eligibility").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[0].value, "1")
            self.assertEqual(list(app.dataframe[0].value["Eligibility"]), ["Pending", "Confirmed"])

    def test_bedrock_can_be_configured_and_used_from_import_page(self):
        _, reviews = simulation()
        evidence = Evidence("c" * 40, ("app.py",), (EvidenceFile("app.py", "source", ("line",) * 30),))
        client = Mock()
        client.converse.return_value = {
            "stopReason": "end_turn",
            "output": {"message": {"content": [{"text": reviews[0].evaluation.model_dump_json()}]}},
        }
        with TemporaryDirectory() as directory, patch.dict("os.environ", {
            "AWS_REGION": "", "BEDROCK_MODEL_ID": "", "HACKJUDGE_CACHE_DIR": directory,
        }), patch("hackjudge.evaluation.boto3.Session") as session, patch(
            "hackjudge.batch.inspect_repository", return_value=evidence,
        ):
            session.return_value.client.return_value = client
            app = AppTest.from_file("../app.py", default_timeout=30).run()
            app.radio(key="page").set_value("Import & review").run()
            next(widget for widget in app.text_input if widget.label == "AWS profile").set_value("hackjudge")
            next(widget for widget in app.text_input if widget.label == "Bedrock region").set_value("us-east-1")
            next(widget for widget in app.text_input if widget.label == "Bedrock model or inference profile ID").set_value(
                "us.amazon.nova-2-lite-v1:0"
            ).run()
            app.radio(key="page").set_value("Overview").run()
            app.radio(key="page").set_value("Import & review").run()
            app.text_area[0].set_value("https://github.com/example/submission")
            next(widget for widget in app.button if widget.label == "Stage submissions").click().run()
            next(widget for widget in app.button if widget.label == "Review 1 repository").click().run()
            self.assertFalse(app.exception)
            session.assert_called_once_with(profile_name="hackjudge")
            self.assertEqual(session.return_value.client.call_args.args, ("bedrock-runtime",))
            self.assertEqual(session.return_value.client.call_args.kwargs["region_name"], "us-east-1")
            self.assertEqual(client.converse.call_args.kwargs["modelId"], "us.amazon.nova-2-lite-v1:0")
            self.assertTrue(any("1 of 1 reviews completed" in message.value for message in app.success))

    def test_import_runs_converse_and_keeps_the_batch_rubric(self):
        _, reviews = simulation()
        sample = reviews[0].evaluation
        evidence = Evidence("a" * 40, ("app.py",), (EvidenceFile("app.py", "source", ("line",) * 30),))
        client = Mock()
        client.converse.return_value = {
            "stopReason": "end_turn",
            "output": {"message": {"content": [{"text": sample.model_dump_json()}]}},
        }
        with TemporaryDirectory() as directory, patch.dict("os.environ", {
            "AWS_REGION": "test-region",
            "BEDROCK_MODEL_ID": "test-model",
            "HACKJUDGE_CACHE_DIR": directory,
        }), patch("hackjudge.evaluation.boto3.client", return_value=client), patch(
            "hackjudge.batch.inspect_repository", return_value=evidence,
        ) as inspect:
            app = AppTest.from_file("../app.py", default_timeout=30).run()
            app.radio(key="page").set_value("Import & review").run()
            app.text_area[0].set_value(
                "https://github.com/example/submission\nhttps://github.com/Example/Submission.git"
            )
            next(widget for widget in app.button if widget.label == "Stage submissions").click().run()
            next(widget for widget in app.button if widget.label == "Review 1 repository").click().run()
            self.assertFalse(app.exception)
            inspect.assert_called_once_with("https://github.com/example/submission")
            client.converse.assert_called_once()

            app.radio(key="page").set_value("Configuration").run()
            app.number_input[0].set_value(40)
            app.number_input[1].set_value(10)
            next(widget for widget in app.button if widget.label == "Save competition").click().run()
            self.assertFalse(app.error)
            app.radio(key="page").set_value("Leaderboard").run()
            self.assertEqual(app.dataframe[0].value.iloc[0]["Total"], 89.75)
            self.assertIn("1. Technical innovation and originality (25%)", app.dataframe[0].value.columns)

            app.radio(key="page").set_value("Import & review").run()
            app.text_area[0].set_value("https://github.com/example/another-submission")
            next(widget for widget in app.button if widget.label == "Stage submissions").click().run()
            next(widget for widget in app.button if widget.label == "Review 1 repository").click().run()
            app.radio(key="page").set_value("Leaderboard").run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.dataframe[0].value), 1)
            self.assertIn("1. Technical innovation and originality (40%)", app.dataframe[0].value.columns)
            app.selectbox(key="batch_picker").set_value(0).run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.dataframe[0].value), 1)
            self.assertIn("1. Technical innovation and originality (25%)", app.dataframe[0].value.columns)

    def test_codex_batch_opens_evidence_without_aws_configuration(self):
        _, reviews = simulation()
        sample = reviews[0].evaluation
        evidence = Evidence("b" * 40, ("app.py",), (EvidenceFile("app.py", "source", ("line",) * 30),))
        reviewer = Mock(source="codex", model_id="local-configured", cache_scope="codex-cli")
        reviewer.evaluate.return_value = (sample, ())
        with TemporaryDirectory() as directory, patch.dict("os.environ", {
            "AWS_REGION": "", "BEDROCK_MODEL_ID": "", "HACKJUDGE_CACHE_DIR": directory,
        }), patch("hackjudge.providers.create_reviewer", return_value=reviewer) as create, patch(
            "hackjudge.batch.inspect_repository", return_value=evidence,
        ):
            app = AppTest.from_file("../app.py", default_timeout=30).run()
            app.radio(key="page").set_value("Import & review").run()
            app.radio(key="review_provider").set_value("codex").run()
            app.text_input[0].set_value("local-configured")
            app.text_area[0].set_value("https://github.com/example/submission")
            next(widget for widget in app.button if widget.label == "Stage submissions").click().run()
            next(widget for widget in app.button if widget.label == "Review 1 repository").click().run()
            self.assertFalse(app.exception)
            create.assert_called_once_with("codex", "local-configured")

            app.radio(key="page").set_value("Project review").run()
            self.assertFalse(app.exception)
            self.assertTrue(any(item.value == "Complete review · Local Codex" for item in app.caption))
            self.assertTrue(any(item.value == "Review model  local-configured" for item in app.text))
            self.assertEqual(len(app.get("link_button")), 6)

if __name__ == "__main__":
    unittest.main()
