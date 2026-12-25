import os
import re
import json
import html
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT = os.environ.get("TELEGRAM_CHAT_ID", "")

BOARDS = {
    "greenhouse": [
        "stripe", "airbnb", "datadog", "mongodb",
        "cloudflare", "discord", "figma",
        "reddit", "doordash", "robinhood",
        "elastic", "twilio", "gitlab",
        "coinbase", "affirm", "brex",
        "asana", "dropbox", "hubspot",
        "pinterest", "okta", "hashicorp",
        "digitalocean", "canonical",
        "cockroachlabs", "grafanalabs",
        "confluent", "fivetran", "dbtlabs",
        "databricks", "snowflake",
        "instacart", "wayfair", "chewy",
        "samsara", "plaid", "duolingo"
    ],
    "lever": [
        "palantir", "spotify", "atlassian",
        "wealthfront", "yelp", "udemy",
        "stackadapt", "sophos"
    ],
    "ashby": [
        "ramp", "notion", "openai",
        "perplexity", "linear", "deel",
        "replit", "mercury", "supabase"
    ]
}

SKILLS = [
    "mysql", "mariadb", "postgresql", "sql",
    "linux", "python", "power bi", "etl",
    "database migration", "data validation",
    "backup", "recovery", "indexing",
    "performance tuning", "rbac",
    "data quality", "reporting"
]

ROLES = re.compile(
    r"database|sql developer|data analyst|"
    r"data engineer|business systems analyst|"
    r"business intelligence|reporting analyst|"
    r"data quality|etl developer|"
    r"systems administrator|linux administrator",
    re.I
)

BLOCKED = re.compile(
    r"u\.?s\.? citizenship required|"
    r"must be a u\.?s\.? citizen|"
    r"must be a us citizen|"
    r"security clearance required|"
    r"active secret clearance|"
    r"top secret clearance|"
    r"green card holders only|"
    r"no visa sponsorship|"
    r"without sponsorship|"
    r"unable to sponsor|"
    r"cannot sponsor|"
    r"will not sponsor",
    re.I
)

def get_json(url, payload=None):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode()
        if payload is not None else None,
        headers={
            "User-Agent": "JobRadarUSA/1.0",
            "Content-Type": "application/json"
        }
    )
    with urllib.request.urlopen(
        req, timeout=30
    ) as response:
        return json.load(response)

def clean(text):
    text = html.unescape(text or "")
    return re.sub(
        r"\s+", " ",
        re.sub(r"<[^>]+>", " ", text)
    ).strip()

def collect(source, company):
    try:
        if source == "greenhouse":
            url = (
                "https://boards-api.greenhouse.io"
                f"/v1/boards/{company}/jobs?content=true"
            )
            records = get_json(url)["jobs"]
            jobs = [{
                "title": j["title"],
                "location": j["location"]["name"],
                "description": clean(j.get("content")),
                "url": j["absolute_url"],
                "date": j.get("first_published", "Unknown"),
                "type": ""
            } for j in records]

        elif source == "lever":
            url = (
                "https://api.lever.co/v0/postings/"
                f"{company}?mode=json"
            )
            records = get_json(url)
            jobs = [{
                "title": j["text"],
                "location": j.get("categories", {}).get(
                    "location", ""
                ),
                "description": clean(
                    j.get("descriptionPlain", "") + " " +
                    " ".join(
                        clean(x.get("content"))
                        for x in j.get("lists", [])
                    )
                ),
                "url": j["hostedUrl"],
                "date": "Unknown",
                "type": j.get("categories", {}).get(
                    "commitment", ""
                )
            } for j in records]

        else:
            url = (
                "https://api.ashbyhq.com/posting-api/"
                f"job-board/{company}"
                "?includeCompensation=true"
            )
            records = get_json(url)["jobs"]
            jobs = [{
                "title": j["title"],
                "location": j.get("location", ""),
                "description": clean(
                    j.get("descriptionPlain", "")
                ),
                "url": j["jobUrl"],
                "date": j.get("publishedAt", "Unknown"),
                "type": j.get("employmentType", "")
            } for j in records if j.get("isListed", True)]

        for job in jobs:
            job["company"] = company
            job["source"] = source

        print(company, "OK:", len(jobs))
        return jobs

    except Exception as e:
        print(company, "FAILED:", type(e).__name__)
        return []

def match(job):
    title = job["title"].lower()
    desc = job["description"].lower()
    loc = job["location"].lower()

    if not ROLES.search(title):
        return None

    if re.search(
        r"\b(senior|sr\.?|staff|principal|"
        r"director|lead|manager|intern)\b", title
    ):
        return None

    if BLOCKED.search(desc):
        return None

    if re.search(
        r"\b(part.time|internship|temporary)\b",
        job["type"].lower()
    ):
        return None

    us_location = re.search(
        r"united states|usa|u\.s\.|"
        r"\bremote\s*[-,]?\s*us\b|"
        r"\bnew york\b|\bsan francisco\b|"
        r"\bseattle\b|\baustin\b|\bboston\b|"
        r"\bchicago\b|\bdenver\b|"
        r",\s*(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|"
        r"HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|"
        r"MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|"
        r"ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|"
        r"VT|VA|WA|WV|WI|WY|DC)\b",
        job["location"], re.I
    )

    if not us_location:
        return None

    years = re.findall(
        r"\b(\d+)\s*(?:\+|[-–]\s*\d+)?"
        r"\s*years?\b", desc
    )

    if any(int(y) > 3 for y in years):
        return None

    skills = [
        s for s in SKILLS
        if re.search(
            r"\b" + re.escape(s) + r"\b", desc
        )
    ]

    if len(skills) < 2:
        return None

    job["skills"] = skills
    job["experience"] = (
        ", ".join(sorted(set(years))) + " years mentioned"
        if years else "Not identified"
    )
    job["score"] = len(skills)
    return job

def send(message):
    if not TOKEN or not CHAT:
        raise RuntimeError("Telegram secrets missing")

    result = get_json(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        {
            "chat_id": CHAT,
            "text": message[:4000],
            "disable_web_page_preview": True
        }
    )
    if not result.get("ok"):
        raise RuntimeError("Telegram rejected message")

def main():
    tasks = [
        (source, company)
        for source, companies in BOARDS.items()
        for company in companies
    ]

    jobs = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(
            lambda task: collect(*task), tasks
        ):
            jobs.extend(result)

    matches = [
        result for job in jobs
        if (result := match(job)) is not None
    ]

    matches.sort(
        key=lambda j: j["score"], reverse=True
    )

    unique = {j["url"]: j for j in matches}
    matches = list(unique.values())

    print("Boards attempted:", len(tasks))
    print("Vacancies retrieved:", len(jobs))
    print("Preliminary matches:", len(matches))

    with open("jobradar_results.json", "w") as f:
        json.dump(matches, f, indent=2)

    if not matches:
        return

    send(
        "JOBRADAR USA — Search results\n\n"
        f"Employer boards attempted: {len(tasks)}\n"
        f"Vacancies screened: {len(jobs)}\n"
        f"Preliminary matches: {len(matches)}\n\n"
        "Sponsorship and full eligibility require review."
    )

    for job in matches[:20]:
        send(
            f"NEW JOB LEAD\n\n"
            f"{job['title']}\n"
            f"Company: {job['company']}\n"
            f"Location: {job['location']}\n"
            f"Posted: {job['date']}\n"
            f"Experience: {job['experience']}\n"
            f"Skills: {', '.join(job['skills'])}\n"
            "H-1B: Unverified\n\n"
            f"{job['url']}"
        )
        time.sleep(1)

if __name__ == "__main__":
    main()
