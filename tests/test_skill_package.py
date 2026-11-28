"""The skill installs cleanly into any agent's folder and works from there."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import install

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "tds-roe-game-solver"


def front_matter(text: str) -> dict:
    block = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert block, "SKILL.md needs front matter"
    return {k: v.strip().strip('"') for k, v in re.findall(r"^([a-z-]+):[ \t]*(.*)$", block[1], re.M)}


class SkillFormat(unittest.TestCase):
    def test_front_matter_follows_the_agent_skills_specification(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        meta = front_matter(text)
        self.assertEqual(meta["name"], SKILL.name)
        self.assertRegex(meta["name"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertLessEqual(len(meta["name"]), 64)
        self.assertTrue(0 < len(meta["description"]) <= 1024, len(meta["description"]))
        self.assertTrue(0 < len(meta["compatibility"]) <= 500)
        self.assertLess(len(text.splitlines()), 500)

    def test_every_linked_file_exists(self):
        for page in [*ROOT.glob("*.md"), *ROOT.glob("docs/*.md"), *SKILL.rglob("*.md")]:
            for link in re.findall(r"\]\((?!https?://|#|mailto:)([^)\s]+)\)", page.read_text(encoding="utf-8")):
                self.assertTrue((page.parent / link.split("#")[0]).exists(), f"{page.relative_to(ROOT)} -> {link}")


class Installing(unittest.TestCase):
    def run_installed(self, skill: Path, cwd: str, *args: str):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        return subprocess.run([sys.executable, str(skill / "scripts" / "run.py"), *args], cwd=cwd, env={**env, "PYTHONIOENCODING": "utf-8"},
                              capture_output=True, text=True, encoding="utf-8", timeout=180, stdin=subprocess.DEVNULL)

    def test_installed_copy_plays_the_simulator_from_another_folder(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as work:
            self.assertEqual(install.main(["--all", "--home", home]), 0)
            places = [Path(home) / install.AGENTS[a] / "tds-roe-game-solver" for a in install.ALL]
            for place in places:
                self.assertTrue((place / "SKILL.md").is_file() and (place / "engine" / "gameagent" / "cli.py").is_file(), place)
                self.assertFalse(list(place.rglob("__pycache__")))
                self.assertFalse((place / "engine" / "runs").exists())
            listed = self.run_installed(places[0], work, "list")
            self.assertIn("T32026/ROE/maze", listed.stdout, listed.stderr)
            self.assertIn("T32026/ROE/lab", listed.stdout)
            control = self.run_installed(places[2], work, "ctl", "state")
            self.assertEqual(control.returncode, 1)
            self.assertIn("no running game", control.stdout, control.stderr)
            played = self.run_installed(places[1], work, "play", "maze", "--sim", "2")
            self.assertEqual(played.returncode, 0, played.stdout[-800:] + played.stderr[-800:])
            self.assertIn("marks. Visited", played.stdout)
            self.assertTrue(list((Path(work) / "runs").glob("result-*.txt")))
            self.assertEqual(install.main(["--all", "--home", home]), 0)  # installing again replaces it
            self.assertEqual(install.main(["--all", "--home", home, "--uninstall"]), 0)
            self.assertFalse(any(p.exists() for p in places))

    def test_a_folder_you_made_is_never_replaced_or_removed(self):
        with tempfile.TemporaryDirectory() as dest:
            mine = Path(dest) / "tds-roe-game-solver"
            mine.mkdir()
            (mine / "notes.txt").write_text("keep", encoding="utf-8")
            self.assertEqual(install.main(["--dest", dest]), 1)
            install.main(["--dest", dest, "--uninstall"])
            self.assertEqual((mine / "notes.txt").read_text(encoding="utf-8"), "keep")

    def test_dry_run_and_project_install(self):
        with tempfile.TemporaryDirectory() as project:
            self.assertEqual(install.main(["--project", project, "--dry-run"]), 0)
            self.assertEqual(list(Path(project).iterdir()), [])
            self.assertEqual(install.main(["--project", project]), 0)
            for folder in install.PROJECT_FOLDERS:
                self.assertTrue((Path(project) / folder / "tds-roe-game-solver" / "SKILL.md").is_file())


if __name__ == "__main__":
    unittest.main()
