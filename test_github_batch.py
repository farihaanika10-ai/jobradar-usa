"""Exercise short-lived runners against a disposable local bare remote."""
import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch,AsyncMock

import github_batch as batch
from history import History,git
import continuous as worker



class RunnerTests(unittest.TestCase):
    def setUp(self):
        boards = json.loads(Path(worker.__file__).with_name("boards.json").read_text())
        clean = patch.object(worker.radar,"BOARDS",boards)
        clean.start()
        self.addCleanup(clean.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.saved = os.getcwd()
        self.addCleanup(os.chdir,self.saved)
        self.env = patch.dict(os.environ,{"GITHUB_STEP_SUMMARY":""})
        self.env.start()
        self.addCleanup(self.env.stop)
        os.chdir(self.tmp.name)
        self.origin = str(Path.cwd()/"origin.git")
        git("init","--bare","-q",self.origin)
        self.runner("first")
        self.events = []

    def runner(self,name):
        os.chdir(self.tmp.name)
        git("init","-q",name)
        os.chdir(name)
        git("remote","add","origin",self.origin)
        self.db = worker.storage(Path.cwd())
        self.addCleanup(self.db.close)

    @staticmethod
    async def feed(client,source,slug,offset):
        data = dict(id=45,title="Data Analyst",location={"name":"Boulder, CO"},
                    first_published=worker.now_utc().isoformat(),absolute_url="https://example.org/jobs/45?utm_source=a&gh_jid=45",
                    content="Build data pipelines in SQL and Python. 2 years of experience required.")
        return [dict(id="45",title=data["title"],location="Boulder, CO",date=data["first_published"],
                     url=data["absolute_url"],raw=data)],0

    def run_batch(self,send):
        if not batch.Snapshot().parent:
            worker.set_state(self.db,"seeded",1)
            worker.add_board(self.db,"greenhouse","discord","Discord","original")
            self.db.commit()
        with patch("continuous.refresh",return_value={}),patch("discovery.listings",self.feed), \
                contextlib.redirect_stdout(io.StringIO()):
            return asyncio.run(batch.batch(self.db,History(remote=True),batch.Snapshot(),
                               send=send))

    def test_fresh_runner_is_quiet_after_success(self):
        r,m = self.run_batch(lambda j:self.events.append(j["url"]) or 0)
        self.assertEqual(r["first_seen_this_cycle"],1)
        self.assertEqual(m[0]["status"],"sent")
        self.assertEqual(self.events,["https://example.org/jobs/45?gh_jid=45"])
        self.runner("second")
        r,m = self.run_batch(lambda j:self.fail("duplicate"))
        self.assertEqual(r["checked"],0)
        self.assertEqual(self.db.execute("SELECT status FROM jobs").fetchone()[0],"seen")
        self.assertFalse(m)
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0],1)
        self.assertEqual(len(History(remote=True).sent),4)

    def test_reservation_survives_uncertain_delivery(self):
        with self.assertRaisesRegex(RuntimeError,"Unknown Telegram"):
            self.run_batch(lambda _:None)
        self.runner("second")
        self.run_batch(lambda _:self.fail("uncertain receipt must be held"))
        self.assertEqual(len(History(remote=True).pending),1)
        self.assertEqual(self.db.execute("SELECT status FROM jobs").fetchone()[0],"pending_review")

    def test_rejected_message_can_retry_after_runner_exit(self):
        with self.assertLogs(level="WARNING"),self.assertRaisesRegex(RuntimeError,"rejected"):
            self.run_batch(lambda _:60)
        self.runner("second")
        _,m = self.run_batch(lambda job:0)
        self.assertEqual(m[0]["status"],"sent")
        self.assertEqual(len(History(remote=True).sent),4)

    def test_rotation_and_cooldowns(self):
        worker.seed(self.db)
        for n in range(50):
            worker.add_board(self.db,"workday",f"example{n}.wd5.myworkdayjobs.com/Careers","Example","directory")
        now = time.time()
        selected = batch.plan(self.db,now)
        self.assertEqual(sum(b["origin"]=="original" for b in selected),110)
        self.assertEqual(sum(b["source"]=="workday" for b in selected),self.db.execute("SELECT COUNT(*) FROM sources WHERE source='workday'").fetchone()[0])
        self.db.executemany("UPDATE sources SET due=? WHERE source=? AND slug=?",
            [(now+3600,b["source"],b["slug"]) for b in selected])
        self.db.commit()
        snapshot = batch.Snapshot()
        snapshot.save(self.db)
        self.runner("second")
        batch.Snapshot().restore(self.db)
        upcoming = batch.plan(self.db,now)
        self.assertEqual(len(upcoming),0)
        self.assertFalse(set(b["slug"] for b in selected) & set(b["slug"] for b in upcoming))

    def test_no_send_on_checkpoint_error(self):
        with patch.object(batch.Snapshot,"save",side_effect=RuntimeError("write failed")):
            with self.assertRaisesRegex(RuntimeError,"write failed"):
                self.run_batch(lambda _:self.fail("sent without history"))

    def test_only_public_job_parameters(self):
        self.assertEqual(batch.public_link("https://example.org/role?token=abc&id=123#session"),
                         "https://example.org/role?id=123")
        with self.assertRaises(ValueError):
            batch.public_link("https://private:secret@example.org/jobs")


    def test_profile_batch_restores_decisions(self):
        import backfill
        from test_fit import CV, vacancy
        def run():
            with patch.object(backfill,'refresh',new=AsyncMock(return_value={})), \
                 patch("discovery.listings",new=AsyncMock(return_value=([vacancy(),vacancy(id='2',location='Toronto, Canada')],0))), \
                 contextlib.redirect_stdout(io.StringIO()):
                return asyncio.run(batch.batch(self.db,History(remote=True),batch.Snapshot(),
                    send=lambda j:self.events.append(j['url']) or 0,cv=CV))
        worker.set_state(self.db,"seeded",1)
        worker.add_board(self.db,"ashby","sample","Example","directory")
        self.db.commit()
        r,m=run()
        self.assertEqual(len(self.events),1)
        self.assertEqual(r["funnel"]["stages"]["US"],1)
        self.assertEqual(r["funnel"]["stages"]["strong"],1)
        self.runner("second")
        r,m=run()
        self.assertEqual(r['checked'],0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0],2)
        self.assertEqual(self.db.execute("SELECT reason FROM decisions WHERE category IS NULL").fetchone()[0],"outside US or location unverified")
        self.assertEqual(len(self.events),1)
