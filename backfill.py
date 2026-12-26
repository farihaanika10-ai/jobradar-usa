"""Resumable, description-first backfill and screening for the scheduled worker."""
import asyncio
import http.client
import zlib
from collections import Counter,defaultdict
import json
import logging
import re
import time
from urllib.parse import urlsplit
import catalog
import continuous as w
import discovery as feeds
import fit

def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS decisions(
      fingerprint TEXT PRIMARY KEY, stage TEXT NOT NULL, reason TEXT NOT NULL,
      category TEXT, eligibility TEXT, flags TEXT, active INTEGER DEFAULT 1)""")
    db.execute("CREATE INDEX IF NOT EXISTS jobs_by_board ON jobs(source,slug)")
    db.execute("CREATE INDEX IF NOT EXISTS jobs_by_seen ON jobs(last_seen)")
    db.commit()

def expand(db,rows,origin):
    added=0
    known={(s,b.lower()) for s,b in db.execute("SELECT source,slug FROM sources")}
    for source,slug,name in rows:
        key=(source,slug.lower())
        if key in known:continue
        w.add_board(db,source,slug,name,origin)
        added+=1
        known.add(key)
    db.commit()
    return added

async def refresh(db,client):
    out={}
    if not w.state(db,"expanded_v2"):
        # Re-evaluate old, filtered and missing-description records. Keep every receipt.
        w.set_state(db,"next_directory",0)
        with db:
            db.execute("UPDATE sources SET due=0,cursor=0,deep=0 WHERE failures=0")
            db.execute("UPDATE jobs SET status='legacy' WHERE status IN ('queued','report_only')")
            w.set_state(db,"expanded_v2",1)
    out.update(await w.refresh(db,client))
    out["regional_added"]=expand(db,catalog.additional_seeds(),"regional and education")
    if time.time()>=float(w.state(db,"next_open_boards",0)):
        try:
            raw=await client.request(catalog.DIRECTORY)
            rows=list(catalog.extra_boards(raw))
            if not rows:raise ValueError("No board entries")
            out["public_boards_added"]=expand(db,rows,"Dougal Paw CC BY 4.0")
            wait=86400
        except Exception as exc:
            out["public_boards_error"]=w.failure(exc)
            wait=max(3600,getattr(exc,"wait",0))
        with db:w.set_state(db,"next_open_boards",time.time()+wait)
    return out

def ordered(db,now):
    """No static per-provider quota or priority for the original list."""
    pools=defaultdict(list)
    for row in db.execute("SELECT * FROM sources WHERE due<=? ORDER BY due,rowid",(now,)):
        if float(w.state(db,"defer:"+row["source"],0))>now:continue
        pools[row['source']].append(row)
    for kind,boards in pools.items():
        # Each source gets an opportunity to finish its backfill before routine refreshes.
        first=[];resume=[];repeat=[]
        for b in boards:
            if b['cursor'] or b['deep']:resume.append(b)
            elif not b['due'] or not b['last']:first.append(b)
            else:repeat.append(b)
        by_key={(r["source"],r["slug"]):r for r in first}
        rotated=[by_key[(s,b)] for s,b,n in catalog.interleave([(r["source"],r["slug"],r["name"]) for r in first])]
        work=[]
        for i in range(max(len(rotated),len(resume))):
            if i<len(resume):work.append(resume[i])
            if i<len(rotated):work.append(rotated[i])
        # Recheck completed boards while slower providers continue paging.
        pools[kind]=iter(work+repeat)
    return pools

def write(db,s,b,n,row,decision,now):
    stamp=now.timestamp()
    identifier=w.digest(f"{s}:{b}:{row['id']}")
    keys=[identifier]
    internal=(row.get("raw") or {}).get("internal_job_id")
    if internal:keys.append(w.digest(f"{s}:{b}:internal-{internal}"))
    previous=db.execute("SELECT first_seen FROM jobs WHERE fingerprint=?",(identifier,)).fetchone()
    first=previous[0] if previous else stamp
    basis,epoch=w.basis(s,row.get("date"))
    latency=round(first-epoch,2) if epoch and epoch<=first else None
    job=None
    category=decision["category"]
    status="filtered"
    if category:
        profile=w.profile_for(db,s,b,n)
        timestamp=w.radar.timestamp(row.get("date"))
        age=(stamp-timestamp.timestamp())/3600 if timestamp else None
        months=decision.get("months")
        preferred=decision.get("preferred")
        raw=row.get("raw") or {}
        pay=(raw.get("compensation") or {}).get("scrapeableCompensationSalarySummary") if s=="ashby" else None
        rate=raw.get("salaryRange") or {}
        if s=="lever" and rate.get("min") and rate.get("max"):
            pay=f"{rate.get('currency','')} {rate['min']}–{rate['max']} {rate.get('interval','')}".strip()
        if not pay:
            text=fit.unpack(s,b,row)[3]
            m=w.radar.PAY.search(text)
            if m:pay=m[0]+(" (one of multiple ranges)" if w.radar.PAY.search(text,m.end()) else "")
        job=dict(profile,source=s,slug=b,title=row["title"].strip(),location=decision["location"],
                 url=row["url"],date=timestamp.date().isoformat() if timestamp else None,
                 skills=decision["skills"],keys=keys,score=decision["score"],pay=pay,
                 fresh=age is not None and 0<=age<=72,recent=age is not None and 0<=age<=336,
                 years=round(months/12,2) if months is not None else None,
                 preferred=round(preferred/12,2) if preferred is not None else None,
                 date_basis=basis,sponsorship=decision["sponsorship"],category=category,
                 education="Explicit substitution in posting" if decision.get("credit") else None,
                 checks=decision.get("required",[]),review=decision.get("review",[]),gaps=decision.get("gaps",[]))
        # The alert route is deliberately narrower than the search. No age test,
        # top-k filter or daily limit is used. All categories are retained.
        if any(db.execute("SELECT 1 FROM receipts WHERE fingerprint=?",(k,)).fetchone() for k in keys):
            status="seen"
        else:status="queued" if category==fit.STRONG else "report_only"
    db.execute("""INSERT OR REPLACE INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)""",
        (identifier,s,b,row.get("title",""),decision["location"],row["url"],row.get("date"),basis,
         first,stamp,latency,json.dumps(job,separators=(",",":")) if job else None,
         json.dumps(keys) if job else "[]",status))
    flags={k:decision[k] for k in ("via","months","gap","restriction_evidence","conditional","credit","required","preferred_skills","gaps","review") if decision.get(k) is not None and decision[k] not in ("",[]) and decision[k] is not False}
    db.execute("INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?,?,1)",(identifier,decision["stage"],
        decision["reason"],category,decision["sponsorship"],json.dumps(flags,separators=(",",":")) if flags else ""))
    return identifier

def dedupe(matches):
    keys=set()
    for j in sorted(matches,key=lambda j:(fit.LEVELS.index(j.get('category',fit.STRONG)), -j['score'],j['name'].casefold(),j['title'].casefold())):
        if set(j["keys"]).isdisjoint(keys):
            keys.update(j['keys'])
            yield j

def counts(db,started):
    data=Counter();categories=Counter();reasons=Counter();eligibility=Counter()
    for stage,reason,category,sponsor,count in db.execute("""select a.stage,a.reason,a.category,a.eligibility,count(*)
        from decisions a join jobs j using(fingerprint) where j.last_seen>=? and a.active=1
        group by 1,2,3,4""",(started,)):
        for name in fit.STAGES[:fit.STAGES.index(stage)+1]:data[name]+=count
        if category:categories[category]+=count
        else:reasons[reason]+=count
        eligibility[sponsor]+=count
    return dict(stages={k:data[k] for k in fit.STAGES},category_counts={k:categories[k] for k in fit.LEVELS},
                rejection_counts=dict(reasons),eligibility=dict(eligibility),
                discovered_labels=db.execute("SELECT count(distinct lower(name)) from sources").fetchone()[0],
                checked_labels=db.execute("SELECT count(distinct lower(name)) from sources where last is not null").fetchone()[0])

def retry(db,source,slug,board,exc):
    reason=w.failure(exc)
    wait=max(getattr(exc,"wait",0),min(86400,900*2**min(7,board["failures"])))
    if reason in ("HTTP 404","policy skip","HTTP 403"):wait=max(wait,86400)
    if isinstance(exc,feeds.Limited):
        w.set_state(db,"defer:"+source,time.time()+max(60,exc.wait))
    db.execute("UPDATE sources SET due=?,error=?,failures=failures+1 WHERE source=? AND slug=?",
               (time.time()+wait,reason,source,slug))
    db.commit()
    return reason

async def one(db,client,board,cv,deadline):
    s,b,n=board["source"],board["slug"],board["name"]
    start=time.time();cursor=board["cursor"];errors=Counter()
    key=f"walk:{s}:{b}"
    mark=float(w.state(db,key,0))
    if not mark:
        mark=start
        w.set_state(db,key,mark)
    total=0;reason=None;complete=False
    try:
        if s=="smartrecruiters":
            # Public HTML URLs are independent postings. The restricted company
            # endpoint is not used. Each URL has its own resume position.
            rows=[dict(url=u,id=u.split("/")[-1].split("-")[0],title="",location="",date=None)
                  for (u,) in db.execute("""SELECT url FROM urls WHERE source=? AND slug=? AND
                                            checked<? ORDER BY checked,url""",(s,b,mark))]
            next_cursor=0
        else:
            rows,next_cursor=await feeds.listings(client,s,b,cursor)
        paged=s in ("workday","oracle","icims","smartrecruiters")
        if cursor and rows:
            signature=w.digest(json.dumps([row.get("id") for row in rows]))
            if w.state(db,key+":lastpage")==signature:raise ValueError("Repeated listing page")
        interrupted=False
        for row in rows:
            if not w.validate_url(row.get("url","")) or urlsplit(row["url"]).password:
                errors["invalid URL"]+=1
                continue
            fingerprint=w.digest(f"{s}:{b}:{row['id']}")
            if paged:
                if db.execute("SELECT 1 FROM jobs WHERE fingerprint=? AND last_seen>=?",(fingerprint,mark)).fetchone():continue
                if time.monotonic()>=deadline:
                    interrupted=True
                    break
                try:
                    await feeds.details(client,s,row)
                except (feeds.Limited,feeds.Refused):raise
                except Exception as exc:
                    errors[w.failure(exc)]+=1
                    if str(exc)=="Closed posting" or getattr(exc,"code",0) in (404,410):row["closed"]=True
                    row.setdefault("title","")
                    if not row["title"]:row["title"]="Unverified posting"
                if s=="smartrecruiters":db.execute("UPDATE urls SET checked=? WHERE url=?",(time.time(),row["url"]))
            try:
                decision=fit.analyze(s,b,row,cv)
                write(db,s,b,n,row,decision,w.now_utc())
                total+=1
            except (ValueError,AttributeError,TypeError,KeyError,IndexError,OverflowError) as exc:
                errors[type(exc).__name__]+=1
                if row.get("id") and isinstance(row.get('title'),str):
                    rejected=dict(stage="retrieved",reason="malformed posting",category=None,location="",
                                  sponsorship="Not evaluated")
                    write(db,s,b,n,dict(row,date=None),rejected,w.now_utc())
            if total%100==0:
                db.commit()
                await asyncio.sleep(0)
        complete=not interrupted and not next_cursor
        if complete:
            # Only a full pass can retire stale rows. A failed page never closes unseen jobs.
            db.execute("""UPDATE decisions SET active=0 WHERE fingerprint IN
                (SELECT fingerprint FROM jobs WHERE source=? AND slug=? AND last_seen<?)""",(s,b,mark))
            db.execute("""UPDATE jobs SET status='closed' WHERE source=? AND slug=? AND last_seen<?""",(s,b,mark))
            db.execute("DELETE FROM state WHERE key IN (?,?)",(key,key+":lastpage"))
            due=time.time()+(3600 if paged else 1800)
            cursor=0
        else:
            if not interrupted:
                cursor=next_cursor
                w.set_state(db,key+":lastpage",w.digest(json.dumps([row.get("id") for row in rows])))
            due=time.time()
        db.execute("""UPDATE sources SET last=?,due=?,cursor=?,deep=?,error=NULL,failures=0,
          vacancies=(SELECT count(*) FROM jobs WHERE source=? AND slug=? AND last_seen>=?)
          WHERE source=? AND slug=?""",(start,due,cursor,int(not complete),s,b,mark,s,b))
        db.commit()
    except (OSError,ValueError,TypeError,AttributeError,KeyError,IndexError,feeds.Refused,feeds.Limited,EOFError,http.client.HTTPException,zlib.error,OverflowError) as exc:
        reason=retry(db,s,b,board,exc)
    return dict(source=s,board=b,employer=n,origin=board["origin"],ok=not reason,listings=total,
                failure=reason,detail_errors=dict(errors),complete=complete,duration_seconds=round(time.time()-start,1))

async def run(db,client,cv,seconds=215):
    groups=ordered(db,time.time())
    deadline=time.monotonic()+seconds
    results=[]
    async def consume(kind):
        for board in groups[kind]:
            if time.monotonic()>=deadline or float(w.state(db,"defer:"+kind,0))>time.time():break
            results.append(await one(db,client,board,cv,deadline))
    # A time slice protects GitHub's runner deadline. No job, page, or result is
    # truncated at a fixed count. All unfinished boards keep their place.
    await asyncio.gather(*(consume(k) for k in groups for _ in range(3 if k in ("oracle","icims") else 1)))
    return results

