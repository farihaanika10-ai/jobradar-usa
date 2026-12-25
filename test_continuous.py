import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import continuous as c
import discovery as d


class Engine(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.db=c.storage(self.root)
        self.addCleanup(lambda: self.db.close())
        self.now=c.now_utc()

    def row(self,idx=1,desc="2+ years of experience."):
        return dict(title="Data Analyst",id=str(idx),location="Remote - US",kind="Full-time",
                    date=self.now.isoformat(),url=f"https://example.org/jobs/{idx}",
                    description="Build data pipelines in SQL and Python. "+desc)

    def insert(self,idx=1):
        row=self.row(idx)
        job=c.classify("workday","demo",row,{"name":"Demo"},self.now)
        return c.remember(self.db,"workday","demo",row,job,self.now,False)

    def restart(self):
        self.db.commit()
        self.db.close()
        self.db=c.storage(self.root)

    def test_discovery(self):
        for url,provider in [
            ("https://boards.greenhouse.io/example/jobs/1","greenhouse"),
            ("https://jobs.lever.co/acme/1","lever"),
            ("https://jobs.ashbyhq.com/abc/2","ashby"),
            ("https://demo.wd5.myworkdayjobs.com/en-US/External/job/any","workday"),
            ("https://demo.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/1","oracle"),
            ("https://careers-demo.icims.com/jobs/1/job","icims"),
            ("https://jobs.smartrecruiters.com/Acme/12345","smartrecruiters")]:
            self.assertEqual(c.add_url(self.db,url,"Acme","test")[0],provider)
        for url in ["https://noticims.com/jobs/2","https://jobs.lever.co.evil.org/abc",
                    "http://jobs.ashbyhq.com/test","https://jobs.lever.co@evil.org/abc"]:
            self.assertIsNone(d.board_from_url(url))
        self.assertEqual(len(c.due_boards(self.db,20)),7)

    def test_sponsor_join_uses_explicit_entities(self):
        data=b"Fiscal Year,Employer,Initial Approval,Continuing Approval\n2023,ACME INC,2,1\n2023,ACME INC,1,0\n"
        self.assertEqual(d.sponsors(data),{"ACME INC":4})
        self.db.execute("INSERT INTO sponsors VALUES('ACMEINC','ACME INC',4)")
        self.assertEqual(c.discover_dataset(self.db,[dict(url="https://jobs.lever.co/demo/old",
                         company_name="Acme, Inc.",active=False)]),1)
        self.assertEqual(c.profile_for(self.db,"lever","demo","Acme, Inc.")["approvals"],4)
        self.assertNotIn("approvals",c.profile_for(self.db,"lever","demo2","Acme"))

    def test_states_and_restrictions(self):
        self.assertEqual(len(c.STATES),51)
        for state in c.STATES:
            self.assertTrue(c.usa(state),state)
        for place in ["Remote - US","Washington DC","Newark, NJ","District of Columbia"]:
            self.assertTrue(c.usa(place))
        for place in ["Remote - Canada","San Jose, CR","Toronto, CA","Remote - Europe"]:
            self.assertFalse(c.usa(place))
        for desc in ["Requires U.S. citizenship","Ability to obtain a security clearance",
                     "We cannot provide sponsorship","Five years of experience required."]:
            self.assertIsNone(c.classify("workday","demo",self.row(desc=desc),{"name":"Demo"},self.now),desc)

    def test_education_and_current_sponsorship(self):
        text="5 years of experience required. A master's degree may substitute for two years of experience. Visa sponsorship is available."
        job=c.classify("workday","demo",self.row(desc=text),{"name":"Demo"},self.now)
        self.assertEqual(job["years"],3)
        self.assertIn("Conditional on education",c.format_alert(job))
        self.assertEqual(job["sponsorship"],"Offered in posting")
        job=c.classify("workday","demo",self.row(),{"name":"Demo","approvals":12},self.now)
        self.assertEqual(job["sponsorship"],"Not stated")

    def test_latency_is_measured_only_for_precise_publication(self):
        self.assertIsNone(c.basis("lever",1762023600000)[1])
        self.assertIsNone(c.basis("oracle","2026-11-10")[1])
        self.assertIsNone(c.basis("workday","2026-11-10")[1])
        row=self.row()
        row["date"]="2026-11-01T10:00:00Z"
        c.remember(self.db,"ashby","test",row,None,c.radar.timestamp("2026-11-01T10:01:15Z"),False)
        self.restart()
        c.remember(self.db,"ashby","test",row,None,c.radar.timestamp("2026-11-01T10:02:15Z"),False)
        item=self.db.execute("SELECT * FROM jobs").fetchone()
        self.assertEqual(item["latency"],75)
        self.assertEqual(item["last_seen"]-item["first_seen"],60)

    def test_no_cap_single_alerts_persist(self):
        for i in range(26):
            self.assertEqual(self.insert(i),"queued")
        sent=[]
        with patch.object(c.asyncio,"sleep",new=AsyncMock()):
            asyncio.run(c.deliver(self.db,lambda job:sent.append(job) or 0))
        self.assertEqual(len(sent),26)
        self.restart()
        for i in range(26):
            self.assertEqual(self.insert(i),"sent")
        asyncio.run(c.deliver(self.db,lambda job:self.fail("Repeated alert")))

    def test_rejection_then_uncertain_delivery(self):
        self.insert()
        asyncio.run(c.deliver(self.db,lambda _:60))
        self.assertEqual(self.db.execute("SELECT count(*) FROM receipts").fetchone()[0],0)
        self.db.execute("UPDATE jobs SET retry=0")
        c.set_state(self.db,"pause_delivery_until",0)
        with self.assertLogs(level="ERROR"),patch.object(c.asyncio,"sleep",new=AsyncMock()):
            asyncio.run(c.deliver(self.db,lambda _:None))
        self.restart()
        self.assertEqual(self.insert(),"pending")
        asyncio.run(c.deliver(self.db,lambda job:self.fail("Duplicate after timeout")))

    def test_migration(self):
        c.load_receipts(self.db,{"sent":[c.digest("workday:demo:1")],"pending":[]})
        self.assertEqual(self.insert(),"seen")
        with self.assertRaises(ValueError):
            c.load_receipts(self.db,{"sent":["bad"],"pending":[]})

    def test_source_backoff(self):
        c.add_board(self.db,"workday","demo.wd5.myworkdayjobs.com/External","Demo","test")
        board=c.due_boards(self.db,1)[0]
        with patch.object(d,"listings",new=AsyncMock(side_effect=d.Limited(429,7200))):
            report=asyncio.run(c.scan(self.db,None,board))
        self.assertEqual(report["failure"],"HTTP 429")
        self.restart()
        self.assertFalse(c.due_boards(self.db,1))
        self.assertGreater(self.db.execute("SELECT due FROM sources").fetchone()[0],time.time()+7100)

    def test_icims_and_structured_job(self):
        page='<a href="/jobs/321/analyst/job?mobile=false"><b>Data Analyst</b></a>'
        row=d.icims_links(page,"careers-demo.icims.com")[0]
        self.assertEqual(row["id"],"321")
        detail='<script type="application/ld+json">'+json.dumps({"@type":"JobPosting",
            "title":"Data Analyst","description":"Build reports","datePosted":"2026-10-10",
            "jobLocation":{"address":{"addressCountry":"US","addressRegion":"FL"}}})+'</script>'
        self.assertEqual(d.html_job(detail,row["url"],"321")["location"],"FL, US")

    def test_directory_and_page_cursor(self):
        fixture=AsyncMock()
        fixture.json.return_value={"total":23,"jobPostings":[
            {"title":"DBA","externalPath":f"/job/Tampa/DBA_R{i}"} for i in range(20)]}
        rows,offset=asyncio.run(d.listings(fixture,"workday","demo.wd5.myworkdayjobs.com/US"))
        self.assertEqual((len(rows),offset),(20,20))
        self.assertEqual(rows[0]["id"],"R0")
        fixture.json.return_value={"items":[{"TotalJobsCount":1,"requisitionList":[
            {"Id":1,"Title":"SQL Developer","PrimaryLocation":"USA","PostedDate":"2026-09-17"}]}]}
        rows,offset=asyncio.run(d.listings(fixture,"oracle","abc.fa.ocs.oraclecloud.com/CX_1"))
        self.assertEqual(offset,0)
        self.assertTrue(rows[0]["url"].endswith("/CX_1/job/1"))


if __name__=="__main__":
    unittest.main()
