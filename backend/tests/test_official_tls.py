"""mopsov's RSA key-exchange TLS context and the transport-failure message (#1188).

No request leaves the process: every httpx entry point is replaced.
"""

from __future__ import annotations

import ssl
import time

import httpx
import pytest

from worker import bounded_http, sources
from worker import insider_backfill as ib
from worker import monthly_revenue as mr
from worker import monthly_revenue_company as mrc
from worker import quarterly_fundamentals as qf
from worker import quarterly_statements as qs
from worker import quarterly_xbrl as qx
from worker import theme_discovery, theme_evidence

MOPSOV = "https://mopsov.twse.com.tw/mops/web/ajax_t163sb04"
MOPSOV_PAGE = "https://mopsov.twse.com.tw/nas/t21/sii/t21sc03_115_10_0.html"
OTHER = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"
HANDSHAKE = (
    "[SSL: SSLV3_ALERT_HANDSHAKE_FAILURE] sslv3 alert handshake failure (_ssl.c:1010)"
)


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch):
    monkeypatch.setattr(sources, "_throttle_official_host", lambda url: None)
    monkeypatch.setattr(mr, "_throttle_official_host", lambda url: None)
    monkeypatch.setattr(qf, "_throttle_official_host", lambda url: None)
    monkeypatch.setattr(mrc, "_throttle_official_host", lambda url: None)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)


def _capture(seen: list[dict], answer):
    def call(*args, **kwargs):
        seen.append(kwargs)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    return call


def _ok(url: str = MOPSOV) -> httpx.Response:
    return httpx.Response(200, json={"ok": True}, request=httpx.Request("GET", url))


def test_the_mopsov_context_adds_the_two_rsa_ciphers_and_still_verifies():
    context = sources.official_tls_verify(MOPSOV)
    assert isinstance(context, ssl.SSLContext)
    names = {cipher["name"] for cipher in context.get_ciphers()}
    assert {"AES256-GCM-SHA384", "AES128-GCM-SHA256"} <= names
    # The default list is kept, not replaced.
    default = {cipher["name"] for cipher in ssl.create_default_context().get_ciphers()}
    assert default <= names
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2
    # A later cipher-string change must not lower the security level.
    assert context.security_level == ssl.create_default_context().security_level
    # Built once and reused.
    assert sources.official_tls_verify(MOPSOV_PAGE) is context


def test_other_hosts_keep_the_default():
    assert sources.official_tls_verify(OTHER) is True
    assert (
        sources.official_tls_verify("https://mops.twse.com.tw/mops/api/t05st02") is True
    )
    assert sources.RSA_KEY_EXCHANGE_HOSTS == frozenset({"mopsov.twse.com.tw"})


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_fetch_json_sends_the_mopsov_context_only_to_mopsov(monkeypatch, method):
    seen: list[dict] = []
    monkeypatch.setattr(sources.httpx, "get", _capture(seen, _ok()))
    monkeypatch.setattr(sources.httpx, "post", _capture(seen, _ok()))
    sources.fetch_json(MOPSOV, method=method, data={"a": "1"})
    sources.fetch_json(OTHER, method=method, data={"a": "1"})
    assert seen[0]["verify"] is sources.official_tls_verify(MOPSOV)
    assert seen[1]["verify"] is True


def test_bounded_http_changes_the_context_for_mopsov_only(monkeypatch):
    seen: list[dict] = []

    class Refused:
        def __init__(self, *_args, **kwargs):
            seen.append(kwargs)

        def __enter__(self):
            raise httpx.ConnectError(HANDSHAKE)

        def __exit__(self, *_exc):
            return False

    monkeypatch.setattr(bounded_http.httpx, "Client", Refused)
    for url in (MOPSOV, OTHER):
        with pytest.raises(httpx.ConnectError):
            bounded_http.request("GET", url, limit_seconds=5.0)
    assert seen[0]["verify"] is sources.official_tls_verify(MOPSOV)
    assert seen[1]["verify"] is True


def test_the_modules_that_ask_mopsov_directly_send_the_context(monkeypatch, tmp_path):
    context = sources.official_tls_verify(MOPSOV)
    seen: list[dict] = []
    page = httpx.Response(
        200, content=b"<html></html>", request=httpx.Request("GET", MOPSOV)
    )
    monkeypatch.setattr(mr.httpx, "get", _capture(seen, page))
    monkeypatch.setattr(mr.httpx, "post", _capture(seen, page))
    mr.fetch_page(MOPSOV_PAGE)
    qf.fetch_html(qf.ENDPOINT, {"TYPEK": "sii"})
    mrc.fetch_company_page({"co_id": "2330"})
    qs.post_once(qs.CHECK_ENDPOINT, {"TYPEK": "sii"})
    ib.fetch_official("POST", ib.T56SB21_ENDPOINT, {"a": "1"}, sleep=lambda _s: None)
    ib.fetch_official("GET", MOPSOV_PAGE, None, sleep=lambda _s: None)

    class Stream:
        status_code = 404

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    monkeypatch.setattr(qx.httpx, "stream", _capture(seen, Stream()))
    assert qx.download(MOPSOV_PAGE, tmp_path / "x.part", 1000) == 404
    assert len(seen) == 7
    assert all(kwargs["verify"] is context for kwargs in seen)


def test_theme_page_store_sends_the_context_its_host_needs(monkeypatch):
    # daily's theme_discovery and `themes verify` read the new MOPS site (#1750).
    seen: list[dict] = []

    class Client:
        def __init__(self, *_args, **kwargs):
            seen.append(kwargs)

        def get(self, url):
            return httpx.Response(200, text="<html>x</html>")

        def post(self, url, json):
            assert url == "https://mops.twse.com.tw/mops/api/t05st03"
            assert json == {"companyId": "2330"}
            answer = {"code": 200, "result": {"mainBusiness": {"value": "x"}}}
            return httpx.Response(200, json=answer)

        def close(self):
            pass

    monkeypatch.setattr(theme_evidence.httpx, "Client", Client)
    store = theme_evidence.PageStore(delay=0)
    store.text(theme_discovery.mops_profile_url("2330"))
    store.text("https://www.cna.com.tw/news/x.aspx")
    assert [kwargs["verify"] for kwargs in seen] == [True, True]
    # A host added to the RSA list gets the context here too.
    monkeypatch.setattr(
        sources, "RSA_KEY_EXCHANGE_HOSTS", frozenset({"mops.twse.com.tw"})
    )
    page = theme_discovery.mops_profile_url("2330")
    theme_evidence.PageStore(delay=0).text(page)
    assert seen[2]["verify"] is sources.official_tls_verify(page)
    assert seen[2]["verify"] is not True


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_transport_retry_exhausted_keeps_its_prefix_and_names_the_error(
    monkeypatch, method
):
    refused = httpx.ConnectError(HANDSHAKE)
    monkeypatch.setattr(sources.httpx, "get", _capture([], refused))
    monkeypatch.setattr(sources.httpx, "post", _capture([], refused))
    with pytest.raises(sources.OfficialDataError) as error:
        sources.fetch_json(MOPSOV, method=method)
    message = str(error.value)
    assert message.startswith(
        f"official endpoint transport retry exhausted: {MOPSOV} ("
    )
    assert f"ConnectError: {HANDSHAKE}" in message
    assert error.value.__cause__ is refused


def test_the_detail_is_one_line_and_cut_to_200_characters():
    detail = sources.transport_failure_detail(httpx.ReadTimeout("x\n" * 300))
    assert detail.startswith("ReadTimeout: x x")
    assert "\n" not in detail
    assert len(detail) == sources.TRANSPORT_DETAIL_MAX_CHARS
    # An exception without a message still names itself.
    assert sources.transport_failure_detail(httpx.ReadTimeout("")).startswith(
        "ReadTimeout: ReadTimeout("
    )


def _refuse_bounded(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise httpx.ConnectError(HANDSHAKE)

    monkeypatch.setattr(bounded_http, "request", refuse)


def test_daily_revenue_names_the_handshake_failure(monkeypatch):
    # daily's period_backfill asks with attempt_seconds, through bounded_http.
    _refuse_bounded(monkeypatch)
    with pytest.raises(
        sources.OfficialDataError,
        match=r"^official endpoint transport retry exhausted: .*"
        r"\(ConnectError: \[SSL: SSLV3_ALERT_HANDSHAKE_FAILURE\]",
    ):
        mr.fetch_page(MOPSOV_PAGE, attempt_seconds=30.0)


def test_daily_fundamentals_names_the_handshake_failure(monkeypatch):
    _refuse_bounded(monkeypatch)
    with pytest.raises(
        sources.OfficialDataError,
        match=r"^official endpoint transport retry exhausted: .*"
        r"\(ConnectError: \[SSL: SSLV3_ALERT_HANDSHAKE_FAILURE\]",
    ):
        qf.fetch_html(qf.ENDPOINT, {"TYPEK": "sii"}, attempt_seconds=30.0)


def test_insider_backfill_names_the_last_transport_error(monkeypatch):
    monkeypatch.setattr(ib.httpx, "post", _capture([], httpx.ConnectError(HANDSHAKE)))
    with pytest.raises(
        sources.OfficialDataError,
        match=r"^transport retry exhausted: .*\(ConnectError: \[SSL:",
    ):
        ib.fetch_official("POST", ib.T56SB21_ENDPOINT, {}, sleep=lambda _s: None)
