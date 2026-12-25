"""JobRadar USA. Running without --deliver produces a local preview only."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
import hashlib
import html
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from history import History
from report import skills as skill_labels, write_report

BOARDS = json.loads(Path(__file__).with_name("boards.json").read_text())
FEEDS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}?includeCompensation=true",
}
ROLE = re.compile(
    r"\b(?:database(?:s)?|dba|mysql|mariadb|postgres(?:ql)?|sql (?:developer|analyst|engineer)|"
    r"data (?:analyst|engineer|quality|validation|warehouse|integration|operations analyst)|"
    r"analyst,? (?:business systems|data|reporting|business intelligence)|"
    r"business systems analyst|business intelligence|bi (?:developer|analyst|engineer)|"
    r"reporting analyst|analytics engineer|etl (?:developer|engineer)|"
    r"(?:linux|systems?) (?:administrator|admin))\b", re.I)
EXCLUDE = re.compile(
    r"\b(?:senior|sr|staff|principal|director|lead|manager|head|vp|architect|intern(?:ship)?|"
    r"scientist|iii|iv|contract(?:or)?|temporary|part[ -]?time|sales|account executive|recruiter)\b", re.I)
US = re.compile(
    r"\b(?:united states|us|usa|u\.s\.?|new york|san francisco|seattle|austin|boston|"
    r"chicago|denver|los angeles|washington dc|bay area|nyc|atlanta|dallas|"
    r"raleigh|san diego|philadelphia|phoenix|palo alto|mountain view|menlo park)\b|"
    r",\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|"
    r"MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|"
    r"VT|VA|WA|WV|WI|WY|DC)\b", re.I)
BLOCKED = re.compile(
    r"\b(?:u\.?s\.? (?:citizenship (?:is )?required|citizens? only|persons? only)|"
    # Export eligibility clauses can put a numbered list between the condition and nationality.
    r"(?:must\s+be|shall\s+be|requires?)\s+(?:(?:an?|either|one of the following)\s*:?\s+)?"
    r"(?:\(?[a-ivx0-9]{1,4}[.)]\s*)?(?:an?\s+)?u\.?s\.?\s+(?:citizens?(?:hip)?|nationals?|persons?)|"
    r"must (?:be|hold) (?:an? )?(?:u\.?s\.? citizen|green card|active .{0,12}clearance)|"
    r"(?:active |obtain (?:a )?|hold (?:a )?)(?:security|secret|top secret) clearance|"
    r"(?:security|secret|top secret) clearance (?:is )?required|ts/sci|green card holders only|"
    r"no (?:employment |immigration |visa |work authorization )?sponsorship|"
    r"without (?:the need for |requiring |current or future |visa |employer |any ){0,3}sponsorship|"
    r"(?:unable to|cannot|can't|will not|do not|does not|won't|not able to|not eligible for|"
    r"not available for|not (?:currently )?providing) [^.\n]{0,65}sponsor(?:ship|ing)?|"
    r"sponsorship (?:for [^.\n]{1,50} )?(?:is |will be )?(?:unavailable|not (?:available|provided|offered)))\b",
    re.I)
CLEARANCE_TITLE = re.compile(
    r"\b(?:(?:active|current|security|secret|top[- ]secret|dod|ts|ts/sci)[ -]+"
    r"(?:(?:dod|security|secret|top[- ]secret|ts|ts/sci)[ -]+){0,2}clearance|"
    r"clearance[ -]+(?:is[ -]+)?required|ts/sci)\b", re.I)
SKILLS = ("mysql", "mariadb", "postgresql", "sql", "linux", "python", "power bi",
          "etl", "database migration", "data validation", "backup", "recovery", "indexing",
          "performance tuning", "rbac", "data quality", "reporting")
TECH = set(SKILLS[:8])
DUTIES = re.compile(
    r"\b(?:build|develop|maintain|implement|manage|support|design|optimize|query|analyze|"
    r"automate|troubleshoot|monitor|create|write|ensure|administer|perform|validate)\w*\b"
    r"[^.\n]{0,115}\b(?:data(?:bases?)?|sql|pipelines?|reports?|dashboards?|linux|"
    r"postgres(?:ql)?|mysql|backups?|etl|queries|warehouses?)\b", re.I)
YEARS = re.compile(
    r"\b(\d{1,2}|zero|one|two|three|four|five|six|seven|eight|nine|ten)"
    r"(?:\s*\(\d+\))?\s*(?:\+|(?:[-–—]|to)\s*\d+\+?|or more)?\s*(?:years?|yrs?)\b", re.I)
SOFT = re.compile(r"\b(?:preferred|preferably|ideally|nice[- ]to[- ]have|bonus|a plus|desirable|optional)\b", re.I)
HARD = re.compile(r"\b(?:minimum|required|basic qualifications|must[- ]have|requirements|what you(?:'|’)ll need)\b", re.I)
PAY = re.compile(
    r"\$\s*\d[\d,]*(?:\.\d+)?[kK]?\s*(?:-|–|—|to)\s*\$?\s*\d[\d,]*(?:\.\d+)?[kK]?"
    r"(?:\s*(?:per |/\s*)(?:year|annum|hour|hr|yr))?", re.I)


def clean(raw):
    text = html.unescape(raw or "")
    text = re.sub(r"<(?:br\b|/?(?:p|li|div|h[1-6]|ul)\b)[^>]*>", "\n", text, flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())


def experience(description):
    required, preferred = [], []
    optional = False
    words = "zero one two three four five six seven eight nine ten".split()
    for line in description.lower().splitlines():
        if len(line) < 85 and not YEARS.search(line):
            if SOFT.search(line):
                optional = True
            elif HARD.search(line) or "responsibilities" in line:
                optional = False
        for sentence in re.split(r"(?<=[.!?])\s+|[;•]", line):
            alternatives = []
            for m in YEARS.finditer(sentence):
                before, after = sentence[:m.start()], sentence[m.end():]
                if re.search(r"(?:past|last|over the|founded|every|within|for)\s+$", before) and "experience" not in sentence:
                    continue
                if re.match(r"\s*(?:ago|old|of age|anniversary|of service|of operation|in business)", after):
                    continue
                if not re.search(r"experien|background|working|building|proficien|\bin\b|\bwith\b|"
                                 r"required|preferred|minimum|expertise|skills|using|develop|manag|administ|\+", sentence):
                    continue
                n = int(m[1]) if m[1].isdigit() else words.index(m[1])
                if n >= 18 and "experience" not in sentence:
                    continue
                soft_before = SOFT.search(before[-45:])
                soft_after = SOFT.search(re.split(r"[,;(]", after[:55])[0])
                if soft_before or soft_after or (optional and not HARD.search(sentence)):
                    preferred.append(n)
                else:
                    alternatives.append(n)
            if alternatives:
                if re.search(r"\bor\b", sentence) and re.search(r"degree|bachelor|master|ph\.?d", sentence):
                    required.append(min(alternatives))
                else:
                    required.extend(alternatives)
    return max(required, default=None), max(preferred, default=None)


def timestamp(value):
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, timezone.utc)
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return date.astimezone(timezone.utc)
    except (AttributeError, ValueError, TypeError, OverflowError, OSError):
        return None


def normalize(source, slug, row):
    title = row.get("text" if source == "lever" else "title") or ""
    if not ROLE.search(title) or EXCLUDE.search(title) or not row.get("isListed", True):
        return
    pay = None
    if source == "greenhouse":
        url = row["absolute_url"]
        loc = row["location"]["name"]
        when = row.get("first_published")
        desc = clean(row.get("content"))
        kind = ""
        country = ""
    elif source == "lever":
        cats = row.get("categories") or {}
        loc = cats.get("location") or ""
        country = row.get("country") or ""
        kind = cats.get("commitment") or ""
        url = row["hostedUrl"]
        when = row.get("createdAt")
        sections = [row.get("descriptionPlain") or row.get("description") or ""]
        for section in row.get("lists") or []:
            sections.extend([section.get("text") or "", section.get("content") or ""])
        sections.append(row.get("additionalPlain") or row.get("additional") or "")
        desc = clean("\n".join(sections))
        salary = row.get("salaryRange") or {}
        if salary.get("min") and salary.get("max"):
            pay = (f"{salary.get('currency', '')} {salary['min']:,}–{salary['max']:,} "
                   f"{salary.get('interval', '')}").strip()
    else:
        url = row["jobUrl"]
        kind = row.get("employmentType") or ""
        when = row.get("publishedAt")
        desc = clean(row.get("descriptionPlain") or row.get("descriptionHtml"))
        pay = (row.get("compensation") or {}).get("scrapeableCompensationSalarySummary")
        for place in [row] + (row.get("secondaryLocations") or []):
            loc = place.get("location") or ""
            addr = (place.get("address") or {}).get("postalAddress") or {}
            country = addr.get("addressCountry") or ""
            if US.search(country or loc):
                break
    if not US.search(country or loc) or EXCLUDE.search(kind):
        return
    if urlsplit(url).scheme != "https" or not urlsplit(url).hostname or re.search(r"\s", url):
        return
    if not pay:
        salary = PAY.search(desc)
        pay = salary[0] if salary else None
        if pay and PAY.search(desc, salary.end()):
            pay += " (one of multiple ranges)"
    ids = [str(row["id"])]
    if source == "greenhouse" and row.get("internal_job_id"):
        ids.append("internal-" + str(row["internal_job_id"]))
    keys = [hashlib.sha256(f"{source}:{slug}:{i}".encode()).hexdigest() for i in ids]
    return dict(source=source, slug=slug, title=title, location=loc or country, url=url,
                description=desc, date=when, pay=pay, keys=keys)


def screen(job, now):
    desc = job.pop("description")
    if BLOCKED.search(desc) or BLOCKED.search(job["title"]) or CLEARANCE_TITLE.search(job["title"]):
        return
    skills = [s for s in SKILLS if re.search(r"\b" + re.escape(s) + r"\b", desc, re.I)]
    if len(skills) < 2 or TECH.isdisjoint(skills):
        return
    duties = sum(bool(DUTIES.search(line)) for line in desc.splitlines())
    if not duties:
        return
    years, preferred = experience(desc)
    if years is not None and years > 3:
        return
    date = timestamp(job["date"])
    hours = (now - date).total_seconds() / 3600 if date else None
    if hours is not None and hours < -1:
        return
    job["date"] = date.date().isoformat() if date else None
    job["fresh"] = hours is not None and hours <= 72
    job["recent"] = hours is not None and hours <= 14 * 24
    job["years"] = years
    job["preferred"] = preferred
    job["skills"] = skills
    job["score"] = len(skills) + min(3, duties) + (2 if years is not None else 0)
    job.update(BOARDS[job["source"]][job["slug"]])
    return job


def download(source, slug):
    request = urllib.request.Request(FEEDS[source].format(slug), headers={
        "User-Agent": "JobRadarUSA/2.0", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(request, timeout=25) as response:
        raw = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    obj = json.loads(raw)
    rows = obj if source == "lever" else obj["jobs"]
    if not isinstance(rows, list):
        raise ValueError("Unexpected feed")
    return rows


def collect(task):
    source, slug, now = task
    report = dict(source=source, board=slug, ok=False, vacancies=0, invalid=0, matches=0)
    matches = []
    for attempt in range(2):
        try:
            rows = download(source, slug)
            break
        except (OSError, ValueError, KeyError, TypeError, EOFError) as exc:
            code = getattr(exc, "code", None)
            if attempt or (code and code < 500 and code != 429):
                report["error"] = f"HTTP {code}" if code else type(exc).__name__
                return report, matches
            time.sleep(2)
    report.update(ok=True, vacancies=len(rows))
    for row in rows:
        try:
            job = normalize(source, slug, row)
            if job and screen(job, now):
                matches.append(job)
        except (AttributeError, TypeError, KeyError, ValueError):
            report["invalid"] += 1
    if rows and report["invalid"] == len(rows):
        report.update(ok=False, error="Invalid records")
    report["matches"] = len(matches)
    return report, matches


def rank(matches):
    seen = set()
    def priority(j):
        return (j["fresh"], j["years"] is not None, j["score"], j["date"] or "")
    for job in sorted(matches, key=priority, reverse=True):
        if seen.isdisjoint(job["keys"]):
            seen.update(job["keys"])
            yield job


def alert_text(job):
    def safe(value, limit=140):
        return html.escape(" ".join(str(value).split())[:limit])
    link = html.escape(job["url"], quote=True)
    label = "Created" if job["source"] == "lever" else "Posted"
    date = f"{label} {job['date']}" if job["date"] else "Date unlisted"
    if job["fresh"]:
        date += " · within 72h"
    years = job["years"]
    exp = f"{years}+ yrs indicated" if years is not None else "Minimum unclear"
    if job["preferred"] is not None:
        exp += f" · {job['preferred']} yrs preferred"
    lines = [f'<b>{safe(job["name"], 55)}</b> · <a href="{link}">{safe(job["title"])}</a>',
             safe(job["location"], 90) + " · " + date, exp]
    if job["pay"]:
        lines.append("Pay listed · " + safe(job["pay"], 110))
    lines.append("Skills · " + safe(skill_labels(job)))
    if job.get("approvals"):
        lines.append("H-1B history · " + str(job["approvals"]) + " approvals in FY2023 data")
    else:
        lines.append("H-1B history · unverified")
    return "\n".join(lines)


def message(jobs):
    return ("<b>JobRadar USA · New matches</b>\n"
            "Check qualifications and sponsorship with each employer.\n\n" +
            "\n\n".join(map(alert_text, jobs)))


def batches(jobs):
    batch = []
    for job in jobs:
        if len(message([job]).encode("utf-16-le")) > 7800:
            raise ValueError("Posting link too long for Telegram")
        if len(batch) == 4 or len(message(batch + [job]).encode("utf-16-le")) > 7800:
            yield batch
            batch = []
        batch.append(job)
    if batch:
        yield batch


def telegram(jobs):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    body = {"chat_id": os.environ["TELEGRAM_CHAT_ID"].strip(), "text": message(jobs),
            "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
    request = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            return json.load(response).get("ok") is True
    except urllib.error.HTTPError as exc:
        if 400 <= exc.code < 500:
            return False
    except (OSError, ValueError, AttributeError):
        pass
    raise RuntimeError("Uncertain Telegram delivery. Review pending IDs before retrying.") from None


def run(deliver=False):
    if deliver and not all(os.environ.get(k, "").strip()
                           for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")):
        raise RuntimeError("Telegram configuration missing")
    history = History(remote=deliver)
    now = datetime.now(timezone.utc)
    tasks = [(s, slug, now) for s, boards in BOARDS.items() for slug in boards]
    reports, matches = [], []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for report, found in pool.map(collect, tasks):
            reports.append(report)
            matches.extend(found)
    unique = list(rank(matches))
    for job in unique:
        if history.known(job):
            job["status"] = "pending_review" if history.pending.intersection(job["keys"]) else "seen"
        elif job["fresh"] or (job["recent"] and job["years"] is not None):
            job["status"] = "new"
        else:
            job["status"] = "report_only"
    queue = [j for j in unique if j["status"] == "new"][:20]
    failures = [r for r in reports if not r["ok"]]
    total = sum(r["vacancies"] for r in reports)
    try:
        if not total:
            raise RuntimeError("No vacancies retrieved from any board")
        if deliver:
            for index, batch in enumerate(batches(queue)):
                if index:
                    time.sleep(1.2)
                history.deliver(batch, telegram)
                for job in batch:
                    job["status"] = "sent"
        elif queue:
            print(message(queue[:1]))
    finally:
        summary = [f"## JobRadar USA · {now:%Y-%m-%d %H:%M} UTC",
                   f"Boards checked successfully: {len(tasks)-len(failures)}/{len(tasks)}",
                   f"Vacancies screened: {total:,}",
                   f"Unique matches including older listings: {len(unique)}",
                   f"Previously seen: {sum(j['status']=='seen' for j in unique)}",
                   f"Selected for Telegram: {len(queue)}",
                   f"New alerts delivered: {sum(j['status']=='sent' for j in unique)}"]
        if failures:
            summary.append("Failed boards: " + ", ".join(
                f"{r['board']} ({r['error']})" for r in failures))
        if history.pending:
            summary.append("Review pending delivery fingerprints on jobradar-history.")
        print("\n".join(summary))
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
                f.write("\n\n".join(summary) + "\n")
        for job in queue:
            if history.pending.intersection(job["keys"]):
                job["status"] = "pending_review"
        write_report(unique, reports, now)
        for name, data in [("results", unique), ("coverage", reports)]:
            Path(f"jobradar_{name}.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deliver", action="store_true", help="Update remote history and send Telegram alerts")
    run(parser.parse_args().deliver)
