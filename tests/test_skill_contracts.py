"""Repository-wide contracts for the portable research-paper skill bundle."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / ".claude" / "skills"
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


class SkillContracts(unittest.TestCase):
    def test_skill_frontmatter_and_size(self):
        skill_files = sorted(SKILLS.glob("*/SKILL.md"))
        self.assertEqual(len(skill_files), 17)
        for path in skill_files:
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertGreaterEqual(len(lines), 4, path)
            self.assertEqual(lines[0], "---", path)
            self.assertEqual(lines[3], "---", path)
            self.assertEqual(lines[1], f"name: {path.parent.name}", path)
            self.assertTrue(lines[2].startswith("description: "), path)
            self.assertLessEqual(len(lines[2]) - len("description: "), 500, path)
            self.assertLessEqual(len(lines), 500, path)
            self.assertTrue(text.endswith("\n"), path)

    def test_local_markdown_links_resolve(self):
        failures = []
        for path in ROOT.rglob("*.md"):
            if ".git" in path.parts or ".pytest_cache" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            # markdown shown as code (a fenced block or an inline span) renders as text, not as a link
            text = re.sub(r"```.*?```", "", text, flags=re.S)
            text = re.sub(r"`[^`\n]+`", "", text)
            for raw in LINK_RE.findall(text):
                target = raw.strip().split("#", 1)[0]
                if not target or "://" in target or target.startswith(("mailto:", "#")):
                    continue
                target = target.strip("<>")
                if not (path.parent / target).resolve().exists():
                    failures.append(f"{path.relative_to(ROOT)} -> {raw}")
        self.assertEqual(failures, [])

    def test_no_false_bundled_skill_or_stale_guidance(self):
        checked = [ROOT / "README.md", ROOT / "architecture.md", ROOT / "install_skills.py"]
        checked.extend(SKILLS.rglob("*.md"))
        corpus = "\n".join(p.read_text(encoding="utf-8") for p in checked)
        forbidden = [
            "deep-research",
            "claude-api",
            ".codex/skills",
            "\\pdfoutput=1",
            "AI ≤5y",
            "finance ≤10y",
            "SEMINAL-EXCEPTION",
            "scanner greps the source",
        ]
        for phrase in forbidden:
            self.assertNotIn(phrase, corpus)

    def test_experimental_rigor_contract_is_wired(self):
        skill = (SKILLS / "research-experiments" / "SKILL.md").read_text(encoding="utf-8")
        ref = SKILLS / "research-experiments" / "references" / "experimental-rigor.md"
        self.assertIn("(references/experimental-rigor.md)", skill)
        text = ref.read_text(encoding="utf-8").lower()
        for term in [
            "estimand",
            "unit of analysis",
            "sample size",
            "multiple-testing",
            "dependence",
            "exact model snapshot",
            "llm-as-judge",
            "consent",
            "irb",
        ]:
            self.assertIn(term, text)

    def test_compute_envelope_is_wired(self):
        """Owned-hardware budgets: the reference exists, is linked from research-experiments,
        covers its seven steps, and research-tracking describes the device-hour budget."""
        skill = (SKILLS / "research-experiments" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("(references/compute-envelope.md)", skill)
        text = (SKILLS / "research-experiments" / "references" / "compute-envelope.md").read_text(encoding="utf-8")
        for term in [
            "24 × days × availability",
            "0.7 if unknown",
            "disk",
            "pilot on this device",
            "same-chip report",
            "scaled figure",
            "dense mask",
            "sustained, warm pilot",
            "minimum detectable effect",
            "half the hours",
            "runs/compute.jsonl",
            "50% and at 80%",
            "budget.device_hours",
        ]:
            self.assertIn(term, text)
        tracking = (SKILLS / "research-tracking" / "SKILL.md").read_text(encoding="utf-8")
        for term in ["device hours", "runs/compute.jsonl", "budget.device_hours", "| device U of C h (P%)"]:
            self.assertIn(term, tracking)

    def test_scientisttwo_adoptions_are_wired(self):
        """The rules adopted from ScientistTwo (arXiv:2609.19644) stay in their skills."""
        def read(skill):
            return (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")

        expected = {
            "research-topic-selection": ["limitation inventory", "reserve pool"],
            "research-algo-design": ["Screen on a slice", "Reproduce the named SOTA", "trial"],
            "research-experiments": ["keep the incumbent"],
            "research-finance-rigor": ["Trials include what an agent loop tried"],
            "research-mock-review": ["Hold one reviewer out of the revision loop", "new experiment"],
            "research-provenance": [
                "Score re-execution",
                "Specification compliance",
                "Method-code alignment",
            ],
            "research-paper": ["integrity audit"],
            "research-code-review": ["integrity audit"],
        }
        for skill, phrases in expected.items():
            text = read(skill)
            for phrase in phrases:
                self.assertIn(phrase, text, f"{skill}: {phrase}")
        benchmark = ROOT / "docs" / "benchmarks" / "scientisttwo-2026-09.md"
        self.assertTrue(benchmark.is_file())
        self.assertIn("docs/benchmarks/scientisttwo-2026-09.md", (ROOT / "architecture.md").read_text(encoding="utf-8"))

    def test_verified_codex_path_and_current_rate_card(self):
        installer = (ROOT / "install_skills.py").read_text(encoding="utf-8")
        self.assertRegex(
            installer,
            r'"codex":\s+\{"subdir": "\.agents/skills",\s+"glob": "~/.agents/skills",\s+"verified": True\}',
        )
        cost = (ROOT / "docs" / "tracking" / "cost.json").read_text(encoding="utf-8")
        self.assertIn('"as_of": "2026-07-11"', cost)
        self.assertRegex(
            cost,
            r'"claude-sonnet-5":\s*\{\s*"in": 2\.0,\s*"out": 10\.0,',
        )

    def test_one_thesis_and_inherited_vocabulary_are_wired(self):
        """The owner's 2026-11-28 paper-shape rules stay in the skills that apply them."""
        topic = (SKILLS / "research-topic-selection" / "SKILL.md").read_text(encoding="utf-8")
        writing = (SKILLS / "research-writing" / "SKILL.md").read_text(encoding="utf-8")
        for phrase in ["One thesis on a borrowed foothold", "go/stop rule written before running", "flat configuration × metric grids"]:
            self.assertIn(phrase, topic, phrase)
        for phrase in ["Inherit the field's vocabulary and metrics", "established name and source", "usual metrics, cited"]:
            self.assertIn(phrase, writing, phrase)


if __name__ == "__main__":
    unittest.main()
