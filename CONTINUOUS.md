# Continuous discovery

The existing GitHub Actions workflow and the separate continuous worker have independent schedules. Keep the worker in preview mode until its server passes the checks below. Only one should send Telegram alerts at a time.

## Run and inspect

Use Python 3.9 or later on Linux or macOS. No API subscription or third-party Python packages are required.

```sh
python3 -B -m unittest -v
python3 -B continuous.py --once --state-dir .jobradar
python3 -B continuous.py --state-dir .jobradar
```

The default is a preview. The worker uses a single-process lock, wakes every 60 seconds, and starts a batch only if the previous one finished. The default batch size is 32 due sources. The scheduler can defer a busy batch, and a given employer is not polled every minute. Each host is serialized, with at most six simultaneous HTTP requests overall. Workday tenants share an additional pacing limit. A 429 or 503 pauses that host and respects Retry-After. A failed source backs off separately. Large batches are bounded by a 15-minute watchdog. One-time checks may have no due boards immediately after a previous run.

## Discovery and coverage

- The original board catalog provides startup coverage. The public [SimplifyJobs directory](https://github.com/SimplifyJobs/New-Grad-Positions) refreshes daily. It supplies links to ATS boards. Only the original employer or public ATS response supplies a vacancy.
- The [USCIS FY2023 CSV](https://www.uscis.gov/tools/reports-studies/h-1b-employer-data-hub-files) refreshes monthly. Employer-name matches use punctuation and case normalization. They can recover boards from expired directory entries. Historical approvals do not imply that an employer offers sponsorship for a particular vacancy. The alert reports current posting language separately.
- A small rotating query against the [Common Crawl CDX index](https://index.commoncrawl.org/) runs daily. The optional `--cdx file.jsonl` imports cached CDX records containing a URL. It never follows arbitrary domains. Public Workday sitemap checks rotate every 30 minutes and add sibling recruiting sites from the sitemap directory.
- Greenhouse, Ashby and Lever return full public feeds. Workday, Oracle Recruiting and iCIMS alternate current and deeper pages. SmartRecruiters uses public job pages linked in the discovery data. Access errors, rate limits, incomplete pages and unrecognized HTML can limit coverage. No restricted API, login or CAPTCHA bypass is used.
- A candidate board is an address to check. The number of employers returning jobs is a separate metric. Multiple boards can belong to one employer. This is a partial US search, with all 50 states, DC and US remote roles eligible.
- Matching uses the existing skills and role filters. Explicit education substitutions are flagged as conditional. Unclear criteria require review. The initial backlog prioritizes the last 72 hours, plus matches up to 14 days with an identifiable experience requirement. Older roles stay in SQLite. Undated jobs discovered after an initial board scan can alert. Each eligible new match is sent individually, with no daily notification cap.

## State and failure handling

The chosen state directory contains `jobs.sqlite3`, `latest.json` and `last-scan.json`. Listings retain source URL, source date, date basis, first and last observation, and match information. Only timestamps with a known time zone and publication meaning are used for latency. Lever creation dates, Workday start dates, day-only dates and missing dates are excluded. Initial import age measures the existing backlog. It cannot establish steady-state speed. HTTP totals include discovery and robots requests, including missing robots files. Source outcomes and detail failures are separate.

A Telegram request is reserved in SQLite before sending. Confirmed sends survive restarts. Rejections are retried with a cooldown. An uncertain response stays pending for manual verification to prevent duplicates. Inspect pending jobs and compare the destination chat before resolving a receipt. Back up the SQLite database using SQLite's backup API. Do not copy only the main file while WAL is active. The worker keeps jobs and receipts indefinitely and prunes scan logs after 30 days.

## Oracle deployment and handoff

The installer only runs on an existing Ubuntu systemd host. It never creates cloud resources. Before provisioning, verify the home region, free compute capacity and remaining storage, networking and other [Always Free allowances](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm). Stop on any paid resource, upgrade prompt or uncertain estimate. No inbound application port is needed.

1. Test the checkout as an ordinary user. Export the latest public receipt file from the `jobradar-history` branch. Run `sudo sh install-jobradar.sh /path/to/history.json` from the verified checkout on the host. A new installation with no environment file starts in preview. The unit uses a dynamic user, a private writable state directory, and automatic restart. Installation preserves existing settings on subsequent runs.
2. Inspect `sudo journalctl -u jobradar` and `sudo cat /var/lib/jobradar/last-scan.json`. Verify two ticks, successful board results, SQLite integrity, and a service restart. Run `sudo python3 -B /opt/jobradar/continuous.py --state-dir /var/lib/jobradar --health` to check heartbeat, last successful scan and pending deliveries.
3. Only after verification, pause GitHub Actions and wait for any existing search run to finish. Re-export the latest history to /opt/jobradar/history.json. Store TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID and JOBRADAR_MODE=--deliver in /etc/jobradar/telegram.env with root ownership and mode 0600. Use secure provisioning or a private editor. Keep credentials out of Git, command arguments, chat, logs and instance metadata.
4. Restart the service. Confirm the first real delivery and verify a second scan suppresses repeats. If rollback is needed, stop the sender and reconcile SQLite receipts with the GitHub history branch before resuming the old workflow. The two histories do not sync automatically.
