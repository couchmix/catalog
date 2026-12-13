# Maintaining the Couchmix catalog

## Review a submission

Check every proposed listing, including free games.

### GitHub

Require an active public
repository with a valid manifest, a compatible published build and clear
attribution. The **Review catalog changes** summary shows the change, original
project URL, fork status, game titles, release tags, architectures and cover
checks. Ask for missing artwork when practical. For support requests, inspect
the funding candidates and chosen destination. A GitHub Sponsors link
points to the beneficiary named in the repository's funding links. Check
that the page works and the named party is authorized to collect support.
The workflow does not verify the Sponsors listing or infer a beneficiary
from repository ownership.

Check the project's history and upstream even when GitHub reports no fork.
A copied project can live in an independent repository. For ports, verify
attribution and permission. Leave support off unless the original author or
an authorized publisher is established. For a credible dispute, withdraw
support or delist promptly while investigating. Changes only removing
approvals work even when the upstream project has disappeared.

For a rename, verify both IDs and update the path and filename. Require fresh
review after an ownership transfer or replacement. Approval never applies to
other slugs or forks. Look at the changed files before merging and keep
infrastructure changes separate from listings.

### itch.io

Check the project address, numeric game ID, manifest slug and public
declarations. The summary shows the verified project URL and the current
versioned channels. Require a compatible full game. Check that demo and
full uploads use the intended access settings, share compatible saves and
accurately represent both editions. Public metadata alone cannot establish
project control or verify the contents of private builds.

Check creator control or authorization, provenance and commercial rights,
including ports and forks. The contributor's GitHub login can differ from
the creator's itch.io account. If in doubt ask the creator to temporarily
link the exact PR from the itch.io project page. Require fresh review on
rename, ownership change or disputed attribution, even if the numeric game
ID stayed the same. Keep secrets and private source out of reports and PRs.
Removing a listing needs no live check.

## Local checks

Use Python 3.11+ and a separate checkout of
[`couchmix/couchmix`](https://github.com/couchmix/couchmix)
at the full revision recorded in `.github/launcher-revision`. Run these
commands from this repository. Adjust `LAUNCHER` for the checkout location.

```sh
export LAUNCHER=../couchmix
export PYTHONPATH="$LAUNCHER/console:$LAUNCHER/dev/catalog"
python3 "$LAUNCHER/dev/catalog/publish.py" repos
python3 "$LAUNCHER/dev/catalog/publish_itch.py" itch
python3 -m unittest discover -s .github/scripts
python3 -m unittest discover -s "$LAUNCHER/dev/tests" -p test_catalog.py
python3 -m unittest discover -s "$LAUNCHER/dev/tests" -p test_itch_catalog.py
python3 -m unittest discover -s "$LAUNCHER/console/tests" -p test_itch_directory.py
```

These checks work offline. Leave `PROVIDER` unset to run both provider
suites. The pin workflow tests use Bash and jq on Linux.
The launcher's contract tests use a fixture with
two listed games and an unlisted sibling. Keep fixture games out of both listing roots.

For live validation use a signed-in GitHub CLI and the reviewed base's
`repos/` in another directory. Only run the trusted launcher code. Supply a
read credential only for GitHub. The itch.io publisher uses public metadata
without credentials. It never downloads game files.

```sh
GH_TOKEN="$(gh auth token)" python3 "$LAUNCHER/dev/catalog/publish.py" repos --review-against ../base/repos
GH_TOKEN="$(gh auth token)" python3 "$LAUNCHER/dev/catalog/publish.py" repos --output /tmp/catalog-v1.json
python3 "$LAUNCHER/dev/catalog/check_freshness.py"
python3 "$LAUNCHER/dev/catalog/publish_itch.py" itch --review-against ../base/itch
python3 "$LAUNCHER/dev/catalog/publish_itch.py" itch --output /tmp/itch-v1.json
```

To change the launcher pin, review the proposed commit and run the tests
against it in both checkouts. Keep the full lowercase SHA and one trailing
newline in the pin file. On initial setup and pin changes, CI checks that
the commit is on launcher `main` and contains both publishers. It reads
Git metadata without executing the proposed revision. Run the offline
suites to check the APIs work together. Listing PRs use the base branch's
current validator. GitHub takes the workflow definition
itself from the proposed merge. Inspect workflow changes before approving
any fork run and test infrastructure changes separately.

## Repository settings and rollout

1. Keep `main` as the default branch. The **Reviewed catalog changes**
   ruleset requires a pull request, an up-to-date branch, a passing
   **Review catalog changes** check and resolved conversations. It blocks
   force pushes and deletion. Keep its bypass list empty.

   The separate **Catalog code owner approval** ruleset requires one code
   owner approval and dismisses stale reviews. While `@criccomini` is the
   sole maintainer, that account can bypass approval when merging a pull
   request. This applies to any PR the account merges, including outside
   submissions. Review each submission before merging. Keep write access
   limited to maintainers named in `.github/CODEOWNERS` and review changes
   to that file and the workflows.
2. Limit default Actions permissions to read, keep secrets out of PR jobs
   and require workflow approval for **all outside contributors**. Listing
   validation checks out only the base commit and pinned launcher. It reads
   the proposed merge as Git tree metadata, the pin and bounded regular JSON blobs.
   Never execute submissions or visit funding URLs from validation.
3. Require the **Catalog publication** status from GitHub Actions on
   creation and updates of `published` (integration ID `15368`,
   `do_not_enforce_on_create: false`). Block deletion and force pushes.
   The rule identifies the Actions app across workflows. Keep
   repository write access restricted to trusted administrators. Grant
   `statuses: write` only to the promotion job on `main`.
   Only the promotion job requests contents and statuses write permissions.
   It downloads the exact checked artifact, verifies its digest
   and generation time, and checks the tip of `main` before publishing.
   The first run creates the independent branch. Subsequent pushes must
   fast-forward. Never edit snapshots manually.
4. For the itch.io rollout, first land the launcher contracts on the permanent
   branch. Update `.github/launcher-revision` to that immutable SHA together
   with the infrastructure changes and run the offline suites above against
   that exact checkout. Publish the initial empty `itch-v1.json` and verify
   GitHub browsing and support on an older console before taking listings.
5. Run **Publish** from `main` using Actions. For nonempty GitHub approvals
   the probe checks the launcher and, on manual runs, an unrelated public
   project. Both GitHub validation and generation use the built-in read-only
   token. If the probe cannot read public metadata or `fundingLinks`,
   GitHub publication stops. Check Actions
   permissions and GitHub availability. For an individual game repository,
   a denial limited to `fundingLinks` triggers one fresh query without that
   field. The listing can still appear without support. Check the job
   summary, scheduled and merge triggers, a fork PR, and the
   [public v1 snapshot](https://raw.githubusercontent.com/couchmix/catalog/published/catalog-v1.json)
   anonymously with the GitHub freshness check. A zero-game catalog is valid.
   Trigger a manual run alongside a push. Verify that both provider jobs
   finish, including promotion with the required status, and both snapshots
   survive the concurrent updates.

## Publication and monitoring

Publish runs on pushes to `main`, every six hours and on manual dispatch.
Two independent job chains produce
[`catalog-v1.json`](https://raw.githubusercontent.com/couchmix/catalog/published/catalog-v1.json)
and [`itch-v1.json`](https://raw.githubusercontent.com/couchmix/catalog/published/itch-v1.json).
Each runs its own provider tests and the shared promotion tests, with a
separate retry and concurrency group. A missing itch.io publisher fails
the itch.io job and preserves its last snapshot. GitHub reviews and
publication still work with the pre-itch launcher. Only the promotion jobs
serialize writes to `published`. Each checks the current source, digest and
increasing generation of its own file, preserves the sibling and retries
bounded branch races. The first publication requires a confirmed missing
path or new branch. A missing file on a console means unavailable.
The shared writer permits one active and one pending job. Revisit the queue
before adding a third provider or another publishing workflow. Keep listing
PRs to one provider so they can be reviewed independently.

Review the build summary for exclusions. Each successful build generates
a new snapshot from current approvals and upstream data. Keep refreshing
v1 for supported v1 consoles, including withdrawals. Publish any incompatible
version under a separate filename.

Use GitHub Actions failure notifications for **Publish**. A workflow that
never starts may produce no notification. The anonymous freshness script
above checks GitHub only. For itch.io, inspect the public `itch-v1.json`
link above and compare its `generated_at` Unix timestamp in seconds with
the current UTC time. At seven days consoles
hide GitHub support or disable checkout from itch.io listings independently.
Cached browsing, installed games and saves remain available.

During an API outage the healthy provider can still publish withdrawals.
A removal for the failing provider can merge offline and takes effect on
its next valid publication. For urgent takedowns a reviewed removal of all
approvals for that provider publishes an empty snapshot without a live
probe. Keep the root's `.gitkeep`. This removes all of its listings for
consoles that refresh successfully. Offline consoles can still show cached
listings. Catalog payment trust lasts at most seven days from generation.

Check the last **Publish** summary, workflow schedule, token access, source
revision and branch permissions. A superseded run should yield to the
current `main`. Revert a faulty approval or publisher pin via a reviewed
pull request and regenerate from the corrected source. Pin changes must
still support both providers. Returning to a pre-itch launcher requires
rolling back the companion infrastructure too. Rerun the anonymous
check. Never extend an old payment link by editing its timestamp.
