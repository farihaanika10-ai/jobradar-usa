# JobRadar USA

The [GitHub Actions search](https://github.com/farihaanika10-ai/jobradar-usa/actions/workflows/jobradar.yml) checks US database, analytics, Linux and business systems jobs. It runs on a standard Linux runner in this public repository, independently of a personal computer or cloud account. The Android workflow remains manual.

## Schedule and results

The scheduler requests one batch every five minutes, starting three minutes after each hour. GitHub can [delay or skip scheduled runs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule). Scheduled runs resume unfinished searches and revisit completed employer boards. The original directory has no special priority. Source cooldowns, access rules and provider limits take priority. A five-minute schedule does not mean every board is visited every five minutes.

Use **Run workflow** on main for an extra batch or **Disable workflow** to pause. The search stops if the repository becomes private. The workflow uses no paid runners, Actions caches or artifact uploads. Each run has a summary with source counts, failures and matches. The [latest report files](https://github.com/farihaanika10-ai/jobradar-usa/tree/jobradar-state) are stored on a dedicated data branch. Download jobradar.html or jobradar_results.json for the latest batch. The cumulative current_openings.jsonl file contains all still-active matches from completed and partial scans. The jobradar_coverage.json file contains individual board outcomes and both batch and cumulative counts. A previously observed job may close between checks.

The employer directory refreshes daily. Public directories, exact historical employer-name matches, Common Crawl and Workday sitemaps can add new boards. The collectors support Greenhouse, Lever, Ashby, Workday, Oracle Recruiting, iCIMS and public SmartRecruiters listings. Feed availability varies. The catalog size counts candidates. The run summary counts boards that returned valid responses. See [collector details](CONTINUOUS.md) for platform limitations and an optional standalone Linux deployment. Do not run both senders at once.

## Discovery and matching

The scheduled worker starts with current inventory, including older listings. Directory URLs and past openings are discovery leads only. The worker checks employer feeds or posting pages and scans description text, qualifications and responsibilities. All states, Washington DC and US remote openings are eligible. A generic remote label alone cannot establish US eligibility.

Additional seeds come from [Dougal Paw’s ATS Job Boards](https://github.com/dougal-paw/ats-job-boards), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), [SimplifyJobs](https://github.com/SimplifyJobs/New-Grad-Positions) and individual employer career sites. The worker filters for supported public hosts, extracts employer names and board identifiers, combines duplicates and changes the ordering. Name-based sector hints balance education, healthcare, database services, insurance, security, regional businesses, IT services and the general pool. These hints do not verify employer size or industry. Company prominence and past sponsorship add no ranking points.

Each provider can make progress independently. A run uses a time budget, saves page positions and resumes in subsequent runs. There is no fixed page, result, age or Telegram quota in the profiled search. Access refusals, request cooldowns and transport failures remain visible. Only a complete listing pass retires missing records. A static HTML posting or an active feed entry cannot guarantee that an employer will continue accepting applications.

The scheduled job requires the private Actions secret `JOBRADAR_PROFILE`. Supply only an anonymous skills inventory. The required fields are professional_months, analysis_intern_months, hands_on_months, hands_on, skills, exposure, masters and bachelors. See the synthetic test fixture in test_fit.py and the skill vocabulary in fit.py. Keep resumes, contact details, application history and tokens out of this public repository. Results and decision codes are public and may indicate which skills appear to match.

- **Strong match** passes identified mandatory technical and experience checks with no unresolved screening condition. Newly identified strong matches can alert regardless of posting age.
- **Potential match** has transferable work with open questions about requirements, tenure, specialization or eligibility. Review these separately.
- **Stretch opportunity** has relevant duties with a meaningful gap. Potential and stretch listings are included in the reports.
- The parser separates preferred requirements, uses the lower end of experience ranges, distinguishes professional from hands-on time and checks explicit degree substitutions. Ambiguous substitutions require review. Confirm the job description before applying. The rules can miss exceptions, specialized requirements and unusual phrasing.
- An explicit work authorization, citizenship or clearance restriction can exclude an opening. Eligibility questions and export alternatives require review. Unknown sponsorship is allowed. Current employer statements and historical evidence are shown separately.
- `boards.json` maps provider slugs to display names. Where listed, `uscis_name` identifies an employer-name match in the [USCIS FY2023 CSV](https://www.uscis.gov/sites/default/files/document/data/h1b_datahubexport-2023.csv). Counts sum initial and continuing approvals for that exact name across rows in the published file. These are historical signals only. The employing entity may differ. A missing value means unverified. Check [USCIS](https://www.uscis.gov/h-1b-data-hub) for current records.

## Preview or test locally

Python 3.9+ and Git are sufficient. There are no package dependencies.

```sh
python3 -m unittest -v
python3 -B continuous.py --once
```

Set JOBRADAR_PROFILE in the environment before previewing the scheduled rules. Without it, the local command uses the historical baseline for comparison. The local preview writes SQLite and JSON under .jobradar, with no Telegram or remote writes. Tests use fixtures and disposable local Git remotes.

## Delivery and recovery

Each runner restores SQLite from verified data files on the jobradar-state branch. It saves board queues, cooldowns, public posting metadata, first observation times, and pending matches. Version 2 job shards append an audit array with the furthest stage reached, reason, category, current eligibility, flags and active status. Older rows have a null array until rechecked. Rejections remain available after retirement. For full-feed providers the archived last-seen field is normalized to first-seen to reduce churn. Paged providers preserve timestamps for resumption. The latest check is recorded per board. Source dates without precise publication times are excluded from latency calculations. Treat the data branch, reports, logs and delivery fingerprints as public. Do not add personal files or credentials.

The workflow uses the existing Actions secrets `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Keep them in repository secrets. The search job needs `contents: write` to create and update the separate `jobradar-history` branch. Its only file is `history.json`, which contains SHA-256 fingerprints of provider job IDs and Greenhouse internal IDs. `previous_alerts.json` seeds the three deliveries from the original manual search. Preserve both the seed and history branch.

The workflow serializes scans. Before each Telegram message it pushes a pending reservation. A confirmed response moves those fingerprints to sent. A definite rejection releases them for retry. An ambiguous result such as a timeout leaves the fingerprints pending to prevent accidental duplicates. To resolve one, pause the workflow, compare the corresponding `keys` in the run report with Telegram, and edit `history.json` on the history branch. Move confirmed keys from pending to sent, or remove undelivered keys from pending for retry. Resume the workflow afterwards. Never put bot tokens, chat IDs or personal data in that file.
