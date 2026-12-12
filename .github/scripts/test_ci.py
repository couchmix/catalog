"""Offline tests for CI. Never check out a PR, create a commit or use the network."""

import base64
import contextlib
import hashlib
import io
import json
from pathlib import Path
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
ITEM = dict(KEEP, path="repos/alice--arcade.json", sha=BLOB, size=len(json.dumps(APPROVAL)))


def tree(*files):
    return json.dumps({"truncated": False, "tree": [KEEP, *files]}).encode()


def blob(approval):
    content = base64.encodebytes(json.dumps(approval).encode()).decode()
    return json.dumps({"sha": BLOB, "encoding": "base64", "content": content}).encode()


class Validation(unittest.TestCase):
    def setUp(self):
        self.source = Mock()
        self.repos = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.repos / ".gitkeep").touch()
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def test_only_new_games_require_live_inspection(self):
        self.source.read.side_effect = [PARENTS, tree(), tree(ITEM), blob(APPROVAL)]
        with patch.object(check.publish, "inspect") as inspect:
            check.review(self.source, self.repos, BASE, MERGE)
            inspect.assert_called_once_with(self.source, APPROVAL, review=True)
        self.assertFalse((self.repos / "alice--arcade.json").exists())
        (self.repos / "alice--arcade.json").write_text(json.dumps(APPROVAL))
        self.source.read.side_effect = [PARENTS, tree(ITEM), tree(), PARENTS, tree(dict(ITEM, sha=BASE)), tree(ITEM),
                                        blob(dict(APPROVAL, games={"pong": {}}))]
        check.review(self.source, self.repos, BASE, MERGE)
        check.review(self.source, self.repos, BASE, MERGE)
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
                check.review(self.source, self.repos, BASE, MERGE)

    def test_invalid_proposal_and_metadata_escaping(self):
        self.source.read.side_effect = [PARENTS, tree(), tree(ITEM), blob(dict(APPROVAL, support=True))]
        with self.assertRaises(ValueError):
            check.review(self.source, self.repos, BASE, MERGE)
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
            check.review(self.source, self.repos, BLOB, MERGE)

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
        source.repository.assert_called_once_with("couchmix/couchmix-launcher")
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


class Promotion(unittest.TestCase):
    def setUp(self):
        self.api = self.enterContext(patch.object(promote, "api"))
        self.get = self.enterContext(patch.object(promote.subprocess, "run"))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.raw = b'{"generated_at":100,"version":1,"repos":[]}'
        self.digest = hashlib.sha256(self.raw).hexdigest()

    def invoke(self, parent=None, *, previous=99, tip=BASE):
        tips = iter([BASE, tip])

        def api(method, path, **fields):
            if path == "git/matching-refs/heads/main":
                return [{"ref": "refs/heads/main", "object": {"sha": next(tips)}}]
            if path == "git/matching-refs/heads/published":
                refs = [{"ref": "refs/heads/published-other", "object": {"sha": BLOB}}]
                if parent:
                    refs.append({"ref": promote.BRANCH, "object": {"sha": parent}})
                return refs
            if path.startswith("git/commits/"):
                return {"tree": {"sha": BASE}}
            return {"sha": BLOB}

        self.api.side_effect = api
        self.get.return_value.stdout = json.dumps({"generated_at": previous, "version": 1, "repos": []}).encode()
        promote.promote(BASE, self.raw, self.digest)

    def test_first_and_following_publications(self):
        self.invoke()
        self.api.assert_called_with("POST", "git/refs", ref=promote.BRANCH, sha=BLOB)
        self.assertEqual(self.api.call_args_list[-2].args, ("POST", "statuses/" + BLOB))
        self.assertEqual(self.api.call_args_list[-2].kwargs["context"], "Catalog publication")
        self.invoke(MERGE)
        self.api.assert_called_with("PATCH", "git/refs/heads/published", sha=BLOB, force=False)

    def test_clock_skew_versions_and_concurrent_publication(self):
        with self.assertRaisesRegex(ValueError, "metadata"):
            promote.generation(b'{"generated_at":100,"version":true}')
        with self.assertRaisesRegex(ValueError, "Future"):
            promote.promote(BASE, self.raw, self.digest, clock=lambda: 90)
        self.api.assert_not_called()
        self.api.return_value = {"sha": BLOB}
        sleep = Mock()
        with patch.object(promote, "heads", side_effect=[None, BLOB]), self.assertRaisesRegex(ValueError, "race"):
            promote.promote(BASE, self.raw, self.digest, clock=Mock(side_effect=[99, 100]), sleep=sleep)
        sleep.assert_called_once_with(1)
        self.assertFalse(any(c.args[1].startswith(("git/refs", "statuses/")) for c in self.api.call_args_list))

    def test_changed_artifact_old_generation_and_superseded_source(self):
        with self.assertRaisesRegex(ValueError, "artifact"):
            promote.promote(BASE, self.raw, "")
        self.api.assert_not_called()
        for stamp in (100, 101):
            with self.assertRaisesRegex(ValueError, "roll back"):
                self.invoke(MERGE, previous=stamp)
        with self.assertRaisesRegex(ValueError, "tip of main"):
            self.invoke(MERGE, tip=BLOB)
        self.assertFalse(any(c.args[1].startswith(("git/refs", "statuses/")) for c in self.api.call_args_list))
