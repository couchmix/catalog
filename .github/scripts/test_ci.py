"""Offline tests for CI. Never check out a PR, create a commit or use the network."""

import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import check
import promote
import metadata
from metadata import ActionsSource
from library import catalog


BASE, MERGE, BLOB = "a" * 40, "b" * 40, "c" * 40
PARENTS = json.dumps({"parents": [{"sha": BASE}, {"sha": BLOB}]}).encode()
APPROVAL = {"repo": "alice/arcade", "repo_id": 918273645, "owner_id": 123456,
            "games": {"pong": {"support": True}, "snake": {}}}
KEEP = {"path": "repos/.gitkeep", "type": "blob", "mode": "100644", "size": 0, "sha": "d" * 40}
ITCH_KEEP = dict(KEEP, path="itch/.gitkeep")
ITCH = {"game_id": 123456, "project": "alice/star-hop", "slug": "star-hop", "players": 2,
        "description": "A two-player planetary platformer."}
ITCH_ITEM = dict(ITCH_KEEP, path="itch/123456.json", sha=BLOB, size=len(json.dumps(ITCH)))
ITEM = dict(KEEP, path="repos/alice--arcade.json", sha=BLOB, size=len(json.dumps(APPROVAL)))


def tree(*files):
    return json.dumps({"truncated": False, "tree": [KEEP, ITCH_KEEP, *files]}).encode()


def blob(approval):
    content = base64.encodebytes(json.dumps(approval).encode()).decode()
    return json.dumps({"sha": BLOB, "encoding": "base64", "content": content}).encode()


# Run shared tests in both jobs. Local discovery runs both providers by default.
@unittest.skipIf(os.environ.get("PROVIDER") == "itch", "GitHub publishing job")
class Validation(unittest.TestCase):
    def setUp(self):
        self.source = Mock()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repos = self.root / "repos"
        self.itch = self.root / "itch"
        for directory in (self.repos, self.itch):
            directory.mkdir()
            (directory / ".gitkeep").touch()
        self.probe = self.enterContext(patch.object(check, "probe"))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def test_only_new_games_require_live_inspection(self):
        self.source.read.side_effect = [PARENTS, tree(), tree(ITEM), blob(APPROVAL)]
        with patch.object(check.publish, "inspect") as inspect, patch.object(check, "itch_tools") as itch:
            check.review(self.source, self.root, BASE, MERGE)
            inspect.assert_called_once_with(self.source, APPROVAL, review=True)
            itch.assert_not_called()
        self.assertFalse((self.repos / "alice--arcade.json").exists())
        (self.repos / "alice--arcade.json").write_text(json.dumps(APPROVAL))
        self.source.read.side_effect = [PARENTS, tree(ITEM), tree(), PARENTS, tree(dict(ITEM, sha=BASE)), tree(ITEM),
                                        blob(dict(APPROVAL, games={"pong": {}}))]
        check.review(self.source, self.root, BASE, MERGE)
        check.review(self.source, self.root, BASE, MERGE)
        self.source.repository.assert_not_called()

    def test_untrusted_tree_rejected_before_fetching_blobs(self):
        for invalid in [b'{"truncated":false,"tree":[]}',
                        json.dumps({"truncated":False, "tree":[dict(KEEP, size=1)]}).encode(),
                        tree(dict(ITEM, mode="100755")), tree(dict(ITEM, mode="120000")), tree(dict(ITEM, size=65537)),
                        tree(dict(ITEM, type="commit")), tree(dict(ITEM, path="repos/../oops.json")),
                        tree(dict(ITEM, path="repos/more", type="tree")),
                        tree(ITEM, dict(ITEM, path=".github/workflows/publish.yml")),
                        b'{"truncated":true,"tree":[]}']:
            self.source.read.side_effect = [PARENTS, tree(), invalid]
            with self.assertRaises(ValueError):
                check.review(self.source, self.root, BASE, MERGE)

    def test_invalid_proposal_and_metadata_escaping(self):
        self.source.read.side_effect = [PARENTS, tree(), tree(ITEM), blob(dict(APPROVAL, support=True))]
        with self.assertRaises(ValueError):
            check.review(self.source, self.root, BASE, MERGE)
        summary = self.repos / "summary"

        def report(*args):
            check.publish.report("</pre><script>\n::warning::injection")

        with patch.dict("os.environ", GITHUB_SHA=MERGE, BASE_SHA=BASE, GITHUB_STEP_SUMMARY=str(summary)), \
                patch.object(check, "review", report):
            self.assertEqual(check.main("review"), 0)
        self.assertIn("&lt;script&gt;", summary.read_text())
        self.assertNotIn("\n::warning::", summary.read_text())

    def test_merge_parent_mismatch(self):
        self.source.read.return_value = PARENTS
        with self.assertRaisesRegex(ValueError, "merge base"):
            check.review(self.source, self.root, BLOB, MERGE)

    def test_transport_outage_cannot_publish_an_accidental_empty_catalog(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "snapshot"
            (self.repos / "alice--arcade.json").write_text(json.dumps(APPROVAL))
            self.source.repository.side_effect = TimeoutError
            with self.assertRaises(TimeoutError):
                check.generate(self.source, self.repos, output)
            self.assertFalse(output.exists())

    def test_empty_catalog(self):
        output = self.repos / "output"
        check.generate(self.source, self.repos, output)
        self.assertEqual(json.loads(output.read_bytes())["repos"], [])
        self.source.repository.assert_not_called()

    def test_pre_itch_launcher_can_still_publish_github_withdrawals(self):
        missing = dict.fromkeys(("publish_itch", "library.itch", "library.itch_catalog"))
        output = self.root / "output"
        with contextlib.chdir(self.root), patch.dict(sys.modules, missing), \
                patch.dict(os.environ, GITHUB_OUTPUT=str(output)):
            (self.repos / "alice--arcade.json").write_text(json.dumps(APPROVAL))
            self.source.read.side_effect = [PARENTS, tree(ITEM), tree(), PARENTS, tree(), tree(ITCH_ITEM)]
            check.review(self.source, self.root, BASE, MERGE)
            (self.repos / "alice--arcade.json").unlink()
            sibling = Path("itch-v1.json")
            sibling.write_bytes(b"previous")
            check.build("github")
            raw = Path("catalog-v1.json").read_bytes()
            self.assertEqual(json.loads(raw)["repos"], [])
            lines = f"filename=catalog-v1.json\ndigest={hashlib.sha256(raw).hexdigest()}\n"
            self.assertEqual(output.read_text(), lines)
            with self.assertRaisesRegex(RuntimeError, "launcher-revision"):
                check.review(self.source, self.root, BASE, MERGE)
            with self.assertRaisesRegex(RuntimeError, "launcher-revision"):
                check.build("itch")
            self.assertEqual(sibling.read_bytes(), b"previous")
            self.assertEqual(output.read_text(), lines)


@unittest.skipIf(os.environ.get("PROVIDER") == "itch", "GitHub publishing job")
class Metadata(unittest.TestCase):
    def setUp(self):
        self.logs = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.source = ActionsSource()
        self.core = {"fullDatabaseId": "13", "owner": {"databaseId": 22}}
        self.link = {"platform": "CUSTOM", "url": "https://support.alice.example/tip"}

    def partial(self, *path, kind="FORBIDDEN"):
        node = dict(self.core, fullDatabaseId="99", fundingLinks=[self.link])
        return json.dumps({"errors": [{"type": kind, "path": list(path), "message": "do not log this"}],
                           "data": {"repository": node}})

    def test_repository_funding_in_one_request(self):
        for links, expected in [([self.link], self.link), ([], None),
                                ([{"platform": "GITHUB", "url": "https://github.com/bob"}],
                                 {"platform": "GITHUB", "url": "https://github.com/sponsors/bob"})]:
            node = dict(self.core, fundingLinks=links)
            self.source.read = Mock(return_value=json.dumps({"data": {"repository": node}}))
            result, ids = self.source.repository("alice/arcade")
            self.assertEqual(ids, {"repo_id": 13, "owner_id": 22})
            self.assertEqual(catalog.funding_for(result), expected)
            self.source.read.assert_called_once()
            query = json.loads(self.source.read.call_args.kwargs["payload"])["query"]
            self.assertIn("fundingLinks", query)
            self.assertNotIn("Sponsorable", query)

    def test_denied_funding_retries_once_without_partial_data(self):
        denied = self.partial("repository", "fundingLinks")
        retry_node = dict(self.core, fundingLinks=[self.link])
        self.source.read = Mock(side_effect=[denied, json.dumps({"data": {"repository": retry_node}})])
        result, ids = self.source.repository("alice/arcade")
        self.assertEqual(ids, {"repo_id": 13, "owner_id": 22})
        self.assertNotIn("fundingLinks", result)
        self.assertIsNone(catalog.funding_for(result))
        self.assertEqual(self.source.read.call_count, 2)
        retry = json.loads(self.source.read.call_args.kwargs["payload"])
        self.assertNotIn("fundingLinks", retry["query"])
        self.assertEqual(retry["variables"], {"owner": "alice", "repo": "arcade"})
        self.assertIn("FORBIDDEN", self.logs.getvalue())
        self.assertIn("fundingLinks", self.logs.getvalue())
        self.assertNotIn("do not log this", self.logs.getvalue())
        self.source.read = Mock(return_value=denied)
        with self.assertRaises(ValueError):
            self.source.repository("alice/arcade")
        self.assertEqual(self.source.read.call_count, 2)

    def test_no_downgrade_on_transport_or_unrelated_errors(self):
        mixed = json.loads(self.partial("repository", "fundingLinks"))
        mixed["errors"].append({"type": "FORBIDDEN", "path": ["repository", "owner"]})
        for body in ("{", self.partial("repository", "fullDatabaseId"), json.dumps(mixed),
                     json.dumps(dict(mixed, errors={})), json.dumps(dict(mixed, errors=None)),
                     json.dumps(dict(mixed, errors=["bad"])),
                     self.partial("repository", kind="NOT_FOUND"),
                     self.partial("repository", "fundingLinks", kind="RATE_LIMITED")):
            self.source.read = Mock(return_value=body)
            with self.assertRaises(ValueError):
                self.source.repository("alice/arcade")
            self.source.read.assert_called_once()
        self.source.read = Mock(return_value=self.partial("repository", "fundingLinks"))
        with self.assertRaises(ValueError):
            self.source.query("query { repository { fundingLinks { platform url } } }")
        self.source.read.assert_called_once()

    def test_probe_stops_publication_if_funding_is_denied(self):
        denied = self.partial("repository", "fundingLinks", 0, "url")
        metadata_only = json.dumps({"data": {"repository": self.core}})
        with patch.dict("os.environ", GITHUB_EVENT_NAME="schedule"), \
                patch.object(ActionsSource, "read", side_effect=[denied, metadata_only]) as read:
            with self.assertRaisesRegex(ValueError, "funding links"):
                metadata.probe()
        self.assertEqual(read.call_count, 2)

    def test_probe(self):
        out = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        source = self.enterContext(patch.object(metadata, "ActionsSource")).return_value
        source.repository.return_value = ({"fundingLinks": []}, {})
        with patch.dict("os.environ", GITHUB_EVENT_NAME="schedule"):
            metadata.probe()
        source.repository.assert_called_once_with("couchmix/couchmix")
        self.assertIn("0 funding links", out.getvalue())
        source.repository.reset_mock()
        github = {"platform": "GITHUB", "url": "https://github.com/bob"}
        source.repository.return_value = ({"fundingLinks": [self.link, github]}, {})
        with patch.dict("os.environ", GITHUB_EVENT_NAME="workflow_dispatch"):
            metadata.probe()
        self.assertIn("Explicit GitHub Sponsors link: True", out.getvalue())
        self.assertEqual(source.repository.call_count, 2)
        source.repository.assert_called_with("sindresorhus/is")
        source.repository.return_value = (self.core, {})
        with patch.dict("os.environ", GITHUB_EVENT_NAME="schedule"), self.assertRaisesRegex(ValueError, "funding links"):
            metadata.probe()


@unittest.skipIf(os.environ.get("PROVIDER") == "github", "itch.io publishing job")
class ItchValidation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.enterContext(contextlib.chdir(self.root))
        self.output = self.root / "output"
        self.enterContext(patch.dict(os.environ, GITHUB_OUTPUT=str(self.output),
                                     GITHUB_STEP_SUMMARY=str(self.root / "summary")))
        for directory in ("repos", "itch"):
            Path(directory).mkdir()
            Path(directory, ".gitkeep").touch()
        self.listing = Path(ITCH_ITEM["path"])
        self.source = Mock()
        _, itch, _ = check.itch_tools()
        self.public = self.enterContext(patch.object(itch, "Source")).return_value
        self.public.resolve.return_value = dict(ITCH, title="Star Hop", price="$4.99")
        self.public.channels.return_value = {"couchmix-web": "v1.0.0"}
        self.probe = self.enterContext(patch.object(check, "probe"))

    def test_only_this_project_is_checked(self):
        self.source.read.side_effect = [PARENTS, tree(ITEM), tree(ITEM, ITCH_ITEM), blob(ITCH)]
        check.review(self.source, self.root, BASE, MERGE)
        self.public.resolve.assert_called_once_with("alice/star-hop")
        self.public.channels.assert_called_once_with(123456)
        self.source.repository.assert_not_called()
        self.listing.write_text(json.dumps(ITCH))
        self.source.read.side_effect = [PARENTS, tree(dict(ITCH_ITEM, sha=BASE)), tree(ITCH_ITEM),
                                        blob(dict(ITCH, project="bob/star-hop"))]
        with self.assertRaises(ValueError):
            check.review(self.source, self.root, BASE, MERGE)
        self.assertEqual(self.public.resolve.call_count, 2)

    def test_offline_deletion(self):
        self.listing.write_text(json.dumps(ITCH))
        self.source.read.side_effect = [PARENTS, tree(ITCH_ITEM), tree()]
        check.review(self.source, self.root, BASE, MERGE)
        self.assertFalse(self.public.mock_calls)
        self.source.repository.assert_not_called()

    def test_itch_tree_safety_and_infrastructure_separation(self):
        for invalid in (tree(dict(ITCH_ITEM, mode="120000")), tree(dict(ITCH_ITEM, mode="100755")),
                        tree(dict(ITCH_ITEM, size=65537)), tree(dict(ITCH_ITEM, type="tree")),
                        tree(dict(ITCH_ITEM, path="itch/../42.json")), tree(dict(ITCH_ITEM, path="itch/001.json")),
                        tree(dict(ITCH_ITEM, path="itch/sub/42.json")), tree(ITCH_ITEM, dict(ITEM, path="README.md")),
                        json.dumps({"truncated": False, "tree": [KEEP]}).encode(),
                        json.dumps({"truncated": False, "tree": [KEEP, dict(ITCH_KEEP, size=1)]}).encode()):
            self.source.read.side_effect = [PARENTS, tree(), invalid]
            with self.assertRaises(ValueError):
                check.review(self.source, self.root, BASE, MERGE)
        self.assertFalse(self.public.mock_calls)

    def test_mixed_providers_gitlink_and_duplicate_project_fail_offline(self):
        gitlink = dict(ITCH_KEEP, type="commit", mode="160000")
        del gitlink["size"]
        for bad in [tree(ITEM, ITCH_ITEM), json.dumps({"truncated": False, "tree": [KEEP, gitlink]}).encode()]:
            self.source.read.side_effect = [PARENTS, tree(), bad]
            with self.assertRaises(ValueError):
                check.review(self.source, self.root, BASE, MERGE)
        self.listing.write_text(json.dumps(ITCH))
        duplicate = dict(ITCH_ITEM, path="itch/123457.json")
        self.source.read.side_effect = [PARENTS, tree(ITCH_ITEM), tree(ITCH_ITEM, duplicate),
                                        blob(dict(ITCH, game_id=123457))]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            check.review(self.source, self.root, BASE, MERGE)
        self.assertFalse(self.public.mock_calls)

    def test_empty_itch_catalog_skips_probes(self):
        self.probe.side_effect = TimeoutError
        self.public.resolve.side_effect = TimeoutError
        with patch.dict(os.environ, GITHUB_SHA=BASE, PROVIDER="itch"):
            self.assertEqual(check.main("generate"), 0)
        raw = Path("itch-v1.json").read_bytes()
        self.assertEqual(json.loads(raw)["itch"], [])
        self.assertEqual(self.output.read_text(), f"filename=itch-v1.json\ndigest={hashlib.sha256(raw).hexdigest()}\n")
        self.probe.assert_not_called()
        self.assertFalse(self.public.mock_calls)

    def test_independent_provider_outages(self):
        self.listing.write_text(json.dumps(ITCH))
        Path(ITEM["path"]).write_text(json.dumps(APPROVAL))
        self.probe.side_effect = TimeoutError
        check.build("itch")
        file = Path("itch-v1.json")
        current = file.read_bytes()
        self.assertEqual(json.loads(current)["itch"][0]["title"], "Star Hop")
        self.assertNotIn("price", json.loads(current)["itch"][0])
        self.public.resolve.side_effect = TimeoutError
        with self.assertRaises(ValueError):
            check.build("itch")
        self.assertEqual(current, file.read_bytes())
        self.assertFalse(Path("catalog-v1.json").exists())
        self.probe.assert_not_called()
        self.listing.unlink()
        check.build("itch")
        self.assertEqual(json.loads(file.read_bytes())["itch"], [])


class Promotion(unittest.TestCase):
    def setUp(self):
        self.real_api = promote.api
        self.api = self.enterContext(patch.object(promote, "api", side_effect=self.request))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.dict("os.environ", GITHUB_STEP_SUMMARY="/dev/null"))
        self.tip, self.parent = BASE, None
        self.tree = {}
        self.truncated = False
        self.provider = "github"
        self.previous = 99

    def request(self, method, path, **fields):
        if path == "git/matching-refs/heads/main":
            return [{"ref": "refs/heads/main", "object": {"sha": self.tip}}]
        if path == "git/matching-refs/heads/published":
            refs = [{"ref": "refs/heads/published-other", "object": {"sha": BLOB}}]
            if self.parent:
                refs.append({"ref": promote.BRANCH, "object": {"sha": self.parent}})
            return refs
        if path.startswith("git/commits/"):
            return {"tree": {"sha": path.rsplit("/", 1)[-1]}}
        if path.startswith("git/trees/"):
            return {"sha": self.parent, "truncated": self.truncated,
                    "tree": [{"path": name, "type": "blob", "mode": "100644", "sha": sha,
                              "size": len(self.snapshot(self.previous))}
                             for name, sha in self.tree.items()]}
        if path.startswith("git/blobs/"):
            return {"sha": path.rsplit("/", 1)[-1], "encoding": "base64",
                    "content": base64.b64encode(self.snapshot(self.previous)).decode()}
        return {"sha": BLOB}

    def snapshot(self, stamp):
        key = "repos" if self.provider == "github" else "itch"
        return json.dumps({"generated_at": stamp, "version": 1, key: []}).encode()

    def invoke(self, **kwargs):
        raw = self.snapshot(100)
        promote.promote(BASE, raw, hashlib.sha256(raw).hexdigest(), self.provider, **kwargs)

    def test_first_and_following_publications(self):
        self.invoke()
        self.api.assert_called_with("POST", "git/refs", ref=promote.BRANCH, sha=BLOB)
        status = next(c for c in self.api.call_args_list if c.args[1] == "statuses/" + BLOB)
        self.assertEqual(status.kwargs["context"], "Catalog publication")
        self.parent = MERGE
        self.tree = {"catalog-v1.json": BLOB}
        self.invoke()
        self.api.assert_called_with("PATCH", "git/refs/heads/published", sha=BLOB, force=False)

    def test_first_itch_file_preserves_sibling_and_requires_complete_tree(self):
        self.provider = "itch"
        self.parent = MERGE
        self.tree = {"catalog-v1.json": BLOB}
        self.truncated = True
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.invoke()
        self.assertFalse(any(c.args[0] != "GET" for c in self.api.call_args_list))
        self.truncated = False
        self.invoke()
        calls = self.api.call_args_list
        self.assertFalse(any(c.args[1].startswith("git/blobs/") for c in calls))
        create = next(c for c in calls if c.args[1] == "git/trees")
        self.assertEqual(create.kwargs["base_tree"], MERGE)
        self.assertEqual([entry["path"] for entry in create.kwargs["tree"]], ["itch-v1.json"])
        self.tree["itch-v1.json"] = BASE
        self.previous = 100
        with self.assertRaisesRegex(ValueError, "roll back"):
            self.invoke()

    def test_sibling_wins_retry_rechecks_parent_before_fast_forward(self):
        self.provider = "itch"
        self.parent = MERGE
        sibling = "e" * 40

        def concurrent(method, path, **fields):
            if path == "git/refs/heads/published" and self.parent == MERGE:
                self.parent = sibling
                self.tree = {"catalog-v1.json": BLOB}
                raise subprocess.CalledProcessError(1, "gh")
            return self.request(method, path, **fields)

        self.api.side_effect = concurrent
        sleep = Mock()
        self.invoke(sleep=sleep)
        self.assertEqual([c.kwargs["base_tree"] for c in self.api.call_args_list if c.args[1] == "git/trees"],
                         [MERGE, sibling])
        self.api.assert_called_with("PATCH", "git/refs/heads/published", sha=BLOB, force=False)
        sleep.assert_called_once_with(1)

    def test_skew_and_bounded_retries(self):
        with self.assertRaisesRegex(ValueError, "metadata"):
            promote.generation(b'{"generated_at":100,"version":true,"repos":[]}', "github")
        with self.assertRaisesRegex(ValueError, "Future"):
            self.invoke(clock=lambda: 90)
        self.api.assert_not_called()
        sleep = Mock()
        with patch.object(promote, "heads", side_effect=[None, BLOB] * 3), self.assertRaisesRegex(ValueError, "race"):
            self.invoke(clock=Mock(side_effect=[99, 100]), sleep=sleep)
        self.assertEqual([c.args for c in sleep.call_args_list], [(1,), (1,), (2,)])
        self.assertFalse(any(c.args[1].startswith(("git/refs", "statuses/")) for c in self.api.call_args_list))

    def test_first_publish_race_and_same_provider_rollback(self):
        def rival(method, path, **fields):
            if path == "git/refs":
                self.parent = MERGE
                self.tree = {"itch-v1.json": BLOB}
                raise subprocess.CalledProcessError(1, "gh")
            if method == "PATCH":
                self.parent = "e" * 40
                self.tree["catalog-v1.json"] = BASE
                self.previous = 101
                raise subprocess.CalledProcessError(1, "gh")
            return self.request(method, path, **fields)

        self.api.side_effect = rival
        with self.assertRaisesRegex(ValueError, "roll back"):
            self.invoke(sleep=Mock())
        trees = [c.kwargs.get("base_tree") for c in self.api.call_args_list if c.args[1] == "git/trees"]
        self.assertEqual(trees, [None, MERGE])
        self.assertEqual(sum(c.args[1] == "git/blobs" for c in self.api.call_args_list), 1)

    def test_timeout_checks_whether_the_ref_was_written(self):
        def timeout(method, path, **fields):
            if path == "git/refs":
                if success:
                    self.parent = fields["sha"]
                raise subprocess.TimeoutExpired("gh", 45)
            return self.request(method, path, **fields)

        self.api.side_effect = timeout
        success = False
        with self.assertRaises(subprocess.TimeoutExpired):
            self.invoke()
        success = True
        self.invoke()

    def test_corrupt_provider_metadata_and_previous_tree(self):
        for data, provider in [(b'{"version":1,"repos":[],"itch":[],"generated_at":1}', "github"),
                               (b'{"version":1,"repos":[],"repos":[],"generated_at":1}', "github"),
                               (self.snapshot(1), "unknown")]:
            with self.assertRaises(ValueError):
                promote.generation(data, provider)
        self.parent, self.tree = MERGE, {"catalog-v1.json": BLOB}
        for change in ({"mode": "100755"}, {"type": "commit"}, {"size": -1},
                       {"size": promote.MAX_BYTES + 1}, {"sha": "invalid"}):
            def corrupt(method, path, **fields):
                data = self.request(method, path, **fields)
                if path.startswith("git/trees/"):
                    data["tree"][0].update(change)
                return data
            self.api.side_effect = corrupt
            with self.assertRaises(ValueError):
                self.invoke()

    def test_wrong_artifact_rollback_and_superseded_source(self):
        raw = self.snapshot(100)
        with self.assertRaisesRegex(ValueError, "artifact"):
            promote.promote(BASE, raw, "", "github")
        with self.assertRaisesRegex(ValueError, "metadata"):
            promote.promote(BASE, raw, hashlib.sha256(raw).hexdigest(), "itch")
        self.api.assert_not_called()
        self.parent = MERGE
        self.tree = {"catalog-v1.json": BLOB}
        for self.previous in (100, 101):
            with self.assertRaisesRegex(ValueError, "roll back"):
                self.invoke()
        self.previous = 99

        def advance_main(method, path, **fields):
            if path.startswith("statuses/"):
                self.tip = BLOB
            return self.request(method, path, **fields)

        self.api.side_effect = advance_main
        with self.assertRaisesRegex(ValueError, "tip of main"):
            self.invoke()
        self.assertFalse(any(c.args[1].startswith("git/refs") for c in self.api.call_args_list))

    def test_retries_ref_update_while_required_status_propagates(self):
        self.provider = "itch"
        self.parent = MERGE
        self.tree = {"catalog-v1.json": BLOB}
        body = json.dumps({
            "message": 'Repository rule violations found\n\nRequired status check "Catalog publication" is expected.\n',
            "status": "422",
        }).encode()
        stderr = (b'gh: Repository rule violations found\n\n'
                  b'Required status check "Catalog publication" is expected.\n\n (HTTP 422)\n')
        failures = [
            subprocess.CalledProcessError(1, "gh", output=body),
            subprocess.CalledProcessError(1, "gh", stderr=stderr),
        ]

        def lagging(method, path, **fields):
            if path == "git/refs/heads/published" and failures:
                raise failures.pop(0)
            return self.request(method, path, **fields)

        self.api.side_effect = lagging
        sleep = Mock()
        self.invoke(sleep=sleep)
        self.assertEqual([c.args for c in sleep.call_args_list], [(1,), (2,)])
        calls = [c.args[:2] for c in self.api.call_args_list]
        self.assertEqual(calls.count(("POST", "git/blobs")), 1)
        self.assertEqual(calls.count(("POST", "git/trees")), 1)
        self.assertEqual(calls.count(("POST", "git/commits")), 1)
        self.assertEqual(calls.count(("POST", "statuses/" + BLOB)), 1)
        self.assertEqual(calls.count(("PATCH", "git/refs/heads/published")), 3)

        self.api.reset_mock()
        self.parent = None
        self.tree = {}
        first_fail = [subprocess.CalledProcessError(1, "gh", output=body, stderr=stderr)]

        def lagging_create(method, path, **fields):
            if path == "git/refs" and first_fail:
                raise first_fail.pop(0)
            return self.request(method, path, **fields)

        self.api.side_effect = lagging_create
        sleep = Mock()
        self.invoke(sleep=sleep)
        self.assertEqual([c.args for c in sleep.call_args_list], [(1,)])
        self.assertEqual(sum(c.args[:2] == ("POST", "git/refs") for c in self.api.call_args_list), 2)

    def test_status_propagation_retry_respects_races_errors_and_bounds(self):
        self.provider = "itch"
        self.parent = MERGE
        sibling = "e" * 40
        pending = subprocess.CalledProcessError(
            1, "gh", stderr=b'gh: Repository rule violations found\n\n'
                            b'Required status check "Catalog publication" is expected.\n\n (HTTP 422)\n')

        def sibling_during_wait(method, path, **fields):
            if path == "git/refs/heads/published" and self.parent == MERGE:
                raise pending
            return self.request(method, path, **fields)

        def advance_published(delay):
            if self.parent == MERGE:
                self.parent = sibling
                self.tree = {"catalog-v1.json": BLOB}

        self.api.side_effect = sibling_during_wait
        sleep = Mock(side_effect=advance_published)
        self.invoke(sleep=sleep)
        self.assertEqual([c.kwargs["base_tree"] for c in self.api.call_args_list if c.args[1] == "git/trees"],
                         [MERGE, sibling])
        self.assertEqual([c.args for c in sleep.call_args_list], [(1,), (1,)])

        self.api.reset_mock()
        self.parent = MERGE
        self.tree = {}
        self.api.side_effect = sibling_during_wait
        sleep = Mock(side_effect=lambda _: setattr(self, "tip", BLOB))
        with self.assertRaisesRegex(ValueError, "tip of main"):
            self.invoke(sleep=sleep)
        self.assertEqual(sum(c.args[1] == "git/refs/heads/published" for c in self.api.call_args_list), 1)

        self.tip = BASE
        self.api.reset_mock()
        other = subprocess.CalledProcessError(
            1, "gh", stderr=b'gh: Required status check "Other check" is expected. (HTTP 422)\n')
        for error in (other, subprocess.CalledProcessError(1, "gh")):
            def fail_once(method, path, _error=error, **fields):
                if path == "git/refs/heads/published":
                    raise _error
                return self.request(method, path, **fields)

            self.api.side_effect = fail_once
            sleep = Mock()
            with self.assertRaises(subprocess.CalledProcessError):
                self.invoke(sleep=sleep)
            sleep.assert_not_called()

        self.api.reset_mock()
        self.api.side_effect = sibling_during_wait
        sleep = Mock()
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke(sleep=sleep)
        self.assertEqual([c.args for c in sleep.call_args_list], [(delay,) for delay in promote.STATUS_WAITS])
        self.assertEqual(sum(c.args[1] == "git/refs/heads/published" for c in self.api.call_args_list),
                         len(promote.STATUS_WAITS) + 1)

    def test_api_forwards_stderr_and_preserves_error_details(self):
        body = json.dumps({
            "message": 'Repository rule violations found\n\nRequired status check "Catalog publication" is expected.\n',
            "status": "422",
        }).encode()
        stderr = (b'gh: Repository rule violations found\n\n'
                  b'Required status check "Catalog publication" is expected.\n\n (HTTP 422)\n')
        completed = subprocess.CompletedProcess(["gh"], 1, stdout=body, stderr=stderr)
        captured = io.StringIO()
        with patch.object(promote.subprocess, "run", return_value=completed), contextlib.redirect_stderr(captured):
            with self.assertRaises(subprocess.CalledProcessError) as ctx:
                self.real_api("PATCH", "git/refs/heads/published", sha=BLOB, force=False)
        self.assertEqual(captured.getvalue(), stderr.decode())
        self.assertEqual(ctx.exception.output, body)
        self.assertEqual(ctx.exception.stderr, stderr)
        self.assertTrue(promote.waiting_for_status(ctx.exception))
        ok = subprocess.CompletedProcess(["gh"], 0, stdout=b'{"sha":"' + BLOB.encode() + b'"}', stderr=b"")
        with patch.object(promote.subprocess, "run", return_value=ok):
            self.assertEqual(self.real_api("GET", "git/commits/" + BLOB), {"sha": BLOB})
