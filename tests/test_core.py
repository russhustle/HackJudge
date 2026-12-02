import unittest

from hackjudge.core import (
    Competition,
    Criterion,
    RankedProject,
    ranked_projects,
    recommendations,
    weighted_total,
)
from hackjudge.demo import simulation
from hackjudge.inputs import canonical_repo_url, parse_submissions
from hackjudge.sessions import session_competition


class RepoInputTests(unittest.TestCase):
    def test_normalizes_and_merges_duplicate_csv_metadata(self):
        submissions, errors = parse_submissions(
            "https://GitHub.com/Example/Repo.git/",
            "repo_url,project_name,description\nhttps://github.com/example/repo,Sample,A project\n",
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(submissions), 1)
        self.assertEqual(submissions[0].url, "https://github.com/example/repo")
        self.assertEqual(submissions[0].name, "Sample")

    def test_rejects_non_repository_urls(self):
        for url in (
            "http://github.com/a/b",
            "https://www.github.com/a/b",
            "https://github.com.evil.test/a/b",
            "https://github.com@evil.test/a/b",
            "https://user@github.com/a/b",
            "https://github.com:443/a/b",
            "https://github.com/a/b/tree/main",
            "https://github.com/a/b?ref=main",
            "https://github.com/a/b#readme",
            "https://github.com/a/%2e%2e",
            "https://github.com/a/..",
            "https://github.com/a/repo.git.git",
            "https://github.com/a/.",
            "https://github.com/a/b\n?x=1",
            "https://github.com/a/b\n",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                canonical_repo_url(url)


class RankingTests(unittest.TestCase):
    def test_builder_loft_weights_and_innovation_tiebreak(self):
        self.assertEqual([tuple(item.weight for item in session_competition(day).criteria) for day in range(1, 5)],
                         [(25, 25, 25, 25)] * 3 + [(30, 20, 20, 30)])
        competition = session_competition(2)
        _, reviews = simulation()
        first, second = reviews[:2]

        def scored(review, scores):
            return review.model_copy(update={"evaluation": review.evaluation.model_copy(update={
                "criteria": tuple(criterion.model_copy(update={"score": score})
                                  for criterion, score in zip(review.evaluation.criteria, scores)),
            })})

        lower_innovation = scored(second, (80, 100, 80, 80))
        higher_innovation = scored(first, (100, 80, 80, 80))
        confirmed = frozenset({first.submission.url, second.submission.url})
        projects = ranked_projects([lower_innovation, higher_innovation], competition, confirmed)
        self.assertEqual(recommendations(projects[::-1], 1, 80), (first.submission.url,))

    def test_weighted_total_uses_batch_weights(self):
        config = Competition(criteria=tuple(
            Criterion(label=name, weight=weight)
            for name, weight in zip(("A", "B", "C", "D"), (40, 30, 20, 10))
        ))
        self.assertEqual(weighted_total((100, 80, 70, 50), config), 83)
        with self.assertRaises(ValueError):
            weighted_total((101, 80, 70, 50), config)

    def test_rejects_invalid_rubric(self):
        with self.assertRaises(ValueError):
            Competition(criteria=tuple(Criterion(label=str(i), weight=20) for i in range(4)))

    def test_recommends_highest_eligible_with_stable_ties_and_inclusive_minimum(self):
        projects = [
            RankedProject("b", 82, "high", True),
            RankedProject("a", 82, "medium", True),
            RankedProject("uncertain", 100, "low", True),
            RankedProject("incomplete", 99, "high", False),
            RankedProject("failed", None, None, False),
            RankedProject("too-low", 81.99, "high", True),
        ]
        self.assertEqual(recommendations(projects, 2, 82), ("a", "b"))
        self.assertEqual(recommendations(projects, 1, 82), ("a",))


if __name__ == "__main__":
    unittest.main()
