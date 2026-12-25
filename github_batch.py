"""Resumable public-source scans for short-lived GitHub-hosted runners."""
import asyncio
from collections import Counter
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import continuous as worker
from discovery import PublicClient
from history import History, REF as RECEIPTS, git
from report import write_report

STATE = "refs/heads/jobradar-state"
TABLES = {
    "sources": "source,slug,name,origin,due,failures,cursor,deep,last,error,vacancies",
    "hosts": "host,last,blocked", "state": "key,value", "urls": "source,slug,url,checked",
    "sponsors": "name,entity,count",
}
JOB_COLS = ("fingerprint,source,slug,title,location,url,published,date_basis,"
            "first_seen,last_seen,latency,match,keyset,status,retry")
SHARDS = "0123456789abcdef"
BUDGET = {"workday": 10, "icims": 4, "oracle": 7, "smartrecruiters": 4,
          "greenhouse": 14, "lever": 10, "ashby": 14}


def encode(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def public_link(url):
    """Keep job identifiers and drop referral, tracking and signed query parameters."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Invalid public listing link")
    keep = [(k, v) for k, v in parse_qsl(parts.query) if k.lower() in
            {"gh_jid", "jobid", "job_id", "job", "requisitionid", "id", "jid", "reqid", "postingid"}
            and re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", v)]
    return urlunsplit(("https",parts.netloc,parts.path,urlencode(keep),""))


def plan(db, now):
    # The original 110 stay on their existing cooldown. New sources have separate
    # quotas so even a long Workday queue cannot block the other directories.
    rows = db.execute("""SELECT * FROM sources WHERE due<=?
                         ORDER BY due, rowid""",(now,)).fetchall()
    extra = Counter()
    selected = []
    for row in rows:
        kind = row["source"]
        if row["origin"] != "original":
            if extra[kind] >= BUDGET[kind]:
                continue
            extra[kind] += 1
        selected.append(row)
    return selected


class Snapshot:
    """Only data crosses runs. Never execute a downloaded SQL dump or check out the state branch."""
    def __init__(self):
        self.parent = None
        if git("ls-remote","--heads","origin",STATE):
            git("fetch","--depth=1","--no-tags","origin",STATE)
            self.parent = git("rev-parse","FETCH_HEAD")

    def restore(self, db):
        if not self.parent:
            return
        manifest = json.loads(git("show",self.parent + ":manifest.json"))
        if manifest["version"] != 1:
            raise ValueError("Unsupported JobRadar snapshot")
        with db:
            for table, columns in [*TABLES.items(),("jobs",JOB_COLS)]:
                names = [table] if table != "jobs" else ["jobs-"+s for s in SHARDS]
                fields = columns.split(",")
                statement = f"INSERT INTO {table} ({columns}) VALUES ({','.join('?' for _ in fields)})"
                for name in names:
                    body = git("show",self.parent + ":" + name + ".jsonl")
                    lines = body.splitlines()
                    if len(lines) != manifest["counts"][name]:
                        raise ValueError("Incomplete snapshot: " + name)
                    db.executemany(statement,(json.loads(line) for line in lines))
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Database validation failed")

    def save(self, db, reports=False):
        files, counts = [], {}
        def put(name, data):
            oid = git("hash-object","-w","--stdin",data=data)
            files.append(f"100644 blob {oid}\t{name}\n")
        def lines(name, rows):
            body = "".join(encode(row)+"\n" for row in rows)
            counts[name] = body.count("\n")
            put(name+".jsonl",body)
        for table, columns in TABLES.items():
            rows = db.execute(f"SELECT {columns} FROM {table} ORDER BY rowid")
            lines(table, (tuple(row) for row in rows))
        for s in SHARDS:
            rows = db.execute(f"SELECT {JOB_COLS} FROM jobs WHERE fingerprint GLOB ? ORDER BY fingerprint",
                              (s+"*",))
            lines("jobs-"+s, (public_job(row) for row in rows))
        put("manifest.json",encode({"version":1,"counts":counts})+"\n")
        if reports:
            for name in ("jobradar.html","jobradar_results.json","jobradar_coverage.json"):
                put(name,Path(name).read_text(encoding="utf-8"))
        elif self.parent:
            # Keep the prior successful report during an in-flight reservation.
            for line in git("ls-tree",self.parent).splitlines():
                if line.split("\t")[-1] in {"jobradar.html","jobradar_results.json","jobradar_coverage.json"}:
                    files.append(line+"\n")
        tree = git("mktree",data="".join(sorted(files)))
        parents = ["-p",self.parent] if self.parent else []
        commit = git("-c","user.name=github-actions[bot]",
                     "-c","user.email=41898282+github-actions[bot]@users.noreply.github.com",
                     "commit-tree",tree,*parents,"-m","Save JobRadar board rotation and public posting index")
        # No force push. A stale runner must stop before any Telegram requests.
        git("push","origin",f"{commit}:{STATE}")
        self.parent = commit


def public_job(row):
    data = dict(row)
    data["url"] = public_link(data["url"])
    # Stable archive rows avoid rewriting every old timestamp on every poll.
    # Occurrences in this run use the live SQLite last_seen timestamp.
    data["last_seen"] = data["first_seen"]
    if data["match"]:
        job = json.loads(data["match"])
        job["url"] = public_link(job["url"])
        data["match"] = encode(job)
    if data["status"] == "filtered":
        data["keyset"] = "[]"
    return [data[k] for k in JOB_COLS.split(",")]


def known_status(history, keys):
    if not history.pending.isdisjoint(keys):
        return "pending_review"
    if not history.sent.isdisjoint(keys):
        return "seen"


def reconcile(db, history):
    with db:
        worker.load_receipts(db,{"sent":list(history.sent),"pending":list(history.pending)})
        for row in db.execute("SELECT fingerprint,keyset FROM jobs WHERE status IN ('queued','pending_review','seen')"):
            status = known_status(history,json.loads(row["keyset"])) or "queued"
            db.execute("UPDATE jobs SET status=? WHERE fingerprint=?",(status,row["fingerprint"]))


def current_matches(db, started):
    results = []
    for row in db.execute("""SELECT * FROM jobs WHERE match IS NOT NULL AND
                          (last_seen>=? OR status='queued')""",(started,)):
        job = json.loads(row["match"])
        job["url"] = public_link(job["url"])
        job.update(status=row["status"],first_seen=row["first_seen"],latency=row["latency"])
        results.append(job)
    return list(worker.radar.rank(results))


async def notify(matches, history, send=worker.send_one):
    delivered = 0
    for job in matches:
        known = known_status(history,job["keys"])
        if known:
            job["status"] = known
            continue
        if job["status"] != "queued":
            continue
        if delivered:
            await asyncio.sleep(1.2)
        def send_batch(batch):
            wait = send(batch[0])
            if wait is None:
                raise RuntimeError("Unknown Telegram outcome. Reservation held for review.")
            if wait:
                logging.warning("Telegram rejected a request, retry after %s seconds",wait)
                return False
            return True
        try:
            history.deliver([job],send_batch)
        except Exception:
            job["status"] = known_status(history,job["keys"]) or "queued"
            raise
        job["status"] = "sent"
        delivered += 1
    return delivered


def summary(db, metrics, matches, restored):
    total = sum(metrics["catalog"].values())
    counts = Counter(j["status"] for j in matches)
    requests = metrics["requests"]
    indexed = db.execute("SELECT count(*) FROM jobs").fetchone()[0]
    ever = db.execute("SELECT count(*) FROM sources WHERE last IS NOT NULL").fetchone()[0]
    text = ["## JobRadar USA · scheduled batch",
            "Previous search state restored: " + ("yes" if restored else "initial setup"),
            f"Candidate boards: {total} · successful at least once: {ever}",
            f"Boards checked successfully: {metrics['successful_boards']}/{metrics['checked']}",
            f"Vacancies retrieved: {metrics['openings_returned']:,}",
            f"First observations: {metrics['first_seen_this_cycle']:,} · stored job IDs: {indexed:,}",
            f"HTTP requests: {requests.get('ok',0)} successful, {requests.get('failed',0)} unsuccessful (including robots files)",
            f"Matching roles in batch: {len(matches)} · previously seen: {counts['seen']}",
            f"New alerts delivered: {counts['sent']} · queued: {counts['queued']} · pending review: {counts['pending_review']}",
            "| Platform | Successful | Failed | Listings | Detail errors |\n|---|---:|---:|---:|---:|"]
    for source, stats in sorted(metrics["platforms"].items()):
        text.append(f"| {source} | {stats['ok']} | {stats['failed']} | {stats['vacancies']} | {stats['detail_errors']} |")
    md = "\n\n".join(text[:9])+"\n\n"+"\n".join(text[9:])+"\n"
    md += "\n[Latest HTML report and coverage files](https://github.com/farihaanika10-ai/jobradar-usa/tree/jobradar-state)\n"
    if metrics["discovery"]:
        md += "\nDiscovery results · " + " · ".join(f"{k} {v}" for k,v in metrics["discovery"].items()) + "\n"
    if matches:
        md += "\n### Screened matches\n"
        for job in matches:
            label = re.sub(r"[^a-zA-Z0-9 .,&/+_-]", "",job["name"]+" · "+job["title"])[:170]
            url = job["url"].replace("(","%28").replace(")","%29").replace("<","%3C").replace(">","%3E")
            md += f"- [{label}]({url}) · {job['status']}\n"
    print(md,flush=True)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"],"a") as f:
            f.write(md)
    for job in matches:
        if job["status"] == "queued":
            job["status"] = "new"
    reports = [dict(r,vacancies=r["listings"]) for r in metrics["boards"]]
    write_report(matches,reports,worker.now_utc())
    worker.save_json(Path("jobradar_results.json"),matches)
    worker.save_json(Path("jobradar_coverage.json"),metrics)


async def scan_board(db,client,board):
    import http.client
    import zlib
    try:
        return await worker.scan(db,client,board)
    except (http.client.HTTPException,zlib.error,UnicodeError,OverflowError) as exc:
        reason = type(exc).__name__
        with db:
            db.execute("UPDATE sources SET due=?,failures=failures+1,error=? WHERE source=? AND slug=?",
                (time.time()+3600,reason,board["source"],board["slug"]))
        return dict(source=board["source"],board=board["slug"],employer=board["name"],
                    origin=board["origin"],listings=0,ok=False,failure=reason,detail_errors={})


async def batch(db,history,snapshot,client=None,send=worker.send_one):
    client = client or PublicClient(db)
    started = time.time()
    restored = bool(snapshot.parent)
    snapshot.restore(db)
    worker.seed(db)
    reconcile(db,history)
    discovered = await worker.refresh(db,client)
    boards = plan(db,time.time())
    tasks = [asyncio.create_task(scan_board(db,client,b)) for b in boards]
    try:
        results = await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
    metrics = worker.metrics(db,client,results,discovered,started)
    matches = current_matches(db,started)
    try:
        # Save first. If interrupted during delivery, next run reconciles the
        # saved queue against the authoritative per-message receipt branch.
        if any(j["status"] == "queued" for j in matches):
            snapshot.save(db)
        if boards and not metrics["successful_boards"]:
            raise RuntimeError("All selected boards failed. Cooldowns were saved.")
        await notify(matches,history,send)
    finally:
        summary(db,metrics,matches,restored)
        reconcile(db,history)
        snapshot.save(db,reports=True)
    return metrics,matches


def main():
    if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("GITHUB_REF") != "refs/heads/main":
        raise SystemExit("This entry point only runs on GitHub Actions main. Use continuous.py for local previews.")
    if not all(os.getenv(name,"").strip() for name in ("TELEGRAM_BOT_TOKEN","TELEGRAM_CHAT_ID")):
        raise SystemExit("Missing Telegram configuration")
    if not git("ls-remote","--heads","origin",RECEIPTS):
        raise SystemExit("Receipt history missing. Stopping to prevent duplicate messages.")
    history = History(remote=True)
    snapshot = Snapshot()
    with tempfile.TemporaryDirectory() as folder:
        db = worker.storage(Path(folder))
        try:
            asyncio.run(batch(db,history,snapshot))
        finally:
            db.close()


if __name__ == "__main__":
    main()
