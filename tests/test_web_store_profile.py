import json
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.request import Request, urlopen

import web_store


def test_profile_endpoint_exposes_authoritative_premium_state(monkeypatch):
    monkeypatch.setattr(
        web_store.sync_api,
        "user_id_for_token",
        lambda token: 4242 if token == "valid-mobile-token" else None,
    )
    monkeypatch.setattr(
        web_store.sync_api,
        "app_identity_for_token",
        lambda token: {"user_id": 4242, "device_id": "device-1"}
        if token == "valid-mobile-token" else None,
    )
    monkeypatch.setattr(web_store.sync_api, "premium_activation_status", lambda *args: "pending")
    monkeypatch.setattr(
        web_store,
        "_PROFILE_CHECKER",
        lambda user_id: {
            "premium": True,
            "plan": "premium",
            "expires": "31/12/2026",
            "expires_at": "2027-01-01T00:00:00+00:00",
            "days_remaining": 61,
        },
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), web_store.StoreHandler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    url = f"http://127.0.0.1:{server.server_port}/api/app/profile"
    try:
        request = Request(url, headers={"Authorization": "Bearer valid-mobile-token"})
        with urlopen(request, timeout=3) as response:
            assert response.status == 200
            assert json.loads(response.read()) == {
                "user_id": 4242,
                "premium": True,
                "plan": "premium",
                "expires": "31/12/2026",
                "days_remaining": 61,
                "premium_verified": False,
                "data_packages": [
                    {"id": "100mb", "name": "100 MB", "bytes": 100 * 1024 ** 2, "referrals": 1},
                    {"id": "200mb", "name": "200 MB", "bytes": 200 * 1024 ** 2, "referrals": 2},
                    {"id": "300mb", "name": "300 MB", "bytes": 300 * 1024 ** 2, "referrals": 3},
                    {"id": "400mb", "name": "400 MB", "bytes": 400 * 1024 ** 2, "referrals": 4},
                    {"id": "1gb", "name": "1 GB", "bytes": 1024 ** 3, "referrals": 5},
                    {"id": "2gb", "name": "2 GB", "bytes": 2 * 1024 ** 3, "referrals": 6},
                    {"id": "3gb", "name": "3 GB", "bytes": 3 * 1024 ** 3, "referrals": 8},
                    {"id": "5gb", "name": "5 GB", "bytes": 5 * 1024 ** 3, "referrals": 10},
                    {"id": "10gb", "name": "10 GB", "bytes": 10 * 1024 ** 3, "referrals": 15},
                ],
            }
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_profile_endpoint_exposes_validated_free_quota_metrics(monkeypatch):
    monkeypatch.setattr(web_store.sync_api, "user_id_for_token", lambda token: 4242 if token == "free-mobile" else None)
    monkeypatch.setattr(
        web_store.sync_api,
        "app_identity_for_token",
        lambda token: {"user_id": 4242, "device_id": "device-free"} if token == "free-mobile" else None,
    )
    monkeypatch.setattr(
        web_store,
        "_PROFILE_CHECKER",
        lambda user_id: {
            "premium": False,
            "plan": "free",
            "expires": "",
            "expires_at": "",
            "days_remaining": None,
            "data_package_credits": 7,
            "data_bonus_remaining_bytes": 1234,
            "data_packages": [{"id": "1gb", "name": "Manipulado", "bytes": 1, "referrals": 0}],
            "quota": {
                "limit_bytes": 1024,
                "used_bytes": 256,
                "remaining_bytes": 768,
                "percent_used": 25,
                "reset_in_seconds": 3600,
            },
        },
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), web_store.StoreHandler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    url = f"http://127.0.0.1:{server.server_port}/api/app/profile"
    try:
        request = Request(url, headers={"Authorization": "Bearer free-mobile"})
        with urlopen(request, timeout=3) as response:
            payload = json.loads(response.read())
        assert payload["quota"] == {
            "limit_bytes": 1024,
            "used_bytes": 256,
            "remaining_bytes": 768,
            "percent_used": 25,
            "reset_in_seconds": 3600,
        }
        assert payload["premium"] is False
        assert payload["user_id"] == 4242
        assert payload["premium_verified"] is False
        assert payload["data_package_credits"] == 7
        assert payload["data_bonus_remaining_bytes"] == 1234
        assert payload["data_packages"] == [
            {"id": "100mb", "name": "100 MB", "bytes": 100 * 1024 ** 2, "referrals": 1},
            {"id": "200mb", "name": "200 MB", "bytes": 200 * 1024 ** 2, "referrals": 2},
            {"id": "300mb", "name": "300 MB", "bytes": 300 * 1024 ** 2, "referrals": 3},
            {"id": "400mb", "name": "400 MB", "bytes": 400 * 1024 ** 2, "referrals": 4},
            {"id": "1gb", "name": "1 GB", "bytes": 1024 ** 3, "referrals": 5},
            {"id": "2gb", "name": "2 GB", "bytes": 2 * 1024 ** 3, "referrals": 6},
            {"id": "3gb", "name": "3 GB", "bytes": 3 * 1024 ** 3, "referrals": 8},
            {"id": "5gb", "name": "5 GB", "bytes": 5 * 1024 ** 3, "referrals": 10},
            {"id": "10gb", "name": "10 GB", "bytes": 10 * 1024 ** 3, "referrals": 15},
        ]
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)
