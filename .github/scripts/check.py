"""Read-only CI helpers from the reviewed base and its pinned launcher."""

import base64
import contextlib
import hashlib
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
from metadata import ActionsSource, probe
from promote import FILES


GIT_API = "/repos/couchmix/catalog/git/"
ROOTS = {"repos": r"[a-z0-9._-]{1,141}", "itch": r"[1-9][0-9]{0,18}"}


def itch_tools():
    # A missing itch publisher must never block GitHub reviews or withdrawals.
    try:
        import publish_itch
        from library import itch, itch_catalog
    except ImportError as exc:
        raise RuntimeError(
            "Cannot load the itch.io publisher. Check .github/launcher-revision "
            "points to a merged launcher commit with itch.io support."
        ) from exc
    return publish_itch, itch, itch_catalog


def tree(source, revision):
    if not catalog.SHA.fullmatch(revision):
        raise ValueError("Expected a full GitHub commit SHA")
    data = catalog.load_json(source.read(GIT_API + "trees/" + revision + "?recursive=1", limit=8 << 20))
    if data.get("truncated") is not False:
        raise ValueError("Incomplete repository tree")
    files = {}
    for item in data["tree"]:
        path = item["path"]
        root, _, name = path.partition("/")
        if item["type"] == "tree":
            if root in ROOTS and name:
                raise ValueError(f"Nested directories under {root}/ are not allowed")
            continue
        if path in files:
            raise ValueError("Duplicate tree path")
        if root in ROOTS:
            if (item["type"] != "blob" or item["mode"] != "100644"
                    or type(item.get("size")) is not int or not 0 <= item["size"] <= manifest.MANIFEST_MAX
                    or not catalog.SHA.fullmatch(item["sha"])
                    or not re.fullmatch(rf"(?:{ROOTS[root]}\.json|\.gitkeep)", name)):
                raise ValueError(f"Expected regular approval files up to 64 KiB in {root}/")
            if name == ".gitkeep" and item["size"] != 0:
                raise ValueError(f"Keep {root}/.gitkeep empty")
        files[path] = (item["mode"], item["sha"])
    for root in ROOTS:
        if f"{root}/.gitkeep" not in files:
            raise ValueError(f"Keep {root}/.gitkeep so an empty catalog can be published")
    return files


def review(source, directory, base, merge):
    # Compare the exact merge against its base, including deleted files. Read only
    # changed JSON blobs from the PR. Never extract a checkout or execute a hook.
    if not catalog.SHA.fullmatch(merge):
        raise ValueError("Expected a merge commit SHA")
    parents = catalog.load_json(source.read(GIT_API + "commits/" + merge))["parents"]
    if len(parents) != 2 or parents[0]["sha"] != base:
        raise ValueError("The merge base changed. Update the PR branch and run validation again.")
    before, after = tree(source, base), tree(source, merge)
    changed = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
    listings = {path for path in changed if path.partition("/")[0] in ROOTS}
    if listings and listings != changed:
        raise ValueError("Keep listings and infrastructure changes in separate pull requests")
    if len({path.partition("/")[0] for path in listings}) > 1:
        raise ValueError("Submit GitHub and itch.io changes in separate pull requests")
    for root in ROOTS:
        if any(path.startswith(root + "/") for path in listings):
            review_root(source, directory / root, root, after, listings)


def review_root(source, directory, root, after, listings):
    if root == "repos":
        publisher, public = publish, source
    else:
        publisher, itch, _ = itch_tools()
        public = itch.Source()
    previous = publisher.approvals(directory)
    with tempfile.TemporaryDirectory() as temp:
        proposed = Path(temp)
        for path, (_, sha) in after.items():
            if not path.startswith(root + "/"):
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
        publisher.review_changes(public, publisher.approvals(proposed), previous)


def generate(source, directory, destination):
    rows = publish.approvals(directory)
    if rows:
        probe()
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


def build(provider):
    if provider not in FILES:
        raise ValueError("Unknown provider")
    destination = Path(FILES[provider])
    if provider == "github":
        generate(ActionsSource(), Path("repos"), destination)
    elif provider == "itch":
        publish_itch, itch, itch_catalog = itch_tools()
        raw = publish_itch.build(itch.Source(), publish_itch.approvals(Path("itch")))
        itch_catalog.read_snapshot(raw, int(time.time()))
        destination.write_bytes(raw)
    if "GITHUB_OUTPUT" in os.environ:
        digest = hashlib.sha256(destination.read_bytes()).hexdigest()
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print(f"filename={destination.name}", file=output)
            print(f"digest={digest}", file=output)


def main(command):
    revision = os.environ["GITHUB_SHA"]
    log = io.StringIO()
    result = 0
    with contextlib.redirect_stderr(log):
        try:
            if command == "review":
                review(ActionsSource(), Path("."), os.environ["BASE_SHA"], revision)
            elif command == "generate":
                build(os.environ["PROVIDER"])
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
            provider = os.environ.get("PROVIDER") if command == "generate" else None
            title = f"{command} {provider}" if provider in FILES else command
            summary.write(f"### Catalog {title} at `{revision}`\n\n<pre>{html.escape(report)}</pre>\n")
    if result:
        print("Catalog validation failed. See the Actions job summary for details.", file=sys.stderr)
    return result


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
