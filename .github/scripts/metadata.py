"""Keep public listing review usable with the read-only Actions token."""
import json
import os

from library import catalog
import publish


def denied_fields(errors):
    """Only permissions on optional repository fields allow a smaller query."""
    if not isinstance(errors, list):
        raise ValueError("Malformed GraphQL errors")
    denied = set()
    for error in errors:
        if not isinstance(error, dict):
            raise ValueError("Malformed GraphQL error")
        path, kind = error.get("path"), error.get("type")
        if not isinstance(path, list) or not all(isinstance(key, (str, int)) for key in path):
            path = []
        publish.report("GraphQL error", path=path[:8], kind=kind if isinstance(kind, str) else None)
        if kind != "FORBIDDEN":
            raise ValueError("Public metadata query failed")
        if path[:2] == ["repository", "fundingLinks"]:
            denied.add("fundingLinks")
        elif path[:2] == ["repository", "owner"] and path[2:3] in (["sponsorsListing"], ["hasSponsorsListing"]):
            denied.add("on Sponsorable")
        else:
            raise ValueError("GitHub refused a required metadata field")
    return denied


class ActionsSource(publish.Source):
    """Retry without denied optional fields. Never consume partial data."""

    def query(self, query, **variables):
        repository_query = query == catalog.CATALOG_QUERY
        while True:
            body = json.dumps({"query": query, "variables": variables}).encode()
            result = catalog.load_json(self.read("/graphql", payload=body))
            if not isinstance(result, dict):
                raise ValueError("Invalid GraphQL response")
            if not result.get("errors"):
                if not isinstance(result.get("data"), dict):
                    raise ValueError("Incomplete GraphQL response")
                return result["data"]
            denied = denied_fields(result["errors"])
            # Each optional selection occupies one line in the pinned query.
            smaller = "\n".join(line for line in query.splitlines() if not any(k in line for k in denied))
            if not repository_query or smaller.strip() == query.strip():
                raise ValueError("Funding lookup unavailable")
            query = smaller


def probe():
    source = ActionsSource()
    projects = ["couchmix/couchmix-launcher"]
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        projects.append("sindresorhus/is")
    for project in projects:
        node, ids = source.repository(project)
        owner = node["owner"]
        listing = catalog.sponsor_url(owner)
        if "sponsorsListing" not in owner:
            try:
                listing = source.sponsor(owner["login"])
            except ValueError:
                listing = None
        print(project, ids, "Public Sponsors listing confirmed:", bool(listing))
        if not isinstance(node.get("fundingLinks"), list):
            raise ValueError("Cannot read repository funding links with the configured token")
        print(project, len(node["fundingLinks"]), "funding links")


if __name__ == "__main__":
    probe()
