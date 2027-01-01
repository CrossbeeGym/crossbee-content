"""Instagram Graph API through Facebook Login (a Business Manager System User token): the calls the pipeline makes.

Every path starts at the configured Instagram user id: a token with instagram_basic only cannot discover it
(/me/accounts needs pages_show_list). Request URLs carry the token, so they are never printed or stored; errors
report Meta's message only.
"""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

GRAPH = "https://graph.facebook.com"
# Seen working in the 2026-12-21 probe; recheck against Meta's changelog when it is deprecated.
API_VERSION = "v24.0"
PROFILE_FIELDS = "id,username,name,biography,website,profile_picture_url,media_count"
MEDIA_FIELDS = (
    "id,caption,media_type,media_product_type,media_url,thumbnail_url,permalink,timestamp,is_shared_to_feed,"
    "children{id,media_type,media_url,thumbnail_url}"
)
# Posts of other accounts where the club accepted to be a co-author: they stand on its page, but /media leaves them out.
JOINT_FIELDS = "id,caption,media_type,media_url,thumbnail_url,permalink,timestamp,username,children{id,media_type,media_url,thumbnail_url}"
MAX_JOINT_PAGES = 2
STORY_FIELDS = "id,media_type,media_product_type,media_url,thumbnail_url,permalink,timestamp"
REQUIRED_PERMISSION = "instagram_basic"
# Every post the API gives (148 on 2027-01-01): photos of the gym and of coaches come from old ones too.
MAX_MEDIA_PAGES = 12
TIMEOUT_SECONDS = 30

Get = Callable[[str], dict]


class GraphError(Exception):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


def get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "crossbee-content"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            body = json.load(error)
        except (ValueError, OSError, http.client.HTTPException):
            body = None
        body = body.get("error") if isinstance(body, dict) else None
        body = body if isinstance(body, dict) else {}
        raise GraphError(f"HTTP {error.code}: {body.get('message', 'no message')}", body.get("code")) from None
    except urllib.error.URLError as error:
        raise GraphError(f"network error: {error.reason}") from None
    # Timeouts and dropped connections while reading, or a 200 that is not JSON (OSError covers socket.timeout).
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise GraphError(f"network error: {type(error).__name__}") from None


def _url(path: str, token: str, **params: str) -> str:
    return f"{GRAPH}/{API_VERSION}/{path}?" + urllib.parse.urlencode({**params, "access_token": token})


def fetch_profile(token: str, ig_user_id: str, get: Get = get_json) -> dict:
    return get(_url(ig_user_id, token, fields=PROFILE_FIELDS))


def fetch_media_pages(token: str, ig_user_id: str, get: Get = get_json, max_pages: int = MAX_MEDIA_PAGES) -> list[dict]:
    """The newest max_pages × 25 posts."""
    pages = [get(_url(f"{ig_user_id}/media", token, fields=MEDIA_FIELDS, limit="25"))]
    while len(pages) < max_pages and pages[-1].get("paging", {}).get("next"):
        pages.append(get(pages[-1]["paging"]["next"]))
    return pages


def fetch_joint_pages(token: str, ig_user_id: str, get: Get = get_json) -> list[dict]:
    pages = [get(_url(f"{ig_user_id}/collaborative_media", token, fields=JOINT_FIELDS, limit="25"))]
    while len(pages) < MAX_JOINT_PAGES and (pages[-1].get("paging") or {}).get("next"):
        try:
            pages.append(get(pages[-1]["paging"]["next"]))
        except GraphError:
            break  # the newest ones are on the first page
    return pages


def fetch_stories(token: str, ig_user_id: str, get: Get = get_json) -> dict:
    """Stories live 24 hours, so one page of 25 is plenty."""
    return get(_url(f"{ig_user_id}/stories", token, fields=STORY_FIELDS, limit="25"))


def scrub(page: dict) -> dict:
    """Removes the token from paging links so a stored response is safe to keep (fixtures, debugging)."""
    paging = page.get("paging", {})
    for key in ("next", "previous"):
        if key in paging:
            parts = urllib.parse.urlsplit(paging[key])
            query = [(k, "REDACTED" if k == "access_token" else v) for k, v in urllib.parse.parse_qsl(parts.query)]
            paging[key] = urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))
    return page


def _inspect(token: str, get: Get, app_token: str | None) -> dict:
    """debug_token: scopes and expiry dates. A token can inspect itself; the optional app token "<app id>|<app secret>"
    is for the case where Meta refuses that. {} when nothing could be read: a broken token then fails the next request."""
    try:
        info = get(_url("debug_token", app_token or token, input_token=token)).get("data") or {}
    except GraphError:
        if app_token:
            raise
        return {}
    if (info or app_token) and not info.get("is_valid"):
        raise GraphError("debug_token says the token is not valid")
    return info


def check_token(token: str, ig_user_id: str, get: Get = get_json, app_token: str | None = None) -> dict:
    """Health check: the permission is granted, the account and its media read. Raises GraphError otherwise.

    Works for System User, personal and Page tokens. Returns {"username", "expires_at", "data_access_expires_at"}: epoch
    seconds, 0 for "never", None when Meta does not say."""
    info = _inspect(token, get, app_token)
    if info.get("scopes") is not None:
        granted = set(info["scopes"])
    else:  # not for Page tokens: they have no me/permissions
        permissions = get(_url("me/permissions", token)).get("data", [])
        granted = {p.get("permission") for p in permissions if p.get("status") == "granted"}
    if REQUIRED_PERMISSION not in granted:
        raise GraphError(f"the token lacks {REQUIRED_PERMISSION} (granted: {', '.join(sorted(granted)) or 'none'})")
    profile = get(_url(ig_user_id, token, fields="id,username"))
    if profile.get("id") != ig_user_id:
        raise GraphError("the profile response does not carry the configured IG_USER_ID")
    get(_url(f"{ig_user_id}/media", token, fields="id", limit="1"))
    return {"username": profile.get("username"), "expires_at": info.get("expires_at"),
            "data_access_expires_at": info.get("data_access_expires_at")}


def refresh_token(token: str, app_id: str, app_secret: str, get: Get = get_json) -> dict:
    """Only for a System User token generated with a 60-day expiry; a "Never" token needs no refresh.
    Meta: oauth/access_token with fb_exchange_token and set_token_expires_in_60_days=true (needs the app secret)."""
    url = f"{GRAPH}/{API_VERSION}/oauth/access_token?" + urllib.parse.urlencode({
        "grant_type": "fb_exchange_token",
        "client_id": app_id,
        "client_secret": app_secret,
        "set_token_expires_in_60_days": "true",
        "fb_exchange_token": token,
    })
    response = get(url)
    if not response.get("access_token"):
        raise GraphError("refresh response has no access_token")
    return response
