"""Employer seeds only. Never treat a directory entry or an old URL as an open job."""
import csv
import hashlib
import io
import re
from pathlib import Path
import json
from discovery import board_from_url

DIRECTORY = "https://raw.githubusercontent.com/dougal-paw/ats-job-boards/main/boards.csv"
SECTORS = {
    "database services": r"postgres|percona|mysql|mariadb|database|dbaservices|planet.?scale|cockroach.?labs|timescale|tiger.?data|yugabyte|supabase|clickhouse|redis|mongo.?db|aiven|couchbase|village.?sql|dbt.?labs|data.?stax|pythian|crunchy.?data|singlestore|dbaas|pingcap|scylla",
    "education": r"university|college|higher ed|polytechnic|school district|education|learning|academ(y|ic)|edtech",
    "insurance": r"insurance|insurtech|insure|underwrit|reinsurance|mutual|assurance|benefit|claims|actuari",
    "healthcare": r"health|hospital(?!ity)|medical|clinic|therapy|pharma|care services|hospice|oncolog|wellness|dental|medicine|patient|behavioral|medic|diagnostic|pediatric|nursing",
    "security": r"cyber|security|infosec|crowdstrike|sentinelone|darktrace|threat|proofpoint|socure|drata|1password|okta|vanta|tenable|netskope|cloudflare|snyk|zscaler|rapid7|zero trust",
    "IT services": r"it services|technology services|technologies|consulting|solutions|informatics|managed services|systems inc|tech services|software services|tech support|digital services|\bmsp\b",
    "regional": r"credit.?union|community|regional|bank|county|cooperative|electric|utilities|postal|transport|manufactur|logistic|distribution|supply|construction|federal credit|municipal|public transit|local government|city of ",
}
def sector(name):
    return next((k for k,v in SECTORS.items() if re.search(v,name,re.I)), "general")

def extra_boards(data):
    """Dougal Paw, ats-job-boards (CC BY 4.0). Resolve only verified provider hosts."""
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"))):
        pair=board_from_url(row.get("board_url",""))
        if pair and pair[0] in ("greenhouse","ashby","lever") and row["ats"]==pair[0]:
            yield (*pair,(row.get("company_name") or pair[1]).strip() or pair[1])

def additional_seeds():
    path=Path(__file__).with_name("public_boards.json")
    if path.exists():
        for name,url in json.loads(path.read_text()):
            pair=board_from_url(url)
            if pair:
                yield (*pair,name)
def sequence(source,slug,name):
    # Hash inside each sector, then interleave all sectors. No company-size bonus.
    return sector(name+" "+slug),hashlib.sha256((source+":"+slug.lower()).encode()).hexdigest()

def interleave(rows):
    from collections import defaultdict, deque
    buckets=defaultdict(list)
    for row in rows:
        key,order=sequence(*row[:3])
        buckets[key].append((order,row))
    queues=[deque(x[1] for x in sorted(buckets[k])) for k in [*SECTORS,"general"]]
    while any(queues):
        for queue in queues:
            if queue:
                yield queue.popleft()
