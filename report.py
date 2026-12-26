"""Generate a self-contained, printable job digest with direct employer links."""
from html import escape
from pathlib import Path

LABELS = {"sql": "SQL", "mysql": "MySQL", "mariadb": "MariaDB", "postgresql": "PostgreSQL",
          "etl": "ETL", "power bi": "Power BI", "rbac": "RBAC"}


def skills(job):
    return ", ".join(LABELS.get(s, s.capitalize()) for s in job["skills"][:7])


def card(job):
    e = escape
    exp = "Minimum experience unclear" if job["years"] is None else f'{job["years"]}+ years indicated'
    if job["preferred"] is not None:
        exp += f' · {job["preferred"]} years preferred'
    date = job["date"] or "Date unavailable"
    if job["source"] == "lever" and job["date"]:
        date = "Created " + date
    history = "No verified history in this sample"
    if job.get("approvals"):
        history = f'{e(job["uscis_name"])} · {job["approvals"]} H-1B approvals in FY2023 data'
    checks = " · ".join(job.get("gaps",[])+job.get("review",[]))
    detail = ("<p>"+e(checks)+"</p>") if checks else ""
    return f"""<article>
      <div class="meta"><b>{e(job['name'])}</b><time>{e(date)}</time></div>
      <h3><a href="{e(job['url'])}" target="_blank" rel="noopener noreferrer">{e(job['title'])} ↗</a></h3>
      <div class="location">{e(job['location'])}</div>
      <p>{e(exp)}<br>{e(job['pay'] or "Pay unavailable")}</p>
      <p class="skills">{e(skills(job))}</p><small>{history}<br>Current sponsorship · {e(job.get("sponsorship","Unknown"))}</small>{detail}</article>"""


def write_report(jobs, boards, now):
    count = sum(b["ok"] for b in boards)
    total = sum(b["vacancies"] for b in boards)
    groups = [("new", "New matches"), ("sent", "Sent to Telegram"),
              ("pending_review", "Delivery needs review"), ("seen", "Previously alerted"),
              ("report_only", "Other matches")]
    sections = []
    classified=any(j.get("category") for j in jobs)
    if classified:
        import fit
        groups=[(k,k) for k in fit.LEVELS]
    for code, label in groups:
        rows = [card(j) for j in jobs if j.get("category" if classified else "status") == code]
        if rows:
            sections.append(f'<section><h2>{label} <span>{len(rows)}</span></h2>'
                            f'<div class="grid">{"".join(rows)}</div></section>')
    errors = ", ".join(escape(r["board"]) for r in boards if not r["ok"])
    status = f"<p>Failed checks · {errors}</p>" if errors else ""
    content = "".join(sections) or "<p>No matching roles found in this scan.</p>"
    Path("jobradar.html").write_text("""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>JobRadar USA | Search results</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f7f6;color:#142d33;font:16px/1.48 system-ui,sans-serif}
main{max-width:1080px;margin:auto;padding:38px 24px}header{border-bottom:1px solid #bcccca;padding-bottom:18px}
header div,.meta{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
header b{letter-spacing:.12em;color:#076b5b}time,small,footer{color:#53656a;font-size:14px}
h1{font-size:clamp(28px,5vw,46px);line-height:1.1;margin:25px 0 12px;letter-spacing:-.035em}
h2{font-size:21px;margin:28px 0 12px}span{font-size:15px;color:#086952;margin-left:7px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:14px}
article{background:white;border:1px solid #d7e2df;padding:20px;border-radius:12px;break-inside:avoid;display:flex;flex-direction:column}
section:first-of-type article{border-top:3px solid #15836e}article h3{line-height:1.3;margin:12px 0 5px}
a{color:#075e52;text-underline-offset:3px}a:hover{color:#124fd0}p{font-size:15px;margin:12px 0}
.location{color:#456066}.skills{font-size:14px;font-weight:600;margin-top:auto}
small{border-top:1px solid #e2e9e7;padding-top:10px}footer{padding-top:30px}
@media print{main{padding:0}.grid{display:block}article{margin-bottom:10px}body{background:#fff}}
</style></head>""" + f"""
<body><main><header><div><b>JOBRADAR USA</b><time>{now:%d %b %Y · %H:%M UTC}</time></div>
<h1>Database, analytics and systems roles</h1>
<strong>{count} of {len(boards)} boards checked · {total:,} openings screened · {len(jobs)} matches</strong>
<p>Open a title to review the employer’s requirements. Past H-1B approvals do not establish sponsorship for a particular opening.</p>
{status}</header>{content}
<footer>Open roles of any age are included. Review the current requirements at the linked employer.
Salary ranges may depend on location. H-1B counts are historical employer-name matches from the
<a href="https://www.uscis.gov/tools/reports-studies/h-1b-employer-data-hub-files">USCIS FY2023 file</a>.</footer>
</main></body></html>""", encoding="utf-8")
