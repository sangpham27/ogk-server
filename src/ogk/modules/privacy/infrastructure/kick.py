"""``JobKick``: run ``privacy_deletions`` soon after a request (research R-89).

A kick starts one run in a background thread, and only while the scheduler is running (tests and
the CLI run jobs explicitly). The job lease makes a kick during a run harmless: it is skipped and
the next scheduled run picks the request up.
"""

from __future__ import annotations

import logging
import threading

from ogk.platform.jobs import JobRunner

log = logging.getLogger("ogk.privacy.kick")


class JobKick:
    def __init__(self, jobs: JobRunner, job_name: str) -> None:
        self._jobs = jobs
        self._name = job_name

    def __call__(self) -> None:
        if not self._jobs.running:
            return
        threading.Thread(target=self._run, name=f"kick-{self._name}", daemon=True).start()

    def run_now(self) -> bool:
        return self._jobs.run_once(self._name)

    def _run(self) -> None:
        try:
            self.run_now()
        except Exception:  # a failed kick must never reach the request; the schedule retries
            log.exception("job failed", extra={"job": self._name})
