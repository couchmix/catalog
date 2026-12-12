"""Read-only CI helpers from the reviewed base and its pinned launcher."""

import base64
import contextlib
import html
import io
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import traceback

from library import catalog
from runner import manifest
import publish
from metadata import ActionsSource


GIT_API = "/repos/couchmix/catalog/git/"


def tree(source, revision):
    if not catalog.SHA.fullmatch(revision):
        raise ValueError("Expected a full GitHub commit SHA")
    data = catalog.load_json(source.read(GIT_API + "trees/" + revision + "?recursive=1", limit=8 << 20))
    if data.get("truncated") is not False:
        raise ValueError("Incomplete repository tree")
    files = {}
    for item in data["tree"]:
        path = item["path"]
        if item["type"] == "tree":
            if path.startswith("repos/"):
                raise ValueError("Nested directories under repos/ are not allowed")
            continue
        if path in files:
            raise ValueError("Duplicate tree path")
        if path == "repos" or path.startswith("repos/"):
            if (path == "repos/.gitkeep" and item["size"] != 0):
                raise ValueError("Keep repos/.gitkeep empty")
            if (item["type"] != "blob" or item["mode"] != "100644"
                    or not 0 <= item["size"] <= manifest.MANIFEST_MAX
                    or not catalog.SHA.fullmatch(item["sha"])
                    or not re.fullmatch(r"repos/(?:[a-z0-9._-]{1,141}\.json|\.gitkeep)", path)):
                raise ValueError("Expected regular approval files up to 64 KiB in repos/")
        files[path] = (item["mode"], item["sha"])
    if "repos/.gitkeep" not in files:
        raise ValueError("Keep repos/.gitkeep so an empty catalog can be published")
    return files


def review(source, directory, base, merge):
    # Compare the exact merge against its base, including deleted files. Read only
    # changed JSON blobs from the PR. Never extract a checkout or execute a hook.
    if not catalog.SHA.fullmatch(merge):
        raise ValueError("Expected a merge commit SHA")
    parents = catalog.load_json(source.read(GIT_API + "commits/" + merge))["parents"]
    if len(parents) != 2 or parents[0]["sha"] != base:
        raise ValueError("The merge base changed. Update the PR branch and run validation again.")
    previous = publish.approvals(directory)
    before, after = tree(source, base), tree(source, merge)
    changed = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
    listings = {path for path in changed if path.startswith("repos/")}
    if listings and listings != changed:
        raise ValueError("Keep listings and infrastructure changes in separate pull requests")
    with tempfile.TemporaryDirectory() as temp:
        proposed = Path(temp)
        for path, (_, sha) in after.items():
            if not path.startswith("repos/"):
                continue
            name = Path(path).name
            if path in listings:
                blob = catalog.load_json(source.read(GIT_API + "blobs/" + sha, limit=128 << 10))
                if blob["encoding"] != "base64" or blob["sha"] != sha:
                    raise ValueError("Unexpected GitHub blob response")
                content = base64.b64decode(blob["content"].replace("\n", ""), validate=True)
            else:
                content = (directory / name).read_bytes()
            (proposed / name).write_bytes(content)
        publish.review_changes(source, publish.approvals(proposed), previous)


def generate(source, directory, destination):
    rows = publish.approvals(directory)
    raw = publish.build(source, rows)
    _, repos = catalog.read_snapshot(raw, int(time.time()))
    if rows and not repos:
        # All projects might genuinely have disappeared. Confirm both GitHub
        # transports still work before promoting that withdrawal.
        project = "couchmix/couchmix-launcher"
        node, _ = source.repository(project)
        revision = node["defaultBranchRef"]["target"]["oid"]
        source.read(f"/{project}/{revision}/README.md", raw=True)
    destination.write_bytes(raw)


def main(command):
    revision = os.environ["GITHUB_SHA"]
    log = io.StringIO()
    result = 0
    with contextlib.redirect_stderr(log):
        try:
            if command == "review":
                review(ActionsSource(), Path("repos"), os.environ["BASE_SHA"], revision)
            elif command == "generate":
                generate(ActionsSource(), Path("repos"), Path("catalog-v1.json"))
            else:
                raise ValueError("Unknown command")
        except Exception:
            traceback.print_exc()
            result = 1
    # Keep metadata out of shell expressions, workflow commands and Markdown.
    report = log.getvalue()
    if len(report) > 64_000:
        report = report[:32_000] + "\n… truncated …\n" + report[-32_000:]
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(f"### Catalog {command} at `{revision}`\n\n<pre>{html.escape(report)}</pre>\n")
    if result:
        print("Catalog validation failed. See the Actions job summary for details.", file=sys.stderr)
    return result


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
