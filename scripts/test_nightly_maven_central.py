import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nightly_maven_central import RATE_LIMIT_STEP, is_maven_central_rate_limit, previous_check, report


CENTRAL = "https://repo.maven.apache.org/maven2"
MIRROR = "https://maven-central.storage-download.googleapis.com/maven2"
MARKER = (
    "org/gradle/kotlin/kotlin-dsl/org.gradle.kotlin.kotlin-dsl.gradle.plugin/"
    "6.7.13/org.gradle.kotlin.kotlin-dsl.gradle.plugin-6.7.13.pom"
)
DIRECT_429 = f"""FAILURE: Build failed with an exception.

* What went wrong:
Could not determine the dependencies of task ':verifyPlugin'.
> Could not resolve all files for configuration ':intellijPluginVerifier'.
   > Could not GET '{CENTRAL}/org/jetbrains/intellij/plugins/verifier-cli/maven-metadata.xml'.
      > Received status code 429 from server: Too Many Requests

* Try:
"""
PLUGIN_429 = f"""Failed to get resource: GET. [HTTP 429: {CENTRAL}/{MARKER})]
FAILURE: Build failed with an exception.

* What went wrong:
Plugin [id: 'org.gradle.kotlin.kotlin-dsl', version: '6.7.13'] was not found in any of the following sources:

* Try:
"""
TEST_FAILURE = """FAILURE: Build failed with an exception.

* What went wrong:
Execution failed for task ':test'.
> There were failing tests.

* Try:
"""
COMPATIBILITY_FAILURE = TEST_FAILURE.replace(":test", ":verifyPlugin").replace(
    "There were failing tests.", "Plugin compatibility problems were found."
)
CHECK = "EAP Compatibility / Verify eap-integration-rubymine"
GRADLE_STEP = "Run Verification Task"


class ClassificationTest(unittest.TestCase):
    def test_dependency_rate_limit_formats(self):
        task_resolution_failure = DIRECT_429.replace(
            "Could not determine the dependencies of task", "Execution failed for task"
        )
        for log in (DIRECT_429, PLUGIN_429, task_resolution_failure):
            with self.subTest(log=log):
                self.assertTrue(is_maven_central_rate_limit(log))
                self.assertTrue(is_maven_central_rate_limit(log.replace(CENTRAL, MIRROR)))

    def test_other_failures_are_kept(self):
        for log in (
            TEST_FAILURE,
            COMPATIBILITY_FAILURE,
            PLUGIN_429.splitlines()[0] + "\n" + TEST_FAILURE,
            DIRECT_429 + COMPATIBILITY_FAILURE,
            DIRECT_429.replace(CENTRAL, "https://other.example/maven2"),
            DIRECT_429.replace(CENTRAL, MIRROR) + TEST_FAILURE,
            DIRECT_429.replace("status code 429", "status code 503"),
            PLUGIN_429.replace("6.7.13'] was not found", "6.7.14'] was not found"),
            PLUGIN_429.replace("HTTP 429", "HTTP 404"),
            PLUGIN_429.splitlines()[0],
        ):
            with self.subTest(log=log):
                self.assertFalse(is_maven_central_rate_limit(log))


def job(name=CHECK, gradle="success", rate_limit="skipped", conclusion="success"):
    return {
        "name": name,
        "html_url": f"https://github.com/actions/jobs/{name.split()[-1]}",
        "conclusion": conclusion,
        "steps": [
            {"name": GRADLE_STEP, "conclusion": gradle},
            {"name": RATE_LIMIT_STEP, "conclusion": rate_limit},
        ],
    }


class HistoryTest(unittest.TestCase):
    def previous(self, runs, jobs):
        def list_api(path, key, **filters):
            if key == "workflow_runs":
                self.assertEqual(path, "workflows/nightly-eap.yml/runs")
                self.assertEqual(filters, {"event": "schedule", "branch": "main"})
                return [{"status": "completed", **run} for run in runs]
            self.assertEqual(key, "jobs")
            return jobs[path]

        return previous_check(CHECK, GRADLE_STEP, 10, "main", list_api)

    def test_first_rate_limit(self):
        self.assertIsNone(self.previous([], {}))

    def test_repeat_for_same_check(self):
        last = job(rate_limit="success")
        self.assertEqual(
            self.previous([{"run_number": 9, "run_attempt": 1, "id": 9}],
                          {"runs/9/attempts/1/jobs": [last]}),
            (True, last["html_url"]),
        )

    def test_current_run_and_unexecuted_check_do_not_replace_history(self):
        last = job(rate_limit="failure")
        self.assertEqual(
            self.previous(
                [{"run_number": n, "run_attempt": 1, "id": n} for n in (10, 9, 8)],
                {
                    "runs/9/attempts/1/jobs": [job(gradle="cancelled"), job("Other check", rate_limit="success")],
                    "runs/8/attempts/1/jobs": [last],
                },
            ),
            (True, last["html_url"]),
        )

    def test_latest_executed_attempt_is_authoritative(self):
        last = job()
        runs = [{"run_number": 9, "run_attempt": 3, "id": 9}]
        jobs = {
            "runs/9/attempts/3/jobs": [job("Other check")],
            "runs/9/attempts/2/jobs": [last],
            "runs/9/attempts/1/jobs": [job(rate_limit="success")],
        }
        self.assertEqual(self.previous(runs, jobs), (False, last["html_url"]))

    def test_cancelled_report_does_not_clear_previous_rate_limit(self):
        last = job(rate_limit="success")
        cancelled = job(rate_limit="cancelled", conclusion="cancelled")
        self.assertEqual(
            self.previous(
                [{"run_number": n, "run_attempt": 1, "id": n} for n in (9, 8)],
                {"runs/9/attempts/1/jobs": [cancelled], "runs/8/attempts/1/jobs": [last]},
            ),
            (True, last["html_url"]),
        )

    def test_queued_rerun_does_not_hide_previous_success(self):
        last = job()
        self.assertEqual(
            self.previous(
                [{"run_number": 9, "run_attempt": 2, "id": 9, "status": "queued"}],
                {"runs/9/attempts/1/jobs": [last]},
            ),
            (False, last["html_url"]),
        )

    def test_reporting_distinguishes_deferred_and_failed(self):
        with tempfile.TemporaryDirectory() as temp:
            summary = Path(temp, "summary")
            env = {"GITHUB_STEP_SUMMARY": str(summary), "GITHUB_RUN_NUMBER": "10", "GITHUB_REF_NAME": "main"}
            with patch.dict(os.environ, env), patch("nightly_maven_central.previous_check") as previous:
                previous.return_value = None
                self.assertEqual(report(CHECK, GRADLE_STEP), 0)
                self.assertIn("deferred", summary.read_text())
                previous.return_value = (True, "https://github.com/actions/jobs/9")
                self.assertEqual(report(CHECK, GRADLE_STEP), 1)
                self.assertIn("[Previous failure](https://github.com/actions/jobs/9)", summary.read_text())
                previous.side_effect = OSError("history unavailable")
                with self.assertRaises(OSError):
                    report(CHECK, GRADLE_STEP)


class CheckRunnerTest(unittest.TestCase):
    def test_single_attempt_and_exit_status(self):
        runner = Path(__file__).with_name("run-ci-gradle-check.sh")
        for defer, result, log, exit_code, marker in (
            ("false", 17, DIRECT_429, 17, False),
            ("false", 17, DIRECT_429.replace(CENTRAL, MIRROR), 17, False),
            ("true", 17, DIRECT_429, 0, True),
            ("true", 17, DIRECT_429.replace(CENTRAL, MIRROR), 0, True),
            ("true", 17, TEST_FAILURE, 17, False),
            ("true", 17, COMPATIBILITY_FAILURE, 17, False),
            ("true", 0, PLUGIN_429, 0, False),
        ):
            with self.subTest(defer=defer, result=result, marker=marker), tempfile.TemporaryDirectory() as temp:
                output = Path(temp, "github-output")
                log_file = Path(temp, "logs", "check.log")
                env = dict(os.environ, GITHUB_OUTPUT=str(output), DEFER_MAVEN_CENTRAL_429=defer)
                run = subprocess.run(
                    ["bash", str(runner), str(log_file), "bash", "-c",
                     'printf "%s" "$1"; exit "$2"', "stub", log, str(result)],
                    env=env, capture_output=True, text=True, timeout=5,
                )
                self.assertEqual(run.returncode, exit_code, run.stderr)
                self.assertEqual(run.stdout, log)
                self.assertEqual(log_file.read_text(), log)
                self.assertEqual(output.exists(), marker)
                if marker:
                    self.assertEqual(output.read_text(), "maven_central_429=true\n")
