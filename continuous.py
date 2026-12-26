"""Continuous JobRadar. Runs in read-only preview mode unless --deliver is set."""
import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
import fcntl
import hashlib
import html
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import statistics
import time
from urllib.parse import urlsplit

import jobradar as radar
import discovery as feeds
from history import SEED

STATES = """Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming|District of Columbia""".split("|")
STATE_NAMES = re.compile(r"(?:^|,\s*| - |\()(?:"+"|".join(STATES)+r")(?:$|,|\)| - )",re.I)
STATE_CODES = re.compile(r"^(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)$")
RESTRICTED = re.compile(
    r"(?:must be|only|requires?) (?:an? )?(?:u\.?s\.? (?:person|national|citizen)|permanent resident)|"
    r"citizenship (?:is )?(?:mandatory|required)|(?:eligib\w+|ability|able) to (?:obtain|maintain) (?:an? )?(?:[\w-]+ ){0,3}clearance|"
    r"(?:not|never) (?:currently )?(?:offer|provide|support|eligible for|providing).{0,45}(?:sponsor|work visa)|"
    r"sponsorship.{0,30}(?:not (?:be )?(?:offered|provided|available|possible)|unavailable)|"
    r"without (?:the )?(?:need for )?(?:now or in the future |current or future )?(?:visa |employer |immigration )?sponsorship|"
    r"no (?:h-?1b|employment visa) sponsorship|(?:active|current) (?:ts/sci|security clearance|secret clearance)",re.I)
SPONSOR = re.compile(r"(?:visa|immigration|h-?1b) sponsorship (?:is |will be )?(?:available|offered|provided)|we (?:can|will) sponsor (?:a |an )?(?:visa|h-?1b)",re.I)
CONSIDER = re.compile(r"(?:sponsorship (?:may|can) be (?:considered|available)|may sponsor (?:visa|h-?1b))",re.I)
SUB = re.compile(r"\b(master(?:'s|’s|s)?|bachelor(?:'s|’s|s)?|ph\.?d\.?|graduate)(?: degree)?[^.\n]{0,40}?(?:substitut\w* for|in lieu of|replac\w*) (?:up to )?(one|two|three|four|[1-4]) years?",re.I)
ENTRY = re.compile(r"entry[ -]level|new grad(?:uate)?|no (?:prior )?experience (?:is )?required",re.I)

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=FULL;
CREATE TABLE IF NOT EXISTS sources(
  source TEXT,slug TEXT,name TEXT,origin TEXT,due REAL DEFAULT 0, failures INTEGER DEFAULT 0,
  cursor INTEGER DEFAULT 0,deep INTEGER DEFAULT 0,last REAL, error TEXT, vacancies INTEGER DEFAULT 0,
  PRIMARY KEY(source,slug));
CREATE TABLE IF NOT EXISTS jobs(
  fingerprint TEXT PRIMARY KEY, source TEXT,slug TEXT,title TEXT,location TEXT,url TEXT,
  published TEXT,date_basis TEXT,first_seen REAL,last_seen REAL,latency REAL,
  match TEXT, keyset TEXT, status TEXT, retry REAL DEFAULT 0);
CREATE INDEX IF NOT EXISTS outbox ON jobs(status,retry);
CREATE TABLE IF NOT EXISTS receipts(fingerprint TEXT PRIMARY KEY,state TEXT);
CREATE TABLE IF NOT EXISTS hosts(host TEXT PRIMARY KEY,last REAL,blocked REAL);
CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE IF NOT EXISTS sponsors(name TEXT PRIMARY KEY,entity TEXT,count INTEGER);
CREATE TABLE IF NOT EXISTS scans(started REAL,source TEXT,slug TEXT,ok INTEGER,vacancies INTEGER,detail_errors INTEGER,error TEXT);
CREATE TABLE IF NOT EXISTS urls(source TEXT,slug TEXT,url TEXT PRIMARY KEY,checked REAL DEFAULT 0);
CREATE INDEX IF NOT EXISTS urlqueue ON urls(source,slug,checked);
"""


def now_utc():
    return datetime.now(timezone.utc)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def storage(root):
    root.mkdir(parents=True,exist_ok=True)
    db = sqlite3.connect(root/"jobs.sqlite3",timeout=15)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def load_receipts(db, data):
    with db:
        for key in ("sent","pending"):
            items = data[key]
            if not isinstance(items,list) or not all(re.fullmatch("[a-f0-9]{64}",s) for s in items):
                raise ValueError("Invalid historical receipt")
            db.executemany("INSERT OR IGNORE INTO receipts VALUES(?,?)",[(s,key) for s in items])


def usa(location):
    if re.search(r"\b(?:canada|united kingdom|australia|india|costa rica|ontario|toronto|tbilisi|emea|canadian)\b",location,re.I) and not re.search(r"\b(?:US|USA|United States)\b",location,re.I):
        return False
    return bool(radar.US.search(location) or STATE_NAMES.search(location) or STATE_CODES.fullmatch(location)
                or re.search(r"\bWashington,? D\.?C\.?\b", location,re.I))


def apply_substitution(text):
    # Preserve the original minimum unless an explicit alternative is stated.
    m = SUB.search(text)
    if not m:
        return text,None
    years,_ = radar.experience(text[:m.start()] + text[m.end():])
    amount = {"one":1,"two":2,"three":3,"four":4}.get(m[2].lower()) or int(m[2])
    if years is None or years <= 3 or years-amount > 3:
        return text,None
    before = text[:m.start()] + text[m.end():]
    def adjusted(v):
        if not v[1].isdigit() or int(v[1]) != years:
            return v[0]
        return f"{years-amount} years"
    return radar.YEARS.sub(adjusted,before,count=1),m[0]


def basis(source, value):
    if not value:
        return "unknown",None
    if source=="lever":
        return "created",None
    if source=="workday":
        return "start day",None
    if len(str(value))<=10:
        return "publication day",None
    date = radar.timestamp(value)
    if date is None or not re.search(r"(?:Z|[+-]\d\d:?\d\d)$",str(value)):
        return "unknown time zone",None
    return "published",date.timestamp()


def classify(source,slug,row,profile,now):
    title = row["title"]
    if not radar.ROLE.search(title) or radar.EXCLUDE.search(title):
        return
    if "raw" in row:
        raw = row["raw"].copy()
        if source=="greenhouse" and not usa(row["location"]):
            office_locations = [r.get("location") or "" for r in raw.get("offices") or []]
            if not any(usa(loc) for loc in office_locations):
                return
            raw["location"] = {"name":next(loc for loc in office_locations if usa(loc))}
        if source == "greenhouse" and usa(row["location"]) and not radar.US.search(row["location"]):
            raw["location"] = {"name":row["location"]+", USA"}
        if source=="ashby" and usa(row["location"]) and not (raw.get("address") or {}).get("postalAddress"):
            raw["address"]={"postalAddress":{"addressCountry":"US"}}
        if source=="lever" and not raw.get("country") and usa(row["location"]):
            raw["country"]="US"
        job=radar.normalize(source,slug,raw)
        if not job:
            return
    else:
        if not usa(row.get("location") or "") or radar.EXCLUDE.search(row.get("kind","").replace("_"," ")):
            return
        job={k:row[k] for k in ("title","location","date","url","description")}
        job.update(source=source,slug=slug,keys=[digest(f"{source}:{slug}:{row['id']}")])
        salary=radar.PAY.search(job["description"])
        job["pay"] = salary[0] if salary else None
    text = job["description"]
    if RESTRICTED.search(text) or radar.BLOCKED.search(text):
        return
    text=re.sub(r"\bpostgres\b","PostgreSQL",text,flags=re.I)
    text=re.sub(r"\bpowerbi\b","Power BI",text,flags=re.I)
    text=re.sub(r"\bbackups\b","backup",text,flags=re.I)
    text=re.sub(r"\brole[- ]based access control\b","RBAC",text,flags=re.I)
    text=re.sub(r"\bdatabase migrations\b","database migration",text,flags=re.I)
    job["description"],education=apply_substitution(text)
    radar.BOARDS.setdefault(source,{})[slug]=profile
    matched=radar.screen(job,now)
    if not matched:
        return
    matched["education"]=education
    matched["sponsorship"]=("Offered in posting" if SPONSOR.search(text) else
                             "May be considered" if CONSIDER.search(text) else "Not stated")
    matched["date_basis"]=basis(source,row["date"])[0]
    return matched


def format_alert(job):
    message = radar.alert_text(job)
    if job.get("category"):
        message = "<b>"+html.escape(job["category"])+"</b>\n"+message
    if job["date_basis"] == "start day":
        message = message.replace("Posted ", "Start date ")
    if job.get("education"):
        message += "\nConditional on education · " + html.escape(job["education"])
    message += "\nCurrent sponsorship · " + job["sponsorship"]
    return message


def send_one(job):
    # Only the existing bot and configured destination are used. Never log the secret-bearing URL.
    import urllib.request
    import urllib.error
    token=os.environ["TELEGRAM_BOT_TOKEN"].strip()
    body={"chat_id":os.environ["TELEGRAM_CHAT_ID"].strip(),"text":format_alert(job),
          "parse_mode":"HTML","link_preview_options":{"is_disabled":True}}
    request=urllib.request.Request("https://api.telegram.org/bot"+token+"/sendMessage",
             data=json.dumps(body).encode(),headers={"Content-Type":"application/json"})
    try:
        with urllib.request.build_opener(feeds.NoRedirect).open(request,timeout=25) as r:
            return 0 if json.load(r).get("ok") else 600
    except urllib.error.HTTPError as exc:
        if exc.code==429:
            try:
                return max(2,int(json.load(exc).get("parameters",{}).get("retry_after",60)))
            except (ValueError,TypeError,AttributeError):
                return 120
        if 400<=exc.code<500:
            return 1800
        return None
    except Exception:
        return None


def reserve(db,job_id,keys):
    db.commit()
    db.execute("BEGIN IMMEDIATE")
    with db:
        if any(db.execute("SELECT 1 FROM receipts WHERE fingerprint=?",(k,)).fetchone() for k in keys):
            db.execute("UPDATE jobs SET status='seen' WHERE fingerprint=?",(job_id,))
            return False
        db.executemany("INSERT INTO receipts VALUES(?,'pending')",[(k,) for k in keys])
        db.execute("UPDATE jobs SET status='pending' WHERE fingerprint=?",(job_id,))
    return True


async def deliver(db,send=send_one):
    if float(state(db,"pause_delivery_until","0")) > time.time():
        return
    while True:
        job=db.execute("SELECT * FROM jobs WHERE status='queued' AND retry<=? ORDER BY first_seen LIMIT 1",
                       (time.time(),)).fetchone()
        if not job:
            break
        keys=json.loads(job["keyset"])
        jid=job["fingerprint"]
        if not reserve(db,jid,keys):
            continue
        wait=await asyncio.to_thread(send,json.loads(job["match"]))
        if wait is None:
            logging.error("Delivery outcome uncertain. Check pending fingerprint %s",jid)
        elif wait:
            with db:
                db.executemany("DELETE FROM receipts WHERE fingerprint=? AND state='pending'",[(k,) for k in keys])
                db.execute("UPDATE jobs SET status='queued',retry=? WHERE fingerprint=?",(time.time()+wait,jid))
                set_state(db,"pause_delivery_until",time.time()+wait)
            logging.warning("Telegram rejected a request. Pausing for %s seconds",wait)
            break
        else:
            with db:
                db.executemany("UPDATE receipts SET state='sent' WHERE fingerprint=?",[(k,) for k in keys])
                db.execute("UPDATE jobs SET status='sent' WHERE fingerprint=?",(jid,))
        await asyncio.sleep(1.2)


def state(db,key,default=""):
    row=db.execute("SELECT value FROM state WHERE key=?",(key,)).fetchone()
    return row[0] if row else default


def set_state(db,key,value):
    db.execute("INSERT OR REPLACE INTO state VALUES(?,?)",(key,str(value)))


def remember(db,source,slug,row,job,now,first_board):
    key=digest(f"{source}:{slug}:{row['id']}")
    posted,epoch=basis(source,row.get("date"))
    start=now.timestamp()
    keys=job["keys"] if job else [key]
    old=db.execute("SELECT status,first_seen FROM jobs WHERE fingerprint=?",(key,)).fetchone()
    first=old["first_seen"] if old else start
    latency=round(first-epoch,2) if epoch and epoch<=first else None
    status="filtered"
    if job:
        if any(db.execute("SELECT 1 FROM receipts WHERE fingerprint=?",(k,)).fetchone() for k in keys):
            status="seen"
        elif job["fresh"] or (job["recent"] and job["years"] is not None) or (
                not job["date"] and not first_board and not old):
            status="queued"
        else:
            status="report_only"
    if old and old["status"] in ("sent","pending","seen"):
        status=old["status"]
    db.execute("""INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)
        ON CONFLICT(fingerprint) DO UPDATE SET last_seen=excluded.last_seen,
        title=excluded.title,location=excluded.location,url=excluded.url,
        published=coalesce(excluded.published,jobs.published),
        date_basis=CASE WHEN excluded.published IS NULL THEN jobs.date_basis ELSE excluded.date_basis END,
        latency=coalesce(jobs.latency,excluded.latency), match=excluded.match,
        keyset=excluded.keyset,status=excluded.status""",
        (key,source,slug,row["title"],row.get("location",""),row["url"],row.get("date"),posted,
         first,start,latency,json.dumps(job) if job else None,json.dumps(keys),status))
    return status


def load_cdx(db,path):
    found=set()
    with path.open() as f:
        for line in f:
            record=json.loads(line)
            pair=add_url(db,record["url"],"", "Common Crawl")
            if pair:
                found.add(pair)
    db.commit()
    return len(found)


def add_board(db,source,slug,name,origin):
    db.execute("""INSERT OR IGNORE INTO sources(source,slug,name,origin) VALUES(?,?,?,?)""",
               (source,slug,name or slug.split(".")[0],origin))


def add_url(db,url,name,origin):
    found=feeds.board_from_url(url)
    if not found:
        return
    source,slug=found
    if source=="smartrecruiters":
        path=urlsplit(url).path
        if not re.fullmatch(r"/[\w.-]+/\d+[\w-]*/?",path):
            return
        db.execute("INSERT OR IGNORE INTO urls(source,slug,url) VALUES(?,?,?)",
                   (source,slug,"https://jobs.smartrecruiters.com"+path.rstrip("/")))
    add_board(db,source,slug,name,origin)
    return found


def profile_for(db,source,slug,name):
    profile=radar.BOARDS.get(source,{}).get(slug,{"name":name}).copy()
    record=db.execute("SELECT entity,count FROM sponsors WHERE name=?",(feeds.employer_key(name),)).fetchone()
    if record:
        profile.update(uscis_name=record[0],approvals=record[1])
    return profile


def discover_dataset(db,rows):
    found=set()
    for r in rows:
        name=(r.get("company_name") or "").strip()
        hit=db.execute("SELECT 1 FROM sponsors WHERE name=?",(feeds.employer_key(name),)).fetchone()
        # Historical employers can contribute a live board even if the seed vacancy expired.
        if not r.get("active") and "smartrecruiters.com" in r.get("url",""):
            continue
        pair=add_url(db,r.get("url",""),name,"USCIS + directory" if hit else "public directory")
        if pair:
            found.add(pair)
    return len(found)


async def refresh(db,client,force=False):
    outcomes={}
    for dataset in ("uscis","directory","common_crawl","sitemap"):
        if not force and float(state(db,"next_"+dataset,"0")) > time.time():
            continue
        try:
            if dataset=="uscis":
                records=feeds.sponsors(await client.request(feeds.HISTORY))
                if not records:
                    raise ValueError("No employer rows")
                db.executemany("INSERT OR REPLACE INTO sponsors VALUES(?,?,?)",
                    [(feeds.employer_key(n),n,c) for n,c in records.items()])
                outcomes[dataset]=len(records)
            elif dataset=="directory":
                outcomes[dataset]=discover_dataset(db,await client.json(feeds.DATASET))
            elif dataset=="common_crawl":
                index=int(state(db,"index","0"))
                urls=await feeds.common_crawl(client,index)
                outcomes[dataset]=len(set(filter(None,(add_url(db,url,"","Common Crawl") for url in urls))))
                set_state(db,"index",index+1)
            else:
                boards=db.execute("SELECT slug,name FROM sources WHERE source='workday' ORDER BY slug").fetchall()
                if not boards:
                    raise ValueError("No Workday directory")
                idx=int(state(db,"sitemap_cursor","0"))
                slug,name=boards[idx%len(boards)]
                set_state(db,"sitemap_cursor",idx+1)
                urls=await feeds.workday_map(client,slug)
                outcomes[dataset]=len(urls)
                for url in urls:
                    add_url(db,url,name,"Workday sitemap")
            wait={"uscis":30*86400,"directory":86400,"common_crawl":86400,"sitemap":1800}[dataset]
        except Exception as exc:
            outcomes[dataset]=failure(exc)
            wait=max(3600,getattr(exc,"wait",0))
        set_state(db,"next_"+dataset,time.time()+wait)
        set_state(db,"last_"+dataset,outcomes[dataset])
        db.commit()
    return outcomes


def failure(exc):
    if isinstance(exc,feeds.Refused):
        return "policy skip"
    return "HTTP "+str(exc.code) if hasattr(exc,"code") else type(exc).__name__


def seed(db):
    load_receipts(db,{"sent":json.loads(SEED.read_text()),"pending":[]})
    if not state(db,"seeded"):
        for source,items in radar.BOARDS.items():
            for slug,meta in items.items():
                add_board(db,source,slug,meta["name"],"original")
        for url,name in [
            ("https://ucar.wd5.myworkdayjobs.com/UCAR_Careers","UCAR"),
            ("https://utulsa-ibvjjb.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1","University of Tulsa"),
            ("https://careers-cotiviti.icims.com/jobs/search","Cotiviti"),
            ("https://jobs.smartrecruiters.com/CityAndCountyOfSanFrancisco1/3743990013780745","City and County of San Francisco")]:
            add_url(db,url,name,"startup")
        set_state(db,"seeded",1)
        db.commit()


def validate_url(url):
    parsed=urlsplit(url)
    return parsed.scheme=="https" and parsed.hostname and not parsed.username and not re.search(r"\s",url)


async def scan(db,client,board):
    start=time.time()
    source,slug=board["source"],board["slug"]
    errors=Counter()
    total=0
    err=None
    offset=board["cursor"] if board["deep"] else 0
    cursor=board["cursor"]
    deep=board["deep"]
    try:
        if source=="smartrecruiters":
            listings=db.execute("""SELECT url FROM urls WHERE source=? AND slug=?
                    ORDER BY checked LIMIT 6""",(source,slug)).fetchall()
            rows=[]
            for item in listings:
                url=item["url"]
                row=dict(id=url.split("/")[-1].split("-")[0],url=url)
                try:
                    rows.append(await feeds.details(client,source,row))
                except feeds.Limited:
                    raise
                except Exception as exc:
                    errors[failure(exc)]+=1
                db.execute("UPDATE urls SET checked=? WHERE url=?",(time.time(),url))
            if not rows:
                raise ValueError("No active structured postings")
        else:
            rows,next_offset=await feeds.listings(client,source,slug,offset)
            if offset or not cursor:
                cursor=next_offset
            deep=int(bool(cursor) and not offset)
        profile=profile_for(db,source,slug,board["name"])
        first_board=not board["last"]
        total=len(rows)
        observed=now_utc()
        for row in rows:
            try:
                if not row.get("title") or not validate_url(row["url"]):
                    raise ValueError("Invalid posting")
                matched=None
                if radar.ROLE.search(row["title"]) and not radar.EXCLUDE.search(row["title"]):
                    if source in ("oracle","workday","icims"):
                        try:
                            await feeds.details(client,source,row)
                        except Exception as exc:
                            errors[failure(exc)]+=1
                            # Keep prior match and outbox intact through a temporary detail failure.
                            jid=digest(f"{source}:{slug}:{row['id']}")
                            if not db.execute("SELECT 1 FROM jobs WHERE fingerprint=?",(jid,)).fetchone():
                                remember(db,source,slug,row,None,observed,first_board)
                                db.execute("UPDATE jobs SET status='detail_retry' WHERE fingerprint=?",(jid,))
                            continue
                    matched=classify(source,slug,row,profile,observed)
                remember(db,source,slug,row,matched,observed,first_board)
            except (KeyError,ValueError,TypeError,AttributeError,IndexError) as exc:
                errors[failure(exc)]+=1
        delay=3600 if source=="smartrecruiters" else 900 if source in ("workday","icims","oracle") else 1800
        db.execute("""UPDATE sources SET due=?,failures=0,last=?,error=NULL,vacancies=?,cursor=?,deep=?
                   WHERE source=? AND slug=?""",(time.time()+delay,start,total,cursor,deep,source,slug))
    except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,feeds.Refused,feeds.Limited,EOFError) as exc:
        err=failure(exc)
        delay=max(getattr(exc,"wait",0),min(86400,900*2**min(7,board["failures"])))
        if err in ("HTTP 403","HTTP 404","policy skip"):
            delay=max(delay,86400)
        db.execute("UPDATE sources SET due=?, failures=failures+1,error=? WHERE source=? AND slug=?",
                   (time.time()+delay,err,source,slug))
    db.execute("INSERT INTO scans VALUES (?,?,?,?,?,?,?)",(start,source,slug,int(err is None),
              total,sum(errors.values()),err or (json.dumps(errors) if errors else None)))
    db.commit()
    return {"source":source,"board":slug,"employer":board["name"],"origin":board["origin"],
            "ok":err is None,"listings":total,"failure":err,"detail_errors":dict(errors),
            "duration_seconds":round(time.time()-start,1)}


def due_boards(db,limit):
    # Round robin prevents one very large ATS directory delaying all other providers.
    return db.execute("""SELECT *,row_number() OVER(PARTITION BY source ORDER BY due,rowid) AS position
        FROM sources WHERE due<=? ORDER BY position,source LIMIT ?""",(time.time(),limit)).fetchall()


def metrics(db,client,results,discovered,started):
    coverage={}
    for row in results:
        c=coverage.setdefault(row["source"],dict(ok=0,failed=0,vacancies=0,detail_errors=0))
        c["ok" if row["ok"] else "failed"]+=1
        c["vacancies"]+=row["listings"]
        c["detail_errors"]+=sum(row["detail_errors"].values())
    ages=[r[0] for r in db.execute("SELECT latency FROM jobs WHERE first_seen>=? AND latency IS NOT NULL",(started,))]
    recent=[a for a in ages if a<=72*3600]
    return {"time":now_utc().isoformat(),"cycle_seconds":round(time.time()-started,2),
            "discovery":discovered,"catalog":dict(db.execute("SELECT source,count(*) FROM sources GROUP BY source")),
            "checked":len(results),"successful_boards":sum(r["ok"] for r in results),
            "employers_returning_jobs":len({r["employer"].casefold() for r in results if r["listings"]}),
            "openings_returned":sum(r["listings"] for r in results),
            "first_seen_this_cycle":db.execute("SELECT count(*) FROM jobs WHERE first_seen>=?",(started,)).fetchone()[0],
            "database_status":dict(db.execute("SELECT status,count(*) FROM jobs GROUP BY status")),
            "requests":dict(client.count),"platforms":coverage,
            "publication_to_first_seen_seconds":{"samples":len(ages),"min":min(ages,default=None),
             "median":statistics.median(ages) if ages else None,"samples_within_72h":len(recent),
             "median_within_72h":statistics.median(recent) if recent else None},
            "boards":results, "http_by_host":client.by_host}


def save_json(path,data):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,indent=2)+"\n")
    tmp.replace(path)


async def cycle(db,root,client,opts):
    started=time.time()
    client.count.clear()
    client.by_host.clear()
    if os.getenv("JOBRADAR_PROFILE"):
        import backfill, fit
        backfill.ensure(db)
        discovered=await backfill.refresh(db,client) if not opts.offline_directory else {}
        results=await backfill.run(db,client,fit.profile())
        report=metrics(db,client,results,discovered,started)
        report["funnel"]=backfill.counts(db,started)
        save_json(root/"latest.json",report)
        if results:save_json(root/"last-scan.json",report)
        with db:
            set_state(db,"last_cycle",time.time())
            if report["successful_boards"]:set_state(db,"last_success",time.time())
        return report
    discovered=await refresh(db,client) if not opts.offline_directory else {}
    work=due_boards(db,opts.limit)
    tasks=[asyncio.create_task(scan(db,client,b)) for b in work]
    try:
        results=await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
    report=metrics(db,client,results,discovered,started)
    with db:
        db.execute("DELETE FROM scans WHERE started<?",(time.time()-30*86400,))
        set_state(db,"last_cycle",time.time())
        if report["successful_boards"]:
            set_state(db,"last_success",time.time())
    save_json(root/"latest.json",report)
    if results:
        save_json(root/"last-scan.json",report)
    logging.info("%s",json.dumps({k:v for k,v in report.items() if k not in ("boards","http_by_host")}))
    return report


async def notify_loop(db):
    while True:
        await deliver(db)
        await asyncio.sleep(2)


async def main(opts):
    os.umask(0o077)
    root=Path(opts.state_dir)
    db=storage(root)
    if opts.health:
        status={"last_tick":float(state(db,"last_tick","0")),"last_success":float(state(db,"last_success","0")),
                "pending":db.execute("SELECT count(*) FROM jobs WHERE status='pending'").fetchone()[0],
                "failed_sources":db.execute("SELECT count(*) FROM sources WHERE failures>0").fetchone()[0]}
        print(json.dumps(status))
        return int(time.time()-status["last_tick"]>180 or time.time()-status["last_success"]>3600 or status["pending"]>0)
    lock=(root/"worker.lock").open("a")
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    seed(db)
    if opts.cdx:
        logging.info("Imported %s distinct boards from public CDX data",load_cdx(db,Path(opts.cdx)))
    if opts.history:
        load_receipts(db,json.loads(Path(opts.history).read_text()))
        with db:
            set_state(db,"imported",1)
    if opts.deliver and (not state(db,"imported") or not all(os.environ.get(k,"").strip() for k in
                         ["TELEGRAM_BOT_TOKEN","TELEGRAM_CHAT_ID"])):
        raise SystemExit("Import delivery history and configure both bot secrets before enabling delivery.")
    client=feeds.PublicClient(db)
    notifier=asyncio.create_task(notify_loop(db)) if opts.deliver and not opts.once else None
    active=None
    active_since=0
    try:
        while True:
            with db:
                set_state(db,"last_tick",time.time())
            if notifier and notifier.done():
                notifier.result()
                raise RuntimeError("Notification worker stopped")
            if active and active.done():
                active.result()
                active=None
            if active and time.monotonic()-active_since>900:
                raise TimeoutError("Batch exceeded 15 minutes, service restart required")
            if not active:
                active_since=time.monotonic()
                active=asyncio.create_task(cycle(db,root,client,opts))
            if opts.once:
                result=await active
                if opts.deliver:
                    await deliver(db)
                return int(bool(result["checked"]) and not result["successful_boards"])
            await asyncio.sleep(60)
    finally:
        if notifier:
            notifier.cancel()
        if active and not active.done():
            active.cancel()
        await asyncio.gather(*[t for t in [notifier,active] if t],return_exceptions=True)
        db.close()
        lock.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once",action="store_true",help="Run one due batch and exit")
    parser.add_argument("--state-dir",default=".jobradar")
    parser.add_argument("--limit",type=int,default=32,help="Boards per batch, no cap on notifications")
    parser.add_argument("--deliver",action="store_true")
    parser.add_argument("--cdx",help="Optional Common Crawl CDX JSON-lines cache")
    parser.add_argument("--history",help="Import the jobradar-history branch's history.json")
    parser.add_argument("--health",action="store_true")
    parser.add_argument("--offline-directory",action="store_true",help="Use already discovered boards")
    args=parser.parse_args()
    if not 1<=args.limit<=500:
        parser.error("Choose 1 to 500 boards per batch")
    logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s",level=logging.INFO)
    raise SystemExit(asyncio.run(main(args)))
