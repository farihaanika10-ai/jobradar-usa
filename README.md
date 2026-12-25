# JobRadar USA

The [GitHub Actions search](https://github.com/farihaanika10-ai/jobradar-usa/actions/workflows/jobradar.yml) checks US database, analytics, Linux and business systems jobs. It runs on a standard Linux runner in this public repository, independently of a personal computer or cloud account. The Android workflow remains manual.

## Schedule and results

The scheduler requests one batch every five minutes, starting three minutes after each hour. GitHub can [delay or skip scheduled runs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule). Each batch checks the original boards when due and rotates additional employer sites. Source cooldowns, access rules and provider limits take priority. A five-minute schedule does not mean every board is visited every five minutes.

Use **Run workflow** on main for an extra batch or **Disable workflow** to pause. The search stops if the repository becomes private. The workflow uses no paid runners, Actions caches or artifact uploads. Each run has a summary with source counts, failures and matches. The [latest report files](https://github.com/farihaanika10-ai/jobradar-usa/tree/jobradar-state) are stored on a dedicated data branch. Download jobradar.html for a readable report, or inspect jobradar_results.json and jobradar_coverage.json.

The employer directory refreshes daily. Public directories, exact historical employer-name matches, Common Crawl and Workday sitemaps can add new boards. The collectors support Greenhouse, Lever, Ashby, Workday, Oracle Recruiting, iCIMS and public SmartRecruiters listings. Feed availability varies. The catalog size counts candidates. The run summary counts boards that returned valid responses. See [collector details](CONTINUOUS.md) for platform limitations and an optional standalone Linux deployment. Do not run both senders at once.

## Matching rules

- A US location, relevant title, a matching responsibility and at least two skill matches are required. At least one skill must be technical. The scanner excludes titles that indicate seniority, internships or part-time work and looks for explicit citizenship, clearance and sponsorship restrictions.
- Experience screening targets 0–3 years. It examines stated minimums, ranges and preferred sections. A posting with no identifiable minimum may still be selected and is labeled accordingly.
- The first priority is postings from the last 72 hours. Other postings up to 14 days old can trigger an alert if the scanner found an experience requirement within range. Older listings stay in the report. Undated matches can alert after an initial board scan. Dates use Greenhouse first publication, Ashby publication and Lever creation time when supplied.
- Each eligible new match gets its own Telegram message. There is no daily cap. When there are no new matches the bot stays silent. An ambiguous delivery is held for review.
- Pay is extracted from employer data or a range in the description. For postings with multiple ranges, check the location and compensation type on the employer site. All matching is heuristic. Review the opening for qualifications, salary, work authorization and sponsorship.
- `boards.json` maps provider slugs to display names. Where listed, `uscis_name` identifies an employer-name match in the [USCIS FY2023 CSV](https://www.uscis.gov/sites/default/files/document/data/h1b_datahubexport-2023.csv). Counts sum initial and continuing approvals for that exact name across rows in the published file. These are historical signals only. The employing entity may differ. A missing value means unverified. Check [USCIS](https://www.uscis.gov/h-1b-data-hub) for current records.

## Preview or test locally

Python 3.9+ and Git are sufficient. There are no package dependencies.

```sh
python3 -m unittest -v
python3 -B continuous.py --once
```

The local preview writes SQLite and JSON under .jobradar, with no Telegram or remote writes. Tests use fixtures and disposable local Git remotes.

## Delivery and recovery

Each runner restores SQLite from verified data files on the jobradar-state branch. It saves board queues, cooldowns, public posting metadata, first observation times, and pending matches. The archived last-seen field is normalized to first-seen to avoid changing every historical row each run. The latest check is recorded per board. Source dates without precise publication times are excluded from latency calculations. Treat the data branch, reports, logs and delivery fingerprints as public. Do not add personal files or credentials.

The workflow uses the existing Actions secrets `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Keep them in repository secrets. The search job needs `contents: write` to create and update the separate `jobradar-history` branch. Its only file is `history.json`, which contains SHA-256 fingerprints of provider job IDs and Greenhouse internal IDs. `previous_alerts.json` seeds the three deliveries from the original manual search. Preserve both the seed and history branch.

The workflow serializes scans. Before each Telegram message it pushes a pending reservation. A confirmed response moves those fingerprints to sent. A definite rejection releases them for retry. An ambiguous result such as a timeout leaves the fingerprints pending to prevent accidental duplicates. To resolve one, pause the workflow, compare the corresponding `keys` in the run report with Telegram, and edit `history.json` on the history branch. Move confirmed keys from pending to sent, or remove undelivered keys from pending for retry. Resume the workflow afterwards. Never put bot tokens, chat IDs or personal data in that file.
