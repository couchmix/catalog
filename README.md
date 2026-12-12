# Couchmix catalog

This repository lists the games that appear in **Discover** and keyword
search on Couchmix. Players can also enter `owner/repo` for all games in a
public repository or `owner/repo/slug` for one game, including games outside
the catalog. GitHub Releases still delivers each build.

## Submit a game

1. Push your root `couchmix.json` and game covers to the public repository's
   default branch. [Publish a release](https://developer.couchmix.gg/docs/publish/release/)
   with the correct native or web archive for each game.
2. Check the direct lookup on a console. Sign in to the GitHub CLI with
   `gh auth login` and run `couchmix submit` in the game checkout.
3. Choose the games, opt into support where appropriate and confirm the
   proposed change. One pull request can include several games. Reviewers
   check each listing before it appears in Discover.

For example, preview listings for Pong and Snake, with support for Pong only.

```sh
couchmix submit --game pong --game snake --support pong --dry-run
```

Remove `--dry-run` to submit. Include links identifying the original project,
your connection to it, and the published builds. For a port, credit the
original creators, document permission or licensing, and explain the changes.
Once a game is approved, publish updates as usual. A new game in the same
repository needs its own listing.

## Submit by hand

Create or edit one file on `main` via pull request. Use the lowercase owner
and repository name separated by `--`. For example, `repos/alice--arcade.json`
could contain the following approvals.

```json
{
  "repo": "alice/arcade",
  "repo_id": 918273645,
  "owner_id": 123456,
  "games": {
    "pong": { "support": true },
    "snake": {}
  }
}
```

Replace the example numbers with `id` and `owner.id` from
`https://api.github.com/repos/OWNER/REPO`. Use the exact lowercase keys under
`games` in the root manifest, even when the folder names differ. Keep any
unrelated entries unchanged. Use `{}` for a listing without support. Keep
workflow, documentation and tooling changes in separate pull requests.

## Optional developer support

Couchmix enables **Support developer** only for games approved for that
action. Reviewers check authorship or authorization to collect support.
For supported games the publisher selects one eligible link per repository.
Players see its domain beside a QR code and open it on their phone.

Set funding options in your **game repository's** `.github/FUNDING.yml`.
Use a named platform such as `ko_fi: alice` or a custom HTTPS URL.

```yaml
custom: ["https://support.alice.example/arcade?from=couchmix#tip"]
```

Use the ASCII form of the hostname and keep links within the QR encoder's
458 UTF-8 byte limit. For GitHub Sponsors, set `github: alice` to direct
players to `https://github.com/sponsors/alice`. Check that the page works
before submitting. Couchmix does not verify the Sponsors page separately.

Couchmix uses only the funding links GitHub returns for the repository.
Removing `.github/FUNDING.yml` can reveal account defaults. If GitHub returns
no eligible link, Couchmix hides the support button. Changing a destination
requires no catalog edit or game update. The next successful publication
and console refresh pick up changes. See the
[funding guide](https://developer.couchmix.gg/docs/publish/discovery/#offer-developer-support).

## Withdraw support, delist or report a problem

- To disable support for Pong, run `couchmix submit --no-support pong` or
  replace its entry with `"pong": {}` in a pull request. This keeps the tile.
- To delist, remove the slug. Delete the JSON file when no slugs remain.
  Leave `repos/.gitkeep` in place. Delisting preserves installed games,
  saves and direct lookup.
- To report a clone, incorrect attribution, a suspicious funding destination
  or an ownership dispute, [open an issue](https://github.com/couchmix/catalog/issues/new).
  Include the repository, game slug and public evidence such as the
  original project. Leave out personal and payment details.

Changes take effect on the next successful refresh after publication.
The console hides support when its snapshot reaches seven days old.
Approval covers listing and support eligibility only. The developer
controls game content and the external funding destination.

See [maintainer operations](MAINTAINING.md) for local checks, review,
publication, monitoring and recovery.
