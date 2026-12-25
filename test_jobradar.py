from datetime import datetime, timezone
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import jobradar as radar
from history import History, git

NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)


def posting(**overrides):
    row = {"id": 100, "internal_job_id": 123, "title": "Data Engineer",
           "location": {"name": "New York, NY"},
           "absolute_url": "https://example.org/job/100?x=1&y=2",
           "content": "&lt;p&gt;Build data pipelines with SQL and Python.&lt;/p&gt;"
                      "&lt;li&gt;2–4 years of experience.&lt;/li&gt;Pay $90,000 - $120,000",
           "first_published": "2026-12-23T00:00:00Z"}
    row.update(overrides)
    return row


def candidate(**overrides):
    job = radar.normalize("greenhouse", "discord", posting(**overrides))
    return radar.screen(job, NOW) if job else None


class Screening(unittest.TestCase):
    def test_positive(self):
        j = candidate()
        self.assertTrue(j["fresh"])
        self.assertEqual(j["years"], 2)
        self.assertEqual(j["pay"], "$90,000 - $120,000")
        self.assertGreater(j["approvals"], 0)
        self.assertIn("&amp;y=2", radar.alert_text(j))

    def test_requirements(self):
        for text, expected in [
            ("2+ years of experience. 5 years preferred.", (2, 5)),
            ("Preferred qualifications\n5 years with MySQL\nRequirements\n1 year with SQL", (1, 5)),
            ("Three years of professional experience. Founded 10 years ago.", (3, None)),
            ("Bachelor's degree with 5 years or master's with 2 years of experience", (2, None)),
            ("5 years of experience with SQL (Python preferred)", (5, None)),
            ("At least four (4) years of experience", (4, None)),
            ("Our products have grown over the past 7 years.", (None, None)),
        ]:
            with self.subTest(text=text):
                self.assertEqual(radar.experience(text), expected)

    def test_filters(self):
        for extra in ["No visa sponsorship", "We cannot offer visa sponsorship",
                      "Must be a U.S. citizen", "Active secret clearance",
                      "4+ years of experience", "Must be authorized without sponsorship"]:
            with self.subTest(extra=extra):
                self.assertIsNone(candidate(content="Manage data with SQL and Python. " + extra))
        for title in ["Senior Data Analyst", "Database Intern", "Manager, Analytics Engineer",
                      "Analyst, Data III", "Sales Engineer, Database"]:
            self.assertIsNone(candidate(title=title))
        self.assertIsNone(candidate(content="SQL. Python. Great benefits."))
        self.assertIsNone(candidate(location={"name": "San Jose, CR"}))
        self.assertIsNone(candidate(location={"name": "Toronto, Canada"}))
        self.assertIsNone(candidate(absolute_url="javascript:bad()"))

    def test_numbered_eligibility_conditions(self):
        for rule in ("Applicant must be a (i) U.S. citizen or national, (ii) permanent resident.",
                     "Applicants must be one of the following:\n1. A US person or 2. an authorized resident.",
                     "Must be (a) a U.S. citizen or (b) eligible for export authorization."):
            with self.subTest(rule=rule):
                self.assertIsNone(candidate(content="Build data pipelines with SQL and Python. " + rule))
        self.assertIsNotNone(candidate(content="Build data pipelines with SQL and Python. "
                                               "Experience with ITAR reporting preferred."))

    def test_clearance_or_sponsorship_in_title(self):
        for title in ("System Administrator (Active Clearance), Intelligence Systems",
                      "Data Engineer - Active DoD Secret Clearance",
                      "Data Analyst - Clearance Required", "SQL Developer - No Visa Sponsorship"):
            self.assertIsNone(candidate(title=title),title)
        self.assertIsNotNone(candidate(title="Data Engineer - No Clearance Needed"))

    def test_ashby_secondary_location_and_salary(self):
        row = dict(title="Database Administrator", id="A", location="Toronto",
                   address={"postalAddress": {"addressCountry": "Canada"}},
                   secondaryLocations=[{"location": "Remote - US"}],
                   employmentType="FullTime", descriptionPlain="Maintain databases with SQL and MySQL.",
                   jobUrl="https://example.org/jobs/a",
                   compensation={"scrapeableCompensationSalarySummary": "$99K - $111K"})
        j = radar.normalize("ashby", "openai", row)
        self.assertEqual(j["location"], "Remote - US")
        self.assertEqual(j["pay"], "$99K - $111K")
        self.assertIsNone(radar.normalize("ashby", "openai", dict(row, isListed=False)))
        self.assertIsNone(radar.normalize("ashby", "openai", dict(row, employmentType="PartTime")))

    def test_lever(self):
        row = dict(text="Data Analyst", id="B", country="US", categories={"location": "Remote"},
                   hostedUrl="https://example.org/b", createdAt=int(NOW.timestamp()*1000),
                   lists=[{"text": "Qualifications", "content": "Build dashboards with SQL and Python."}],
                   salaryRange={"currency": "USD", "min": 100000, "max": 125000, "interval": "year"})
        self.assertIsNone(radar.normalize("lever", "palantir", dict(row, country="CA")))
        j = radar.screen(radar.normalize("lever", "palantir", row), NOW)
        self.assertTrue(j["fresh"])
        self.assertIn("100,000", j["pay"])
        self.assertIsNone(radar.screen(radar.normalize("lever", "palantir",
                          dict(row, additionalPlain="Unable to sponsor")), NOW))

    def test_feed_health(self):
        task = "greenhouse", "discord", NOW
        with patch.object(radar, "download", return_value=[posting(), {"title": "Data Analyst"}]):
            report, matches = radar.collect(task)
            self.assertTrue(report["ok"])
            self.assertEqual(report["invalid"], 1)
            self.assertEqual(len(matches), 1)
        with patch.object(radar, "download", side_effect=OSError), patch.object(radar.time, "sleep"):
            report, matches = radar.collect(task)
            self.assertFalse(report["ok"])
            self.assertFalse(matches)

    def test_freshness_and_duplicates(self):
        old = candidate(id=7, internal_job_id=7, first_published="2026-12-01T10:00:00Z")
        fresh = candidate()
        duplicate = candidate(id=101, absolute_url="https://example.org/jobs/101")
        self.assertEqual(list(radar.rank([old, fresh, duplicate])), [fresh, old])
        self.assertFalse(old["recent"])
        self.assertFalse(candidate(first_published=None)["fresh"])
        self.assertTrue(candidate(first_published="2026-12-22T12:00:00Z")["fresh"])
        self.assertFalse(candidate(first_published="2026-12-22T11:59:59Z")["fresh"])

    def test_prior_alerts_and_batches(self):
        history = History()
        self.assertTrue(history.known(candidate(id=8942144002)))
        self.assertEqual(len(history.sent), 3)
        jobs = [candidate(title="Data Analyst & Reporting") for _ in range(9)]
        self.assertEqual([len(b) for b in radar.batches(jobs)], [4, 4, 1])
        self.assertIn("&amp; Reporting", radar.message(jobs[:1]))
        self.assertEqual(list(radar.batches([])), [])


class Persistence(unittest.TestCase):
    def test_two_scans_notify_once(self):
        rows = [posting(id=501, internal_job_id=401, first_published=datetime.now(timezone.utc).isoformat()),
                posting(id=502, internal_job_id=401, first_published=datetime.now(timezone.utc).isoformat()),
                posting(id=503, internal_job_id=403, first_published="2020-01-01T00:00:00Z")]
        boards = {"greenhouse": {"discord": radar.BOARDS["greenhouse"]["discord"]}}
        env = {"TELEGRAM_BOT_TOKEN": "fixture", "TELEGRAM_CHAT_ID": "fixture"}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env, clear=True), \
                patch.object(radar, "BOARDS", boards), patch.object(radar, "download", return_value=rows), \
                patch.object(radar, "telegram", return_value=True) as send, contextlib.redirect_stdout(io.StringIO()):
            saved = os.getcwd()
            try:
                os.chdir(tmp)
                git("init", "--bare", "-q", "remote.git")
                git("init", "-q", "runner")
                os.chdir("runner")
                git("remote", "add", "origin", str(Path(tmp) / "remote.git"))
                radar.run(deliver=True)
                first = json.loads(Path("jobradar_results.json").read_text())
                self.assertEqual([job["status"] for job in first], ["sent", "report_only"])
                self.assertIn("Sent to Telegram", Path("jobradar.html").read_text())
                radar.run(deliver=True)
                second = json.loads(Path("jobradar_results.json").read_text())
                self.assertEqual([job["status"] for job in second], ["seen", "report_only"])
                self.assertEqual(send.call_count, 1)
                self.assertEqual(len(send.call_args.args[0]), 1)
            finally:
                os.chdir(saved)

    def test_git_roundtrip_and_partial_delivery(self):
        # Use a disposable local remote. No external writes, credentials or bot calls.
        with tempfile.TemporaryDirectory() as tmp:
            saved = os.getcwd()
            try:
                os.chdir(tmp)
                git("init", "--bare", "-q", "remote.git")
                git("init", "-q", "runner")
                os.chdir("runner")
                git("remote", "add", "origin", str(Path(tmp) / "remote.git"))
                one = candidate()
                two = candidate(id=2, internal_job_id=2)
                history = History(remote=True)
                history.deliver([one], lambda jobs: True)
                with self.assertRaises(RuntimeError):
                    history.deliver([two], lambda jobs: False)
                restored = History(remote=True)
                self.assertTrue(restored.known(one))
                self.assertFalse(restored.known(two))
                with self.assertRaises(ValueError):
                    restored.deliver([one], lambda jobs: self.fail("Repeated alert"))
                with self.assertRaises(TimeoutError):
                    restored.deliver([two], lambda jobs: (_ for _ in ()).throw(TimeoutError()))
                final = History(remote=True)
                self.assertTrue(final.known(two))
                self.assertTrue(final.pending)
                git("remote", "remove", "origin")
                with self.assertRaises(subprocess.CalledProcessError):
                    History(remote=True)
            finally:
                os.chdir(saved)


if __name__ == "__main__":
    unittest.main()
