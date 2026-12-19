"""Checks on .github/workflows/deploy.yml (specs T17 and ruling Q16; ruling Q6; ruling Q2 via the cache).
Plain text checks: the pipeline uses the standard library only, so no YAML parser.
"""
import pathlib
import re
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))

WORKFLOW = pathlib.Path(__file__).parents[2] / ".github" / "workflows" / "deploy.yml"


def steps(text):
    """The build job's steps, each as its own block of text, in order."""
    build = text.split("\n  build:")[1].split("\n  deploy:")[0]
    return [b for b in re.split(r"\n(?=      - )", build) if b.startswith("      - ")]


def step(text, name):
    return next(s for s in steps(text) if name in s)


class Workflow(unittest.TestCase):
    TEXT = WORKFLOW.read_text()

    def test_c31_schedule_is_every_3_hours(self):
        crons = re.findall(r'cron:\s*"([^"]+)"', self.TEXT)
        self.assertEqual(len(crons), 1)
        self.assertEqual(crons[0].split()[1], "*/3")

    def test_t17_actions_are_pinned_to_a_commit_sha(self):
        uses = re.findall(r"uses:\s*([^\s#]+)", self.TEXT)
        self.assertTrue(uses)
        unpinned = [u for u in uses if not u.startswith("./") and not re.search(r"@[0-9a-f]{40}$", u)]
        self.assertEqual(unpinned, [], "actions not pinned to a 40-character commit SHA")

    def test_t17_write_permissions_are_scoped_to_the_deploy_job(self):
        top = self.TEXT.split("\njobs:")[0]
        build = self.TEXT.split("\n  build:")[1].split("\n  deploy:")[0]
        deploy = self.TEXT.split("\n  deploy:")[1]
        for scope, text in (("workflow level", top), ("build job", build)):
            for perm in ("pages: write", "id-token: write", "contents: write"):
                self.assertNotIn(perm, text, f"{perm} granted at {scope}")
        self.assertIn("pages: write", deploy)
        self.assertIn("id-token: write", deploy)

    def test_checkout_does_not_keep_the_token(self):
        self.assertIn("persist-credentials: false", step(self.TEXT, "actions/checkout@"))

    def test_q6_the_forecast_step_cannot_fail_the_deploy(self):
        s = step(self.TEXT, "Build forecast")
        self.assertIn("continue-on-error: true", s)
        minutes = int(re.search(r"timeout-minutes:\s*(\d+)", s).group(1))
        job = int(re.search(r"timeout-minutes:\s*(\d+)", self.TEXT.split("\n  build:")[1]).group(1))
        self.assertLessEqual(minutes, job // 2, "the step's backstop must leave the rest of the job its time")

    def test_q2_forecast_cache_is_saved_even_if_a_later_step_fails(self):
        """actions/cache saves only when the whole job succeeds; a failed job then makes the next run refetch the
        day's history (U1, SA-12, O1). The cache must be restored before, and saved right after, the forecast step."""
        names = [s.split("\n")[0] + (re.search(r"uses: (\S+)", s) or [""])[0] for s in steps(self.TEXT)]
        restore = next(i for i, n in enumerate(names) if "actions/cache/restore@" in n)
        forecast = next(i for i, n in enumerate(names) if "Build forecast" in n)
        save = next(i for i, n in enumerate(names) if "actions/cache/save@" in n)
        self.assertEqual((restore, save), (forecast - 1, forecast + 1))
        self.assertRegex(steps(self.TEXT)[save], r"if: always\(\)")
        self.assertNotRegex(self.TEXT, r"uses: actions/cache@", "the all-in-one cache action saves only on success")
        keys = re.findall(r"key: (forecast-\S+)", self.TEXT)
        self.assertEqual(len(set(keys)), 1, "restore and save use the same key")

    def test_sre2_2_forecast_step_stops_itself_before_the_step_timeout(self):
        """The runner's step timeout signals only the step's shell, so python would be orphaned and leave no
        forecast.json. The script's own hard limit fires first, then `timeout` stops (and kills) it, all before the
        step timeout, so no orphan can write into the cache while it is saved."""
        import build_forecast as bf
        s = step(self.TEXT, "Build forecast")
        step_s = int(re.search(r"timeout-minutes:\s*(\d+)", s).group(1)) * 60
        m = re.search(r"run: timeout --kill-after=(\d+)s (\d+)m python pipeline/build_forecast\.py\s*$", s)
        self.assertIsNotNone(m, "the forecast step runs under `timeout --kill-after=<s>s <m>m`")
        kill_after, stop_at = int(m.group(1)), int(m.group(2)) * 60
        self.assertLess(bf.HARD_SECONDS, stop_at)
        self.assertLess(stop_at + kill_after, step_s)
        self.assertLess(bf.STEP_SECONDS + 2 * 60, bf.HARD_SECONDS, "room for the engine after the last request")

    def test_sre2_2_a_forecast_is_ensured_before_the_site_is_built(self):
        all_steps = steps(self.TEXT)
        names = [s.split("\n")[0] for s in all_steps]
        forecast = next(i for i, n in enumerate(names) if "Build forecast" in n)
        site = next(i for i, n in enumerate(names) if "Build site" in n)
        ensure = [i for i, s in enumerate(all_steps) if "build_forecast.py --ensure" in s]
        self.assertEqual(len(ensure), 1)
        self.assertTrue(forecast < ensure[0] < site)
        self.assertRegex(all_steps[ensure[0]], r"if: always\(\)")

    def test_m8_the_size_budgets_run_on_the_built_site(self):
        """P2, P3 and P8 measure web/dist, so `npm test` (before the build) skips them. They must run again after
        "Build site" and before the site is uploaded, with REQUIRE_BUILD=1 so a missing build fails, not skips."""
        all_steps = steps(self.TEXT)
        names = [s.split("\n")[0] for s in all_steps]
        site = next(i for i, n in enumerate(names) if "Build site" in n)
        upload = next(i for i, s in enumerate(all_steps) if "actions/upload-pages-artifact@" in s)
        gate = [i for i, s in enumerate(all_steps) if "src/budgets.gates.node.test.ts" in s]
        self.assertEqual(len(gate), 1, "one step runs the size budgets")
        self.assertTrue(site < gate[0] < upload)
        g = all_steps[gate[0]]
        self.assertRegex(g, r'REQUIRE_BUILD: "1"')
        self.assertRegex(g, r"working-directory: web")
        self.assertRegex(g, r"run: npx vitest run src/budgets\.gates\.node\.test\.ts\s*$")
        self.assertNotRegex(g, r"continue-on-error|if: ")
        test = (WORKFLOW.parents[2] / "web/src/budgets.gates.node.test.ts").read_text()
        self.assertIn('process.env.REQUIRE_BUILD === "1"', test)


if __name__ == "__main__":
    unittest.main()
