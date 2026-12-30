"""Fast-forward one verified snapshot without losing the sibling provider."""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

FILES = {"github": "catalog-v1.json", "itch": "itch-v1.json"}
KEYS = {"github": "repos", "itch": "itch"}
MAX_BYTES = 2 << 20
BRANCH = "refs/heads/published"
REPO = "repos/couchmix/catalog/"
STATUS = "Catalog publication"
STATUS_WAITS = (1, 2, 4, 8, 15)


def api(method, path, **fields):
    args = ["gh", "api", "--method", method, REPO + path]
    if fields:
        args += ["--input", "-"]
    result = subprocess.run(args, input=json.dumps(fields).encode() if fields else None,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45)
    if result.stderr:
        sys.stderr.write(result.stderr.decode("utf-8", errors="replace"))
        sys.stderr.flush()
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, args, output=result.stdout, stderr=result.stderr)
    return json.loads(result.stdout)


def error_text(exc):
    parts = []
    if exc.output:
        raw = exc.output.decode("utf-8", errors="replace") if isinstance(exc.output, bytes) else exc.output
        try:
            body = json.loads(raw)
        except ValueError:
            parts.append(raw)
        else:
            message = body.get("message") if isinstance(body, dict) else None
            parts.append(message if isinstance(message, str) else raw)
    if exc.stderr:
        parts.append(exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else exc.stderr)
    return "\n".join(parts)


def waiting_for_status(exc):
    return f'Required status check "{STATUS}" is expected' in error_text(exc)


def advance_ref(source, parent, commit, sleep):
    # GitHub can briefly reject a ref update before a newly posted commit status
    # is visible to the published branch ruleset.
    for attempt, delay in enumerate((0, *STATUS_WAITS)):
        if delay:
            sleep(delay)
        if heads(source) != parent:
            return False
        try:
            if parent:
                api("PATCH", "git/refs/heads/published", sha=commit, force=False)
            else:
                api("POST", "git/refs", ref=BRANCH, sha=commit)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            current = heads(source)
            if current == commit:
                return True
            if current != parent:
                return False
            if (isinstance(exc, subprocess.CalledProcessError)
                    and attempt < len(STATUS_WAITS)
                    and waiting_for_status(exc)):
                continue
            raise
        return True


def heads(source):
    refs = {r["ref"]: r["object"]["sha"] for branch in ("main", "published")
            for r in api("GET", "git/matching-refs/heads/" + branch)}
    if refs.get("refs/heads/main") != source:
        raise ValueError("Source is no longer the tip of main. Rebuild the current approvals.")
    return refs.get(BRANCH)


def sha(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{40}", value):
        raise ValueError("Expected a full object SHA")
    return value


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate publication metadata")
    return result


def generation(raw, provider):
    if provider not in KEYS or len(raw) > MAX_BYTES:
        raise ValueError("Invalid publication metadata")
    doc = json.loads(raw, object_pairs_hook=unique)
    key = KEYS[provider]
    stamp = doc.get("generated_at") if isinstance(doc, dict) else None
    if (type(stamp) is not int or not 0 < stamp < 2**63 or type(doc.get("version")) is not int
            or doc["version"] != 1 or doc.keys() != {"version", "generated_at", key}
            or not isinstance(doc.get(key), list)):
        raise ValueError("Invalid publication metadata")
    return stamp


def checked_base(parent, provider, stamp):
    if parent is None:
        return {}
    base = sha(api("GET", "git/commits/" + sha(parent))["tree"]["sha"])
    tree = api("GET", "git/trees/" + base)
    # Only a complete tree can confirm the very first publication of one file.
    # A missing response or an inaccessible old snapshot must fail closed.
    if tree.get("truncated") is not False or tree.get("sha") != base or not isinstance(tree.get("tree"), list):
        raise ValueError("Incomplete published tree")
    for entry in tree["tree"]:
        if entry["path"] != FILES[provider]:
            continue
        if (entry["type"] != "blob" or entry["mode"] != "100644"
                or type(entry.get("size")) is not int or not 0 <= entry["size"] <= MAX_BYTES):
            raise ValueError("Unexpected published file")
        blob = api("GET", "git/blobs/" + sha(entry["sha"]))
        if blob["encoding"] != "base64" or blob["sha"] != entry["sha"]:
            raise ValueError("Unexpected published blob")
        previous = base64.b64decode(blob["content"].replace("\n", ""), validate=True)
        if len(previous) != entry["size"]:
            raise ValueError("Unexpected published size")
        if generation(previous, provider) >= stamp:
            raise ValueError("This snapshot would reuse or roll back the publication time")
    return {"base_tree": base}


def promote(source, raw, digest, provider, *, clock=time.time, sleep=time.sleep):
    sha(source)
    if len(raw) > MAX_BYTES or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Downloaded artifact differs from the checked snapshot")
    stamp = generation(raw, provider)
    name = FILES[provider]
    ahead = stamp - clock()
    if 0 < ahead <= 5:
        sleep(ahead)
    if stamp > clock():
        raise ValueError("Future publication timestamp")

    blob = None
    for attempt in range(3):
        if attempt:
            sleep(attempt)
        parent = heads(source)
        base = checked_base(parent, provider, stamp)
        # Build unreferenced objects first. Only the verified commit receives
        # the status required by the published branch ruleset.
        if blob is None:
            blob = sha(api("POST", "git/blobs", content=base64.b64encode(raw).decode(), encoding="base64")["sha"])
        tree = api("POST", "git/trees", tree=[{"path": name, "mode": "100644", "type": "blob",
                                               "sha": blob}], **base)
        commit = api("POST", "git/commits", message=f"Publish {name} from {source}",
                     tree=sha(tree["sha"]), parents=[parent] if parent else [])["sha"]
        sha(commit)
        if heads(source) != parent:
            continue
        api("POST", "statuses/" + commit, state="success", context=STATUS,
            description="Verified snapshot and source revision")
        if advance_ref(source, parent, commit, sleep):
            break
    else:
        raise ValueError("Publication race. Rebuild from current main.")
    message = f"Published {name} at {commit} from {source}, generated_at={stamp}"
    print(message)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print(message, file=summary)


if __name__ == "__main__":
    provider = os.environ["PROVIDER"]
    path = Path("../snapshot", FILES[provider])
    promote(os.environ["GITHUB_SHA"], path.read_bytes(), os.environ["EXPECTED_DIGEST"], provider)
