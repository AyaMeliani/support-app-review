"""Runtime configuration.

Values are resolved in this order (first match wins):

1. Real environment variables
2. The project's ``.env`` file (re-read on every rerun, so edits apply after
   a browser refresh, no restart needed)
3. Streamlit secrets (``.streamlit/secrets.toml``), either as flat keys or
   inside a ``[gitlab]`` section
4. Built-in defaults

No credential is ever hard-coded here.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"
DEFAULT_CATEGORIES_FILE = PROJECT_ROOT / "config" / "categories.toml"
DEFAULT_GITLAB_URL = "https://gitlab.com"


def _read_env_file() -> dict[str, str]:
    """Read the project's ``.env`` fresh on every call, so edits apply without
    restarting Streamlit. Values are not copied into ``os.environ``."""
    if not ENV_FILE.exists():
        return {}
    try:
        from dotenv import dotenv_values
    except ImportError:  # pragma: no cover
        return {}
    return {k: v for k, v in dotenv_values(ENV_FILE).items() if v not in (None, "")}


class ConfigError(ValueError):
    """Raised when the configuration is missing or invalid."""


def _read_secret(key: str) -> Any:
    """Read a key from Streamlit secrets without failing if none are configured."""
    try:
        import streamlit as st

        secrets = st.secrets
        if key in secrets:
            return secrets[key]
        section = secrets.get("gitlab")
        if section is not None:
            short_key = key.lower().removeprefix("gitlab_")
            if short_key in section:
                return section[short_key]
    except Exception:  # no secrets.toml, or not running under Streamlit
        return None
    return None


def get_setting(key: str, default: Any = None, env_file: dict[str, str] | None = None) -> Any:
    value = os.environ.get(key)
    if value not in (None, ""):
        return value
    value = (env_file if env_file is not None else _read_env_file()).get(key)
    if value not in (None, ""):
        return value
    value = _read_secret(key)
    if value not in (None, ""):
        return value
    return default


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _as_int(key: str, value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"`{key}` must be an integer (got {value!r}).") from exc


def _split_project_reference(base_url: str, project: str) -> tuple[str, str]:
    """Accept a numeric ID, a ``group/project`` path or a full project URL.

    Returns ``(base_url, project_id_or_path)``. When a full URL is given, the
    GitLab host is derived from it.
    """
    project = project.strip()
    if project.startswith(("http://", "https://")):
        parsed = urlparse(project)
        path = parsed.path.strip("/")
        path = path.split("/-/")[0]  # drop e.g. /-/issues
        path = path.removesuffix(".git")
        if not path:
            raise ConfigError(f"Could not read a project path from URL {project!r}.")
        return f"{parsed.scheme}://{parsed.netloc}", path
    return base_url, project


@dataclass(frozen=True)
class Settings:
    gitlab_url: str
    gitlab_token: str
    project_ref: str  # numeric ID or "group/subgroup/project"
    cache_ttl_seconds: int = 1800
    verify_ssl: bool = True
    request_timeout: int = 30
    max_pages: int = 500
    created_after: str | None = None
    timezone: str = "UTC"
    categories_file: Path = field(default=DEFAULT_CATEGORIES_FILE)
    demo_mode: bool = False

    @property
    def api_url(self) -> str:
        return f"{self.gitlab_url.rstrip('/')}/api/v4"

    @property
    def encoded_project(self) -> str:
        """Project reference as expected in ``/projects/:id`` URLs."""
        return quote(self.project_ref, safe="")


def load_settings() -> Settings:
    """Build :class:`Settings` from env/secrets. Raises :class:`ConfigError`."""
    demo_mode = _as_bool(get_setting("SPARROW_DEMO_MODE", False))
    base_url = str(get_setting("GITLAB_URL", DEFAULT_GITLAB_URL)).rstrip("/")
    token = str(get_setting("GITLAB_TOKEN", "") or "")
    project = str(get_setting("GITLAB_PROJECT_ID", "") or "")

    if not demo_mode:
        missing = [
            name
            for name, value in (("GITLAB_TOKEN", token), ("GITLAB_PROJECT_ID", project))
            if not value
        ]
        if missing:
            hint = ""
            if not ENV_FILE.exists():
                hint = (
                    f" No `.env` file was found at `{ENV_FILE}`. Note that `.env.example` "
                    "is only a template and is never read: copy it to `.env` and edit that."
                )
            raise ConfigError("Missing required setting(s): " + ", ".join(missing) + "." + hint)
        if not base_url.startswith(("http://", "https://")):
            raise ConfigError("`GITLAB_URL` must start with http:// or https://")
        base_url, project = _split_project_reference(base_url, project)

    categories_file = Path(
        get_setting("SPARROW_CATEGORIES_FILE", str(DEFAULT_CATEGORIES_FILE))
    )
    if not categories_file.is_absolute():
        categories_file = PROJECT_ROOT / categories_file

    return Settings(
        gitlab_url=base_url,
        gitlab_token=token,
        project_ref=project or "demo/sparrow",
        cache_ttl_seconds=_as_int(
            "GITLAB_CACHE_TTL_SECONDS", get_setting("GITLAB_CACHE_TTL_SECONDS", 1800)
        ),
        verify_ssl=_as_bool(get_setting("GITLAB_VERIFY_SSL", True)),
        request_timeout=_as_int(
            "GITLAB_REQUEST_TIMEOUT", get_setting("GITLAB_REQUEST_TIMEOUT", 30)
        ),
        max_pages=_as_int("GITLAB_MAX_PAGES", get_setting("GITLAB_MAX_PAGES", 500)),
        created_after=get_setting("GITLAB_ISSUES_CREATED_AFTER") or None,
        timezone=str(get_setting("DASHBOARD_TIMEZONE", "UTC")),
        categories_file=categories_file,
        demo_mode=demo_mode,
    )
