"""Thin GitLab REST API (v4) client focused on reading project issues.

Uses plain ``requests`` so there is no heavy SDK dependency. Handles
authentication, pagination (``Link`` header with ``X-Next-Page`` fallback),
rate limiting and transient server errors.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterator

import requests

from .config import Settings

logger = logging.getLogger(__name__)

PER_PAGE = 100
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRIES = 4


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class GitLabError(Exception):
    """Base class. ``user_message`` is safe to display in the UI."""

    def __init__(self, user_message: str, *, detail: str | None = None) -> None:
        super().__init__(user_message)
        self.user_message = user_message
        self.detail = detail


class GitLabAuthError(GitLabError):
    pass


class GitLabPermissionError(GitLabError):
    pass


class GitLabNotFoundError(GitLabError):
    pass


class GitLabConnectionError(GitLabError):
    pass


class GitLabPaginationError(GitLabError):
    pass


# --------------------------------------------------------------------------- #
# Result container
# --------------------------------------------------------------------------- #
@dataclass
class ProjectSnapshot:
    """Everything fetched from GitLab in one refresh (picklable, cacheable)."""

    project: dict[str, Any]
    issues: list[dict[str, Any]]
    labels: list[dict[str, Any]] = field(default_factory=list)
    fetched_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
class GitLabClient:
    def __init__(self, settings: Settings, session: requests.Session | None = None):
        self.settings = settings
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "PRIVATE-TOKEN": settings.gitlab_token,
                "Accept": "application/json",
                "User-Agent": "sparrow-issues-dashboard",
            }
        )
        self.session.verify = settings.verify_ssl

    # -- low level ---------------------------------------------------------- #
    def _request(self, url: str, params: dict[str, Any] | None = None) -> requests.Response:
        last_exc: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            try:
                resp = self.session.get(
                    url, params=params, timeout=self.settings.request_timeout
                )
            except requests.exceptions.SSLError as exc:
                raise GitLabConnectionError(
                    "SSL verification failed when contacting GitLab. If your instance "
                    "uses an internal certificate authority, set REQUESTS_CA_BUNDLE "
                    "(or, as a last resort, GITLAB_VERIFY_SSL=false).",
                    detail=str(exc),
                ) from exc
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
                last_exc = exc
                self._sleep_before_retry(attempt, None)
                continue

            if resp.status_code in RETRY_STATUSES and attempt < MAX_RETRIES:
                self._sleep_before_retry(attempt, resp.headers.get("Retry-After"))
                continue
            self._raise_for_status(resp)
            return resp

        raise GitLabConnectionError(
            f"Could not reach GitLab at {self.settings.gitlab_url}. Check the URL, "
            "your network/VPN, and that GitLab is available.",
            detail=str(last_exc),
        )

    @staticmethod
    def _sleep_before_retry(attempt: int, retry_after: str | None) -> None:
        delay = min(2**attempt, 30)
        if retry_after and retry_after.isdigit():
            delay = min(int(retry_after), 60)
        logger.warning("GitLab request failed, retrying in %ss", delay)
        time.sleep(delay)

    def _raise_for_status(self, resp: requests.Response) -> None:
        if resp.ok:
            return
        detail = resp.text[:500]
        status = resp.status_code
        if status == 401:
            raise GitLabAuthError(
                "GitLab rejected the access token (401). Check that GITLAB_TOKEN is "
                "valid, not expired, and has the `read_api` scope.",
                detail=detail,
            )
        if status == 403:
            raise GitLabPermissionError(
                "The token does not have permission to read this project (403). "
                "It needs at least Reporter access (or Guest for public projects) "
                "and the `read_api` scope.",
                detail=detail,
            )
        if status == 404:
            raise GitLabNotFoundError(
                f"Project `{self.settings.project_ref}` was not found (404). Check "
                "GITLAB_PROJECT_ID (numeric ID or full `group/project` path) and that "
                "the token can see the project.",
                detail=detail,
            )
        if status == 429:
            raise GitLabConnectionError(
                "GitLab rate limit reached. Wait a minute and refresh.", detail=detail
            )
        if status >= 500:
            raise GitLabConnectionError(
                f"GitLab returned a server error ({status}). It may be temporarily "
                "unavailable; try again later.",
                detail=detail,
            )
        raise GitLabError(f"Unexpected GitLab response ({status}).", detail=detail)

    def _paginate(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        on_page: Callable[[int, int | None], None] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Yield every item of a paginated endpoint."""
        url: str | None = f"{self.settings.api_url}{path}"
        query: dict[str, Any] | None = {**(params or {}), "per_page": PER_PAGE, "page": 1}
        page_no = 0

        while url:
            page_no += 1
            if page_no > self.settings.max_pages:
                raise GitLabPaginationError(
                    f"Stopped after {self.settings.max_pages} pages "
                    f"({self.settings.max_pages * PER_PAGE} items). Increase "
                    "GITLAB_MAX_PAGES or narrow GITLAB_ISSUES_CREATED_AFTER."
                )
            resp = self._request(url, params=query)
            try:
                items = resp.json()
            except ValueError as exc:
                raise GitLabPaginationError(
                    f"GitLab returned an invalid JSON page (page {page_no}).",
                    detail=resp.text[:300],
                ) from exc
            if not isinstance(items, list):
                raise GitLabPaginationError(
                    f"Expected a list from {path}, got {type(items).__name__}."
                )

            total_pages = resp.headers.get("X-Total-Pages")
            if on_page:
                on_page(page_no, int(total_pages) if total_pages and total_pages.isdigit() else None)

            yield from items

            # Prefer the Link header (always present, even above 10k results).
            next_link = resp.links.get("next", {}).get("url")
            if next_link:
                url, query = next_link, None  # the link already carries the params
            else:
                next_page = resp.headers.get("X-Next-Page", "")
                if next_page.isdigit() and items:
                    url = f"{self.settings.api_url}{path}"
                    query = {**(params or {}), "per_page": PER_PAGE, "page": int(next_page)}
                else:
                    url = None

    # -- public API --------------------------------------------------------- #
    def get_project(self) -> dict[str, Any]:
        resp = self._request(f"{self.settings.api_url}/projects/{self.settings.encoded_project}")
        return resp.json()

    def get_labels(self) -> list[dict[str, Any]]:
        return list(
            self._paginate(
                f"/projects/{self.settings.encoded_project}/labels",
                {"include_ancestor_groups": "true", "with_counts": "true"},
            )
        )

    def get_issues(
        self, on_page: Callable[[int, int | None], None] | None = None
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "scope": "all",
            "state": "all",
            "order_by": "created_at",
            "sort": "asc",
        }
        if self.settings.created_after:
            params["created_after"] = self.settings.created_after

        # De-duplicate defensively: offset pagination can shift if issues are
        # created/deleted while we page through.
        seen: dict[int, dict[str, Any]] = {}
        for issue in self._paginate(
            f"/projects/{self.settings.encoded_project}/issues", params, on_page
        ):
            if isinstance(issue, dict) and "id" in issue:
                seen[issue["id"]] = issue
        return list(seen.values())

    def fetch_snapshot(
        self, on_page: Callable[[int, int | None], None] | None = None
    ) -> ProjectSnapshot:
        project = self.get_project()  # validates token + project first
        warnings: list[str] = []
        try:
            labels = self.get_labels()
        except GitLabError as exc:
            labels = []
            warnings.append(f"Could not load project labels: {exc.user_message}")
        issues = self.get_issues(on_page)
        return ProjectSnapshot(project=project, issues=issues, labels=labels, warnings=warnings)
