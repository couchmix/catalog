# Maintaining the Couchmix catalog

## Review a submission

Check every proposed listing, including free games. Require an active public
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

## Local checks

Use Python 3.11+ and a separate checkout of
[`couchmix/couchmix-launcher`](https://github.com/couchmix/couchmix-launcher)
at the full revision recorded in `.github/launcher-revision`. Run these
commands from this repository. Adjust `LAUNCHER` for the checkout location.

```sh
export LAUNCHER=../couchmix-launcher
export PYTHONPATH="$LAUNCHER/console:$LAUNCHER/dev/catalog"
python3 "$LAUNCHER/dev/catalog/publish.py" repos
python3 -m unittest discover -s .github/scripts
python3 -m unittest discover -s "$LAUNCHER/dev/tests" -p test_catalog.py
```

These checks work offline. The launcher's contract tests use a fixture with
two listed games and an unlisted sibling. Keep fixture games out of `repos/`.

For live validation use a signed-in GitHub CLI and the reviewed base's
`repos/` in another directory. Only run the trusted launcher code. Supply a
read credential in the environment for live API calls.

```sh
GH_TOKEN="$(gh auth token)" python3 "$LAUNCHER/dev/catalog/publish.py" repos --review-against ../base/repos
GH_TOKEN="$(gh auth token)" python3 "$LAUNCHER/dev/catalog/publish.py" repos --output /tmp/catalog-v1.json
python3 "$LAUNCHER/dev/catalog/check_freshness.py"
```

To change the launcher pin, review the proposed commit and run the tests
against it in both checkouts. Keep the full SHA in the pin file. Listing PRs use the
base branch's current validator. GitHub takes the workflow definition
itself from the proposed merge. Inspect workflow changes before approving
any fork run and test infrastructure changes separately.

## Repository settings and rollout

1. Keep `main` as the default branch. Require pull requests, **Review
   catalog changes**, an up-to-date branch and code owner approval. Dismiss
   stale reviews. Grant write access to the maintainers named in
   `.github/CODEOWNERS` and keep that file and workflows under review.
2. Limit default Actions permissions to read, keep secrets out of PR jobs
   and require workflow approval for **all outside contributors**. Listing
   validation checks out only the base commit and pinned launcher. It reads
   the proposed merge as Git tree metadata and bounded regular JSON blobs.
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
4. Run **Publish** from `main` using Actions. The manual run also checks
   the workflow token against a public project outside Couchmix. Every
   run checks the launcher. Both validation and generation use the
   built-in read-only workflow token. If the probe cannot read public
   repository metadata or `fundingLinks`, publication stops. Check Actions
   permissions and GitHub availability. For an individual game repository,
   a denial limited to `fundingLinks` triggers one fresh query without that
   field. The listing can still appear without support. Check the job
   summary, scheduled and merge triggers, a fork PR, and the
   [public v1 snapshot](https://raw.githubusercontent.com/couchmix/catalog/published/catalog-v1.json)
   anonymously with the freshness check. A zero-game catalog is valid.

## Publication and monitoring

Publish runs on pushes to `main`, every six hours and on manual dispatch.
Review the build summary for exclusions. Each successful build generates
a new snapshot from current approvals and upstream data. Keep refreshing
v1 for supported v1 consoles, including withdrawals. Publish any incompatible
version under a separate filename.

Use GitHub Actions failure notifications for **Publish**. A workflow that
never starts may produce no notification. To inspect the public document
and its age manually, run the anonymous check above. At seven days consoles
hide support while keeping cached games available.

Check the last **Publish** summary, workflow schedule, token access, source
revision and branch permissions. A superseded run should yield to the
current `main`. Revert a faulty approval or publisher pin via a reviewed
pull request and regenerate from the corrected source. Rerun the anonymous
check. Never extend an old payment link by editing its timestamp.
