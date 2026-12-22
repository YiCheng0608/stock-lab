"""Check theme-table evidence against the live (or saved) evidence pages.

``themes sync`` validates structure and the DB; this module checks what the
evidence says.  A member passes only when all of these hold:

1. its instrument exists in the DB and is a stock (``stock``/``ipo``);
2. every evidence page can be fetched and its ``quote`` appears verbatim in
   the page text (whitespace and HTML markup ignored, NFKC-normalised);
3. every ``quote`` contains at least one of the theme's ``keywords``
   (case-insensitive);
4. for a MOPS 公司基本資料 (t05st03) URL, its ``companyId`` is the member's
   symbol and the ``quote`` is inside the 主要經營業務 field, 「、」 ignored on
   both sides (the site writes the field's line breaks as 「、」).

The MOPS page draws itself from the site's own JSON API, so its text is read
with one ``POST`` to ``MOPS_PROFILE_API``; the page URL, which names the
company, stays the key of the cache and of the saved pages.  An answer whose
``code`` is not 200, is not JSON or has no 主要經營業務 is a fetch error.

Pages are fetched one at a time with a delay and cached per URL within a run.
``pages_dir`` reads previously saved pages instead of the network (offline
re-checks and tests); ``save_dir`` stores every fetched page in the same
layout: one file per page plus ``index.json`` mapping URL to file name and
SHA-256.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import time
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

import httpx
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Instrument
from app.theme_table import (
    THEME_TABLE_PATH,
    ThemeTableError,
    load_theme_table,
    member_period,
    split_instrument,
)

from .sources import official_tls_verify
from .themes import THEME_MEMBER_TYPES

USER_AGENT = "taiwan-stock-research/0.1"
FETCH_DELAY_SECONDS = 3.0
FETCH_TIMEOUT_SECONDS = 30.0
PAGES_INDEX = "index.json"
MOPS_MAIN_BUSINESS = "主要經營業務"
MOPS_HOST = "mops.twse.com.tw"
MOPS_PROFILE_PATH = "/web/t05st03"
MOPS_PROFILE_PAGE = f"https://{MOPS_HOST}/mops/#{MOPS_PROFILE_PATH}?companyId="
MOPS_PROFILE_API = f"https://{MOPS_HOST}/mops/api/t05st03"
MOPS_LIST_MARK = "、"

_DROP_BLOCKS = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
_META_CHARSET = re.compile(rb"<meta[^>]+charset=[\"']?([A-Za-z0-9_-]+)", re.I)


class EvidenceFetchError(RuntimeError):
    pass


def normalize_text(value: str) -> str:
    """Comparable form: NFKC, no whitespace."""

    return _SPACE.sub("", unicodedata.normalize("NFKC", value))


def page_text(body: bytes, content_type: str | None = None) -> str:
    """Visible text of an HTML page, decoded from its declared charset."""

    charset = None
    if content_type and "charset=" in content_type:
        charset = content_type.split("charset=", 1)[1].split(";")[0].strip()
    if charset is None:
        match = _META_CHARSET.search(body[:4096])
        charset = match.group(1).decode("ascii") if match else "utf-8"
    try:
        text = body.decode(charset, errors="replace")
    except LookupError:
        text = body.decode("utf-8", errors="replace")
    text = _DROP_BLOCKS.sub(" ", text)
    return html.unescape(_TAG.sub(" ", text))


def _page_file(url: str) -> str:
    suffix = ".html" if _mops_profile_company_id(url) is None else ".json"
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:24] + suffix


class PageStore:
    """Fetch evidence pages once per URL, from the network or a saved directory."""

    def __init__(
        self,
        *,
        pages_dir: Path | None = None,
        save_dir: Path | None = None,
        delay: float = FETCH_DELAY_SECONDS,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.pages_dir = pages_dir
        self.save_dir = save_dir
        self.delay = delay
        self.client = client
        self.sleep = sleep
        self._cache: dict[str, str | EvidenceFetchError] = {}
        self._fetched = 0
        self._index: dict[str, Any] = {}
        if pages_dir is not None:
            index_path = pages_dir / PAGES_INDEX
            try:
                self._index = json.loads(index_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise EvidenceFetchError(
                    f"{index_path}: cannot read saved pages index ({type(error).__name__})"
                ) from error

    def text(self, url: str) -> str:
        """The page's normalised text; for a MOPS profile only 主要經營業務.

        A failure is kept too: one run asks for a page once.
        """

        if url not in self._cache:
            try:
                self._cache[url] = self._load(url)
            except EvidenceFetchError as error:
                self._cache[url] = error
        found = self._cache[url]
        if isinstance(found, EvidenceFetchError):
            raise EvidenceFetchError(str(found))
        return found

    def _load(self, url: str) -> str:
        company_id = _mops_profile_company_id(url)
        if company_id == "":
            raise EvidenceFetchError(
                f"old MOPS page: change the URL to {MOPS_PROFILE_PAGE}<symbol> "
                "and fetch it again"
            )
        body, content_type = (
            self._read_saved(url) if self.pages_dir is not None else self._fetch(url)
        )
        return normalize_text(
            page_text(body, content_type)
            if company_id is None
            else _mops_main_business(body)
        )

    def _read_saved(self, url: str) -> tuple[bytes, str | None]:
        entry = self._index.get(url)
        if not isinstance(entry, dict) or not isinstance(entry.get("file"), str):
            raise EvidenceFetchError("page not in saved pages")
        try:
            body = (self.pages_dir / entry["file"]).read_bytes()
        except OSError as error:
            raise EvidenceFetchError(
                f"cannot read saved page ({type(error).__name__})"
            ) from error
        return body, entry.get("content_type")

    def _fetch(self, url: str) -> tuple[bytes, str | None]:
        company_id = _mops_profile_company_id(url)
        if self._fetched:
            self.sleep(self.delay)
        self._fetched += 1
        client = self.client or httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=FETCH_TIMEOUT_SECONDS,
            follow_redirects=True,
            verify=official_tls_verify(url),
        )
        try:
            response = (
                client.get(url)
                if company_id is None
                else client.post(MOPS_PROFILE_API, json={"companyId": company_id})
            )
        except httpx.HTTPError as error:
            raise EvidenceFetchError(
                f"fetch failed ({type(error).__name__})"
            ) from error
        finally:
            if self.client is None:
                client.close()
        if response.status_code != 200:
            raise EvidenceFetchError(f"HTTP {response.status_code}")
        content_type = response.headers.get("content-type")
        if self.save_dir is not None:
            self._save(url, response.content, content_type)
        return response.content, content_type

    def _save(self, url: str, body: bytes, content_type: str | None) -> None:
        self.save_dir.mkdir(parents=True, exist_ok=True)
        name = _page_file(url)
        (self.save_dir / name).write_bytes(body)
        index_path = self.save_dir / PAGES_INDEX
        index = (
            json.loads(index_path.read_text(encoding="utf-8"))
            if index_path.exists()
            else {}
        )
        index[url] = {
            "file": name,
            "content_type": content_type,
            "sha256": hashlib.sha256(body).hexdigest(),
            "fetched_on": date.today().isoformat(),
        }
        index_path.write_text(
            json.dumps(index, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def check_member(
    theme: dict[str, Any],
    member: dict[str, Any],
    pages: PageStore,
    instrument_types: dict[tuple[str, str], str],
) -> list[str]:
    """Errors for one member; empty when it passes every check."""

    errors: list[str] = []
    instrument_type = instrument_types.get(split_instrument(member["instrument"]))
    if instrument_type is None:
        errors.append("unknown instrument")
    elif instrument_type not in THEME_MEMBER_TYPES:
        errors.append(f"instrument_type={instrument_type} is not a stock")
    symbol = split_instrument(member["instrument"])[1]
    keywords = [normalize_text(word).casefold() for word in theme.get("keywords") or []]
    for index, item in enumerate(member["evidence"]):
        location = f"evidence[{index}]"
        quote = normalize_text(item["quote"])
        company_id = _mops_profile_company_id(item["url"])
        # On a MOPS profile 「、」 is ignored, so a word of nothing else is empty.
        words = [
            word
            for word in keywords
            if (word if company_id is None else _without_list_marks(word))
        ]
        if not any(word in quote.casefold() for word in words):
            errors.append(f"{location}.quote: no theme keyword")
        if company_id is not None and company_id != symbol:
            errors.append(f"{location}.url: companyId={company_id} is not {symbol}")
        try:
            text = pages.text(item["url"])
        except EvidenceFetchError as error:
            errors.append(f"{location}.url: {error}")
            continue
        if company_id is not None:
            # A MOPS company profile: only 主要經營業務 counts, so a company
            # name or another field cannot carry the theme word.
            bare = _without_list_marks(quote)
            if not bare or bare not in _without_list_marks(text):
                errors.append(f"{location}.quote: not found in {MOPS_MAIN_BUSINESS}")
        elif quote not in text:
            errors.append(f"{location}.quote: not found on page")
    return errors


def mops_profile_url(symbol: str) -> str:
    """The MOPS 公司基本資料 page of a company, as a reader opens it."""

    return f"{MOPS_PROFILE_PAGE}{symbol}"


def _mops_profile_company_id(url: str) -> str | None:
    """``companyId`` of a MOPS 公司基本資料 (t05st03) URL; None for other pages.

    Empty for a t05st03 URL of any other form (such as the old site's), which
    is never fetched.
    """

    parts = urlsplit(url)
    if not (parts.hostname or "").endswith("twse.com.tw") or "t05st03" not in url:
        return None
    route = urlsplit(parts.fragment)
    if parts.hostname != MOPS_HOST or route.path != MOPS_PROFILE_PATH:
        return ""
    return (parse_qs(route.query).get("companyId") or [""])[0]


def _mops_main_business(body: bytes) -> str:
    """主要經營業務 of a ``MOPS_PROFILE_API`` answer."""

    try:
        answer = json.loads(body)
    except ValueError as error:
        if MOPS_MAIN_BUSINESS.encode() in body:
            raise EvidenceFetchError(
                "saved page is the old MOPS site's HTML: fetch it again"
            ) from error
        raise EvidenceFetchError("MOPS answer is not JSON") from error
    if not isinstance(answer, dict):
        raise EvidenceFetchError("MOPS answer is not an object")
    if answer.get("code") != 200:
        raise EvidenceFetchError(
            f"MOPS code {answer.get('code')}: {answer.get('message')}"
        )
    result = answer.get("result")
    field = result.get("mainBusiness") if isinstance(result, dict) else None
    value = field.get("value") if isinstance(field, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise EvidenceFetchError(f"no {MOPS_MAIN_BUSINESS} in MOPS answer")
    return value


def _without_list_marks(text: str) -> str:
    return text.replace(MOPS_LIST_MARK, "")


def verify_table(
    table: dict[str, Any],
    pages: PageStore,
    instrument_types: dict[tuple[str, str], str],
    *,
    theme_ids: list[str] | None = None,
    since: date | None = None,
) -> dict[str, Any]:
    """Check the selected members; ``status`` is ``failed`` if any member fails."""

    known = {theme["id"] for theme in table["themes"]}
    unknown = [theme_id for theme_id in theme_ids or [] if theme_id not in known]
    if unknown:
        return {"status": "failed", "errors": [f"unknown theme id: {unknown}"]}
    failures: list[dict[str, Any]] = []
    checked = 0
    for theme_index, theme in enumerate(table["themes"]):
        if theme_ids and theme["id"] not in theme_ids:
            continue
        location = f"themes[{theme_index}]({theme['id']})"
        members = [
            (index, member)
            for index, member in enumerate(theme["members"])
            if since is None or member_period(theme, member)[0] >= since
        ]
        if members and not theme.get("keywords"):
            failures.append(
                {"location": location, "errors": ["keywords required to verify"]}
            )
            continue
        for member_index, member in members:
            checked += 1
            errors = check_member(theme, member, pages, instrument_types)
            if errors:
                failures.append(
                    {
                        "location": f"{location}.members[{member_index}]({member['instrument']})",
                        "errors": errors,
                    }
                )
    return {
        "status": "failed" if failures else "success",
        "checked": checked,
        "passed": checked
        - sum(1 for item in failures if ".members[" in item["location"]),
        "failures": failures,
    }


def _instrument_types() -> dict[tuple[str, str], str]:
    with SessionLocal() as db:
        rows = db.execute(
            select(
                Instrument.exchange, Instrument.symbol, Instrument.instrument_type
            ).where(Instrument.exchange.in_(("TWSE", "TPEx")))
        ).all()
    return {(exchange, symbol): kind for exchange, symbol, kind in rows}


def verify_themes(
    path: Path | str | None = None,
    *,
    theme_ids: list[str] | None = None,
    since: date | None = None,
    pages_dir: Path | str | None = None,
    save_dir: Path | str | None = None,
) -> dict[str, Any]:
    """CLI entry: load the table, then check the selected members' evidence."""

    target = Path(path) if path is not None else THEME_TABLE_PATH
    try:
        table = load_theme_table(target)
        pages = PageStore(
            pages_dir=Path(pages_dir) if pages_dir else None,
            save_dir=Path(save_dir) if save_dir else None,
        )
    except (ThemeTableError, EvidenceFetchError) as error:
        errors = error.errors if isinstance(error, ThemeTableError) else [str(error)]
        return {"status": "failed", "file": str(target), "errors": errors}
    result = verify_table(
        table, pages, _instrument_types(), theme_ids=theme_ids, since=since
    )
    return {"file": str(target), **result}
