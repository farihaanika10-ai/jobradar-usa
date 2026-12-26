"""Synthetic cases only. The private skills inventory is never checked in."""
import asyncio
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch,AsyncMock
import fit
import backfill
import continuous as worker
import catalog
import discovery

CV={"professional_months":12,"analysis_intern_months":4,"hands_on_months":24,
    "hands_on":["SQL","Linux"],"skills":["SQL","PostgreSQL","Linux","Python","data validation","Tableau","Excel","dashboards"],
    "exposure":["Azure"],"masters":"informatics","bachelors":"arts"}

def vacancy(title="Data Analyst",requirements="1 year of SQL experience required.",location="Madison, WI",**extra):
    row=dict(title=title,location=location,id="123",date="2020-01-01T00:00:00Z",
             url="https://example.org/123",description="Build dashboards and validate data using SQL and Python.\nRequired qualifications\n"+requirements)
    row.update(extra)
    return row

def grade(**kw):
    return fit.analyze("workday","sample",vacancy(**kw),CV)

class QualificationTests(unittest.TestCase):
    def test_nonstandard_title(self):
        self.assertEqual(grade(title="Resource Planning Associate")["category"],fit.STRONG)
        self.assertEqual(grade(title="Resource Planning Associate")["via"],"duties")
    def test_optional(self):
        for text in ["SQL required, Oracle preferred","SQL required.\nPreferred qualifications:\nExperience in Oracle\nExperience with Databricks\n7+ years of experience","SQL required (Oracle a plus)"]:
            a=grade(requirements="1 year of SQL experience\n"+text)
            self.assertEqual(a["category"],fit.STRONG,a)
            self.assertIn("Oracle",a["preferred_skills"])
    def test_alternatives(self):
        self.assertEqual(grade(requirements="1 year of experience in SQL. Must know PostgreSQL or Oracle.")['category'],fit.STRONG)
        self.assertEqual(grade(requirements="1 year of SQL experience. Oracle and SQL required.")['category'],fit.STRETCH)
    def test_minimum_range(self):
        self.assertEqual(grade(requirements="1–4 years of SQL experience required.")["months"],12)
        self.assertEqual(grade(requirements="1.5–2 years of professional experience in SQL.")["months"],18)
        self.assertEqual(grade(requirements="18 months of professional SQL experience.")["months"],18)
        self.assertEqual(grade(requirements="0 to 2 years of SQL experience")["months"],0)
    def test_degree(self):
        a=grade(requirements="3 years of experience in SQL. A master's degree substitutes for two years of experience.")
        self.assertEqual(a["months"],12)
        self.assertTrue(a["credit"])
        a=grade(requirements="5 years of experience in SQL. A master's degree may substitute for two years of experience.")
        self.assertEqual(a["months"],36)
        self.assertNotEqual(a["category"],fit.STRONG)
        self.assertEqual(grade(requirements="Bachelor's degree and 4 years experience or master's degree with 1 year of experience.")["months"],12)
        self.assertNotEqual(grade(requirements="3 years of professional SQL experience or equivalent experience.")["category"],fit.STRONG)
    def test_tenure(self):
        self.assertEqual(grade(requirements="2 years of SQL experience required.")["category"],fit.STRONG)
        self.assertEqual(grade(requirements="2 years of professional SQL experience required.")["category"],fit.STRETCH)
        self.assertEqual(grade(requirements="1 year of SQL experience. 5 years preferred.")["preferred"],60)
    def test_gaps(self):
        self.assertEqual(grade(requirements="1 year of SQL experience. Azure knowledge is required.")["category"],fit.POTENTIAL)
        self.assertEqual(grade(requirements="1 year of SQL experience. Must have professional Oracle experience.")["category"],fit.STRETCH)
        self.assertEqual(grade(requirements="SQL Server required. 1 year of SQL experience.")["category"],fit.STRETCH)
        self.assertNotIn("SQL",fit.tools("SQL Server DBA"))
    def test_unknown_visa(self):
        self.assertEqual(grade()["sponsorship"],"Unknown")
        self.assertEqual(grade()["category"],fit.STRONG)
        self.assertEqual(fit.sponsor("Will you require visa sponsorship in the future?")[0],"Unknown")
        self.assertEqual(fit.sponsor("We offer benefits. Visa sponsorship is available.")[0],"Explicit offer")
        self.assertEqual(fit.sponsor("May require access without sponsorship for an export license.")[0],"Eligibility review")
    def test_hard_restrictions(self):
        for line in ["Must be a (i) U.S. citizen or national","No work visa sponsorship","We are unable to provide sponsorship","Active secret clearance required","Must have US citizenship","We do not provide visa sponsorship."]:
            self.assertIsNone(grade(requirements="1 year of SQL experience. "+line)["category"],line)
    def test_clearance_and_export_options(self):
        self.assertEqual(fit.sponsor("An active Poly clearance is required.")[0],"Restricted")
        a=grade(requirements="1 year of SQL experience. Must be a US citizen or be eligible to obtain export authorization.")
        self.assertEqual(a['sponsorship'],"Eligibility review")
        self.assertEqual(a['category'],fit.POTENTIAL)
    def test_short_pages(self):
        client=AsyncMock()
        client.json.return_value={"total":30,"jobPostings":[{"externalPath":"/job/example_123","title":"Data Analyst"}]}
        _,offset=asyncio.run(discovery.listings(client,"workday","testing.wd2.myworkdayjobs.com/Jobs"))
        self.assertEqual(offset,1)
    def test_inline_preference_before_experience(self):
        a=grade(requirements="Bachelor's degree, preferably in accounting, and have at least 1 year of work or internship experience, preferably in retail. Experience in Oracle is a strong plus. SQL required.")
        self.assertEqual(a['months'],12)
        self.assertEqual(a['category'],fit.STRONG)
        self.assertIn('Oracle',a['preferred_skills'])
    def test_training_and_employer_copy(self):
        self.assertFalse(fit.tools("designed to spark meaningful connections and to excel"))
        self.assertIn('Spark',fit.tools("Experience with Apache Spark"))
        a=grade(requirements="Build increasing expertise in business workflows.\nYou have experience with Oracle or are motivated to learn quickly.\nOne year of SQL experience required.")
        self.assertEqual(a['category'],fit.STRONG,a)
    def test_speculative_vacancy(self):
        self.assertIsNone(grade(title="Data Analyst - Future Opportunities")["category"])
    def test_sponsorship_values(self):
        for text in ("Visa Sponsorship Available: No", "Visa Sponsorship Available\nNo", "Without need of employer sponsorship", "without requiring, now or in the future, sponsorship for employment visa status.", "Not offering Visa transfers and/or sponsorships"):
            self.assertEqual(fit.sponsor(text)[0],"Restricted",text)
        self.assertEqual(fit.sponsor("US Visa Sponsorship: Yes")[0],"Explicit offer")
        self.assertEqual(fit.sponsor("This role is eligible for visa sponsorship.")[0],"Explicit offer")
        self.assertEqual(fit.sponsor("The company may not be able to employ candidates who have work authorization related to certain visa categories.")[0],"Eligibility review")
        self.assertEqual(fit.sponsor("We provide visa sponsorship support on a case-by-case basis.")[0],"May consider")
    def test_closed_and_us(self):
        for state in worker.STATES+["DC"]+fit.CODES:
            self.assertTrue(fit.in_us("Anywhere, "+state),state)
        for location in ["San Jose, CR","Toronto, CA","London, UK","Melbourne, Australia","Berlin, Germany","Remote"]:
            self.assertFalse(fit.in_us(location),location)
        self.assertTrue(fit.in_us("Remote - US"))
        self.assertTrue(fit.in_us("Remote","Candidates must reside in the United States"))
        self.assertEqual(grade(closed=True)["reason"],"closed")
        self.assertEqual(grade(end="2020-01-01")["reason"],"closed")
    def test_unrelated(self):
        a=grade(title="Cook",description="Prepare lunches. Employee benefits include support and an Excel course.")
        self.assertIsNone(a["category"])
    def test_age_does_not_suppress(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=worker.storage(Path(tmp))
            backfill.ensure(db)
            backfill.write(db,"workday","demo","Example",vacancy(),grade(),worker.now_utc())
            self.assertEqual(db.execute("SELECT status FROM jobs").fetchone()[0],"queued")
            self.assertEqual(db.execute("SELECT category FROM decisions").fetchone()[0],fit.STRONG)
            db.close()
    def test_catalog_is_restricted(self):
        data=b"ats,company_name,board_url\ngreenhouse,Acme,https://job-boards.greenhouse.io/acme\nlever,Other,https://unrelated.example/acme\n"
        self.assertEqual(list(catalog.extra_boards(data)),[("greenhouse","acme","Acme")])

class BackfillTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.db=worker.storage(Path(tmp.name));self.addCleanup(self.db.close)
        backfill.ensure(self.db)
        worker.add_board(self.db,"workday","example.wd5.myworkdayjobs.com/External","Example","new")
        self.db.commit()
    def test_pagination_and_retirement(self):
        calls=[]
        async def listings(client,source,slug,offset):
            calls.append(offset)
            return [vacancy(id=str(offset),title="Resource Planning Associate")],offset+20 if offset<60 else 0
        with patch("discovery.listings",listings),patch("discovery.details",new=AsyncMock()):
            for i in range(4):asyncio.run(backfill.run(self.db,None,CV))
        self.assertEqual(calls,[0,20,40,60])
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0],4)
        self.db.execute("UPDATE sources SET due=0")
        with patch("discovery.listings",new=AsyncMock(return_value=([],0))):
            asyncio.run(backfill.run(self.db,None,CV))
        self.assertEqual(self.db.execute("SELECT count(*) FROM decisions WHERE active=1").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs WHERE status='closed'").fetchone()[0],4)
    def test_no_job_count_cap(self):
        self.db.execute("UPDATE sources SET source='ashby'")
        rows=[vacancy(id=str(i)) for i in range(142)]
        with patch("discovery.listings",new=AsyncMock(return_value=(rows,0))):
            asyncio.run(backfill.run(self.db,None,CV))
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs WHERE status='queued'").fetchone()[0],142)
    def test_rate_limit_stops_provider(self):
        with patch("discovery.listings",new=AsyncMock(side_effect=discovery.Limited(429,7200))):
            asyncio.run(backfill.run(self.db,None,CV))
        self.assertGreater(float(worker.state(self.db,"defer:workday")),time.time()+7100)
        self.assertFalse(backfill.ordered(self.db,time.time()))
    def test_expired_seed_is_only_a_discovery_hint(self):
        row=dict(url="https://jobs.lever.co/neworg/old",company_name="NewOrg",active=False)
        self.assertEqual(worker.discover_dataset(self.db,[row]),1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0],0)

