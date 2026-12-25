# JobRadar USA

JobRadar checks US database, analytics, Linux and business systems roles on 110 public employer boards. It uses Greenhouse, Lever and Ashby. The search runs independently of the Flutter Android app.

## See results

In **Actions → JobRadar USA Search**, select a run and download **JobRadar-Results**. Open `jobradar.html` for the job list with direct employer links. The archive also contains `jobradar_results.json` for programmatic use and `jobradar_coverage.json` with individual board status, vacancy counts and failures. Artifacts expire after seven days. On a public repository, logs, job results and history fingerprints should be treated as public.

The workflow targets minutes 13 and 43 of every hour in UTC. GitHub can delay or skip [scheduled events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule). Use **Run workflow** on `main` to check immediately or **Disable workflow** to pause. The Android APK workflow runs only on manual request.

## Matching rules

- A US location, relevant title, a matching responsibility and at least two skill matches are required. At least one skill must be technical. The scanner excludes titles that indicate seniority, internships or part-time work and looks for explicit citizenship, clearance and sponsorship restrictions.
- Experience screening targets 0–3 years. It examines stated minimums, ranges and preferred sections. A posting with no identifiable minimum may still be selected and is labeled accordingly.
- The first priority is postings from the last 72 hours. Other postings up to 14 days old can trigger an alert if the scanner found an experience requirement within range. Older and undated matches stay in the report. Dates use Greenhouse first publication, Ashby publication and Lever creation time when supplied.
- One scan can send up to 20 new matches, grouped into messages of up to four. If there are no new matches, the bot stays silent. Additional matches can be selected by a later scan while eligible.
- Pay is extracted from employer data or a range in the description. For postings with multiple ranges, check the location and compensation type on the employer site. All matching is heuristic. Review the opening for qualifications, salary, work authorization and sponsorship.
- `boards.json` maps provider slugs to display names. Where listed, `uscis_name` identifies an employer-name match in the [USCIS FY2023 CSV](https://www.uscis.gov/sites/default/files/document/data/h1b_datahubexport-2023.csv). Counts sum initial and continuing approvals for that exact name across rows in the published file. These are historical signals only. The employing entity may differ. A missing value means unverified. Check [USCIS](https://www.uscis.gov/h-1b-data-hub) for current records.

## Preview or test locally

Python 3.9+ and Git are sufficient. There are no package dependencies.

```sh
python3 -m unittest -v
python3 jobradar.py
```

The preview contacts public job feeds and writes the three reports. It uses the original migration list only. It never contacts Telegram or changes the remote history. The tests use fixtures and a disposable local Git remote.

## Delivery and recovery

The workflow uses the existing Actions secrets `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Keep them in repository secrets. The search job needs `contents: write` to create and update the separate `jobradar-history` branch. Its only file is `history.json`, which contains SHA-256 fingerprints of provider job IDs and Greenhouse internal IDs. `previous_alerts.json` seeds the three deliveries from the original manual search. Preserve both the seed and history branch.

The workflow serializes scans. Before each Telegram message it pushes a pending reservation. A confirmed response moves those fingerprints to sent. A definite rejection releases them for retry. An ambiguous result such as a timeout leaves the fingerprints pending to prevent accidental duplicates. To resolve one, pause the workflow, compare the corresponding `keys` in the run report with Telegram, and edit `history.json` on the history branch. Move confirmed keys from pending to sent, or remove undelivered keys from pending for retry. Resume the workflow afterwards. Never put bot tokens, chat IDs or personal data in that file.
