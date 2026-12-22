import enum
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import httpx

GITHUB_API = "https://api.github.com"
CASE_LABEL = "closed-loop"
_PAGE_SIZE = 100


class PullRequestState(enum.StrEnum):
    OPEN = "open"
    MERGED = "merged"
    CLOSED = "closed"


@dataclass(frozen=True)
class PullRequest:
    url: str
    state: PullRequestState
    merged_at: datetime | None = None


@dataclass(frozen=True)
class Issue:
    url: str


class Forge(Protocol):
    def read_file(self, path: str) -> str | None: ...

    def pull_request_for(self, branch: str) -> PullRequest | None: ...

    def open_pull_request(
        self, branch: str, title: str, body: str, files: Mapping[str, str]
    ) -> PullRequest: ...

    def issue_for(self, marker: str) -> Issue | None: ...

    def open_issue(self, title: str, body: str) -> Issue: ...


class ForgeError(RuntimeError):
    pass


def make_github_client(token: str) -> httpx.Client:
    return httpx.Client(
        base_url=GITHUB_API,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        timeout=30,
    )


def _pull_request(payload: Mapping[str, Any]) -> PullRequest:
    merged_at = payload.get("merged_at")
    if merged_at is not None:
        return PullRequest(
            payload["html_url"], PullRequestState.MERGED, datetime.fromisoformat(merged_at)
        )
    state = PullRequestState.OPEN if payload["state"] == "open" else PullRequestState.CLOSED
    return PullRequest(payload["html_url"], state)


class GitHubForge:
    def __init__(self, client: httpx.Client, repository: str, base_branch: str) -> None:
        self._client = client
        self._repository = repository
        self._owner = repository.split("/", 1)[0]
        self._base_branch = base_branch

    def read_file(self, path: str) -> str | None:
        response = self._client.get(
            f"/repos/{self._repository}/contents/{path}",
            params={"ref": self._base_branch},
            headers={"Accept": "application/vnd.github.raw+json"},
        )
        if response.status_code == 404:
            return None
        self._check(response, f"read {path}")
        return response.text

    def pull_request_for(self, branch: str) -> PullRequest | None:
        found = self._json(
            "GET",
            "/pulls",
            f"find the pull request of {branch}",
            params={"head": f"{self._owner}:{branch}", "state": "all", "per_page": _PAGE_SIZE},
        )
        if not found:
            return None
        return _pull_request(max(found, key=lambda payload: payload["number"]))

    def open_pull_request(
        self, branch: str, title: str, body: str, files: Mapping[str, str]
    ) -> PullRequest:
        base_sha = self._json("GET", f"/git/ref/heads/{self._base_branch}", "read the base branch")[
            "object"
        ]["sha"]
        base_tree = self._json("GET", f"/git/commits/{base_sha}", "read the base commit")["tree"][
            "sha"
        ]
        tree = self._json(
            "POST",
            "/git/trees",
            "create the tree",
            json={
                "base_tree": base_tree,
                "tree": [
                    {"path": path, "mode": "100644", "type": "blob", "content": content}
                    for path, content in sorted(files.items())
                ],
            },
        )
        commit = self._json(
            "POST",
            "/git/commits",
            "create the commit",
            json={"message": title, "tree": tree["sha"], "parents": [base_sha]},
        )
        created = self._client.post(
            f"/repos/{self._repository}/git/refs",
            json={"ref": f"refs/heads/{branch}", "sha": commit["sha"]},
        )
        if created.status_code == 422:
            self._json(
                "PATCH",
                f"/git/refs/heads/{branch}",
                f"move the existing branch {branch}",
                json={"sha": commit["sha"], "force": True},
            )
        else:
            self._check(created, f"create the branch {branch}")
        return _pull_request(
            self._json(
                "POST",
                "/pulls",
                f"open the pull request of {branch}",
                json={"title": title, "head": branch, "base": self._base_branch, "body": body},
            )
        )

    def issue_for(self, marker: str) -> Issue | None:
        page = 1
        while True:
            issues = self._json(
                "GET",
                "/issues",
                "list the case issues",
                params={
                    "labels": CASE_LABEL,
                    "state": "all",
                    "per_page": _PAGE_SIZE,
                    "page": page,
                },
            )
            for issue in issues:
                if "pull_request" not in issue and marker in (issue.get("body") or ""):
                    return Issue(issue["html_url"])
            if len(issues) < _PAGE_SIZE:
                return None
            page += 1

    def open_issue(self, title: str, body: str) -> Issue:
        created = self._json(
            "POST",
            "/issues",
            "open the issue",
            json={"title": title, "body": body, "labels": [CASE_LABEL]},
        )
        return Issue(created["html_url"])

    def _json(self, method: str, path: str, action: str, **request: Any) -> Any:
        response = self._client.request(method, f"/repos/{self._repository}{path}", **request)
        self._check(response, action)
        return response.json()

    @staticmethod
    def _check(response: httpx.Response, action: str) -> None:
        if response.status_code >= 300:
            raise ForgeError(
                f"GitHub could not {action}: HTTP {response.status_code} {response.text[:200]}"
            )
