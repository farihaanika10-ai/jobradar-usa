"""Store just vacancy fingerprints on a separate, append-only Git branch."""
import json
from pathlib import Path
import re
import subprocess

REF = "refs/heads/jobradar-history"
SEED = Path(__file__).with_name("previous_alerts.json")


def git(*args, data=None):
    return subprocess.run(["git", *args], text=True, input=data, check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60).stdout.strip()


class History:
    def __init__(self, remote=False):
        self.remote = remote
        self.parent = None
        self.sent = set(json.loads(SEED.read_text()))
        self.pending = set()
        if not remote:
            return
        # A failed read must abort delivery, never act like an empty history.
        if git("ls-remote", "--heads", "origin", REF):
            git("fetch", "--no-tags", "--depth=1", "origin", REF)
            self.parent = git("rev-parse", "FETCH_HEAD")
            state = json.loads(git("show", self.parent + ":history.json"))
            for key in ("sent", "pending"):
                values = state[key]
                if not isinstance(values, list) or not all(
                        re.fullmatch("[0-9a-f]{64}", v) for v in values):
                    raise ValueError("Invalid job history")
            self.sent.update(state["sent"])
            self.pending.update(state["pending"])
        else:
            self.save("Initialize prior JobRadar alerts")

    def save(self, message):
        if not self.remote:
            return
        body = json.dumps({"sent": sorted(self.sent), "pending": sorted(self.pending)},
                          indent=2) + "\n"
        blob = git("hash-object", "-w", "--stdin", data=body)
        tree = git("mktree", data=f"100644 blob {blob}\thistory.json\n")
        parents = ["-p", self.parent] if self.parent else []
        commit = git("-c", "user.name=github-actions[bot]",
                     "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                     "commit-tree", tree, *parents, "-m", message)
        # No force push. An overlapping writer must fail before sending.
        git("push", "origin", f"{commit}:{REF}")
        self.parent = commit

    def known(self, job):
        return not (self.sent | self.pending).isdisjoint(job["keys"])

    def deliver(self, jobs, send):
        """Reserve before the API call. Quarantine uncertain network outcomes."""
        keys = {k for job in jobs for k in job["keys"]}
        if not keys.isdisjoint(self.sent | self.pending):
            raise ValueError("Attempted duplicate alert")
        self.pending.update(keys)
        self.save("Reserve JobRadar alerts")
        accepted = send(jobs)
        self.pending.difference_update(keys)
        if not accepted:
            self.save("Release rejected Telegram delivery for retry")
            raise RuntimeError("Telegram rejected delivery. Check bot and chat settings.")
        self.sent.update(keys)
        self.save("Record accepted Telegram alerts")
