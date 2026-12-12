"""Publish the exact checked artifact, with a required Actions status on its commit."""

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

NAME = "catalog-v1.json"
BRANCH = "refs/heads/published"
REPO = "repos/couchmix/catalog/"


def api(method, path, **fields):
    args = ["gh", "api", "--method", method, REPO + path]
    if fields:
        args += ["--input", "-"]
    return json.loads(subprocess.run(args, input=json.dumps(fields).encode() if fields else None,
                                     check=True, stdout=subprocess.PIPE, timeout=45).stdout)


def heads(source):
    refs = {r["ref"]: r["object"]["sha"] for branch in ("main", "published")
            for r in api("GET", "git/matching-refs/heads/" + branch)}
    if refs.get("refs/heads/main") != source:
        raise ValueError("Source is no longer the tip of main. Rebuild the current approvals.")
    return refs.get(BRANCH)


def generation(raw):
    doc = json.loads(raw)
    stamp = doc["generated_at"]
    if type(doc["version"]) is not int or doc["version"] != 1 or type(stamp) is not int or stamp <= 0:
        raise ValueError("Invalid publication metadata")
    return stamp


def promote(source, raw, digest, *, clock=time.time, sleep=time.sleep):
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Downloaded artifact differs from the checked snapshot")
    stamp = generation(raw)
    ahead = stamp - clock()
    if 0 < ahead <= 5:
        sleep(ahead)
    if stamp > clock():
        raise ValueError("Future publication timestamp")
    parent = heads(source)
    base = {}
    if parent:
        previous = subprocess.run(["gh", "api", REPO + f"contents/{NAME}?ref={parent}",
                                   "-H", "Accept: application/vnd.github.raw+json"],
                                  check=True, stdout=subprocess.PIPE, timeout=45).stdout
        if generation(previous) >= stamp:
            raise ValueError("This snapshot would reuse or roll back the publication time")
        base["base_tree"] = api("GET", "git/commits/" + parent)["tree"]["sha"]
    # Create unreferenced Git objects first. Only the verified commit receives
    # the status required by the published branch ruleset.
    blob = api("POST", "git/blobs", content=base64.b64encode(raw).decode(), encoding="base64")
    tree = api("POST", "git/trees", tree=[{"path": NAME, "mode": "100644", "type": "blob",
                                           "sha": blob["sha"]}], **base)
    commit = api("POST", "git/commits", message=f"Publish v1 from {source}",
                 tree=tree["sha"], parents=[parent] if parent else [])["sha"]
    if heads(source) != parent:
        raise ValueError("Another publication won the race. Rebuild from current main.")
    api("POST", "statuses/" + commit, state="success", context="Catalog publication",
        description="Verified snapshot and source revision")
    if parent:
        api("PATCH", "git/refs/heads/published", sha=commit, force=False)
    else:
        api("POST", "git/refs", ref=BRANCH, sha=commit)
    message = f"Published {NAME} at {commit} from {source}, generated_at={stamp}"
    print(message)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print(message, file=summary)


if __name__ == "__main__":
    promote(os.environ["GITHUB_SHA"], Path("../snapshot", NAME).read_bytes(), os.environ["EXPECTED_DIGEST"])
