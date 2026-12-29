import os
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from jobfinder import sources
from jobfinder.notifications import (
    canonical_company,
    load_company_names,
    resolve_company,
)
from jobfinder.util import parse_ats_url


class SourceAdapterTests(unittest.TestCase):
    def test_every_required_company_can_be_subscribed(self):
        catalog = Path(__file__).resolve().parents[1] / "sources.toml"
        config = tomllib.loads(catalog.read_text(encoding="utf-8"))
        names = load_company_names(catalog)
        for company in config["required_companies"]:
            self.assertIsNotNone(
                resolve_company(canonical_company(company), names), company
            )

    def test_required_company_catalog_is_fully_covered(self):
        catalog = Path(__file__).resolve().parents[1] / "sources.toml"
        config = tomllib.loads(catalog.read_text(encoding="utf-8"))
        self.assertEqual([], sources.untracked_required_companies(config))
        required = config["required_companies"]
        self.assertEqual(len(required), len({name.casefold() for name in required}))
        source_names = sources.required_company_source_names(config)
        self.assertIn("Tesla", config["required_companies"])
        self.assertIn("Simplify Summer 2027 list", source_names)

    @patch.object(sources, "get_json", return_value={"sha": "abc123"})
    def test_github_list_revision(self, get_json):
        revision = sources.github_list_revision({
            "urls": ["https://raw.githubusercontent.com/example/jobs/main/jobs.json"]
        })
        self.assertEqual("abc123", revision)
        self.assertIn("/repos/example/jobs/commits/main", get_json.call_args.args[0])

    @patch.object(sources, "get_json")
    def test_greenhouse_listing_defers_description(self, get_json):
        get_json.return_value = {
            "jobs": [{
                "id": 123,
                "title": "Software Intern",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/123",
                "location": {"name": "Remote"},
                "content": "large description that should not be copied",
            }]
        }
        jobs = sources.fetch_greenhouse("acme", "Acme")
        self.assertEqual("", jobs[0]["description"])
        self.assertNotIn("content=true", get_json.call_args.args[0])

    @patch.object(sources, "get_json")
    def test_smartrecruiters_listing(self, get_json):
        get_json.return_value = {
            "totalFound": 1,
            "content": [{
                "id": "743999",
                "name": "Data Engineering Intern",
                "releasedDate": "2026-10-01T00:00:00Z",
                "company": {"identifier": "Acme"},
                "location": {"fullLocation": "Boston, MA"},
                "typeOfEmployment": {"label": "Intern"},
            }],
        }
        jobs = sources.fetch_smartrecruiters("Acme", "Acme Corp")
        self.assertEqual(1, len(jobs))
        self.assertEqual("Intern", jobs[0]["employment_type"])
        self.assertEqual("smartrecruiters", parse_ats_url(jobs[0]["url"])["ats"])

    @patch.object(sources, "get_json")
    def test_rippling_merges_locations(self, get_json):
        get_json.return_value = [
            {"uuid": "12345678-1234-1234-1234-123456789abc", "name": "SWE Intern",
             "workLocation": {"label": "New York"}, "url": "https://ats.rippling.com/acme/jobs/12345678-1234-1234-1234-123456789abc"},
            {"uuid": "12345678-1234-1234-1234-123456789abc", "name": "SWE Intern",
             "workLocation": {"label": "Remote"}, "url": "https://ats.rippling.com/acme/jobs/12345678-1234-1234-1234-123456789abc"},
        ]
        jobs = sources.fetch_rippling("acme", "Acme")
        self.assertEqual(1, len(jobs))
        self.assertEqual("New York; Remote", jobs[0]["location"])
        self.assertEqual("rippling", parse_ats_url(jobs[0]["url"])["ats"])

    @patch.object(sources, "post_json")
    def test_tiktok_keeps_interns_and_builds_full_location(self, post_json):
        post_json.return_value = {"data": {"job_post_list": [
            {
                "id": "123", "code": "A123", "title": "Software Engineer Intern",
                "description": "Build things.", "requirement": "Be enrolled.",
                "recruit_type": {"en_name": "Intern"},
                "city_info": {
                    "en_name": "San Jose", "location_type": 3,
                    "parent": {"en_name": "California", "location_type": 2,
                               "parent": {"en_name": "United States", "location_type": 1}},
                },
            },
            {
                "id": "456", "code": "A456", "title": "Senior Engineer",
                "recruit_type": {"en_name": "Regular"},
            },
        ]}}
        jobs = sources.fetch_tiktok("TikTok")
        self.assertEqual(1, len(jobs))
        self.assertEqual("San Jose, California, United States", jobs[0]["location"])
        self.assertEqual("United States", jobs[0]["country"])
        self.assertEqual("https://lifeattiktok.com/search/123", jobs[0]["url"])
        self.assertIn("Requirements", jobs[0]["description"])
        self.assertEqual("tiktok", post_json.call_args.kwargs["headers"]["website-path"])

    @patch.object(sources, "get_json")
    def test_microsoft_query_can_guard_github_titles(self, get_json):
        get_json.return_value = {"data": {"count": 2, "positions": [
            {"id": "1", "displayJobId": "1", "name": "GitHub Software Engineer",
             "locations": ["Remote"]},
            {"id": "2", "displayJobId": "2", "name": "Microsoft Software Engineer",
             "locations": ["Redmond"]},
        ]}}
        jobs = sources.fetch_microsoft(
            "GitHub", queries=("GitHub",), required_title="GitHub"
        )
        self.assertEqual(["GitHub Software Engineer"], [job["title"] for job in jobs])
        self.assertIn("query=GitHub", get_json.call_args.args[0])

    @patch.object(sources, "_fetch_ibm_query")
    def test_ibm_labels_related_confluent_roles(self, fetch_query):
        fetch_query.side_effect = [
            [{"field_text_01": "c1", "title": "Confluent Software Engineer Intern",
              "url": "https://careers.ibm.com/job/c1", "field_keyword_19": "Austin, US"}],
            [{"field_text_01": "i1", "title": "IBM Developer Intern",
              "url": "https://careers.ibm.com/job/i1", "field_keyword_18": "Internship"}],
        ]
        jobs = sources.fetch_ibm("IBM", ("Confluent",))
        self.assertEqual({"Confluent", "IBM"}, {job["company"] for job in jobs})
        confluent = next(job for job in jobs if job["company"] == "Confluent")
        self.assertEqual("c1", confluent["source_job_id"])

    @patch.object(sources.time, "sleep")
    @patch.object(sources, "fetch_greenhouse", return_value=[])
    def test_fetch_all_respects_tier(self, fetch_greenhouse, _sleep):
        cfg = {"greenhouse": [
            {"name": "Fast", "board": "fast", "tier": 1},
            {"name": "Slow", "board": "slow", "tier": 3},
        ]}
        _, statuses = sources.fetch_all(cfg, tiers={1})
        self.assertEqual(["Fast"], [status["name"] for status in statuses])
        fetch_greenhouse.assert_called_once_with("fast", "Fast")

    @patch.object(sources.time, "sleep")
    @patch.object(sources, "fetch_greenhouse", return_value=[])
    def test_fetch_all_staggers_lower_tiers(self, fetch_greenhouse, _sleep):
        cfg = {"greenhouse": [
            {"name": "Always", "board": "always", "tier": 1},
            {"name": "Quarter Hour", "board": "quarter", "tier": 2},
            {"name": "Hourly", "board": "hourly", "tier": 3},
        ]}
        observed = {name: 0 for name in ("Always", "Quarter Hour", "Hourly")}
        for slot in range(12):
            _, statuses = sources.fetch_all(cfg, tiers={1, 2, 3}, schedule_slot=slot)
            for status in statuses:
                observed[status["name"]] += 1
        self.assertEqual({"Always": 12, "Quarter Hour": 4, "Hourly": 1}, observed)

    @patch.object(sources.time, "sleep")
    @patch.object(sources, "fetch_greenhouse", return_value=[])
    def test_named_source_bypasses_staggering(self, fetch_greenhouse, _sleep):
        cfg = {"greenhouse": [{"name": "Hourly", "board": "hourly", "tier": 3}]}
        _, statuses = sources.fetch_all(
            cfg, tiers={1, 2, 3}, only={"Hourly"}, schedule_slot=0
        )
        self.assertEqual(["Hourly"], [status["name"] for status in statuses])

    @patch.object(sources.time, "sleep")
    @patch.object(sources, "fetch_greenhouse", return_value=[])
    def test_partitions_cover_each_source_exactly_once(self, _fetch_greenhouse, _sleep):
        cfg = {"greenhouse": [
            {"name": f"Company {number}", "board": f"board-{number}", "tier": 1}
            for number in range(30)
        ]}
        observed = []
        for index in range(7):
            _, statuses = sources.fetch_all(cfg, partition=(index, 7))
            observed.extend(status["name"] for status in statuses)
        self.assertEqual(sorted(entry["name"] for entry in cfg["greenhouse"]), sorted(observed))
        self.assertEqual(len(observed), len(set(observed)))

    @patch.dict(os.environ, {}, clear=True)
    @patch.object(sources, "fetch_usajobs")
    def test_fetch_all_skips_unconfigured_usajobs(self, fetch_usajobs):
        _, statuses = sources.fetch_all({"usajobs": {"tier": 3}})
        self.assertEqual([], statuses)
        fetch_usajobs.assert_not_called()


if __name__ == "__main__":
    unittest.main()
