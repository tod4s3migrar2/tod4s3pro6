"""Estado compartido y autenticación mínima para el cliente Tod4S3 Sync."""
from __future__ import annotations

import hashlib
import copy
import json
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.getenv("BOT_DATA_DIR", "/data"))
STATE_FILE = Path(os.getenv("SYNC_APP_STATE_FILE", str(DATA_DIR / "sync_app.json")))
_LOCK = threading.RLock()
_PAIRING_TTL = 10 * 60
_TOKEN_TTL = 365 * 24 * 60 * 60  # caduca tras un año sin actividad, no desde el pairing inicial


def configure_state_file(path: str | Path) -> None:
    """Use the bot's final persistent path, preserving existing state on first migration."""
    global STATE_FILE
    target = Path(path)
    with _LOCK:
        current = Path(STATE_FILE)
        if current.resolve() == target.resolve():
            return
        if not target.exists() and current.exists():
            # Preserve issued activation hashes when configuration is loaded after
            # this module or when the bot has to fall back to its writable data dir.
            payload = current.read_bytes()
            json.loads(payload)
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix="sync_app_migrate_", suffix=".json", dir=str(target.parent)
            )
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, target)
            finally:
                try:
                    os.unlink(tmp_name)
                except FileNotFoundError:
                    pass
        STATE_FILE = target


def _default_state() -> dict[str, Any]:
    return {"pairings": {}, "tokens": {}, "deliveries": {}, "premium_activations": {},
            "app_bans": {"users": {}, "devices": {}}, "app_ban_history": [],
            "app_support_messages": [], "app_update_rejections": {"counters": {}, "requests": {}},
            "app_update_bans": [], "app_announcements": []}


def _read() -> dict[str, Any]:
    try:
        raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            state = _default_state()
            state.update({k: v for k, v in raw.items() if k in state})
            return state
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        pass
    return _default_state()


def _write(state: dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="sync_app_", suffix=".json", dir=str(STATE_FILE.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, STATE_FILE)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def _announcement_copy(item: dict[str, Any], user_id: int) -> dict[str, Any]:
    responses = item.get("responses", {}) if isinstance(item.get("responses"), dict) else {}
    dismissed = item.get("dismissed_by", {}) if isinstance(item.get("dismissed_by"), dict) else {}
    response = responses.get(str(int(user_id)))
    return {
        "id": str(item.get("id", "")), "title": str(item.get("title", "")),
        "body": str(item.get("body", "")), "icon": str(item.get("icon", "📢")),
        "action_label": str(item.get("action_label", "")), "action_url": str(item.get("action_url", "")),
        "survey": copy.deepcopy(item.get("survey")) if isinstance(item.get("survey"), dict) else None,
        "created_at": int(item.get("created_at", 0) or 0), "expires_at": int(item.get("expires_at", 0) or 0),
        "dismissed": str(int(user_id)) in dismissed, "responded": isinstance(response, dict),
        "selected_option": response.get("option") if isinstance(response, dict) else None,
    }


def create_app_announcement(title: str, body: str, icon: str = "📢",
                            action_label: str = "", action_url: str = "",
                            survey_question: str = "", survey_options: list[str] | None = None,
                            expires_at: int = 0) -> dict[str, Any]:
    """Crea un anuncio APK acotado y persistente desde el panel administrativo."""
    title, body, icon = str(title or "").strip(), str(body or "").strip(), str(icon or "📢").strip()
    action_label, action_url = str(action_label or "").strip(), str(action_url or "").strip()
    question = str(survey_question or "").strip()
    options = [str(value).strip() for value in (survey_options or []) if str(value).strip()]
    if not 1 <= len(title) <= 120 or not 1 <= len(body) <= 3500:
        raise ValueError("invalid_announcement_text")
    if len(icon) > 8 or len(action_label) > 48 or len(action_url) > 2048:
        raise ValueError("invalid_announcement_fields")
    if action_url and not re.fullmatch(r"https?://[^\s<>]+", action_url, re.IGNORECASE):
        raise ValueError("invalid_announcement_url")
    if question or options:
        if not 1 <= len(question) <= 300 or not 2 <= len(options) <= 8:
            raise ValueError("invalid_announcement_survey")
        if any(len(option) > 120 for option in options) or len(set(options)) != len(options):
            raise ValueError("invalid_announcement_survey")
    else:
        question, options = "", []
    expires_at = int(expires_at or 0)
    now = int(time.time())
    if expires_at and expires_at <= now:
        raise ValueError("invalid_announcement_expiry")
    item = {"id": "apk_" + secrets.token_urlsafe(9), "title": title, "body": body,
            "icon": icon or "📢", "action_label": action_label, "action_url": action_url,
            "survey": {"question": question, "options": options} if options else None,
            "created_at": now, "expires_at": expires_at, "dismissed_by": {}, "responses": {}}
    with _LOCK:
        state = _read()
        rows = state.get("app_announcements", [])
        if not isinstance(rows, list):
            rows = []
        state["app_announcements"] = [row for row in rows if isinstance(row, dict)][-49:] + [item]
        _write(state)
    return _announcement_copy(item, 0)


def app_announcements_for_user(user_id: int) -> list[dict[str, Any]]:
    now = int(time.time())
    with _LOCK:
        rows = _read().get("app_announcements", [])
        if not isinstance(rows, list):
            return []
        result = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            expiry = int(row.get("expires_at", 0) or 0)
            dismissed = row.get("dismissed_by", {}) if isinstance(row.get("dismissed_by"), dict) else {}
            if (not expiry or expiry > now) and str(int(user_id)) not in dismissed:
                result.append(_announcement_copy(row, user_id))
        return result


def app_announcements_for_admin() -> list[dict[str, Any]]:
    """Snapshot administrativo sin exponer respuestas privadas de usuarios."""
    with _LOCK:
        rows = _read().get("app_announcements", [])
        if not isinstance(rows, list):
            return []
        result = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            item = _announcement_copy(row, 0)
            item["response_count"] = len(row.get("responses", {})) if isinstance(row.get("responses"), dict) else 0
            result.append(item)
        return result


def delete_app_announcement(announcement_id: str) -> bool:
    """Elimina globalmente un anuncio desde el panel administrativo."""
    with _LOCK:
        state = _read()
        rows = state.get("app_announcements", [])
        if not isinstance(rows, list):
            return False
        kept = [row for row in rows if not (isinstance(row, dict) and row.get("id") == announcement_id)]
        if len(kept) == len(rows):
            return False
        state["app_announcements"] = kept
        _write(state)
        return True


def dismiss_app_announcement(user_id: int, announcement_id: str) -> bool:
    with _LOCK:
        state = _read()
        for row in state.get("app_announcements", []):
            if isinstance(row, dict) and row.get("id") == announcement_id:
                row.setdefault("dismissed_by", {})[str(int(user_id))] = int(time.time())
                _write(state)
                return True
        return False


def respond_app_announcement(user_id: int, announcement_id: str, option: int) -> dict[str, Any]:
    with _LOCK:
        state = _read()
        now = int(time.time())
        for row in state.get("app_announcements", []):
            if not isinstance(row, dict) or row.get("id") != announcement_id:
                continue
            if row.get("expires_at") and int(row.get("expires_at")) <= now:
                raise ValueError("announcement_expired")
            survey = row.get("survey") if isinstance(row.get("survey"), dict) else None
            options = survey.get("options", []) if survey else []
            if not isinstance(option, int) or isinstance(option, bool) or option < 0 or option >= len(options):
                raise ValueError("invalid_survey_option")
            responses = row.setdefault("responses", {})
            key = str(int(user_id))
            if key in responses:
                return {"responded": True, "option": int(responses[key].get("option", -1))}
            responses[key] = {"option": option, "responded_at": now}
            _write(state)
            return {"responded": True, "option": option}
        raise ValueError("announcement_not_found")


def create_pairing_code(user_id: int) -> str:
    """Crea un código de un solo uso que caduca en diez minutos."""
    with _LOCK:
        state = _read()
        now = int(time.time())
        pairings = {
            code: item for code, item in state["pairings"].items()
            if isinstance(item, dict) and int(item.get("expires_at", 0)) > now
        }
        code = secrets.token_hex(4).upper()
        pairings[code] = {"user_id": int(user_id), "expires_at": now + _PAIRING_TTL}
        state["pairings"] = pairings
        _write(state)
        return code


def consume_pairing_code(code: str, device_id: str) -> str | None:
    """Intercambia el código por un token persistente del dispositivo."""
    code = str(code or "").strip().upper()
    device_id = str(device_id or "").strip()[:128]
    if not code or not device_id:
        return None
    with _LOCK:
        state = _read()
        item = state["pairings"].get(code)
        if not isinstance(item, dict) or int(item.get("expires_at", 0)) <= int(time.time()):
            state["pairings"].pop(code, None)
            _write(state)
            return None
        token = "t4s3_" + secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        user_id = int(item["user_id"])
        if _app_access_ban_in_state(state, user_id, device_id):
            return None
        state["tokens"][token_hash] = {
            "user_id": user_id,
            "device_id": device_id,
            "created_at": int(time.time()),
            "last_seen_at": int(time.time()),
        }
        state["pairings"].pop(code, None)
        _write(state)
        return token


def support_identity_from_pairing(code: str, device_id: str) -> dict[str, Any] | None:
    """Authenticate a support request from a valid, unconsumed app pairing code."""
    code = str(code or "").strip().upper()
    device_id = str(device_id or "").strip()[:128]
    if not re.fullmatch(r"[0-9A-F]{8}", code) or not device_id or any(ord(char) < 32 for char in device_id):
        return None
    with _LOCK:
        state = _read()
        item = state.get("pairings", {}).get(code)
        if not isinstance(item, dict) or int(item.get("expires_at", 0) or 0) <= int(time.time()):
            return None
        try:
            user_id = int(item.get("user_id", 0))
        except (TypeError, ValueError):
            return None
        if user_id <= 0:
            return None
        return {"user_id": user_id, "device_id": device_id}


def revoke_token(token: str) -> bool:
    token_hash = hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()
    with _LOCK:
        state = _read()
        removed = state["tokens"].pop(token_hash, None) is not None
        if removed:
            _write(state)
        return removed


def user_id_for_token(token: str) -> int | None:
    identity = app_identity_for_token(token)
    return identity["user_id"] if identity else None


def app_identity_for_token(token: str) -> dict[str, Any] | None:
    token_hash = hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()
    with _LOCK:
        state = _read()
        item = state["tokens"].get(token_hash)
        if not isinstance(item, dict):
            return None
        now = int(time.time())
        created_at = int(item.get("created_at", 0) or 0)
        last_seen_at = int(item.get("last_seen_at", 0) or created_at)
        if last_seen_at + _TOKEN_TTL <= now:
            state["tokens"].pop(token_hash, None)
            _write(state)
            return None
        user_id = int(item.get("user_id", 0))
        device_id = str(item.get("device_id", "")).strip()[:128]
        if user_id <= 0 or not device_id:
            return None
        if now - int(item.get("last_seen_at", 0) or 0) >= 60:
            item["last_seen_at"] = now
            _write(state)
        return {"user_id": user_id, "device_id": device_id}


def _validate_premium_activation_expiry(user_id: int, expires_at: str | None) -> tuple[int, str]:
    user_id = int(user_id)
    if user_id <= 0:
        raise ValueError("invalid_user_id")
    normalized_expiry = str(expires_at or "").strip()
    if normalized_expiry:
        from datetime import datetime, timezone
        expiry = datetime.fromisoformat(normalized_expiry)
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry <= datetime.now(timezone.utc):
            raise ValueError("activation_expired")
    return user_id, normalized_expiry


def prepare_premium_activation_token(user_id: int, expires_at: str | None = None) -> str:
    """Create a candidate code without changing the currently active claim token."""
    _validate_premium_activation_expiry(user_id, expires_at)
    return "T4S3-" + secrets.token_hex(12).upper()


def activate_prepared_premium_activation_token(user_id: int, code: str,
                                               expires_at: str | None = None) -> None:
    """Atomically activate a previously prepared candidate after its receipt is persisted."""
    user_id, normalized_expiry = _validate_premium_activation_expiry(user_id, expires_at)
    code = str(code or "")
    if not re.fullmatch(r"T4S3-[A-F0-9]{24}", code):
        raise ValueError("invalid_activation_code")
    digest = hashlib.sha256(code.encode("ascii")).hexdigest()
    with _LOCK:
        state = _read()
        records = state.get("premium_activations", {})
        if not isinstance(records, dict):
            records = {}
        records[str(user_id)] = {
            "token_hash": digest,
            "user_id": user_id,
            "expires_at": normalized_expiry,
            "issued_at": int(time.time()),
            # La reemisión por el administrador autoriza explícitamente la
            # migración después de reinstalar o actualizar la APK.
            "device_id": "",
            "verified_at": None,
        }
        state["premium_activations"] = records
        _write(state)


def premium_activation_token_matches(user_id: int, code: str) -> bool:
    """Check whether a candidate's hash is the active claim token for this user."""
    try:
        user_id = int(user_id)
        code = str(code or "")
        if user_id <= 0 or not re.fullmatch(r"T4S3-[A-F0-9]{24}", code):
            return False
        digest = hashlib.sha256(code.encode("ascii")).hexdigest()
        with _LOCK:
            records = _read().get("premium_activations", {})
            record = records.get(str(user_id)) if isinstance(records, dict) else None
            return isinstance(record, dict) and secrets.compare_digest(
                str(record.get("token_hash", "")), digest,
            )
    except (TypeError, ValueError, UnicodeEncodeError):
        return False


def issue_premium_activation_token(user_id: int, expires_at: str | None = None) -> str:
    """Emite un código de un solo usuario y permite migrarlo al móvil actual."""
    code = prepare_premium_activation_token(user_id, expires_at)
    activate_prepared_premium_activation_token(user_id, code, expires_at)
    return code


def revoke_premium_activation(user_id: int) -> bool:
    with _LOCK:
        state = _read()
        records = state.get("premium_activations", {})
        removed = isinstance(records, dict) and records.pop(str(int(user_id)), None) is not None
        if removed:
            state["premium_activations"] = records
            _write(state)
        return bool(removed)


def premium_activation_status(user_id: int, device_id: str = "", expires_at: str | None = None) -> str:
    """Return a non-secret status for admin/profile views."""
    with _LOCK:
        record = _read().get("premium_activations", {}).get(str(int(user_id)))
        if not isinstance(record, dict) or not record.get("token_hash"):
            return "missing"
        record_expiry = str(record.get("expires_at", ""))
        if expires_at is not None and record_expiry != str(expires_at):
            return "expired"
        if record_expiry:
            from datetime import datetime, timezone
            try:
                expiry = datetime.fromisoformat(record_expiry)
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
            except ValueError:
                return "expired"
            if expiry <= datetime.now(timezone.utc):
                return "expired"
        bound_device = str(record.get("device_id", ""))
        if bound_device and device_id and not secrets.compare_digest(bound_device, device_id):
            return "other_device"
        return "verified" if bound_device and record.get("verified_at") else "pending"


def premium_activation_entitlement(user_id: int, device_id: str) -> dict[str, Any] | None:
    """Return only a live, device-bound Premium grant, never its activation secret."""
    with _LOCK:
        record = _read().get("premium_activations", {}).get(str(int(user_id)))
        if not isinstance(record, dict) or not record.get("token_hash") or not record.get("verified_at"):
            return None
        bound_device = str(record.get("device_id", ""))
        device_id = str(device_id or "").strip()[:128]
        if not bound_device or not device_id or not secrets.compare_digest(bound_device, device_id):
            return None
        expires_at = str(record.get("expires_at", ""))
        if expires_at:
            from datetime import datetime, timezone
            try:
                expiry = datetime.fromisoformat(expires_at)
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
            except ValueError:
                return None
            if expiry <= datetime.now(timezone.utc):
                return None
        return {"expires_at": expires_at}


def claim_premium_activation_token(token: str, user_id: int, device_id: str,
                                  expires_at: str | None = None) -> tuple[bool, str]:
    """Verify the admin code against an active Premium assignment and bind it to this device."""
    code = str(token or "").strip().upper()
    device_id = str(device_id or "").strip()[:128]
    if not code or not device_id or int(user_id) <= 0:
        return False, "invalid_request"
    digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
    with _LOCK:
        state = _read()
        records = state.get("premium_activations", {})
        record = records.get(str(int(user_id))) if isinstance(records, dict) else None
        if not isinstance(record, dict) or not secrets.compare_digest(
                str(record.get("token_hash", "")), digest):
            return False, "invalid_token"
        token_expiry = str(record.get("expires_at", ""))
        # The issued secret is the authority for this claim. When the profile
        # checker is unavailable or reads a different plan snapshot, callers
        # may omit expires_at; the grant's own expiry is still enforced below.
        if expires_at is not None and token_expiry != str(expires_at):
            return False, "plan_changed"
        if token_expiry:
            from datetime import datetime, timezone
            try:
                expiry = datetime.fromisoformat(token_expiry)
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
            except ValueError:
                return False, "activation_expired"
            if expiry <= datetime.now(timezone.utc):
                return False, "activation_expired"
        bound_device = str(record.get("device_id", ""))
        if bound_device and not secrets.compare_digest(bound_device, device_id):
            return False, "device_mismatch"
        record["device_id"] = device_id
        record["verified_at"] = record.get("verified_at") or int(time.time())
        records[str(int(user_id))] = record
        state["premium_activations"] = records
        _write(state)
        return True, "verified"


def record_delivery(user_id: int, task_id: str, filename: str, size: int,
                    parts: list[str], *, storage_backend: str = "todus_native",
                    remote_delete_supported: bool = False,
                    kind: str | None = None, version_code: int | None = None,
                    version_name: str | None = None, sha256: str | None = None) -> None:
    """Publica una entrega reciente para el usuario vinculado."""
    if not parts:
        return
    with _LOCK:
        state = _read()
        key = str(int(user_id))
        deliveries = state["deliveries"].get(key, [])
        if not isinstance(deliveries, list):
            deliveries = []
        deliveries.insert(0, {
            "task_id": str(task_id),
            "source": "tod4s3_bot",
            "storage_backend": storage_backend if storage_backend in {"todus_native", "s3"} else "todus_native",
            "remote_delete_supported": bool(remote_delete_supported),
            "filename": str(filename or "archivo")[:180],
            "size": max(0, int(size or 0)),
            "parts": [str(url) for url in parts if str(url).startswith("https://")],
            "created_at": int(time.time()),
        })
        if kind:
            deliveries[0]["kind"] = str(kind)[:40]
        if version_code is not None:
            deliveries[0]["version_code"] = int(version_code)
        if version_name:
            deliveries[0]["version_name"] = str(version_name)[:40]
        if sha256:
            deliveries[0]["sha256"] = str(sha256).lower()[:64]
        state["deliveries"][key] = deliveries[:30]
        _write(state)


def deliveries_for_token(token: str) -> list[dict[str, Any]] | None:
    user_id = user_id_for_token(token)
    if user_id is None:
        return None
    with _LOCK:
        state = _read()
        rows = state["deliveries"].get(str(user_id), [])
        if not isinstance(rows, list):
            return []
        return [
            ({**row, "source": "tod4s3_bot"} if "source" not in row else row)
            for row in rows
            if isinstance(row, dict) and row.get("source", "tod4s3_bot") == "tod4s3_bot"
        ]


def deliveries_for_user(user_id: int) -> list[dict[str, Any]]:
    """Returns a copy of this user's bot deliveries for server-side cleanup."""
    with _LOCK:
        state = _read()
        rows = state["deliveries"].get(str(int(user_id)), [])
        if not isinstance(rows, list):
            return []
        return [dict(row) for row in rows if isinstance(row, dict)
                and row.get("source", "tod4s3_bot") == "tod4s3_bot"]


def all_deliveries_snapshot() -> dict[str, list[dict[str, Any]]]:
    """Snapshot de las filas del bot en todos los namespaces de usuario."""
    with _LOCK:
        state = _read()
        result: dict[str, list[dict[str, Any]]] = {}
        deliveries = state.get("deliveries", {})
        if not isinstance(deliveries, dict):
            return result
        for user_key, rows in deliveries.items():
            if not isinstance(rows, list):
                continue
            selected = [copy.deepcopy(row) for row in rows if isinstance(row, dict)
                        and row.get("source", "tod4s3_bot") == "tod4s3_bot"]
            if selected:
                result[str(user_key)] = selected
        return result


def all_deliveries_match_snapshot(expected_rows: dict[str, list[dict[str, Any]]]) -> bool:
    """Comprueba que las filas del bot no cambiaron desde el snapshot."""
    with _LOCK:
        state = _read()
        current: dict[str, list[dict[str, Any]]] = {}
        deliveries = state.get("deliveries", {})
        if isinstance(deliveries, dict):
            for user_key, rows in deliveries.items():
                if not isinstance(rows, list):
                    continue
                selected = [row for row in rows if isinstance(row, dict)
                            and row.get("source", "tod4s3_bot") == "tod4s3_bot"]
                if selected:
                    current[str(user_key)] = selected
        return current == expected_rows


def clear_all_deliveries(expected_rows: dict[str, list[dict[str, Any]]]) -> int | None:
    """Borra solo filas del bot si el snapshot global sigue intacto; None indica concurrencia."""
    with _LOCK:
        state = _read()
        deliveries = state.get("deliveries", {})
        if not isinstance(deliveries, dict):
            deliveries = {}
            state["deliveries"] = deliveries
        current: dict[str, list[dict[str, Any]]] = {}
        for user_key, rows in deliveries.items():
            if not isinstance(rows, list):
                continue
            selected = [row for row in rows if isinstance(row, dict)
                        and row.get("source", "tod4s3_bot") == "tod4s3_bot"]
            if selected:
                current[str(user_key)] = selected
        if current != expected_rows:
            return None
        removed = sum(len(rows) for rows in current.values())
        if not removed:
            return 0
        for user_key, rows in list(deliveries.items()):
            kept = [row for row in rows if not (
                isinstance(row, dict) and row.get("source", "tod4s3_bot") == "tod4s3_bot"
            )] if isinstance(rows, list) else rows
            if kept:
                deliveries[user_key] = kept
            else:
                deliveries.pop(user_key, None)
        _write(state)
        return removed


def clear_deliveries_for_user(user_id: int,
                              expected_rows: list[dict[str, Any]] | None = None) -> int | None:
    """Remove only unchanged bot rows; return None if rows changed since remote deletion."""
    with _LOCK:
        state = _read()
        key = str(int(user_id))
        rows = state["deliveries"].get(key, [])
        if not isinstance(rows, list):
            return 0
        bot_rows = [row for row in rows if isinstance(row, dict)
                    and row.get("source", "tod4s3_bot") == "tod4s3_bot"]
        if expected_rows is not None and bot_rows != expected_rows:
            return None
        kept = [row for row in rows if not (
            isinstance(row, dict) and row.get("source", "tod4s3_bot") == "tod4s3_bot"
        )]
        removed = len(bot_rows)
        if removed:
            if kept:
                state["deliveries"][key] = kept
            else:
                state["deliveries"].pop(key, None)
            _write(state)
        return removed


def delivery_for_user(user_id: int, task_id: str) -> dict[str, Any] | None:
    """Devuelve una copia de una entrega cuyo propietario ya se verificó."""
    with _LOCK:
        state = _read()
        rows = state["deliveries"].get(str(int(user_id)), [])
        if not isinstance(rows, list):
            return None
        for row in rows:
            if isinstance(row, dict) and (row.get("task_id") == task_id or
                    (not row.get("task_id") and legacy_delivery_id(row) == task_id)):
                return dict(row)
    return None


def legacy_delivery_id(row: dict[str, Any]) -> str:
    """Identificador estable para una entrega creada antes de guardar task_id."""
    material = json.dumps({"filename": row.get("filename", ""), "created_at": row.get("created_at", 0),
                           "parts": row.get("parts", [])}, ensure_ascii=False, sort_keys=True)
    return "legacy_" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]


def remove_delivery_by_identifier(user_id: int, identifier: str, expected_row: dict[str, Any]) -> bool:
    """Retira una entrega actual o antigua verificando que no haya cambiado."""
    with _LOCK:
        state = _read()
        key = str(int(user_id))
        rows = state["deliveries"].get(key, [])
        if not isinstance(rows, list):
            return False
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            current_id = row.get("task_id") or legacy_delivery_id(row)
            if current_id == identifier:
                if row != expected_row:
                    return False
                del rows[index]
                if rows:
                    state["deliveries"][key] = rows
                else:
                    state["deliveries"].pop(key, None)
                _write(state)
                return True
        return False


def has_delivery_without_task_id(user_id: int) -> bool:
    """Indica si hay entregas legacy que no pueden identificarse para borrado."""
    with _LOCK:
        state = _read()
        rows = state["deliveries"].get(str(int(user_id)), [])
        return isinstance(rows, list) and any(
            isinstance(row, dict)
            and row.get("source", "tod4s3_bot") == "tod4s3_bot"
            and (not isinstance(row.get("task_id"), str) or not row.get("task_id").strip())
            for row in rows
        )


def remove_delivery_for_user(user_id: int, task_id: str,
                             expected_row: dict[str, Any]) -> bool:
    """Elimina localmente la fila solo si no cambió durante el borrado remoto."""
    with _LOCK:
        state = _read()
        key = str(int(user_id))
        rows = state["deliveries"].get(key, [])
        if not isinstance(rows, list):
            return False
        for index, row in enumerate(rows):
            if isinstance(row, dict) and row.get("task_id") == task_id:
                if row != expected_row:
                    return False
                del rows[index]
                state["deliveries"][key] = rows
                _write(state)
                return True
    return False


def _app_access_ban_in_state(state: dict[str, Any], user_id: int | None,
                             device_id: str = "") -> dict[str, Any] | None:
    bans = state.get("app_bans", {})
    if not isinstance(bans, dict):
        return None
    user_bans = bans.get("users", {})
    device_bans = bans.get("devices", {})
    entry = user_bans.get(str(int(user_id))) if user_id is not None and isinstance(user_bans, dict) else None
    if isinstance(entry, dict):
        return {"scope": "telegram", "banned_at": int(entry.get("banned_at", 0) or 0),
                "reason": str(entry.get("reason", "telegram_ban"))}
    device_id = str(device_id or "").strip()[:128]
    entry = device_bans.get(device_id) if device_id and isinstance(device_bans, dict) else None
    if isinstance(entry, dict):
        return {"scope": "device", "banned_at": int(entry.get("banned_at", 0) or 0),
                "reason": str(entry.get("reason", "device_banned")),
                "ban_id": str(entry.get("ban_id", ""))}
    return None


def app_access_ban(user_id: int | None, device_id: str = "") -> dict[str, Any] | None:
    """Return a non-secret ban marker if either Telegram ID or device is blocked."""
    with _LOCK:
        return _app_access_ban_in_state(_read(), int(user_id) if user_id is not None else None, device_id)


def is_app_user_banned(user_id: int, device_id: str = "") -> bool:
    return app_access_ban(user_id, device_id) is not None


def pairing_code_ban(code: str, device_id: str) -> dict[str, Any] | None:
    """Check a pairing attempt before issuing a token, including device-only bans."""
    code = str(code or "").strip().upper()
    device_id = str(device_id or "").strip()[:128]
    if not code or not device_id:
        return None
    with _LOCK:
        state = _read()
        pairing = state.get("pairings", {}).get(code)
        if not isinstance(pairing, dict) or int(pairing.get("expires_at", 0)) <= int(time.time()):
            return None
        return _app_access_ban_in_state(state, int(pairing.get("user_id", 0)), device_id)


def ban_app_user(user_id: int, admin_id: int = 0) -> dict[str, Any]:
    """Ban a Telegram user and every mobile fingerprint currently linked to it."""
    user_id = int(user_id)
    admin_id = int(admin_id or 0)
    if user_id <= 0:
        raise ValueError("invalid_user_id")
    now = int(time.time())
    user_key = str(user_id)
    with _LOCK:
        state = _read()
        bans = state.get("app_bans", {})
        if not isinstance(bans, dict):
            bans = {"users": {}, "devices": {}}
        users = bans.get("users", {})
        devices = bans.get("devices", {})
        if not isinstance(users, dict):
            users = {}
        if not isinstance(devices, dict):
            devices = {}
        users[user_key] = {"banned_at": now, "banned_by": admin_id}
        device_ids: set[str] = set()
        for record in state.get("tokens", {}).values():
            if not isinstance(record, dict):
                continue
            owner = int(record.get("user_id", 0) or 0)
            device_id = str(record.get("device_id", "")).strip()[:128]
            if not device_id:
                continue
            if owner == user_id:
                device_ids.add(device_id)
        for device_id in device_ids:
            record = devices.get(device_id, {})
            record = dict(record) if isinstance(record, dict) else {}
            owners = {str(owner) for owner in record.get("user_ids", [])}
            owners.add(user_key)
            record.update({"user_ids": sorted(owners), "banned_at": now, "banned_by": admin_id})
            devices[device_id] = record
        bans["users"] = users
        bans["devices"] = devices
        state["app_bans"] = bans
        history = state.get("app_ban_history", [])
        history = history if isinstance(history, list) else []
        history.append({
            "action": "ban",
            "user_id": user_id,
            "device_ids": sorted(device_ids),
            "at": now,
            "admin_id": admin_id,
        })
        state["app_ban_history"] = history[-5000:]
        _write(state)
        return {"user_id": user_id, "device_ids": sorted(device_ids), "banned_at": now}


def unban_app_user(user_id: int, admin_id: int = 0) -> dict[str, Any]:
    """Remove this Telegram ban and its device associations, preserving shared bans."""
    user_id = int(user_id)
    admin_id = int(admin_id or 0)
    if user_id <= 0:
        raise ValueError("invalid_user_id")
    user_key = str(user_id)
    with _LOCK:
        state = _read()
        bans = state.get("app_bans", {})
        if not isinstance(bans, dict):
            return {"user_id": user_id, "changed": False, "device_ids": []}
        users = bans.get("users", {})
        devices = bans.get("devices", {})
        if not isinstance(users, dict):
            users = {}
        if not isinstance(devices, dict):
            devices = {}
        changed = users.pop(user_key, None) is not None
        affected: list[str] = []
        for device_id, entry in list(devices.items()):
            if not isinstance(entry, dict):
                continue
            owners = {str(owner) for owner in entry.get("user_ids", [])}
            if user_key not in owners:
                continue
            affected.append(str(device_id))
            owners.discard(user_key)
            changed = True
            if owners:
                entry["user_ids"] = sorted(owners)
                devices[device_id] = entry
            else:
                devices.pop(device_id, None)
        if changed:
            bans["users"] = users
            bans["devices"] = devices
            state["app_bans"] = bans
            history = state.get("app_ban_history", [])
            history = history if isinstance(history, list) else []
            history.append({
                "action": "unban",
                "user_id": user_id,
                "device_ids": sorted(affected),
                "at": int(time.time()),
                "admin_id": admin_id,
            })
            state["app_ban_history"] = history[-5000:]
            _write(state)
        return {"user_id": user_id, "changed": changed, "device_ids": sorted(affected)}


def record_app_update_rejection(user_id: int | None, device_id: str, version_code: int,
                                version_name: str, request_id: str) -> dict[str, Any]:
    """Count a distinct decline for a device/release; create only a device ban on decline three."""
    device_id = str(device_id or "").strip()
    version_name = str(version_name or "").strip()[:80]
    request_id = str(request_id or "").strip()[:200]
    version_code = int(version_code)
    user_id = int(user_id) if user_id is not None else None
    if not device_id or not version_name or not request_id or version_code <= 0:
        raise ValueError("invalid_update_rejection")
    if user_id is not None and user_id <= 0:
        user_id = None
    counter_key = hashlib.sha256(f"{device_id}\0{version_code}".encode("utf-8")).hexdigest()
    request_key = hashlib.sha256(f"{counter_key}\0{request_id}".encode("utf-8")).hexdigest()
    with _LOCK:
        state = _read()
        tracking = state.get("app_update_rejections", {})
        if not isinstance(tracking, dict):
            tracking = {}
        counters = tracking.get("counters", {})
        requests = tracking.get("requests", {})
        counters = counters if isinstance(counters, dict) else {}
        requests = requests if isinstance(requests, dict) else {}
        duplicate = requests.get(request_key)
        if isinstance(duplicate, dict):
            return {key: value for key, value in duplicate.items() if key != "_counter_key"} | {"event": None}

        device_bans = state.get("app_bans", {}).get("devices", {})
        active_ban = device_bans.get(device_id) if isinstance(device_bans, dict) else None
        if isinstance(active_ban, dict):
            result = {"count": int(counters.get(counter_key, {}).get("count", 0)),
                      "threshold": 3, "blocked": True,
                      "reason": str(active_ban.get("reason", "device_banned")), "event": None}
            requests[request_key] = {key: value for key, value in result.items() if key != "event"}
            requests[request_key]["_counter_key"] = counter_key
            tracking.update({"counters": counters, "requests": requests})
            state["app_update_rejections"] = tracking
            _write(state)
            return result

        counter = counters.get(counter_key)
        if not isinstance(counter, dict):
            counter = {"device_id": device_id, "version_code": version_code,
                       "version_name": version_name, "count": 0}
        count = max(0, int(counter.get("count", 0))) + 1
        counter.update({"device_id": device_id, "version_code": version_code,
                        "version_name": version_name, "count": count})
        counters[counter_key] = counter
        event = None
        blocked = False
        reason = (f"Este teléfono rechazó tres veces la actualización v{version_name} "
                  f"(código {version_code})." if count >= 3 else None)
        if count >= 3:
            blocked = True
            now = int(time.time())
            ban_id = secrets.token_hex(12).upper()
            owners = {str(user_id)} if user_id is not None else set()
            # Preserve account associations already known for this device without banning them globally.
            tokens = state.get("tokens", {})
            if isinstance(tokens, dict):
                for record in tokens.values():
                    if isinstance(record, dict) and str(record.get("device_id", "")) == device_id:
                        try:
                            owner = int(record.get("user_id", 0))
                        except (TypeError, ValueError):
                            continue
                        if owner > 0:
                            owners.add(str(owner))
            entry = {"ban_id": ban_id, "user_ids": sorted(owners), "banned_at": now,
                     "reason": reason, "version_code": version_code, "version_name": version_name}
            device_bans = dict(device_bans) if isinstance(device_bans, dict) else {}
            device_bans[device_id] = entry
            bans = state.get("app_bans", {})
            bans = dict(bans) if isinstance(bans, dict) else {"users": {}, "devices": {}}
            bans["devices"] = device_bans
            bans.setdefault("users", {})
            state["app_bans"] = bans
            event = {"ban_id": ban_id, "user_id": user_id, "device_id": device_id,
                     "version_code": version_code, "version_name": version_name, "reason": reason}
            ban_rows = state.get("app_update_bans", [])
            ban_rows = ban_rows if isinstance(ban_rows, list) else []
            ban_rows.append({**event, "blocked_at": now, "active": True})
            state["app_update_bans"] = ban_rows[-5000:]
            history = state.get("app_ban_history", [])
            history = history if isinstance(history, list) else []
            history.append({"action": "app_update_ban", **event, "at": now})
            state["app_ban_history"] = history[-5000:]

        result = {"count": count, "threshold": 3, "blocked": blocked,
                  "reason": reason, "event": event}
        requests[request_key] = {key: value for key, value in result.items() if key != "event"}
        requests[request_key]["_counter_key"] = counter_key
        # Bound idempotency bookkeeping while preserving recent retries.
        if len(requests) > 20_000:
            requests = dict(list(requests.items())[-15_000:])
        tracking.update({"counters": counters, "requests": requests})
        state["app_update_rejections"] = tracking
        _write(state)
        return result


def app_update_blocks_page(page: int = 0, page_size: int = 20) -> tuple[list[dict[str, Any]], int]:
    """Page update-triggered device bans, most recent first, without token data."""
    page = max(0, int(page))
    page_size = max(1, min(100, int(page_size)))
    with _LOCK:
        rows = _read().get("app_update_bans", [])
        rows = [copy.deepcopy(row) for row in rows if isinstance(row, dict)
                and row.get("active", True)] if isinstance(rows, list) else []
        rows.sort(key=lambda row: int(row.get("blocked_at", 0) or 0), reverse=True)
        total = len(rows)
        return rows[page * page_size:(page + 1) * page_size], total


def unban_app_device_by_ban_id(ban_id: str, admin_id: int = 0) -> dict[str, Any]:
    """Release exactly the device ban identified by its immutable ban_id."""
    ban_id = str(ban_id or "").strip()
    admin_id = int(admin_id or 0)
    if not ban_id:
        raise ValueError("invalid_ban_id")
    with _LOCK:
        state = _read()
        rows = state.get("app_update_bans", [])
        rows = rows if isinstance(rows, list) else []
        target = next((row for row in rows if isinstance(row, dict)
                       and str(row.get("ban_id", "")) == ban_id and row.get("active", True)), None)
        if target is None:
            return {"ban_id": ban_id, "changed": False}
        device_id = str(target.get("device_id", ""))
        bans = state.get("app_bans", {})
        bans = bans if isinstance(bans, dict) else {}
        devices = bans.get("devices", {})
        devices = devices if isinstance(devices, dict) else {}
        current = devices.get(device_id)
        changed = isinstance(current, dict) and str(current.get("ban_id", "")) == ban_id
        if changed:
            devices.pop(device_id, None)
            bans["devices"] = devices
            state["app_bans"] = bans
        now = int(time.time())
        target["active"] = False
        target["unbanned_at"] = now
        target["unbanned_by"] = admin_id
        tracking = state.get("app_update_rejections", {})
        tracking = tracking if isinstance(tracking, dict) else {}
        counters = tracking.get("counters", {})
        requests = tracking.get("requests", {})
        counters = counters if isinstance(counters, dict) else {}
        requests = requests if isinstance(requests, dict) else {}
        counter_key = hashlib.sha256(
            f"{device_id}\0{int(target.get('version_code', 0) or 0)}".encode("utf-8")
        ).hexdigest()
        counters.pop(counter_key, None)
        requests = {key: value for key, value in requests.items()
                    if not isinstance(value, dict) or value.get("_counter_key") != counter_key}
        tracking.update({"counters": counters, "requests": requests})
        state["app_update_rejections"] = tracking
        history = state.get("app_ban_history", [])
        history = history if isinstance(history, list) else []
        history.append({"action": "app_update_unban", "ban_id": ban_id, "user_id": target.get("user_id"),
                        "device_id": device_id, "admin_id": admin_id, "at": now})
        state["app_ban_history"] = history[-5000:]
        state["app_update_bans"] = rows
        _write(state)
        return {"ban_id": ban_id, "changed": bool(changed), "device_id": device_id}


def app_users_page(page: int = 0, page_size: int = 3) -> tuple[list[dict[str, Any]], int]:
    """Return users paired to the Android app plus retained bans, without token secrets."""
    page = max(0, int(page))
    page_size = max(1, min(20, int(page_size)))
    now = int(time.time())
    with _LOCK:
        state = _read()
        bans = state.get("app_bans", {})
        bans = bans if isinstance(bans, dict) else {}
        banned_users = bans.get("users", {})
        banned_devices = bans.get("devices", {})
        banned_users = banned_users if isinstance(banned_users, dict) else {}
        banned_devices = banned_devices if isinstance(banned_devices, dict) else {}
        users: dict[int, dict[str, Any]] = {}
        tokens = state.get("tokens", {})
        if isinstance(tokens, dict):
            for record in tokens.values():
                if not isinstance(record, dict):
                    continue
                try:
                    user_id = int(record.get("user_id", 0))
                    created = int(record.get("created_at", 0) or 0)
                    seen = int(record.get("last_seen_at", created) or created)
                except (TypeError, ValueError):
                    continue
                if user_id <= 0 or created + _TOKEN_TTL <= now:
                    continue
                entry = users.setdefault(user_id, {"user_id": user_id, "device_ids": set(), "last_seen_at": 0})
                device_id = str(record.get("device_id", "")).strip()[:128]
                if device_id:
                    entry["device_ids"].add(device_id)
                entry["last_seen_at"] = max(entry["last_seen_at"], seen)
        for user_key, record in banned_users.items():
            try:
                user_id = int(user_key)
            except (TypeError, ValueError):
                continue
            users.setdefault(user_id, {"user_id": user_id, "device_ids": set(), "last_seen_at": 0})
        for device_id, record in banned_devices.items():
            if not isinstance(record, dict):
                continue
            for owner in record.get("user_ids", []):
                try:
                    user_id = int(owner)
                except (TypeError, ValueError):
                    continue
                entry = users.setdefault(user_id, {"user_id": user_id, "device_ids": set(), "last_seen_at": 0})
                entry["device_ids"].add(str(device_id))
        rows = []
        for user_id, entry in users.items():
            devices = sorted(entry["device_ids"])
            banned_device_ids = [device_id for device_id in devices if device_id in banned_devices]
            last_seen = int(entry["last_seen_at"])
            rows.append({
                "user_id": user_id,
                "device_ids": devices,
                "last_seen_at": last_seen,
                "online": bool(last_seen and now - last_seen <= 180),
                "banned": str(user_id) in banned_users or bool(banned_device_ids),
                "telegram_banned": str(user_id) in banned_users,
                "banned_device_ids": banned_device_ids,
            })
        rows.sort(key=lambda row: (row["last_seen_at"], row["user_id"]), reverse=True)
        total = len(rows)
        selected = rows[page * page_size:(page + 1) * page_size]
        return selected, total


def app_user_info(user_id: int) -> dict[str, Any]:
    """Return APK-only access/device details for an exact Telegram ID lookup."""
    user_id = int(user_id)
    if user_id <= 0:
        raise ValueError("invalid_user_id")
    now = int(time.time())
    user_key = str(user_id)
    with _LOCK:
        state = _read()
        bans = state.get("app_bans", {})
        bans = bans if isinstance(bans, dict) else {}
        banned_users = bans.get("users", {})
        banned_devices = bans.get("devices", {})
        banned_users = banned_users if isinstance(banned_users, dict) else {}
        banned_devices = banned_devices if isinstance(banned_devices, dict) else {}
        device_ids: set[str] = set()
        last_seen = 0
        tokens = state.get("tokens", {})
        if isinstance(tokens, dict):
            for record in tokens.values():
                if not isinstance(record, dict):
                    continue
                try:
                    if int(record.get("user_id", 0)) != user_id:
                        continue
                    created = int(record.get("created_at", 0) or 0)
                    seen = int(record.get("last_seen_at", created) or created)
                except (TypeError, ValueError):
                    continue
                if created + _TOKEN_TTL <= now:
                    continue
                device_id = str(record.get("device_id", "")).strip()[:128]
                if device_id:
                    device_ids.add(device_id)
                last_seen = max(last_seen, seen)
        for device_id, record in banned_devices.items():
            if isinstance(record, dict) and user_key in {str(owner) for owner in record.get("user_ids", [])}:
                device_ids.add(str(device_id))
        banned_device_ids = sorted(device_id for device_id in device_ids if device_id in banned_devices)
        telegram_banned = user_key in banned_users
        return {
            "user_id": user_id,
            "device_ids": sorted(device_ids),
            "last_seen_at": last_seen,
            "banned": telegram_banned or bool(banned_device_ids),
            "telegram_banned": telegram_banned,
            "banned_device_ids": banned_device_ids,
            "registered": bool(device_ids or last_seen),
        }


def create_app_support_message(user_id: int, device_id: str, message: str) -> dict[str, Any]:
    """Store an APK support ticket. Callers authenticate the app token first."""
    user_id = int(user_id)
    device_id = str(device_id or "").strip()[:128]
    text = "".join(char for char in str(message or "") if char in "\n\t" or ord(char) >= 32 and ord(char) != 127).strip()
    if user_id <= 0 or not device_id:
        raise ValueError("invalid_support_identity")
    if not text or len(text) > 2000:
        raise ValueError("invalid_support_message")
    now = int(time.time())
    with _LOCK:
        state = _read()
        tickets = state.get("app_support_messages", [])
        tickets = tickets if isinstance(tickets, list) else []
        recent = sum(1 for item in tickets if isinstance(item, dict)
                     and int(item.get("user_id", 0) or 0) == user_id
                     and now - int(item.get("created_at", 0) or 0) < 3600)
        if recent >= 5:
            raise ValueError("support_rate_limited")
        ticket_id = secrets.token_hex(6).upper()
        ticket = {
            "id": ticket_id,
            "user_id": user_id,
            "device_id": device_id,
            "message": text,
            "created_at": now,
            "status": "open",
        }
        tickets.append(ticket)
        state["app_support_messages"] = tickets[-5000:]
        _write(state)
        return copy.deepcopy(ticket)


def app_support_messages_page(page: int = 0, page_size: int = 3) -> tuple[list[dict[str, Any]], int]:
    """Return a newest-first support inbox for the Telegram bot's APK admin panel."""
    page = max(0, int(page))
    page_size = max(1, min(10, int(page_size)))
    with _LOCK:
        state = _read()
        tickets = state.get("app_support_messages", [])
        tickets = [copy.deepcopy(item) for item in tickets if isinstance(item, dict)] if isinstance(tickets, list) else []
        tickets.sort(key=lambda item: (int(item.get("created_at", 0) or 0), str(item.get("id", ""))), reverse=True)
        total = len(tickets)
        return tickets[page * page_size:(page + 1) * page_size], total


def app_support_message_by_id(ticket_id: str) -> dict[str, Any] | None:
    ticket_id = str(ticket_id or "").strip().upper()
    if not ticket_id:
        return None
    with _LOCK:
        state = _read()
        tickets = state.get("app_support_messages", [])
        if not isinstance(tickets, list):
            return None
        for ticket in tickets:
            if isinstance(ticket, dict) and str(ticket.get("id", "")).upper() == ticket_id:
                return copy.deepcopy(ticket)
    return None


def record_app_support_reply(ticket_id: str, admin_id: int, message: str) -> bool:
    """Persist an admin reply after Telegram accepted the outgoing message."""
    ticket_id = str(ticket_id or "").strip().upper()
    text = "".join(char for char in str(message or "")
                   if char in "\n\t" or ord(char) >= 32 and ord(char) != 127).strip()
    if not ticket_id or not text or len(text) > 2000 or int(admin_id) <= 0:
        raise ValueError("invalid_support_reply")
    with _LOCK:
        state = _read()
        tickets = state.get("app_support_messages", [])
        if not isinstance(tickets, list):
            return False
        for ticket in tickets:
            if not isinstance(ticket, dict) or str(ticket.get("id", "")).upper() != ticket_id:
                continue
            ticket["admin_reply"] = text
            ticket["replied_by"] = int(admin_id)
            ticket["replied_at"] = int(time.time())
            ticket["status"] = "answered"
            _write(state)
            return True
    return False
