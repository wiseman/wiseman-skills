"""Check the marketplace and exercise each installed CLI in an unrelated cwd."""

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PLUGINS = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())["plugins"]


class DistributionTests(unittest.TestCase):
    def test_marketplace(self):
        names = {p["name"] for p in PLUGINS}
        self.assertEqual(len(names), len(PLUGINS))
        listed = []
        for plugin in PLUGINS:
            self.assertRegex(plugin["version"], r"^\d+\.\d+\.\d+$")
            self.assertTrue(set(plugin.get("dependencies", [])) <= names - {plugin["name"]})
            for ref in plugin["skills"]:
                folder = ROOT / plugin["source"] / ref
                listed.append(folder)
                text = (folder / "SKILL.md").read_text()
                _, meta, body = text.split("---", 2)
                info = yaml.safe_load(meta)
                self.assertEqual(info["name"], folder.name)
                self.assertRegex(info["name"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
                self.assertTrue(0 < len(info["description"].strip()) <= 1024)
                for reference in (folder / "references").glob("*.md"):
                    self.assertIn(reference.name, body)
                for doc in folder.rglob("*.md"):
                    for url in re.findall(r"\]\(([^)]+)\)", doc.read_text()):
                        if "://" not in url and not url.startswith("#"):
                            target = (doc.parent / url.split("#")[0]).resolve()
                            self.assertTrue(target.is_relative_to(folder) and target.exists(), (doc, url))
        self.assertCountEqual(listed, [f.parent for f in (ROOT / "skills").glob("*/SKILL.md")])

    def test_isolated_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            for entry in (ROOT / "skills").glob("*/SKILL.md"):
                skill = shutil.copytree(
                    entry.parent, Path(tmp) / entry.parent.name, ignore=shutil.ignore_patterns("__pycache__")
                )
                for script in (skill / "scripts").glob("*.py"):
                    if "# /// script" not in script.read_text() or "ArgumentParser" not in script.read_text():
                        continue
                    with self.subTest(script=script.name):
                        result = subprocess.run(
                            [sys.executable, str(script), "--help"],
                            cwd=tmp,
                            capture_output=True,
                            text=True,
                            timeout=60,
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn("usage:", result.stdout)
