"""Contracts for the research-skill-evolution hook and its scaffold wiring.

- the hook script counts prompts under the project root it discovers (walk-up from the
  skill's scripts/ dir, or $CLAUDE_PROJECT_DIR), stays silent before the interval, emits
  additionalContext at the interval, and honours the PreCompact usage flag;
- install_skills.scaffold() registers the hook in .claude/settings.json for the Claude
  target only, merging into an existing file idempotently, and git-ignores the state file;
- the hook command names `python3` when the host has it (else `python`), the registered
  command actually runs through the shell, and a re-install de-duplicates by payload: an
  earlier `python -c <payload>` copy is rewritten, never doubled, and other hooks stay;
- the hook script stays runnable on Python 3.9 (macOS's /usr/bin/python3).

Run: uv run pytest tests/test_skill_evolution_hook.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import install_skills  # noqa: E402

HOOK_SRC = ROOT / ".claude" / "skills" / "research-skill-evolution" / "scripts" / "skill_update_trigger.py"


def python39() -> str | None:
    """A Python 3.9 interpreter on this host (macOS's /usr/bin/python3 is one), or None."""
    for cand in ("python3.9", "/usr/bin/python3"):
        exe = shutil.which(cand)
        if not exe:
            continue
        r = subprocess.run([exe, "-c", "import sys; print(sys.version_info[:2] == (3, 9))"],
                           capture_output=True, text=True)
        if r.stdout.strip() == "True":
            return exe
    return None


def _fire(hook: Path, event: str, cwd: Path, extra_env: dict | None = None, prompt: str | None = None) -> str:
    env = {**os.environ, "SKILL_EVOLUTION_INTERVAL": "3"}
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.update(extra_env or {})
    payload = {"hook_event_name": event} | ({"prompt": prompt} if prompt is not None else {})
    r = subprocess.run([sys.executable, str(hook)], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, cwd=str(cwd))
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


class HookScript(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="skill-evo-"))
        self.proj = self.tmp / "proj"
        scripts = self.proj / ".claude" / "skills" / "research-skill-evolution" / "scripts"
        scripts.mkdir(parents=True)
        self.hook = scripts / HOOK_SRC.name
        shutil.copy(HOOK_SRC, self.hook)
        self.state = self.proj / "docs" / "tracking" / ".skill-evolution-state.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_counts_under_discovered_root_and_triggers_at_interval(self):
        self.assertEqual(_fire(self.hook, "UserPromptSubmit", self.tmp), "")
        self.assertEqual(_fire(self.hook, "UserPromptSubmit", self.tmp), "")
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["round_count"], 2)
        out = json.loads(_fire(self.hook, "UserPromptSubmit", self.tmp))
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("research-skill-evolution", ctx)
        self.assertIn("3 user rounds", ctx)

    def test_task_notifications_are_not_counted(self):
        note = "<task-notification>\n<task-id>x</task-id>\n<summary>Monitor event</summary>"
        for _ in range(5):
            self.assertEqual(_fire(self.hook, "UserPromptSubmit", self.tmp, prompt=note), "")
        self.assertFalse(self.state.exists() and json.loads(self.state.read_text(encoding="utf-8"))["round_count"])
        self.assertEqual(_fire(self.hook, "UserPromptSubmit", self.tmp, prompt="where are we?"), "")
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["round_count"], 1)

    def test_precompact_flag_triggers_next_prompt(self):
        _fire(self.hook, "UserPromptSubmit", self.tmp)
        self.assertEqual(_fire(self.hook, "PreCompact", self.tmp), "")
        self.assertTrue(json.loads(self.state.read_text(encoding="utf-8"))["pending_usage_trigger"])
        self.assertIn("PreCompact fired", _fire(self.hook, "UserPromptSubmit", self.tmp))

    def test_claude_project_dir_overrides_discovery(self):
        other = self.tmp / "other"
        other.mkdir()
        _fire(self.hook, "UserPromptSubmit", self.tmp, {"CLAUDE_PROJECT_DIR": str(other)})
        self.assertTrue((other / "docs" / "tracking" / ".skill-evolution-state.json").exists())
        self.assertFalse(self.state.exists())

    def test_hook_script_parses_as_python39(self):
        import ast
        ast.parse(HOOK_SRC.read_text(encoding="utf-8"), feature_version=(3, 9))

    def test_hook_script_runs_under_python39(self):
        py39 = python39()
        if not py39:
            self.skipTest("no Python 3.9 interpreter on this host")
        env = {**os.environ, "SKILL_EVOLUTION_INTERVAL": "1", "CLAUDE_PROJECT_DIR": str(self.proj)}
        r = subprocess.run([py39, str(self.hook)], input=json.dumps({"hook_event_name": "UserPromptSubmit"}),
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("research-skill-evolution", json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"])


class ScaffoldWiring(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="skill-evo-scaffold-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def _hook_commands(settings: dict) -> dict:
        return {ev: [h["command"] for e in entries for h in e["hooks"]]
                for ev, entries in settings["hooks"].items()}

    def test_claude_scaffold_registers_hook_and_ignores_state(self):
        install_skills.scaffold(self.tmp, force=False, target="claude", tracking_command="python track.py")
        settings = json.loads((self.tmp / ".claude" / "settings.json").read_text(encoding="utf-8"))
        cmds = self._hook_commands(settings)
        for ev in ("UserPromptSubmit", "PreCompact"):
            self.assertEqual(cmds[ev], [install_skills.hook_command()])
        self.assertIn("docs/tracking/.skill-evolution-state.json",
                      (self.tmp / ".gitignore").read_text(encoding="utf-8"))
        self.assertTrue((self.tmp / "docs" / "tracking" / "skill-evolution-log.md").exists())
        self.assertIn("research-skill-evolution", (self.tmp / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_scaffold_merges_into_existing_settings_idempotently(self):
        cdir = self.tmp / ".claude"
        cdir.mkdir()
        existing = {"permissions": {"allow": ["Bash(ls:*)"]},
                    "hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "echo hi"}]}]}}
        (cdir / "settings.json").write_text(json.dumps(existing), encoding="utf-8")
        install_skills.scaffold(self.tmp, force=False, target="claude", tracking_command="x")
        install_skills.scaffold(self.tmp, force=False, target="claude", tracking_command="x")
        settings = json.loads((cdir / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["permissions"], existing["permissions"])
        cmds = self._hook_commands(settings)
        self.assertEqual(cmds["UserPromptSubmit"], ["echo hi", install_skills.hook_command()])
        self.assertEqual(cmds["PreCompact"], [install_skills.hook_command()])

    def test_invalid_settings_json_is_left_untouched(self):
        cdir = self.tmp / ".claude"
        cdir.mkdir()
        (cdir / "settings.json").write_text("{not json", encoding="utf-8")
        install_skills.scaffold(self.tmp, force=False, target="claude", tracking_command="x")
        self.assertEqual((cdir / "settings.json").read_text(encoding="utf-8"), "{not json")

    def test_reinstall_rewrites_other_interpreter_copy_and_keeps_other_hooks(self):
        """A settings.json written by the old installer (`python -c <payload>`) on a host
        that only has python3: the re-install switches that entry to python3 in place
        (keeping its timeout and label) instead of adding a second copy."""
        cdir = self.tmp / ".claude"
        cdir.mkdir()
        old_cmd = install_skills.hook_command("python")
        existing = {"hooks": {
            "UserPromptSubmit": [
                {"hooks": [{"type": "command", "command": "echo mine", "timeout": 5}]},
                {"hooks": [{"type": "command", "command": old_cmd, "timeout": 15,
                            "statusMessage": "skill-evolution round counter"}]}],
            "PreCompact": [{"hooks": [{"type": "command", "command": old_cmd, "timeout": 15}]}],
            "Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]}}
        (cdir / "settings.json").write_text(json.dumps(existing), encoding="utf-8")
        with mock.patch.object(install_skills.shutil, "which", return_value="/usr/bin/python3"):
            install_skills.scaffold(self.tmp, force=False, target="claude", tracking_command="x")
            install_skills.scaffold(self.tmp, force=False, target="claude", tracking_command="x")
            new_cmd = install_skills.hook_command()
        self.assertTrue(new_cmd.startswith("python3 -c "))
        settings = json.loads((cdir / "settings.json").read_text(encoding="utf-8"))
        cmds = self._hook_commands(settings)
        self.assertEqual(cmds["UserPromptSubmit"], ["echo mine", new_cmd])
        self.assertEqual(cmds["PreCompact"], [new_cmd])
        self.assertEqual(cmds["Stop"], ["say done"])
        ours = settings["hooks"]["UserPromptSubmit"][1]["hooks"][0]
        self.assertEqual((ours["timeout"], ours["statusMessage"]), (15, "skill-evolution round counter"))

    def test_reinstall_collapses_duplicate_copies(self):
        cdir = self.tmp / ".claude"
        cdir.mkdir()
        dup = [{"hooks": [{"type": "command", "command": install_skills.hook_command("python")}]},
               {"hooks": [{"type": "command", "command": "echo keep"},
                          {"type": "command", "command": install_skills.hook_command("python3")}]}]
        (cdir / "settings.json").write_text(
            json.dumps({"hooks": {"UserPromptSubmit": dup, "PreCompact": []}}), encoding="utf-8")
        with mock.patch.object(install_skills.shutil, "which", return_value="/usr/bin/python3"):
            install_skills.scaffold(self.tmp, force=False, target="claude", tracking_command="x")
        cmds = self._hook_commands(json.loads((cdir / "settings.json").read_text(encoding="utf-8")))
        self.assertEqual(cmds["UserPromptSubmit"], [install_skills.hook_command("python3"), "echo keep"])
        self.assertEqual(cmds["PreCompact"], [install_skills.hook_command("python3")])

    def test_registered_command_runs_through_the_shell(self):
        """The command written to settings.json must run on this host: an interpreter that
        is missing fails every prompt with exit 127."""
        install_skills.scaffold(self.tmp, force=False, target="claude", tracking_command="x")
        scripts = self.tmp / ".claude" / "skills" / "research-skill-evolution" / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy(HOOK_SRC, scripts / HOOK_SRC.name)
        settings = json.loads((self.tmp / ".claude" / "settings.json").read_text(encoding="utf-8"))
        cmd = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.tmp), "SKILL_EVOLUTION_INTERVAL": "10"}
        r = subprocess.run(cmd, shell=True, input=json.dumps({"hook_event_name": "UserPromptSubmit"}),
                           capture_output=True, text=True, env=env, cwd=str(self.tmp.parent))
        self.assertEqual(r.returncode, 0, r.stderr)
        state = self.tmp / "docs" / "tracking" / ".skill-evolution-state.json"
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["round_count"], 1)

    def test_tracking_hint_in_claude_md_names_the_host_interpreter(self):
        with mock.patch.object(install_skills.shutil, "which", return_value=None):
            install_skills.scaffold(self.tmp, force=False, target="claude", tracking_command="x")
        self.assertIn("`python .claude/skills/research-tracking/scripts/track.py`",
                      (self.tmp / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_non_claude_scaffold_writes_no_settings(self):
        install_skills.scaffold(self.tmp, force=False, target="codex", tracking_command="x")
        self.assertFalse((self.tmp / ".claude").exists())
        self.assertIn("docs/tracking/.skill-evolution-state.json",
                      (self.tmp / ".gitignore").read_text(encoding="utf-8"))


class HostPython(unittest.TestCase):
    def test_prefers_python3_when_on_path(self):
        with mock.patch.object(install_skills.shutil, "which", return_value="/usr/bin/python3"):
            self.assertEqual(install_skills.host_python(), "python3")
            self.assertTrue(install_skills.hook_command().startswith("python3 -c "))

    def test_falls_back_to_python(self):
        with mock.patch.object(install_skills.shutil, "which", return_value=None):
            self.assertEqual(install_skills.host_python(), "python")
            self.assertTrue(install_skills.hook_command().startswith("python -c "))

    def test_ignores_the_windows_store_alias_stub(self):
        stub = r"C:\Users\x\AppData\Local\Microsoft\WindowsApps\python3.exe"
        with mock.patch.object(install_skills.shutil, "which", return_value=stub):
            self.assertEqual(install_skills.host_python(), "python")


if __name__ == "__main__":
    unittest.main()
