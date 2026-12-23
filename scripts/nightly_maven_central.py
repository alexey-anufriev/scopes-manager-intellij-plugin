#!/usr/bin/env python3
"""Classify Maven Central dependency rate limits and inspect scheduled check history."""

import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


RATE_LIMIT_STEP = "Report Maven Central 429"
MAVEN_CENTRAL = (
    r"https://(?:repo\.maven\.apache\.org|repo1\.maven\.org"
    r"|maven-central\.storage-download\.googleapis\.com)/maven2/"
)
FAILURE_SUMMARY = re.compile(
    r"^\* What went wrong:\n(.*?)(?=^\* (?:Try:|Exception is:|What went wrong:)|\Z)",
    re.MULTILINE | re.DOTALL,
)
DEPENDENCY_FAILURE = re.compile(r"Could not (?:resolve|determine the dependencies of task)")
RATE_LIMIT_CAUSE = re.compile(
    rf"^\s*> Could not (?:GET|HEAD) '{MAVEN_CENTRAL}[^'\n]+'\.\n"
    r"[ \t]*> Received status code 429\b",
    re.MULTILINE,
)
MISSING_PLUGIN = re.compile(r"Plugin \[id: '([^']+)', version: '([^']+)'\] was not found")
RATE_LIMIT_DIAGNOSTIC = re.compile(
    rf"^Failed to get resource: (?:GET|HEAD)\. \[HTTP 429: {MAVEN_CENTRAL}([^\]\n]+)",
    re.MULTILINE,
)


def is_maven_central_rate_limit(log):
    summaries = list(FAILURE_SUMMARY.finditer(log))
    for match in summaries:
        summary = match[1]
        # A failed task only qualifies if Gradle identifies dependency resolution as its cause.
        if summary.startswith("Execution failed for task ") and not re.search(
            r"^> Could not resolve all (?:artifacts|dependencies|files) for configuration ",
            summary, re.MULTILINE,
        ):
            return False
        if DEPENDENCY_FAILURE.search(summary) and RATE_LIMIT_CAUSE.search(summary):
            continue
        # Gradle --info logs a failed marker request before the plugin lookup summary.
        plugin = MISSING_PLUGIN.match(summary)
        if not plugin:
            return False
        plugin_id, version = plugin.groups()
        module = f"{plugin_id}.gradle.plugin"
        marker = f"{plugin_id.replace('.', '/')}/{module}/{version}/{module}-{version}.pom"
        if not any(path.rstrip(")") == marker for path in RATE_LIMIT_DIAGNOSTIC.findall(log[:match.start()])):
            return False
    return bool(summaries)


def list_results(path, key, **filters):
    api_root = f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}"
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
    }
    page = 1
    while True:
        query = urlencode(dict(filters, per_page=100, page=page))
        with urlopen(Request(f"{api_root}/actions/{path}?{query}", headers=headers), timeout=15) as response:
            results = json.load(response)[key]
        yield from results
        if len(results) < 100:
            return
        page += 1


def previous_check(check_name, gradle_step, run_number, branch, list_api=list_results):
    runs = list_api(
        "workflows/nightly-eap.yml/runs", "workflow_runs",
        event="schedule", branch=branch,
    )
    for run in runs:
        if run["run_number"] >= run_number:
            continue
        # A queued rerun does not replace results from completed attempts.
        completed_attempt = run["run_attempt"] - (run["status"] != "completed")
        # A rerun of failed jobs may omit checks that ran in an earlier attempt.
        for attempt in range(completed_attempt, 0, -1):
            for job in list_api(f"runs/{run['id']}/attempts/{attempt}/jobs", "jobs"):
                if job["name"] != check_name:
                    continue
                steps = {step["name"]: step["conclusion"] for step in (job["steps"] or [])}
                if steps.get(RATE_LIMIT_STEP) in ("success", "failure"):
                    return True, job["html_url"]
                if (
                    job["conclusion"] in ("success", "failure")
                    and steps.get(gradle_step) in ("success", "failure")
                ):
                    return False, job["html_url"]
    return None


def report(check_name, gradle_step):
    previous = previous_check(
        check_name, gradle_step,
        int(os.environ["GITHUB_RUN_NUMBER"]), os.environ["GITHUB_REF_NAME"],
    )
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
        if previous and previous[0]:
            message = f"{check_name} hit Maven Central HTTP 429 on consecutive scheduled checks."
            summary.write(f"**{message}** [Previous failure]({previous[1]}).\n")
            print(f"::error::{message} Previous failure: {previous[1]}")
            return 1
        message = f"{check_name} hit Maven Central HTTP 429 and is deferred to the next scheduled run."
        summary.write(f"**{message}**\n")
        print(f"::warning::{message}")
        return 0


if __name__ == "__main__":
    if sys.argv[1] == "classify":
        log = Path(sys.argv[2]).read_text(encoding="utf-8", errors="replace")
        sys.exit(0 if is_maven_central_rate_limit(log) else 1)
    if sys.argv[1] == "report":
        sys.exit(report(*sys.argv[2:]))
    sys.exit("Expected classify or report")
