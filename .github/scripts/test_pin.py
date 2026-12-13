"""Exercise the bootstrap PR workflow with local GitHub API responses only."""

import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest


@unittest.skipUnless(shutil.which("bash") and shutil.which("jq"), "Requires Bash and jq")
class Pin(unittest.TestCase):
    def setUp(self):
        workflow = Path(__file__).resolve().parents[1] / "workflows/validate.yml"
        block = workflow.read_text().split("- name: Check the proposed launcher pin", 1)[1]
        run = block.split("        run: |\n", 1)[1].split("\n      - ", 1)[0]
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.revision, self.sha = "a" * 40, "b" * 40
        self.script = """
            gh() {
                case "$2" in
                    */catalog/git/trees/*) cat tree ;;
                    */catalog/git/blobs/*) cat blob ;;
                    repos/couchmix/couchmix/compare/*...main?per_page=1) cat comparison ;;
                    repos/couchmix/couchmix/git/trees/*) cat files ;;
                    *) return 1 ;;
                esac
            }
        """ + textwrap.dedent(run)
        pin = dict(path=".github/launcher-revision", type="blob", mode="100644", size=41, sha=self.sha)
        self.write("tree", truncated=False, tree=[pin])
        encoded = base64.b64encode((self.revision + "\n").encode()).decode()
        self.blob = dict(content=encoded[:32] + "\n" + encoded[32:] + "\n", encoding="base64", sha=self.sha)
        self.write("blob", **self.blob)
        self.write("comparison", base_commit={"sha": self.revision}, status="ahead")
        paths = ["console/runner/manifest.py", "console/runner/oars.py", "console/library/catalog.py",
                 "dev/catalog/publish.py", "console/library/itch.py", "console/library/itch_catalog.py",
                 "dev/catalog/publish_itch.py"]
        self.files = [dict(type="blob", path=path, mode="100644") for path in paths]
        self.write("files", truncated=False, tree=self.files)

    def write(self, name, **data):
        (self.root / name).write_text(json.dumps(data))

    def check(self, error=None):
        result = subprocess.run(["bash", "-eo", "pipefail", "-c", self.script], cwd=self.root,
                                env={"PATH": os.environ["PATH"], "GITHUB_SHA": "c" * 40},
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode == 0, error is None, result)
        if error:
            self.assertIn(error, result.stdout)

    def test_requires_both_publishers_on_main(self):
        self.check()
        self.write("files", truncated=False, tree=self.files[:-1])
        self.check("both GitHub and itch.io")
        self.write("comparison", base_commit={"sha": self.revision}, status="diverged")
        self.check("already on main")
        self.write("comparison", base_commit={"sha": self.sha}, status="identical")
        self.check("already on main")

    def test_malformed_or_mismatched_blob(self):
        for replacement in (dict(sha=self.revision), dict(encoding="utf-8"), dict(content="YWJj")):
            self.write("blob", **{**self.blob, **replacement})
            self.check("launcher-revision")
