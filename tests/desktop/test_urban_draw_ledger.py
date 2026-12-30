"""Desktop UrbanDraw ledger/scale contract with synthetic identities and no external traffic."""
from contextlib import contextmanager
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from desktop.backend.routers import urban_draw as ud


@contextmanager
def account():
    c = SimpleNamespace(token="ud_" + "live_" + "fixture", mode="manual_key", owner="A", epoch=1,
                        base=ud.TRUSTED_API_ORIGIN, calls=[], payload={}, code=200, switch=False)
    app = FastAPI()
    app.include_router(ud.router)

    def request(method, url, **kw):
        c.calls.append((method, url))
        assert method == "GET" and kw["follow_redirects"] is False
        assert kw["headers"]["Authorization"] == "Bearer " + c.token
        if c.switch:
            c.owner = "B"
            c.epoch += 1
        if c.code is None:
            raise httpx.ConnectError("not for display")
        return httpx.Response(c.code, json=c.payload, request=httpx.Request(method, url))

    with pytest.MonkeyPatch.context() as m:
        m.setattr(ud, "_resolve_active_auth", lambda: (c.token, c.mode, c.owner, c.epoch, {}))
        m.setattr(ud, "get_effective_setting", lambda name, default=None: c.base)
        m.setattr(ud, "_is_relay_active_in_settings", lambda: True)
        m.setattr(httpx, "request", request)
        with TestClient(app) as client:
            c.wallet = lambda: client.get("/api/urban-draw/wallet").json()
            c.ledger = lambda suffix="": client.get("/api/urban-draw/wallet/activity" + suffix)
            yield c


def test_official_micro_is_one_ten_thousandth_preserving_exact_and_explicit_yuan():
    with account() as c:
        for data, expected in [
            ({"balance_micro": 123456}, "12.3456"), ({"balance_micro": 1}, "0.0001"),
            ({"balance_micro": 0}, "0.0000"), ({"balance_micro": "10000"}, "1.0000"),
            ({"balance_micro": 12340000, "balance_yuan": "12.34"}, "12.34"),
            ({"balance_yuan": "0.00", "balance_yuan_exact": "0.0004"}, "0.0004"),
        ]:
            c.payload = data
            result = c.wallet()
            assert result["available"] and result["balance_yuan"] == expected


def test_unknown_units_and_unsafe_values_do_not_become_a_balance():
    with account() as c:
        for data in ({"balance_micro": True}, {"balance_micro": 4.9}, {"balance_micro": 2**54},
                     {"balance_micro": 10000, "credit_unit": "USD"},
                     {"balance_micro": 10000, "micro_per_yuan": 1000000},
                     {"balance_micro": 10000, "api_base_url": "https://another.invalid"},
                     {"balance_yuan": "NaN"}, {"balance_yuan": "9e900"}):
            c.payload = data
            result = c.wallet()
            assert result["available"] is False and result["balance_yuan"] is None


def entry(i, amount=-1):
    return {"id": i, "delta_micro": amount, "balance_after_micro": 23456, "reason": "not for display",
            "created_at": "2026-12-14T04:07:02Z", "meta_json": {"secret": "not for display"},
            "kind": "movement", "settlement": None, "settled_micro": None}


def logs(rows):
    return {"status": "ok", "micro_per_yuan": 10000, "limit": 20, "next_before": None, "rows": rows,
            "user": {"email": "not for display", "api_key": "not for display"},
            "generation_logs": [{"billed_micro": 99999}], "identity_links": ["not for display"]}


def test_scoped_logs_are_whitelisted_and_exact_amounts_are_not_marked_up_twice():
    with account() as c:
        c.payload = logs([{**entry(4, 1479), "kind": "adjustment"},
                          {**entry(3, -4500), "kind": "prehold", "settlement": "settled", "settled_micro": 3021},
                          {**entry(2), "balance_after_micro": None}])
        for mode in ("manual_key", "device"):
            c.mode = mode
            if mode == "device":
                c.token = "ud_" + "dev_" + "fixture"
            resp = c.ledger()
            assert resp.status_code == 200 and "no-store" in resp.headers["cache-control"]
            assert c.calls[-1] == ("GET", ud.TRUSTED_WEB_ORIGIN + "/api/wallet/transactions")
            assert "not for display" not in resp.text and "99999" not in resp.text and c.token not in resp.text
            data = resp.json()
            assert data["status"] == "ok" and data["limit"] == 20 and data["micro_per_yuan"] == 10000
            assert data["rows"] == [
                {k: v for k, v in item.items() if k not in ("reason", "meta_json")} for item in c.payload["rows"]
            ]
            assert not data["partial"] and data["next_before"] is None


def test_pending_reversed_missing_and_inconsistent_receipts_are_not_success():
    with account() as c:
        c.payload = logs([{**entry(i), "kind": "prehold", "settlement": status, "settled_micro": amount}
                          for i, status, amount in [(5, "preheld", 0), (4, "reconcile_needed", 0),
                          (3, "refunded", 0), (2, "refunded", 900), (1, "settled", None)]])
        rows = c.ledger().json()["rows"]
        assert [(r["settlement"], r["settled_micro"]) for r in rows] == [
            ("preheld", None), ("reconcile_needed", None), ("refunded", 0), (None, None), (None, None)]


def test_hardened_ledger_statuses_shortfall_pending_dispatched_and_zero_cost_are_preserved():
    with account() as c:
        c.payload = logs([
            {**entry(16, -4500), "kind": "prehold", "settlement": "shortfall_open", "settled_micro": 5000, "shortfall_micro": 4905},
            {**entry(15, -4500), "kind": "prehold", "settlement": "partially_settled", "settled_micro": 3000},
            {**entry(14, -4500), "kind": "prehold", "settlement": "pending_reconcile", "settled_micro": 0, "shortfall_micro": 999},
            {**entry(13, -4500), "kind": "prehold", "settlement": "reserved", "settled_micro": 0},
            {**entry(12, -4500), "kind": "prehold", "settlement": "dispatched", "settled_micro": 0},
            {**entry(11, -4500), "kind": "prehold", "settlement": "zero_cost_released", "settled_micro": 0},
        ])
        rows = c.ledger().json()["rows"]
        assert [(r["settlement"], r["settled_micro"], r.get("shortfall_micro")) for r in rows] == [
            ("shortfall_open", 5000, 4905),
            ("partially_settled", 3000, None),
            ("pending_reconcile", None, None),
            ("reserved", None, None),
            ("dispatched", None, None),
            ("zero_cost_released", 0, None),
        ]


def test_empty_malformed_duplicate_and_cursor_distinguished():
    with account() as c:
        c.payload = logs([])
        data = c.ledger().json()
        assert data["status"] == "ok" and not data["rows"] and not data["partial"]
        c.payload = logs([entry(3), entry(3), entry(2, True), {**entry(1), "created_at": "not for display"}])
        data = c.ledger().json()
        assert data["partial"] and [r["id"] for r in data["rows"]] == [3]
        c.payload = {**logs([entry(i) for i in range(21, 1, -1)]), "next_before": 2}
        assert c.ledger().json()["next_before"] == 2
        c.payload = logs([entry(1)])
        data = c.ledger("?before=2").json()
        assert c.calls[-1][1] == ud.TRUSTED_WEB_ORIGIN + "/api/wallet/transactions?before=2"
        assert len(data["rows"]) == 1 and data["next_before"] is None
        for suffix in ("?before=0", "?before=2&before=3", "?user_id=2", "?before=9007199254740992"):
            assert c.ledger(suffix).status_code == 400
        assert len(c.calls) == 4


def test_no_mixed_identity_or_unknown_gateway():
    with account() as c:
        for c.base in ("https://draw.jiyan.ink.evil.invalid", "https://user@draw.jiyan.ink",
                       "http://draw.239020.xyz", "https://draw.jiyan.ink:8000"):
            assert c.ledger().json()["status"] == "unavailable"
            assert not c.wallet()["available"]
        c.base = ud.TRUSTED_API_ORIGIN
        c.mode = "device"
        assert c.ledger().json()["status"] == "unavailable"
        c.token = ""
        assert c.ledger().json()["status"] == "disconnected"
        assert not c.calls


def test_missing_authority_or_legacy_contract_never_returns_zero_or_session_data():
    with account() as c:
        for c.code in (None, 302, 401, 403, 404, 429, 502):
            c.payload = logs([entry(1)])
            resp = c.ledger()
            assert resp.json()["status"] != "ok" and not resp.json().get("rows")
            assert "not for display" not in resp.text
        c.code = 200
        for c.payload in ({}, {**logs([]), "status": "error"}, logs({}), {"wallet_logs": []},
                          {**logs([]), "micro_per_yuan": 1000000}):
            assert c.ledger().json()["status"] == "unavailable"


def test_account_change_during_request_discards_wallet_and_ledger():
    with account() as c:
        c.switch = True
        c.payload = logs([entry(1)])
        assert c.ledger().json()["status"] == "changed"
        c.payload = {"balance_micro": 123456, "balance_yuan": "12.35"}
        data = c.wallet()
        assert not data["available"] and data["balance_yuan"] is None


def test_known_wallet_contract_accepts_jiyan_site_name():
    assert ud._known_wallet_contract({"site_name": "极研"}) is True
    assert ud._known_wallet_contract({"site_name": "UrbanDraw"}) is True
    assert ud._known_wallet_contract({}) is True
    assert ud._known_wallet_contract({"site_name": "EvilRelay"}) is False
    assert ud._known_wallet_contract({"site_name": ""}) is False
    assert ud._known_wallet_contract({"site_name": None}) is False

    with account() as c:
        c.payload = {"balance_micro": 4500, "site_name": "极研"}
        res_ok = c.wallet()
        assert res_ok["available"] is True and res_ok["balance_yuan"] == "0.4500"

        c.payload = {**logs([entry(1)]), "site_name": "极研"}
        assert c.ledger().json()["status"] == "ok"

        c.payload = {"balance_micro": 4500, "site_name": "EvilRelay"}
        res_bad = c.wallet()
        assert res_bad["available"] is False and res_bad["balance_yuan"] is None

        c.payload = {**logs([entry(1)]), "site_name": "EvilRelay"}
        assert c.ledger().json()["status"] == "unavailable"
