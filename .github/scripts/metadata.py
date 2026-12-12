"""Read repository metadata using the built-in Actions token."""
import json
import os

from library import catalog
import publish


class ActionsSource(publish.Source):
    """Retry once without funding links if GitHub denies that field alone."""

    def query(self, query, **variables):
        body = json.dumps({"query": query, "variables": variables}).encode()
        result = catalog.load_json(self.read("/graphql", payload=body))
        if not isinstance(result, dict):
            raise ValueError("Invalid GraphQL response")
        errors = result.get("errors", [])
        if not isinstance(errors, list):
            raise ValueError("Malformed GraphQL errors")
        if not errors:
            if not isinstance(result.get("data"), dict):
                raise ValueError("Incomplete GraphQL response")
            return result["data"]

        # Discard the entire partial response, even when its links look valid.
        if query != catalog.CATALOG_QUERY:
            raise ValueError("Public metadata query failed")
        for error in errors:
            if not isinstance(error, dict):
                raise ValueError("Malformed GraphQL error")
            path, kind = error.get("path"), error.get("type")
            if not isinstance(path, list) or not all(isinstance(key, (str, int)) for key in path):
                path = []
            publish.report("GraphQL error", path=path[:8], kind=kind if isinstance(kind, str) else None)
            if kind != "FORBIDDEN" or path[:2] != ["repository", "fundingLinks"]:
                raise ValueError("Public metadata query failed")
        smaller = query.replace("fundingLinks { platform url }", "")
        if smaller == query:
            raise ValueError("Cannot omit funding links from the pinned query")
        data = super().query(smaller, **variables)
        if isinstance(data.get("repository"), dict):
            data["repository"].pop("fundingLinks", None)
        return data


def probe():
    source = ActionsSource()
    projects = ["couchmix/couchmix-launcher"]
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        projects.append("sindresorhus/is")
    for project in projects:
        node, ids = source.repository(project)
        links = node.get("fundingLinks")
        if not isinstance(links, list):
            raise ValueError("Cannot read repository funding links with the workflow token")
        print(project, ids, len(links), "funding links")
        if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
            github = [link for link in links if isinstance(link, dict) and link.get("platform") == "GITHUB"]
            print(project, "Explicit GitHub Sponsors link:", bool(catalog.funding_for({"fundingLinks": github})))


if __name__ == "__main__":
    probe()
