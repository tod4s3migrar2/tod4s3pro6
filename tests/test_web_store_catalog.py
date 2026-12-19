import json
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

import web_store


@pytest.fixture
def app_server(monkeypatch):
    monkeypatch.setattr(
        web_store.sync_api,
        "app_identity_for_token",
        lambda token: {"user_id": 4242, "device_id": "device-1"}
        if token == "valid-mobile-token" else None,
    )
    monkeypatch.setattr(web_store.sync_api, "user_id_for_token", lambda _token: None)
    monkeypatch.setattr(web_store.sync_api, "app_access_ban", lambda *_args: None)
    server = ThreadingHTTPServer(("127.0.0.1", 0), web_store.StoreHandler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def _authorized(path, method="GET", body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Authorization": "Bearer valid-mobile-token"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    return Request(path, data=data, headers=headers, method=method)


def test_reseller_receipts_endpoints_require_auth_and_return_scoped_fields(app_server, monkeypatch):
    code = "T4S3-" + "A" * 24
    monkeypatch.setattr(web_store, "_RESELLER_RECEIPTS_LISTER", lambda user_id: {
        "role": "reseller" if user_id == 4242 else "denied",
        "receipts": [{
            "order_id": "receipt-001", "buyer_id": 8800, "buyer_name": "Comprador",
            "plan_title": "Premium 5 días", "days": 5, "status": "delivered",
            "activation_code": code, "can_reissue": True, "private_field": "no enviar",
        }],
    })
    hidden = []
    monkeypatch.setattr(web_store, "_RESELLER_RECEIPT_HIDER",
                        lambda user_id, order_id: hidden.append((user_id, order_id)) or True)
    reissued = []
    monkeypatch.setattr(web_store, "_RESELLER_RECEIPT_REISSUER", lambda user_id, order_id: (
        reissued.append((user_id, order_id)) or {"order_id": order_id, "activation_code": code}
    ))

    with urlopen(_authorized(f"{app_server}/api/app/reseller/receipts"), timeout=3) as response:
        payload = json.loads(response.read())
    assert payload["role"] == "reseller"
    assert payload["receipts"][0]["activation_code"] == code
    assert "private_field" not in json.dumps(payload)
    assert payload["receipts"][0]["can_reissue"] is False

    with urlopen(_authorized(f"{app_server}/api/app/reseller/receipts/hide", "POST",
                             {"order_id": "receipt-001"}), timeout=3) as response:
        assert json.loads(response.read())["hidden"] is True
    assert hidden == [(4242, "receipt-001")]

    with urlopen(_authorized(f"{app_server}/api/app/reseller/receipts/reissue", "POST",
                             {"order_id": "receipt-001"}), timeout=3) as response:
        payload = json.loads(response.read())
    assert payload["activation_code"] == code
    assert reissued == [(4242, "receipt-001")]

    with pytest.raises(HTTPError):
        urlopen(Request(f"{app_server}/api/app/reseller/receipts"), timeout=3)


def test_mobile_catalog_only_returns_active_app_visible_product_metadata(app_server, monkeypatch):
    monkeypatch.setattr(
        web_store,
        "_STORE_APP_CATALOG",
        lambda: [
            {
                "id": "visible-1", "kind": "file", "title": "Guía real",
                "description": "Descripción publicada", "category": "vip",
                "price_cup": 250, "referral_price": 40,
                "photo_file_id": "private-photo-id", "file_id": "private-file-id",
                "visible_en_app": True, "active": True, "popular": True,
            },
            {
                "id": "hidden-1", "kind": "file", "title": "Oculto",
                "file_id": "private-hidden-file", "visible_en_app": False, "active": True,
            },
            {
                "id": "paused-1", "kind": "file", "title": "Pausado",
                "file_id": "private-paused-file", "visible_en_app": True, "active": False,
            },
        ],
    )
    monkeypatch.setattr(web_store, "_STORE_BALANCE", lambda _user_id: 77)
    monkeypatch.setattr(
        web_store,
        "_PROFILE_CHECKER",
        lambda _user_id: {
            "referrals": 3, "referral_earned": 90, "referral_spent": 13,
            "purchase_points_balance": 4, "purchase_points_earned": 8,
            "purchase_points_spent": 4,
        },
    )
    monkeypatch.setattr(web_store, "_STORE_ORDERS", lambda _user_id: [])

    with urlopen(_authorized(f"{app_server}/api/app/store/catalog"), timeout=3) as response:
        payload = json.loads(response.read())

    assert payload["ok"] is True
    assert payload["balance"] == 77
    assert payload["referrals"] == 3
    assert payload["referral_earned"] == 90
    assert payload["referral_spent"] == 13
    assert payload["purchase_points_balance"] == 4
    assert payload["purchase_points_earned"] == 8
    assert payload["purchase_points_spent"] == 4
    assert payload["catalog"] == [{
        "id": "visible-1", "kind": "file", "title": "Guía real",
        "description": "Descripción publicada",
        "price_cup": 250, "referral_price": 40,
        "photo_available": True, "popular": True,
    }]
    assert all("category" not in item for item in payload["catalog"])
    assert "private-file-id" not in json.dumps(payload)
    assert "private-photo-id" not in json.dumps(payload)


def test_product_photo_requires_token_and_app_visibility(app_server, monkeypatch):
    image = b"\xff\xd8catalog-photo\xff\xd9"
    rows = [
        {"id": "public", "file_id": "delivery", "photo_file_id": "photo-1", "visible_en_app": True},
        {"id": "private", "file_id": "delivery-2", "photo_file_id": "photo-2", "visible_en_app": False},
    ]
    monkeypatch.setattr(web_store, "_STORE_APP_CATALOG", lambda: rows)
    called = []
    monkeypatch.setattr(
        web_store,
        "_telegram_file_bytes",
        lambda file_id, max_bytes: called.append((file_id, max_bytes)) or (image, "image/jpeg"),
    )

    request = _authorized(f"{app_server}/api/app/store/photo?product_id=public")
    with urlopen(request, timeout=3) as response:
        assert response.status == 200
        assert response.headers.get_content_type() == "image/jpeg"
        assert response.read() == image
    assert called == [("photo-1", 4 * 1024 * 1024)]

    with pytest.raises(HTTPError) as hidden:
        urlopen(_authorized(f"{app_server}/api/app/store/photo?product_id=private"), timeout=3)
    assert hidden.value.code == 404
    with pytest.raises(HTTPError) as unauthenticated:
        urlopen(f"{app_server}/api/app/store/photo?product_id=public", timeout=3)
    assert unauthenticated.value.code == 401


def test_mobile_referral_endpoint_uses_real_backend_link(app_server, monkeypatch):
    monkeypatch.setattr(web_store.sync_api, "premium_activation_status", lambda *_args: "pending")
    monkeypatch.setattr(
        web_store,
        "_PROFILE_CHECKER",
        lambda _user_id: {
            "premium": False, "plan": "free", "expires": "", "expires_at": "",
            "days_remaining": None, "referrals": 3, "referral_earned": 90,
            "referral_spent": 13, "purchase_points_balance": 4,
            "purchase_points_earned": 8, "purchase_points_spent": 4,
        },
    )
    monkeypatch.setattr(
        web_store, "_REFERRAL_LINK_CHECKER",
        lambda user_id: f"https://t.me/Tod4S3Bot?start=ref_{user_id}",
    )

    with urlopen(_authorized(f"{app_server}/api/app/profile"), timeout=3) as response:
        payload = json.loads(response.read())

    assert payload["referral_link"] == "https://t.me/Tod4S3Bot?start=ref_4242"
    assert payload["referrals"] == 3
    assert payload["purchase_points_balance"] == 4


def test_mobile_redemption_returns_delivery_result_and_safe_order(app_server, monkeypatch):
    order = {
        "id": "order-1", "user_id": 4242, "buyer_name": "Ana", "username": "ana",
        "item_id": "file-1", "status": "processing", "method": "saldo de referidos",
        "amount_referral": 30, "created_at": "2026-12-07T10:00:00Z",
        "item": {
            "id": "file-1", "kind": "file", "title": "Archivo",
            "filename": "archivo.pdf", "file_id": "private-file-id",
        },
    }
    monkeypatch.setattr(web_store, "_STORE_REDEEM", lambda *_args: (True, "ok", order, 50))
    delivered_orders = []
    monkeypatch.setattr(
        web_store, "_STORE_DELIVER_ORDER",
        lambda value: delivered_orders.append(value) or True,
    )

    with urlopen(_authorized(
        f"{app_server}/api/app/store/redeem", "POST",
        {"item_id": "file-1", "request_id": "a" * 32},
    ), timeout=3) as response:
        payload = json.loads(response.read())

    assert response.status == 201
    assert payload["ok"] is True
    assert payload["delivered"] is True
    assert payload["balance"] == 50
    assert payload["order"]["item"] == {
        "id": "file-1", "kind": "file", "title": "Archivo", "filename": "archivo.pdf",
    }
    assert "private-file-id" not in json.dumps(payload)
    assert delivered_orders == [order]


def test_mobile_cash_order_uses_manual_bot_payment_flow(app_server, monkeypatch):
    order = {
        "id": "order-2", "user_id": 4242, "item_id": "file-2", "status": "awaiting_method",
        "original_price_cup": 120, "discount_cup": 20, "purchase_points_used": 1,
        "amount_cup": 100, "amount_referral": 0,
        "item": {"id": "file-2", "kind": "file", "title": "Manual", "filename": "manual.pdf"},
    }
    created = []
    notified = []
    monkeypatch.setattr(
        web_store, "_STORE_CASH_ORDER",
        lambda user_id, item_id, name, username, request_id, use_points: (
            created.append((user_id, item_id, request_id, use_points)) or order
        ),
    )
    monkeypatch.setattr(
        web_store, "_STORE_CASH_ORDER_NOTIFIER",
        lambda value: notified.append(value) or True,
    )

    with urlopen(_authorized(
        f"{app_server}/api/app/store/order", "POST",
        {"item_id": "file-2", "request_id": "d" * 32, "use_purchase_points": True},
    ), timeout=3) as response:
        payload = json.loads(response.read())

    assert response.status == 201
    assert payload["ok"] is True and payload["notified"] is True
    assert created == [(4242, "file-2", "d" * 32, True)]
    assert notified == [order]


def test_mobile_premium_order_is_authenticated_and_sent_for_admin_review(app_server, monkeypatch):
    created, notified = [], []
    order = {
        "id": "premium-order-1", "user_id": 4242, "status": "awaiting_receipt",
        "amount_cup": 500, "reseller_user_id": 777, "reseller_commission_percent": 20,
        "reseller_commission_cup": 100, "owner_amount_due_cup": 400,
        "commission_settlement_mode": "retained_at_source",
    }

    def create(user_id, plan_id, name, username, method, request_id):
        created.append((user_id, plan_id, name, username, method, request_id))
        return order

    monkeypatch.setattr(web_store, "_STORE_APP_PREMIUM_ORDER", create)
    monkeypatch.setattr(
        web_store, "_STORE_APP_PREMIUM_ORDER_NOTIFIER",
        lambda value: notified.append(value) or True,
    )
    with urlopen(_authorized(f"{app_server}/api/app/premium/order", "POST", {
        "plan_id": "premium-30", "name": "Ana", "username": "ana",
        "method": "Transfermóvil", "request_id": "c" * 32,
    }), timeout=3) as response:
        payload = json.loads(response.read())
        assert response.status == 201

    assert payload == {
        "ok": True, "order_id": "premium-order-1", "status": "awaiting_receipt",
        "amount_cup": 500, "reseller_sale": True, "reseller_commission_cup": 100,
        "owner_amount_due_cup": 400, "notified": True,
    }
    assert created == [(4242, "premium-30", "Ana", "ana", "Transfermóvil", "c" * 32)]
    assert notified == [order]
    with pytest.raises(HTTPError) as unauthenticated:
        urlopen(Request(f"{app_server}/api/app/premium/order", data=b"{}", method="POST"), timeout=3)
    assert unauthenticated.value.code == 401


def test_mobile_cash_order_fully_covered_by_points_delivers_once_on_idempotent_retry(app_server, monkeypatch):
    order = {
        "id": "order-free", "user_id": 4242, "item_id": "file-free", "status": "processing",
        "original_price_cup": 100, "discount_cup": 100, "purchase_points_used": 50,
        "amount_cup": 0, "amount_referral": 0,
        "item": {"id": "file-free", "kind": "file", "title": "Gratis con puntos", "filename": "free.pdf"},
    }
    created = []
    delivered = []
    notified = []
    monkeypatch.setattr(
        web_store, "_STORE_CASH_ORDER",
        lambda user_id, item_id, name, username, request_id, use_points:
            created.append((request_id, use_points)) or dict(order),
    )
    monkeypatch.setattr(web_store, "_STORE_CASH_ORDER_NOTIFIER", lambda value: notified.append(value) or True)
    monkeypatch.setattr(
        web_store, "_STORE_DELIVER_ORDER",
        lambda value: delivered.append(value["id"]) or order.update(status="delivered") or True,
    )
    monkeypatch.setattr(web_store, "_STORE_ORDER", lambda _user_id, _order_id: dict(order))

    request_body = {"item_id": "file-free", "request_id": "f" * 32, "use_purchase_points": True}
    for _ in range(2):
        with urlopen(_authorized(f"{app_server}/api/app/store/order", "POST", request_body), timeout=3) as response:
            payload = json.loads(response.read())
        assert response.status == 201
        assert payload["ok"] is True
        assert payload["delivered"] is True
        assert payload["notified"] is True
        assert payload["order"]["amount_cup"] == 0
        assert payload["order"]["discount_cup"] == 100

    assert created == [("f" * 32, True), ("f" * 32, True)]
    assert delivered == ["order-free"]
    assert notified == []


def test_mobile_redemption_does_not_charge_when_delivery_bridge_is_unavailable(app_server, monkeypatch):
    charged = []
    monkeypatch.setattr(
        web_store, "_STORE_REDEEM",
        lambda *_args: charged.append(True) or (True, "ok", {}, 0),
    )
    monkeypatch.setattr(web_store, "_STORE_DELIVER_ORDER", None)

    with pytest.raises(HTTPError) as unavailable:
        urlopen(_authorized(
            f"{app_server}/api/app/store/redeem", "POST",
            {"item_id": "file-1", "request_id": "e" * 32},
        ), timeout=3)

    assert unavailable.value.code == 503
    assert charged == []


def test_reseller_status_is_authenticated_and_returns_only_safe_fields(app_server, monkeypatch):
    called = []
    monkeypatch.setattr(web_store, "_RESELLER_STATUS_CHECKER", lambda user_id: called.append(user_id) or {
        "application": {"id": "a" * 16, "name": "Ana", "status": "pending", "contact": "private"},
        "reseller": {"status": "approved", "commission_percent": 20, "balance_cup": 0,
                     "total_earned_cup": 100, "total_retained_cup": 100,
                     "total_paid_cup": 0, "private": "secret"},
        "premium_plans": [
            {"id": "premium-30", "title": "30 días", "days": 30, "price_cup": 500,
             "referral_price": 900, "private": "hidden"},
            {"id": "bad-id", "title": "Oculto", "days": 30, "price_cup": 500},
        ],
        "default_commission_percent": 7, "reseller_link": "https://evil.example/steal",
        "private_data": "secret",
    })
    with urlopen(_authorized(f"{app_server}/api/app/reseller/status"), timeout=3) as response:
        payload = json.loads(response.read())
    assert payload["ok"] is True
    assert called == [4242]
    assert payload["application"] == {"id": "a" * 16, "name": "Ana", "status": "pending"}
    assert payload["reseller"] == {"status": "approved"}
    assert payload["premium_plans"] == [{
        "id": "premium-30", "title": "30 días", "days": 30, "price_cup": 500,
    }]
    assert payload["reseller_link"] == ""
    assert "default_commission_percent" not in payload
    assert "commission_percent" not in json.dumps(payload)
    assert "balance_cup" not in json.dumps(payload)
    assert "private_data" not in payload
    with pytest.raises(HTTPError) as unauthenticated:
        urlopen(f"{app_server}/api/app/reseller/status", timeout=3)
    assert unauthenticated.value.code == 401


def test_reseller_premium_order_uses_authenticated_reseller_and_hides_commission(app_server, monkeypatch):
    created, notified = [], []
    order = {
        "id": "reseller-order-1", "user_id": 7654321, "status": "awaiting_receipt",
        "amount_cup": 500, "owner_amount_due_cup": 400,
        "reseller_commission_cup": 100, "reseller_commission_percent": 20,
    }

    def create(reseller_id, buyer_id, plan_id, method, request_id):
        created.append((reseller_id, buyer_id, plan_id, method, request_id))
        return order

    monkeypatch.setattr(web_store, "_STORE_RESELLER_PREMIUM_ORDER", create)
    monkeypatch.setattr(web_store, "_STORE_RESELLER_PREMIUM_ORDER_NOTIFIER",
                        lambda value: notified.append(value) or True)
    with urlopen(_authorized(f"{app_server}/api/app/reseller/order", "POST", {
        "reseller_id": 999999, "buyer_id": "7654321", "plan_id": "premium-30",
        "method": "Transfermóvil", "request_id": "b" * 32,
    }), timeout=3) as response:
        payload = json.loads(response.read())
        assert response.status == 201

    assert payload == {
        "ok": True, "order_id": "reseller-order-1", "status": "awaiting_receipt",
        "amount_cup": 500, "owner_amount_due_cup": 400, "notified": True,
    }
    assert created == [(4242, 7654321, "premium-30", "Transfermóvil", "b" * 32)]
    assert notified == [order]
    assert "commission" not in json.dumps(payload).lower()
    with urlopen(_authorized(f"{app_server}/api/app/reseller/order", "POST", {
        "buyer_id": "@ana_ventas", "plan_id": "premium-30",
        "method": "Transfermóvil", "request_id": "c" * 32,
    }), timeout=3) as response:
        assert response.status == 201
    assert created[-1] == (4242, "@ana_ventas", "premium-30", "Transfermóvil", "c" * 32)

    monkeypatch.setattr(web_store, "_STORE_RESELLER_PREMIUM_ORDER",
                        lambda *_args: {"_error": "buyer_has_open_order"})
    with pytest.raises(HTTPError) as pending_order:
        urlopen(_authorized(f"{app_server}/api/app/reseller/order", "POST", {
            "buyer_id": "7654321", "plan_id": "premium-30",
            "method": "Transfermóvil", "request_id": "d" * 32,
        }), timeout=3)
    assert pending_order.value.code == 409
    assert json.loads(pending_order.value.read())["error"] == "buyer_has_open_order"
    with pytest.raises(HTTPError) as invalid:
        urlopen(_authorized(f"{app_server}/api/app/reseller/order", "POST", {
            "buyer_id": "0", "plan_id": "premium-30", "method": "Otro",
            "request_id": "b" * 32,
        }), timeout=3)
    assert invalid.value.code == 400
    with pytest.raises(HTTPError) as malformed_method:
        urlopen(_authorized(f"{app_server}/api/app/reseller/order", "POST", {
            "buyer_id": "7654321", "plan_id": "premium-30", "method": [],
            "request_id": "b" * 32,
        }), timeout=3)
    assert malformed_method.value.code == 400
    assert len(created) == 2
    with pytest.raises(HTTPError) as unauthenticated:
        urlopen(Request(f"{app_server}/api/app/reseller/order", data=b"{}", method="POST"), timeout=3)
    assert unauthenticated.value.code == 401


def test_reseller_application_uses_token_identity_and_notifies_only_new_application(app_server, monkeypatch):
    submitted, notified = [], []

    def submit(user_id, name, contact, proposal, request_id):
        submitted.append((user_id, name, contact, proposal, request_id))
        return {"id": "f" * 16, "name": name, "status": "pending", "created_at": "now"}, "created"

    monkeypatch.setattr(web_store, "_RESELLER_APPLICATION_SUBMITTER", submit)
    monkeypatch.setattr(web_store, "_RESELLER_APPLICATION_NOTIFIER", lambda row: notified.append(row) or True)
    with urlopen(_authorized(f"{app_server}/api/app/reseller/apply", "POST", {
        "user_id": 999999, "name": "Ana", "contact": "@ana",
        "proposal": "Quiero vender a mis clientes", "request_id": "a" * 32,
    }), timeout=3) as response:
        payload = json.loads(response.read())
        assert response.status == 201
    assert payload["ok"] is True
    assert submitted == [(4242, "Ana", "@ana", "Quiero vender a mis clientes", "a" * 32)]
    assert len(notified) == 1
    assert "contact" not in payload["application"]
