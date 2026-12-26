"""Public feed discovery and adapters. Network traffic is limited to supported hosts."""
import asyncio
from collections import Counter
import csv
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import gzip
import html
from html.parser import HTMLParser
import io
import json
import re
import time
import urllib.error
from urllib.parse import urlsplit, urljoin, urlencode, quote
import urllib.request
from urllib.robotparser import RobotFileParser
import xml.etree.ElementTree as ET

import jobradar as radar

DATASET = "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json"
HISTORY = "https://www.uscis.gov/sites/default/files/document/data/h1b_datahubexport-2023.csv"
INDEX = "https://index.commoncrawl.org"
USER = "JobRadarUSA"
SLUG = r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}"
DOMAINS = {
    "boards.greenhouse.io": "greenhouse", "job-boards.greenhouse.io": "greenhouse",
    "jobs.ashbyhq.com": "ashby", "jobs.lever.co": "lever",
    "jobs.smartrecruiters.com": "smartrecruiters"
}
PLATFORMS = {
    "workday": r"[a-z0-9-]+\.wd[0-9]+\.myworkdayjobs\.com",
    "oracle": r"[a-z0-9-]+\.fa\.(?:ocs\.)?oraclecloud\.com",
    "icims": r"[a-z0-9-]+\.icims\.com"
}
APIS = {"api.ashbyhq.com", "index.commoncrawl.org"}
ALLOWED = set(DOMAINS) | APIS | {"raw.githubusercontent.com", "www.uscis.gov",
                                 "boards-api.greenhouse.io", "api.lever.co"}
MAX_SIZE = 48 * 1024 * 1024


def board_from_url(url):
    """Derive a canonical (platform, board) using the public URL, never a supplied API target."""
    try:
        u = urlsplit(url)
        host = u.hostname or ""
        if u.scheme != "https" or u.netloc.lower() != host:
            return
        path = u.path.strip("/").split("/")
        if host in DOMAINS:
            slug = path[0]
            if re.fullmatch(SLUG, slug) and slug.lower() not in {"embed", "meeting", "api", "jobs", "search"}:
                return DOMAINS[host], slug
        if re.fullmatch(PLATFORMS["workday"], host):
            if re.fullmatch("[a-z]{2}-[A-Z]{2}", path[0]):
                path = path[1:]
            if path and path[0] not in ("job", "wday") and re.fullmatch(SLUG, path[0]):
                return "workday", host + "/" + path[0]
        if re.fullmatch(PLATFORMS["oracle"], host):
            site = re.search(r"/CandidateExperience/[a-zA-Z-]+/sites/(" + SLUG + r")(?:/|$)", u.path)
            if site:
                return "oracle", host + "/" + site[1]
        if re.fullmatch(PLATFORMS["icims"], host):
            return "icims", host
    except (ValueError, TypeError, AttributeError):
        return


class Refused(Exception):
    pass


class Limited(Exception):
    def __init__(self, code, wait):
        self.code, self.wait = code, wait
        super().__init__(f"HTTP {code}")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if (req.full_url == "https://www.uscis.gov/robots.txt" and
                newurl == "https://www.uscis.gov/sites/default/files/robots.txt"):
            return super().redirect_request(req,fp,code,msg,headers,newurl)
        return None


def _read(url, post):
    # No cookies, authentication or redirects to data-supplied URLs.
    request = urllib.request.Request(url, headers={
        "User-Agent": "JobRadarUSA/3.0 (+https://github.com/farihaanika10-ai/jobradar-usa)",
        "Accept-Encoding": "gzip", "Content-Type": "application/json",
    }, data=json.dumps(post).encode() if post is not None else None)
    with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as r:
        body = gzip.GzipFile(fileobj=r) if r.headers.get("Content-Encoding") == "gzip" else r
        data = body.read(MAX_SIZE + 1)
        if len(data) > MAX_SIZE:
            raise ValueError("Feed exceeds size limit")
        return data


def retry_seconds(value, default=1800):
    try:
        return max(60, int(value))
    except (TypeError, ValueError):
        try:
            return max(60, int(parsedate_to_datetime(value).timestamp() - time.time()) + 1)
        except (TypeError, ValueError, OverflowError):
            return default


class PublicClient:
    def __init__(self, db):
        self.db = db
        self.locks = {}
        self.limits = asyncio.Semaphore(6)
        self.workday_pace=asyncio.Lock()
        self.last_workday=0
        self.robots = {}
        self.count = Counter()
        self.by_host = {}

    async def request(self, url, post=None):
        u = urlsplit(url)
        host = u.hostname or ""
        if u.scheme != "https" or u.netloc != host or not (
                host in ALLOWED or any(re.fullmatch(p, host) for p in PLATFORMS.values())):
            raise Refused("Unapproved host")
        async with self.locks.setdefault(host, asyncio.Lock()):
            delay = 6 if host == "index.commoncrawl.org" else 1.1
            if host not in APIS:
                # Prefer robots rules for HTML and board surfaces. The CDX API explicitly
                # permits queries. Ashby's documented public job-board endpoint has no robots file.
                if host not in self.robots or self.robots[host][0] < time.time():
                    robots = RobotFileParser()
                    try:
                        raw = await self.fetch(host, f"https://{host}/robots.txt", None, delay)
                        robots.parse(raw.decode("utf8", "replace").splitlines())
                    except urllib.error.HTTPError as exc:
                        if exc.code not in (404, 410):
                            raise
                        robots.parse([])
                    self.robots[host] = time.time()+86400, robots
                robots = self.robots[host][1]
                if not robots.can_fetch(USER, url):
                    self.count["policy_skips"] += 1
                    raise Refused("robots.txt")
                rate = robots.request_rate(USER)
                delay = max(delay, robots.crawl_delay(USER) or 0, rate.seconds/rate.requests if rate and rate.requests else 0)
            return await self.fetch(host, url, post, delay)

    async def fetch(self, host, url, post, delay):
        row = self.db.execute("SELECT last,blocked FROM hosts WHERE host=?", (host,)).fetchone()
        if row:
            if row[1] > time.time():
                self.count["deferred"] += 1
                raise Limited(429, int(row[1]-time.time()) + 1)
            await asyncio.sleep(max(0, row[0]+delay-time.time()))
        if host.endswith(".myworkdayjobs.com"):
            async with self.workday_pace:
                await asyncio.sleep(max(0,self.last_workday+2-time.monotonic()))
                self.last_workday=time.monotonic()
        counts = self.by_host.setdefault(host, Counter())
        blocked = 0
        async with self.limits:
            try:
                data = await asyncio.to_thread(_read, url, post)
                self.count["ok"] += 1
                counts["ok"] += 1
                self.count["bytes"] += len(data)
                return data
            except Exception as exc:
                code = getattr(exc, "code", type(exc).__name__)
                self.count["failed"] += 1
                self.count[str(code)] += 1
                counts[str(code)] += 1
                if code in (429, 503) or isinstance(exc, urllib.error.HTTPError) and exc.headers.get("Retry-After"):
                    seconds = retry_seconds(exc.headers.get("Retry-After"))
                    blocked = time.time() + seconds
                    raise Limited(code, seconds) from None
                raise
            finally:
                self.db.execute("INSERT OR REPLACE INTO hosts VALUES(?,?,?)", (host, time.time(), blocked))
                self.db.commit()

    async def json(self, url, post=None):
        return json.loads(await self.request(url, post))


def employer_key(name):
    return re.sub(r"[^A-Z0-9]", "", name.upper())


def sponsors(raw):
    result = Counter()
    for row in csv.DictReader(io.StringIO(raw.decode("latin1"))):
        if row["Fiscal Year"] == "2023" and row["Employer"]:
            result[row["Employer"]] += int(row["Initial Approval"]) + int(row["Continuing Approval"])
    return {name: n for name, n in result.items() if n}


async def common_crawl(client, number):
    collection = (await client.json(INDEX + "/collinfo.json"))[0]["id"]
    if not re.fullmatch(r"CC-MAIN-\d{4}-\d{2}", collection):
        raise ValueError("Unexpected index")
    # One bounded query per day. Rotate both directory and alphabetic prefix.
    sites = ["jobs.ashbyhq.com", "job-boards.greenhouse.io", "jobs.lever.co", "jobs.smartrecruiters.com"]
    prefix = (" " + "abcdefghijklmnopqrstuvwxyz0123456789")[(number//len(sites)) % 37].strip()
    params = urlencode({"url": sites[number % len(sites)] + "/" + prefix + "*",
                        "output": "json", "filter": "status:200", "fl": "url", "page": number//(len(sites)*37)})
    raw = await client.request(f"{INDEX}/{collection}-index?{params}")
    return [json.loads(line)["url"] for line in raw.splitlines() if line]


async def workday_map(client, slug):
    host, site = slug.split("/")
    # A tenant can have multiple recruiting sites in its sitemap directory.
    text = (await client.request("https://" + host + "/" + site + "/siteMap.xml")).decode("utf8")
    if "<!DOCTYPE" in text.upper():
        raise ValueError("Unsupported sitemap")
    root = ET.fromstring(text)
    result = [el.text for el in root.iter() if el.tag.split("}")[-1]=="loc" and el.text]
    robots = client.robots[host][1]
    return result + (robots.site_maps() or [])


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.current = [], None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.current = [dict(attrs).get("href") or "", ""]

    def handle_data(self, text):
        if self.current is not None:
            self.current[1] += " " + text

    def handle_endtag(self, tag):
        if tag == "a" and self.current:
            self.links.append(self.current)
            self.current = None


def itemprop(text, key):
    m = re.search(r'itemprop=["\x27]' + key + r'["\x27][^>]*?content=["\x27]([^"\x27]+)', text, re.I)
    return html.unescape(m[1]) if m else ""


def html_job(text, url, job_id, fallback=""):
    if re.search(r"posting (?:has expired|is closed)|no longer (?:available|accepting applications)|position has been filled", text, re.I):
        raise ValueError("Closed posting")
    for raw in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', text, re.I|re.S):
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        entries = obj if isinstance(obj, list) else obj.get("@graph", [obj]) if isinstance(obj, dict) else []
        for job in entries:
            if not isinstance(job, dict) or job.get("@type") != "JobPosting":
                continue
            locations = job.get("jobLocation") or job.get("applicantLocationRequirements") or []
            places = []
            for loc in locations if isinstance(locations, list) else [locations]:
                if not isinstance(loc, dict):
                    continue
                address = loc.get("address") or loc
                if not isinstance(address, dict):
                    continue
                country = address.get("addressCountry") or address.get("name") or ""
                if isinstance(country, dict):
                    country = country.get("name")
                places.append(", ".join(str(v) for v in [address.get("addressLocality"),
                               address.get("addressRegion"), country] if v))
            return dict(id=job_id, url=url, title=job.get("title") or fallback, location=" / ".join(places),
                        date=job.get("datePosted"), description=radar.clean(job.get("description")),
                        kind=str(job.get("employmentType") or ""))
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", text, flags=re.I|re.S)
    title = next((x for x in re.finditer(r"<h1\b[^>]*>(.*?)</h1>", text, re.S|re.I) if radar.clean(x[1])), None)
    loc = ", ".join(filter(None, [itemprop(text, k) for k in ("addressLocality","addressRegion","addressCountry")]))
    body = radar.clean(text)
    if not loc:
        m = re.search(r"Job Locations?\s+([^\n]{2,120})",body,re.I)
        loc = m[1] if m else ""
    if not title or not loc:
        raise ValueError("Missing public listing metadata")
    return dict(id=job_id,url=url,title=radar.clean(title[1]),location=loc,description=body,
                date=itemprop(text,"datePosted") or None,kind="")


def icims_links(text, host):
    parser = Links()
    parser.feed(text)
    result = {}
    for href, label in parser.links:
        url = urlsplit(urljoin("https://" + host, href))
        m = re.fullmatch(r"/jobs/(\d+)/(?:[^/]+/)?job/?",url.path)
        if m and url.hostname == host:
            title = re.sub(r"^Title\s+", "", " ".join(label.split()),flags=re.I)
            if title:
                result[m[1]] = dict(id=m[1], title=title, url="https://"+host+url.path,
                                    location="", date=None, kind="")
    if not result and not re.search("no (?:openings|jobs|results)|no matching",text,re.I):
        raise ValueError("Unrecognized iCIMS directory")
    return list(result.values())


def native(source, row, slug):
    if source == "lever":
        title, loc, url = row["text"], (row.get("categories") or {}).get("location"), row["hostedUrl"]
        date = row.get("createdAt")
    elif source == "ashby":
        title, loc, url = row["title"],row.get("location"),row["jobUrl"]
        date = row.get("publishedAt")
    else:
        title, loc, url = row["title"],(row.get("location") or {}).get("name"),row["absolute_url"]
        if url.startswith("http://") and str(row["id"]).isdigit():
            url = f"https://job-boards.greenhouse.io/{quote(slug, safe='')}/jobs/{row['id']}"
            row = dict(row,absolute_url=url)
        date = row.get("first_published")
    return dict(id=str(row["id"]), title=title, location=loc or "", url=url, date=date, raw=row)


async def listings(client, source, slug, offset=0):
    if source in radar.FEEDS:
        data = await client.json(radar.FEEDS[source].format(slug))
        rows = data if source == "lever" else data["jobs"]
        if not isinstance(rows, list):
            raise ValueError("Malformed directory")
        return [native(source, r, slug) for r in rows if r.get("isListed", True)], 0
    if source == "workday":
        host, site = slug.split("/")
        api = f"https://{host}/wday/cxs/{host.split('.')[0]}/{site}"
        payload = {"appliedFacets": {}, "limit":20, "offset":offset, "searchText":""}
        data = await client.json(api+"/jobs",payload)
        jobs = []
        for row in data["jobPostings"]:
            path = row["externalPath"]
            if not path.startswith("/job/"):
                continue
            jobs.append(dict(id=path.rsplit("_",1)[-1], title=row["title"],
                             location=row.get("locationsText",""), date=None, kind=row.get("timeType",""),
                             url="https://"+slug+path, detail=api+path))
        received=len(data["jobPostings"])
        more=(offset+received<int(data["total"])) if data.get("total") else received==20
        return jobs, offset+received if received and more else 0
    if source == "oracle":
        host,site = slug.split("/")
        base = f"https://{host}/hcmRestApi/resources/latest/"
        query = f"onlyData=true&finder=findReqs;siteNumber={site},limit=20,offset={offset},sortBy=POSTING_DATES_DESC&expand=requisitionList"
        data = (await client.json(base+"recruitingCEJobRequisitions?"+query))["items"][0]
        jobs = []
        for row in data["requisitionList"]:
            key = str(row["Id"])
            if not re.fullmatch(SLUG,key):
                continue
            jobs.append(dict(id=key,title=row["Title"],location=row.get("PrimaryLocation") or row.get("PrimaryLocationCountry") or "",
                             date=row.get("PostedDate"),end=row.get("PostingEndDate"),kind=row.get("JobSchedule") or "",
                             url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{key}",
                             detail=base+"recruitingCEJobRequisitionDetails?onlyData=true&finder=ById;Id="+key))
        received=len(data["requisitionList"])
        return jobs, offset+received if received and offset+received<int(data["TotalJobsCount"]) else 0
    if source == "icims":
        data = await client.request(f"https://{slug}/jobs/search?pr={offset}&in_iframe=1")
        text = data.decode("utf8","replace")
        return icims_links(text,slug), offset+1 if f"pr={offset+1}&" in text else 0
    raise ValueError("Unsupported provider")


async def details(client, source, row):
    if source == "workday":
        info = (await client.json(row["detail"]))["jobPostingInfo"]
        row.update(description=radar.clean(info.get("jobDescription")), date=info.get("startDate"),
                   location="; ".join(filter(None,[info.get("location") or row["location"]]+
                       [x for x in (info.get("additionalLocations") or []) if isinstance(x,str)])),
                   kind=info.get("timeType") or row["kind"],closed=info.get("canApply") is False,end=info.get("endDate"))
    elif source == "oracle":
        info = (await client.json(row["detail"]))["items"][0]
        row.update(end=info.get("PostingEndDate") or row.get("end"),description=radar.clean("\n".join(info.get(k) or "" for k in
                   ["ExternalDescriptionStr","ExternalQualificationsStr","ExternalResponsibilitiesStr"])))
    elif source in ("icims","smartrecruiters"):
        data = await client.request(row["url"]+("?in_iframe=1" if source=="icims" else ""))
        row.update(html_job(data.decode("utf8","replace"),row["url"],row["id"],row.get("title","")))
    if not row.get("description"):
        raise ValueError("No public job description")
    return row
