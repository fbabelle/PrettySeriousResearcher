#!/usr/bin/env python3
"""Tests for research-tracking/scripts/track.py — transcript-directory discovery
(portable across OSes), the cost-model split between the coding-agent
subscription (fixed, not gated) and metered experiment LLM spend, and the
owned-hardware device-hour budget (runs/compute.jsonl vs budget.device_hours:
duration precedence, malformed-row tolerance, per-device occupancy, the report
line, cost.md, --json, the scaffold template, and a Python 3.9 run).

Run: python tests/test_track.py        (stdlib unittest; no third-party deps)
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRACK_PY = os.path.join(REPO, ".claude", "skills", "research-tracking", "scripts", "track.py")
sys.path.insert(0, REPO)

import install_skills  # noqa: E402


def _load_track():
    spec = importlib.util.spec_from_file_location("track", TRACK_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


track = _load_track()

RATE = {"llm": {"claude-opus-4-8": {"in": 5.0, "out": 25.0,
                                    "cache_write_5m": 6.25, "cache_write_1h": 10.0,
                                    "cache_read": 0.5}}}


def _sess(start_iso):
    # minimal session shape used by months_active (needs only "start" epoch)
    return {"start": track.parse_ts(start_iso)}


class EncodeCwd(unittest.TestCase):
    """The encoding must be host-independent: a Windows path encodes the same way
    whether these tests run on Windows or POSIX."""

    def test_posix_path(self):
        self.assertEqual(track.encode_cwd("/home/x/papers/alpha"), "-home-x-papers-alpha")

    def test_windows_path_lowercases_drive_and_drops_colon(self):
        self.assertEqual(track.encode_cwd(r"C:\Papers\Alpha"), "c--Papers-Alpha")

    def test_result_is_always_a_bare_directory_name(self):
        for path in ("/home/x/proj", r"C:\Projects\proj", r"D:/mixed/sep\proj"):
            enc = track.encode_cwd(path)
            self.assertFalse(os.path.isabs(enc), path)
            self.assertNotIn("/", enc)
            self.assertNotIn("\\", enc)


class FindTranscriptDir(unittest.TestCase):
    def test_override_must_exist(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(track.find_transcript_dir(d, d), d)
            self.assertIsNone(track.find_transcript_dir(d, os.path.join(d, "nope")))

    def test_finds_encoded_dir_under_config_root(self):
        with tempfile.TemporaryDirectory() as d:
            proj = os.path.join(d, "proj")
            os.makedirs(proj)
            cfg = os.path.join(d, "cfg")
            tdir = os.path.join(cfg, "projects", track.encode_cwd(os.path.abspath(proj)))
            os.makedirs(tdir)
            open(os.path.join(tdir, "session.jsonl"), "w").close()
            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": cfg}):
                self.assertEqual(track.find_transcript_dir(proj, None), tdir)

    def test_never_resolves_to_the_project_root(self):
        """Regression: on Windows the encoded name stayed an absolute path, so
        os.path.join(config, 'projects', enc) discarded the prefix and returned
        the repo itself. Its docs/tracking/effort.jsonl satisfied the *.jsonl
        guard, and track.py reported 0 hours / 0 tokens as if measured instead
        of printing the /cost fallback."""
        with tempfile.TemporaryDirectory() as d:
            proj = os.path.join(d, "proj")
            os.makedirs(os.path.join(proj, "docs", "tracking"))
            open(os.path.join(proj, "docs", "tracking", "effort.jsonl"), "w").close()
            cfg = os.path.join(d, "cfg")
            os.makedirs(cfg)
            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": cfg}):
                self.assertIsNone(track.find_transcript_dir(proj, None))


class MonthsActive(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(track.months_active([], None), 0.0)

    def test_distinct_calendar_months(self):
        s = [_sess("2026-06-10T00:00:00Z"), _sess("2026-06-28T00:00:00Z"),
             _sess("2026-07-02T00:00:00Z")]
        self.assertEqual(track.months_active(s, None), 2.0)  # Jun + Jul

    def test_override_wins(self):
        s = [_sess("2026-06-10T00:00:00Z")]
        self.assertEqual(track.months_active(s, 3), 3.0)


class CodingExpense(unittest.TestCase):
    def test_unconfigured(self):
        usd, configured = track.coding_expense({"agents": [{"name": None, "usd_per_month": None}]}, 5)
        self.assertEqual(usd, 0.0)
        self.assertFalse(configured)

    def test_single_agent(self):
        usd, configured = track.coding_expense(
            {"agents": [{"name": "Claude Code", "usd_per_month": 200, "share_pct": 100}]}, 2)
        self.assertEqual(usd, 400.0)
        self.assertTrue(configured)

    def test_share_and_multi(self):
        cfg = {"agents": [{"usd_per_month": 200, "share_pct": 100},
                          {"usd_per_month": 20, "share_pct": 50}]}
        usd, configured = track.coding_expense(cfg, 1)  # 200 + 10 = 210
        self.assertEqual(usd, 210.0)
        self.assertTrue(configured)


class ExperimentCost(unittest.TestCase):
    def test_usd_override_trusted(self):
        rows = [{"model": "x", "tok": {"in": 0, "out": 0, "cw5": 0, "cw1": 0, "cr": 0}, "usd": 1.23}]
        usd, toks, warns = track.experiment_cost(rows, RATE)
        self.assertEqual(usd, 1.23)
        self.assertEqual(warns, [])

    def test_priced_from_rate_card(self):
        # 1M in @5 + 1M out @25 = $30
        rows = [{"model": "claude-opus-4-8",
                 "tok": {"in": 1_000_000, "out": 1_000_000, "cw5": 0, "cw1": 0, "cr": 0},
                 "usd": None}]
        usd, toks, warns = track.experiment_cost(rows, RATE)
        self.assertAlmostEqual(usd, 30.0, places=4)
        self.assertEqual(toks, 2_000_000)

    def test_unknown_model_warns_zero(self):
        rows = [{"model": "mystery", "tok": {"in": 1000, "out": 0, "cw5": 0, "cw1": 0, "cr": 0}, "usd": None}]
        usd, toks, warns = track.experiment_cost(rows, RATE)
        self.assertEqual(usd, 0.0)
        self.assertTrue(any("unpriced" in w for w in warns))


class LoadUsageAliases(unittest.TestCase):
    def test_field_aliases(self):
        with tempfile.TemporaryDirectory() as d:
            runs = os.path.join(d, "runs")
            os.makedirs(runs)
            with open(os.path.join(runs, "usage.jsonl"), "w") as fh:
                fh.write(json.dumps({"model": "m", "input_tokens": 10, "output_tokens": 5}) + "\n")
                fh.write(json.dumps({"model": "m", "in": 1, "out": 2, "cache_read": 7}) + "\n")
            rows = track.load_experiment_usage(d)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["tok"]["in"], 10)
        self.assertEqual(rows[0]["tok"]["out"], 5)
        self.assertEqual(rows[1]["tok"]["cr"], 7)


class IntegrationCapExcludesCoding(unittest.TestCase):
    """End-to-end: coding plan/metered overhead must not enter the experiment cap."""

    def test_json_split(self):
        with tempfile.TemporaryDirectory() as d:
            tdir = os.path.join(d, "docs", "tracking")
            os.makedirs(tdir)
            cost = {
                "status": "finalized",
                "coding_agent": {
                    "agents": [{"name": "Claude Code", "usd_per_month": 100, "share_pct": 100}],
                    "months_active_override": 2,
                },
                "budget": {"total_cap": 50, "by_category": {"llm_api": 50, "compute": 0, "data": 0}},
                "rate_card": RATE,
                "actuals": [{"category": "data", "usd": 10},
                            {"category": "coding_agent", "usd": 7},
                            {"category": "publication", "usd": 30}],
            }
            with open(os.path.join(tdir, "cost.json"), "w") as fh:
                json.dump(cost, fh)
            with open(os.path.join(tdir, "state.json"), "w") as fh:
                json.dump({"phase_windows": []}, fh)
            runs = os.path.join(d, "runs")
            os.makedirs(runs)
            with open(os.path.join(runs, "usage.jsonl"), "w") as fh:
                fh.write(json.dumps({"model": "claude-opus-4-8",
                                     "in": 1_000_000, "out": 0}) + "\n")  # $5

            out = subprocess.check_output(
                [sys.executable, TRACK_PY, "--project-root", d, "--json",
                 "--transcript-dir", os.path.join(d, "nonexistent")],
                stderr=subprocess.DEVNULL).decode()
            res = json.loads(out)

        self.assertAlmostEqual(res["exp_llm_usd"], 5.0, places=2)
        self.assertAlmostEqual(res["data_usd"], 10.0, places=2)
        self.assertAlmostEqual(res["variable_usd"], 15.0, places=2)   # 5 + 10; NO coding, NO publication
        self.assertAlmostEqual(res["coding_usd"], 200.0, places=2)    # 100 × 2 months
        self.assertAlmostEqual(res["coding_metered_usd"], 7.0, places=2)
        self.assertAlmostEqual(res["publication_usd"], 30.0, places=2)
        self.assertAlmostEqual(res["grand_usd"], 252.0, places=2)
        self.assertEqual(res["cap"], 50)


def _write_jsonl(path, lines):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for line in lines:
            fh.write((line if isinstance(line, str) else json.dumps(line)) + "\n")


def _project(d, device_cap=None, basis=None):
    """A minimal project under d with cost.json budget.device_hours = device_cap."""
    tdir = os.path.join(d, "docs", "tracking")
    os.makedirs(tdir, exist_ok=True)
    budget = {"total_cap": None, "by_category": {}, "device_hours": device_cap}
    if basis:
        budget["device_hours_basis"] = basis
    with open(os.path.join(tdir, "cost.json"), "w", encoding="utf-8") as fh:
        json.dump({"status": "provisional", "budget": budget, "rate_card": RATE, "actuals": []}, fh)
    with open(os.path.join(tdir, "state.json"), "w", encoding="utf-8") as fh:
        json.dump({"phase_windows": []}, fh)


def _run_track(d, *extra, python=sys.executable):
    """Run track.py on project d; returns (returncode, stdout, stderr, cost.md text)."""
    r = subprocess.run([python, TRACK_PY, "--project-root", d,
                        "--transcript-dir", os.path.join(d, "nonexistent"), *extra],
                       capture_output=True, text=True)
    cost_md = os.path.join(d, "docs", "tracking", "cost.md")
    md = open(cost_md, encoding="utf-8").read() if os.path.exists(cost_md) else ""
    return r.returncode, r.stdout, r.stderr, md


def _cell(cell, start, end, device="mac-studio"):
    """A row shaped like the paper harness writes: {ts, cell, device, start, end, phase, peak_mem}."""
    return {"ts": end or start, "cell": cell, "device": device, "start": start, "end": end,
            "phase": "experiments", "peak_mem": 41.2}


class LoadComputeRows(unittest.TestCase):
    def test_duration_precedence_hours_then_device_hours_then_start_end(self):
        with tempfile.TemporaryDirectory() as d:
            _write_jsonl(os.path.join(d, "runs", "compute.jsonl"), [
                {"device": "a", "hours": 2, "device_hours": 9,
                 "start": "2026-11-27T00:00:00Z", "end": "2026-11-27T05:00:00Z"},
                {"device": "a", "device_hours": 1.5,
                 "start": "2026-11-27T00:00:00Z", "end": "2026-11-27T05:00:00Z"},
                _cell("c1", "2026-11-27T10:00:00Z", "2026-11-27T12:30:00Z"),
            ])
            rows, warns = track.load_compute_rows(d)
        self.assertEqual(warns, [])
        self.assertEqual([r["hours"] for r in rows], [2.0, 1.5, 2.5])
        # only the start/end row carries an interval
        self.assertEqual([r["start"] is None for r in rows], [True, True, False])
        self.assertEqual(rows[2]["device"], "mac-studio")

    def test_malformed_rows_are_skipped_with_a_warning(self):
        with tempfile.TemporaryDirectory() as d:
            _write_jsonl(os.path.join(d, "runs", "compute.jsonl"), [
                "not json",
                "[1, 2]",
                {"device": "a", "hours": "abc"},
                {"device": "a", "hours": -1},
                {"device": "a", "hours": True},
                _cell("open", "2026-11-27T10:00:00Z", None),
                _cell("backwards", "2026-11-27T12:00:00Z", "2026-11-27T10:00:00Z"),
                {"device": "a", "start": 5, "end": 9},
                {"device": "a"},
                _cell("good", "2026-11-27T10:00:00Z", "2026-11-27T11:00:00Z"),
            ])
            rows, warns = track.load_compute_rows(d)
        self.assertEqual([r["hours"] for r in rows], [1.0])
        self.assertEqual(len(warns), 9)
        self.assertTrue(all(w.startswith("runs/compute.jsonl:") for w in warns), warns)
        self.assertIn("runs/compute.jsonl:1: skipped, not valid JSON", warns)
        self.assertTrue(any(w.startswith("runs/compute.jsonl:6:") and "still running" in w for w in warns))

    def test_reads_nested_compute_logs_once_each(self):
        with tempfile.TemporaryDirectory() as d:
            _write_jsonl(os.path.join(d, "runs", "compute.jsonl"), [{"device": "a", "hours": 1}])
            _write_jsonl(os.path.join(d, "runs", "pilot", "compute-warm.jsonl"), [{"device": "a", "hours": 2}])
            _write_jsonl(os.path.join(d, "runs", "pilot", "usage.jsonl"), [{"device": "a", "hours": 99}])
            rows, warns = track.load_compute_rows(d)
        self.assertEqual(sorted(r["hours"] for r in rows), [1.0, 2.0])

    def test_no_log_is_empty_not_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(track.load_compute_rows(d), ([], []))


class DeviceOccupancy(unittest.TestCase):
    def _rows(self, specs):
        rows = []
        for dev, s, e, h in specs:
            rows.append({"device": dev, "hours": h if h is not None else (track.parse_ts(e) - track.parse_ts(s)) / 3600,
                         "start": track.parse_ts(s) if s else None, "end": track.parse_ts(e) if e else None,
                         "phase": None})
        return rows

    def test_sequential_runs_sum(self):
        out = track.device_hours(self._rows([
            ("m", "2026-11-27T10:00:00Z", "2026-11-27T12:00:00Z", None),
            ("m", "2026-11-27T12:00:00Z", "2026-11-27T13:00:00Z", None)]))
        self.assertEqual(out["m"], {"hours": 3.0, "summed_hours": 3.0, "rows": 2})

    def test_overlapping_runs_on_one_device_count_once(self):
        out = track.device_hours(self._rows([
            ("m", "2026-11-27T10:00:00Z", "2026-11-27T12:00:00Z", None),
            ("m", "2026-11-27T11:00:00Z", "2026-11-27T13:00:00Z", None),
            ("m", None, None, 0.5),                                       # explicit hours add as-is
            ("other", "2026-11-27T10:00:00Z", "2026-11-27T12:00:00Z", None)]))
        self.assertEqual(out["m"], {"hours": 3.5, "summed_hours": 4.5, "rows": 3})
        self.assertEqual(out["other"]["hours"], 2.0)                     # devices never merge


class DeviceHourReport(unittest.TestCase):
    """End-to-end through the CLI, on rows shaped like the paper harness writes."""

    def test_report_line_cost_md_and_json_with_a_cap(self):
        with tempfile.TemporaryDirectory() as d:
            _project(d, device_cap=720, basis="dedicated, 30 days x 24 h")
            _write_jsonl(os.path.join(d, "runs", "compute.jsonl"), [
                _cell("c01", "2026-11-27T10:00:00Z", "2026-11-27T12:30:00Z"),
                _cell("c02", "2026-11-27T13:00:00+00:00", "2026-11-27T15:00:00+00:00"),
                "{truncated",
            ])
            rc, out, err, md = _run_track(d)
            self.assertEqual(rc, 0, err)
            self.assertTrue(out.strip().endswith("| device 4.5 of 720 h (1%)"), out)
            self.assertIn("runs/compute.jsonl:3: skipped, not valid JSON", err)
            self.assertIn("## Owned hardware (device hours)", md)
            self.assertIn("| mac-studio | 4.50 | 4.50 | 2 |", md)
            self.assertIn("**720 h** (dedicated, 30 days x 24 h)", md)
            self.assertIn("1 row(s) skipped", md)
            rc, out, err, md = _run_track(d, "--json")
            res = json.loads(out)
        self.assertEqual(res["device_hours_used"], 4.5)
        self.assertEqual(res["device_hours_summed"], 4.5)
        self.assertEqual(res["device_hours_cap"], 720)
        self.assertEqual(res["device_hours_pct"], 0.6)
        self.assertEqual(res["device_hours_rows"], 2)
        self.assertEqual(res["device_hours_skipped"], 1)
        self.assertEqual(res["device_hours_by_device"]["mac-studio"]["hours"], 4.5)
        self.assertEqual(res["variable_usd"], 0.0)  # device hours never enter a dollar total

    def test_rows_without_a_cap_show_cap_unset(self):
        with tempfile.TemporaryDirectory() as d:
            _project(d, device_cap=None)
            _write_jsonl(os.path.join(d, "runs", "compute.jsonl"), [{"device": "m", "hours": 2}])
            rc, out, err, md = _run_track(d)
            self.assertEqual(rc, 0, err)
            self.assertTrue(out.strip().endswith("| device 2.0 h (cap unset)"), out)
            self.assertIn("Cap `budget.device_hours`: **UNSET**", md)
            res = json.loads(_run_track(d, "--json")[1])
        self.assertIsNone(res["device_hours_cap"])
        self.assertIsNone(res["device_hours_pct"])

    def test_no_rows_and_no_cap_leave_the_report_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            _project(d, device_cap=None)
            rc, out, err, md = _run_track(d)
            self.assertEqual(rc, 0, err)
            self.assertNotIn("device", out)
            self.assertNotIn("Owned hardware", md)
            res = json.loads(_run_track(d, "--json")[1])
        self.assertEqual((res["device_hours_used"], res["device_hours_rows"]), (0, 0))

    def test_replan_checkpoints_at_50_and_80_percent(self):
        for hours, expected in ((40, None), (55, "past the 50% re-plan checkpoint"),
                                (85, "past the 80% re-plan checkpoint"), (120, "over the cap")):
            with tempfile.TemporaryDirectory() as d:
                _project(d, device_cap=100)
                _write_jsonl(os.path.join(d, "runs", "compute.jsonl"), [{"device": "m", "hours": hours}])
                rc, out, err, md = _run_track(d)
            self.assertIn(f"| device {hours:.1f} of 100 h ({hours}%)", out)
            if expected:
                self.assertIn(expected, md)
            else:
                self.assertNotIn("past the", md)
                self.assertNotIn("over the cap", md)

    def test_invalid_cap_is_treated_as_unset_with_a_note(self):
        with tempfile.TemporaryDirectory() as d:
            _project(d, device_cap="lots")
            _write_jsonl(os.path.join(d, "runs", "compute.jsonl"), [{"device": "m", "hours": 1}])
            rc, out, err, md = _run_track(d)
        self.assertEqual(rc, 0, err)
        self.assertIn("(cap unset)", out)
        self.assertIn("is not a positive number of hours", md)

    def test_overlap_note_in_cost_md(self):
        with tempfile.TemporaryDirectory() as d:
            _project(d, device_cap=10)
            _write_jsonl(os.path.join(d, "runs", "compute.jsonl"), [
                _cell("a", "2026-11-27T10:00:00Z", "2026-11-27T12:00:00Z"),
                _cell("b", "2026-11-27T10:00:00Z", "2026-11-27T12:00:00Z")])
            rc, out, err, md = _run_track(d)
        self.assertIn("| device 2.0 of 10 h (20%)", out)
        self.assertIn("4.00 summed cell-hours occupy 2.00 device-hours", md)


class Python39Compat(unittest.TestCase):
    """track.py and the skill-evolution hook run under macOS's /usr/bin/python3 (3.9)."""

    def test_track_parses_as_python39(self):
        ast.parse(Path(TRACK_PY).read_text(encoding="utf-8"), feature_version=(3, 9))

    def test_track_runs_under_python39(self):
        py39 = None
        for cand in ("python3.9", "/usr/bin/python3"):
            exe = shutil.which(cand)
            if exe and subprocess.run([exe, "-c", "import sys; sys.exit(sys.version_info[:2] != (3, 9))"]).returncode == 0:
                py39 = exe
                break
        if not py39:
            self.skipTest("no Python 3.9 interpreter on this host")
        with tempfile.TemporaryDirectory() as d:
            _project(d, device_cap=720)
            _write_jsonl(os.path.join(d, "runs", "compute.jsonl"), [
                _cell("c01", "2026-11-27T10:00:00Z", "2026-11-27T12:30:00Z"), "bad"])
            rc, out, err, md = _run_track(d, python=py39)
            self.assertEqual(rc, 0, err)
            self.assertIn("| device 2.5 of 720 h (0%)", out)
            rc, out, err, md = _run_track(d, "--json", python=py39)
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["device_hours_used"], 2.5)


class ScaffoldTemplate(unittest.TestCase):
    def test_template_and_scaffold_carry_a_null_device_hour_cap(self):
        with open(os.path.join(REPO, "docs", "tracking", "cost.json"), encoding="utf-8") as fh:
            self.assertIn("device_hours", json.load(fh)["budget"])
        with tempfile.TemporaryDirectory() as d:
            install_skills.scaffold(Path(d), force=False, target="codex", tracking_command="x")
            with open(os.path.join(d, "docs", "tracking", "cost.json"), encoding="utf-8") as fh:
                budget = json.load(fh)["budget"]
        self.assertIn("device_hours", budget)
        self.assertIsNone(budget["device_hours"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
