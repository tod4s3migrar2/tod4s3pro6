"""Autenticación y autorización independiente para Tod4S3 Admin."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

_STATE_FILE = Path(os.getenv("ADMIN_APP_STATE_FILE", "/data/admin_app_state.json"))
_LOCK = threading.RLock()
_PAIR_TTL = 5 * 60
_SESSION_TTL = 30 * 24 * 60 * 60
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CODE_RE = re.compile(r"^[A-HJ-NP-Z2-9]{8}$")
_DEVICE_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_ACTION_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_ADMIN_CHECKER: Callable[[int], bool] | None = None
_OWNER_CHECKER: Callable[[int], bool] | None = None
_SECTION_LIST: Callable[[int], list[dict[str, str]]] | None = None
_SECTION_READER: Callable[[int, str], dict[str, Any]] | None = None
_ACTION_EXECUTOR: Callable[[int, str, dict[str, Any]], dict[str, Any]] | None = None
_PAIR_ATTEMPTS: dict[str, list[float]] = {}


def configure_runtime(*, admin_checker: Callable[[int], bool],
                      owner_checker: Callable[[int], bool],
                      section_list: Callable[[int], list[dict[str, str]]],
                      section_reader: Callable[[int, str], dict[str, Any]],
                      action_executor: Callable[[int, str, dict[str, Any]], dict[str, Any]]) -> None:
    """Connect live bot authority and the allowlisted section/action implementation."""
    global _ADMIN_CHECKER, _OWNER_CHECKER, _SECTION_LIST, _SECTION_READER, _ACTION_EXECUTOR
    _ADMIN_CHECKER = admin_checker
    _OWNER_CHECKER = owner_checker
    _SECTION_LIST = section_list
    _SECTION_READER = section_reader
    _ACTION_EXECUTOR = action_executor


def configure_state_file(path: str | Path) -> None:
    """Use the bot's selected persistent data directory for Admin sessions."""
    global _STATE_FILE
    override = os.getenv("ADMIN_APP_STATE_FILE", "").strip()
    _STATE_FILE = Path(override) if override else Path(path)


def _default_state() -> dict[str, Any]:
    return {"pairings": {}, "sessions": {}, "audit": []}


def _read() -> dict[str, Any]:
    try:
        raw = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            state = _default_state()
            for key in state:
                if isinstance(raw.get(key), type(state[key])):
                    state[key] = raw[key]
            return state
    except (OSError, ValueError, TypeError):
        pass
    return _default_state()


def _write(state: dict[str, Any]) -> None:
    _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="admin_app_", suffix=".json", dir=str(_STATE_FILE.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, _STATE_FILE)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def _digest(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def _is_admin(user_id: int) -> bool:
    try:
        return bool(_ADMIN_CHECKER and _ADMIN_CHECKER(int(user_id)))
    except Exception:
        return False


def _is_owner(user_id: int) -> bool:
    try:
        return bool(_OWNER_CHECKER and _OWNER_CHECKER(int(user_id)))
    except Exception:
        return False


def issue_pairing_code(user_id: int) -> str:
    """Issue a short-lived code only to a currently authorized Telegram admin."""
    user_id = int(user_id)
    if user_id <= 0 or not _is_admin(user_id):
        raise PermissionError("admin_required")
    now = int(time.time())
    code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
    with _LOCK:
        state = _read()
        state["pairings"] = {
            key: value for key, value in state["pairings"].items()
            if isinstance(value, dict) and int(value.get("expires_at", 0) or 0) > now
        }
        state["pairings"][_digest(code)] = {"user_id": user_id, "expires_at": now + _PAIR_TTL}
        _audit(state, user_id, "pair_issued", "success")
        _write(state)
    return code


def _rate_limited(client: str, now: float) -> bool:
    client = str(client or "unknown")[:96]
    with _LOCK:
        attempts = [stamp for stamp in _PAIR_ATTEMPTS.get(client, []) if now - stamp < 600]
        if len(attempts) >= 8:
            _PAIR_ATTEMPTS[client] = attempts
            return True
        attempts.append(now)
        _PAIR_ATTEMPTS[client] = attempts
        if len(_PAIR_ATTEMPTS) > 5000:
            for key in list(_PAIR_ATTEMPTS)[:1000]:
                _PAIR_ATTEMPTS.pop(key, None)
        return False


def exchange_pairing_code(code: str, device_id: str, client: str = "unknown") -> tuple[dict[str, Any], int]:
    """Consume one pairing code and return a random bearer token (never persisted raw)."""
    now = int(time.time())
    if _rate_limited(client, time.monotonic()):
        _record_audit(0, "pair", "rate_limited")
        return {"ok": False, "error": "pair_rate_limited"}, 429
    normalized = str(code or "").strip().upper()
    device = str(device_id or "").strip()
    if not _CODE_RE.fullmatch(normalized) or not _DEVICE_RE.fullmatch(device):
        _record_audit(0, "pair", "invalid")
        return {"ok": False, "error": "invalid_or_expired_code"}, 401
    code_hash = _digest(normalized)
    with _LOCK:
        state = _read()
        pairing = state["pairings"].pop(code_hash, None)
        if not isinstance(pairing, dict) or int(pairing.get("expires_at", 0) or 0) <= now:
            _audit(state, 0, "pair", "invalid_or_expired")
            _write(state)
            return {"ok": False, "error": "invalid_or_expired_code"}, 401
        try:
            user_id = int(pairing.get("user_id", 0))
        except (TypeError, ValueError):
            user_id = 0
        if user_id <= 0 or not _is_admin(user_id):
            _audit(state, user_id, "pair", "role_removed")
            _write(state)
            return {"ok": False, "error": "admin_required"}, 403
        token = "t4s3_admin_" + secrets.token_urlsafe(40)
        state["sessions"][_digest(token)] = {
            "user_id": user_id,
            "device_id": device,
            "created_at": now,
            "last_seen_at": now,
        }
        _audit(state, user_id, "pair", "success")
        _write(state)
    return {"ok": True, "token": token, "user_id": user_id,
            "role": "owner" if _is_owner(user_id) else "admin"}, 200


def _audit(state: dict[str, Any], user_id: int, action: str, result: str) -> None:
    events = state.get("audit", [])
    if not isinstance(events, list):
        events = []
    events.append({"at": int(time.time()), "user_id": int(user_id),
                   "action": str(action)[:64], "result": str(result)[:24]})
    state["audit"] = events[-1000:]


def identity_for_token(token: str) -> tuple[dict[str, Any] | None, str | None, int]:
    token = str(token or "").strip()
    if not token or len(token) > 256:
        return None, "unauthorized", 401
    token_hash = _digest(token)
    now = int(time.time())
    with _LOCK:
        state = _read()
        session = state["sessions"].get(token_hash)
        if not isinstance(session, dict):
            return None, "unauthorized", 401
        user_id = int(session.get("user_id", 0) or 0)
        last_seen = int(session.get("last_seen_at", session.get("created_at", 0)) or 0)
        if last_seen + _SESSION_TTL <= now:
            state["sessions"].pop(token_hash, None)
            _write(state)
            return None, "session_expired", 401
        if user_id <= 0 or not _is_admin(user_id):
            state["sessions"].pop(token_hash, None)
            _audit(state, user_id, "session_revoked", "role_removed")
            _write(state)
            return None, "admin_required", 403
        if now - last_seen >= 60:
            session["last_seen_at"] = now
            _write(state)
    return {"user_id": user_id, "device_id": str(session.get("device_id", ""))[:128],
            "role": "owner" if _is_owner(user_id) else "admin"}, None, 200


def _bearer_identity(token: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None, int]:
    identity, error, status = identity_for_token(token)
    if error:
        return None, {"ok": False, "error": error}, status
    return identity, None, 200


def me(token: str) -> tuple[dict[str, Any], int]:
    identity, error, status = identity_for_token(token)
    if error or identity is None:
        return {"ok": False, "error": error or "unauthorized"}, status
    try:
        sections = _SECTION_LIST(int(identity["user_id"])) if _SECTION_LIST else []
    except Exception:
        return {"ok": False, "error": "admin_service_unavailable"}, 503
    return {"ok": True, **identity, "sections": sections}, 200


def get_section(token: str, name: str) -> tuple[dict[str, Any], int]:
    identity, error, status = identity_for_token(token)
    if error or identity is None:
        return {"ok": False, "error": error or "unauthorized"}, status
    section = str(name or "").strip()[:48]
    try:
        available = _SECTION_LIST(int(identity["user_id"])) if _SECTION_LIST else []
        if not any(isinstance(item, dict) and item.get("id") == section for item in available):
            return {"ok": False, "error": "section_not_found"}, 404
        if not _SECTION_READER:
            raise RuntimeError("section_provider_unavailable")
        result = _SECTION_READER(int(identity["user_id"]), section)
        if not isinstance(result, dict):
            raise TypeError("invalid_section_response")
        return {"ok": True, **result}, 200
    except PermissionError:
        return {"ok": False, "error": "admin_required"}, 403
    except KeyError:
        return {"ok": False, "error": "section_not_found"}, 404
    except Exception:
        return {"ok": False, "error": "admin_service_unavailable"}, 503


def execute_action(token: str, action_id: str, args: object) -> tuple[dict[str, Any], int]:
    identity, error, status = identity_for_token(token)
    if error or identity is None:
        return {"ok": False, "error": error or "unauthorized"}, status
    action = str(action_id or "").strip()
    if not _ACTION_RE.fullmatch(action) or not isinstance(args, dict) or len(args) > 24:
        return {"ok": False, "error": "invalid_action"}, 400
    if not _ACTION_EXECUTOR:
        return {"ok": False, "error": "admin_service_unavailable"}, 503
    user_id = int(identity["user_id"])
    try:
        # Recheck immediately before the mutation; never accept an actor ID from the client.
        if not _is_admin(user_id):
            return {"ok": False, "error": "admin_required"}, 403
        result = _ACTION_EXECUTOR(user_id, action, args)
        if not isinstance(result, dict) or result.get("ok") is False:
            _record_audit(user_id, action, "rejected")
            payload = result if isinstance(result, dict) else {"error": "action_failed"}
            return {"ok": False, "error": str(payload.get("error", "action_failed"))[:120]}, 400
        _record_audit(user_id, action, "success")
        return {"ok": True, **result}, 200
    except PermissionError as exc:
        _record_audit(user_id, action, "forbidden")
        code = str(exc).strip()
        if not _ACTION_RE.fullmatch(code):
            code = "owner_required"
        return {"ok": False, "error": code}, 403
    except (ValueError, KeyError) as exc:
        _record_audit(user_id, action, "invalid")
        raw = exc.args[0] if exc.args else "invalid_action_data"
        code = str(raw).strip().strip("'")
        if not _ACTION_RE.fullmatch(code):
            code = "invalid_action_data"
        return {"ok": False, "error": code}, 400
    except TimeoutError:
        _record_audit(user_id, action, "timeout")
        return {"ok": False, "error": "admin_action_timeout"}, 504
    except Exception:
        _record_audit(user_id, action, "error")
        return {"ok": False, "error": "admin_service_unavailable"}, 503


def _record_audit(user_id: int, action: str, result: str) -> None:
    with _LOCK:
        state = _read()
        _audit(state, user_id, action, result)
        _write(state)


def logout(token: str) -> tuple[dict[str, Any], int]:
    token = str(token or "").strip()
    if not token or len(token) > 256:
        return {"ok": False, "error": "unauthorized"}, 401
    token_hash = _digest(token)
    with _LOCK:
        state = _read()
        session = state["sessions"].pop(token_hash, None)
        if not isinstance(session, dict):
            return {"ok": False, "error": "unauthorized"}, 401
        _audit(state, int(session.get("user_id", 0) or 0), "logout", "success")
        _write(state)
    return {"ok": True}, 200
