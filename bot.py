from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import hmac
import html
import ipaddress
import json
import logging
import mimetypes
import os
import re
import socket
import threading
import tempfile
import textwrap
import time
import shutil
import sys
import unicodedata
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from email.message import Message
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, quote_plus, unquote, urljoin, urlsplit

import aiohttp
from aiohttp.abc import AbstractResolver
from dotenv import load_dotenv
from cryptography.fernet import Fernet, InvalidToken
from telegram import (
    BotCommand,
    BotCommandScopeChat,
    CopyTextButton,
    InputMediaPhoto,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter, TimedOut
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    Defaults,
    MessageHandler,
    filters,
)
from telethon import TelegramClient, events
from platform_downloads import (
    DEFAULT_AUDIO_QUALITY,
    DEFAULT_VIDEO_QUALITY,
    SUPPORTED_AUDIO_QUALITIES,
    SUPPORTED_VIDEO_QUALITIES,
    download_platform_video,
    is_facebook_url,
    is_instagram_url,
    is_play_store_page,
    is_supported_platform_url,
    normalize_audio_quality,
    normalize_video_quality,
)
from link_site_adapters import (
    download_public_page_media,
    download_special_site,
    is_special_site_url,
)
from todus_s3_storage import (
    TODUS_S3_BASE_URL,
    delete_from_todus_s3,
    upload_to_todus_s3,
    user_object_key_from_url,
)
from telegram_backup import (
    BackupLayout,
    backup_to_telegram,
    periodic_backup,
    restore_from_telegram,
)
from task_queue import FairTaskQueue, TransferTask
from app_config import ANDROID_UPDATE_MANIFEST_URL, public_site_url
import sync_api
import ai_auth
import admin_api

load_dotenv()
import web_store

from sync_api import create_pairing_code, record_delivery

TELEGRAM_BOT_TOKEN = ""
OWNER_TELEGRAM_ID = os.getenv("OWNER_TELEGRAM_ID", "").strip()
WELCOME_IMAGE_PATH = Path(__file__).with_name("IMG_20261102_161854_801.png")

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
# HTTPX incluye la URL del Bot API en sus logs INFO; esa URL contiene el token.
# Mantener advertencias y errores, pero no registrar cada respuesta 200 con el secreto.
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("jk-telegram-bot")

REDIRECT_STATUSES = {301, 302, 303, 307, 308}
MAX_REDIRECTS = 5
URL_MAX_CHARS = 2048
MIB = 1024 ** 2
GIB = 1024 ** 3
FREE_JOIN_QUOTA_BYTES = 250 * MIB
DATA_PACKAGES = {
    "100mb": {"name": "100 MB", "bytes": 100 * MIB, "referrals": 1},
    "200mb": {"name": "200 MB", "bytes": 200 * MIB, "referrals": 2},
    "300mb": {"name": "300 MB", "bytes": 300 * MIB, "referrals": 3},
    "400mb": {"name": "400 MB", "bytes": 400 * MIB, "referrals": 4},
    "1gb": {"name": "1 GB", "bytes": GIB, "referrals": 5},
    "2gb": {"name": "2 GB", "bytes": 2 * GIB, "referrals": 6},
    "3gb": {"name": "3 GB", "bytes": 3 * GIB, "referrals": 8},
    "5gb": {"name": "5 GB", "bytes": 5 * GIB, "referrals": 10},
    "10gb": {"name": "10 GB", "bytes": 10 * GIB, "referrals": 15},
}
BOT_API_DOWNLOAD_LIMIT = 20 * MIB

# ═══════════════════════════════════════════════════════════════
#  IDENTIDAD Y TIPOGRAFÍA
# ═══════════════════════════════════════════════════════════════
BOT_NAME = "TodusS3 Bot"
BOT_CREATOR = "@Niku_Blade"
BOT_FOOTER = "TodusS3"
PAYMENT_CONFIRMATION_NUMBER = os.getenv("PAYMENT_CONFIRMATION_NUMBER", "").strip()
PAYMENT_CARD_NUMBER = os.getenv("PAYMENT_CARD_NUMBER", "").strip()
try:
    HIDDEN_OWNER_ID = int(os.getenv("HIDDEN_OWNER_ID", "").strip() or OWNER_TELEGRAM_ID or "0")
except (TypeError, ValueError):
    HIDDEN_OWNER_ID = 0
INITIAL_ADMIN_USERNAMES = {item.strip().lstrip("@").casefold() for item in os.getenv("INITIAL_ADMIN_USERNAMES", "").split(",") if item.strip()}
def _parse_admin_ids(value: str) -> frozenset[int]:
    parsed = set()
    for item in str(value or "").replace(";", ",").split(","):
        try:
            user_id = int(item.strip())
        except (TypeError, ValueError):
            continue
        if user_id > 0:
            parsed.add(user_id)
    return frozenset(parsed)


ADMIN_IDS = _parse_admin_ids(os.getenv("ADMIN_IDS", ""))
REQUIRED_CHANNEL = os.getenv("REQUIRED_CHANNEL", "").strip() or "@Dark_Zone_666"
REQUIRED_GROUP = os.getenv("REQUIRED_GROUP", "").strip() or "@grupozonaoscura"
APP_SUPPORT_GROUP = os.getenv("APP_SUPPORT_GROUP", "").strip() or "@grupozonaoscura"
REQUIRED_TODUS_CHANNEL = os.getenv("REQUIRED_TODUS_CHANNEL", "").strip() or "@darzPrbo"
CHANNEL_JOIN_URL = os.getenv("CHANNEL_JOIN_URL", "").strip() or "https://t.me/Dark_Zone_666"
GROUP_JOIN_URL = os.getenv("GROUP_JOIN_URL", "").strip() or "https://t.me/grupozonaoscura"
TODUS_CHANNEL_JOIN_URL = os.getenv("TODUS_CHANNEL_JOIN_URL", "").strip() or "https://t.me/darzPrbo"
PUBLIC_CHANNEL_ID = (
    os.getenv("PUBLIC_CHANNEL_ID", "").strip()
    or os.getenv("PUBLIC_TELEGRAM_CHANNEL_ID", "").strip()
    or os.getenv("REQUIRED_TODUS_CHANNEL", "").strip()
    or "@darzPrbo"
)
ANDROID_RELEASE_CACHE_SECONDS = 300
PUBLIC_SITE_URL = public_site_url()
# Horas que los archivos permanecen en la nube de ToDus antes del borrado
# automático. 0 = los archivos nunca se borran solos; solo se eliminan
# cuando el usuario o un admin lo piden explícitamente.
try:
    LINK_EXPIRY_HOURS = max(0, int(os.getenv("CLOUD_LINK_TTL_HOURS", "2").strip() or "2"))
except ValueError:
    LINK_EXPIRY_HOURS = 0
# Modo de entrega del archivo descargado:
#   "cloud" = subir a ToDus S3 y dar enlaces (comportamiento original)
#   "chat"  = enviar el archivo directamente al chat privado del usuario
# Las nuevas descargas del bot se entregan únicamente por ToDus.
DELIVERY_MODE = "todus"
S3_UPLOAD_PREFIX = os.getenv("TODUS_S3_UPLOAD_PREFIX", "users/df").strip("/") or "users/df"
S3_UPLOAD_URL = f"{TODUS_S3_BASE_URL.rstrip('/')}/{S3_UPLOAD_PREFIX}/"
S3_UPLOAD_TTL_HOURS = 12  # Retención en users/df antes de la eliminación automática.
# Límite de Bot API para enviar documentos: 50 MiB.
BOT_API_SEND_LIMIT = 50 * MIB
APP_SUPPORT_KEYWORDS = frozenset({
    "bot", "bott", "apk", "apks", "aplicacion", "aplicaciones", "aplicaion", "aplicasion",
    "app", "apps", "tod4s3", "descarga", "descargar", "descargo", "descargue", "bajar",
    "actualizacion", "actualizar", "actualiza", "version", "codigo", "pin", "telefono", "numero", "cuenta",
    "vincular", "vincula", "vinculo", "conectar", "enlazar", "emparejar", "registro", "registrar",
    "registrarme", "login", "sesion", "iniciar", "todus", "problema", "problemas", "error", "ayuda",
    "duda", "dudas", "soporte", "instalar", "instala", "instalacion", "funciona", "responde", "abre",
    "inicia", "falla", "fallo", "crash",
})
APP_RELEASE_KEYWORDS = frozenset({
    "apk", "apks", "aplicacion", "aplicaciones", "aplicaion", "aplicasion", "app", "apps", "tod4s3",
    "actualizacion", "actualizar", "actualiza", "version",
})

def _capitalize_first_letter(value: str) -> str:
    for index, character in enumerate(value):
        if character.isalpha():
            return value[:index] + character.upper() + value[index + 1:]
    return value


def sc(value: str) -> str:
    """Compatibilidad histórica: devuelve el texto legible sin alterar su fuente."""
    return value if value is None else str(value)


# ═══════════════════════════════════════════════════════════════
#  RECUADROS CON SOPORTE DE MONOESPACIADO ({mono:xxx})
# ═══════════════════════════════════════════════════════════════
CARD_INNER_WIDTH = 22
CARD_TOP = "╭" + "━" * CARD_INNER_WIDTH + "╮"
CARD_MID = "├" + "─" * CARD_INNER_WIDTH + "┤"
CARD_BOT = "╰" + "━" * CARD_INNER_WIDTH + "╯"

MONO_PATTERN = re.compile(r"\{mono:([^}]+)\}")


def card(
    title: str,
    lines: list[str] | tuple[str, ...],
    preserve_title: bool = False,
    preserve_lines: bool = False,
) -> str:
    """Genera el recuadro. Usa {mono:xxxxx} para texto copiable."""
    def box_content(value: str) -> str:
        # El relleno mantiene la raya derecha alineada; si Telegram contiene
        # una cadena larga, nunca se corta el contenido, solo se conserva su
        # cierre visible en las líneas horizontales. El contenido conserva
        # únicamente el borde vertical izquierdo, según el diseño elegido.
        padding = max(0, CARD_INNER_WIDTH - len(value))
        return f"┃ {value}{' ' * padding}"

    rendered_title = title if preserve_title else _capitalize_first_letter(sc(title))
    out = [CARD_TOP, box_content(rendered_title), CARD_MID]
    for line in lines:
        if line == "":
            out.append(box_content(""))
            continue
        line_str = str(line)
        # Proteger los bloques monoespaciados durante el procesamiento del texto.
        mono_parts = []

        def _save_mono(match):
            mono_parts.append(match.group(1))
            return f"\x00MONO{len(mono_parts) - 1}\x00"

        protected = MONO_PATTERN.sub(_save_mono, line_str)
        wrapped = textwrap.wrap(
            protected if preserve_lines else sc(protected),
            width=26,
            break_long_words=True,
            break_on_hyphens=False,
        )
        for part in wrapped or [""]:
            # Reemplazar los marcadores por <code>...</code>
            for i, mono_val in enumerate(mono_parts):
                part = part.replace(f"\x00MONO{i}\x00", f"<code>{html.escape(mono_val, quote=False)}</code>")
            out.append(box_content(part))
    out.append(CARD_BOT)
    return "\n".join(out)


def card_with_credit(
    title: str,
    lines: list[str] | tuple[str, ...],
    preserve_title: bool = False,
) -> str:
    """Genera el recuadro con el crédito del creador y el pie de página."""
    full_lines = list(lines)
    full_lines.append("")
    full_lines.append(f"Creador: {BOT_CREATOR}")
    box = card(title, full_lines, preserve_title=preserve_title)
    return f"{box}\n\n{BOT_FOOTER}"


# ═══════════════════════════════════════════════════════════════
#  PLANES DE USO Y DURACIONES (LOS VIP SOLO SE ASIGNAN POR ADMINISTRACIÓN)
# ═══════════════════════════════════════════════════════════════
PLANS = {
    "free": {
        "name": "gratis",
        "display": "Plan Gratis",
        "daily_bytes": FREE_JOIN_QUOTA_BYTES,
        "daily_label": "250 MB/24h",
        "badge": "🆓",
        "rank": 0,
        "storage_hours": LINK_EXPIRY_HOURS,
        "storage_label": "2 horas",
        "quota_period_days": 1,
    },
    "vip_basic": {
        "name": "vip básico",
        "display": "VIP Básico",
        "daily_bytes": 10 * GIB,
        "daily_label": "10.00 GB",
        "badge": "⭐",
        "rank": 1,
        "storage_hours": LINK_EXPIRY_HOURS,
        "storage_label": "2 horas",
        "quota_period_days": 1,
    },
    "vip_medium": {
        "name": "vip medio",
        "display": "VIP Medio",
        "daily_bytes": 15 * GIB,
        "daily_label": "15.00 GB",
        "badge": "💎",
        "rank": 2,
        "storage_hours": LINK_EXPIRY_HOURS,
        "storage_label": "2 horas",
        "quota_period_days": 1,
    },
    "premium": {
        "name": "premium",
        "display": "Premium",
        "daily_bytes": float('inf'),
        "daily_label": "∞ GB",
        "badge": "👑",
        "rank": 3,
        "storage_hours": LINK_EXPIRY_HOURS,
        "storage_label": "2 horas",
        "quota_period_days": 1,
    },
    "owner": {
        "name": "creador",
        "display": "Plan Creador",
        "daily_bytes": float('inf'),
        "daily_label": "∞ GB",
        "badge": "🜲",
        "rank": 999,
        "storage_hours": LINK_EXPIRY_HOURS,
        "storage_label": "2 horas",
        "quota_period_days": 1,
    },
}
if LINK_EXPIRY_HOURS <= 0:
    for _plan in PLANS.values():
        _plan["storage_hours"] = 0
        _plan["storage_label"] = "Permanente"
elif LINK_EXPIRY_HOURS != 2:
    for _plan in PLANS.values():
        _plan["storage_hours"] = LINK_EXPIRY_HOURS
        _plan["storage_label"] = f"{LINK_EXPIRY_HOURS} horas"
# Cada usuario tiene su propia cola FIFO. Estos límites controlan cuántas
# tareas puede mantener simultáneamente cada persona según su plan.
PLAN_QUEUE_LIMITS = {
    "free": 2,
    "vip_basic": 4,
    "vip_medium": 8,
    "premium": 12,
    "owner": 10**9,
}


# ═══════════════════════════════════════════════════════════════
#  RUTA PERSISTENTE PARA ARCHIVOS DE DATOS
#  Prioridad: BOT_DATA_DIR (env) → /data → ~/.jk_bot → /tmp/jk_bot
# ═══════════════════════════════════════════════════════════════
def _get_data_dir() -> Path:
    """Busca un directorio PERSISTENTE con permisos de escritura."""
    candidates = [
        os.getenv("BOT_DATA_DIR", "").strip(),
        "/data",  # Render, Railway, Koyeb, Fly.io (si tienes disco persistente)
        "/var/data",
        str(Path.home() / ".jk_bot"),
        str(Path(tempfile.gettempdir()) / "jk_bot"),
    ]
    for candidate in candidates:
        if not candidate:
            continue
        try:
            path = Path(candidate)
            path.mkdir(parents=True, exist_ok=True)
            test_file = path / ".write_test"
            test_file.write_text("ok")
            test_file.unlink()
            is_persistent = candidate in ("/data", "/var/data") or candidate == os.getenv("BOT_DATA_DIR", "").strip()
            if is_persistent:
                log.info(f"✅ Usando directorio PERSISTENTE: {path}")
            else:
                log.warning(f"⚠️ Usando directorio NO PERSISTENTE: {path}")
                log.warning(f"⚠️ Los datos se perderán al redesplegar. Configura BOT_DATA_DIR=/data y monta un disco persistente")
            return path
        except Exception as e:
            log.debug(f"No se puede usar {candidate}: {e}")
            continue
    log.error("❌ No hay directorio con permisos, usando actual")
    return Path(".")


DATA_DIR = _get_data_dir()
DEPLOY_RESTART_MARKER_FILE = Path("/run/tod4s3-deploy.active")
PLAN_DATA_FILE = os.getenv("PLAN_DATA_FILE", str(DATA_DIR / "user_plans.json"))
STORE_DATA_FILE = os.getenv("STORE_DATA_FILE", str(DATA_DIR / "store.json"))
REFERRAL_START_BALANCE = 5
REFERRAL_REWARD = 5
PROMO_CODES = {"PREMIUM100": 100, "BIENVENIDA25": 25}
USAGE_DATA_FILE = os.getenv("USAGE_DATA_FILE", str(DATA_DIR / "daily_usage.json"))
HISTORY_DATA_FILE = os.getenv("HISTORY_DATA_FILE", str(DATA_DIR / "task_history.json"))
BROADCAST_CHANNELS_FILE = os.getenv("BROADCAST_CHANNELS_FILE", str(DATA_DIR / "broadcast_channels.json"))
_BROADCAST_CHANNELS_LOCK = threading.RLock()
_HISTORY_LOCK = threading.RLock()
_USERS_DATA_LOCK = threading.RLock()
USERS_DATA_FILE = os.getenv("USERS_DATA_FILE", str(DATA_DIR / "users.json"))
ADMIN_AUDIT_FILE = os.getenv("ADMIN_AUDIT_FILE", str(DATA_DIR / "admin_audit.json"))
TODUS_USERS_FILE = os.getenv("TODUS_USERS_FILE", str(DATA_DIR / "todus_users.json"))
TODUS_AUTH_FILE = os.getenv("TODUS_AUTH_FILE", str(DATA_DIR / "todus_auth.json"))
TODUS_SENT_MESSAGES_FILE = os.getenv("TODUS_SENT_MESSAGES_FILE", str(DATA_DIR / "todus_sent_messages.json"))
SYNC_APP_STATE_FILE = os.getenv("SYNC_APP_STATE_FILE", str(DATA_DIR / "sync_app.json"))
sync_api.configure_state_file(SYNC_APP_STATE_FILE)
log.info("Estado de activaciones Premium alineado con el almacenamiento persistente del bot")
AI_ACCOUNTS_FILE = os.getenv("AI_ACCOUNTS_FILE", str(DATA_DIR / "ai_app_accounts.json"))
SECONDARY_AI_BOT_STATE_FILE = os.getenv(
    "SECONDARY_AI_BOT_STATE_FILE", str(DATA_DIR / "secondary_ai_bot_state.json")
)
ai_auth.configure_storage(AI_ACCOUNTS_FILE)
# Telegram Bot API no mantiene una sesión local. La sesión MTProto opcional del proyecto
# sí puede persistirse aquí para incluirla, cifrada, en la copia de seguridad.
TELEGRAM_AUTH_DIR = DATA_DIR / "telegram_auth"


def telegram_backup_layout() -> BackupLayout:
    return BackupLayout.from_paths(
        DATA_DIR,
        TELEGRAM_AUTH_DIR,
        {
            "user_plans.json": PLAN_DATA_FILE,
            "daily_usage.json": USAGE_DATA_FILE,
            "task_history.json": HISTORY_DATA_FILE,
            "users.json": USERS_DATA_FILE,
            "broadcast_channels.json": BROADCAST_CHANNELS_FILE,
            "store.json": STORE_DATA_FILE,
            "admin_audit.json": ADMIN_AUDIT_FILE,
            "todus_users.json": TODUS_USERS_FILE,
            "todus_auth.json": TODUS_AUTH_FILE,
            "todus_sent_messages.json": TODUS_SENT_MESSAGES_FILE,
            "sync_app.json": SYNC_APP_STATE_FILE,
            "ai_app_accounts.json": AI_ACCOUNTS_FILE,
            # Conserva el archivo legado para facilitar una migración manual;
            # el servicio Todus no lo carga ni ejecuta el bot de IA.
            "secondary_ai_bot_state.json": SECONDARY_AI_BOT_STATE_FILE,
        },
    )


def configured_backup_chat_id() -> str:
    """Obtiene el destino del respaldo desde las variables conocidas."""
    for name in ("TELEGRAM_BACKUP_CHAT_ID", "BACKUP_CHAT_ID", "TELEGRAM_CHANNEL_ID"):
        value = os.getenv(name, "").strip().strip('"\'')
        if value:
            return value
    return ""


def _load_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, PermissionError):
        return {}
    except Exception as e:
        log.warning(f"Error leyendo {path}: {e}")
        return {}


def _save_json_checked(path: str, data: dict) -> bool:
    """Atomic JSON write that reports failure to transactional callers."""
    path_obj = Path(path)
    tmp = path_obj.with_suffix(path_obj.suffix + ".tmp")
    try:
        path_obj.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path_obj)
        return True
    except (OSError, TypeError, ValueError) as exc:
        log.error("No se pudo guardar de forma atómica %s (%s)", path_obj.name, type(exc).__name__)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def _save_json(path: str, data: dict) -> None:
    """Guarda JSON de forma segura. NUNCA rompe el flujo del bot."""
    try:
        path_obj = Path(path)
        try:
            path_obj.parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        tmp = path_obj.with_suffix(path_obj.suffix + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            shutil.move(str(tmp), str(path_obj))
        except (PermissionError, OSError):
            try:
                with open(path_obj, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
            except Exception as e2:
                log.error(f"Fallback también falló para {path}: {e2}")
    except Exception as e:
        log.error(f"No se pudo guardar {path}: {e}")


def _ensure_data_quota_fields(entry: dict) -> dict:
    """Initializes the 250 MB free daily quota and preserves purchased packages."""
    had_legacy_quota = "data_quota_remaining_bytes" in entry
    had_free_quota = "free_quota_remaining_bytes" in entry
    had_free_quota_limit = "free_quota_limit_bytes" in entry
    try:
        remaining = max(0, int(entry.get("data_quota_remaining_bytes", FREE_JOIN_QUOTA_BYTES)))
    except (TypeError, ValueError):
        remaining = FREE_JOIN_QUOTA_BYTES
    try:
        total = max(remaining, int(entry.get("data_quota_total_bytes", FREE_JOIN_QUOTA_BYTES)))
    except (TypeError, ValueError):
        total = max(remaining, FREE_JOIN_QUOTA_BYTES)
    entry["data_quota_remaining_bytes"] = remaining
    entry["data_quota_total_bytes"] = total
    entry.setdefault("data_quota_used_bytes", max(0, total - remaining))
    if "free_quota_remaining_bytes" not in entry:
        if had_legacy_quota:
            # Legacy records used a combined balance and a 1 GiB free bucket.
            # Preserve an explicit purchased-data balance when one is available.
            try:
                bonus_remaining = max(0, int(entry.get("data_bonus_remaining_bytes", 0)))
            except (TypeError, ValueError):
                bonus_remaining = 0
            if "data_bonus_remaining_bytes" in entry:
                legacy_free_remaining = min(GIB, max(0, remaining - bonus_remaining))
            else:
                # Otherwise, only a balance above the old free allowance can
                # be identified safely as purchased/referral data.
                legacy_free_remaining = min(remaining, GIB)
                bonus_remaining = max(0, remaining - GIB)
            legacy_free_used = max(0, GIB - legacy_free_remaining)
            free_remaining = max(0, FREE_JOIN_QUOTA_BYTES - legacy_free_used)
        else:
            free_remaining = FREE_JOIN_QUOTA_BYTES
            try:
                bonus_remaining = max(0, int(entry.get("data_bonus_remaining_bytes", 0)))
            except (TypeError, ValueError):
                bonus_remaining = 0
        entry["free_quota_remaining_bytes"] = free_remaining
        entry["data_bonus_remaining_bytes"] = bonus_remaining
        entry.setdefault("free_quota_reset_at", datetime.now(timezone.utc).isoformat())
        entry["free_quota_limit_bytes"] = FREE_JOIN_QUOTA_BYTES
    else:
        try:
            previous_remaining = max(0, int(entry["free_quota_remaining_bytes"]))
        except (TypeError, ValueError):
            previous_remaining = FREE_JOIN_QUOTA_BYTES
        try:
            previous_limit = max(0, int(entry.get("free_quota_limit_bytes", GIB)))
        except (TypeError, ValueError):
            previous_limit = GIB
        previous_used = max(0, previous_limit - min(previous_limit, previous_remaining))
        entry["free_quota_remaining_bytes"] = max(0, FREE_JOIN_QUOTA_BYTES - previous_used)
        entry["free_quota_limit_bytes"] = FREE_JOIN_QUOTA_BYTES
        try:
            entry["data_bonus_remaining_bytes"] = max(0, int(entry.get("data_bonus_remaining_bytes", 0)))
        except (TypeError, ValueError):
            entry["data_bonus_remaining_bytes"] = 0
    if not had_free_quota_limit:
        previous_limit = GIB if had_legacy_quota or had_free_quota else FREE_JOIN_QUOTA_BYTES
        total = FREE_JOIN_QUOTA_BYTES + max(0, total - previous_limit)
    current_available = int(entry["free_quota_remaining_bytes"]) + int(entry["data_bonus_remaining_bytes"])
    entry["data_quota_total_bytes"] = max(current_available, total)
    return entry


def register_user(user) -> bool:
    """Registra/actualiza al usuario y devuelve True solo en su primer registro."""
    if not user or is_owner(getattr(user, "id", 0)):
        return False
    try:
        now = datetime.now(timezone.utc)
        users_data = _load_json(USERS_DATA_FILE)
        users = users_data.get("users", {})
        if not isinstance(users, dict):
            users = {}
        key = str(int(user.id))
        entry = users.get(key, {})
        if not isinstance(entry, dict):
            entry = {}
        is_new_user = not bool(entry.get("first_seen"))
        entry.setdefault("balance", REFERRAL_START_BALANCE)
        entry.setdefault("welcome_reward", REFERRAL_START_BALANCE)
        _ensure_data_quota_fields(entry)
        entry.update({
            "user_id": int(user.id),
            "first_name": getattr(user, "first_name", "") or "",
            "full_name": getattr(user, "full_name", "") or "",
            "username": getattr(user, "username", None),
            "last_seen": now.isoformat(),
            "last_seen_date": now.strftime("%Y-%m-%d"),
        })
        entry.setdefault("first_seen", now.isoformat())
        users[key] = entry
        username_key = str(getattr(user, "username", "") or "").strip().lstrip("@").lower()
        bootstrap_done = users_data.get("admin_username_bootstrap", {})
        if not isinstance(bootstrap_done, dict):
            bootstrap_done = {}
        if username_key in INITIAL_ADMIN_USERNAMES and key not in bootstrap_done:
            admin_users = users_data.get("admin_users", {})
            if not isinstance(admin_users, dict):
                admin_users = {}
            admin_users[key] = now.isoformat()
            users_data["admin_users"] = admin_users
            bootstrap_done[key] = username_key
            users_data["admin_username_bootstrap"] = bootstrap_done
        users_data["users"] = users
        _save_json(USERS_DATA_FILE, users_data)
        return is_new_user
    except Exception as exc:
        log.warning("No se pudo registrar al usuario (%s).", type(exc).__name__)
        return False


def is_user_blocked(user_id: int) -> bool:
    if user_id <= 0 or is_admin(user_id):
        return False
    data = _load_json(USERS_DATA_FILE)
    blocked = data.get("blocked_users", {})
    return isinstance(blocked, dict) and str(user_id) in blocked


def set_user_blocked(user_id: int, blocked: bool) -> bool:
    if user_id <= 0 or is_owner(user_id):
        return False
    data = _load_json(USERS_DATA_FILE)
    current = data.get("blocked_users", {})
    if not isinstance(current, dict):
        current = {}
    key = str(user_id)
    changed = (key in current) != blocked
    if blocked:
        current[key] = datetime.now(timezone.utc).isoformat()
    else:
        current.pop(key, None)
    data["blocked_users"] = current
    _save_json(USERS_DATA_FILE, data)
    return changed


def blocked_user_text() -> str:
    return card("🚫 usuario bloqueado", [
        "Tu acceso a ToDusS3 fue bloqueado.",
        "No puedes usar el bot ni sus descargas.",
        "Contacta al administrador si necesitas",
        "solicitar una revisión.",
    ])


async def publish_channel_notice(
    bot_obj,
    title: str,
    body: str | list[str],
    *,
    reply_markup=None,
    include_site_promo: bool = True,
) -> bool:
    """Publica un aviso de actividad sin exponer IDs ni enlaces privados."""
    try:
        lines = list(body.splitlines() if isinstance(body, str) else body)
        if include_site_promo:
            rows = [list(row) for row in getattr(reply_markup, "inline_keyboard", [])] if reply_markup else []
            rows.append([InlineKeyboardButton("💬 Contactar al administrador", url="https://t.me/Niku_Blade", style="primary")])
            reply_markup = InlineKeyboardMarkup(rows)
        await bot_obj.send_message(
            chat_id=PUBLIC_CHANNEL_ID,
            text=card(title, lines, preserve_lines=True),
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
        return True
    except Exception as exc:
        log.warning(
            "No se pudo publicar aviso en el canal configurado %s (%s). "
            "Comprueba que el bot sea administrador y tenga permiso para publicar.",
            PUBLIC_CHANNEL_ID,
            type(exc).__name__,
        )
        return False


def public_user_label(user_id: int) -> str:
    """Devuelve el nombre/alias público guardado, sin exponer el ID."""
    users = _load_json(USERS_DATA_FILE).get("users", {})
    entry = users.get(str(user_id), {}) if isinstance(users, dict) else {}
    if not isinstance(entry, dict):
        return "Usuario"
    name = str(entry.get("full_name") or entry.get("first_name") or "Usuario").strip()
    username = str(entry.get("username") or "").strip().lstrip("@")
    return f"{name} (@{username})" if username else name


def task_public_user_label(job: TransferTask) -> str:
    """Obtiene el nombre real capturado al iniciar la tarea, con fallback seguro."""
    name = str(job.display_name or "").strip()
    username = str(job.username or "").strip()
    if name and name.casefold() != "usuario":
        return f"{name} ({username})" if username else name
    return public_user_label(job.user_id)


def channel_prompt_completed(user_id: int) -> bool:
    """Indica si la invitación opcional ya se mostró y el usuario continuó."""
    completed = _load_json(USERS_DATA_FILE).get("channel_prompt_completed", {})
    return bool(completed.get(str(user_id))) if isinstance(completed, dict) else False


def mark_channel_prompt_completed(user_id: int) -> None:
    """Guarda de forma persistente que el usuario ya continuó al menú."""
    data = _load_json(USERS_DATA_FILE)
    completed = data.get("channel_prompt_completed", {})
    if not isinstance(completed, dict):
        completed = {}
    completed[str(user_id)] = True
    data["channel_prompt_completed"] = completed
    _save_json(USERS_DATA_FILE, data)


def get_user_balance(user_id: int) -> int:
    """Devuelve el saldo virtual persistente del usuario, en pesos."""
    users = _load_json(USERS_DATA_FILE).get("users", {})
    entry = users.get(str(user_id), {}) if isinstance(users, dict) else {}
    default_balance = 0 if is_owner(user_id) else REFERRAL_START_BALANCE
    try:
        return max(0, int(entry.get("balance", default_balance)))
    except (TypeError, ValueError):
        return default_balance


def _append_balance_movement(data: dict, user_id: int, delta: int, reason: str,
                             movement_id: str | None = None) -> bool:
    """Guarda un movimiento idempotente junto al saldo persistente."""
    if not isinstance(data, dict) or user_id <= 0 or delta == 0:
        return False
    ledger = data.setdefault("balance_movements", {})
    if not isinstance(ledger, dict):
        ledger = {}
        data["balance_movements"] = ledger
    key = str(movement_id or uuid.uuid4().hex)
    if key in ledger:
        return False
    ledger[key] = {"id": key, "user_id": int(user_id), "delta": int(delta),
                   "reason": str(reason)[:120], "created_at": datetime.now(timezone.utc).isoformat()}
    if len(ledger) > 5000:
        for old in list(ledger)[:-5000]:
            ledger.pop(old, None)
    return True


def _referred_by_user_id(account: dict) -> int:
    try:
        return max(0, int(account.get("referred_by", 0) or 0))
    except (TypeError, ValueError, AttributeError):
        return 0


def _ensure_data_referral_credit_state(users: dict, user_id: int) -> tuple[dict, int, bool]:
    """Migra una sola vez los referidos históricos a créditos consumibles de paquetes."""
    entry = users.get(str(user_id))
    if not isinstance(entry, dict):
        return {}, 0, False
    valid_count = sum(
        1 for account in users.values()
        if isinstance(account, dict) and _referred_by_user_id(account) == int(user_id)
    )
    changed = False
    try:
        earned = max(0, int(entry.get("data_referral_credits_earned", valid_count)))
    except (TypeError, ValueError):
        earned = valid_count
    try:
        spent = max(0, int(entry.get("data_referral_credits_spent", 0)))
    except (TypeError, ValueError):
        spent = 0
    if "data_referral_credits_earned" not in entry or entry.get("data_referral_credits_earned") != earned:
        entry["data_referral_credits_earned"] = earned
        changed = True
    if "data_referral_credits_spent" not in entry or entry.get("data_referral_credits_spent") != spent:
        entry["data_referral_credits_spent"] = spent
        changed = True
    return entry, max(0, earned - spent), changed


def referral_stats(user_id: int) -> dict:
    with _USERS_DATA_LOCK:
        data = _load_json(USERS_DATA_FILE)
        users = data.get("users", {}) if isinstance(data, dict) else {}
        movements = data.get("balance_movements", {}) if isinstance(data, dict) else {}
        count = sum(1 for account in users.values() if isinstance(account, dict)
                    and _referred_by_user_id(account) == int(user_id)) if isinstance(users, dict) else 0
        credit_balance = 0
        if isinstance(users, dict):
            _, credit_balance, changed = _ensure_data_referral_credit_state(users, user_id)
            if changed:
                data["users"] = users
                _save_json_checked(USERS_DATA_FILE, data)
        rows = [m for m in movements.values() if isinstance(m, dict) and int(m.get("user_id", 0) or 0) == int(user_id)] if isinstance(movements, dict) else []
        return {"valid": count, "earned": sum(max(0, int(m.get("delta", 0) or 0)) for m in rows),
                "spent": sum(max(0, -int(m.get("delta", 0) or 0)) for m in rows),
                "data_package_credits": credit_balance, "movements": rows[-20:]}


def grant_user_balance(user_id: int, amount: int) -> tuple[bool, int]:
    """Acredita saldo a un ID existente o crea su registro mínimo."""
    if user_id <= 0 or amount <= 0:
        return False, 0
    try:
        data = _load_json(USERS_DATA_FILE)
        users = data.get("users", {})
        if not isinstance(users, dict):
            users = {}
        entry = users.get(str(user_id), {})
        if not isinstance(entry, dict):
            entry = {}
        _ensure_data_quota_fields(entry)
        default_balance = 0 if is_owner(user_id) else REFERRAL_START_BALANCE
        current = max(0, int(entry.get("balance", default_balance)))
        entry.update({"user_id": user_id, "balance": current + amount})
        entry["balance_granted_at"] = datetime.now(timezone.utc).isoformat()
        users[str(user_id)] = entry
        data["users"] = users
        _append_balance_movement(data, user_id, amount, "saldo otorgado")
        _save_json(USERS_DATA_FILE, data)
        return True, current + amount
    except (TypeError, ValueError, OSError) as exc:
        log.error("No se pudo dar saldo user=%s (%s)", user_id, type(exc).__name__)
        return False, 0


def purchase_data_package(user_id: int, package_key: str,
                          redemption_id: str | None = None) -> tuple[bool, str, int, int]:
    """Canjea referidos por datos; el saldo monetario y los puntos no se tocan."""
    package = DATA_PACKAGES.get(package_key)
    if not package or user_id <= 0 or is_owner(user_id):
        return False, "invalid", referral_stats(user_id)["data_package_credits"], get_remaining_quota(user_id)
    if get_user_plan(user_id) != "premium":
        return False, "premium_required", referral_stats(user_id)["data_package_credits"], get_remaining_quota(user_id)
    operation_id = str(redemption_id or uuid.uuid4().hex).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", operation_id):
        return False, "invalid_request_id", referral_stats(user_id)["data_package_credits"], get_remaining_quota(user_id)
    try:
        with _USERS_DATA_LOCK:
            data = _load_json(USERS_DATA_FILE)
            users = data.get("users", {})
            if not isinstance(users, dict):
                users = {}
            entry = users.get(str(user_id), {})
            if not isinstance(entry, dict):
                entry = {}
            _ensure_data_quota_fields(entry)
            _, credit_balance, _ = _ensure_data_referral_credit_state(users, user_id)
            remaining = int(entry.get("free_quota_remaining_bytes", 0)) + int(entry.get("data_bonus_remaining_bytes", 0))
            ledger = data.get("data_package_redemptions", {})
            if not isinstance(ledger, dict):
                ledger = {}
            previous = ledger.get(operation_id)
            if isinstance(previous, dict):
                if int(previous.get("user_id", 0) or 0) == int(user_id) and previous.get("package_id") == package_key:
                    return True, "duplicate", credit_balance, remaining
                return False, "request_conflict", credit_balance, remaining
            if credit_balance < package["referrals"]:
                return False, "insufficient", credit_balance, remaining

            entry["data_referral_credits_spent"] = int(entry.get("data_referral_credits_spent", 0)) + package["referrals"]
            entry["data_bonus_remaining_bytes"] = int(entry.get("data_bonus_remaining_bytes", 0)) + package["bytes"]
            entry["data_quota_remaining_bytes"] = remaining + package["bytes"]
            entry["data_quota_total_bytes"] = int(entry.get("data_quota_total_bytes", FREE_JOIN_QUOTA_BYTES)) + package["bytes"]
            entry["data_quota_packages_purchased"] = int(entry.get("data_quota_packages_purchased", 0)) + 1
            entry["last_data_package"] = package_key
            entry["last_data_package_at"] = datetime.now(timezone.utc).isoformat()
            users[str(user_id)] = entry
            data["users"] = users
            ledger[operation_id] = {
                "redemption_id": operation_id, "user_id": int(user_id),
                "package_id": package_key, "credits_spent": package["referrals"],
                "bytes_added": package["bytes"], "created_at": datetime.now(timezone.utc).isoformat(),
            }
            if len(ledger) > 10000:
                ledger = dict(list(ledger.items())[-10000:])
            data["data_package_redemptions"] = ledger
            if not _save_json_checked(USERS_DATA_FILE, data):
                return False, "storage_error", credit_balance, remaining
            return True, "ok", credit_balance - package["referrals"], entry["data_quota_remaining_bytes"]
    except (TypeError, ValueError, OSError) as exc:
        log.error("No se pudo canjear paquete user=%s (%s)", user_id, type(exc).__name__)
        return False, "storage_error", referral_stats(user_id)["data_package_credits"], get_remaining_quota(user_id)


_STORE_LOCK = threading.RLock()
STORE_PREMIUM_OFFERS = {
    5: {"id": "premium-5", "title": "Premium · 5 días", "price_cup": 350},
    15: {"id": "premium-15", "title": "Premium · 15 días", "price_cup": 500},
    20: {"id": "premium-20", "title": "Premium · 20 días", "price_cup": 1000},
    30: {"id": "premium-30", "title": "Premium · 30 días", "price_cup": 1500},
}
STORE_OPEN_STATUSES = {
    "awaiting_method", "awaiting_receipt", "receipt_received", "processing",
    "delivery_in_progress", "delivery_failed",
}
STORE_PREMIUM_REFERRAL_DEFAULTS = {5: 100}
STORE_RESELLER_DEFAULT_COMMISSION_PERCENT = 20


def _store_read() -> dict:
    data = _load_json(STORE_DATA_FILE)
    if not isinstance(data, dict):
        data = {}
    data.setdefault("products", [])
    data.setdefault("orders", [])
    data.setdefault("premium_referral_prices", {})
    data.setdefault("admin_archived_order_ids", [])
    data.setdefault("reseller_applications", {})
    data.setdefault("reseller_profiles", {})
    data.setdefault("reseller_commission_ledger", {})
    data.setdefault("reseller_settlements", {})
    data.setdefault("reseller_default_commission_percent", STORE_RESELLER_DEFAULT_COMMISSION_PERCENT)
    return data


def _store_write(data: dict) -> None:
    if not _save_json_checked(STORE_DATA_FILE, data):
        raise OSError("store_write_failed")


def store_reseller_default_commission_percent() -> int:
    with _STORE_LOCK:
        data = _store_read()
        try:
            rate = int(data.get("reseller_default_commission_percent", STORE_RESELLER_DEFAULT_COMMISSION_PERCENT))
        except (TypeError, ValueError):
            rate = STORE_RESELLER_DEFAULT_COMMISSION_PERCENT
        return max(1, min(50, rate))


def store_reseller_set_default_commission_percent(rate: int) -> int:
    rate = int(rate)
    if not 1 <= rate <= 50:
        raise ValueError("invalid_reseller_commission")
    with _STORE_LOCK:
        data = _store_read()
        data["reseller_default_commission_percent"] = rate
        profiles = data.get("reseller_profiles", {})
        if isinstance(profiles, dict):
            for profile in profiles.values():
                if isinstance(profile, dict) and profile.get("status") in {"approved", "suspended"}:
                    profile["commission_percent"] = rate
                    profile["updated_at"] = datetime.now(timezone.utc).isoformat()
        _store_write(data)
    return rate


def store_reseller_submit_application(user_id: int, name: str, contact: str,
                                      proposal: str, request_id: str) -> tuple[dict | None, str]:
    """Create one pending reseller application per user; request IDs make retries safe."""
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return None, "invalid_user"
    name = str(name or "").strip()
    contact = str(contact or "").strip()
    proposal = str(proposal or "").strip()
    request_id = str(request_id or "").strip().lower()
    if (user_id <= 0 or not 2 <= len(name) <= 80 or len(contact) > 80
            or not 10 <= len(proposal) <= 500
            or any(ord(char) < 32 and char not in "\n\t" for char in name + contact + proposal)
            or not re.fullmatch(r"[a-f0-9]{32}", request_id)):
        return None, "invalid_application"
    now = datetime.now(timezone.utc).isoformat()
    with _STORE_LOCK:
        data = _store_read()
        applications = data.get("reseller_applications")
        if not isinstance(applications, dict):
            applications = {}
            data["reseller_applications"] = applications
        previous = next((row for row in applications.values()
                         if isinstance(row, dict) and int(row.get("user_id", 0) or 0) == user_id
                         and row.get("request_id") == request_id), None)
        if previous:
            return dict(previous), "replay"
        active = next((row for row in applications.values()
                       if isinstance(row, dict) and int(row.get("user_id", 0) or 0) == user_id
                       and row.get("status") == "pending"), None)
        if active:
            return dict(active), "already_pending"
        profile = data.get("reseller_profiles", {}).get(str(user_id), {})
        if isinstance(profile, dict) and profile.get("status") in {"approved", "suspended"}:
            return None, "already_reseller"
        application_id = uuid.uuid4().hex[:16]
        application = {
            "id": application_id, "user_id": user_id, "name": name,
            "contact": contact, "proposal": proposal, "status": "pending",
            "request_id": request_id, "created_at": now, "updated_at": now,
        }
        applications[application_id] = application
        data["reseller_applications"] = dict(list(applications.items())[-1000:])
        try:
            _store_write(data)
        except OSError:
            return None, "storage_error"
        return dict(application), "created"


def store_reseller_application(application_id: str) -> dict | None:
    with _STORE_LOCK:
        row = _store_read().get("reseller_applications", {}).get(str(application_id))
        return dict(row) if isinstance(row, dict) else None


def store_reseller_admin_list(limit: int = 30) -> tuple[list[dict], list[dict]]:
    with _STORE_LOCK:
        data = _store_read()
        applications = data.get("reseller_applications", {})
        profiles = data.get("reseller_profiles", {})
        requests = [dict(row) for row in applications.values() if isinstance(row, dict)] if isinstance(applications, dict) else []
        accounts = [dict(row) for row in profiles.values() if isinstance(row, dict)] if isinstance(profiles, dict) else []
        requests.sort(key=lambda row: str(row.get("created_at", "")), reverse=True)
        accounts.sort(key=lambda row: str(row.get("approved_at", "")), reverse=True)
        return requests[:max(0, int(limit))], accounts[:max(0, int(limit))]


def store_reseller_review(application_id: str, action: str, admin_id: int) -> dict | None:
    if action not in {"approve", "reject"}:
        return None
    now = datetime.now(timezone.utc).isoformat()
    with _STORE_LOCK:
        data = _store_read()
        applications = data.get("reseller_applications", {})
        row = applications.get(str(application_id)) if isinstance(applications, dict) else None
        if not isinstance(row, dict) or row.get("status") != "pending":
            return None
        user_id = int(row.get("user_id", 0) or 0)
        row.update({"status": "approved" if action == "approve" else "rejected",
                    "reviewed_by": int(admin_id), "updated_at": now})
        if action == "approve":
            profiles = data.setdefault("reseller_profiles", {})
            if not isinstance(profiles, dict):
                profiles = {}
                data["reseller_profiles"] = profiles
            previous = profiles.get(str(user_id), {})
            try:
                rate = int(previous.get("commission_percent", data.get("reseller_default_commission_percent", STORE_RESELLER_DEFAULT_COMMISSION_PERCENT)))
            except (TypeError, ValueError):
                rate = STORE_RESELLER_DEFAULT_COMMISSION_PERCENT
            profiles[str(user_id)] = {
                "user_id": user_id, "application_id": str(application_id),
                "status": "approved", "commission_percent": max(1, min(50, rate)),
                "balance_cup": max(0, int(previous.get("balance_cup", 0) or 0)),
                "total_earned_cup": max(0, int(previous.get("total_earned_cup", 0) or 0)),
                "total_retained_cup": max(0, int(previous.get("total_retained_cup", 0) or 0)),
                "total_paid_cup": max(0, int(previous.get("total_paid_cup", 0) or 0)),
                "approved_at": now, "approved_by": int(admin_id),
            }
        try:
            _store_write(data)
        except OSError:
            return None
        return dict(row)


def store_reseller_set_status(user_id: int, status: str, admin_id: int) -> dict | None:
    if status not in {"approved", "suspended"}:
        return None
    with _STORE_LOCK:
        data = _store_read()
        profiles = data.get("reseller_profiles", {})
        profile = profiles.get(str(int(user_id))) if isinstance(profiles, dict) else None
        if not isinstance(profile, dict):
            return None
        profile.update({"status": status, "updated_at": datetime.now(timezone.utc).isoformat(),
                        "updated_by": int(admin_id)})
        try:
            _store_write(data)
        except OSError:
            return None
        return dict(profile)


def store_reseller_mark_paid(user_id: int, admin_id: int) -> dict | None:
    user_id = int(user_id)
    with _STORE_LOCK:
        data = _store_read()
        profiles = data.get("reseller_profiles", {})
        profile = profiles.get(str(user_id)) if isinstance(profiles, dict) else None
        if not isinstance(profile, dict) or int(profile.get("balance_cup", 0) or 0) <= 0:
            return None
        amount = int(profile.get("balance_cup", 0) or 0)
        settlement_id = uuid.uuid4().hex[:16]
        profile["balance_cup"] = 0
        profile["total_paid_cup"] = int(profile.get("total_paid_cup", 0) or 0) + amount
        profile["last_paid_at"] = datetime.now(timezone.utc).isoformat()
        ledger = data.setdefault("reseller_settlements", {})
        if not isinstance(ledger, dict):
            ledger = {}
            data["reseller_settlements"] = ledger
        ledger[settlement_id] = {"id": settlement_id, "user_id": user_id, "amount_cup": amount,
                                 "paid_by": int(admin_id), "created_at": profile["last_paid_at"]}
        try:
            _store_write(data)
        except OSError:
            return None
        return {"user_id": user_id, "amount_cup": amount, "id": settlement_id}


def store_reseller_public_status(user_id: int) -> dict:
    user_id = int(user_id)
    with _STORE_LOCK:
        data = _store_read()
        profile = data.get("reseller_profiles", {}).get(str(user_id), {})
        applications = data.get("reseller_applications", {})
        latest = [row for row in applications.values() if isinstance(row, dict)
                  and int(row.get("user_id", 0) or 0) == user_id] if isinstance(applications, dict) else []
        latest.sort(key=lambda row: str(row.get("created_at", "")), reverse=True)
        application = latest[0] if latest else None
        safe_app = {key: application.get(key) for key in ("id", "name", "status", "created_at", "updated_at") if key in application} if application else None
        safe_profile = None
        if isinstance(profile, dict) and profile.get("status") in {"approved", "suspended"}:
            safe_profile = {key: profile.get(key) for key in (
                "status", "commission_percent", "balance_cup", "total_earned_cup",
                "total_retained_cup", "total_paid_cup", "approved_at"
            )}
        return {"application": safe_app, "reseller": safe_profile,
                "default_commission_percent": store_reseller_default_commission_percent()}


def store_reseller_customer_attribution(user_id: int, reseller_id: int) -> bool:
    user_id, reseller_id = int(user_id), int(reseller_id)
    if user_id <= 0 or reseller_id <= 0 or user_id == reseller_id:
        return False
    with _STORE_LOCK:
        profile = _store_read().get("reseller_profiles", {}).get(str(reseller_id), {})
        if not isinstance(profile, dict) or profile.get("status") != "approved":
            return False
    with _USERS_DATA_LOCK:
        data = _load_json(USERS_DATA_FILE)
        users = data.get("users", {})
        customer = users.get(str(user_id)) if isinstance(users, dict) else None
        if not isinstance(customer, dict) or customer.get("reseller_referred_by"):
            return False
        customer["reseller_referred_by"] = reseller_id
        customer["reseller_attributed_at"] = datetime.now(timezone.utc).isoformat()
        return _save_json_checked(USERS_DATA_FILE, data)


def store_reseller_admin_text() -> tuple[str, InlineKeyboardMarkup]:
    applications, profiles = store_reseller_admin_list(30)
    pending = [row for row in applications if row.get("status") == "pending"]
    lines = [f"Comisión global: {store_reseller_default_commission_percent()}%.",
             f"Solicitudes pendientes: {len(pending)}.",
             f"Cuentas de revendedor: {len(profiles)}.",
             "La comisión se registra cuando el pedido queda entregado; los pagos se anotan manualmente."]
    buttons = [[btn(f"📨 {str(row.get('name') or 'Solicitud')[:24]} · {row.get('user_id')}",
                    callback_data=f"admin:store:reseller:application:{row.get('id')}")]
               for row in pending[:20]]
    active_profiles = [row for row in profiles if row.get("status") in {"approved", "suspended"}]
    buttons += [[btn(f"{'✅' if row.get('status') == 'approved' else '⏸'} Revendedor {row.get('user_id')} · "
                     f"{int(row.get('balance_cup', 0) or 0)} CUP",
                     callback_data=f"admin:store:reseller:profile:{row.get('user_id')}")]
                for row in active_profiles[:20]]
    buttons += [[btn("⚙️ cambiar comisión global", callback_data="admin:store:reseller:rate")],
                [btn("⬅️ gestión de la Tienda", callback_data="admin:store")]]
    return card("🤝 programa de revendedores", lines), InlineKeyboardMarkup(buttons)


def store_reseller_application_text(application: dict) -> tuple[str, InlineKeyboardMarkup]:
    lines = [f"Solicitud: {{mono:{application.get('id', '')}}}",
             f"Usuario Telegram: {{mono:{application.get('user_id', '?')}}}",
             f"Nombre: {html.escape(str(application.get('name') or '')[:80], quote=False)}",
             f"Contacto: {html.escape(str(application.get('contact') or 'No indicado')[:80], quote=False)}",
             f"Propuesta: {html.escape(str(application.get('proposal') or '')[:500], quote=False)}",
             f"Estado: {application.get('status', 'desconocido')}"]
    key = str(application.get("id", ""))
    markup = InlineKeyboardMarkup([
        [btn("✅ aceptar", callback_data=f"admin:store:reseller:review:{key}:approve"),
         btn("❌ rechazar", callback_data=f"admin:store:reseller:review:{key}:reject")],
        [btn("⬅️ solicitudes y revendedores", callback_data="admin:store:resellers")],
    ])
    return card("📨 solicitud de revendedor", lines), markup


def store_reseller_profile_text(profile: dict) -> tuple[str, InlineKeyboardMarkup]:
    user_id = int(profile.get("user_id", 0) or 0)
    status = str(profile.get("status", ""))
    lines = [f"ID Telegram: {{mono:{user_id}}}", f"Estado: {status}",
             f"Comisión: {int(profile.get('commission_percent', 0) or 0)}%",
             f"Saldo pendiente: {int(profile.get('balance_cup', 0) or 0)} CUP",
             f"Total generado: {int(profile.get('total_earned_cup', 0) or 0)} CUP",
             f"Comisión retenida en ventas Premium: {int(profile.get('total_retained_cup', 0) or 0)} CUP",
             f"Total liquidado: {int(profile.get('total_paid_cup', 0) or 0)} CUP"]
    toggle = "suspend" if status == "approved" else "activate"
    label = "⏸ suspender" if status == "approved" else "▶️ reactivar"
    return card("👤 cuenta de revendedor", lines), InlineKeyboardMarkup([
        [btn(label, callback_data=f"admin:store:reseller:{toggle}:{user_id}"),
         btn("💸 registrar liquidación", callback_data=f"admin:store:reseller:paid:{user_id}")],
        [btn("⬅️ volver", callback_data="admin:store:resellers")],
    ])


def store_admin_recent_orders(limit: int = 18) -> list[dict]:
    """Return the visible recent-order view; archived sales remain in the ledger."""
    with _STORE_LOCK:
        data = _store_read()
        archived_raw = data.get("admin_archived_order_ids", [])
        archived = {str(value) for value in archived_raw} if isinstance(archived_raw, list) else set()
        orders = data.get("orders", [])
        rows = [dict(order) for order in orders if isinstance(order, dict)
                and str(order.get("id", "")) not in archived] if isinstance(orders, list) else []
        rows.sort(key=lambda row: str(row.get("created_at") or row.get("updated_at") or ""), reverse=True)
        return rows[:max(0, int(limit))]


def store_archive_recent_orders() -> tuple[int, int]:
    """Hide only closed orders from admin recent lists; preserve orders and accounting."""
    terminal = {"delivered", "rejected", "cancelled"}
    with _STORE_LOCK:
        data = _store_read()
        orders = data.get("orders", [])
        orders = [order for order in orders if isinstance(order, dict)] if isinstance(orders, list) else []
        archived_raw = data.get("admin_archived_order_ids", [])
        archived = {str(value) for value in archived_raw} if isinstance(archived_raw, list) else set()
        before = len(archived)
        open_count = 0
        for order in orders:
            status = str(order.get("status", "")).lower()
            order_id = str(order.get("id", "")).strip()
            if status in STORE_OPEN_STATUSES:
                open_count += 1
            elif status in terminal and order_id:
                archived.add(order_id)
        newly_archived = len(archived) - before
        if newly_archived:
            data["admin_archived_order_ids"] = sorted(archived)
            _store_write(data)
        return newly_archived, open_count


PURCHASE_POINT_DISCOUNT_PERCENT = 2
PURCHASE_POINTS_MAX_PER_ORDER = 50


def _record_purchase_point_movement(data: dict, user_id: int, delta: int,
                                    kind: str, movement_id: str) -> bool:
    """Update the separate purchase-points wallet idempotently inside store.json."""
    if user_id <= 0 or delta == 0 or kind not in {"earned", "spent", "refund"}:
        return False
    balances = data.setdefault("purchase_points_balances", {})
    ledger = data.setdefault("purchase_points_movements", {})
    if not isinstance(balances, dict):
        balances = {}
        data["purchase_points_balances"] = balances
    if not isinstance(ledger, dict):
        ledger = {}
        data["purchase_points_movements"] = ledger
    key = str(movement_id)
    if key in ledger:
        return False
    try:
        balance = max(0, int(balances.get(str(user_id), 0) or 0))
    except (TypeError, ValueError):
        balance = 0
    if balance + delta < 0:
        return False
    balances[str(user_id)] = balance + int(delta)
    ledger[key] = {
        "id": key, "user_id": int(user_id), "delta": int(delta),
        "kind": kind, "created_at": datetime.now(timezone.utc).isoformat(),
    }
    return True


def purchase_points_stats(user_id: int) -> dict:
    """Return loyalty points only; referral balance remains in users.json."""
    with _STORE_LOCK:
        data = _store_read()
        balances = data.get("purchase_points_balances", {})
        movements = data.get("purchase_points_movements", {})
        try:
            balance = max(0, int(balances.get(str(int(user_id)), 0) or 0)) if isinstance(balances, dict) else 0
        except (TypeError, ValueError):
            balance = 0
        rows = [row for row in movements.values()
                if isinstance(row, dict) and int(row.get("user_id", 0) or 0) == int(user_id)] \
            if isinstance(movements, dict) else []
        earned = sum(max(0, int(row.get("delta", 0) or 0))
                     for row in rows if row.get("kind") == "earned")
        spent = sum(max(0, -int(row.get("delta", 0) or 0))
                    for row in rows if row.get("kind") == "spent")
        refunded = sum(max(0, int(row.get("delta", 0) or 0))
                       for row in rows if row.get("kind") == "refund")
        return {"balance": balance, "earned": earned, "spent": max(0, spent - refunded)}


def purchase_point_discount(price_cup: int, available_points: int) -> tuple[int, int]:
    """Round the 2%-per-point discount to whole CUP; do not consume a zero-value point."""
    price = max(0, int(price_cup or 0))
    points = min(PURCHASE_POINTS_MAX_PER_ORDER, max(0, int(available_points or 0)))
    discount = min(price, (price * points * PURCHASE_POINT_DISCOUNT_PERCENT + 50) // 100)
    return (points, discount) if discount > 0 else (0, 0)


def store_premium_catalog() -> list[dict]:
    """Premium offers remain available to the dedicated plans screen."""
    with _STORE_LOCK:
        data = _store_read()
        referral_prices = data.get("premium_referral_prices", {})
        catalog = []
        for days, offer in STORE_PREMIUM_OFFERS.items():
            item = dict(offer)
            item.update({"kind": "premium", "days": days,
                         "referral_price": max(0, int(referral_prices.get(
                             str(days), STORE_PREMIUM_REFERRAL_DEFAULTS.get(days, 0)
                         ) or 0))})
            catalog.append(item)
        custom = data.get("custom_premium_offers", [])
        if isinstance(custom, list):
            for offer in custom:
                if not isinstance(offer, dict) or not offer.get("active", True):
                    continue
                try:
                    days = int(offer.get("days", 0))
                    price_cup = int(offer.get("price_cup", 0))
                    referral_price = int(offer.get("referral_price", 0) or 0)
                except (TypeError, ValueError):
                    continue
                if (not offer.get("id") or not offer.get("title") or days <= 0
                        or price_cup <= 0 or referral_price < 0):
                    continue
                item = dict(offer)
                item.update({"kind": "premium", "days": days, "price_cup": price_cup,
                             "referral_price": referral_price, "manual": True})
                catalog.append(item)
        return catalog


_STORE_PRODUCT_CATEGORIES = {"premium", "vip", "otro"}


def _store_product_visible_in_app(item: dict) -> bool:
    if item.get("app_visibility_configured") is True:
        return item.get("visible_en_app") is True
    return item.get("visible_en_app") is True or item.get("visible_en_bot", True) is True


def _store_file_products(*, app: bool = False) -> list[dict]:
    """Return visible file products; legacy bot publications also appear in the app."""
    with _STORE_LOCK:
        products = _store_read().get("products", [])
        if not isinstance(products, list):
            return []
        visible_key = "visible_en_app" if app else "visible_en_bot"
        legacy_default = True
        visible_products = []
        for item in products:
            if (not isinstance(item, dict) or not item.get("active", True)
                    or item.get("kind") != "file" or not item.get("file_id") or not item.get("id")):
                continue
            visible = _store_product_visible_in_app(item) if app else item.get(visible_key, legacy_default) is True
            if visible:
                published = dict(item)
                if app:
                    published["visible_en_app"] = True
                visible_products.append(published)
        return visible_products


def store_catalog() -> list[dict]:
    """Bot Tienda: manually published Premium plans and active file products."""
    manual_plans = [item for item in store_premium_catalog() if item.get("manual")]
    return manual_plans + _store_file_products(app=False)


def store_app_catalog() -> list[dict]:
    """Active bot-store publications shown in the app unless explicitly hidden there."""
    return _store_file_products(app=True)


def store_admin_catalog() -> list[dict]:
    """All saved file products for administrators, including paused/hidden entries."""
    with _STORE_LOCK:
        products = _store_read().get("products", [])
        return [dict(item) for item in products if isinstance(item, dict)
                and item.get("kind") == "file" and item.get("id")]


def store_all_catalog() -> list[dict]:
    """Legacy purchase lookup containing Premium offers and published files."""
    return store_premium_catalog() + _store_file_products(app=False)


def store_get_item(item_id: str) -> dict | None:
    return next((item for item in store_all_catalog() if str(item.get("id")) == str(item_id)), None)


def store_get_catalog_product(item_id: str) -> dict | None:
    return next((item for item in store_catalog() if str(item.get("id")) == str(item_id)), None)


def store_get_app_product(item_id: str) -> dict | None:
    return next((item for item in store_app_catalog() if str(item.get("id")) == str(item_id)), None)


def store_create_product(file_id: str, filename: str, title: str,
                         price_cup: int, referral_price: int, *, description: str = "",
                         category: str = "otro", photo_file_id: str | None = None,
                         visible_en_bot: bool = True, visible_en_app: bool = True,
                         popular: bool = False) -> str:
    title = str(title or "").strip()
    description = str(description or "").strip()
    category = str(category or "").strip().lower()
    try:
        price_cup = int(price_cup)
        referral_price = int(referral_price)
    except (TypeError, ValueError):
        raise ValueError("invalid_product")
    if (not file_id or not title or len(title) > 80 or len(description) > 2000
            or category not in _STORE_PRODUCT_CATEGORIES
            or not 0 <= price_cup <= 10_000_000 or not 0 <= referral_price <= 10_000_000):
        raise ValueError("invalid_product")
    product_id = "f" + uuid.uuid4().hex[:12]
    entry = {
        "id": product_id,
        "kind": "file",
        "title": title[:80],
        "description": description[:2000],
        "category": category,
        "filename": str(filename or "archivo")[:180],
        "file_id": str(file_id),
        "photo_file_id": str(photo_file_id) if photo_file_id else None,
        "price_cup": int(price_cup),
        "referral_price": int(referral_price),
        "active": True,
        "visible_en_bot": bool(visible_en_bot),
        "visible_en_app": bool(visible_en_app),
        "app_visibility_configured": True,
        "popular": bool(popular),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    with _STORE_LOCK:
        data = _store_read()
        products = data.get("products", [])
        if not isinstance(products, list):
            products = []
        products.insert(0, entry)
        data["products"] = products[:500]
        _store_write(data)
    return product_id


def store_update_product(product_id: str, **fields) -> dict | None:
    """Update only supported product fields; order snapshots are never rewritten."""
    allowed = {"title", "description", "category", "filename", "file_id", "photo_file_id",
               "price_cup", "referral_price", "active", "visible_en_bot", "visible_en_app", "popular"}
    if not fields or set(fields) - allowed:
        raise ValueError("invalid_product_fields")
    normalized = dict(fields)
    if "title" in normalized:
        normalized["title"] = str(normalized["title"] or "").strip()[:80]
        if not normalized["title"]:
            raise ValueError("invalid_product_title")
    if "description" in normalized:
        normalized["description"] = str(normalized["description"] or "").strip()[:2000]
    if "category" in normalized:
        normalized["category"] = str(normalized["category"] or "").strip().lower()
        if normalized["category"] not in _STORE_PRODUCT_CATEGORIES:
            raise ValueError("invalid_product_category")
    for key in ("price_cup", "referral_price"):
        if key in normalized:
            try:
                normalized[key] = int(normalized[key])
            except (TypeError, ValueError):
                raise ValueError("invalid_product_price")
            if not 0 <= normalized[key] <= 10_000_000:
                raise ValueError("invalid_product_price")
    if "file_id" in normalized and not str(normalized["file_id"] or "").strip():
        raise ValueError("invalid_delivery_file")
    if "filename" in normalized:
        normalized["filename"] = str(normalized["filename"] or "archivo")[:180]
    if "photo_file_id" in normalized:
        normalized["photo_file_id"] = str(normalized["photo_file_id"] or "") or None
    for key in ("active", "visible_en_bot", "visible_en_app", "popular"):
        if key in normalized:
            normalized[key] = bool(normalized[key])
    if "visible_en_app" in normalized:
        normalized["app_visibility_configured"] = True
    with _STORE_LOCK:
        data = _store_read()
        for item in data.get("products", []):
            if isinstance(item, dict) and str(item.get("id")) == str(product_id):
                item.update(normalized)
                item["updated_at"] = datetime.now(timezone.utc).isoformat()
                try:
                    _store_write(data)
                except OSError:
                    return None
                return dict(item)
    return None


def store_delete_product(product_id: str) -> bool:
    """Delete a listing only; prior order snapshots remain in the orders collection."""
    with _STORE_LOCK:
        data = _store_read()
        products = data.get("products", [])
        if not isinstance(products, list):
            return False
        kept = [item for item in products
                if not (isinstance(item, dict) and str(item.get("id")) == str(product_id)
                        and item.get("kind") == "file")]
        if len(kept) == len(products):
            return False
        data["products"] = kept
        try:
            _store_write(data)
        except OSError:
            return False
        return True


def store_set_premium_referral_price(days: int, amount: int) -> None:
    if days not in STORE_PREMIUM_OFFERS or not 0 <= amount <= 10_000_000:
        raise ValueError("invalid_premium_price")
    with _STORE_LOCK:
        data = _store_read()
        prices = data.get("premium_referral_prices", {})
        if not isinstance(prices, dict):
            prices = {}
        prices[str(days)] = int(amount)
        data["premium_referral_prices"] = prices
        _store_write(data)


def store_manual_premium_offers() -> list[dict]:
    with _STORE_LOCK:
        offers = _store_read().get("custom_premium_offers", [])
        return [dict(item) for item in offers if isinstance(item, dict) and item.get("id")]


def store_create_manual_premium_offer(title: str, days: int, price_cup: int,
                                      referral_price: int = 0) -> str:
    title = str(title or "").strip()
    try:
        days, price_cup, referral_price = int(days), int(price_cup), int(referral_price)
    except (TypeError, ValueError):
        raise ValueError("invalid_manual_premium_offer")
    if (not title or len(title) > 80 or any(ord(char) < 32 for char in title)
            or not 1 <= days <= 3650 or not 1 <= price_cup <= 10_000_000
            or not 0 <= referral_price <= 10_000_000):
        raise ValueError("invalid_manual_premium_offer")
    offer_id = "pm" + uuid.uuid4().hex[:12]
    offer = {
        "id": offer_id, "kind": "premium", "manual": True, "title": title,
        "days": days, "price_cup": price_cup, "referral_price": referral_price,
        "active": True, "created_at": datetime.now(timezone.utc).isoformat(),
    }
    with _STORE_LOCK:
        data = _store_read()
        offers = data.get("custom_premium_offers", [])
        if not isinstance(offers, list):
            offers = []
        offers.insert(0, offer)
        data["custom_premium_offers"] = offers[:200]
        _store_write(data)
    return offer_id


def store_delete_manual_premium_offer(offer_id: str) -> bool:
    """Delete a manual offer without changing snapshots of previous orders."""
    with _STORE_LOCK:
        data = _store_read()
        offers = data.get("custom_premium_offers", [])
        if not isinstance(offers, list):
            return False
        kept = [item for item in offers if not (
            isinstance(item, dict) and str(item.get("id")) == str(offer_id)
        )]
        if len(kept) == len(offers):
            return False
        data["custom_premium_offers"] = kept
        _store_write(data)
        return True


def store_archive_product(product_id: str) -> bool:
    with _STORE_LOCK:
        data = _store_read()
        products = data.get("products", [])
        for product in products if isinstance(products, list) else []:
            if isinstance(product, dict) and product.get("id") == product_id and product.get("active", True):
                product["active"] = False
                product["archived_at"] = datetime.now(timezone.utc).isoformat()
                try:
                    _store_write(data)
                except OSError:
                    return False
                return True
    return False


def store_registered_buyer_identity(user_id: int, fallback_name: str,
                                    fallback_username: str | None) -> tuple[str, str]:
    """Resolve APK buyer identity from the server's Telegram profile, not the client payload."""
    try:
        users = _load_json(USERS_DATA_FILE).get("users", {})
        entry = users.get(str(int(user_id)), {}) if isinstance(users, dict) else {}
    except Exception:
        entry = {}
    if not isinstance(entry, dict):
        entry = {}
    first_name = str(entry.get("first_name") or "").strip()
    canonical_name = str(entry.get("full_name") or "").strip() or first_name
    name = canonical_name or "Usuario vinculado"
    username = str(entry.get("username") or "").strip().lstrip("@")[:64]
    return name[:80], username


def store_create_cash_order(user_id: int, item_id: str, name: str, username: str | None, *,
                            item_lookup=store_get_item, request_id: str | None = None,
                            use_purchase_points: bool = False,
                            allow_multiple_open_orders: bool = False) -> dict | None:
    if user_id <= 0 or (request_id and not re.fullmatch(r"[a-f0-9]{32}", request_id)):
        return None
    reseller_id = 0
    with _USERS_DATA_LOCK:
        users_data = _load_json(USERS_DATA_FILE)
        users = users_data.get("users", {})
        customer = users.get(str(int(user_id)), {}) if isinstance(users, dict) else {}
        if isinstance(customer, dict):
            try:
                reseller_id = max(0, int(customer.get("reseller_referred_by", 0) or 0))
            except (TypeError, ValueError):
                reseller_id = 0
    with _STORE_LOCK:
        data = _store_read()
        orders = data.get("orders", [])
        if not isinstance(orders, list):
            orders = []
        if request_id:
            existing = next((row for row in orders if isinstance(row, dict)
                             and int(row.get("user_id", 0) or 0) == int(user_id)
                             and row.get("idempotency_key") == request_id), None)
            if existing:
                return {**existing, "_idempotent_replay": True}
        if (not allow_multiple_open_orders
                and any(isinstance(row, dict) and int(row.get("user_id", 0) or 0) == int(user_id)
                        and row.get("status") in STORE_OPEN_STATUSES for row in orders)):
            return None
        item = item_lookup(item_id)
        if not item or int(item.get("price_cup", 0) or 0) <= 0:
            return None
        gross = int(item["price_cup"])
        order_id = uuid.uuid4().hex[:12]
        points_used = 0
        discount_cup = 0
        if use_purchase_points:
            balances = data.get("purchase_points_balances", {})
            try:
                available_points = max(0, int(balances.get(str(user_id), 0) or 0)) if isinstance(balances, dict) else 0
            except (TypeError, ValueError):
                available_points = 0
            points_used, discount_cup = purchase_point_discount(gross, available_points)
            if points_used and not _record_purchase_point_movement(
                    data, user_id, -points_used, "spent", f"order:{order_id}:points-spent"):
                return None
        amount_cup = max(0, gross - discount_cup)
        commission = max(0, round(amount_cup * 0.05)) if item.get("kind") == "file" else 0
        reseller_profile = data.get("reseller_profiles", {}).get(str(reseller_id), {}) if reseller_id else {}
        if not isinstance(reseller_profile, dict) or reseller_profile.get("status") != "approved":
            reseller_id = 0
            reseller_rate = 0
        else:
            try:
                reseller_rate = max(1, min(50, int(reseller_profile.get("commission_percent", 0) or 0)))
            except (TypeError, ValueError):
                reseller_rate = 0
            if reseller_rate <= 0:
                reseller_id = 0
        reseller_commission = ((amount_cup * reseller_rate + 50) // 100) if reseller_id else 0
        order = {
            "id": order_id, "user_id": int(user_id),
            "buyer_name": str(name or "Usuario")[:80],
            "username": str(username or "").lstrip("@")[:64],
            "buyer_phone": get_user_todus_number(user_id),
            "item_id": str(item_id), "item": item,
            "original_price_cup": gross, "amount_cup": amount_cup,
            "discount_cup": discount_cup, "purchase_points_used": points_used,
            "amount_referral": 0,
            "commission_rate": 0.05 if item.get("kind") == "file" else 0,
            "commission_cup": commission, "net_cup": amount_cup - commission,
            "reseller_user_id": reseller_id,
            "reseller_commission_percent": reseller_rate,
            "reseller_commission_cup": reseller_commission,
            "reseller_commission_credited": False,
            "method": "puntos de compra" if amount_cup == 0 else "",
            "status": "processing" if amount_cup == 0 else "awaiting_method",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        if reseller_id and item.get("kind") == "premium":
            order.update({
                "commission_settlement_mode": "retained_at_source",
                "owner_amount_due_cup": max(0, amount_cup - reseller_commission),
            })
        if request_id:
            order["idempotency_key"] = request_id
        orders.insert(0, order)
        data["orders"] = orders[:500]
        try:
            _store_write(data)
        except OSError:
            return None
        return order


def store_create_catalog_cash_order(user_id: int, item_id: str, name: str,
                                   username: str | None, request_id: str | None = None,
                                   use_purchase_points: bool = False) -> dict | None:
    """App-only order adapter; Premium purchases belong to the plans flow."""
    if not store_get_app_product(item_id):
        return None
    name, username = store_registered_buyer_identity(user_id, name, username)
    order = store_create_cash_order(
        user_id, item_id, name, username, item_lookup=store_get_app_product,
        request_id=request_id, use_purchase_points=use_purchase_points,
    )
    if order is None and store_open_order_for_user(user_id):
        return {"_pending": True}
    return order


def store_create_app_premium_cash_order(user_id: int, plan_id: str, name: str,
                                        username: str | None, method: str,
                                        request_id: str) -> dict | None:
    """Create an APK Premium sale using the server price and admin-approved delivery flow."""
    allowed = {str(item.get("id")) for item in store_premium_catalog()}
    if str(plan_id) not in allowed or method not in {"Transfermóvil", "Saldo móvil"}:
        return None
    name, username = store_registered_buyer_identity(user_id, name, username)
    order = store_create_cash_order(int(user_id), str(plan_id), name, username,
                                    request_id=request_id, allow_multiple_open_orders=True)
    if not order:
        return None
    if order.get("_idempotent_replay"):
        return order
    return store_update_order(
        str(order["id"]), status="awaiting_receipt", method=method,
        payment_source="apk", receipt_verification="manual_admin_required",
    )


def store_resolve_registered_buyer_id(identifier: int | str) -> tuple[int | None, str | None]:
    """Accept numeric Telegram IDs directly; resolve usernames from known Telegram profiles."""
    value = str(identifier or "").strip()
    if re.fullmatch(r"[1-9]\d{0,19}", value):
        return int(value), None
    try:
        with _USERS_DATA_LOCK:
            users = _load_json(USERS_DATA_FILE).get("users", {})
    except Exception:
        return None, "buyer_lookup_unavailable"
    if not isinstance(users, dict):
        return None, "buyer_not_registered"

    username = value[1:] if value.startswith("@") else value
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", username):
        return None, "invalid_buyer_identifier"
    matches: list[int] = []
    for raw_user_id, entry in users.items():
        if not isinstance(entry, dict):
            continue
        saved_username = str(entry.get("username") or "").strip().lstrip("@")
        if saved_username.casefold() != username.casefold():
            continue
        try:
            matched_id = int(raw_user_id)
        except (TypeError, ValueError):
            continue
        if matched_id > 0:
            matches.append(matched_id)
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        return None, "buyer_username_ambiguous"
    return None, "buyer_not_registered"


def store_create_reseller_premium_order(reseller_id: int, buyer_id: int | str, plan_id: str,
                                        method: str, request_id: str) -> dict | None:
    """Create a Premium sale requested by an approved reseller for a registered buyer."""
    try:
        reseller_id = int(reseller_id)
    except (TypeError, ValueError):
        return None
    if (reseller_id <= 0 or not isinstance(method, str)
            or method not in {"Transfermóvil", "Saldo móvil"}
            or not re.fullmatch(r"[a-f0-9]{32}", str(request_id or ""))):
        return None
    buyer_id, buyer_error = store_resolve_registered_buyer_id(buyer_id)
    if buyer_error:
        return {"_error": buyer_error}
    if buyer_id is None:
        return {"_error": "buyer_not_registered"}
    if buyer_id == reseller_id:
        return {"_error": "buyer_is_reseller"}
    if not isinstance(method, str):
        return None
    item = next((entry for entry in store_premium_catalog()
                 if str(entry.get("id")) == str(plan_id)
                 and int(entry.get("price_cup", 0) or 0) > 0), None)
    if not item:
        return {"_error": "premium_plan_unavailable"}
    buyer_name, buyer_username = store_registered_buyer_identity(buyer_id, "", "")
    gross = int(item["price_cup"])
    with _STORE_LOCK:
        data = _store_read()
        profiles = data.get("reseller_profiles", {})
        profile = profiles.get(str(reseller_id)) if isinstance(profiles, dict) else None
        if not isinstance(profile, dict) or profile.get("status") != "approved":
            return {"_error": "reseller_not_approved"}
        orders = data.get("orders", [])
        if not isinstance(orders, list):
            orders = []
        replay = next((row for row in orders if isinstance(row, dict)
                       and int(row.get("reseller_user_id", 0) or 0) == reseller_id
                       and row.get("idempotency_key") == request_id), None)
        if replay:
            if (int(replay.get("user_id", 0) or 0) != buyer_id
                    or str(replay.get("item_id", "")) != str(item["id"])
                    or str(replay.get("method", "")) != method):
                return {"_error": "idempotency_conflict"}
            return {**replay, "_idempotent_replay": True}
        pending = next((row for row in orders if isinstance(row, dict)
                        and int(row.get("user_id", 0) or 0) == buyer_id
                        and row.get("status") in STORE_OPEN_STATUSES), None)
        if pending:
            same_order = (
                int(pending.get("reseller_user_id", 0) or 0) == reseller_id
                and str(pending.get("payment_source", "")) == "reseller_portal"
                and str(pending.get("item_id", "")) == str(item["id"])
                and str(pending.get("method", "")) == method
            )
            if same_order:
                return {**pending, "_idempotent_replay": True}
            return {"_error": "buyer_has_open_order"}
        try:
            rate = max(1, min(50, int(profile.get(
                "commission_percent", data.get("reseller_default_commission_percent",
                                               STORE_RESELLER_DEFAULT_COMMISSION_PERCENT)))))
        except (TypeError, ValueError):
            rate = STORE_RESELLER_DEFAULT_COMMISSION_PERCENT
        commission = (gross * rate + 50) // 100
        owner_due = gross - commission
        if owner_due <= 0:
            return {"_error": "invalid_reseller_commission"}
        order_id = uuid.uuid4().hex[:12]
        order = {
            "id": order_id, "user_id": buyer_id,
            "buyer_name": buyer_name, "username": buyer_username,
            "buyer_phone": get_user_todus_number(buyer_id),
            "item_id": str(item["id"]), "item": dict(item),
            "original_price_cup": gross, "amount_cup": gross,
            "discount_cup": 0, "purchase_points_used": 0, "amount_referral": 0,
            "commission_rate": 0, "commission_cup": 0, "net_cup": gross,
            "reseller_user_id": reseller_id,
            "reseller_commission_percent": rate,
            "reseller_commission_cup": commission,
            "reseller_commission_credited": False,
            "commission_settlement_mode": "retained_at_source",
            "owner_amount_due_cup": owner_due,
            "owner_payment_verified": False, "owner_payment_verified_cup": 0,
            "method": method, "status": "awaiting_receipt",
            "payment_source": "reseller_portal",
            "receipt_verification": "admin_owner_transfer",
            "reseller_order_created_by": reseller_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "idempotency_key": request_id,
        }
        orders.insert(0, order)
        data["orders"] = orders[:500]
        try:
            _store_write(data)
        except OSError:
            return {"_error": "order_storage_unavailable"}
        return dict(order)


def store_orders_for_user(user_id: int) -> list[dict]:
    with _STORE_LOCK:
        orders = _store_read().get("orders", [])
        return [dict(order) for order in orders if isinstance(order, dict)
                and int(order.get("user_id", 0) or 0) == int(user_id)][:50]


def store_order_for_user(user_id: int, order_id: str) -> dict | None:
    order = store_order(order_id)
    if not order or int(order.get("user_id", 0) or 0) != int(user_id):
        return None
    return order


def store_order(order_id: str) -> dict | None:
    with _STORE_LOCK:
        orders = _store_read().get("orders", [])
        return next((dict(order) for order in orders
                     if isinstance(order, dict) and str(order.get("id")) == str(order_id)), None)


def _is_retained_reseller_premium_order(order: dict | None) -> bool:
    if not isinstance(order, dict) or order.get("commission_settlement_mode") != "retained_at_source":
        return False
    item = order.get("item", {})
    try:
        reseller_id = int(order.get("reseller_user_id", 0) or 0)
    except (TypeError, ValueError):
        return False
    return isinstance(item, dict) and item.get("kind") == "premium" and reseller_id > 0


STORE_ACTIVATION_CODE_RE = re.compile(r"T4S3-[A-F0-9]{24}")


def _activation_receipt_cipher() -> Fernet:
    secret = (os.getenv("STORE_ACTIVATION_RECEIPT_KEY", "").strip()
              or os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
              or TELEGRAM_BOT_TOKEN.strip())
    if not secret:
        raise RuntimeError("activation_receipt_key_unavailable")
    key = hmac.new(secret.encode("utf-8"), b"tod4s3:activation-receipt:v1", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _encrypt_store_activation_code(code: str) -> str:
    if not isinstance(code, str) or not STORE_ACTIVATION_CODE_RE.fullmatch(code):
        raise ValueError("invalid_activation_code")
    return _activation_receipt_cipher().encrypt(code.encode("ascii")).decode("ascii")


def _decrypt_store_activation_code(ciphertext: str) -> str:
    if not isinstance(ciphertext, str) or not ciphertext:
        return ""
    try:
        code = _activation_receipt_cipher().decrypt(ciphertext.encode("ascii")).decode("ascii")
    except (InvalidToken, RuntimeError, UnicodeEncodeError, UnicodeDecodeError, ValueError):
        return ""
    return code if STORE_ACTIVATION_CODE_RE.fullmatch(code) else ""


def _order_active_activation_code(order: dict) -> tuple[str, str]:
    try:
        buyer_id = int(order.get("user_id", 0) or 0)
    except (TypeError, ValueError):
        return "", ""
    if buyer_id <= 0:
        return "", ""
    for field in ("activation_code_pending_ciphertext", "activation_code_ciphertext"):
        code = _decrypt_store_activation_code(order.get(field, ""))
        if code and sync_api.premium_activation_token_matches(buyer_id, code):
            return code, field
    legacy = str(order.get("activation_code") or "")
    if (STORE_ACTIVATION_CODE_RE.fullmatch(legacy)
            and sync_api.premium_activation_token_matches(buyer_id, legacy)):
        return legacy, "activation_code"
    return "", ""


def _promote_order_activation_code(order: dict, code: str, source: str) -> bool:
    if source == "activation_code_pending_ciphertext":
        order["activation_code_ciphertext"] = str(order.get(source) or "")
        order.pop(source, None)
        issued_at = order.pop("activation_code_pending_issued_at", None)
        if issued_at:
            order["activation_code_issued_at"] = issued_at
        return True
    if source == "activation_code":
        order["activation_code_ciphertext"] = _encrypt_store_activation_code(code)
        order.pop("activation_code", None)
        return True
    return False


def store_reseller_activation_receipts(viewer_id: int) -> dict:
    """List reseller Premium receipts only for the owner or the seller of each order."""
    try:
        viewer_id = int(viewer_id)
    except (TypeError, ValueError):
        return {"role": "denied", "receipts": []}
    owner = is_owner(viewer_id)
    with _STORE_LOCK:
        data = _store_read()
        profiles = data.get("reseller_profiles", {})
        profile = profiles.get(str(viewer_id)) if isinstance(profiles, dict) else None
        if not owner and not (isinstance(profile, dict)
                              and profile.get("status") in {"approved", "suspended"}):
            return {"role": "denied", "receipts": []}
        receipts = []
        storage_changed = False
        orders = data.get("orders", [])
        for order in orders if isinstance(orders, list) else []:
            if (not isinstance(order, dict) or order.get("payment_source") != "reseller_portal"
                    or not _is_retained_reseller_premium_order(order)
                    or order.get("status") not in {"delivered", "delivery_failed"}
                    or order.get("owner_payment_verified") is not True):
                continue
            try:
                due = int(order.get("owner_amount_due_cup", 0) or 0)
                verified = int(order.get("owner_payment_verified_cup", 0) or 0)
                seller_id = int(order.get("reseller_user_id", 0) or 0)
                buyer_id = int(order.get("user_id", 0) or 0)
            except (TypeError, ValueError):
                continue
            if due <= 0 or verified != due or buyer_id <= 0 or (not owner and seller_id != viewer_id):
                continue
            hidden_by = order.get("activation_receipt_hidden_by", [])
            hidden_ids = set()
            if isinstance(hidden_by, list):
                for hidden_id in hidden_by:
                    try:
                        hidden_ids.add(int(hidden_id))
                    except (TypeError, ValueError):
                        continue
            if viewer_id in hidden_ids:
                continue
            code, source = _order_active_activation_code(order)
            if code and _promote_order_activation_code(order, code, source):
                storage_changed = True
            item = order.get("item", {}) if isinstance(order.get("item"), dict) else {}
            try:
                days = max(0, int(item.get("days", 0) or 0))
            except (TypeError, ValueError):
                days = 0
            receipts.append({
                "order_id": str(order.get("id", ""))[:40],
                "buyer_id": buyer_id,
                "buyer_name": str(order.get("buyer_name") or "Usuario")[:80],
                "buyer_username": str(order.get("username") or "")[:40],
                "plan_title": str(item.get("title") or "Premium")[:80],
                "days": days,
                "status": str(order.get("status") or ""),
                "created_at": str(order.get("created_at") or "")[:40],
                "activation_code": code,
                "can_reissue": bool(owner and not code),
            })
        if storage_changed:
            _store_write(data)
        receipts.sort(key=lambda row: row["created_at"], reverse=True)
        return {"role": "owner" if owner else "reseller", "receipts": receipts[:100]}


def store_hide_reseller_activation_receipt(viewer_id: int, order_id: str) -> bool:
    """Hide one receipt from the caller's inbox without touching its order or ledger."""
    try:
        viewer_id = int(viewer_id)
    except (TypeError, ValueError):
        return False
    owner = is_owner(viewer_id)
    if viewer_id <= 0 or not re.fullmatch(r"[A-Za-z0-9_-]{6,40}", str(order_id or "")):
        return False
    with _STORE_LOCK:
        data = _store_read()
        profiles = data.get("reseller_profiles", {})
        profile = profiles.get(str(viewer_id)) if isinstance(profiles, dict) else None
        if not owner and not (isinstance(profile, dict)
                              and profile.get("status") in {"approved", "suspended"}):
            return False
        for order in data.get("orders", []):
            if (not isinstance(order, dict) or str(order.get("id")) != str(order_id)
                    or order.get("payment_source") != "reseller_portal"
                    or not _is_retained_reseller_premium_order(order)
                    or order.get("status") not in {"delivered", "delivery_failed"}
                    or order.get("owner_payment_verified") is not True):
                continue
            try:
                seller_id = int(order.get("reseller_user_id", 0) or 0)
                due = int(order.get("owner_amount_due_cup", 0) or 0)
                verified = int(order.get("owner_payment_verified_cup", 0) or 0)
            except (TypeError, ValueError):
                return False
            if due <= 0 or verified != due or (not owner and seller_id != viewer_id):
                return False
            hidden = order.get("activation_receipt_hidden_by", [])
            hidden_ids = set()
            if isinstance(hidden, list):
                for value in hidden:
                    try:
                        hidden_ids.add(int(value))
                    except (TypeError, ValueError):
                        continue
            hidden_ids.add(viewer_id)
            order["activation_receipt_hidden_by"] = sorted(hidden_ids)
            try:
                _store_write(data)
            except OSError:
                return False
            return True
    return False


def _store_issue_activation_code(order_id: str, buyer_id: int, *, force_reissue: bool = False,
                                 reissued_by: int | None = None) -> str | dict:
    """Persist an encrypted candidate before activating its hash in sync_api."""
    with _STORE_LOCK:
        data = _store_read()
        order = next((row for row in data.get("orders", [])
                      if isinstance(row, dict) and str(row.get("id")) == str(order_id)), None)
        if not isinstance(order, dict) or int(order.get("user_id", 0) or 0) != int(buyer_id):
            return {"_error": "order_not_found"}
        current_code, source = _order_active_activation_code(order)
        if current_code and force_reissue:
            return {"_error": "receipt_code_already_available"}
        if current_code and not force_reissue:
            if source in {"activation_code_pending_ciphertext", "activation_code"}:
                _promote_order_activation_code(order, current_code, source)
                try:
                    _store_write(data)
                except OSError:
                    if source == "activation_code":
                        return {"_error": "receipt_storage_unavailable"}
                    # The persisted pending ciphertext remains recoverable.
            return current_code
        try:
            code, expires_at = prepare_app_premium_activation_code(buyer_id)
            if not code:
                return {"_error": "premium_not_active"}
            ciphertext = _encrypt_store_activation_code(code)
        except Exception:
            return {"_error": "activation_receipt_encryption_unavailable"}
        now = datetime.now(timezone.utc).isoformat()
        order["activation_code_pending_ciphertext"] = ciphertext
        order["activation_code_pending_issued_at"] = now
        order["updated_at"] = now
        if force_reissue:
            reseller_id = str(order.get("reseller_user_id", ""))
            hidden = order.get("activation_receipt_hidden_by", [])
            order["activation_receipt_hidden_by"] = [
                value for value in hidden
                if str(value) not in {str(reissued_by), reseller_id}
            ] if isinstance(hidden, list) else []
        try:
            _store_write(data)
        except OSError:
            # The currently active token has not changed before this safe write.
            return {"_error": "receipt_storage_unavailable"}
        try:
            sync_api.activate_prepared_premium_activation_token(buyer_id, code, expires_at)
        except Exception:
            log.exception("No se pudo activar el código preparado del pedido %s", order_id)
            return {"_error": "activation_token_unavailable"}
        order["activation_code_ciphertext"] = ciphertext
        order.pop("activation_code_pending_ciphertext", None)
        order.pop("activation_code_pending_issued_at", None)
        order["activation_code_issued_at"] = now
        if force_reissue:
            order["activation_code_reissued_at"] = now
        try:
            _store_write(data)
        except OSError:
            # The persisted pending ciphertext is now the active token and the
            # receipt reader will recover it by verifying sync_api's stored hash.
            log.error("El código %s quedó activo y recuperable desde el recibo pendiente", order_id)
        return code


def store_reissue_reseller_activation_receipt(viewer_id: int, order_id: str) -> dict:
    """Reissue a missing Premium receipt for the owner without losing the previous token on write failure."""
    try:
        viewer_id = int(viewer_id)
    except (TypeError, ValueError):
        return {"_error": "forbidden"}
    if not is_owner(viewer_id):
        return {"_error": "forbidden"}
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,40}", str(order_id or "")):
        return {"_error": "order_not_found"}
    with _STORE_LOCK:
        data = _store_read()
        for order in data.get("orders", []):
            if (not isinstance(order, dict) or str(order.get("id")) != str(order_id)
                    or order.get("payment_source") != "reseller_portal"
                    or not _is_retained_reseller_premium_order(order)
                    or order.get("status") not in {"delivered", "delivery_failed"}
                    or order.get("owner_payment_verified") is not True):
                continue
            try:
                due = int(order.get("owner_amount_due_cup", 0) or 0)
                verified = int(order.get("owner_payment_verified_cup", 0) or 0)
                buyer_id = int(order.get("user_id", 0) or 0)
            except (TypeError, ValueError):
                return {"_error": "order_not_eligible"}
            if due <= 0 or verified != due or buyer_id <= 0:
                return {"_error": "order_not_eligible"}
            break
        else:
            return {"_error": "order_not_found"}
    result = _store_issue_activation_code(
        order_id, buyer_id, force_reissue=True, reissued_by=viewer_id,
    )
    if isinstance(result, dict):
        return result
    return {"order_id": str(order_id), "activation_code": result}


def store_update_order(order_id: str, **fields) -> dict | None:
    with _STORE_LOCK:
        data = _store_read()
        for order in data.get("orders", []):
            if isinstance(order, dict) and str(order.get("id")) == str(order_id):
                order.update(fields)
                user_id = int(order.get("user_id", 0) or 0)
                if fields.get("status") in {"cancelled", "rejected"}:
                    points_used = max(0, int(order.get("purchase_points_used", 0) or 0))
                    if points_used:
                        _record_purchase_point_movement(
                            data, user_id, points_used, "refund", f"order:{order_id}:points-refund",
                        )
                if fields.get("status") == "delivered" and not order.get("purchase_point_awarded"):
                    if _record_purchase_point_movement(
                            data, user_id, 1, "earned", f"order:{order_id}:point-earned"):
                        order["purchase_point_awarded"] = True
                if (fields.get("status") == "delivered" and not order.get("reseller_commission_credited")
                        and int(order.get("reseller_user_id", 0) or 0) > 0):
                    reseller_id = int(order.get("reseller_user_id", 0) or 0)
                    amount = max(0, int(order.get("reseller_commission_cup", 0) or 0))
                    ledger = data.setdefault("reseller_commission_ledger", {})
                    profiles = data.setdefault("reseller_profiles", {})
                    profile = profiles.get(str(reseller_id)) if isinstance(profiles, dict) else None
                    if (amount > 0 and isinstance(ledger, dict) and str(order_id) not in ledger
                            and isinstance(profile, dict)):
                        retained_at_source = order.get("commission_settlement_mode") == "retained_at_source"
                        if retained_at_source:
                            profile["total_retained_cup"] = max(
                                0, int(profile.get("total_retained_cup", 0) or 0)
                            ) + amount
                        else:
                            profile["balance_cup"] = max(0, int(profile.get("balance_cup", 0) or 0)) + amount
                        profile["total_earned_cup"] = max(0, int(profile.get("total_earned_cup", 0) or 0)) + amount
                        ledger[str(order_id)] = {
                            "order_id": str(order_id), "reseller_user_id": reseller_id,
                            "buyer_user_id": user_id, "amount_cup": amount,
                            "settlement_mode": str(order.get("commission_settlement_mode", "payable_balance")),
                            "owner_amount_due_cup": max(0, int(order.get("owner_amount_due_cup", 0) or 0)),
                            "created_at": datetime.now(timezone.utc).isoformat(),
                        }
                        order["reseller_commission_credited"] = True
                order["updated_at"] = datetime.now(timezone.utc).isoformat()
                try:
                    _store_write(data)
                except OSError:
                    return None
                return dict(order)
    return None


def store_claim_order_delivery(order_id: str, actor_id: int | None = None) -> dict | None:
    """Atomically reserve an order before sending its Telegram delivery."""
    allowed = {"processing", "receipt_received", "delivery_failed"}
    with _STORE_LOCK:
        data = _store_read()
        for order in data.get("orders", []):
            if not isinstance(order, dict) or str(order.get("id")) != str(order_id):
                continue
            if order.get("status") not in allowed:
                return None
            if (_is_retained_reseller_premium_order(order)
                    and (order.get("owner_payment_verified") is not True
                         or int(order.get("owner_payment_verified_cup", 0) or 0)
                         != int(order.get("owner_amount_due_cup", 0) or 0))):
                return None
            now = datetime.now(timezone.utc).isoformat()
            order.update({
                "status": "delivery_in_progress",
                "delivery_started_at": now,
                "approved_by": actor_id,
                "updated_at": now,
            })
            try:
                _store_write(data)
            except OSError:
                return None
            return dict(order)
    return None


def store_open_orders_for_user(user_id: int) -> list[dict]:
    with _STORE_LOCK:
        orders = _store_read().get("orders", [])
        return [dict(order) for order in orders if isinstance(order, dict)
                and int(order.get("user_id", 0) or 0) == int(user_id)
                and order.get("status") in STORE_OPEN_STATUSES]


def store_open_order_for_user(user_id: int) -> dict | None:
    orders = store_open_orders_for_user(user_id)
    return orders[0] if orders else None


def _receipt_order_id_from_text(text: str | None) -> str:
    match = re.search(
        r"(?i)(?:id\s+del\s+pedido|pedido(?:\s+registrado)?)\s*[:#]?\s*([a-f0-9]{12})\b",
        str(text or ""),
    )
    return match.group(1).lower() if match else ""


def store_resolve_receipt_order(user_id: int, caption: str | None = None) -> tuple[dict | None, str]:
    pending = [order for order in store_open_orders_for_user(user_id)
               if order.get("status") == "awaiting_receipt"]
    requested_id = _receipt_order_id_from_text(caption)
    if requested_id:
        order = next((row for row in pending if str(row.get("id", "")).lower() == requested_id), None)
        return (order, "matched") if order else (None, "not_found")
    if len(pending) == 1:
        return pending[0], "matched"
    if len(pending) > 1:
        return None, "ambiguous"
    return None, "none"


def store_redeem_with_balance(user_id: int, item_id: str, name: str,
                              username: str | None, *, item_lookup=store_get_item,
                              request_id: str | None = None) -> tuple[bool, str, dict | None, int]:
    """Charge referral balance and persist the purchase record under one process lock."""
    if (user_id <= 0 or is_owner(user_id)
            or (request_id and not re.fullmatch(r"[a-f0-9]{32}", request_id))):
        return False, "invalid", None, get_user_balance(user_id)
    with _STORE_LOCK:
        store_data = _store_read()
        existing_orders = store_data.get("orders", [])
        if not isinstance(existing_orders, list):
            existing_orders = []
        if request_id:
            existing = next((row for row in existing_orders if isinstance(row, dict)
                             and int(row.get("user_id", 0) or 0) == int(user_id)
                             and row.get("idempotency_key") == request_id), None)
            if existing:
                return True, "duplicate", dict(existing), get_user_balance(user_id)
        if any(isinstance(row, dict) and int(row.get("user_id", 0) or 0) == int(user_id)
               and row.get("status") in STORE_OPEN_STATUSES for row in existing_orders):
            return False, "pending", None, get_user_balance(user_id)
        item = item_lookup(item_id)
        if not item:
            return False, "missing", None, get_user_balance(user_id)
        try:
            price = int(item.get("referral_price", 0) or 0)
            if price <= 0:
                return False, "unavailable", None, get_user_balance(user_id)
            users_data = _load_json(USERS_DATA_FILE)
            users = users_data.get("users", {})
            if not isinstance(users, dict):
                users = {}
            entry = users.get(str(user_id), {})
            if not isinstance(entry, dict):
                entry = {}
            balance = max(0, int(entry.get("balance", REFERRAL_START_BALANCE)))
            if balance < price:
                return False, "insufficient", None, balance
            entry["balance"] = balance - price
            users[str(user_id)] = entry
            users_data["users"] = users
            order = {
                "id": uuid.uuid4().hex[:12], "user_id": int(user_id),
                "buyer_name": str(name or "Usuario")[:80],
                "username": str(username or "").lstrip("@")[:64],
                "buyer_phone": get_user_todus_number(user_id),
                "item_id": str(item_id), "item": item, "method": "saldo de referidos",
                "amount_cup": 0, "amount_referral": price, "balance_after": balance - price,
                "status": "processing", "created_at": datetime.now(timezone.utc).isoformat(),
            }
            if request_id:
                order["idempotency_key"] = request_id
            original_store_data = copy.deepcopy(store_data)
            orders = store_data.get("orders", [])
            if not isinstance(orders, list):
                orders = []
            orders.insert(0, order)
            store_data["orders"] = orders[:500]
            _append_balance_movement(users_data, user_id, -price, f"canje tienda {item_id}", f"order:{order['id']}")
            if not _save_json_checked(STORE_DATA_FILE, store_data):
                return False, "storage_error", None, balance
            if not _save_json_checked(USERS_DATA_FILE, users_data):
                if not _save_json_checked(STORE_DATA_FILE, original_store_data):
                    log.critical("No se pudo revertir el registro incompleto de tienda %s", order["id"])
                return False, "storage_error", None, balance
            return True, "ok", order, balance - price
        except (TypeError, ValueError, OSError) as exc:
            log.error("No se pudo canjear en la tienda user=%s (%s)", user_id, type(exc).__name__)
            return False, "storage_error", None, get_user_balance(user_id)


def store_redeem_catalog_with_balance(user_id: int, item_id: str, name: str,
                                      username: str | None, request_id: str | None = None
                                      ) -> tuple[bool, str, dict | None, int]:
    """App-only redemption adapter that rejects Premium plan IDs."""
    if not store_get_app_product(item_id):
        return False, "missing", None, get_user_balance(user_id)
    name, username = store_registered_buyer_identity(user_id, name, username)
    return store_redeem_with_balance(
        user_id, item_id, name, username, item_lookup=store_get_app_product,
        request_id=request_id,
    )


def referral_link(user_id: int, bot_username: str | None = None) -> str:
    """Construye el deep-link /start que identifica al invitador."""
    username = (bot_username or os.getenv("BOT_USERNAME", "")).strip().lstrip("@")
    if not username:
        username = "jk_down_bot"
    return f"https://t.me/{username}?start=ref_{int(user_id)}"


def reseller_link(user_id: int, bot_username: str | None = None) -> str:
    username = (bot_username or os.getenv("BOT_USERNAME", "")).strip().lstrip("@") or "jk_down_bot"
    return f"https://t.me/{username}?start=rv_{int(user_id)}"


async def promo_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    code = str((getattr(context, "args", []) or [""])[0]).strip().upper()
    amount = int(PROMO_CODES.get(code, 0))
    if not amount:
        await message.reply_text("Código inválido. Usa /promo CODIGO.")
        return
    data = _load_json(USERS_DATA_FILE)
    users = data.setdefault("users", {})
    entry = users.setdefault(str(user.id), {"user_id": user.id, "balance": REFERRAL_START_BALANCE})
    used = entry.setdefault("promo_codes", [])
    if code in used:
        await message.reply_text("Ese código ya fue utilizado en tu cuenta.")
        return
    entry["balance"] = max(0, int(entry.get("balance", REFERRAL_START_BALANCE))) + amount
    used.append(code)
    _append_balance_movement(data, user.id, amount, f"código promocional {code}", f"promo:{user.id}:{code}")
    _save_json(USERS_DATA_FILE, data)
    await message.reply_text(f"Código aplicado. Recibiste {amount}$ de saldo.", reply_markup=main_keyboard(user.id))


def apply_referral(user_id: int, referrer_id: int) -> bool:
    """Acredita una invitación y un crédito de paquete una sola vez."""
    if user_id <= 0 or referrer_id <= 0 or user_id == referrer_id or is_owner(user_id):
        return False
    try:
        with _USERS_DATA_LOCK:
            data = _load_json(USERS_DATA_FILE)
            users = data.get("users", {})
            if not isinstance(users, dict) or str(user_id) not in users:
                return False
            invited = users[str(user_id)]
            if not isinstance(invited, dict):
                return False
            _ensure_data_quota_fields(invited)
            if invited.get("referred_by") or invited.get("referral_rewarded"):
                return False
            inviter = users.get(str(referrer_id))
            if not isinstance(inviter, dict):
                if not is_owner(referrer_id):
                    return False
                inviter = {"user_id": referrer_id, "balance": 0}
                users[str(referrer_id)] = inviter
            inviter_default = 0 if is_owner(referrer_id) else REFERRAL_START_BALANCE
            inviter["balance"] = max(0, int(inviter.get("balance", inviter_default))) + REFERRAL_REWARD
            _append_balance_movement(data, referrer_id, REFERRAL_REWARD, "referido válido", f"referral:{user_id}")
            credit_entry, _, _ = _ensure_data_referral_credit_state(users, referrer_id)
            credit_entry["data_referral_credits_earned"] = int(credit_entry.get("data_referral_credits_earned", 0)) + 1
            users[str(referrer_id)] = credit_entry
            valid_count = sum(1 for account in users.values() if isinstance(account, dict)
                              and _referred_by_user_id(account) == int(referrer_id)) + 1
            milestones = inviter.setdefault("referral_milestones", [])
            if not isinstance(milestones, list):
                milestones = []
                inviter["referral_milestones"] = milestones
            bonus = {5: 25, 10: 50}.get(valid_count, 0)
            if bonus and valid_count not in milestones:
                inviter["balance"] += bonus
                milestones.append(valid_count)
                _append_balance_movement(data, referrer_id, bonus, f"bono {valid_count} referidos", f"milestone:{referrer_id}:{valid_count}")
            invited["referred_by"] = referrer_id
            invited["referral_rewarded"] = True
            invited["referral_reward"] = REFERRAL_START_BALANCE
            invited.pop("pending_referrer_id", None)
            data["users"] = users
            return _save_json_checked(USERS_DATA_FILE, data)
    except (TypeError, ValueError, OSError) as exc:
        log.warning("No se pudo acreditar referido (%s).", type(exc).__name__)
        return False


def remember_pending_referral(user_id: int, referrer_id: int) -> bool:
    """Guarda la invitación hasta que el usuario complete el control de acceso."""
    if user_id <= 0 or referrer_id <= 0 or user_id == referrer_id or is_owner(user_id):
        return False
    try:
        data = _load_json(USERS_DATA_FILE)
        users = data.get("users", {})
        if not isinstance(users, dict):
            users = {}
        inviter = users.get(str(referrer_id))
        if not isinstance(inviter, dict):
            if not is_owner(referrer_id):
                return False
            users[str(referrer_id)] = {"user_id": referrer_id, "balance": 0}
        invited = users.get(str(user_id))
        if not isinstance(invited, dict):
            invited = {
                "user_id": user_id,
                "balance": REFERRAL_START_BALANCE,
                "welcome_reward": REFERRAL_START_BALANCE,
            }
            users[str(user_id)] = invited
        _ensure_data_quota_fields(invited)
        if invited.get("referred_by") or invited.get("referral_rewarded"):
            return False
        existing = invited.get("pending_referrer_id")
        if existing:
            return int(existing) == referrer_id
        invited["pending_referrer_id"] = referrer_id
        data["users"] = users
        _save_json(USERS_DATA_FILE, data)
        return True
    except (TypeError, ValueError, OSError) as exc:
        log.warning("No se pudo guardar el referido pendiente (%s).", type(exc).__name__)
        return False


def apply_pending_referral(user_id: int) -> int | None:
    """Acredita la invitación pendiente tras completar la verificación de acceso."""
    users = _load_json(USERS_DATA_FILE).get("users", {})
    invited = users.get(str(user_id), {}) if isinstance(users, dict) else {}
    try:
        referrer_id = int(invited.get("pending_referrer_id", 0))
    except (TypeError, ValueError, AttributeError):
        return None
    if referrer_id > 0 and apply_referral(user_id, referrer_id):
        return referrer_id
    return None


def broadcast_channels(*, include_inactive: bool = False) -> list[dict]:
    """Devuelve canales registrados; por defecto solo los habilitados para publicar."""
    with _BROADCAST_CHANNELS_LOCK:
        state = _load_json(BROADCAST_CHANNELS_FILE)
        raw_channels = state.get("channels", {}) if isinstance(state, dict) else {}
        if not isinstance(raw_channels, dict):
            return []
        result = []
        for raw_id, raw in raw_channels.items():
            if not isinstance(raw, dict):
                continue
            try:
                chat_id = int(raw.get("chat_id", raw_id))
            except (TypeError, ValueError):
                continue
            if chat_id >= 0 or (not include_inactive and not raw.get("active")):
                continue
            result.append({
                "chat_id": chat_id,
                "title": str(raw.get("title", "Canal"))[:200],
                "username": str(raw.get("username", ""))[:64].lstrip("@"),
                "active": bool(raw.get("active")),
                "registered_at": str(raw.get("registered_at", "")),
                "updated_at": str(raw.get("updated_at", "")),
            })
        return sorted(result, key=lambda item: (item["title"].casefold(), item["chat_id"]))


def broadcast_channel_ids() -> list[int]:
    return [item["chat_id"] for item in broadcast_channels()]


def _save_broadcast_channel(chat_id: int, title: str, username: str | None, *, active: bool) -> bool:
    try:
        chat_id = int(chat_id)
    except (TypeError, ValueError):
        return False
    if chat_id >= 0:
        return False
    with _BROADCAST_CHANNELS_LOCK:
        state = _load_json(BROADCAST_CHANNELS_FILE)
        if not isinstance(state, dict):
            state = {}
        channels = state.get("channels", {})
        if not isinstance(channels, dict):
            channels = {}
        key = str(chat_id)
        previous = channels.get(key, {})
        if not isinstance(previous, dict):
            previous = {}
        now = datetime.now(timezone.utc).isoformat()
        channels[key] = {
            "chat_id": chat_id,
            "title": str(title or "Canal")[:200],
            "username": str(username or "")[:64].lstrip("@"),
            "active": bool(active),
            "registered_at": str(previous.get("registered_at") or now),
            "updated_at": now,
        }
        state.update({"version": 1, "channels": channels})
        return _save_json_checked(BROADCAST_CHANNELS_FILE, state)


def deactivate_broadcast_channel(chat_id: int) -> bool:
    try:
        key = str(int(chat_id))
    except (TypeError, ValueError):
        return False
    with _BROADCAST_CHANNELS_LOCK:
        state = _load_json(BROADCAST_CHANNELS_FILE)
        channels = state.get("channels", {}) if isinstance(state, dict) else {}
        if not isinstance(channels, dict) or not isinstance(channels.get(key), dict):
            return False
        channels[key]["active"] = False
        channels[key]["updated_at"] = datetime.now(timezone.utc).isoformat()
        return _save_json_checked(BROADCAST_CHANNELS_FILE, state)


def registered_user_ids() -> list[int]:
    """Devuelve IDs conocidos para estadísticas y difusión."""
    ids: set[int] = set()
    users = _load_json(USERS_DATA_FILE).get("users", {})
    if isinstance(users, dict):
        for uid in users:
            if str(uid).lstrip("-").isdigit():
                try:
                    ids.add(int(uid))
                except (TypeError, ValueError):
                    pass
    for path in (PLAN_DATA_FILE, USAGE_DATA_FILE, HISTORY_DATA_FILE):
        data = _load_json(path)
        for uid in data:
            if str(uid).lstrip("-").isdigit():
                try:
                    ids.add(int(uid))
                except (TypeError, ValueError):
                    pass
    return sorted(uid for uid in ids if not is_owner(uid) and uid > 0)


def get_user_plan_entry(user_id: int) -> dict:
    if is_owner(user_id):
        return {"plan": "owner", "assigned_at": datetime.now(timezone.utc).isoformat()}
    try:
        data = _load_json(PLAN_DATA_FILE)
        entry = data.get(str(user_id), {"plan": "free"})
        if entry.get("plan") != "free" and "expires_at" in entry:
            try:
                expires = datetime.fromisoformat(entry["expires_at"])
                if datetime.now(timezone.utc) > expires:
                    entry = {"plan": "free", "assigned_at": datetime.now(timezone.utc).isoformat()}
                    data[str(user_id)] = entry
                    _save_json(PLAN_DATA_FILE, data)
            except (ValueError, TypeError):
                pass
        return entry
    except Exception as e:
        log.error(f"Error leyendo plan del usuario {user_id}: {e}")
        return {"plan": "free"}


def get_user_plan(user_id: int) -> str:
    return get_user_plan_entry(user_id).get("plan", "free")


def issue_app_premium_activation_code(user_id: int) -> str | None:
    """Issue an APK claim code for active Premium users and permanent owners."""
    expires_at = _app_premium_activation_expiry(user_id)
    if expires_at is None:
        return None
    return sync_api.issue_premium_activation_token(user_id, expires_at)


def _app_premium_activation_expiry(user_id: int) -> str | None:
    entry = get_user_plan_entry(user_id)
    plan = str(entry.get("plan", "free"))
    if plan == "premium":
        return str(entry.get("expires_at", ""))
    elif plan == "owner" and is_owner(user_id):
        # Creator access is perpetual; the claim endpoint must see the same
        # empty expiry as the owner profile returned to the APK.
        return ""
    return None


def prepare_app_premium_activation_code(user_id: int) -> tuple[str | None, str | None]:
    """Prepare a code for encrypted receipt storage before activating it."""
    expires_at = _app_premium_activation_expiry(user_id)
    if expires_at is None:
        return None, None
    return sync_api.prepare_premium_activation_token(user_id, expires_at), expires_at


def get_user_queue_limit(user_id: int) -> int:
    """Devuelve el límite de tareas de la cola privada del usuario."""
    if is_owner(user_id):
        return PLAN_QUEUE_LIMITS["owner"]
    return PLAN_QUEUE_LIMITS.get(get_user_plan(user_id), PLAN_QUEUE_LIMITS["free"])


def get_plan_expiry_info(user_id: int) -> tuple[str | None, int | None]:
    if is_owner(user_id):
        return None, None
    entry = get_user_plan_entry(user_id)
    expires = entry.get("expires_at")
    if not expires:
        return None, None
    try:
        dt = datetime.fromisoformat(expires)
        now = datetime.now(timezone.utc)
        rem_days = max(0, (dt - now).days + (1 if (dt - now).seconds > 0 else 0))
        return dt.strftime("%d/%m/%Y"), rem_days
    except (ValueError, TypeError):
        return None, None


def set_user_plan(user_id: int, plan_key: str, days: int | None = None, custom_name: str | None = None) -> dict:
    now = datetime.now(timezone.utc)
    entry = {
        "plan": plan_key,
        "assigned_at": now.isoformat(),
    }
    if days is not None and days > 0 and plan_key != "free":
        expires = now + timedelta(days=days)
        entry["expires_at"] = expires.isoformat()
        entry["duration_days"] = days
    if custom_name:
        entry["custom_name"] = custom_name[:80]
    try:
        data = _load_json(PLAN_DATA_FILE)
        data[str(user_id)] = entry
        _save_json(PLAN_DATA_FILE, data)
        log.info(f"✅ Plan '{plan_key}' asignado al usuario {user_id} por {days or 'siempre'} días")
    except Exception as e:
        log.error(f"Error al asignar plan al usuario {user_id}: {e}")
    return entry


def remove_user_premium(user_id: int, actor_id: int) -> bool:
    """Remove a user's Premium plan and revoke its APK activation token."""
    try:
        user_id, actor_id = int(user_id), int(actor_id)
    except (TypeError, ValueError):
        return False
    if user_id <= 0 or not is_owner(actor_id) or is_owner(user_id):
        return False
    data = _load_json(PLAN_DATA_FILE)
    current = data.get(str(user_id)) if isinstance(data, dict) else None
    if not isinstance(current, dict) or current.get("plan") != "premium":
        return False
    old_entry = copy.deepcopy(current)
    data[str(user_id)] = {
        "plan": "free",
        "assigned_at": datetime.now(timezone.utc).isoformat(),
    }
    if not _save_json_checked(PLAN_DATA_FILE, data):
        return False
    try:
        sync_api.revoke_premium_activation(user_id)
    except Exception:
        log.exception("No se pudo revocar el token Premium del usuario %s", user_id)
        rollback = _load_json(PLAN_DATA_FILE)
        if isinstance(rollback, dict):
            rollback[str(user_id)] = old_entry
            _save_json_checked(PLAN_DATA_FILE, rollback)
        return False
    record_admin_audit(
        actor_id, user_id, "free", None,
        payment_method="Premium retirado por el propietario",
        custom_name=str(old_entry.get("custom_name") or "")[:80] or None,
    )
    return True


def record_admin_audit(
    actor_id: int,
    target_id: int,
    plan_key: str,
    days: int | None,
    *,
    price_cup: int | None = None,
    payment_method: str | None = None,
    custom_name: str | None = None,
) -> None:
    """Añade una entrada al reporte sin borrar las asignaciones anteriores."""
    try:
        data = _load_json(ADMIN_AUDIT_FILE)
        events = data.get("events", [])
        if not isinstance(events, list):
            events = []
        events.insert(0, {
            "at": datetime.now(timezone.utc).isoformat(),
            "actor_id": int(actor_id),
            "target_id": int(target_id),
            "action": "plan_assigned",
            "plan": plan_key,
            "days": days if days and days > 0 else None,
        })
        if price_cup is not None:
            events[0]["price_cup"] = int(price_cup)
        if payment_method:
            events[0]["payment_method"] = payment_method
        if custom_name:
            events[0]["custom_name"] = custom_name[:80]
        data["events"] = events[:500]
        _save_json(ADMIN_AUDIT_FILE, data)
    except Exception as exc:
        log.error("No se pudo guardar el reporte administrativo: %s", type(exc).__name__)


def admin_report_text() -> str:
    events = _load_json(ADMIN_AUDIT_FILE).get("events", [])
    lines = ["últimas acciones del admin", ""]
    for event in events[:12]:
        plan = get_plan_info(event.get("plan", "free"))
        duration = event.get("days") or "∞"
        when = str(event.get("at", ""))[:16].replace("T", " ")
        lines.append(f"{plan['badge']} {plan['display']} · {duration} días")
        purchase = ""
        if event.get("price_cup") is not None:
            purchase = f" · {event.get('price_cup')} CUP · {event.get('payment_method', 'pago')}"
        custom_name = str(event.get("custom_name") or "").strip()
        if custom_name:
            lines.append(f"nombre: {custom_name}")
        lines.append(f"usuario: {event.get('target_id', '?')} · {when}{purchase}")
        lines.append("")
    if not events:
        lines.append("no hay acciones guardadas.")
    return card("🧾 reporte acumulativo", lines) + f"\n\n{BOT_FOOTER}"


def admin_sales_text(actor_id: int) -> str:
    events = _load_json(ADMIN_AUDIT_FILE).get("events", [])
    if not isinstance(events, list):
        events = []
    visible = events if is_owner(actor_id) else [
        event for event in events if isinstance(event, dict) and int(event.get("actor_id", 0) or 0) == actor_id
    ]
    lines = [
        "Ventas y activaciones registradas",
        "por este administrador." if not is_owner(actor_id) else "de todos los administradores.",
        "",
    ]
    for event in visible[:20]:
        if not isinstance(event, dict):
            continue
        plan = get_plan_info(event.get("plan", "free"))
        duration = event.get("days") or "∞"
        when = str(event.get("at", ""))[:16].replace("T", " ")
        price = event.get("price_cup")
        payment = event.get("payment_method", "")
        sale = f" · {price} CUP · {payment}" if price is not None else ""
        actor = f" · admin {event.get('actor_id', '?')}" if is_owner(actor_id) else ""
        lines.append(f"{plan['badge']} {plan['display']} · {duration} días{sale}")
        lines.append(f"Usuario: {event.get('target_id', '?')} · {when}{actor}")
        lines.append("")
    if not visible:
        lines.append("No hay ventas o activaciones registradas.")
    return card("💰 ventas del admin", lines) + f"\n\n{BOT_FOOTER}"


def broadcast_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[btn("Cancelar", callback_data="admin:broadcast:cancel")]])


def broadcast_media_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("Sin foto, vídeo ni archivo", callback_data="admin:broadcast:skip_media")],
        [btn("Cancelar", callback_data="admin:broadcast:cancel")],
    ])


def broadcast_button_choice_keyboard(button_count: int = 0) -> InlineKeyboardMarkup:
    if button_count >= 3:
        return InlineKeyboardMarkup([
            [btn("Continuar a vista previa", callback_data="admin:broadcast:finish_buttons")],
            [btn("Cancelar", callback_data="admin:broadcast:cancel")],
        ])
    add_label = f"Añadir botón {button_count + 1}/3"
    rows = [[btn(add_label, callback_data="admin:broadcast:add_button")]]
    if button_count:
        rows.append([btn("Terminar botones", callback_data="admin:broadcast:finish_buttons")])
    else:
        rows.append([btn("Sin botones", callback_data="admin:broadcast:no_button")])
    rows.append([btn("Cancelar", callback_data="admin:broadcast:cancel")])
    return InlineKeyboardMarkup([
        *rows,
    ])


def broadcast_confirmation_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("Enviar difusión", callback_data="admin:broadcast:send")],
        [btn("Cancelar", callback_data="admin:broadcast:cancel")],
    ])


def broadcast_destination_keyboard() -> InlineKeyboardMarkup:
    count = len(broadcast_channels())
    label = f"📣 Enviar a todos los canales ({count})" if count else "⚠️ No hay canales activos"
    return InlineKeyboardMarkup([
        [btn(label, callback_data="admin:broadcast:channel")],
        [btn("Cancelar", callback_data="admin:broadcast:cancel")],
    ])


def apk_announcement_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[btn("Cancelar", callback_data="admin:apk_announcement:cancel")]])


def apk_survey_choice_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("Sí, añadir encuesta", callback_data="admin:apk_survey:yes")],
        [btn("No, publicar sin encuesta", callback_data="admin:apk_survey:no")],
        [btn("Cancelar", callback_data="admin:apk_announcement:cancel")],
    ])


def apk_announcement_confirmation_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("Publicar anuncio APK", callback_data="admin:apk_announcement:send")],
        [btn("Cancelar", callback_data="admin:apk_announcement:cancel")],
    ])


def apk_admin_delete_keyboard(announcements: list[dict]) -> InlineKeyboardMarkup:
    rows = []
    for item in announcements[-10:]:
        title = str(item.get("title", "Aviso"))[:30]
        rows.append([btn(f"🗑️ {title}", callback_data=f"admin:apk_delete:{item.get('id', '')}")])
    rows.append([btn("⬅️ Volver a Comunicación", callback_data="admin:menu:comms")])
    return InlineKeyboardMarkup(rows)


def apk_announcement_preview(state: dict) -> str:
    lines = [f"{state.get('icon', '📢')} {state.get('title', '')}", "", str(state.get("body", ""))]
    if state.get("action_url"):
        lines.extend(["", f"🔗 {state.get('action_label') or 'Abrir enlace'}: {state['action_url']}"])
    options = state.get("survey_options") or []
    if options:
        lines.extend(["", f"🗳️ {state.get('survey_question', '')}"])
        lines.extend(f"{index + 1}. {option}" for index, option in enumerate(options))
    return "📱 Vista previa del anuncio APK\n\n" + "\n".join(lines)




def broadcast_preview_text(state: dict) -> str:
    body = str(state.get("body", ""))
    preview_body = body if len(body) <= 1800 else body[:1800] + "…\n[Vista previa recortada]"
    media_type = state.get("media_type")
    attachment = {
        "photo": "Foto",
        "video": f"Vídeo: {state.get('media_name') or 'video'}",
        "document": f"Archivo: {state.get('media_name') or 'documento'}",
    }.get(media_type, "Ninguno")
    buttons = state.get("buttons")
    if not isinstance(buttons, list):
        legacy_label = str(state.get("button_label", "")).strip()
        legacy_url = str(state.get("button_url", "")).strip()
        buttons = [{"label": legacy_label, "url": legacy_url}] if legacy_label and legacy_url else []
    button_lines = [f"{index}. {item.get('label', '')} → {item.get('url', '')}"
                    for index, item in enumerate(buttons[:3], 1)]
    button = "\n".join(button_lines) if button_lines else "Ninguno"
    return "\n".join([
        "🔎 Vista previa",
        "",
        preview_body,
        "",
        f"Adjunto: {attachment}",
        f"Botones ({len(buttons[:3])}/3):\n{button}",
        f"Destino: todos los canales activos ({len(broadcast_channels())})",
        "",
        "Pulsa Enviar difusión para confirmar.",
    ])


def valid_broadcast_button_url(value: str) -> bool:
    if not value or len(value) > 2048 or any(ch.isspace() for ch in value):
        return False
    try:
        parsed = urlsplit(value)
        valid_host = bool(parsed.hostname)
        _ = parsed.port  # Fuerza la validación de un puerto mal formado.
        return parsed.scheme.lower() in {"http", "https"} and valid_host and not parsed.username and not parsed.password
    except Exception:
        return False


async def _send_broadcast_to_chat(bot_obj, chat_id, message_text, keyboard, media_type, media_file_id, caption_fits):
    if media_file_id and media_type == "photo" and caption_fits:
        await bot_obj.send_photo(
            chat_id=chat_id,
            photo=media_file_id,
            caption=message_text,
            parse_mode=None,
            reply_markup=keyboard,
        )
    elif media_file_id and media_type == "document" and caption_fits:
        await bot_obj.send_document(
            chat_id=chat_id,
            document=media_file_id,
            caption=message_text,
            parse_mode=None,
            reply_markup=keyboard,
        )
    elif media_file_id and media_type == "video" and caption_fits:
        await bot_obj.send_video(
            chat_id=chat_id,
            video=media_file_id,
            caption=message_text,
            parse_mode=None,
            reply_markup=keyboard,
        )
    else:
        await bot_obj.send_message(
            chat_id=chat_id,
            text=message_text,
            parse_mode=None,
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
        if media_file_id and media_type == "photo":
            await bot_obj.send_photo(chat_id=chat_id, photo=media_file_id)
        elif media_file_id and media_type == "document":
            await bot_obj.send_document(chat_id=chat_id, document=media_file_id)
        elif media_file_id and media_type == "video":
            await bot_obj.send_video(chat_id=chat_id, video=media_file_id)


async def _get_publishable_channel(bot_obj, chat_id: int):
    """Devuelve un chat solo si es canal y el bot puede publicar; no envía a grupos."""
    chat = await bot_obj.get_chat(chat_id)
    if str(getattr(chat, "type", "")).casefold() != "channel":
        return None
    me = await bot_obj.get_me()
    member = await bot_obj.get_chat_member(chat.id, me.id)
    status = str(getattr(member, "status", "")).casefold()
    is_creator = status.endswith("creator")
    is_admin_member = status.endswith("administrator")
    if not (is_creator or (is_admin_member and bool(getattr(member, "can_post_messages", False)))):
        return None
    return chat


def _chat_member_is_publishable(member) -> bool:
    status = str(getattr(member, "status", "")).casefold()
    if status.endswith("creator"):
        return True
    return status.endswith("administrator") and bool(getattr(member, "can_post_messages", False))


async def on_my_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Registra altas/cambios futuros de membresía del bot en canales publicables."""
    event = update.my_chat_member
    if not event or str(getattr(event.chat, "type", "")).casefold() != "channel":
        return
    try:
        bot_id = int(getattr(context.bot, "id", 0) or 0)
        member_user_id = int(getattr(getattr(event.new_chat_member, "user", None), "id", 0) or 0)
        if bot_id and member_user_id and bot_id != member_user_id:
            return
        active = _chat_member_is_publishable(event.new_chat_member)
        chat = event.chat
        _save_broadcast_channel(chat.id, getattr(chat, "title", "Canal"),
                                getattr(chat, "username", None), active=active)
        if active:
            log.info("Canal habilitado para difusión (id=%s)", chat.id)
        else:
            log.info("Canal deshabilitado para difusión (id=%s): sin permiso de publicación", chat.id)
    except Exception as exc:
        log.warning("No se pudo actualizar el registro de canales (%s)", type(exc).__name__)


async def add_broadcast_channel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if not message or not user or not is_owner(user.id) or not update.effective_chat or update.effective_chat.type != "private":
        if message:
            await message.reply_text("Solo el propietario puede gestionar canales desde un chat privado.")
        return
    if not context.args:
        await message.reply_text("Uso: /canal_agregar @usuario o ID del canal. Añade primero el bot como administrador con permiso para publicar.")
        return
    target = context.args[0].strip()
    try:
        chat = await context.bot.get_chat(target)
        if str(getattr(chat, "type", "")).casefold() != "channel":
            await message.reply_text("Ese destino no es un canal de Telegram.")
            return
        verified = await _get_publishable_channel(context.bot, chat.id)
        if verified is None:
            deactivate_broadcast_channel(chat.id)
            await message.reply_text("No pude confirmar permiso para publicar. Haz administrador al bot con permiso de publicación e inténtalo otra vez.")
            return
        if not _save_broadcast_channel(chat.id, getattr(chat, "title", "Canal"),
                                       getattr(chat, "username", None), active=True):
            await message.reply_text("No se pudo guardar el canal. Revisa el almacenamiento persistente.")
            return
        label = "@" + chat.username if getattr(chat, "username", None) else str(chat.title or "Canal")
        await message.reply_text(f"Canal agregado y verificado: {label}. Difusión activa en {len(broadcast_channels())} canal(es).")
    except Exception as exc:
        log.warning("No se pudo agregar canal de difusión (%s)", type(exc).__name__)
        await message.reply_text("No pude verificar ese canal. Comprueba el ID/@usuario y que el bot sea administrador.")


async def remove_broadcast_channel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message or not user or not is_owner(user.id) or not update.effective_chat or update.effective_chat.type != "private":
        if message:
            await message.reply_text("Solo el propietario puede gestionar canales desde un chat privado.")
        return
    if not context.args:
        await message.reply_text("Uso: /canal_quitar @usuario o ID del canal.")
        return
    target = context.args[0].strip()
    normalized = target.lstrip("@").casefold()
    match = next((row for row in broadcast_channels(include_inactive=True)
                  if str(row["chat_id"]) == target or row["username"].casefold() == normalized), None)
    if not match:
        await message.reply_text("Ese canal no aparece en el registro.")
        return
    deactivate_broadcast_channel(match["chat_id"])
    await message.reply_text("Canal desactivado. No recibirá nuevas difusiones.")


async def list_broadcast_channels_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message or not user or not is_owner(user.id) or not update.effective_chat or update.effective_chat.type != "private":
        if message:
            await message.reply_text("Solo el propietario puede consultar el registro de canales.")
        return
    rows = broadcast_channels(include_inactive=True)
    if not rows:
        await message.reply_text("No hay canales registrados. Añade el bot a un canal y usa /canal_agregar @usuario o ID.")
        return
    active_count = sum(1 for row in rows if row["active"])
    lines = [f"Canales activos: {active_count}/{len(rows)}"]
    for row in rows[:40]:
        label = ("@" + row["username"]) if row["username"] else row["title"]
        state = "activo" if row["active"] else "inactivo"
        lines.append(f"• {label[:50]} · {state} · {row['chat_id']}")
    if len(rows) > 40:
        lines.append(f"… y {len(rows) - 40} más")
    await message.reply_text("\n".join(lines))


async def migrate_legacy_broadcast_channel(bot_obj) -> bool:
    """Migra el destino fijo anterior solo tras verificar que sea publicable."""
    candidate = os.getenv("GLOBAL_BROADCAST_CHANNEL", "").strip() or "@Dark_Zone_666"
    if not candidate:
        return False
    try:
        chat = await bot_obj.get_chat(candidate)
        if str(getattr(chat, "type", "")).casefold() != "channel":
            return False
        if any(row["chat_id"] == int(chat.id) for row in broadcast_channels(include_inactive=True)):
            return False
        if await _get_publishable_channel(bot_obj, chat.id) is None:
            log.warning("El canal legado no se migró: el bot no puede publicar allí.")
            return False
        return _save_broadcast_channel(chat.id, getattr(chat, "title", "Canal"),
                                       getattr(chat, "username", None), active=True)
    except Exception as exc:
        log.warning("No se pudo verificar el canal legado para migrarlo (%s)", type(exc).__name__)
        return False


async def broadcast_admin_message(
    bot_obj,
    body: str,
    *,
    media_type: str | None = None,
    media_file_id: str | None = None,
    button_label: str | None = None,
    button_url: str | None = None,
    buttons: list[dict] | None = None,
) -> tuple[int, int, int, list[dict]]:
    """Publica únicamente en canales registrados que aún permiten publicar."""
    destinations = broadcast_channels()
    sent = failed = 0
    results: list[dict] = []
    keyboard = None
    normalized_buttons = []
    if isinstance(buttons, list):
        for item in buttons[:3]:
            if isinstance(item, dict):
                label = str(item.get("label", "")).strip()
                url = str(item.get("url", "")).strip()
                if label and url and valid_broadcast_button_url(url):
                    normalized_buttons.append({"label": label[:64], "url": url})
    elif button_label and button_url and valid_broadcast_button_url(button_url):
        normalized_buttons = [{"label": button_label[:64], "url": button_url}]
    if normalized_buttons:
        keyboard = InlineKeyboardMarkup([[btn(item["label"], url=item["url"])] for item in normalized_buttons])
    message_text = body
    caption_fits = len(message_text.encode("utf-16-le")) // 2 <= 900
    for destination in destinations:
        chat_id = destination["chat_id"]
        label = ("@" + destination["username"]) if destination["username"] else destination["title"]
        try:
            chat = await _get_publishable_channel(bot_obj, chat_id)
        except (Forbidden, BadRequest) as exc:
            deactivate_broadcast_channel(chat_id)
            failed += 1
            results.append({"channel": label, "status": "desactivado: ya no es publicable"})
            log.warning("Canal de difusión desactivado tras error permanente (%s)", type(exc).__name__)
            continue
        except Exception as exc:
            failed += 1
            results.append({"channel": label, "status": "no verificado; se conserva activo"})
            log.warning("No se pudo verificar un canal de difusión (%s)", type(exc).__name__)
            continue
        if chat is None:
            deactivate_broadcast_channel(chat_id)
            failed += 1
            results.append({"channel": label, "status": "desactivado: sin permiso"})
            continue
        _save_broadcast_channel(chat.id, getattr(chat, "title", destination["title"]),
                                getattr(chat, "username", None), active=True)
        try:
            try:
                await _send_broadcast_to_chat(
                    bot_obj, chat.id, message_text, keyboard, media_type, media_file_id, caption_fits
                )
            except RetryAfter as exc:
                await asyncio.sleep(min(float(exc.retry_after), 30.0))
                await _send_broadcast_to_chat(
                    bot_obj, chat.id, message_text, keyboard, media_type, media_file_id, caption_fits
                )
            sent += 1
            results.append({"channel": label, "status": "publicado"})
        except (Forbidden, BadRequest) as exc:
            deactivate_broadcast_channel(chat.id)
            failed += 1
            results.append({"channel": label, "status": "desactivado: error de Telegram"})
            log.warning("Canal desactivado tras rechazo de publicación (%s)", type(exc).__name__)
        except Exception as exc:
            failed += 1
            results.append({"channel": label, "status": "falló; permanece activo"})
            log.warning("Falló la difusión a un canal (%s)", type(exc).__name__)
        await asyncio.sleep(0.10 if media_file_id else 0.05)
    return len(destinations), sent, failed, results


def get_plan_info(plan_key: str) -> dict:
    return PLANS.get(plan_key, PLANS["free"])


def _active_plan_summary_lines(user_id: int) -> list[str]:
    """Resumen compacto del plan y su consumo, sin alterar los límites del backend."""
    plan_key = get_user_plan(user_id)
    plan = get_plan_info("premium" if plan_key == "premium" else "free")
    label = f"{plan['badge']} {plan['display']}"
    if is_owner(user_id):
        used = get_daily_usage(user_id)
        return [
            "Plan activo: 🜲",
            "Plan Creador · ∞ GB",
            "Uso en 24 h: sin límite",
            f"Transferido: {used / GIB:.2f} GB",
        ]

    used = get_daily_usage(user_id)
    remaining = get_remaining_quota(user_id)
    lines = [f"Plan activo: {label}"]
    expires_at, days_left = get_plan_expiry_info(user_id)
    if expires_at:
        lines.extend([f"Vigencia hasta: {expires_at}", f"Días restantes: {days_left}"])

    if get_user_plan(user_id) != "premium":
        users = _load_json(USERS_DATA_FILE).get("users", {})
        account = users.get(str(user_id), {}) if isinstance(users, dict) else {}
        try:
            free_remaining = max(0, min(FREE_JOIN_QUOTA_BYTES,
                                        int(account.get("free_quota_remaining_bytes", FREE_JOIN_QUOTA_BYTES))))
        except (AttributeError, TypeError, ValueError):
            free_remaining = FREE_JOIN_QUOTA_BYTES
        bonus = max(0, remaining - free_remaining)
        lines.extend([
            "Consumo gratis (24 h):",
            f"{data_quota_label(FREE_JOIN_QUOTA_BYTES - free_remaining)} / {data_quota_label(FREE_JOIN_QUOTA_BYTES)}",
            f"Disponible total: {data_quota_label(remaining)}",
            f"Paquetes sin vencer: {data_quota_label(bonus)}",
        ])
    elif plan["daily_bytes"] == float("inf"):
        lines.extend([
            "Uso en 24 h: sin límite",
            f"Transferido: {used / GIB:.2f} GB",
            f"Disponible: {data_quota_label(remaining)}",
        ])
    else:
        limit_gb = float(plan["daily_bytes"]) / GIB
        lines.extend([
            f"Uso en 24 h: {used / GIB:.2f} / {limit_gb:.2f} GB",
            f"Disponible: {data_quota_label(remaining)}",
        ])
    return lines


def _today_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def quota_period_days(user_id: int) -> int:
    return int(get_plan_info(get_user_plan(user_id)).get("quota_period_days", 1))


def get_daily_usage(user_id: int) -> int:
    try:
        data = _load_json(USAGE_DATA_FILE)
        user_data = data.get(str(user_id), {})
        period_start = user_data.get("period_start") if isinstance(user_data, dict) else None
        if period_start:
            try:
                started = datetime.fromisoformat(period_start)
                if datetime.now(timezone.utc) < started + timedelta(days=quota_period_days(user_id)):
                    return int(user_data.get("bytes", 0) or 0)
                return 0
            except (TypeError, ValueError):
                pass
        if user_data.get("date") != _today_key():
            return 0
        return user_data.get("bytes", 0)
    except Exception as e:
        log.error(f"Error leyendo cuota del usuario {user_id}: {e}")
        return 0


def add_daily_usage(user_id: int, file_bytes: int) -> None:
    with _USERS_DATA_LOCK:
        _add_daily_usage_locked(user_id, file_bytes)


def _add_daily_usage_locked(user_id: int, file_bytes: int) -> None:
    try:
        users_data = _load_json(USERS_DATA_FILE)
        users = users_data.get("users", {})
        if not isinstance(users, dict):
            users = {}
        account = users.get(str(user_id), {})
        if not isinstance(account, dict):
            account = {}
        if not is_owner(user_id) and get_user_plan(user_id) != "premium":
            _ensure_data_quota_fields(account)
            # Charge only the fixed free bucket; bonuses cannot raise its cap.
            get_remaining_quota(user_id)
            account = _load_json(USERS_DATA_FILE).get("users", {}).get(str(user_id), account)
            _ensure_data_quota_fields(account)
            remaining = int(account.get("free_quota_remaining_bytes", 0))
            if file_bytes < 0 or file_bytes > remaining:
                log.warning("No se pudo descontar cuota user=%s bytes=%s remaining=%s", user_id, file_bytes, remaining)
                return
            account["free_quota_remaining_bytes"] = remaining - int(file_bytes)
            account["data_quota_remaining_bytes"] = int(account["free_quota_remaining_bytes"])
            account["data_quota_used_bytes"] = int(account.get("data_quota_used_bytes", 0)) + int(file_bytes)
            users[str(user_id)] = account
            users_data["users"] = users
            _save_json(USERS_DATA_FILE, users_data)

        data = _load_json(USAGE_DATA_FILE)
        today = _today_key()
        user_data = data.get(str(user_id), {})
        period_start = user_data.get("period_start") if isinstance(user_data, dict) else None
        period_active = False
        if period_start:
            try:
                period_active = datetime.now(timezone.utc) < datetime.fromisoformat(period_start) + timedelta(days=quota_period_days(user_id))
            except (TypeError, ValueError):
                period_active = False
        if not period_active:
            user_data = {
                "date": today,
                "period_start": datetime.now(timezone.utc).isoformat(),
                "bytes": 0,
                "total_bytes": int(user_data.get("total_bytes", 0) or 0),
            }
        user_data["bytes"] = user_data.get("bytes", 0) + file_bytes
        user_data["total_bytes"] = user_data.get("total_bytes", 0) + file_bytes
        data[str(user_id)] = user_data
        _save_json(USAGE_DATA_FILE, data)
    except Exception as e:
        log.error(f"Error al actualizar cuota del usuario {user_id}: {e}")


def get_total_usage(user_id: int) -> int:
    """Devuelve los bytes acumulados que el usuario ha subido a la nube."""
    data = _load_json(USAGE_DATA_FILE)
    entry = data.get(str(user_id), {})
    total = entry.get("total_bytes") if isinstance(entry, dict) else 0
    if isinstance(total, (int, float)) and total > 0:
        return int(total)
    # Compatibilidad con historiales creados antes de guardar total_bytes.
    return sum(
        int(item.get("size", 0) or 0)
        for item in get_task_history(user_id, 50)
        if isinstance(item, dict)
    )


def _leaderboard_ids() -> list[int]:
    return [uid for uid in registered_user_ids() if get_total_usage(uid) > 0]


def public_leaderboard_text(limit: int = 10) -> str:
    rows = sorted(_leaderboard_ids(), key=get_total_usage, reverse=True)[:limit]
    lines = ["Los usuarios con más GB", "subidos a la nube:", ""]
    if not rows:
        lines.append("Todavía no hay uso registrado.")
    else:
        for position, user_id in enumerate(rows, 1):
            lines.append(f"{position}. Usuario ••••{str(user_id)[-4:]} · {get_total_usage(user_id) / GIB:.2f} GB")
    total = sum(get_total_usage(uid) for uid in _leaderboard_ids())
    lines.extend(["", f"🌐 Total de la comunidad: {total / GIB:.2f} GB"])
    return card("🏆 top usuarios", lines) + f"\n\n{BOT_FOOTER}"


def admin_leaderboard_text(limit: int = 20) -> str:
    users = _load_json(USERS_DATA_FILE).get("users", {})
    rows = sorted(_leaderboard_ids(), key=get_total_usage, reverse=True)[:limit]
    lines = ["Ranking acumulado de archivos", "subidos a ToDus S3:", ""]
    if not rows:
        lines.append("Todavía no hay uso registrado.")
    else:
        for position, user_id in enumerate(rows, 1):
            entry = users.get(str(user_id), {}) if isinstance(users, dict) else {}
            username = entry.get("username") or f"ID {user_id}"
            username = f"@{username.lstrip('@')}" if not username.startswith("ID ") else username
            plan = get_plan_info(get_user_plan(user_id))["display"]
            lines.append(f"{position}. {username}")
            lines.append(f"   ID: {user_id} · {plan} · {get_total_usage(user_id) / GIB:.2f} GB")
    total = sum(get_total_usage(uid) for uid in _leaderboard_ids())
    lines.extend(["", f"🌐 Total acumulado: {total / GIB:.2f} GB"])
    return card("📈 top de uso admin", lines) + f"\n\n{BOT_FOOTER}"


def get_remaining_quota(user_id: int) -> int:
    with _USERS_DATA_LOCK:
        plan_key = get_user_plan(user_id)
        if is_owner(user_id) or plan_key == "premium":
            return 10**18
        users_data = _load_json(USERS_DATA_FILE)
        users = users_data.get("users", {})
        entry = users.get(str(user_id), {}) if isinstance(users, dict) else {}
        if not isinstance(entry, dict):
            return FREE_JOIN_QUOTA_BYTES
        # Legacy/unknown non-Premium plan labels must not bypass the free cap.
        _ensure_data_quota_fields(entry)
        now = datetime.now(timezone.utc)
        reset_at = entry.get("free_quota_reset_at")
        try:
            parsed_reset = datetime.fromisoformat(reset_at) if reset_at else None
            if parsed_reset and parsed_reset.tzinfo is None:
                parsed_reset = parsed_reset.replace(tzinfo=timezone.utc)
            reset_due = parsed_reset is None or now >= parsed_reset + timedelta(hours=24)
        except (TypeError, ValueError):
            reset_due = True
        if reset_due:
            entry["free_quota_remaining_bytes"] = FREE_JOIN_QUOTA_BYTES
            entry["free_quota_reset_at"] = now.isoformat()
        free_remaining = max(0, min(
            FREE_JOIN_QUOTA_BYTES,
            int(entry.get("free_quota_remaining_bytes", FREE_JOIN_QUOTA_BYTES)),
        ))
        entry["free_quota_remaining_bytes"] = free_remaining
        entry["data_quota_remaining_bytes"] = free_remaining
        if isinstance(users, dict):
            users[str(user_id)] = entry
            users_data["users"] = users
            _save_json(USERS_DATA_FILE, users_data)
        return max(0, int(entry["data_quota_remaining_bytes"]))


def data_quota_label(size: int) -> str:
    size = max(0, int(size))
    if size >= 10**17:
        return "∞ GB"
    if size >= GIB:
        return f"{size / GIB:.2f} GB"
    return f"{size / MIB:.0f} MB"


def reserve_data_quota(application: Application, user_id: int, task_id: str, file_bytes: int) -> tuple[bool, str]:
    with _USERS_DATA_LOCK:
        return _reserve_data_quota_locked(application, user_id, task_id, file_bytes)


def _reserve_data_quota_locked(application: Application, user_id: int, task_id: str,
                               file_bytes: int) -> tuple[bool, str]:
    """Reserve quota before download/upload to prevent concurrent overspending."""
    if is_owner(user_id) or get_user_plan(user_id) == "premium":
        return True, ""
    reservations = application.bot_data.setdefault("data_quota_reservations", {})
    key = (int(user_id), str(task_id))
    if key in reservations:
        return True, ""
    reserved = sum(
        max(0, int(amount))
        for (reserved_user, _), amount in reservations.items()
        if reserved_user == int(user_id)
    )
    remaining = get_remaining_quota(user_id)
    if file_bytes < 0 or file_bytes > max(0, remaining - reserved):
        return False, quota_exhausted_text(user_id)
    reservations[key] = int(file_bytes)
    return True, ""


def resize_data_quota_reservation(application: Application, user_id: int, task_id: str,
                                  file_bytes: int) -> bool:
    """Shrink a task's pre-download reservation to the completed file size."""
    with _USERS_DATA_LOCK:
        if is_owner(user_id) or get_user_plan(user_id) == "premium":
            return True
        reservations = application.bot_data.setdefault("data_quota_reservations", {})
        key = (int(user_id), str(task_id))
        if key not in reservations or file_bytes < 0:
            return False
        reserved_by_other_tasks = sum(
            max(0, int(amount))
            for (reserved_user, reserved_task), amount in reservations.items()
            if reserved_user == int(user_id) and str(reserved_task) != str(task_id)
        )
        remaining = get_remaining_quota(user_id)
        if file_bytes > max(0, remaining - reserved_by_other_tasks):
            return False
        reservations[key] = int(file_bytes)
        return True


def available_transfer_size_limit(application: Application, user_id: int, task_id: str,
                                  configured_limit: int | None = None) -> int | None:
    with _USERS_DATA_LOCK:
        return _available_transfer_size_limit_locked(
            application, user_id, task_id, configured_limit,
        )


def _available_transfer_size_limit_locked(application: Application, user_id: int,
                                          task_id: str,
                                          configured_limit: int | None = None) -> int | None:
    """Cap download/temp files to this user's currently unreserved transfer balance."""
    if is_owner(user_id) or get_user_plan(user_id) == "premium":
        return configured_limit
    reservations = application.bot_data.get("data_quota_reservations", {})
    reserved_by_other_tasks = sum(
        max(0, int(amount))
        for (reserved_user, reserved_task), amount in reservations.items()
        if reserved_user == int(user_id) and str(reserved_task) != str(task_id)
    )
    available = max(0, get_remaining_quota(user_id) - reserved_by_other_tasks)
    if configured_limit is not None:
        available = min(available, max(0, int(configured_limit)))
    return available


def release_data_quota_reservation(application: Application, user_id: int, task_id: str) -> None:
    with _USERS_DATA_LOCK:
        reservations = application.bot_data.get("data_quota_reservations", {})
        reservations.pop((int(user_id), str(task_id)), None)


# ═══════════════════════════════════════════════════════════════
#  HISTORIAL PERSISTENTE DE TAREAS
# ═══════════════════════════════════════════════════════════════
def save_task_history(user_id: int, task_data: dict) -> None:
    """Guarda una entrada de historial para un usuario."""
    try:
        with _HISTORY_LOCK:
            data = _load_json(HISTORY_DATA_FILE)
            user_history = data.get(str(user_id), [])
            user_history.insert(0, task_data)  # Más reciente primero
            # Mantener máximo 50 entradas por usuario
            user_history = user_history[:50]
            data[str(user_id)] = user_history
            _save_json(HISTORY_DATA_FILE, data)
    except Exception as e:
        log.error(f"Error guardando historial de {user_id}: {e}")


def get_task_history(user_id: int, limit: int = 10) -> list[dict]:
    """Obtiene el historial de tareas para un usuario."""
    try:
        with _HISTORY_LOCK:
            data = _load_json(HISTORY_DATA_FILE)
            entries = data.get(str(user_id), [])
            if not isinstance(entries, list):
                return []
            return copy.deepcopy([entry for entry in entries if isinstance(entry, dict)][:limit])
    except Exception as e:
        log.error(f"Error leyendo historial de {user_id}: {e}")
        return []


def delete_task_history_entry(user_id: int, index: int) -> bool:
    """Borra solo el registro numerado; no elimina el archivo de ToDus."""
    try:
        with _HISTORY_LOCK:
            data = _load_json(HISTORY_DATA_FILE)
            entries = data.get(str(user_id), [])
            if not isinstance(entries, list) or index < 0 or index >= len(entries):
                return False
            entries.pop(index)
            if entries:
                data[str(user_id)] = entries
            else:
                data.pop(str(user_id), None)
            _save_json(HISTORY_DATA_FILE, data)
            return str(user_id) not in _load_json(HISTORY_DATA_FILE) or _load_json(HISTORY_DATA_FILE).get(str(user_id)) == entries
    except Exception as exc:
        log.error("Error borrando historial user=%s (%s)", user_id, type(exc).__name__)
        return False


def clear_task_history(user_id: int) -> bool:
    """Borra todos los registros del historial del usuario."""
    try:
        with _HISTORY_LOCK:
            data = _load_json(HISTORY_DATA_FILE)
            existed = bool(data.pop(str(user_id), None))
            if existed:
                _save_json(HISTORY_DATA_FILE, data)
            return existed
    except Exception as exc:
        log.error("Error vaciando historial user=%s (%s)", user_id, type(exc).__name__)
        return False


def all_task_history() -> dict[str, list[dict]]:
    with _HISTORY_LOCK:
        data = _load_json(HISTORY_DATA_FILE)
        return copy.deepcopy(data) if isinstance(data, dict) else {}


def clear_task_history_if_unchanged(user_id: int, expected_rows: list[dict]) -> bool:
    """Vacía el historial personal únicamente si coincide con el snapshot remoto borrado."""
    key = str(int(user_id))
    with _HISTORY_LOCK:
        data = _load_json(HISTORY_DATA_FILE)
        current = data.get(key, [])
        if not isinstance(current, list) or current != expected_rows:
            return False
        if current:
            data.pop(key, None)
            _save_json(HISTORY_DATA_FILE, data)
            return key not in _load_json(HISTORY_DATA_FILE)
        return True


def clear_all_task_history_if_unchanged(expected_data: dict[str, list[dict]]) -> int | None:
    """Vacía el historial global solo si ninguna fila cambió desde el snapshot."""
    with _HISTORY_LOCK:
        current = _load_json(HISTORY_DATA_FILE)
        if not isinstance(current, dict) or current != expected_data:
            return None
        affected = len(current)
        if current:
            _save_json(HISTORY_DATA_FILE, {})
            if _load_json(HISTORY_DATA_FILE):
                return None
        return affected


def expire_cloud_files() -> int:
    """Expira enlaces caducados sin invocar el endpoint S3 de vídeo ya retirado."""
    with _HISTORY_LOCK:
        data = _load_json(HISTORY_DATA_FILE)
        now = datetime.now(timezone.utc)
        removed = 0
        changed = False
        for entries in data.values():
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict) or not entry.get("expires_at") or not entry.get("urls"):
                    continue
                try:
                    if datetime.fromisoformat(entry["expires_at"]) > now:
                        continue
                except (TypeError, ValueError):
                    continue
                urls = entry.get("urls", []) if isinstance(entry.get("urls"), list) else []
                success = True
                for url in urls:
                    try:
                        parsed = urlsplit(url) if isinstance(url, str) else None
                    except ValueError:
                        parsed = None
                    if (
                        parsed is not None
                        and parsed.scheme.lower() == "https"
                        and parsed.hostname == urlsplit(TODUS_S3_BASE_URL).hostname
                        and DELIVERY_MODE != "cloud"
                    ):
                        # No se usa almacenamiento S3 en el modo actual ToDus/chat.
                        # Los enlaces históricos se vencen localmente para no llamar
                        # a un backend antiguo que ya no admite DELETE.
                        continue
                    try:
                        delete_from_todus_s3(url)
                    except Exception as exc:
                        success = False
                        log.warning(
                            "No se pudo expirar objeto %s (%s: %s)",
                            url, type(exc).__name__, exc,
                        )
                if success:
                    entry["urls"] = []
                    entry["cloud_expired_at"] = now.isoformat()
                    removed += len(urls)
                    changed = True
        if changed:
            _save_json(HISTORY_DATA_FILE, data)
        return removed


def _user_owned_cloud_url(url: str, user_id: int) -> bool:
    try:
        user_object_key_from_url(url, user_id, object_prefix=S3_UPLOAD_PREFIX)
    except (TypeError, ValueError):
        return False
    return True


async def delete_user_owned_cloud_urls(urls: list[str], user_id: int) -> bool:
    urls = list(dict.fromkeys(url for url in urls if isinstance(url, str) and url))
    if not urls:
        return True
    if any(not _user_owned_cloud_url(url, user_id) for url in urls):
        log.warning("Se rechazó un borrado con URL ajena/no válida para user=%s", user_id)
        return False
    results = await asyncio.gather(*(
        asyncio.to_thread(delete_from_todus_s3, url) for url in urls
    ), return_exceptions=True)
    failed = [result for result in results if isinstance(result, Exception)]
    if failed:
        log.warning("No se pudieron borrar %d objetos de nube del historial", len(failed))
        return False
    return True


async def cloud_expiration_monitor(application: Application) -> None:
    """Revisa periódicamente los TTL para que el borrado ocurra aunque nadie pulse botones."""
    while True:
        try:
            removed = await asyncio.to_thread(expire_cloud_files)
            if removed:
                schedule_data_backup(application, "expiración automática de archivos")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Monitor de expiración de nube: %s", type(exc).__name__)
        # Limita a aproximadamente un minuto el retraso al borrar enlaces vencidos.
        await asyncio.sleep(60)


async def todus_message_cleanup_monitor(application: Application) -> None:
    """Cada 12 h limpia solo entregas ToDus antiguas solicitadas por la APK."""
    while True:
        try:
            if TODUS_BOT_PHONE and TODUS_BOT_PASSWORD:
                checked, deleted, skipped, failed = await cleanup_expired_app_todus_deliveries(application)
                log.info(
                    "Limpieza APK ToDus (12 h): revisadas=%d entregas eliminadas=%d omitidas=%d fallidas=%d",
                    checked, deleted, skipped, failed,
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Monitor de limpieza APK ToDus: %s", type(exc).__name__, exc_info=True)
        await asyncio.sleep(12 * 60 * 60)


def clear_all_task_history() -> int:
    """Borra el historial local de todos los usuarios y devuelve cuántos usuarios afectó."""
    try:
        with _HISTORY_LOCK:
            data = _load_json(HISTORY_DATA_FILE)
            affected = len(data)
            _save_json(HISTORY_DATA_FILE, {})
            return affected if not _load_json(HISTORY_DATA_FILE) else 0
    except Exception as exc:
        log.error("Error borrando historial global (%s)", type(exc).__name__)
        return 0


async def clear_personal_cloud_history(user_id: int, application: Application | None = None) -> tuple[int, int, bool]:
    """Borra nube e historial personal; nunca limpia stores si un DELETE falla."""
    key = str(int(user_id))
    history_snapshot = all_task_history().get(key, [])
    if not isinstance(history_snapshot, list):
        history_snapshot = []
    history_snapshot = copy.deepcopy(history_snapshot)
    delivery_snapshot = sync_api.deliveries_for_user(user_id)
    manager = application.bot_data.get("task_queue") if application else None
    done_jobs = []
    job_snapshot: dict[str, dict] = {}
    if manager is not None:
        async with manager.lock:
            done_jobs = [job for job in manager.jobs.values()
                         if job.user_id == user_id and job.state == "done"]
            for job in done_jobs:
                parts = getattr(job, "part_urls", {})
                if not isinstance(parts, dict) or any(not isinstance(url, str) or not url for url in parts.values()):
                    return 0, 0, False
                job_snapshot[job.task_id] = copy.deepcopy(parts)
    urls: list[str] = []
    for entry in history_snapshot:
        if isinstance(entry, dict):
            entry_urls = entry.get("urls", [])
            if not isinstance(entry_urls, list) or any(not isinstance(url, str) or not url for url in entry_urls):
                return 0, 0, False
            urls.extend(entry_urls)
    for row in delivery_snapshot:
        parts = row.get("parts")
        if not isinstance(parts, list) or any(not isinstance(url, str) or not url for url in parts):
            return 0, 0, False
        urls.extend(parts)
    for job in done_jobs:
        urls.extend(job_snapshot[job.task_id].values())
    unique_urls = list(dict.fromkeys(urls))
    if not all(_user_owned_cloud_url(url, user_id) for url in unique_urls):
        return len(unique_urls), 0, False
    results = await asyncio.gather(*(
        asyncio.to_thread(delete_from_todus_s3, url) for url in unique_urls
    ), return_exceptions=True)
    failed = sum(isinstance(result, Exception) for result in results)
    if failed:
        return len(unique_urls), len(unique_urls) - failed, False

    def finish_personal_clear() -> bool:
        with _HISTORY_LOCK, sync_api._LOCK:
            current_history = _load_json(HISTORY_DATA_FILE)
            if current_history.get(key, []) != history_snapshot:
                return False
            if sync_api.deliveries_for_user(user_id) != delivery_snapshot:
                return False
            if any(job.state != "done" or job.part_urls != job_snapshot.get(job.task_id)
                   for job in done_jobs):
                return False
            rollback_history = copy.deepcopy(current_history)
            if not clear_task_history_if_unchanged(user_id, history_snapshot):
                return False
            try:
                if sync_api.clear_deliveries_for_user(user_id, expected_rows=delivery_snapshot) is None:
                    _save_json(HISTORY_DATA_FILE, rollback_history)
                    return False
            except Exception:
                _save_json(HISTORY_DATA_FILE, rollback_history)
                log.exception("No se pudo completar clear personal de deliveries user=%s", user_id)
                return False
            for job in done_jobs:
                job.part_urls.clear()
            return True

    if manager is not None:
        async with manager.lock:
            cleared = finish_personal_clear()
    else:
        cleared = finish_personal_clear()
    if not cleared:
        return len(unique_urls), len(unique_urls), False
    return len(unique_urls), len(unique_urls), True


async def clear_all_registered_cloud_files(application: Application) -> tuple[int, int, int, int]:
    """Delete all recorded objects first, then compare-and-clear both stores and completed jobs."""
    history_snapshot = all_task_history()
    delivery_snapshot = sync_api.all_deliveries_snapshot()
    manager = application.bot_data.get("task_queue")
    jobs = getattr(manager, "jobs", {}) if manager else {}
    jobs = jobs if isinstance(jobs, dict) else {}
    job_snapshot = {
        task_id: (job, copy.deepcopy(getattr(job, "part_urls", {})))
        for task_id, job in jobs.items()
        if getattr(job, "state", "") == "done"
    }
    owner_urls: list[tuple[str, int]] = []
    for raw_user, entries in history_snapshot.items():
        try:
            user_id = int(raw_user)
        except (TypeError, ValueError):
            return 0, 0, 1, 0
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict):
                entry_urls = entry.get("urls", [])
                if not isinstance(entry_urls, list) or any(not isinstance(url, str) or not url for url in entry_urls):
                    return 0, 0, 1, 0
                owner_urls.extend((url, user_id) for url in entry_urls)
    for raw_user, rows in delivery_snapshot.items():
        try:
            user_id = int(raw_user)
        except (TypeError, ValueError):
            return 0, 0, 1, 0
        for row in rows:
            parts = row.get("parts") if isinstance(row, dict) else None
            if not isinstance(parts, list) or any(not isinstance(url, str) or not url for url in parts):
                return 0, 0, 1, 0
            owner_urls.extend((url, user_id) for url in parts)
    for _, (job, parts) in job_snapshot.items():
        user_id = getattr(job, "user_id", None)
        if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
            if parts:
                return 0, 0, 1, 0
            continue
        if not isinstance(parts, dict) or any(not isinstance(url, str) or not url for url in parts.values()):
            return 0, 0, 1, 0
        owner_urls.extend((url, user_id) for url in parts.values())

    if any(not _user_owned_cloud_url(url, owner_id) for url, owner_id in owner_urls):
        return len({url for url, _ in owner_urls}), 0, 1, 0
    ordered_urls = sorted({url for url, _ in owner_urls})
    results = await asyncio.gather(*(
        asyncio.to_thread(delete_from_todus_s3, url) for url in ordered_urls
    ), return_exceptions=True)
    failed = sum(isinstance(result, Exception) for result in results)
    if failed:
        return len(ordered_urls), len(ordered_urls) - failed, failed, 0

    # Keep all references if either persistent snapshot changed while DELETEs ran.
    with _HISTORY_LOCK, sync_api._LOCK:
        if not sync_api.all_deliveries_match_snapshot(delivery_snapshot):
            return len(ordered_urls), len(ordered_urls), 1, 0
        if _load_json(HISTORY_DATA_FILE) != history_snapshot:
            return len(ordered_urls), len(ordered_urls), 1, 0
        if any(getattr(job, "state", "") != "done" or
               getattr(job, "part_urls", {}) != expected
               for job, expected in job_snapshot.values()):
            return len(ordered_urls), len(ordered_urls), 1, 0
        affected = clear_all_task_history_if_unchanged(history_snapshot)
        if affected is None:
            return len(ordered_urls), len(ordered_urls), 1, 0
        try:
            removed_deliveries = sync_api.clear_all_deliveries(delivery_snapshot)
            if removed_deliveries is None:
                _save_json(HISTORY_DATA_FILE, history_snapshot)
                return len(ordered_urls), len(ordered_urls), 1, 0
        except Exception:
            _save_json(HISTORY_DATA_FILE, history_snapshot)
            log.exception("No se pudo completar el clear global de deliveries")
            return len(ordered_urls), len(ordered_urls), 1, 0
        for job, expected in job_snapshot.values():
            if getattr(job, "state", "") == "done" and getattr(job, "part_urls", {}) == expected:
                job.part_urls = {}
    return len(ordered_urls), len(ordered_urls), 0, affected


async def delete_all_cloud_files(application: Application) -> tuple[int, int, int]:
    """Borra todos los objetos registrados; devuelve (total, ok, fallos)."""
    total, deleted, failed, _ = await clear_all_registered_cloud_files(application)
    return total, deleted, failed


def reset_user_daily_usage(user_id: int) -> bool:
    """Reinicia solo la estadística diaria y conserva el acumulado del ranking."""
    try:
        data = _load_json(USAGE_DATA_FILE)
        entry = data.get(str(user_id), {})
        if not isinstance(entry, dict):
            entry = {}
        entry.update({"date": _today_key(), "bytes": 0})
        entry.setdefault("total_bytes", 0)
        data[str(user_id)] = entry
        _save_json(USAGE_DATA_FILE, data)
        return True
    except Exception as exc:
        log.error("Error reiniciando estadística user=%s (%s)", user_id, type(exc).__name__)
        return False


def admin_user_history_text(user_id: int) -> str:
    entries = get_task_history(user_id, 50)
    user_entry = _load_json(USERS_DATA_FILE).get("users", {}).get(str(user_id), {})
    if not isinstance(user_entry, dict):
        user_entry = {}
    full_name = user_entry.get("full_name") or user_entry.get("first_name") or "Sin nombre"
    username = user_entry.get("username") or "sin @usuario"
    username = username if str(username).startswith("@") else f"@{username}"
    quota_label = "∞ GB" if is_owner(user_id) else data_quota_label(get_remaining_quota(user_id))
    lines = [
        f"👤 {full_name}",
        f"{username} · ID: {user_id}",
        f"📦 Archivos: {len(entries)} · ☁️ Total: {get_total_usage(user_id) / GIB:.2f} GB",
        f"📊 Uso de hoy (estadística): {get_daily_usage(user_id) / GIB:.2f} GB",
        f"💾 Datos disponibles: {quota_label}",
        f"💰 Saldo de referidos: {get_user_balance(user_id)}$",
        "",
    ]
    if not entries:
        lines.append("No hay archivos en el historial.")
    for index, entry in enumerate(entries, 1):
        lines.append(f"{index}. {(entry.get('filename') or 'Archivo')[:32]}")
        lines.append(f"   {_size_label(entry.get('size', 0))}")
    return card("🗂️ historial admin", lines) + f"\n\n{BOT_FOOTER}"


def admin_user_history_keyboard(user_id: int, entries: list[dict] | None = None) -> InlineKeyboardMarkup:
    entries = entries if entries is not None else get_task_history(user_id, 10)
    rows = [[btn(f"🗑️ eliminar {index + 1}", callback_data=f"admin:histdel:{user_id}:{index}")]
            for index, _entry in enumerate(entries)]
    rows.extend([
        [btn("🧹 borrar historial", callback_data=f"admin:histclear:{user_id}")],
        [btn("📊 reiniciar estadística", callback_data=f"admin:quotareset:{user_id}")],
        [btn("⬅️ panel admin", callback_data="admin:back")],
    ])
    return InlineKeyboardMarkup(rows)


ADMIN_USERS_PAGE_SIZE = 3


def admin_registered_users_text(page: int = 0, page_size: int = ADMIN_USERS_PAGE_SIZE) -> str:
    users_data = _load_json(USERS_DATA_FILE).get("users", {})
    users = users_data if isinstance(users_data, dict) else {}
    user_ids = registered_user_ids()
    page_size = max(1, int(page_size))
    start = max(0, page) * page_size
    selected = user_ids[start:start + page_size]
    history = all_task_history()
    lines = [f"Página {page + 1} · {len(user_ids)} usuarios registrados", ""]

    def safe_display(value: object, limit: int) -> str:
        cleaned = re.sub(r"[\x00-\x1f\x7f]", " ", str(value or ""))
        cleaned = (cleaned.replace("&", "＆").replace("<", "‹").replace(">", "›")
                   .replace("{", "｛").replace("}", "｝"))
        normalized = " ".join(cleaned.split())
        clipped = []
        units = 0
        for character in normalized:
            char_units = 2 if ord(character) > 0xFFFF else 1
            if units + char_units > limit:
                break
            clipped.append(character)
            units += char_units
        return "".join(clipped)

    if not selected:
        lines.append("No hay usuarios en esta página.")
    for number, user_id in enumerate(selected, start + 1):
        entry = users.get(str(user_id), {})
        if not isinstance(entry, dict):
            entry = {}
        full_name = safe_display(entry.get("full_name") or entry.get("first_name") or "Sin nombre", 48)
        username = safe_display(entry.get("username") or "sin @usuario", 32) or "sin @usuario"
        if not full_name:
            full_name = "Sin nombre"
        username = username if str(username).startswith("@") else f"@{username}"
        records = history.get(str(user_id), [])
        records = [record for record in records if isinstance(record, dict)] if isinstance(records, list) else []
        lines.extend([
            f"╭─ Usuario {number - start}",
            f"┃ 👤 {full_name}",
            f"┃ {username} · ID: {user_id}",
            f"┃ 📦 {len(records)} archivos · ☁️ {get_total_usage(user_id) / GIB:.2f} GB",
            "╰────────────",
        ])
    return card("👥 usuarios registrados", lines) + f"\n\n{BOT_FOOTER}"


def admin_registered_users_keyboard(page: int = 0, page_size: int = ADMIN_USERS_PAGE_SIZE) -> InlineKeyboardMarkup:
    user_ids = registered_user_ids()
    page_size = max(1, int(page_size))
    start = max(0, page) * page_size
    selected = user_ids[start:start + page_size]
    rows = []
    for offset in range(0, len(selected), 2):
        row = []
        for index in range(offset, min(offset + 2, len(selected))):
            row.append(btn(f"Usuario {index + 1}", callback_data=f"admin:user:{selected[index]}"))
        rows.append(row)
    nav = []
    if page > 0:
        nav.append(btn("⬅️ anterior", callback_data=f"admin:users:{page - 1}"))
    if (page + 1) * page_size < len(user_ids):
        nav.append(btn("➡️ siguiente", callback_data=f"admin:users:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🔍 buscar por id", callback_data="admin:user_history")])
    rows.append([btn("⬅️ panel admin", callback_data="admin:back")])
    return InlineKeyboardMarkup(rows)


ADMIN_APP_USERS_PAGE_SIZE = 2


def admin_app_users_text(page: int = 0, status_message: str = "") -> str:
    users, total = sync_api.app_users_page(page, ADMIN_APP_USERS_PAGE_SIZE)
    user_records = _load_json(USERS_DATA_FILE).get("users", {})
    user_records = user_records if isinstance(user_records, dict) else {}
    lines = [
        f"Página {page + 1} · {total} cuentas vinculadas o bloqueadas",
        "La huella completa permite reconocer el mismo móvil.",
        "",
    ]
    if status_message:
        lines.extend([status_message, ""])
    if not users:
        lines.append("Todavía no hay móviles vinculados a la aplicación.")
    for user in users:
        user_id = int(user["user_id"])
        record = user_records.get(str(user_id), {})
        record = record if isinstance(record, dict) else {}
        name = re.sub(r"[\x00-\x1f\x7f{}]", " ", str(record.get("full_name") or record.get("first_name") or "Sin nombre"))
        name = " ".join(name.split())[:48] or "Sin nombre"
        username = str(record.get("username", "")).strip().lstrip("@")
        label = f"@{username}" if username else "sin @usuario"
        if user["online"]:
            seen = "🟢 Conectado ahora"
        elif user["last_seen_at"]:
            seen = "Última actividad: " + datetime.fromtimestamp(
                user["last_seen_at"], timezone.utc
            ).strftime("%Y-%m-%d %H:%M UTC")
        else:
            seen = "Sin actividad reciente registrada"
        status = "⛔ Baneado" if user["banned"] else "✅ Permitido"
        lines.extend([
            f"╭─ {name}",
            f"┃ {label} · Telegram ID: {user_id}",
            f"┃ {seen}",
            f"┃ Estado APK: {status}",
        ])
        device_ids = user.get("device_ids", [])
        if device_ids:
            for index, device_id in enumerate(device_ids, 1):
                device_state = " ⛔" if device_id in user.get("banned_device_ids", []) else ""
                lines.append(f"┃ Móvil {index}{device_state}: {{mono:{device_id}}}")
        else:
            lines.append("┃ ID móvil: aún no registrado")
        lines.append("╰────────────")
    return card("📱 usuarios de la apk", lines) + f"\n\n{BOT_FOOTER}"


def admin_app_users_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    users, total = sync_api.app_users_page(page, ADMIN_APP_USERS_PAGE_SIZE)
    rows = []
    for user in users:
        user_id = int(user["user_id"])
        if user["banned"]:
            label = f"✅ Quitar baneo · {user_id}"
            action = "unban"
        else:
            label = f"🚫 Banear APK · {user_id}"
            action = "ban"
        rows.append([btn(label, callback_data=f"admin:appban:{action}:{user_id}:{page}")])
    nav = []
    if page > 0:
        nav.append(btn("⬅️ Anterior", callback_data=f"admin:appusers:{page - 1}"))
    if (page + 1) * ADMIN_APP_USERS_PAGE_SIZE < total:
        nav.append(btn("Siguiente ➡️", callback_data=f"admin:appusers:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🔎 Buscar / banear por ID de Telegram", callback_data="admin:appban:lookup")])
    rows.append([btn("⛔ Bloqueos por rechazos de actualización", callback_data="admin:updateblocks:0")])
    rows.append([btn("📨 Mensajes de soporte APK", callback_data="admin:appsupport:0")])
    rows.append([btn("🔄 Actualizar lista", callback_data=f"admin:appusers:{page}")])
    rows.append([btn("⬅️ Gestión de usuarios", callback_data="admin:menu:users")])
    return InlineKeyboardMarkup(rows)


ADMIN_APP_UPDATE_BLOCKS_PAGE_SIZE = 3


def _safe_update_block_value(value: object, limit: int = 500) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(value or ""))
    text = " ".join(text.split())[:limit]
    return text.replace("&", "＆").replace("<", "‹").replace(">", "›").replace("{", "｛").replace("}", "｝")


def _update_block_callback(action: str, ban_id: object, page: int | None = None) -> str | None:
    identifier = str(ban_id or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", identifier):
        return None
    parts = ["admin", "updateban", action, identifier]
    if page is not None:
        parts.append(str(max(0, int(page))))
    callback_data = ":".join(parts)
    return callback_data if len(callback_data.encode("utf-8")) <= 64 else None


def admin_app_update_blocks_text(page: int = 0, status_message: str = "") -> str:
    page = max(0, int(page))
    blocks, total = sync_api.app_update_blocks_page(page, ADMIN_APP_UPDATE_BLOCKS_PAGE_SIZE)
    lines = [f"Página {page + 1} · {total} dispositivos bloqueados", "Bloqueos aplicados tras rechazos de actualización.", ""]
    if status_message:
        lines.extend([_safe_update_block_value(status_message, 240), ""])
    if not blocks:
        lines.append("No hay bloqueos de actualización registrados.")
    for block in blocks:
        ban_id = _safe_update_block_value(block.get("ban_id", ""), 64)
        telegram_id = block.get("user_id")
        telegram_label = f"{int(telegram_id)}" if telegram_id not in (None, "") else "no vinculado"
        reason = _safe_update_block_value(block.get("reason") or "Sin motivo registrado", 400)
        version_code = _safe_update_block_value(block.get("version_code") or "desconocido", 48)
        version_name = _safe_update_block_value(block.get("version_name") or "desconocida", 80)
        device_id = _safe_update_block_value(block.get("device_id") or "desconocido", 128)
        blocked_at = _safe_update_block_value(block.get("blocked_at") or "sin fecha", 80)
        lines.extend([
            f"╭─ Bloqueo {{mono:{ban_id}}}",
            f"┃ Telegram ID: {{mono:{telegram_label}}}",
            f"┃ Device ID: {{mono:{device_id}}}",
            f"┃ Versión: {version_name} ({version_code})",
            f"┃ Motivo: {reason}",
            f"┃ Fecha: {blocked_at}",
            "╰────────────",
        ])
    return card("⛔ rechazos de actualización", lines) + f"\n\n{BOT_FOOTER}"


def admin_app_update_blocks_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    page = max(0, int(page))
    blocks, total = sync_api.app_update_blocks_page(page, ADMIN_APP_UPDATE_BLOCKS_PAGE_SIZE)
    rows = []
    for block in blocks:
        callback_data = _update_block_callback("u", block.get("ban_id"), page)
        if callback_data:
            rows.append([btn("🔓 Desbloquear dispositivo", callback_data=callback_data)])
    nav = []
    if page > 0:
        nav.append(btn("⬅️ Anterior", callback_data=f"admin:updateblocks:{page - 1}"))
    if (page + 1) * ADMIN_APP_UPDATE_BLOCKS_PAGE_SIZE < total:
        nav.append(btn("Siguiente ➡️", callback_data=f"admin:updateblocks:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.extend([
        [btn("🔄 Actualizar bloqueos", callback_data=f"admin:updateblocks:{page}")],
        [btn("⬅️ Usuarios de la APK", callback_data="admin:appusers:0")],
    ])
    return InlineKeyboardMarkup(rows)


def admin_app_user_lookup_text(user_id: int) -> str:
    info = sync_api.app_user_info(user_id)
    records = _load_json(USERS_DATA_FILE).get("users", {})
    records = records if isinstance(records, dict) else {}
    record = records.get(str(user_id), {})
    record = record if isinstance(record, dict) else {}
    name = re.sub(r"[\x00-\x1f\x7f]", " ", str(
        record.get("full_name") or record.get("first_name") or "Sin nombre"
    ))[:64].replace("&", "＆").replace("<", "‹").replace(">", "›").replace("{", "｛").replace("}", "｝")
    username = re.sub(r"[^A-Za-z0-9_]+", "", str(record.get("username", "")))[:32]
    status = "⛔ Baneado solo en la APK" if info["banned"] else "✅ Permitido en la APK"
    lines = [
        f"Usuario: {name}",
        f"Telegram ID: {{mono:{user_id}}}",
        f"Estado APK: {status}",
        f"Alias: @{username}" if username else "Alias: no registrado",
    ]
    if info["last_seen_at"]:
        seen = datetime.fromtimestamp(info["last_seen_at"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        lines.append(f"Última actividad APK: {seen}")
    else:
        lines.append("Última actividad APK: sin registro")
    if info["device_ids"]:
        lines.extend(["", "Huella(s) móvil(es) completa(s):"])
        for index, device_id in enumerate(info["device_ids"], 1):
            mark = " · bloqueado" if device_id in info["banned_device_ids"] else ""
            lines.append(f"Móvil {index}{mark}: {{mono:{device_id}}}")
    else:
        lines.extend(["", "No hay un móvil vinculado todavía.",
                      "El ban por Telegram ID también impedirá futuras vinculaciones."])
    if info["banned"]:
        lines.extend(["", "Esta acción afecta exclusivamente al acceso a la APK."])
    return card("🔎 búsqueda de usuario apk", lines) + f"\n\n{BOT_FOOTER}"


def admin_app_user_lookup_keyboard(user_id: int) -> InlineKeyboardMarkup:
    info = sync_api.app_user_info(user_id)
    action = "unban" if info["banned"] else "ban"
    label = "✅ Quitar baneo APK" if info["banned"] else "🚫 Banear solo la APK"
    return InlineKeyboardMarkup([
        [btn(label, callback_data=f"admin:appban:{action}:{int(user_id)}:0")],
        [btn("🔎 Buscar otro ID", callback_data="admin:appban:lookup")],
        [btn("⬅️ Usuarios de la APK", callback_data="admin:appusers:0")],
    ])


ADMIN_APP_SUPPORT_PAGE_SIZE = 1


def admin_app_support_text(page: int = 0, status_message: str = "") -> str:
    tickets, total = sync_api.app_support_messages_page(page, ADMIN_APP_SUPPORT_PAGE_SIZE)
    lines = [f"Ticket {page + 1} · {total} mensajes recibidos por la APK", ""]
    if status_message:
        lines.extend([status_message, ""])
    if not tickets:
        lines.append("La bandeja está vacía.")
    for ticket in tickets:
        created = datetime.fromtimestamp(int(ticket.get("created_at", 0) or 0), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        safe_message = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", str(ticket.get("message", "")))
        safe_message = safe_message.replace("{", "[").replace("}", "]")[:2000]
        device_id = str(ticket.get("device_id", ""))[:128]
        lines.extend([
            f"╭─ Ticket {{mono:{str(ticket.get('id', ''))}}}",
            f"┃ Telegram ID: {{mono:{int(ticket.get('user_id', 0) or 0)}}}",
            f"┃ Móvil: {{mono:{device_id}}}",
            f"┃ Fecha: {created}",
            f"┃ Estado: {str(ticket.get('status', 'open')).upper()}",
            "┃ Mensaje:",
            f"┃ {{mono:{safe_message}}}",
            "╰────────────",
        ])
    return card("📨 mensajes de soporte apk", lines) + f"\n\n{BOT_FOOTER}"


def admin_app_support_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    _tickets, total = sync_api.app_support_messages_page(page, ADMIN_APP_SUPPORT_PAGE_SIZE)
    nav = []
    if page > 0:
        nav.append(btn("⬅️ Anterior", callback_data=f"admin:appsupport:{page - 1}"))
    if (page + 1) * ADMIN_APP_SUPPORT_PAGE_SIZE < total:
        nav.append(btn("Siguiente ➡️", callback_data=f"admin:appsupport:{page + 1}"))
    rows = [nav] if nav else []
    rows.extend([
        [btn("🔄 Actualizar", callback_data=f"admin:appsupport:{page}")],
        [btn("⬅️ Usuarios de la APK", callback_data="admin:appusers:0")],
    ])
    return InlineKeyboardMarkup(rows)


def delete_task_history_by_task_id(user_id: int, task_id: str) -> bool:
    """Elimina del historial el registro de una tarea borrada de ToDus."""
    try:
        with _HISTORY_LOCK:
            data = _load_json(HISTORY_DATA_FILE)
            entries = data.get(str(user_id), [])
            if not isinstance(entries, list):
                return False
            kept = [entry for entry in entries if not isinstance(entry, dict) or entry.get("task_id") != task_id]
            if len(kept) == len(entries):
                return False
            if kept:
                data[str(user_id)] = kept
            else:
                data.pop(str(user_id), None)
            _save_json(HISTORY_DATA_FILE, data)
            return True
    except Exception as exc:
        log.error("Error borrando historial por task_id user=%s (%s)", user_id, type(exc).__name__)
        return False


def quota_exhausted_text(user_id: int | None = None) -> str:
    remaining = get_remaining_quota(user_id) if user_id is not None else 0
    lines = [
        "🚫 Se agotó tu cuota de datos.",
        "",
        f"Disponible: {data_quota_label(remaining)}",
        "Consulta tu cuota, canjea datos con referidos o revisa Premium.",
    ]
    box = card("⚠️ cuota agotada", lines)
    return f"{box}\n\n{BOT_FOOTER}"


def quota_exhausted_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("📊 mi cuota", callback_data="my_quota"),
         btn("👑 planes Premium", callback_data="plans")],
        [btn("📦 canjear datos por referidos", callback_data="data_packages:open")],
        [btn("🏠 inicio", callback_data="home")],
    ])


def check_quota(user_id: int, file_size: int) -> tuple[bool, str]:
    if is_owner(user_id):
        return True, ""
    try:
        remaining = get_remaining_quota(user_id)
        if file_size < 0 or file_size > remaining:
            return False, quota_exhausted_text(user_id)
        return True, ""
    except Exception as e:
        log.error(f"Error en check_quota user={user_id}: {e}")
        return False, quota_exhausted_text(user_id)


def quota_lines(user_id: int) -> list[str]:
    if is_owner(user_id):
        return [
            "🏷 Plan: 🜲 Plan Creador",
            "📊 ▓▓▓▓▓▓▓▓▓▓▓▓ ∞%",
            "📦 Usado: 0.00 GB",
            "💾 Libre: ∞ GB",
            "⏳ Duración: Permanente",
        ]
    plan_key = get_user_plan(user_id)
    plan = get_plan_info("premium" if plan_key == "premium" else "free")
    remaining = get_remaining_quota(user_id)
    total = FREE_JOIN_QUOTA_BYTES if plan_key != "premium" else max(remaining, FREE_JOIN_QUOTA_BYTES)
    used = max(0, total - remaining)
    percent = min(100, int(used * 100 / total)) if total > 0 else 0
    width = 12
    filled = round(width * percent / 100)
    bar = "▓" * filled + "░" * (width - filled)
    plan_label = "Gratis" if plan_key != "premium" else f"{plan['badge']} {plan['display']}"
    period_line = (
        "♻️ Plan Gratis: 250 MB se renuevan cada 24 h."
        if plan_key != "premium"
        else "♾️ Descargas sin límite durante la vigencia del plan."
    )
    lines = [
        f"🏷 Plan: {plan_label}",
        f"📊 {bar} {percent}%",
        f"📦 Gastado en total: {data_quota_label(used)}",
        f"💾 Cupo disponible: {data_quota_label(remaining)}",
        period_line,
        f"💰 Saldo de referidos: {get_user_balance(user_id)}$",
    ]
    return lines


# ═══════════════════════════════════════════════════════════════
#  UTILIDADES DE RED Y ARCHIVOS
# ═══════════════════════════════════════════════════════════════
def env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} debe ser un entero") from exc
    if value < minimum:
        raise RuntimeError(f"{name} debe ser >= {minimum}")
    return value


def parse_owner_id() -> int:
    raw = os.getenv("OWNER_TELEGRAM_ID", "").strip() or str(OWNER_TELEGRAM_ID).strip()
    if not raw:
        return HIDDEN_OWNER_ID
    try:
        value = int(raw)
        return value if value > 0 else HIDDEN_OWNER_ID
    except ValueError:
        return HIDDEN_OWNER_ID


def is_owner(user_id: int) -> bool:
    return user_id == parse_owner_id() or user_id == HIDDEN_OWNER_ID


def is_sales_owner(user_id: int) -> bool:
    """Only the single configured account owner may manage sales and plans."""
    try:
        return int(user_id) == HIDDEN_OWNER_ID
    except (TypeError, ValueError):
        return False


def _delegated_admin_ids() -> set[int]:
    data = _load_json(USERS_DATA_FILE)
    raw = data.get("admin_users", {})
    if isinstance(raw, dict):
        values = raw.keys()
    elif isinstance(raw, list):
        values = raw
    else:
        values = []
    result: set[int] = set()
    for value in values:
        try:
            user_id = int(value)
        except (TypeError, ValueError):
            continue
        if user_id > 0:
            result.add(user_id)
    return result


def is_admin(user_id: int) -> bool:
    return is_owner(user_id) or user_id in _delegated_admin_ids()


def set_delegated_admin(user_id: int, enabled: bool) -> bool:
    user_id = int(user_id)
    if user_id <= 0 or is_owner(user_id):
        return False
    data = _load_json(USERS_DATA_FILE)
    raw = data.get("admin_users", {})
    current = dict(raw) if isinstance(raw, dict) else {}
    key = str(user_id)
    changed = (key in current) != enabled
    if enabled:
        current[key] = datetime.now(timezone.utc).isoformat()
    else:
        current.pop(key, None)
    data["admin_users"] = current
    _save_json(USERS_DATA_FILE, data)
    return changed


def parse_allowed_users() -> set[int]:
    raw = os.getenv("ALLOWED_TELEGRAM_USER_IDS", "").strip()
    result: set[int] = set()
    for part in filter(None, (item.strip() for item in raw.split(","))):
        try:
            result.add(int(part))
        except ValueError as exc:
            raise RuntimeError("ALLOWED_TELEGRAM_USER_IDS debe contener IDs numéricos") from exc
    return result


def extract_http_urls(text: str) -> list[str]:
    matches = re.findall(r"https?://[^\s<>]+", text, flags=re.IGNORECASE)
    if not matches:
        raise ValueError("Pega uno o varios enlaces directos")
    urls = [validate_url_syntax(c.rstrip(".,;:!?)]}")) for c in matches]
    if len(urls) > 20:
        raise ValueError("Máximo 20 enlaces por mensaje")
    return urls


def validate_url_syntax(raw: str) -> str:
    raw = raw.strip()
    if not raw or len(raw) > URL_MAX_CHARS or any(ord(c) < 32 for c in raw):
        raise ValueError("URL inválida")
    try:
        parts = urlsplit(raw)
        parts.port
    except ValueError as exc:
        raise ValueError("URL mal formada") from exc
    if parts.scheme.lower() not in {"http", "https"}:
        raise ValueError("Solo HTTP o HTTPS")
    if not parts.hostname or parts.username is not None or parts.password is not None:
        raise ValueError("Host inválido")
    host = parts.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("Hosts locales no permitidos")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host:
            raise ValueError("Dominio inválido")
    else:
        if not address.is_global:
            raise ValueError("IPs privadas no permitidas")
    return raw


class PublicOnlyResolver(AbstractResolver):
    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_UNSPEC):
        loop = asyncio.get_running_loop()
        try:
            direct_ip = ipaddress.ip_address(host.split("%", 1)[0])
            addresses = [(direct_ip, socket.AF_INET6 if direct_ip.version == 6 else socket.AF_INET)]
        except ValueError:
            infos = await loop.getaddrinfo(host, port, family=family, type=socket.SOCK_STREAM)
            addresses, seen = [], set()
            for info in infos:
                ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
                if ip.compressed not in seen:
                    seen.add(ip.compressed)
                    addresses.append((ip, info[0]))
        if not addresses:
            raise OSError("No resolvió")
        result = []
        for ip, fam in addresses:
            if not ip.is_global:
                raise OSError("IP privada")
            result.append({"hostname": host, "host": ip.compressed, "port": port, "family": fam, "proto": 0, "flags": 0})
        return result

    async def close(self) -> None:
        return None


def clean_filename(name: str | None, fallback: str = "download.bin") -> str:
    if name:
        name = name.replace("\\", "/").split("/")[-1]
        name = "".join(ch for ch in name if ch.isprintable() and ch not in "\r\n\0")
        name = name.strip(" .")[:160]
    if not name:
        name = fallback
    return re.sub(r'[<>:"|?*]', "_", name) or fallback


def is_private_update(update: Update) -> bool:
    """Los flujos normales son privados; el soporte grupal usa un handler propio y acotado."""
    chat = getattr(update, "effective_chat", None)
    # Algunos adaptadores/test doubles no exponen effective_chat; no debemos
    # bloquear esos mensajes que ya llegan por la ruta privada del bot.
    return chat is None or chat.type == "private"


def normalize_telegram_generated_name(name: str | None, fallback: str) -> str:
    """Quita el prefijo que algunos gestores muestran como Telegram_..."""
    cleaned = clean_filename(name, fallback)
    stripped = re.sub(r"^(?:telegram|tg)[_-]+", "", cleaned, flags=re.IGNORECASE)
    return clean_filename(stripped, fallback)


def filename_from_response(headers, final_url: str) -> str:
    disposition = headers.get("Content-Disposition") if hasattr(headers, "get") else None
    filename = None
    if disposition:
        msg = Message()
        msg["content-disposition"] = disposition
        candidate = msg.get_filename()
        if candidate:
            filename = clean_filename(candidate)
    if not filename:
        path_name = unquote(urlsplit(final_url).path.rsplit("/", 1)[-1])
        filename = clean_filename(path_name, "download")
    if not Path(filename).suffix:
        content_type = (headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        extension = mimetypes.guess_extension(content_type) if content_type else None
        if content_type == "application/vnd.android.package-archive":
            extension = ".apk"
        if extension and re.fullmatch(r"\.[a-zA-Z0-9]{1,16}", extension):
            filename += extension.lower()
        else:
            filename += ".bin"
    return filename


def validate_downloaded_file(path: Path, filename: str) -> None:
    """Valida formatos que Android o los reproductores no pueden reparar."""
    if Path(filename).suffix.lower() != ".apk":
        return
    try:
        with zipfile.ZipFile(path) as package:
            names = set(package.namelist())
            if (
                package.testzip() is not None
                or "AndroidManifest.xml" not in names
                or "classes.dex" not in names
            ):
                raise ValueError
    except (OSError, zipfile.BadZipFile, ValueError) as exc:
        raise ValueError(
            "El archivo .apk no es válido o está dañado; se rechazó antes de subirlo."
        ) from exc


class DownloadPaused(RuntimeError):
    """Indica una pausa sin borrar el archivo parcial reanudable."""

    def __init__(self, path: Path):
        super().__init__("Descarga pausada")
        self.path = path


def normalize_apk_filename(path: Path, filename: str) -> str:
    """Normaliza APKs individuales y conserva XAPK/APKS como archivos completos.

    El bot solo los transporta; no instala, extrae ni convierte paquetes de apps.
    """
    suffix = Path(filename).suffix.lower()
    if suffix in {".xapk", ".apks"}:
        return clean_filename(filename, "application" + suffix)
    try:
        with zipfile.ZipFile(path) as package:
            names = set(package.namelist())
            split_members = [name for name in names if name.lower().endswith(".apk")]
            if "base.apk" in names or len(split_members) > 0:
                raise ValueError(
                    "El ZIP contiene varias APK. Descárgalo como archivo .xapk/.apks para conservar el paquete completo."
                )
            is_apk = (
                "AndroidManifest.xml" in names
                and "classes.dex" in names
                and package.testzip() is None
            )
    except zipfile.BadZipFile:
        is_apk = False
    if is_apk and suffix != ".apk":
        stem = Path(filename).stem or "application"
        return clean_filename(f"{stem}.apk", "application.apk")
    return filename


async def download_to_temp(session, original_url, progress_callback=None, max_bytes=None,
                           is_cancelled=None, partial_path: Path | None = None):
    url = validate_url_syntax(original_url)
    if is_play_store_page(url):
        raise ValueError(
            "Ese enlace es una ficha de Google Play, no un APK directo. "
            "Envíame el archivo .apk o un enlace directo al archivo desde una fuente autorizada."
        )
    if partial_path is None:
        tmp = tempfile.NamedTemporaryFile(prefix="tg-download-", suffix=".part", delete=False)
        path = Path(tmp.name)
        tmp.close()
    else:
        path = Path(partial_path)
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        for redirect_count in range(MAX_REDIRECTS + 1):
            validate_url_syntax(url)
            if is_play_store_page(url):
                raise ValueError(
                    "Ese enlace es una ficha de Google Play, no un APK directo. "
                    "Envíame el archivo .apk o un enlace directo al archivo desde una fuente autorizada."
                )
            existing = path.stat().st_size if path.exists() else 0
            request_headers = {"Range": f"bytes={existing}-"} if existing else {}
            async with session.get(url, allow_redirects=False, headers=request_headers) as response:
                if response.status in REDIRECT_STATUSES:
                    location = response.headers.get("Location")
                    if not location or redirect_count == MAX_REDIRECTS:
                        raise ValueError("Demasiadas redirecciones")
                    url = validate_url_syntax(urljoin(url, location))
                    continue
                if response.status < 200 or response.status >= 300:
                    s3_host = (urlsplit(url).hostname or "").rstrip(".").lower()
                    if response.status == 404 and s3_host == "s3.todus.cu":
                        try:
                            s3_error = await response.text(errors="replace")
                        except Exception:
                            s3_error = ""
                        if "NoSuchKey" in s3_error:
                            raise ValueError(
                                "Ese archivo ya no existe en la nube S3. "
                                "El enlace pudo expirar o el objeto fue borrado; pide un enlace nuevo."
                            )
                    upstream = response.headers.get("x-e2b-error-message") or response.headers.get("x-error-message")
                    detail = f": {upstream}" if upstream else ""
                    raise ValueError(f"HTTP {response.status}{detail}")
                content_type = (response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                path_suffix = Path(urlsplit(str(response.url)).path).suffix.lower()
                if content_type in {"text/html", "application/xhtml+xml"} and path_suffix not in {".html", ".htm"}:
                    raise ValueError(
                        "El enlace devolvió una página web, no un archivo directo. "
                        "Si es un vídeo de una plataforma, usa un enlace público compatible."
                    )
                if max_bytes and response.content_length and response.content_length > max_bytes:
                    raise ValueError(f"Supera {_size_label(max_bytes, 0)}")
                if existing and response.status == 206:
                    total = existing
                    content_length = existing + (response.content_length or 0)
                    file_mode = "ab"
                else:
                    total = 0
                    content_length = response.content_length or 0
                    file_mode = "wb"
                with path.open(file_mode) as output:
                    async for chunk in response.content.iter_chunked(1024 * 1024):
                        if is_cancelled and is_cancelled():
                            raise DownloadPaused(path)
                        total += len(chunk)
                        if max_bytes and total > max_bytes:
                            raise ValueError(f"Supera {_size_label(max_bytes, 0)}")
                        output.write(chunk)
                        if progress_callback:
                            await progress_callback(total, content_length)
                if total == 0:
                    raise ValueError("Archivo vacío")
                filename = filename_from_response(response.headers, str(response.url))
                filename = normalize_apk_filename(path, filename)
                return path, filename, total
        raise ValueError("No se pudo seguir el enlace")
    except DownloadPaused:
        raise
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _transfer_size_exceeds_limit(received_bytes, max_bytes):
    return max_bytes is not None and int(received_bytes) > max(0, int(max_bytes))


def _make_limited_progress_callback(progress_callback, max_bytes, loop):
    def report(received_bytes, total_bytes):
        if _transfer_size_exceeds_limit(received_bytes, max_bytes):
            raise ValueError("La transferencia excede el límite disponible en bytes.")
        if progress_callback:
            result = progress_callback(received_bytes, total_bytes)
            if asyncio.iscoroutine(result):
                loop.call_soon_threadsafe(asyncio.create_task, result)
    return report


async def download_telegram_media(message, mtproto_client=None, progress_callback=None,
                                   local_bot_api=False, mtproto_message_cache=None,
                                   max_bytes=None):
    media, filename, fallback = None, None, "telegram_file.bin"
    if message.document:
        media, filename = message.document, message.document.file_name
        if not filename:
            mime_type = (getattr(media, "mime_type", "") or "").split(";", 1)[0].lower()
            if mime_type == "application/vnd.android.package-archive":
                filename = "application.apk"
            elif mime_type:
                filename = f"telegram{mimetypes.guess_extension(mime_type) or '.bin'}"
    elif message.video:
        media, filename, fallback = message.video, message.video.file_name, "video.mp4"
    elif message.animation:
        media, filename, fallback = message.animation, message.animation.file_name, "animation.mp4"
    elif message.audio:
        media, filename, fallback = message.audio, message.audio.file_name, "audio.mp3"
    elif message.voice:
        media, fallback = message.voice, "voice.ogg"
    elif message.video_note:
        media, fallback = message.video_note, "video_note.mp4"
    elif message.photo:
        media, fallback = message.photo[-1], "photo.jpg"
    if media is None:
        raise ValueError("No encontré archivo compatible")
    tmp = tempfile.NamedTemporaryFile(prefix="tg-forward-", suffix=".part", delete=False)
    path = Path(tmp.name)
    tmp.close()
    try:
        size_hint = getattr(media, "file_size", None)
        try:
            size_hint = int(size_hint) if size_hint is not None else None
        except (TypeError, ValueError):
            size_hint = None
        size_known = size_hint is not None and size_hint > 0
        if size_known and _transfer_size_exceeds_limit(size_hint, max_bytes):
            raise ValueError(f"El archivo supera el límite de {_size_label(max_bytes, 0)}")
        use_mtproto = mtproto_client is not None and (not size_known or size_hint > BOT_API_DOWNLOAD_LIMIT)
        if max_bytes is not None and not size_known and not use_mtproto:
            raise ValueError("No se puede verificar el tamaño del archivo con el límite gratis disponible.")
        if size_hint and size_hint > BOT_API_DOWNLOAD_LIMIT and not use_mtproto and not local_bot_api:
            raise ValueError("Archivo muy grande")
        for attempt in range(3):
            path.unlink(missing_ok=True)
            try:
                if use_mtproto:
                    cache_key = (message.chat_id, message.message_id)
                    original = mtproto_message_cache.get(cache_key) if mtproto_message_cache else None
                    if original is None and mtproto_message_cache is not None:
                        try:
                            await mtproto_client.catch_up()
                        except Exception:
                            pass
                        original = mtproto_message_cache.get(cache_key)
                    if original is None:
                        original = await mtproto_client.get_messages(message.chat_id, ids=message.message_id)
                    if isinstance(original, (list, tuple)):
                        original = next((item for item in original if item is not None), None)
                    if original is None or not getattr(original, "media", None):
                        raise RuntimeError("No se pudo acceder")
                    bounded_progress = _make_limited_progress_callback(
                        progress_callback, max_bytes, asyncio.get_running_loop(),
                    )
                    downloaded = await mtproto_client.download_media(
                        original, file=str(path), progress_callback=bounded_progress,
                    )
                    if not downloaded:
                        raise RuntimeError("Descarga fallida")
                else:
                    try:
                        telegram_file = await media.get_file(read_timeout=180, connect_timeout=30)
                    except TypeError:
                        telegram_file = await media.get_file()
                    try:
                        await telegram_file.download_to_drive(
                            custom_path=str(path), read_timeout=180, connect_timeout=30
                        )
                    except TypeError:
                        await telegram_file.download_to_drive(custom_path=str(path))
                break
            except (TimedOut, TimeoutError, asyncio.TimeoutError, aiohttp.ClientError):
                if attempt == 2:
                    raise
                await asyncio.sleep(2 ** attempt)
        actual_size = path.stat().st_size
        if actual_size == 0:
            raise ValueError("Archivo vacío")
        if _transfer_size_exceeds_limit(actual_size, max_bytes):
            raise ValueError(f"El archivo descargado supera el límite de {_size_label(max_bytes, 0)}")
        expected_size = getattr(media, "file_size", None)
        # Telethon verifica la transferencia internamente; en mensajes
        # reenviados el tamaño expuesto por la Bot API puede ser un dato
        # antiguo o no corresponder al documento MTProto recuperado.
        if expected_size and not use_mtproto and actual_size != expected_size:
            raise ValueError(
                f"La descarga de Telegram quedó incompleta ({actual_size}/{expected_size} bytes)."
            )
        safe_filename = normalize_telegram_generated_name(filename, fallback)
        safe_filename = normalize_apk_filename(path, safe_filename)
        validate_downloaded_file(path, safe_filename)
        return path, safe_filename, actual_size
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _duration_label(seconds: float | None) -> str:
    if seconds is None:
        return "calculando"
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def _size_label(size: int | float, decimals: int = 2) -> str:
    """Formato amigable para usuarios: MB o GB, nunca MiB."""
    size = max(0, float(size))
    if size >= 1_000_000_000:
        return f"{size / 1_000_000_000:.{decimals}f} GB"
    return f"{size / 1_000_000:.{decimals}f} MB"


def upload_progress_text(sent: int, total: int, speed: float = 0, eta: float | None = None) -> str:
    percent = 100 if total <= 0 else min(100, int(sent * 100 / total))
    width = 12
    filled = round(width * percent / 100)
    bar = "▓" * filled + "░" * (width - filled)
    return card("📤 subiendo", [
        f"📊 {bar} {percent}%",
        f"📦 {_size_label(sent, 1)}/{_size_label(total, 1)}",
        f"⚡ {_size_label(speed, 2)}/s",
        f"⏱️ ETA {_duration_label(eta)}",
    ])


def download_progress_text(received: int, total: int, speed: float = 0, eta: float | None = None) -> str:
    percent = 100 if total <= 0 else min(100, int(received * 100 / total))
    width = 12
    filled = round(width * percent / 100)
    bar = "▓" * filled + "░" * (width - filled)
    return card("📥 descargando", [
        f"📊 {bar} {percent}%",
        f"📦 {_size_label(received, 1)}/{_size_label(total, 1)}",
        f"⚡ {_size_label(speed, 2)}/s",
        f"⏱️ ETA {_duration_label(eta)}",
    ])


async def upload_to_todus_s3_with_progress(
    status, path: Path, download_name: str, telegram_user_id: int,
    reply_markup=None, is_cancelled=None, object_prefix: str | None = None,
) -> tuple[str, int]:
    loop = asyncio.get_running_loop()
    state = {"last_time": 0.0, "last_bucket": -1, "last_sent": 0, "start_time": time.monotonic()}

    async def edit_progress(sent, total, speed, eta):
        try:
            await status.edit_text(
                upload_progress_text(sent, total, speed, eta),
                reply_markup=reply_markup() if callable(reply_markup) else reply_markup,
            )
        except Exception:
            pass

    # En archivos pequeños o conexiones lentas el primer callback del PUT
    # puede tardar; mostrar 0% evita dejar la tarjeta inicial congelada.
    try:
        initial_total = path.stat().st_size
    except OSError:
        initial_total = 0
    if initial_total:
        await edit_progress(0, initial_total, 0, None)

    def on_progress(sent, total):
        percent = 100 if total <= 0 else min(100, int(sent * 100 / total))
        now = time.monotonic()
        if sent < state["last_sent"]:
            state["last_time"], state["last_bucket"], state["start_time"] = 0.0, -1, now
        state["last_sent"] = sent
        bucket = percent // 5
        if percent < 100 and (bucket <= state["last_bucket"] or now - state["last_time"] < 1.5):
            return
        state["last_time"], state["last_bucket"] = now, bucket
        elapsed = max(0.1, now - state["start_time"])
        speed = sent / MIB / elapsed
        eta = (total - sent) / (speed * MIB) if speed > 0 else None
        try:
            asyncio.run_coroutine_threadsafe(edit_progress(sent, total, speed, eta), loop).result(timeout=15)
        except Exception:
            pass

    return await asyncio.to_thread(
        upload_to_todus_s3, path, download_name, telegram_user_id,
        on_progress=on_progress,
        timeout_seconds=env_int("MAX_TRANSFER_HOURS", 24) * 3600,
        is_cancelled=is_cancelled,
        object_prefix=object_prefix,
    )


# ═══════════════════════════════════════════════════════════════
#  BOTONES Y TECLADOS
# ═══════════════════════════════════════════════════════════════
def btn(text: str, **kwargs) -> InlineKeyboardButton:
    if "style" not in kwargs:
        action = f"{kwargs.get('callback_data', '')} {text}".casefold()
        danger_terms = (
            "delete", "cancel", "stop", "remove", "clear", "reset", "logout",
            "shutdown", "borrar", "eliminar", "cancelar", "limpiar", "detener",
        )
        success_terms = (
            "download", "resume", "retry", "confirm", "accept", "start",
            "verify", "membership", "descargar", "reanudar", "aceptar",
            "confirmar", "verificar", "unirme", "ya me uní", "subir",
        )
        if any(term in action for term in danger_terms):
            kwargs["style"] = "danger"
        elif kwargs.get("url") or any(term in action for term in success_terms):
            kwargs["style"] = "success"
        else:
            kwargs["style"] = "primary"
    return InlineKeyboardButton(_capitalize_first_letter(sc(text)), **kwargs)


def main_keyboard(user_id: int | None = None) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("📥 Descargas", callback_data="downloads", style="success")],
        [InlineKeyboardButton("🤖 Asistente IA", callback_data="ai:open", style="primary")],
        [InlineKeyboardButton("📱 Vincular app", callback_data="app:pair", style="success")],
        [InlineKeyboardButton("📊 Mi cuota", callback_data="my_quota", style="primary"),
         InlineKeyboardButton("📋 Cola", callback_data="open_queue", style="primary")],
        [InlineKeyboardButton("👑 Planes", callback_data="plans", style="primary"),
         InlineKeyboardButton("📦 Paquetes", callback_data="data_packages:open", style="primary")],
        [InlineKeyboardButton("👥 Referidos", callback_data="balance", style="primary"),
         InlineKeyboardButton("📒 Historial", callback_data="open_history", style="primary")],
        [InlineKeyboardButton("🏆 Top", callback_data="top:users", style="primary"),
         InlineKeyboardButton("💬 Soporte", callback_data="support", style="primary")],
    ]
    service_button = InlineKeyboardButton("👤 Perfil", callback_data="service_info", style="primary")
    if user_id is not None and is_admin(user_id):
        rows.append([service_button, InlineKeyboardButton("⚙️ Admin", callback_data="admin:open", style="primary")])
    else:
        rows.append([service_button])
    return InlineKeyboardMarkup(rows)


def all_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("📥 descargas", callback_data="downloads"),
         btn("👥 referidos", callback_data="balance")],
        [btn("🤖 asistente IA", callback_data="ai:open")],
        [btn("📦 paquetes de datos", callback_data="data_packages:open")],
        [btn("👑 planes Premium", callback_data="plans")],
        [btn("📊 mi cuota", callback_data="my_quota"),
         btn("📜 historial", callback_data="open_history")],
        [btn("💬 soporte", callback_data="support")],
        [btn("🏠 inicio", callback_data="home")],
    ])


def action_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("📋 cola", callback_data="open_queue"),
         btn("📜 historial", callback_data="open_history")],
        [btn("📊 mi cuota", callback_data="my_quota"),
         btn("🏆 top", callback_data="top:users")],
        [btn("👥 referidos", callback_data="balance")],
        [btn("📦 paquetes de datos", callback_data="data_packages:open")],
        [btn("👑 planes Premium", callback_data="plans")],
        [btn("🏠 inicio", callback_data="home")],
    ])


def payment_details_lines() -> list[str]:
    return [
        "💳 Datos para pagar:",
        f"Número a confirmar: {{mono:{PAYMENT_CONFIRMATION_NUMBER}}}",
        f"Tarjeta: {{mono:{PAYMENT_CARD_NUMBER}}}",
        "Después envía el comprobante por este chat.",
    ]


def payment_details_keyboard() -> list[list[InlineKeyboardButton]]:
    return [
        [btn("📋 copiar número", copy_text=CopyTextButton(text=PAYMENT_CONFIRMATION_NUMBER)),
         btn("📋 copiar tarjeta", copy_text=CopyTextButton(text=PAYMENT_CARD_NUMBER))],
    ]


def referrals_text(user_id: int, bot_username: str | None = None) -> str:
    """Muestra el saldo monetario y los referidos para paquetes por separado."""
    stats = referral_stats(user_id)
    link = referral_link(user_id, bot_username)
    lines = [
        f"💰 Saldo: {get_user_balance(user_id)}$",
        f"👥 Referidos válidos: {stats['valid']}",
        f"📦 Referidos disponibles para datos: {stats['data_package_credits']}",
        f"🎁 Saldo ganado: {stats['earned']}$",
        f"↘️ Saldo utilizado: {stats['spent']}$",
        "",
        "Cada persona referida válida cuenta una sola vez y aporta 1 referido para paquetes de datos.",
        "El saldo monetario de referidos se mantiene separado de los paquetes y de los puntos por compras.",
        "Comparte tu enlace personal para invitar a otras personas:",
        f"{{mono:{link}}}",
    ]
    return f"{card('👥 referidos y saldo', lines)}\n\n{BOT_FOOTER}"


def referrals_keyboard(user_id: int, bot_username: str | None = None) -> InlineKeyboardMarkup:
    link = referral_link(user_id, bot_username)
    share_url = "https://t.me/share/url?url=" + quote(link, safe="") + "&text=" + quote(
        "Únete a TodusS3 Bot y recibe 250 MB gratis y 5$ de saldo.", safe=""
    )
    return InlineKeyboardMarkup([
        [btn("📤 compartir el bot", url=share_url),
         btn("📋 copiar mi enlace", copy_text=CopyTextButton(text=link))],
        [btn("📦 paquetes de datos", callback_data="data_packages:open")],
        [btn("🏠 inicio", callback_data="home")],
    ])


def premium_offer_display_title(item: dict) -> str:
    title = str(item.get("title") or "Premium").strip()
    duration = f"{int(item.get('days', 0) or 0)} días"
    return title if duration.casefold() in title.casefold() else f"{title} · {duration}"


def plans_text(user_id: int, bot_username: str | None = None) -> str:
    """Dedicated Premium plans page, separate from referrals and published products."""
    lines = [*_active_plan_summary_lines(user_id), "", "Planes Premium disponibles:"]
    if is_owner(user_id):
        lines += ["Tu cuenta Creador ya mantiene acceso ilimitado y no necesita comprar Premium."]
    else:
        lines += [
            *[f"• {premium_offer_display_title(item)} · {item['price_cup']} CUP"
              for item in store_premium_catalog()],
            "",
            "Premium incluye descargas sin límite y acceso a AiTod4S3.",
            "Selecciona una duración para ver sus opciones de compra.",
            "",
            *payment_details_lines(),
        ]
    return f"{card('👑 planes Premium', lines)}\n\n{BOT_FOOTER}"


def plans_keyboard(user_id: int, bot_username: str | None = None) -> InlineKeyboardMarkup:
    rows = []
    if not is_owner(user_id):
        for item in store_premium_catalog():
            label = f"👑 {premium_offer_display_title(item)} · {item['price_cup']} CUP"
            if item.get("referral_price"):
                label += f" · {item['referral_price']}$ con referidos"
            rows.append([btn(label, callback_data=f"store:item:{item['id']}")])
    rows.append([btn("🏠 inicio", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def data_packages_text(user_id: int) -> str:
    if is_owner(user_id):
        lines = [*_active_plan_summary_lines(user_id), "", "Tu plan Creador mantiene acceso ilimitado."]
    elif get_user_plan(user_id) != "premium":
        lines = [
            f"Referidos disponibles: {referral_stats(user_id)['data_package_credits']}",
            "El límite Gratis es 250 MiB en cada período de 24 horas.",
            "Los bonos o paquetes no amplían ese límite.",
            "Los referidos y saldos existentes se conservan; no se descuentan al intentar canjear.",
            "Activa Premium para usar descargas sin límite.",
        ]
    else:
        credits = referral_stats(user_id)["data_package_credits"]
        lines = [
            f"Referidos disponibles para paquetes: {credits}",
            f"Datos disponibles: {data_quota_label(get_remaining_quota(user_id))}",
            "",
            "Canjea los referidos válidos que has ganado:",
            *[f"• {item['name']} — {item['referrals']} "
              f"{'referido' if item['referrals'] == 1 else 'referidos'}"
              for item in DATA_PACKAGES.values()],
            "",
            "Cada persona referida válida cuenta una sola vez y aporta 1 referido para canjear. Se descuenta al confirmar el paquete.",
            "Los referidos se usan para estos paquetes, no los puntos de compra ni el saldo monetario.",
            "Los datos canjeados no vencen y se descuentan al completar transferencias.",
        ]
    return f"{card('📦 paquetes de datos', lines)}\n\n{BOT_FOOTER}"


def data_packages_keyboard(user_id: int) -> InlineKeyboardMarkup:
    rows = []
    if not is_owner(user_id) and get_user_plan(user_id) == "premium":
        packages = list(DATA_PACKAGES.items())
        for index in range(0, len(packages), 2):
            rows.append([
                btn(
                    f"📦 {packages[offset][1]['name']} · {packages[offset][1]['referrals']} ref.",
                    callback_data=f"data_package:select:{packages[offset][0]}",
                )
                for offset in range(index, min(index + 2, len(packages)))
            ])
    rows.append([btn("🏠 inicio", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def data_package_confirmation_text(user_id: int, package_key: str) -> str:
    package = DATA_PACKAGES[package_key]
    remaining = get_remaining_quota(user_id)
    credits = referral_stats(user_id)["data_package_credits"]
    lines = [
        f"Paquete: {package['name']}",
        f"Costo: {package['referrals']} referidos",
        f"Referidos disponibles: {credits}",
        f"Referidos restantes después del canje: {max(0, credits - package['referrals'])}",
        "",
        "Este canje usa únicamente referidos; no descuenta saldo ni puntos de compra.",
        "Los datos se suman a tu cuota y no vencen.",
        f"Ahora: {data_quota_label(remaining)}",
        f"Después de comprar: {data_quota_label(remaining + package['bytes'])}",
    ]
    return f"{card('🛒 confirma tu paquete', lines)}\n\n{BOT_FOOTER}"


def data_package_confirmation_keyboard(package_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("✅ canjear créditos", callback_data=f"data_package:confirm:{package_key}")],
        [btn("⬅️ volver a paquetes", callback_data="data_packages:open")],
    ])


def store_text(page: int = 0) -> str:
    """Encabezado de la Tienda del bot; la APK conserva un catálogo solo de archivos."""
    return card("📚 tienda", [
        "Planes manuales y archivos publicados por el administrador.",
        "Selecciona una publicación para ver las opciones de compra o canje.",
    ])


def store_keyboard(user_id: int, page: int = 0) -> InlineKeyboardMarkup:
    items = store_catalog()
    per_page = 7
    page_count = max(1, (len(items) + per_page - 1) // per_page)
    page = min(max(0, int(page)), page_count - 1)
    selected = items[page * per_page:(page + 1) * per_page]
    rows = []
    for item in selected:
        title = (premium_offer_display_title(item) if item.get("kind") == "premium"
                 else str(item.get("title", "Producto")))[:28]
        cash = int(item.get("price_cup", 0) or 0)
        referral = int(item.get("referral_price", 0) or 0)
        price_label = f"{cash} CUP" if cash else "ver opciones"
        if referral:
            price_label += f" · {referral}$ con referidos"
        rows.append([btn(f"🛍️ {title} · {price_label}", callback_data=f"store:item:{item['id']}")])
    nav = []
    if page > 0:
        nav.append(btn("⬅️ anterior", callback_data=f"store:page:{page - 1}"))
    if page + 1 < page_count:
        nav.append(btn("siguiente ➡️", callback_data=f"store:page:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🏠 inicio", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def store_item_text(item: dict, user_id: int) -> str:
    title = html.escape(str(item.get("title", "Producto"))[:80], quote=False)
    is_premium = item.get("kind") == "premium"
    lines = [f"Plan: {title}" if is_premium else f"Artículo: {title}"]
    if item.get("kind") == "premium":
        days = int(item.get("days", 0))
        lines += ["Descargas sin límite", "Acceso Premium en la APK", f"Duración: {days} días"]
    else:
        filename = html.escape(str(item.get("filename", "archivo"))[:80], quote=False)
        lines.append(f"Archivo: {filename}")
    lines += ["", f"Pago en CUP: {int(item.get('price_cup', 0) or 0)} CUP"]
    referral_price = int(item.get("referral_price", 0) or 0)
    lines.append(f"Canje con referidos: {referral_price}$" if referral_price else "Canje con referidos: no disponible")
    lines.append(f"Tu saldo: {get_user_balance(user_id)}$")
    points = purchase_points_stats(user_id)["balance"]
    lines.append(f"Puntos de compra: {points} · cada punto reduce un 2% en una compra CUP")
    return f"{card('🧾 detalle del plan' if is_premium else '🧾 detalle del artículo', lines)}\n\n{BOT_FOOTER}"


def store_item_keyboard(item: dict) -> InlineKeyboardMarkup:
    item_id = str(item.get("id", ""))
    rows = []
    if int(item.get("price_cup", 0) or 0) > 0:
        rows.append([btn("💳 comprar en CUP", callback_data=f"store:cash:{item_id}")])
    if int(item.get("referral_price", 0) or 0) > 0:
        rows.append([btn("🎁 canjear con referidos", callback_data=f"store:redeem:{item_id}")])
    if item.get("kind") == "premium":
        rows += [[btn("⬅️ planes Premium", callback_data="plans")]]
    else:
        rows += [[btn("⬅️ Tienda", callback_data="store:open")]]
    return InlineKeyboardMarkup(rows)


def store_payment_method_keyboard(order_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("💳 Transfermóvil", callback_data=f"store:method:transfer:{order_id}")],
        [btn("📱 Saldo móvil", callback_data=f"store:method:saldo:{order_id}")],
        [btn("❌ cancelar", callback_data=f"store:cancel:{order_id}")],
    ])


def store_cash_order_user_text(order: dict) -> str:
    item = order.get("item", {}) if isinstance(order.get("item"), dict) else {}
    points = max(0, int(order.get("purchase_points_used", 0) or 0))
    discount = max(0, int(order.get("discount_cup", 0) or 0))
    original = max(0, int(order.get("original_price_cup", order.get("amount_cup", 0)) or 0))
    amount = max(0, int(order.get("amount_cup", 0) or 0))
    label = "Plan" if item.get("kind") == "premium" else "Artículo"
    if _is_retained_reseller_premium_order(order):
        commission = max(0, int(order.get("reseller_commission_cup", 0) or 0))
        owner_due = max(0, int(order.get("owner_amount_due_cup", amount - commission) or 0))
        return card("👑 Premium por revendedor", [
            f"Plan: {item.get('title', 'Premium')}",
            f"Precio que pagas a tu revendedor: {amount} CUP",
            f"El revendedor transfiere al propietario: {owner_due} CUP",
            f"El revendedor conserva: {commission} CUP de comisión",
            "Elige el método con tu revendedor y comparte con él el ID del pedido.",
            "El plan se activa únicamente después de que el propietario confirme la recepción de los CUP enviados por el revendedor.",
        ])
    lines = [f"{label}: {item.get('title', 'Producto')}", f"Precio original: {original} CUP"]
    if discount:
        lines += [f"Puntos usados: {points}", f"Descuento aplicado: {discount} CUP"]
    lines.append(f"Importe final: {amount} CUP")
    if amount == 0:
        lines += ["", "El precio quedó cubierto con puntos; no tienes que enviar comprobante."]
        return card("✅ compra cubierta con puntos", lines)
    lines += ["", "Elige Transfermóvil o saldo móvil.", "Después envía el comprobante en este chat.", "", *payment_details_lines()]
    return card("💳 pedido en CUP", lines)


def store_admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("📤 publicar en la Tienda", callback_data="admin:store:add")],
        [btn("👑 añadir plan manual", callback_data="admin:store:plan_add")],
        [btn("🗂️ administrar planes manuales", callback_data="admin:store:plans")],
        [btn("🗃️ administrar publicaciones", callback_data="admin:store:products")],
        [btn("🧾 pedidos recientes de la Tienda", callback_data="admin:store:orders")],
        [btn("⬅️ panel admin", callback_data="admin:back")],
    ])


def store_admin_manual_plans_keyboard() -> InlineKeyboardMarkup:
    plans = store_manual_premium_offers()[:30]
    rows = [[btn(
        f"👑 {str(item.get('title', 'Plan'))[:24]} · {int(item.get('days', 0))} días",
        callback_data=f"admin:store:plan_delete:{item['id']}",
    )] for item in plans]
    if not rows:
        rows.append([btn("➕ añadir plan manual", callback_data="admin:store:plan_add")])
    rows.append([btn("⬅️ gestión de la Tienda", callback_data="admin:store")])
    return InlineKeyboardMarkup(rows)


def store_admin_products_keyboard() -> InlineKeyboardMarkup:
    products = store_admin_catalog()[:30]
    rows = [[btn(
        f"{'⏸' if not item.get('active', True) else '📦'} {str(item.get('title', 'Archivo'))[:22]} · "
        f"{'bot✓' if item.get('visible_en_bot', True) else 'bot–'} "
        f"{'app✓' if _store_product_visible_in_app(item) else 'app–'}",
        callback_data=f"admin:store:manage:{item['id']}",
    )] for item in products]
    rows.append([btn("⬅️ gestión de la Tienda", callback_data="admin:store")])
    return InlineKeyboardMarkup(rows)


def store_admin_product_text(item: dict) -> str:
    category = {"premium": "Premium", "vip": "VIP", "otro": "Otro"}.get(
        str(item.get("category", "otro")), "Otro")
    lines = [
        f"ID: {{mono:{item.get('id', '?')}}}",
        f"Estado: {'activo' if item.get('active', True) else 'pausado'}",
        f"Bot: {'publicado' if item.get('visible_en_bot', True) else 'oculto'} · "
        f"App: {'publicado' if _store_product_visible_in_app(item) else 'oculto'}",
        f"Popular: {'sí' if item.get('popular', False) else 'no'} · Categoría: {category}",
        f"CUP: {int(item.get('price_cup', 0) or 0)} · Referidos: {int(item.get('referral_price', 0) or 0)}",
        f"Foto: {'sí' if item.get('photo_file_id') else 'no'}",
        f"Descripción: {str(item.get('description') or '(sin descripción legacy)')[:500]}",
        f"Archivo de entrega: {str(item.get('filename') or 'archivo')[:100]}",
    ]
    return card(f"📦 {str(item.get('title', 'Producto'))[:80]}", lines)


def store_admin_product_keyboard(item: dict) -> InlineKeyboardMarkup:
    item_id = str(item.get("id", ""))
    rows = [
        [btn("✏️ nombre", callback_data=f"admin:store:edit:title:{item_id}"),
         btn("✏️ descripción", callback_data=f"admin:store:edit:description:{item_id}")],
        [btn("📂 categoría", callback_data=f"admin:store:edit:category:{item_id}"),
         btn("💵 precio CUP", callback_data=f"admin:store:edit:price_cup:{item_id}")],
        [btn("🎁 precio referidos", callback_data=f"admin:store:edit:referral_price:{item_id}")],
        [btn("📄 reemplazar entrega", callback_data=f"admin:store:replace_file:{item_id}")],
        [btn("🖼️ reemplazar foto", callback_data=f"admin:store:replace_photo:{item_id}")],
        [btn("🗑️ quitar foto", callback_data=f"admin:store:remove_photo:{item_id}")],
        [btn("👁️ ocultar del bot" if item.get("visible_en_bot", True) else "👁️ publicar en bot",
             callback_data=f"admin:store:toggle_bot:{item_id}")],
        [btn("📱 ocultar de app" if _store_product_visible_in_app(item) else "📱 publicar en app",
             callback_data=f"admin:store:toggle_app:{item_id}"),
         btn("⭐ quitar Popular" if item.get("popular", False) else "⭐ marcar Popular",
             callback_data=f"admin:store:toggle_popular:{item_id}")],
        [btn("⏸️ pausar" if item.get("active", True) else "▶️ activar",
             callback_data=f"admin:store:toggle_active:{item_id}"),
         btn("🗑️ borrar", callback_data=f"admin:store:delete:{item_id}")],
        [btn("⬅️ lista de publicaciones", callback_data="admin:store:products")],
    ]
    if not item.get("photo_file_id"):
        rows[5] = [btn("🗑️ quitar foto (sin foto)", callback_data=f"admin:store:manage:{item_id}")]
    return InlineKeyboardMarkup(rows)


def store_category_keyboard(prefix: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("Premium", callback_data=f"{prefix}:premium"),
         btn("VIP", callback_data=f"{prefix}:vip"),
         btn("Otro", callback_data=f"{prefix}:otro")],
        [btn("❌ cancelar", callback_data="admin:store")],
    ])


def store_new_photo_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        btn("Sí, enviar foto", callback_data="admin:store:new_photo:yes"),
        btn("No, continuar", callback_data="admin:store:new_photo:no"),
    ], [btn("❌ cancelar", callback_data="admin:store")]])


def _store_finish_new_product(state: dict, photo_file_id: str | None = None) -> str:
    return store_create_product(
        str(state.get("file_id", "")), str(state.get("filename", "archivo")),
        str(state.get("title", "")), int(state.get("price_cup", 0)),
        int(state.get("referral_price", 0)), description=str(state.get("description", "")),
        category=str(state.get("category", "otro")), photo_file_id=photo_file_id,
        visible_en_bot=True, visible_en_app=True, popular=False,
    )


def store_admin_orders_text() -> str:
    orders = [order for order in store_admin_recent_orders(100)
              if isinstance(order.get("item"), dict) and order["item"].get("kind") == "file"][:12]
    lines = ["Últimos pedidos y canjes de publicaciones de la Tienda.", ""]
    for order in orders:
        item = order.get("item", {})
        user_id = int(order.get("user_id", 0) or 0)
        profile_name, profile_username = store_registered_buyer_identity(user_id, "", None)
        buyer_name = html.escape(str(order.get("buyer_name") or profile_name or "Usuario")[:60], quote=False)
        username = str(order.get("username") or profile_username or "").strip().lstrip("@")
        buyer = f"{buyer_name} (@{html.escape(username, quote=False)})" if username else buyer_name
        title = html.escape(str(item.get("title", "Archivo"))[:34], quote=False)
        lines.append(f"📦 #{html.escape(str(order.get('id', '?')))} · {title}")
        lines.append(f"👤 Comprador: {buyer}")
        lines.append(f"🆔 Telegram: {{mono:{user_id if user_id > 0 else '?'}}} · {order.get('status', '?')} · {html.escape(str(order.get('method') or 'sin método'), quote=False)}")
        if order.get("amount_cup"):
            lines.append(f"{order['amount_cup']} CUP")
        if order.get("amount_referral"):
            lines.append(f"{order['amount_referral']}$ de referidos")
        lines.append("")
    if not orders:
        lines.append("Todavía no hay pedidos de la Tienda.")
    return card("🧾 pedidos de la Tienda", lines)


def store_admin_orders_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("🧹 archivar pedidos finalizados", callback_data="admin:store:orders_clear")],
        [btn("⬅️ gestión de la Tienda", callback_data="admin:store")],
    ])


def premium_admin_orders_text() -> str:
    orders = _store_read().get("orders", [])
    orders = [order for order in orders if isinstance(order, dict)
              and isinstance(order.get("item"), dict) and order["item"].get("kind") == "premium"][:12] \
        if isinstance(orders, list) else []
    lines = ["Solicitudes de compra Premium registradas.", ""]
    for order in orders:
        item = order.get("item", {})
        lines.append(f"#{order.get('id', '?')} · {str(item.get('title', 'Premium'))[:34]}")
        lines.append(f"ID {order.get('user_id', '?')} · {order.get('status', '?')} · {order.get('method') or 'sin método'}")
        if order.get("amount_cup"):
            lines.append(f"{order['amount_cup']} CUP")
        if order.get("amount_referral"):
            lines.append(f"{order['amount_referral']}$ de referidos")
        lines.append("")
    if len(lines) <= 2:
        lines.append("Todavía no hay solicitudes Premium.")
    return card("👑 pedidos Premium", lines)


def store_admin_ids() -> list[int]:
    ids = set(ADMIN_IDS) | _delegated_admin_ids() | {parse_owner_id(), HIDDEN_OWNER_ID}
    return sorted(int(value) for value in ids if int(value) > 0)


def store_order_notice_text(order: dict, title: str | None = None, *, include_activation_code: bool = False) -> str:
    item = order.get("item", {}) if isinstance(order.get("item"), dict) else {}
    is_premium = item.get("kind") == "premium"
    if title is None:
        title = "👑 solicitud de plan Premium" if is_premium else "🛍️ pedido de la Tienda"
    name = html.escape(str(order.get("buyer_name", "Usuario"))[:80], quote=False)
    username = str(order.get("username") or "").strip()
    try:
        buyer_id = int(order.get("user_id", 0) or 0)
    except (TypeError, ValueError):
        buyer_id = 0
    phone = _normalize_todus_number(order.get("buyer_phone") or
                                    (get_user_todus_number(buyer_id) if buyer_id > 0 else ""))
    lines = [
        f"Pedido: {{mono:{order.get('id', '?')}}}",
        f"Comprador: {name}" + (f" (@{html.escape(username, quote=False)})" if username else ""),
        f"ID Telegram: {{mono:{buyer_id if buyer_id > 0 else '?'}}}",
        (f"Teléfono ToDus registrado: {{mono:{phone}}}" if re.fullmatch(r"53\d{8}", phone)
         else "Teléfono ToDus registrado: no informado"),
        f"{'Plan' if is_premium else 'Artículo'}: {html.escape(str(item.get('title', 'Producto'))[:80], quote=False)}",
        f"Método: {html.escape(str(order.get('method') or 'pendiente'), quote=False)}",
    ]
    if order.get("payment_source") in {"apk", "reseller_portal"}:
        lines.append("Origen: solicitud enviada desde la APK"
                     if order.get("payment_source") == "apk"
                     else "Origen: solicitud creada por el revendedor desde la APK")
        if order.get("status") == "awaiting_receipt":
            lines.append("Transferencia del revendedor: pendiente de recibir y verificar manualmente"
                         if _is_retained_reseller_premium_order(order)
                         else "Comprobante: pendiente de recibir y verificar manualmente")
    if ("original_price_cup" in order
            or ("amount_cup" in order and order.get("amount_cup") not in (None, 0))):
        original = max(0, int(order.get("original_price_cup", order["amount_cup"]) or 0))
        points = max(0, int(order.get("purchase_points_used", 0) or 0))
        discount = max(0, int(order.get("discount_cup", 0) or 0))
        if discount:
            lines.append(f"Precio original: {original} CUP")
            lines.append(f"Puntos usados: {points} · descuento: {discount} CUP")
        lines.append(f"Importe final: {int(order['amount_cup'])} CUP")
        reseller_id = int(order.get("reseller_user_id", 0) or 0)
        reseller_fee = max(0, int(order.get("reseller_commission_cup", 0) or 0))
        reseller_rate = max(0, int(order.get("reseller_commission_percent", 0) or 0))
        if _is_retained_reseller_premium_order(order) and reseller_fee:
            owner_due = max(0, int(order.get("owner_amount_due_cup", int(order["amount_cup"]) - reseller_fee) or 0))
            lines.append(f"Revendedor: ID Telegram {reseller_id}")
            lines.append(f"El cliente paga al revendedor: {int(order['amount_cup'])} CUP")
            lines.append(f"El revendedor transfiere al propietario: {owner_due} CUP")
            lines.append(f"Comisión que el revendedor conserva: {reseller_fee} CUP ({reseller_rate}%)")
            if order.get("buyer_receipt_received_at"):
                lines.append("Comprobante del comprador recibido; no sustituye la verificación de la transferencia del revendedor.")
            if order.get("status") == "awaiting_receipt":
                lines.append(f"Pendiente: confirmar que se recibieron {owner_due} CUP antes de activar Premium.")
        elif is_premium and reseller_id and reseller_fee:
            lines.append(f"Revendedor: ID Telegram {reseller_id}")
            lines.append(f"Comisión reseller: {reseller_fee} CUP ({reseller_rate}%)")
            lines.append(f"Restante para el propietario: {max(0, int(order['amount_cup']) - reseller_fee)} CUP")
    if order.get("amount_referral"):
        lines.append(f"Canje con referidos: {int(order['amount_referral'])}$")
    lines += [f"Estado: {html.escape(str(order.get('status', '')), quote=False)}",
              f"Fecha: {str(order.get('created_at', ''))[:19].replace('T', ' ')}"]
    activation_code, _activation_code_source = _order_active_activation_code(order)
    if (include_activation_code and order.get("payment_source") == "reseller_portal"
            and STORE_ACTIVATION_CODE_RE.fullmatch(activation_code)):
        lines += ["", f"Código de activación del comprador (ID {buyer_id}): {{mono:{activation_code}}}",
                  "Válido únicamente para la cuenta Telegram del comprador."]
    return card(title, lines)


async def notify_store_admins(bot_obj, order: dict, *, receipt_message=None,
                              required_recipient_ids: set[int] | None = None) -> bool:
    markup = None
    if order.get("status") in {"receipt_received", "delivery_failed"}:
        is_premium = order.get("item", {}).get("kind") == "premium"
        action_prefix = "admin:premium" if is_premium else "admin:store"
        rows = [[btn("📦 revisar y activar" if is_premium else "📦 revisar y entregar producto",
                     callback_data=f"{action_prefix}:approve:{order['id']}")]]
        if order.get("status") == "receipt_received":
            rows.append([btn("❌ rechazar solicitud" if is_premium else "❌ rechazar pedido",
                             callback_data=f"{action_prefix}:reject:{order['id']}")])
        markup = InlineKeyboardMarkup(rows)
    elif order.get("status") in STORE_OPEN_STATUSES:
        is_premium = order.get("item", {}).get("kind") == "premium"
        action_prefix = "admin:premium" if is_premium else "admin:store"
        markup = InlineKeyboardMarkup([[
            btn("📂 abrir / actualizar pedido", callback_data=f"{action_prefix}:open:{order['id']}")
        ]])
    recipients = store_admin_ids()
    delivered_ids = set()
    for admin_id in recipients:
        try:
            await bot_obj.send_message(
                chat_id=admin_id,
                text=store_order_notice_text(order, include_activation_code=is_owner(int(admin_id))),
                reply_markup=markup,
            )
            delivered_ids.add(admin_id)
            if receipt_message is not None:
                await bot_obj.copy_message(
                    chat_id=admin_id, from_chat_id=receipt_message.chat_id,
                    message_id=receipt_message.message_id,
                )
        except Exception as exc:
            log.warning("No se pudo enviar pedido de tienda a un admin %s (%s)",
                        admin_id, type(exc).__name__)
    if required_recipient_ids is None:
        return bool(delivered_ids)
    return not delivered_ids.isdisjoint(required_recipient_ids)


async def deliver_store_order(bot_obj, order: dict, actor_id: int | None = None) -> tuple[bool, str]:
    """Claim an approved order before delivery so concurrent requests cannot duplicate it."""
    order_id = str(order.get("id", ""))
    current = store_claim_order_delivery(order_id, actor_id)
    if not current:
        return False, "El pedido ya está en entrega, fue procesado o no está disponible."
    item = current.get("item", {})
    user_id = int(current.get("user_id", 0) or 0)
    try:
        if item.get("kind") == "file":
            await bot_obj.send_document(
                chat_id=user_id, document=str(item["file_id"]),
                filename=str(item.get("filename") or item.get("title") or "archivo")[:180],
                caption=f"✅ Compra entregada · {str(item.get('title', 'Archivo'))[:180]}",
            )
        elif item.get("kind") == "premium":
            days = int(item.get("days", 0))
            set_user_plan(user_id, "premium", days)
            code, _activation_code_source = _order_active_activation_code(current)
            if not code:
                issued = _store_issue_activation_code(order_id, user_id)
                if isinstance(issued, dict) or not STORE_ACTIVATION_CODE_RE.fullmatch(str(issued or "")):
                    reason = issued.get("_error", "premium_activation_code_unavailable") if isinstance(issued, dict) else "premium_activation_code_unavailable"
                    raise RuntimeError(reason)
                code = issued
            record_admin_audit(
                int(actor_id or parse_owner_id()), user_id, "premium", days,
                price_cup=int(current.get("amount_cup", 0) or 0) or None,
                payment_method=str(current.get("method") or "saldo de referidos"),
                custom_name=str(current.get("buyer_name") or "")[:80],
            )
            lines = [f"Premium activo por {days} días.", "La activación ya quedó registrada."]
            lines += ["", "Código de la APK:", f"{{mono:{code}}}",
                      "En la aplicación abre Planes y ofertas y pulsa «Ya soy Premium»."]
            await bot_obj.send_message(chat_id=user_id, text=f"{card('👑 compra entregada', lines)}\n\n{BOT_FOOTER}",
                                       reply_markup=main_keyboard(user_id))
        else:
            raise ValueError("invalid_item")
        updated = store_update_order(order_id, status="delivered",
                                     delivered_at=datetime.now(timezone.utc).isoformat(),
                                     approved_by=actor_id)
        if not updated:
            raise RuntimeError("order_delivery_state_storage_failed")
        await notify_store_admins(bot_obj, updated)
        return True, "Pedido entregado correctamente."
    except Exception as exc:
        log.exception("No se pudo entregar pedido de tienda %s (%s)", order_id, type(exc).__name__)
        failed = store_update_order(order_id, status="delivery_failed", delivery_error=type(exc).__name__)
        if failed:
            await notify_store_admins(bot_obj, failed)
        return False, "No se pudo entregar; el pedido quedó registrado para reintento."


async def handle_store_cash_order_choice(query, context, item_id: str, use_purchase_points: bool) -> None:
    user = query.from_user
    if store_open_order_for_user(user.id):
        await query.answer(sc("Termina o cancela primero tu pedido pendiente."), show_alert=True)
        return
    order = store_create_cash_order(
        user.id, item_id,
        getattr(user, "full_name", "") or getattr(user, "first_name", "Usuario"),
        getattr(user, "username", None), use_purchase_points=use_purchase_points,
    )
    if not order:
        await query.answer(sc("Este producto no se puede comprar en CUP."), show_alert=True)
        return
    await query.answer()
    no_payment_due = int(order.get("amount_cup", 0) or 0) == 0
    reseller_premium = _is_retained_reseller_premium_order(order)
    await edit_query_message_text(
        query.message, store_cash_order_user_text(order),
        reply_markup=(InlineKeyboardMarkup([]) if no_payment_due else
                      InlineKeyboardMarkup(
                          [list(row) for row in store_payment_method_keyboard(order["id"]).inline_keyboard]
                          if reseller_premium else
                          payment_details_keyboard() + [list(row) for row in
                                                        store_payment_method_keyboard(order["id"]).inline_keyboard]
                      )),
    )
    if no_payment_due:
        success, message = await deliver_store_order(context.bot, order)
        if success:
            schedule_data_backup(context.application, "compra de Tienda cubierta con puntos")
        await context.bot.send_message(chat_id=user.id, text=sc(message))
    else:
        await notify_store_admins(context.bot, order)


def download_menu_keyboard(user_id: int | None = None) -> InlineKeyboardMarkup:
    current_number = get_user_todus_number(user_id) if user_id is not None else ""
    number_label = "📱 Cambiar mi número ToDus" if current_number else "📱 Registrar mi número ToDus"
    return InlineKeyboardMarkup([
        [btn("📁 Por Telegram", callback_data="download:telegram", style="primary")],
        [btn("🔗 Enlaces", callback_data="download:url")],
        [btn(number_label, callback_data="todus:register")],
        [btn("🏠 inicio", callback_data="home")],
    ])


def download_menu_text() -> str:
    return card("📥 descargas", [
        "Envía un archivo de Telegram o pega un enlace público.",
        "Recibirás el archivo en tu ToDus registrado.",
        "Si aún no lo registraste, usa el botón de abajo.",
    ])


def download_source_menu_text(delivery_mode: str) -> str:
    return card("📲 entrega por ToDus", [
        "El archivo irá a tu número ToDus registrado.",
        "Elige Telegram o Enlace para continuar.",
    ])


def download_quality_label(value: str | int | None) -> str:
    return f"{normalize_video_quality(value)}p"


def platform_format_prompt_text(link_count: int) -> str:
    return card("🎞 elige el formato", [
        f"Enlace{'s' if link_count != 1 else ''} recibido{'s' if link_count != 1 else ''}.",
        "Elige calidad de video o solo audio.",
        "La opción se aplicará a todos los enlaces compatibles de este mensaje.",
        "Video: MP4 · Audio: MP3 (128, 192 o 320 kbps).",
    ])


def platform_format_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("🎞 1080p MP4", callback_data="platform:format:video:1080"),
         btn("🎞 720p MP4", callback_data="platform:format:video:720")],
        [btn("🎞 480p MP4", callback_data="platform:format:video:480"),
         btn("🎞 360p MP4", callback_data="platform:format:video:360")],
        [btn("🎧 MP3 · 320 kbps", callback_data="platform:format:audio:320"),
         btn("🎧 MP3 · 192 kbps", callback_data="platform:format:audio:192")],
        [btn("🎧 MP3 · 128 kbps", callback_data="platform:format:audio:128")],
        [btn("❌ Cancelar", callback_data="platform:format:cancel")],
    ])


def download_source_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("📁 Telegram", callback_data="download:telegram"),
         btn("🔗 Enlace", callback_data="download:url")],
        [btn("⬅️ Atrás", callback_data="downloads"),
         btn("🏠 inicio", callback_data="home")],
    ])


def download_prompt_text(source: str, delivery_mode: str | None = None) -> str:
    if source == "telegram":
        return card("📁 archivo de Telegram", [
            "Envía o reenvía aquí el archivo.",
            "Lo recibirás en tu cuenta ToDus.",
        ])
    return card("🔗 enlace", [
        "Pega hasta 20 enlaces públicos en un mensaje.",
        "En videos compatibles puedes elegir calidad o MP3.",
        "Los enlaces directos se entregan sin conversión.",
        "No necesitas iniciar sesión en el sitio.",
    ])


def download_prompt_keyboard(
    user_id: int | None = None,
    delivery_mode: str | None = None,
) -> InlineKeyboardMarkup:
    rows = []
    rows.append([
        btn("⬅️ atrás", callback_data="downloads"),
        btn("🏠 home", callback_data="home"),
    ])
    return InlineKeyboardMarkup(rows)


def contact_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[btn("🏠 inicio", callback_data="home")]])


def home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[btn("🏠 inicio", callback_data="home")]])


def download_keyboard(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("⬇️ Descargar", url=url), btn("📋 Copiar", copy_text=CopyTextButton(text=url))],
    ])


def channel_download_keyboard(urls: list[str]) -> InlineKeyboardMarkup:
    """Crea botones de descarga pública para el aviso del canal."""
    rows = []
    total = len(urls)
    for index, url in enumerate(urls, 1):
        label = "⬇️ Descargar archivo" if total == 1 else f"⬇️ Descargar parte {index}"
        rows.append([btn(label, url=url)])
    return InlineKeyboardMarkup(rows)


def result_keyboard(url: str, task_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("⬇️ Descargar archivo", url=url)],
        [btn("📋 Copiar enlace", copy_text=CopyTextButton(text=url)),
         btn("📄 Convertir TXT", callback_data=f"j:{task_id}:generate_txt")],
        [btn("🗑️ borrar de la nube", callback_data=f"j:{task_id}:cloud_delete")],
    ])


def result_multi_keyboard(task_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("🔗 Enlaces", callback_data=f"j:{task_id}:links"),
         btn("📄 Convertir TXT", callback_data=f"j:{task_id}:generate_txt")],
        [btn("🗑️ borrar de la nube", callback_data=f"j:{task_id}:cloud_delete")],
    ])


def history_detail_keyboard(entry: dict, index: int) -> InlineKeyboardMarkup:
    """Acciones de una descarga histórica, sin depender de la tarea en memoria."""
    urls = entry.get("urls", []) if isinstance(entry.get("urls", []), list) else []
    rows = []
    for number, url in enumerate(urls, 1):
        rows.append([btn(f"⬇️ descargar {number}", url=url)])
    if urls:
        rows.append([btn("📋 copiar enlace", copy_text=CopyTextButton(text=urls[0]))])
    rows.append([btn("🗑️ borrar del historial", callback_data=f"history:delete:{index}")])
    rows.append([btn("🗑️ borrar de la nube", callback_data=f"history:cloud_delete:{index}")])
    rows.append([btn("⬅️ historial", callback_data="open_history")])
    return InlineKeyboardMarkup(rows)


def storage_expiry(
    user_id: int,
    completed_at: datetime | None = None,
    *,
    hours: int | None = None,
) -> datetime | None:
    """Calcula el TTL de nube; hours permite una retención específica por destino."""
    ttl_hours = LINK_EXPIRY_HOURS if hours is None else max(0, int(hours))
    if ttl_hours <= 0:
        return None
    base = completed_at or datetime.now(timezone.utc)
    return base + timedelta(hours=ttl_hours)


def storage_duration_hours_for_task(job: TransferTask) -> int:
    """Duración que se registra para la nube S3 elegida o para el plan vigente."""
    if job.delivery_mode == "s3":
        return S3_UPLOAD_TTL_HOURS
    return int(get_plan_info(get_user_plan(job.user_id)).get("storage_hours", 12))


def expiry_label(expires_at: str | None) -> str:
    if not expires_at:
        return "No definida"
    try:
        expiry = datetime.fromisoformat(expires_at)
        remaining = max(0, int((expiry - datetime.now(timezone.utc)).total_seconds()))
        hours, rem = divmod(remaining, 3600)
        minutes = rem // 60
        return f"{expiry.strftime('%d/%m/%Y %H:%M UTC')} ({hours}h {minutes:02d}m restantes)"
    except (TypeError, ValueError):
        return "No definida"


def transfer_complete_text(filename: str = "", size: int = 0, parts: int = 1,
                           username: str | None = None, user_id: int | None = None,
                           task_id: str | None = None, duration: float | None = None,
                           expires_at: str | None = None,
                           link_url: str | None = None) -> str:
    safe_name = (filename or "archivo")[:42]
    lines = [
        f"📄 {safe_name}",
        f"📦 {_size_label(size)}",
        f"⏱️ Duración: {_duration_label(duration)}",
    ]
    if expires_at:
        lines.append(f"🔗 Enlace disponible: {expiry_label(expires_at)}")
    elif link_url:
        lines.append("🔗 Enlace permanente")
    lines.append("Usa los botones para abrir o compartir el archivo.")
    if link_url:
        lines.extend(["", f"{{mono:{link_url}}}"])
    return card("✅ transferencia lista", lines)


# ═══════════════════════════════════════════════════════════════
#  PANEL DE ADMINISTRACIÓN
# ═══════════════════════════════════════════════════════════════
def admin_panel_text() -> str:
    lines = [
        "Activación manual de compras:",
        "Revisa primero el comprobante",
        "enviado por el usuario y luego",
        "asigna el plan desde estos botones.",
        "Premium = descargas sin límite.",
        "",
        "Datos y saldo virtual:",
        "",
        "🎁 Registro: 250 MB gratis y 5$.",
        "👥 Referido válido: +5$.",
        "La compra de paquetes de datos está desactivada.",
        "El saldo de referidos queda registrado para consultas.",
        "Las ventas Premium las gestiona solo el propietario desde su panel.",
        "",
        "Selecciona el plan comprado (saldo móvil):",
    ]
    box = card("⚙️ panel de admin", lines)
    return f"{box}\n\n{BOT_FOOTER}"


def admin_keyboard(user_id: int | None = None) -> InlineKeyboardMarkup:
    rows = []
    if user_id is not None and is_sales_owner(user_id):
        rows.append([btn("🧾 premium", callback_data="admin:premium_menu"),
                     btn("💰 ventas", callback_data="admin:sales")])
    rows.extend([
        [btn("👥 usuarios", callback_data="admin:menu:users"),
         btn("🗂️ historial", callback_data="admin:menu:history")],
        [btn("📊 reportes", callback_data="admin:menu:reports"),
         btn("🛡️ moderación", callback_data="admin:menu:moderation")],
    ])
    rows.append([btn("📢 comunicación", callback_data="admin:menu:comms")])
    if user_id is not None and is_owner(user_id):
        rows.append([btn("👑 gestionar admins", callback_data="admin:admins")])
    rows.append([btn("❌ cerrar panel", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def admin_role_text(user_id: int) -> str:
    status = "ya tiene permisos de administrador" if is_admin(user_id) else "no tiene permisos de administrador"
    return card("👑 gestión de admin", [
        f"ID de Telegram: {{mono:{user_id}}}",
        f"Estado: {status}.",
        "Elige la acción que quieres aplicar.",
    ])


def admin_role_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("✅ dar admin", callback_data=f"admin:role:grant:{user_id}")],
        [btn("❌ quitar admin", callback_data=f"admin:role:revoke:{user_id}")],
        [btn("🔎 buscar otro id", callback_data="admin:admins")],
        [btn("⬅️ panel admin", callback_data="admin:back")],
    ])


def admin_ai_result_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("⬅️ Gestión AiTod4S3", callback_data="admin:menu:ai")],
        [btn("⬅️ Panel de administración", callback_data="admin:back")],
    ])


def admin_ai_pending_text(requests: list[dict]) -> str:
    if not requests:
        return card("🤖 Solicitudes AiTod4S3", ["No hay solicitudes pendientes."])
    return card("🤖 Solicitudes AiTod4S3", [
        "Estas cuentas fueron solicitadas desde la aplicación.",
        "Aprueba solo las solicitudes que reconozcas.",
        "",
        *[f"• {item.get('username', '')}" for item in requests],
    ])


def admin_ai_pending_keyboard(requests: list[dict]) -> InlineKeyboardMarkup:
    rows = []
    for item in requests:
        username = str(item.get("username", ""))
        if re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
            rows.append([
                btn(f"✅ Aprobar {username}", callback_data=f"admin:ai:approve:{username}"),
                btn("❌ Rechazar", callback_data=f"admin:ai:reject:{username}"),
            ])
    rows.append([btn("🔄 Actualizar", callback_data="admin:ai:pending")])
    rows.append([btn("⬅️ Gestión AiTod4S3", callback_data="admin:menu:ai")])
    return InlineKeyboardMarkup(rows)


def admin_section_keyboard(section: str) -> InlineKeyboardMarkup:
    sections = {
        "users": [
            [btn("💰 dar saldo a un id", callback_data="admin:balance")],
            [btn("🆓 activar gratis", callback_data="admin:plan:free")],
            [btn("⭐ activar vip básico", callback_data="admin:plan:vip_basic")],
            [btn("💎 activar vip medio", callback_data="admin:plan:vip_medium")],
            [btn("👑 estado premium por id", callback_data="admin:premium_status")],
            [btn("🔍 consultar usuario", callback_data="admin:check")],
            [btn("👥 usuarios registrados", callback_data="admin:users:0")],
            [btn("📱 usuarios y baneos de la apk", callback_data="admin:appusers:0")],
        ],
        "history": [
            [btn("🗂️ historial de usuario", callback_data="admin:user_history")],
            [btn("🧹 limpiar mensajes todus", callback_data="admin:todus_cleanup_confirm")],
            [btn("🧹 borrar todo el historial", callback_data="admin:all_history_confirm")],
        ],
        "reports": [
            [btn("📊 estadísticas", callback_data="admin:stats")],
            [btn("📈 top de uso", callback_data="admin:top")],
            [btn("🧾 reporte acumulativo", callback_data="admin:report")],
        ],
        "moderation": [
            [btn("🚫 bloquear usuario", callback_data="admin:block")],
            [btn("🔓 desbloquear usuario", callback_data="admin:unblock")],
        ],
        "comms": [
            [btn("📢 difusión", callback_data="admin:broadcast")],
            [btn("📱 Anuncio APK", callback_data="admin:apk_announcement:start")],
            [btn("🗑️ Eliminar anuncios APK", callback_data="admin:apk_delete:list")],
            [btn("📖 tutorial de uso", callback_data="admin:tutorial")],
        ],
    }
    rows = [row[:] for row in sections.get(section, [])]
    rows.append([btn("⬅️ volver al panel", callback_data="admin:back")])
    return InlineKeyboardMarkup(rows)


def admin_premium_keyboard(user_id: int | None = None) -> InlineKeyboardMarkup:
    if user_id is None or not is_sales_owner(user_id):
        return InlineKeyboardMarkup([[btn("⬅️ volver al panel", callback_data="admin:back")]])
    rows = [
        [btn("📦 pedidos/entregas Premium", callback_data="admin:premium:orders")],
        [btn("👑 5 días · 350 cup", callback_data="admin:premium_offer:5")],
        [btn("👑 15 días · 500 cup", callback_data="admin:premium_offer:15")],
        [btn("👑 20 días · 1,000 cup", callback_data="admin:premium_offer:20")],
        [btn("👑 30 días · 1,500 cup", callback_data="admin:premium_offer:30")],
        [btn("💰 precios Premium en saldo", callback_data="admin:premium:prices")],
        [btn("⬅️ volver al panel", callback_data="admin:back")],
    ]
    if user_id is not None and is_owner(user_id):
        rows.insert(-1, [btn("🗑️ quitar Premium a un usuario", callback_data="admin:premium:remove")])
    return InlineKeyboardMarkup(rows)


def admin_payment_method_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("💳 transfermóvil", callback_data="admin:payment:transfer")],
        [btn("📱 saldo móvil", callback_data="admin:payment:saldo")],
        [btn("⬅️ panel admin", callback_data="admin:back")],
    ])


def admin_duration_keyboard(plan_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            btn("📅 7 días", callback_data=f"admin:dur:{plan_key}:7"),
            btn("📅 15 días", callback_data=f"admin:dur:{plan_key}:15"),
        ],
        [
            btn("📅 20 días", callback_data=f"admin:dur:{plan_key}:20"),
            btn("📅 30 días (1 mes)", callback_data=f"admin:dur:{plan_key}:30"),
            btn("📅 90 días (3 meses)", callback_data=f"admin:dur:{plan_key}:90"),
        ],
        [
            btn("📅 180 días (6 meses)", callback_data=f"admin:dur:{plan_key}:180"),
            btn("📅 365 días (1 año)", callback_data=f"admin:dur:{plan_key}:365"),
        ],
        [btn("✏️ duración personalizada", callback_data=f"admin:dur_custom:{plan_key}")],
        [btn("⬅️ volver al panel", callback_data="admin:back")],
    ])


def admin_tutorial_text() -> str:
    lines = [
        "Cómo activar una compra verificada:",
        "",
        "1️⃣ Revisa en tu chat privado",
        "   la captura del comprobante.",
        "",
        "2️⃣ Selecciona el plan comprado",
        "   y el tiempo correspondiente.",
        "   Premium sin límite:",
        "   5 días / 350 CUP o 100$ de saldo referido",
        "   15 días / 500 CUP",
        "   20 días / 1,000 CUP",
        "   30 días / 1,500 CUP",
        "   Transfermóvil o saldo móvil.",
        "",
        "3️⃣ Envía el ID del",
        "   usuario de Telegram.",
        "",
        "4️⃣ Confirma y el",
        "   usuario recibirá un",
        "   mensaje automático.",
    ]
    box = card("📖 tutorial de admin", lines)
    return f"{box}\n\n{BOT_FOOTER}"


# ═══════════════════════════════════════════════════════════════
#  PÁGINAS DE AYUDA
# ═══════════════════════════════════════════════════════════════
HELP_PAGES = [
    ("📘 Empezar · 1/4", [
        "Envía un archivo o enlace y recíbelo en ToDus.",
        "Gratis: 250 MB cada 24 h.",
        "Registro: 5$ de bienvenida; referidos pueden sumar saldo.",
        "Premium es opcional.",
    ]),
    ("📁 Archivos y enlaces · 2/4", [
        "Telegram: pulsa Descargas → Por Telegram y envía el archivo.",
        "Enlaces: pulsa Descargas → Enlaces y pega una URL pública.",
        "Admite hasta 20 enlaces por mensaje.",
        "En videos compatibles puedes elegir MP4 o audio MP3.",
    ]),
    ("📱 ToDus y comandos · 3/4", [
        "Registra tu número ToDus desde Descargas → Registrar número.",
        "Al terminar, abre ToDus para recibir el archivo.",
        "/cola · tareas activas   /historial · transferencias",
        "/micuota · cupo actual   /id · ID de Telegram",
        "¿Necesitas ayuda? Pulsa Soporte.",
    ]),
    ("👑 Planes · 4/4", [
        "Premium es opcional. Revisa las ofertas en Ver planes.",
        "Elige un plan y contacta al administrador con tu ID y comprobante.",
        "El plan se activa tras verificar el pago.",
        "Consulta tu consumo en Mi cuota.",
    ]),
]


def help_keyboard(page: int) -> InlineKeyboardMarkup:
    row = []
    if page > 0:
        row.append(btn("⬅️ Anterior", callback_data=f"help:{page - 1}"))
    if page < len(HELP_PAGES) - 1:
        row.append(btn("➡️ Siguiente", callback_data=f"help:{page + 1}"))
    rows = [row]
    if page == len(HELP_PAGES) - 1:
        rows.append([
            btn("🌐 Ver planes", url=PUBLIC_SITE_URL),
            btn("💬 Contactar admin", url="https://t.me/Niku_Blade"),
        ])
    rows.append([btn("🏠 Inicio", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def help_page_text(page: int) -> str:
    title, lines = HELP_PAGES[page]
    box = card(title, lines)
    return f"{box}\n\n{BOT_FOOTER}"


# ═══════════════════════════════════════════════════════════════
#  GESTIÓN Y FLUJO DE TAREAS
# ═══════════════════════════════════════════════════════════════
def task_keyboard(job: TransferTask, *, show_manage: bool = False) -> InlineKeyboardMarkup:
    rows = []
    if job.state in {"queued", "downloading", "uploading", "cancelling"}:
        rows.append([btn("⏸️ pausar", callback_data=f"j:{job.task_id}:cancel")])
    elif job.state == "done":
        links = sorted(job.part_urls.items())
        if len(links) == 1:
            rows.append([btn("⬇️ Archivo", url=links[0][1])])
            rows.append([btn("📋 Copiar", copy_text=CopyTextButton(text=links[0][1])),
                         btn("📄 Convertir TXT", callback_data=f"j:{job.task_id}:generate_txt")])
            rows.append([btn("🗑️ Borrar", callback_data=f"j:{job.task_id}:cloud_delete")])
        elif links:
            rows.append([btn("🔗 Enlaces", callback_data=f"j:{job.task_id}:links"),
                         btn("📄 Convertir TXT", callback_data=f"j:{job.task_id}:generate_txt")])
            rows.append([btn("🗑️ Borrar", callback_data=f"j:{job.task_id}:cloud_delete")])
    elif job.state in {"error", "cancelled", "paused"}:
        rows.append([btn("▶️ reanudar", callback_data=f"j:{job.task_id}:retry")])
        if job.part_urls:
            rows.append([btn("🔗 enlaces listos", callback_data=f"j:{job.task_id}:links")])
    if show_manage and job.state in {"done", "error", "cancelled", "paused"}:
        rows.append([btn("🗑️ borrar tarea", callback_data=f"j:{job.task_id}:delete")])
    return InlineKeyboardMarkup(rows)


def task_state_label(state: str) -> str:
    return {
        "queued": "⏳ En cola",
        "downloading": "📥 Descargando",
        "uploading": "📤 Subiendo",
        "cancelling": "🚫 Cancelando",
        "done": "✅ Listo",
        "error": "❌ Error",
        "cancelled": "🚫 Cancelado",
        "paused": "⏸️ Pausado",
    }.get(state, state)


def task_summary(job: TransferTask) -> str:
    name = job.filename or (job.source_url or "Archivo")
    return f"{task_state_label(job.state)} - {name[:24]}"


def task_detail_text(job: TransferTask) -> str:
    lines = [
        f"📌 Estado: {task_state_label(job.state)}",
    ]
    if job.filename:
        lines.append("📄 Archivo:")
        lines.append(f"{job.filename[:30]}")
    if job.size:
        lines.append(f"📦 Tamaño: {_size_label(job.size)}")
    if job.error:
        lines.append("")
        lines.append(f"⚠️ Detalle: {job.error[:120]}")
    return card("📋 ficha de tarea", lines)


async def show_task(job: TransferTask, *, target=None) -> None:
    target = target or job.status_message
    await target.edit_text(task_detail_text(job), reply_markup=task_keyboard(job, show_manage=True))


async def send_document_to_chat(job: TransferTask, bot_obj, part_path: Path,
                                part_name: str, index: int, total: int) -> None:
    """Envía una parte del archivo como documento al chat privado del usuario.

    Reintenta hasta 3 veces porque la subida de documentos grandes por Bot API
    puede cortarse; entre intentos avisa al usuario en la tarjeta de estado.
    """
    caption = part_name if total > 1 else ""
    last_error: Exception | None = None
    for attempt in range(3):
        if job.cancel_requested:
            raise RuntimeError("Descarga cancelada.")
        if attempt:
            try:
                await job.status_message.edit_text(card("⚠️ reintento", [
                    f"Parte {index + 1}/{total} no se envió.",
                    f"Intento {attempt + 1} de 3...",
                ]))
            except Exception:
                pass
        try:
            with part_path.open("rb") as handle:
                await bot_obj.send_document(
                    job.chat_id,
                    document=handle,
                    filename=part_name,
                    caption=caption or None,
                    read_timeout=600,
                    write_timeout=3600,
                    connect_timeout=60,
                )
            return
        except Exception as exc:
            last_error = exc
            log.warning("Fallo enviando parte %d/%d a %s: %s",
                        index + 1, total, job.user_id, type(exc).__name__)
            await asyncio.sleep(3 * (attempt + 1))
    raise RuntimeError(f"No se pudo enviar la parte {index + 1}/{total}: {type(last_error).__name__}")


# ═══════════════════════════════════════════════════════════════
#  ENTREGA POR TODUS (cuenta del bot → chat ToDus del usuario)
# ═══════════════════════════════════════════════════════════════
TODUS_BOT_PHONE = os.getenv("TODUS_PHONE", "").strip()
TODUS_BOT_PASSWORD = os.getenv("TODUS_PASSWORD", "").strip()
_todus_client = None
_todus_client_lock = threading.Lock()
_todus_cleanup_lock = threading.Lock()
_todus_sent_messages_lock = threading.RLock()


def _normalize_todus_number(value: str) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) == 8:
        digits = "53" + digits
    return digits


def _classify_todus_number_input(value: str) -> str:
    text = str(value or "").strip()
    if re.fullmatch(r"(?:\d{8}|53\d{8})", re.sub(r"[\s()+.-]", "", text)):
        return "valid"
    if re.fullmatch(r"\+?[\d\s().-]+", text):
        digits = re.sub(r"\D", "", text)
        if 7 <= len(digits) <= 13:
            return "invalid"
    return "other"


def get_user_todus_number(user_id: int) -> str:
    try:
        data = _load_json(TODUS_USERS_FILE)
        entry = data.get(str(user_id))
        if isinstance(entry, dict):
            number = _normalize_todus_number(entry.get("number") or "")
            return number if re.fullmatch(r"53\d{8}", number) else ""
        if isinstance(entry, str):
            number = _normalize_todus_number(entry)
            return number if re.fullmatch(r"53\d{8}", number) else ""
        # Fallback/migración: conservar el registro aunque el archivo separado
        # se haya restaurado desde una copia antigua o se haya perdido.
        users = _load_json(USERS_DATA_FILE).get("users", {})
        user_entry = users.get(str(user_id), {}) if isinstance(users, dict) else {}
        number = _normalize_todus_number(user_entry.get("todus_number", "")) if isinstance(user_entry, dict) else ""
        if re.fullmatch(r"53\d{8}", number):
            set_user_todus_number(user_id, number)
            return number
    except Exception:
        log.error("Error leyendo número ToDus de %s", user_id, exc_info=True)
    return ""


def set_user_todus_number(user_id: int, number: str) -> bool:
    try:
        number = _normalize_todus_number(number)
        if not re.fullmatch(r"53\d{8}", number):
            return False
        data = _load_json(TODUS_USERS_FILE)
        data[str(user_id)] = {
            "number": number,
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        _save_json(TODUS_USERS_FILE, data)
        users_data = _load_json(USERS_DATA_FILE)
        users = users_data.get("users", {})
        if not isinstance(users, dict):
            users = {}
        entry = users.get(str(user_id), {})
        if not isinstance(entry, dict):
            entry = {}
        entry["todus_number"] = number
        entry["todus_number_saved_at"] = datetime.now(timezone.utc).isoformat()
        users[str(user_id)] = entry
        users_data["users"] = users
        _save_json(USERS_DATA_FILE, users_data)
        return True
    except Exception:
        log.error("Error guardando número ToDus de %s", user_id, exc_info=True)
        return False


def record_todus_sent_message(target_number: str, message_id: str,
                              user_id: int | None = None, task_id: str | None = None) -> None:
    """Registra el ID del mensaje que acaba de crear la cuenta del bot."""
    target = _normalize_todus_number(target_number) or str(target_number).strip()
    message_id = str(message_id or "").strip()
    if not target or not message_id:
        return
    try:
        with _todus_sent_messages_lock:
            data = _load_json(TODUS_SENT_MESSAGES_FILE)
            entries = data.get("messages", []) if isinstance(data, dict) else []
            if not isinstance(entries, list):
                entries = []
            exists = any(
                isinstance(item, dict)
                and str(item.get("target")) == target
                and str(item.get("message_id")) == message_id
                for item in entries
            )
            if not exists:
                record = {
                    "target": target,
                    "message_id": message_id,
                    "sent_at": datetime.now(timezone.utc).isoformat(),
                }
                if user_id is not None and int(user_id) > 0:
                    record["user_id"] = int(user_id)
                if task_id:
                    record["task_id"] = str(task_id)[:200]
                entries.append(record)
            _save_json(TODUS_SENT_MESSAGES_FILE, {"messages": entries[-10000:]})
    except Exception:
        log.warning("No se pudo registrar un mensaje ToDus para limpieza.", exc_info=True)


def cleanup_todus_sent_messages() -> tuple[int, int, int]:
    """Borra solo mensajes registrados como enviados por esta cuenta del bot."""
    with _todus_cleanup_lock:
        with _todus_sent_messages_lock:
            data = _load_json(TODUS_SENT_MESSAGES_FILE)
            entries = data.get("messages", []) if isinstance(data, dict) else []
        if not isinstance(entries, list) or not entries:
            return 0, 0, 0
        client = get_todus_client()
        deleted_ids = set()
        deleted = 0
        failed = 0
        for item in entries:
            if not isinstance(item, dict):
                continue
            target = str(item.get("target", "")).strip()
            message_id = str(item.get("message_id", "")).strip()
            if not target or not message_id:
                continue
            try:
                client.delete_message(target, message_id)
                deleted_ids.add((_normalize_todus_number(target), message_id))
                deleted += 1
            except Exception as exc:
                failed += 1
                log.warning("No se pudo borrar el mensaje ToDus %s (%s).", message_id, type(exc).__name__)
        if deleted_ids:
            with _todus_sent_messages_lock:
                current_data = _load_json(TODUS_SENT_MESSAGES_FILE)
                current = current_data.get("messages", []) if isinstance(current_data, dict) else []
                if not isinstance(current, list):
                    current = []
                remaining = []
                for item in current:
                    if not isinstance(item, dict):
                        continue
                    key = (_normalize_todus_number(item.get("target", "")),
                           str(item.get("message_id", "")).strip())
                    if key not in deleted_ids:
                        remaining.append(item)
                _save_json(TODUS_SENT_MESSAGES_FILE, {"messages": remaining})
        return len(entries), deleted, failed


def todus_messages_for_delivery(user_id: int, task_id: str) -> list[dict]:
    """Return current-format ToDus records owned by this user/task, regardless of current phone."""
    with _todus_sent_messages_lock:
        data = _load_json(TODUS_SENT_MESSAGES_FILE)
        entries = data.get("messages", []) if isinstance(data, dict) else []
        def belongs(item: object) -> bool:
            if not isinstance(item, dict):
                return False
            try:
                record_user = int(item.get("user_id", 0) or 0)
            except (TypeError, ValueError):
                return False
            target = _normalize_todus_number(item.get("target", ""))
            return (record_user == int(user_id)
                    and str(item.get("task_id", "")) == str(task_id)
                    and bool(re.fullmatch(r"53\d{8}", target))
                    and bool(str(item.get("message_id", "")).strip()))
        return [dict(item) for item in entries if belongs(item)] if isinstance(entries, list) else []


def _delete_todus_message_with_retry(client, target: str, message_id: str,
                                     task_id: str) -> tuple[bool, object]:
    """Try once with the current ToDus session, then relogin and retry once."""
    try:
        client.delete_message(target, message_id)
        return True, client
    except Exception as first_error:
        log.warning("Falló el borrado ToDus task=%s message=%s (%s); se renovará la sesión.",
                    task_id, message_id, type(first_error).__name__)
    try:
        client = get_todus_client(force_relogin=True)
        client.delete_message(target, message_id)
        return True, client
    except Exception as retry_error:
        log.error("Falló el borrado ToDus tras renovar sesión task=%s message=%s (%s).",
                  task_id, message_id, type(retry_error).__name__, exc_info=True)
        return False, client


def delete_todus_messages_for_delivery(user_id: int, task_id: str, *,
                                      forget_on_success: bool = True) -> tuple[int, int, bool]:
    """Delete one owner's ToDus messages; retain references on partial failure.

    Larger metadata transactions can defer removing the registry rows until
    after their local commit.
    """
    with _todus_cleanup_lock:
        with _todus_sent_messages_lock:
            data = _load_json(TODUS_SENT_MESSAGES_FILE)
            entries = data.get("messages", []) if isinstance(data, dict) else []
        if not isinstance(entries, list):
            return 0, 0, False
        selected = []
        for item in entries:
            if not isinstance(item, dict):
                continue
            try:
                record_user = int(item.get("user_id", 0) or 0)
            except (TypeError, ValueError):
                continue
            target = _normalize_todus_number(item.get("target", ""))
            message_id = str(item.get("message_id", "")).strip()
            if (record_user == int(user_id) and str(item.get("task_id", "")) == str(task_id)
                    and re.fullmatch(r"53\d{8}", target) and message_id):
                selected.append(dict(item))
        if not selected:
            return 0, 0, False
        client = get_todus_client()
        deleted_ids = set()
        deleted = 0
        failed = 0
        for item in selected:
            target = _normalize_todus_number(item.get("target", ""))
            message_id = str(item.get("message_id", "")).strip()
            deleted_ok, client = _delete_todus_message_with_retry(
                client, target, message_id, task_id,
            )
            if deleted_ok:
                deleted_ids.add((target, message_id))
                deleted += 1
            else:
                failed += 1
        if deleted_ids and failed == 0 and deleted == len(selected) and forget_on_success:
            with _todus_sent_messages_lock:
                current_data = _load_json(TODUS_SENT_MESSAGES_FILE)
                current = current_data.get("messages", []) if isinstance(current_data, dict) else []
                if not isinstance(current, list):
                    current = []
                remaining = []
                for item in current:
                    if not isinstance(item, dict):
                        continue
                    try:
                        record_user = int(item.get("user_id", 0) or 0)
                    except (TypeError, ValueError):
                        record_user = 0
                    key = (_normalize_todus_number(item.get("target", "")),
                           str(item.get("message_id", "")).strip())
                    if (record_user == int(user_id)
                            and str(item.get("task_id", "")) == str(task_id)
                            and key in deleted_ids):
                        continue
                    remaining.append(item)
                _save_json(TODUS_SENT_MESSAGES_FILE, {"messages": remaining})
        return len(selected), deleted, failed == 0 and deleted == len(selected)


APP_TODUS_DELIVERY_RETENTION_SECONDS = 12 * 60 * 60


def _cleanup_timestamp(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    text = str(value or "").strip()
    if not text:
        return None
    try:
        numeric = float(text)
        return numeric if numeric > 0 else None
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def _app_delivery_message_snapshot(user_id: int, task_id: str,
                                   cutoff_epoch: float) -> list[dict] | None:
    """Return exact valid message rows, or None when association is incomplete/ambiguous."""
    with _todus_sent_messages_lock:
        data = _load_json(TODUS_SENT_MESSAGES_FILE)
        entries = data.get("messages", []) if isinstance(data, dict) else []
    if not isinstance(entries, list):
        return None
    selected: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()
    all_keys: dict[tuple[str, str], int] = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        target = _normalize_todus_number(item.get("target", ""))
        message_id = str(item.get("message_id", "")).strip()
        if target and message_id:
            key = (target, message_id)
            all_keys[key] = all_keys.get(key, 0) + 1
        if str(item.get("task_id", "")) != str(task_id):
            continue
        try:
            record_user = int(item.get("user_id", 0) or 0)
        except (TypeError, ValueError):
            return None
        if record_user != int(user_id):
            continue
        sent_at = _cleanup_timestamp(item.get("sent_at"))
        if (not re.fullmatch(r"53\d{8}", target) or not message_id
                or sent_at is None or sent_at > cutoff_epoch):
            return None
        key = (target, message_id)
        if key in seen_keys:
            return None
        seen_keys.add(key)
        selected.append(dict(item))
    if not selected or any(all_keys.get(key, 0) != 1 for key in seen_keys):
        return None
    return selected


def _forget_app_delivery_messages(user_id: int, task_id: str,
                                  expected: list[dict]) -> bool:
    """Forget IDs only if the registry still contains the exact committed snapshot."""
    with _todus_sent_messages_lock:
        data = _load_json(TODUS_SENT_MESSAGES_FILE)
        entries = data.get("messages", []) if isinstance(data, dict) else []
        if not isinstance(entries, list):
            return False
        current = []
        for item in entries:
            if not isinstance(item, dict):
                continue
            try:
                record_user = int(item.get("user_id", 0) or 0)
            except (TypeError, ValueError):
                continue
            if record_user == int(user_id) and str(item.get("task_id", "")) == str(task_id):
                current.append(dict(item))
        if current != expected:
            return False
        _save_json(TODUS_SENT_MESSAGES_FILE, {"messages": [
            item for item in entries if not (
                isinstance(item, dict)
                and str(item.get("task_id", "")) == str(task_id)
                and str(item.get("user_id", "")) == str(int(user_id))
            )
        ]})
        return True


async def cleanup_expired_app_todus_deliveries(application: Application, *,
                                               now_epoch: float | None = None
                                               ) -> tuple[int, int, int, int]:
    """Delete APK ToDus deliveries older than 12 h; leave ambiguous records untouched."""
    now_epoch = float(now_epoch if now_epoch is not None else time.time())
    cutoff_epoch = now_epoch - APP_TODUS_DELIVERY_RETENTION_SECONDS
    snapshot = sync_api.all_deliveries_snapshot()
    deleted_deliveries = skipped = failed = checked = 0
    manager: FairTaskQueue | None = application.bot_data.get("task_queue")
    for user_key, rows in snapshot.items():
        try:
            user_id = int(user_key)
        except (TypeError, ValueError):
            continue
        if user_id <= 0 or not isinstance(rows, list):
            continue
        task_counts: dict[str, int] = {}
        for item in rows:
            if isinstance(item, dict) and isinstance(item.get("task_id"), str):
                key = item["task_id"]
                task_counts[key] = task_counts.get(key, 0) + 1
        for row in rows:
            if not isinstance(row, dict) or row.get("kind") not in {"app_download", "app_update"}:
                continue
            checked += 1
            task_id = row.get("task_id")
            parts = row.get("parts")
            created_at = _cleanup_timestamp(row.get("created_at"))
            if (row.get("source") != "tod4s3_bot"
                    or row.get("storage_backend") != "todus_native"
                    or row.get("remote_delete_supported") is not True
                    or not isinstance(task_id, str) or not task_id.strip()
                    or task_counts.get(task_id) != 1
                    or not isinstance(parts, list) or not parts
                    or any(not isinstance(part, str) or not part.startswith("https://") for part in parts)
                    or len(set(parts)) != len(parts)
                    or created_at is None or created_at > cutoff_epoch):
                skipped += 1
                continue

            messages = _app_delivery_message_snapshot(user_id, task_id, cutoff_epoch)
            if messages is None or len(messages) != len(parts):
                skipped += 1
                continue
            history_snapshot = all_task_history()
            history_rows = history_snapshot.get(str(user_id), [])
            if not isinstance(history_rows, list):
                history_rows = []
            matching_history = [entry for entry in history_rows
                                if isinstance(entry, dict) and entry.get("task_id") == task_id]
            if len(matching_history) > 1:
                skipped += 1
                continue
            if manager is not None:
                async with manager.lock:
                    related_jobs = [job for job in manager.jobs.values()
                                    if job.user_id == user_id and job.task_id == task_id]
                    if any(job.state != "done" or job.submission_source != "android_app"
                           for job in related_jobs):
                        skipped += 1
                        continue

            selected, deleted, ok = await asyncio.to_thread(
                delete_todus_messages_for_delivery,
                user_id, task_id, forget_on_success=False,
            )
            if not ok or selected != len(parts) or deleted != len(parts):
                failed += 1
                log.warning("Limpieza APK omitida tras fallo remoto user=%s task=%s deleted=%d/%d",
                            user_id, task_id, deleted, len(parts))
                continue

            committed = False
            with _HISTORY_LOCK, sync_api._LOCK:
                current_history = _load_json(HISTORY_DATA_FILE)
                current_rows = current_history.get(str(user_id), [])
                if not isinstance(current_rows, list):
                    current_rows = []
                current_matching = [entry for entry in current_rows
                                    if isinstance(entry, dict) and entry.get("task_id") == task_id]
                if (current_matching == matching_history
                        and sync_api.delivery_for_user(user_id, task_id) == row):
                    history_backup = copy.deepcopy(current_history)
                    if matching_history:
                        remaining = [entry for entry in current_rows
                                     if not (isinstance(entry, dict) and entry.get("task_id") == task_id)]
                        if remaining:
                            current_history[str(user_id)] = remaining
                        else:
                            current_history.pop(str(user_id), None)
                        _save_json(HISTORY_DATA_FILE, current_history)
                    if sync_api.remove_delivery_for_user(user_id, task_id, row):
                        committed = True
                    elif matching_history:
                        _save_json(HISTORY_DATA_FILE, history_backup)

            if not committed:
                failed += 1
                log.warning("La entrega remota se borró pero su registro cambió; se conserva para revisión user=%s task=%s",
                            user_id, task_id)
                continue
            if not _forget_app_delivery_messages(user_id, task_id, messages):
                log.warning("No se pudo retirar el registro local de IDs ya borrados user=%s task=%s",
                            user_id, task_id)
            deleted_deliveries += 1

    if deleted_deliveries:
        schedule_data_backup(application, "limpieza automática de entregas APK ToDus")
    return checked, deleted_deliveries, skipped, failed


def delete_todus_messages_for_user(user_id: int) -> tuple[int, int, bool]:
    """Delete only bot-sent ToDus messages explicitly bound to this Telegram user."""
    with _todus_cleanup_lock:
        with _todus_sent_messages_lock:
            data = _load_json(TODUS_SENT_MESSAGES_FILE)
            entries = data.get("messages", []) if isinstance(data, dict) else []
        if not isinstance(entries, list):
            return 0, 0, False
        selected = []
        for item in entries:
            if not isinstance(item, dict) or not item.get("message_id"):
                continue
            try:
                if int(item.get("user_id", 0) or 0) == int(user_id):
                    target = _normalize_todus_number(item.get("target", ""))
                    if re.fullmatch(r"53\d{8}", target):
                        selected.append(dict(item))
            except (TypeError, ValueError):
                continue
        if not selected:
            return 0, 0, True
        client = get_todus_client()
        deleted_ids = set()
        deleted = 0
        failed = 0
        for item in selected:
            target = _normalize_todus_number(item.get("target", ""))
            message_id = str(item.get("message_id", "")).strip()
            deleted_ok, client = _delete_todus_message_with_retry(
                client, target, message_id, "user-clear",
            )
            if deleted_ok:
                deleted_ids.add((target, message_id))
                deleted += 1
            else:
                failed += 1
        if deleted_ids:
            with _todus_sent_messages_lock:
                current_data = _load_json(TODUS_SENT_MESSAGES_FILE)
                current = current_data.get("messages", []) if isinstance(current_data, dict) else []
                if not isinstance(current, list):
                    current = []
                remaining = []
                for item in current:
                    if not isinstance(item, dict):
                        continue
                    try:
                        record_user = int(item.get("user_id", 0) or 0)
                    except (TypeError, ValueError):
                        record_user = 0
                    key = (_normalize_todus_number(item.get("target", "")),
                           str(item.get("message_id", "")).strip())
                    if record_user == int(user_id) and key in deleted_ids:
                        continue
                    remaining.append(item)
                _save_json(TODUS_SENT_MESSAGES_FILE, {"messages": remaining})
        return len(selected), deleted, failed == 0 and deleted == len(selected)


def get_todus_bot_phone() -> str:
    if TODUS_BOT_PHONE:
        return TODUS_BOT_PHONE
    data = _load_json(TODUS_AUTH_FILE)
    return _normalize_todus_number(data.get("phone", "")) if isinstance(data, dict) else ""


def persist_todus_auth(client=None) -> None:
    phone = _normalize_todus_number(TODUS_BOT_PHONE)
    if not phone:
        return
    auth_data = {
        "phone": phone,
        "saved_at": datetime.now(timezone.utc).isoformat(),
    }
    token = str(getattr(client, "token", "") or "") if client is not None else ""
    if token:
        auth_data["token"] = token
    _save_json(TODUS_AUTH_FILE, auth_data)
    try:
        Path(TODUS_AUTH_FILE).chmod(0o600)
    except OSError:
        pass


# Compatibilidad para llamadas antiguas del proyecto.
def persist_todus_bot_phone() -> None:
    persist_todus_auth()


def _login_todus_with_retry(client, attempts: int = 3) -> None:
    """Reintenta el login ante caídas temporales de auth.todus.cu."""
    last_error = None
    for attempt in range(max(1, attempts)):
        try:
            client.login()
            return
        except Exception as exc:
            last_error = exc
            if attempt + 1 < attempts:
                delay = min(12, 2 ** (attempt + 1))
                log.warning(
                    "Login ToDus no disponible; reintento %d/%d en %ss (%s).",
                    attempt + 2, attempts, delay, type(exc).__name__,
                )
                time.sleep(delay)
    raise RuntimeError(
        "ToDus no está disponible temporalmente. Espera unos segundos y vuelve a intentar."
    ) from last_error


def get_todus_client(force_relogin: bool = False):
    """Cliente ToDus del bot, autenticado; re-login automático si caduca."""
    global _todus_client
    with _todus_client_lock:
        from todus import ToDusClient2
        if _todus_client is None:
            phone = get_todus_bot_phone()
            if not (phone and TODUS_BOT_PASSWORD):
                raise RuntimeError("Falta configurar TODUS_PHONE y TODUS_PASSWORD.")
            _todus_client = ToDusClient2(phone, TODUS_BOT_PASSWORD)
            saved_auth = _load_json(TODUS_AUTH_FILE)
            saved_token = saved_auth.get("token", "") if isinstance(saved_auth, dict) else ""
            if saved_token:
                _todus_client._token = str(saved_token)
                log.info("Sesión ToDus reutilizada desde el respaldo local.")
            else:
                _login_todus_with_retry(_todus_client)
                persist_todus_auth(_todus_client)
        elif force_relogin:
            _login_todus_with_retry(_todus_client)
            persist_todus_auth(_todus_client)
    return _todus_client


def _todus_file_type(filename: str):
    from todus.types import FileType
    ext = Path(filename).suffix.lower()
    if ext in {".mp4", ".mkv", ".avi", ".mov", ".webm"}:
        return FileType.VIDEO
    if ext in {".mp3", ".m4a", ".wav", ".ogg", ".opus", ".flac"}:
        return FileType.AUDIO
    if ext in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
        return FileType.PICTURE
    return FileType.FILE


def deliver_part_via_todus(part_path: Path, part_name: str, part_size: int,
                           target_number: str, user_id: int | None = None,
                           task_id: str | None = None) -> str:
    """Sube el archivo real con ToDus y lo manda al chat del usuario.

    ``ToDusClient2.upload_file`` recibe bytes, no una ruta. Para no cargar
    partes grandes completas en memoria, reservamos la subida y enviamos el
    archivo mediante PUT en streaming.
    """
    client = get_todus_client()
    file_type = _todus_file_type(part_name)
    from todus.types import FileType
    actual_size = part_path.stat().st_size
    if actual_size != part_size:
        log.warning("El tamaño informado para la parte ToDus no coincide con el archivo; se usará el tamaño real.")
        part_size = actual_size
    last_error = None
    last_stage = "reserve"
    for attempt in range(2):
        try:
            last_stage = "reserve"
            upload_url, download_url = client.reserve_upload_url(
                part_size, file_type, file_name=part_name,
            )
            last_stage = "upload_put"
            version_name = str(getattr(client, "version_name", "") or "").strip()
            if not version_name:
                raise RuntimeError("Falta la versión ToDus para subir el archivo.")
            with part_path.open("rb") as handle:
                response = client.session.put(
                    upload_url,
                    data=handle,
                    headers={
                        "Content-Type": "image/jpeg" if file_type == FileType.PICTURE else "application/octet-stream",
                        "Content-Length": str(part_size),
                        "User-Agent": f"ToDus {version_name} HTTP-Upload",
                    },
                    timeout=3600,
                )
                response.raise_for_status()
            last_stage = "send_message"
            message_id = client.send_file_message(
                target_number, download_url, file_type,
                caption=part_name, file_name=part_name, file_size=part_size,
            )
            record_todus_sent_message(target_number, message_id, user_id, task_id)
            return download_url
        except Exception as exc:
            last_error = exc
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            log.warning(
                "Fallo de entrega ToDus en etapa %s (intento %d/2; %s; HTTP %s).",
                last_stage, attempt + 1, type(exc).__name__,
                status_code if status_code is not None else "sin código",
            )
            if attempt == 0:
                client = get_todus_client(force_relogin=True)
    raise RuntimeError(f"No se pudo enviar el archivo por ToDus: {type(last_error).__name__}") from last_error


if DELIVERY_MODE == "todus" and not (TODUS_BOT_PHONE and TODUS_BOT_PASSWORD):
    log.warning("DELIVERY_MODE=todus sin TODUS_PHONE/TODUS_PASSWORD; uso 'chat'.")
    DELIVERY_MODE = "chat"


async def send_task_links(job: TransferTask, bot_obj, chat_id: int | None = None) -> None:
    target_chat = chat_id or job.chat_id
    urls = sorted(job.part_urls.items())
    if not urls:
        await bot_obj.send_message(chat_id=target_chat, text=sc("No hay enlaces."))
        return
    total = len(urls)
    for i, url in urls:
        part_name = _part_filename(job.filename or "archivo", i + 1, total)
        await bot_obj.send_message(
            chat_id=target_chat,
            text=card(f"📎 parte {i + 1}/{total}", [part_name, "", f"{{mono:{url}}}"]),
            reply_markup=download_keyboard(url),
            disable_web_page_preview=True,
        )


async def send_copy_links(job: TransferTask, bot_obj, chat_id: int) -> None:
    urls = sorted(job.part_urls.items())
    if not urls:
        await bot_obj.send_message(chat_id=chat_id, text=sc("No hay enlaces."))
        return
    lines = []
    for i, url in urls:
        part_name = _part_filename(job.filename or "archivo", i + 1, len(urls))
        lines.append(f"{part_name}\n{url}")
    full = card("🔗 enlaces", ["Selecciona y copia:"]) + "\n\n" + "\n\n".join(lines)
    if len(full) <= 4000:
        await bot_obj.send_message(chat_id=chat_id, text=full, disable_web_page_preview=True)
    else:
        await bot_obj.send_message(chat_id=chat_id, text=card("🔗 enlaces", ["Enviando por partes..."]))
        for line in lines:
            await bot_obj.send_message(chat_id=chat_id, text=line, disable_web_page_preview=True)


def _part_filename(filename: str, index: int, total: int) -> str:
    if total == 1:
        return filename
    path = Path(filename)
    return f"{path.stem}.part{index:03d}{path.suffix}"


def link_txt_filename(filename: str | None) -> str:
    stem = Path(filename or "archivo").stem
    return f"{clean_filename(stem, 'archivo')}.txt"


def split_into_parts(source: Path, filename: str, work_dir: Path, part_size: int) -> list[Path]:
    size = source.stat().st_size
    if size <= part_size:
        return [source]
    work_dir.mkdir(parents=True, exist_ok=True)
    result = []
    with source.open("rb") as inp:
        index = 1
        total_parts = (size + part_size - 1) // part_size
        while True:
            target = work_dir / _part_filename(filename, index, total_parts)
            written = 0
            with target.open("wb") as out:
                while written < part_size:
                    chunk = inp.read(min(1024 * 1024, part_size - written))
                    if not chunk:
                        break
                    out.write(chunk)
                    written += len(chunk)
            if not written:
                target.unlink(missing_ok=True)
                break
            result.append(target)
            index += 1
    return result


async def _edit_task_status(job: TransferTask, text: str) -> None:
    try:
        await job.status_message.edit_text(text, reply_markup=task_keyboard(job))
    except Exception:
        log.debug("No se pudo actualizar %s", job.task_id, exc_info=True)


async def enqueue_transfer(update: Update, context: ContextTypes.DEFAULT_TYPE, *,
                           source_kind: str, source_url: str | None = None,
                           delivery_mode: str | None = None,
                           video_quality: str | int | None = None,
                           audio_only: bool = False,
                           audio_quality: str | int | None = None) -> None:
    message, user = update.effective_message, update.effective_user
    if not message or not user:
        return
    # Las URLs no siempre exponen su tamaño antes de descargarse. Aun así,
    # una cuenta Gratis agotada no debe crear otra tarea ni consumir ancho de
    # banda antes de recibir el aviso de cuota.
    if not (is_owner(user.id) or get_user_plan(user.id) == "premium"):
        if get_remaining_quota(user.id) <= 0:
            await message.reply_text(quota_exhausted_text(user.id), reply_markup=quota_exhausted_keyboard())
            return
    # Ignora destinos antiguos guardados en sesiones del bot: S3 ya no se ofrece.
    selected_mode = "todus"
    selected_quality = normalize_video_quality(
        video_quality if video_quality is not None else
        (getattr(context, "user_data", {}) or {}).get("download_video_quality", DEFAULT_VIDEO_QUALITY)
    )
    selected_audio_quality = normalize_audio_quality(audio_quality)
    placeholder = await message.reply_text(
        card("⏳ en cola", ["Esperando turno..."]),
    )
    job = TransferTask(
        user_id=user.id, chat_id=message.chat_id, source_kind=source_kind,
        source_message=message, status_message=placeholder, source_url=source_url,
        delivery_mode=selected_mode,
        video_quality=selected_quality,
        audio_only=audio_only,
        audio_quality=selected_audio_quality,
        username=f"@{user.username}" if user.username else None,
        display_name=getattr(user, "full_name", None),
        priority=int(get_plan_info(get_user_plan(user.id)).get("rank", 0)),
    )
    manager: FairTaskQueue = context.application.bot_data["task_queue"]
    if not await manager.enqueue(job, get_user_queue_limit(user.id)):
        await placeholder.edit_text(
            card("🚫 cupo completo", [
                f"Tu plan permite {get_user_queue_limit(user.id)} tareas",
                "en tu cola personal.",
                "",
                "Espera a que termine una",
                "o mejora tu plan.",
            ]),
        )
        return
    ensure_task_workers(context.application)
    await _edit_task_status(job, card("⏳ en cola", ["Esperando turno..."]))


def is_retryable_transfer_error(error: BaseException) -> bool:
    """Identifica fallos transitorios sin reintentar enlaces inválidos o límites."""
    if isinstance(error, (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError, ConnectionError, TimedOut)):
        return True
    text = str(error).lower()
    return any(marker in text for marker in (
        "http 429", "http 500", "http 502", "http 503", "http 504",
        "temporarily", "temporalmente", "timed out", "timeout",
        "connection reset", "connection refused", "server disconnected",
        "todus no está disponible",
    ))


async def process_task(job: TransferTask, application: Application) -> None:
    delivery_mode = "todus"
    if job.cancel_requested:
        job.set_state("paused")
        await _edit_task_status(job, task_detail_text(job))
        return
    temp_path = Path(job.temp_path) if job.temp_path else None
    progress_state = {"started": time.monotonic(), "last": 0.0, "last_bucket": -1}
    quota_reserved = False
    quota_file_limit: int | None = None

    async def report_download_progress(received, total):
        now = time.monotonic()
        percent = min(100, int(received * 100 / total)) if total else 0
        bucket = percent // 5
        if (total and percent < 100 and bucket <= progress_state["last_bucket"]) or now - progress_state["last"] < 1.5:
            return
        if progress_state["last"] == 0:
            progress_state["started"] = now
        progress_state["last"] = now
        progress_state["last_bucket"] = bucket
        elapsed = max(0.1, now - progress_state["started"])
        speed = received / MIB / elapsed
        eta = (total - received) / (speed * MIB) if total and speed > 0 else None
        try:
            await job.status_message.edit_text(
                download_progress_text(received, total, speed, eta),
                reply_markup=task_keyboard(job),
            )
        except Exception:
            pass

    try:
        max_mib = env_int("MAX_FILE_SIZE_MIB", 0, minimum=0)
        configured_max_bytes = max_mib * MIB if max_mib else None
        quota_file_limit = available_transfer_size_limit(
            application, job.user_id, job.task_id, None,
        )
        max_bytes = configured_max_bytes
        if quota_file_limit is not None:
            max_bytes = quota_file_limit if max_bytes is None else min(max_bytes, quota_file_limit)
            if quota_file_limit <= 0:
                raise ValueError(quota_exhausted_text(job.user_id))
        if not (is_owner(job.user_id) or get_user_plan(job.user_id) == "premium"):
            reservation_limit = max_bytes if max_bytes is not None else quota_file_limit
            if reservation_limit is None:
                reservation_limit = get_remaining_quota(job.user_id)
            ok, err_msg = reserve_data_quota(
                application, job.user_id, job.task_id, int(reservation_limit),
            )
            if not ok:
                raise ValueError(err_msg)
            quota_reserved = True
        if job.source_kind == "media" and job.source_message and max_bytes is not None:
            source_size_hint = None
            for media_name in ("document", "video", "animation", "audio", "voice", "video_note"):
                media = getattr(job.source_message, media_name, None)
                if media:
                    source_size_hint = getattr(media, "file_size", None)
                    break
            if not source_size_hint and getattr(job.source_message, "photo", None):
                source_size_hint = getattr(job.source_message.photo[-1], "file_size", None)
            if source_size_hint and source_size_hint > max_bytes:
                if quota_file_limit is not None and source_size_hint > quota_file_limit:
                    raise ValueError(quota_exhausted_text(job.user_id))
                raise ValueError(f"Supera {_size_label(max_bytes, 0)}")
        if temp_path is None or not temp_path.exists() or not job.download_complete:
            job.set_state("downloading")
            await _edit_task_status(job, card("📥 descargando", [
                f"Iniciando descarga de audio MP3 ({job.audio_quality} kbps)..." if job.audio_only else
                f"Iniciando descarga de video (hasta {download_quality_label(job.video_quality)} MP4)...",
            ]))
            if job.source_kind == "url":
                source_url = job.source_url or ""
                platform_url = await asyncio.to_thread(is_supported_platform_url, source_url)
                special_url = await asyncio.to_thread(is_special_site_url, source_url)
                seconds = env_int("MAX_TRANSFER_HOURS", 24) * 3600
                loop = asyncio.get_running_loop()
                progress_gate_lock = threading.Lock()
                progress_gate = {"last": 0.0, "bucket": -1}

                def platform_progress(received, total):
                    now = time.monotonic()
                    percent = min(100, int(received * 100 / total)) if total else 0
                    bucket = percent // 5
                    with progress_gate_lock:
                        if now - progress_gate["last"] < 1.5:
                            return
                        if total and percent < 100 and bucket <= progress_gate["bucket"]:
                            return
                        progress_gate["last"] = now
                        progress_gate["bucket"] = bucket
                    future = asyncio.run_coroutine_threadsafe(
                        report_download_progress(received, total), loop
                    )
                    try:
                        future.result(timeout=15)
                    except Exception:
                        pass

                if special_url or platform_url:
                    platform_dir = Path(tempfile.mkdtemp(prefix="tg-platform-"))
                    try:
                        if special_url:
                            temp_path, filename, size = await asyncio.to_thread(
                                download_special_site,
                                source_url,
                                platform_dir,
                                max_bytes=max_bytes,
                                max_duration_seconds=seconds,
                                progress_hook=platform_progress,
                                is_cancelled=lambda: job.cancel_requested,
                            )
                        else:
                            try:
                                temp_path, filename, size = await asyncio.to_thread(
                                    download_platform_video,
                                    source_url,
                                    platform_dir,
                                    max_bytes=max_bytes,
                                    max_duration_seconds=seconds,
                                    video_quality=job.video_quality,
                                    audio_only=job.audio_only,
                                    audio_quality=job.audio_quality,
                                    progress_hook=platform_progress,
                                    is_cancelled=lambda: job.cancel_requested,
                                )
                            except Exception as platform_error:
                                is_public_page_fallback = (
                                    await asyncio.to_thread(is_facebook_url, source_url)
                                    or await asyncio.to_thread(is_instagram_url, source_url)
                                )
                                if not is_public_page_fallback:
                                    raise
                                try:
                                    temp_path, filename, size = await asyncio.to_thread(
                                        download_public_page_media,
                                        source_url,
                                        platform_dir,
                                        max_bytes=max_bytes,
                                        max_duration_seconds=seconds,
                                        progress_hook=platform_progress,
                                        is_cancelled=lambda: job.cancel_requested,
                                    )
                                except Exception as page_error:
                                    site_name = (
                                        "Facebook" if await asyncio.to_thread(is_facebook_url, source_url)
                                        else "Instagram"
                                    )
                                    raise ValueError(
                                        f"{site_name} no pudo resolverse con el extractor principal "
                                        f"({platform_error}); tampoco se encontró un archivo público "
                                        f"en la página ({page_error})."
                                    ) from platform_error
                    except Exception:
                        shutil.rmtree(platform_dir, ignore_errors=True)
                        raise
                else:
                    seconds = env_int("MAX_TRANSFER_HOURS", 24) * 3600
                    if temp_path is None:
                        partial = tempfile.NamedTemporaryFile(prefix="tg-download-", suffix=".part", delete=False)
                        partial.close()
                        temp_path = Path(partial.name)
                        job.temp_path = str(temp_path)
                    async with aiohttp.ClientSession(
                        connector=aiohttp.TCPConnector(resolver=PublicOnlyResolver(), use_dns_cache=False),
                        timeout=aiohttp.ClientTimeout(total=seconds, connect=30, sock_read=180),
                        trust_env=False, auto_decompress=False,
                        headers={"Accept-Encoding": "identity", "User-Agent": "JK-Bot/2.0"},
                    ) as session:
                        try:
                            temp_path, filename, size = await download_to_temp(
                                session, source_url, report_download_progress, max_bytes,
                                is_cancelled=lambda: job.cancel_requested,
                                partial_path=temp_path,
                            )
                        except ValueError as direct_error:
                            if "página web, no un archivo directo" not in str(direct_error).lower():
                                raise
                            page_dir = Path(tempfile.mkdtemp(prefix="tg-platform-"))
                            try:
                                temp_path, filename, size = await asyncio.to_thread(
                                    download_public_page_media,
                                    source_url,
                                    page_dir,
                                    max_bytes=max_bytes,
                                    max_duration_seconds=seconds,
                                    progress_hook=platform_progress,
                                    is_cancelled=lambda: job.cancel_requested,
                                )
                                job.temp_path = str(temp_path)
                            except Exception:
                                shutil.rmtree(page_dir, ignore_errors=True)
                                raise
            else:
                temp_path, filename, size = await download_telegram_media(
                    job.source_message, application.bot_data.get("mtproto_client"),
                    report_download_progress,
                    local_bot_api=application.bot_data.get("local_bot_api", False),
                    mtproto_message_cache=application.bot_data.get("mtproto_message_cache"),
                    max_bytes=max_bytes,
                )
            job.temp_path, job.filename, job.size = str(temp_path), filename, size
            job.download_complete = True
        else:
            filename, size = job.filename or temp_path.name, job.size or temp_path.stat().st_size

        validate_downloaded_file(temp_path, filename)
        quota_size = size
        if max_bytes is not None and size > max_bytes and not is_owner(job.user_id):
            temp_path.unlink(missing_ok=True)
            if temp_path.parent.name.startswith("tg-platform-"):
                shutil.rmtree(temp_path.parent, ignore_errors=True)
            job.temp_path = None
            if quota_file_limit is not None and size > quota_file_limit:
                raise ValueError(quota_exhausted_text(job.user_id))
            raise ValueError(f"Supera {_size_label(max_bytes, 0)}")

        if quota_reserved and not resize_data_quota_reservation(
            application, job.user_id, job.task_id, quota_size,
        ):
            raise ValueError(quota_exhausted_text(job.user_id))

        if job.cancel_requested:
            job.set_state("paused")
            await _edit_task_status(job, task_detail_text(job))
            return

        # El tamaño configurable se mantiene para el modo chat, pero ToDus
        # usa partes pequeñas para reducir fallos durante la descarga y unión.
        part_size = env_int("MAX_PART_SIZE_MIB", 1900) * MIB
        if (delivery_mode == "chat") and not application.bot_data.get("local_bot_api", False):
            # Sin un servidor local de Bot API, el límite de documentos es 50 MiB.
            part_size = min(part_size, BOT_API_SEND_LIMIT - 2 * MIB)
        if delivery_mode == "todus":
            # 250 MiB por parte: no comprime el archivo, pero hace más estable
            # la descarga y la reconstrucción en teléfonos con conexión irregular.
            part_size = min(part_size, 250 * MIB)
        if not job.part_paths or any(not Path(p).exists() for p in job.part_paths):
            part_dir = Path(os.getenv("TMPDIR", "/tmp")) / f"jk-task-{job.task_id}"
            parts = await asyncio.to_thread(split_into_parts, temp_path, filename, part_dir, part_size)
            job.part_paths = [str(p) for p in parts]
        for index, part_path_str in enumerate(job.part_paths):
            if index in job.part_urls:
                continue
            if job.cancel_requested:
                job.set_state("paused")
                await _edit_task_status(job, task_detail_text(job))
                return
            part_path = Path(part_path_str)
            part_name = _part_filename(filename, index + 1, len(job.part_paths))
            job.set_state("uploading")
            await _edit_task_status(job, card("📤 subiendo", [
                part_name[:24],
                f"Parte {index + 1}/{len(job.part_paths)}",
            ]))
            try:
                part_total = part_path.stat().st_size
            except OSError:
                part_total = 0
            if part_total:
                try:
                    await job.status_message.edit_text(card("📤 subiendo", [
                        part_name[:24],
                        f"Parte {index + 1}/{len(job.part_paths)}",
                    ]))
                except Exception:
                    log.debug("No se pudo mostrar el inicio de subida %s", job.task_id, exc_info=True)
            if delivery_mode == "chat":
                await send_document_to_chat(
                    job, application.bot, part_path, part_name,
                    index, len(job.part_paths),
                )
                job.part_urls[index] = ""
            elif delivery_mode == "todus":
                target_number = get_user_todus_number(job.user_id)
                if not target_number:
                    raise ValueError(
                        "Falta tu número de ToDus. Envía /todus <tu número> "
                        "y vuelve a crear la tarea."
                    )
                try:
                    await job.status_message.edit_text(card("📤 subiendo a todus", [
                        part_name[:24],
                        f"Parte {index + 1}/{len(job.part_paths)}",
                        f"📱 {target_number}",
                    ]))
                except Exception:
                    pass
                link = await asyncio.to_thread(
                    deliver_part_via_todus, part_path, part_name,
                    part_total, target_number, job.user_id, job.task_id,
                )
                job.part_urls[index] = link
            else:
                link, _ = await upload_to_todus_s3_with_progress(
                    job.status_message, part_path, part_name, job.user_id,
                    reply_markup=lambda: task_keyboard(job),
                    is_cancelled=lambda: job.cancel_requested,
                    object_prefix=S3_UPLOAD_PREFIX if job.delivery_mode == "s3" else None,
                )
                job.part_urls[index] = link
            if job.cancel_requested:
                job.set_state("paused")
                await _edit_task_status(job, task_detail_text(job))
                return

        try:
            add_daily_usage(job.user_id, quota_size)
        except Exception as e:
            log.error(f"Error no crítico al actualizar cuota: {e}")

        # 💾 Guardar en historial persistente con TTL según el destino o el plan.
        completed_at = datetime.now(timezone.utc)
        storage_hours = storage_duration_hours_for_task(job)
        s3_ttl_override = (
            storage_hours
            if job.delivery_mode == "s3"
            else None
        )
        stored_expiry = storage_expiry(job.user_id, completed_at, hours=s3_ttl_override)
        expires_at = stored_expiry.isoformat() if stored_expiry else None
        try:
            save_task_history(job.user_id, {
                "task_id": job.task_id,
                "filename": filename,
                "size": size,
                "parts": len(job.part_urls),
                "urls": [job.part_urls[i] for i in sorted(job.part_urls.keys()) if job.part_urls[i]],
                "completed_at": completed_at.isoformat(),
                "expires_at": expires_at,
                "storage_duration_hours": storage_hours,
                "duration": max(0, job.updated_at - job.created_at),
                "state": "done",
            })
        except Exception as e:
            log.error(f"Error guardando historial: {e}")

        if delivery_mode == "todus":
            try:
                delivered_parts = [job.part_urls[i] for i in sorted(job.part_urls) if job.part_urls[i]]
                registered_messages = todus_messages_for_delivery(job.user_id, job.task_id)
                record_delivery(
                    job.user_id,
                    job.task_id,
                    filename,
                    size,
                    delivered_parts,
                    remote_delete_supported=len(registered_messages) == len(delivered_parts),
                    kind=("app_download" if job.submission_source == "android_app"
                          else "bot_delivery"),
                )
            except Exception as e:
                log.warning("No se pudo publicar la entrega para Tod4S3 Sync: %s", type(e).__name__)

        schedule_data_backup(application, "subida completada")
        job.set_state("done")
        links = sorted((i, u) for i, u in job.part_urls.items() if u)
        if delivery_mode == "chat":
            final_keyboard = None
        elif len(links) == 1:
            final_keyboard = result_keyboard(links[0][1], job.task_id)
        else:
            final_keyboard = result_multi_keyboard(job.task_id)
        if delivery_mode == "chat":
            await job.status_message.edit_text(card("✅ archivo listo", [
                "Ya está en este chat ☝️",
                "",
                f"📄 {(filename or 'archivo')[:42]}",
                f"📦 Tamaño: {_size_label(size)}",
                f"🧩 Partes enviadas: {len(job.part_urls)}",
                "",
                "Si fueron varias partes, une con HJSplit",
                "o el programa que prefieras.",
            ]))
        elif delivery_mode == "todus":
            await job.status_message.edit_text(card("✅ archivo listo", [
                "Ya está en tu ToDus 📲",
                "",
                f"📄 {(filename or 'archivo')[:42]}",
                f"📦 Tamaño: {_size_label(size)}",
                f"📱 Número: {get_user_todus_number(job.user_id)}",
                f"🧩 Partes: {len(job.part_urls)}",
                "",
                "Ábrelo en ToDus y púlsalo",
                "para descargarlo (tráfico nacional).",
                "Si ves .part001, .part002, etc.,",
                "descarga todas antes de unirlas; no",
                "intentes extraer una parte por separado.",
                "En ZArchiver usa Unir/Combinar partes.",
            ]))
            await publish_channel_notice(
                application.bot,
                "📤 ENVÍO COMPLETADO",
                [
                    f"👤 Destinatario: {task_public_user_label(job)}",
                    f"📦 Tamaño enviado: {_size_label(size)}",
                    "✅ Entrega completada por ToDus.",
                ],
                include_site_promo=True,
            )
        else:
            await job.status_message.edit_text(
                transfer_complete_text(
                    filename=filename,
                    size=size,
                    parts=len(links),
                    duration=max(0, job.updated_at - job.created_at),
                    expires_at=expires_at,
                    link_url=links[0][1] if delivery_mode == "s3" and len(links) == 1 else None,
                ),
                reply_markup=final_keyboard,
                disable_web_page_preview=True,
            )
            await publish_channel_notice(
                application.bot,
                "📥 DESCARGA COMPLETADA",
                [
                    f"👤 Solicitante: {task_public_user_label(job)}",
                    f"📦 Tamaño: {_size_label(size)}",
                    "✅ Archivo listo para descargar.",
                ],
                reply_markup=channel_download_keyboard([url for _, url in links]),
                include_site_promo=True,
            )
        if temp_path:
            temp_path.unlink(missing_ok=True)
            if temp_path.parent.name.startswith("tg-platform-"):
                shutil.rmtree(temp_path.parent, ignore_errors=True)
            elif temp_path.parent.name.startswith("premium-compressed-"):
                shutil.rmtree(temp_path.parent, ignore_errors=True)
            job.temp_path = None
        if job.part_paths and len(job.part_paths) > 1:
            shutil.rmtree(Path(job.part_paths[0]).parent, ignore_errors=True)
    except Exception as exc:
        log.exception("Transfer failed user=%s task=%s", job.user_id, job.task_id)
        if job.cancel_requested:
            job.set_state("paused")
        elif (
            job.state != "done"
            and job.retry_count < max(0, env_int("MAX_AUTO_RETRIES", 2))
            and is_retryable_transfer_error(exc)
        ):
            job.retry_count += 1
            retry_delay = min(8, 2 ** job.retry_count)
            job.error = f"Fallo temporal; reintento {job.retry_count} en {retry_delay} s."
            job.set_state("queued")
            await _edit_task_status(job, card("🔁 reintento automático", [
                "El servicio respondió con un error temporal.",
                f"Reintentando {job.retry_count}/{max(0, env_int('MAX_AUTO_RETRIES', 2))}...",
            ]))
            await asyncio.sleep(retry_delay)
            await application.bot_data["task_queue"].requeue(job)
            return
        else:
            error_text = str(exc)
            if (quota_file_limit is not None and max_bytes == quota_file_limit
                    and any(word in error_text.casefold() for word in ("size", "tamaño", "bytes", "limit"))):
                error_text = quota_exhausted_text(job.user_id)
            if "HTTP 502" in error_text and "Sandbox does not exist" in error_text:
                error_text = (
                    "HTTP 502: el enlace apunta a un sandbox de Manus terminado. "
                    "Genera un enlace nuevo o envía el archivo directamente al bot."
                )
            elif "HTTP 502" in error_text:
                error_text = "HTTP 502: el servidor del enlace no está disponible ahora; prueba con otro enlace directo."
            elif "ToDus no está disponible temporalmente" in error_text or "auth.todus.cu" in error_text:
                error_text = "ToDus está temporalmente fuera de servicio. Espera unos segundos y vuelve a intentarlo."
            job.error = error_text[:200]
            job.set_state("error")
        await _edit_task_status(job, task_detail_text(job))
    finally:
        if quota_reserved:
            release_data_quota_reservation(application, job.user_id, job.task_id)


async def task_worker(application: Application) -> None:
    manager: FairTaskQueue = application.bot_data["task_queue"]
    while True:
        try:
            job = await manager.take()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Task worker falló al reclamar una tarea; reintentará en 1 s")
            await asyncio.sleep(1)
            continue
        try:
            await process_task(job, application)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("Excepción no controlada en worker user=%s task=%s", job.user_id, job.task_id)
            if job.cancel_requested:
                job.set_state("paused")
            else:
                job.error = f"Fallo interno inesperado ({type(exc).__name__}). Puedes reintentar."
                job.set_state("error")
            try:
                await _edit_task_status(job, task_detail_text(job))
            except Exception:
                log.exception("No se pudo publicar el error de task=%s", job.task_id)


async def task_worker_supervisor(application: Application) -> None:
    """Mantiene vivos los workers aunque uno termine por un fallo externo."""
    while True:
        try:
            ensure_task_workers(application)
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("El supervisor de la cola falló; reintentará en 5 s")
            await asyncio.sleep(5)


def ensure_task_workers(application: Application) -> int:
    """Repone workers que hayan terminado y devuelve cuántos están vivos."""
    expected = max(1, int(application.bot_data.get("task_worker_count", 1)))
    current = application.bot_data.get("task_workers", [])
    current = current if isinstance(current, list) else []
    alive = [worker for worker in current if not worker.done()]
    missing = max(0, expected - len(alive))
    if missing:
        if current:
            log.warning("Faltan workers de cola: vivos=%d esperados=%d; reponiendo=%d",
                        len(alive), expected, missing)
        for _ in range(missing):
            number = len(alive) + 1
            alive.append(asyncio.create_task(
                task_worker(application), name=f"transfer-worker-{number}"
            ))
        application.bot_data["task_workers"] = alive
        log.info("Workers de transferencia activos: %d/%d", len(alive), expected)
    return len(alive)


# ═══════════════════════════════════════════════════════════════
#  COMANDOS PRINCIPALES
# ═══════════════════════════════════════════════════════════════
async def queue_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_private_update(update):
        return
    message, user = update.effective_message, update.effective_user
    if not message or not user:
        return
    if not await ensure_membership(update, context):
        return
    manager: FairTaskQueue = context.application.bot_data["task_queue"]
    active_workers = ensure_task_workers(context.application)
    expected_workers = max(1, int(context.application.bot_data.get("task_worker_count", 1)))
    states = {"queued", "downloading", "uploading", "cancelling", "paused"}
    jobs = manager.for_user(user.id, states)[:5]
    if not jobs:
        await message.reply_text(
            card("📋 cola", [
                "No tienes tareas activas.",
                f"Procesadores: {active_workers}/{expected_workers} activos.",
                "",
                "Envía un archivo o enlace directo.",
            ]),
            reply_markup=home_keyboard(),
        )
        return
    keyboard = [[btn(task_state_label(j.state) + " - " + (j.filename or "Tarea")[:18],
                      callback_data=f"j:{j.task_id}:open")] for j in jobs]
    keyboard.append([btn("🏠 inicio", callback_data="home")])
    await message.reply_text(
        card("📋 cola", [
            f"Procesadores: {active_workers}/{expected_workers} activos.",
            "",
            *[task_summary(j) for j in jobs],
        ]),
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def history_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_private_update(update):
        return
    message, user = update.effective_message, update.effective_user
    if not message or not user:
        return
    if not await ensure_membership(update, context):
        return
    # Combinar historial persistente + tareas en memoria
    persistent = get_task_history(user.id, 15)
    manager: FairTaskQueue = context.application.bot_data["task_queue"]
    memory_jobs = [j for j in manager.for_user(user.id) if j.state in {"done", "error", "cancelled"}]
    # Mostrar historial persistente
    if not persistent and not memory_jobs:
        await message.reply_text(
            card("📜 historial", ["No tienes historial", "todavía."]),
            reply_markup=home_keyboard(),
        )
        return
    lines = []
    for number, entry in enumerate(persistent[:10], 1):
        try:
            dt = datetime.fromisoformat(entry["completed_at"]).strftime("%d/%m %H:%M")
        except Exception:
            dt = "—"
        name = (entry.get("filename") or "Archivo")[:20]
        lines.append(f"{number}. ✅ {name}")
        lines.append(f"   {dt} · {_size_label(entry.get('size', 0), 1)}")
    box = card("📜 historial", lines or ["Sin registros."])
    rows = []
    # Botones para ver los últimos 5 enlaces
    for number, entry in enumerate(persistent[:5], 1):
        name = (entry.get("filename") or "Archivo")[:18]
        urls = entry.get("urls", [])
        if urls:
            rows.append([btn(f"📎 {number}. {name}", callback_data=f"history:view:{number - 1}")])
    rows.append([btn("🗑️ borrar historial", callback_data="history:delete_menu")])
    rows.append([btn("🏠 inicio", callback_data="home")])
    await message.reply_text(
        f"{box}\n\n{BOT_FOOTER}",
        reply_markup=InlineKeyboardMarkup(rows),
        disable_web_page_preview=True,
    )


async def downloads_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        return
    if update.effective_message and await ensure_membership(update, context):
        await update.effective_message.reply_text(
            download_menu_text(),
            reply_markup=download_menu_keyboard(
                update.effective_user.id if update.effective_user else None
            ),
        )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        if is_app_support_group(update.effective_chat):
            await send_app_support_answer(update, context, app_support_answer("bot_help"))
        return
    if update.effective_message and await ensure_membership(update, context):
        await update.effective_message.reply_text(help_page_text(0), reply_markup=help_keyboard(0))


async def my_quota_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        return
    user = update.effective_user
    if not user or not update.effective_message:
        return
    if not await ensure_membership(update, context):
        return
    box = card("📊 mi cuota", quota_lines(user.id))
    await update.effective_message.reply_text(
        f"{box}\n\n{BOT_FOOTER}",
        reply_markup=home_keyboard(),
    )


def welcome_text(user_id: int, user_name: str, username: str | None = None) -> str:
    raw_name = user_name or "Usuario"
    safe_short_name = html.escape(sc(raw_name.split()[0][:14]), quote=False)
    if is_owner(user_id):
        lines = [
            f"👋 ¡Hola, {safe_short_name}!",
            "Envía un archivo o enlace para empezar.",
            "",
            *_active_plan_summary_lines(user_id),
        ]
    else:
        lines = [
            f"👋 ¡Hola, {safe_short_name}!",
            "Envía un archivo o enlace público.",
            "Lo recibirás en tu ToDus registrado.",
            "",
            *_active_plan_summary_lines(user_id),
        ]
    return card_with_credit(BOT_NAME, lines, preserve_title=True)


def profile_text(user_id: int, user_name: str, username: str | None = None) -> str:
    """Tarjeta de cuenta personal para el botón Perfil."""
    safe_name = html.escape(sc((user_name or "Usuario")[:80]), quote=False)
    safe_username = html.escape(sc(f"@{username}" if username else "Sin usuario público"), quote=False)
    users = _load_json(USERS_DATA_FILE).get("users", {})
    referrals = 0
    if isinstance(users, dict):
        for account in users.values():
            if isinstance(account, dict):
                try:
                    referrals += int(account.get("referred_by", 0) or 0) == int(user_id)
                except (TypeError, ValueError):
                    continue
    lines = [
        f"👤 Nombre: {safe_name}",
        f"🔗 Usuario: {safe_username}",
        f"🆔 ID: {{mono:{int(user_id)}}}",
        "",
        *_active_plan_summary_lines(user_id),
        "",
        f"💰 Saldo de referidos: {get_user_balance(user_id)}$",
        f"👥 Referidos: {referrals}",
        f"📈 Ganado: {referral_stats(user_id)['earned']}$ · Usado: {referral_stats(user_id)['spent']}$",
    ]
    return card("👤 Mi perfil", lines)


async def send_welcome_message(message, user_id: int, user_name: str, username: str | None,
                               reply_markup: InlineKeyboardMarkup, extra_text: str = "") -> None:
    """Muestra solo la foto de marca con los botones del bot."""
    if WELCOME_IMAGE_PATH.is_file() and hasattr(message, "reply_photo"):
        with WELCOME_IMAGE_PATH.open("rb") as photo:
            await message.reply_photo(photo=photo, reply_markup=reply_markup)
        return
    await message.reply_text(
        welcome_text(user_id, user_name, username) + extra_text,
        reply_markup=reply_markup,
    )


async def edit_welcome_message(message, user_id: int, user_name: str, username: str | None,
                               reply_markup: InlineKeyboardMarkup, extra_text: str = "") -> None:
    """Cambia la pantalla de verificación por la foto de marca sin texto."""
    caption = welcome_text(user_id, user_name, username) + extra_text
    if WELCOME_IMAGE_PATH.is_file() and getattr(message, "photo", None) and hasattr(message, "edit_media"):
        with WELCOME_IMAGE_PATH.open("rb") as photo:
            await message.edit_media(
                media=InputMediaPhoto(media=photo),
                reply_markup=reply_markup,
            )
        return
    if WELCOME_IMAGE_PATH.is_file() and hasattr(message, "reply_photo"):
        with WELCOME_IMAGE_PATH.open("rb") as photo:
            await message.reply_photo(photo=photo, reply_markup=reply_markup)
        if hasattr(message, "delete"):
            try:
                await message.delete()
            except Exception:
                pass
        return
    await message.edit_text(caption, reply_markup=reply_markup)


async def send_service_info_message(message, user_id: int, user_name: str,
                                    username: str | None) -> None:
    """Muestra la tarjeta de Perfil y conserva el menú principal."""
    markup = main_keyboard(user_id)
    text = profile_text(user_id, user_name, username)
    if hasattr(message, "reply_text"):
        await message.reply_text(text, reply_markup=markup)
        if hasattr(message, "delete"):
            try:
                await message.delete()
            except Exception:
                pass
        return
    await message.edit_text(text, reply_markup=markup)


async def edit_query_message_text(message, text: str, **kwargs):
    """Actualiza un menú y reemplaza una foto por texto cuando hace falta."""
    if getattr(message, "photo", None) and hasattr(message, "edit_caption"):
        # Los menús pueden superar el límite de caption de Telegram. Publicar
        # el texto como mensaje nuevo evita ese límite y conserva la botonera.
        caption_units = len(str(text).encode("utf-16-le")) // 2
        if caption_units > 1024 and hasattr(message, "reply_text"):
            reply = await message.reply_text(text, **kwargs)
            if hasattr(message, "delete"):
                try:
                    await message.delete()
                except Exception:
                    pass
            return reply
        return await message.edit_caption(caption=text, **kwargs)
    return await message.edit_text(text, **kwargs)


def membership_keyboard(
    channel_label: str = "Canal oficial",
    group_label: str = "Soporte",
    todus_label: str = "Canal ToDusS3",
) -> InlineKeyboardMarkup:
    join_buttons = []
    if CHANNEL_JOIN_URL:
        join_buttons.append(btn(f"📢 {channel_label}", url=CHANNEL_JOIN_URL, style="success"))
    if GROUP_JOIN_URL:
        join_buttons.append(btn(f"👥 {group_label}", url=GROUP_JOIN_URL, style="success"))
    if TODUS_CHANNEL_JOIN_URL:
        join_buttons.append(btn(f"☁️ {todus_label}", url=TODUS_CHANNEL_JOIN_URL, style="success"))
    rows = [join_buttons[index:index + 2] for index in range(0, len(join_buttons), 2)]
    rows.append([btn("✅ Continuar al bot", callback_data="membership:verify", style="primary")])
    return InlineKeyboardMarkup(rows)


def membership_prompt_text(
    channel_label: str = "canal oficial",
    group_label: str = "grupo de soporte",
    todus_label: str = "canal ToDusS3",
) -> str:
    return card("🌐 canales oficiales", [
        "Únete a nuestros canales oficiales",
        "para utilizar el servicio de",
        "descargas ToDusS3.",
        "",
        f"1️⃣ {channel_label}",
        f"2️⃣ {group_label}",
        f"3️⃣ {todus_label}",
        "",
        "Después de unirte a todos,",
        "Pulsa Continuar al bot ✅.",
    ])


async def required_chat_labels(bot_obj) -> tuple[str, str, str]:
    """Obtiene títulos reales de los chats obligatorios, con nombres legibles de respaldo."""
    defaults = ["Canal oficial", "Grupo soporte", "Canal ToDusS3"]
    configured = [chat for chat in (REQUIRED_CHANNEL, REQUIRED_GROUP, REQUIRED_TODUS_CHANNEL) if chat]
    labels = []
    for index, chat_id in enumerate(configured[:3]):
        label = None
        try:
            chat = await asyncio.wait_for(bot_obj.get_chat(chat_id), timeout=8)
            label = getattr(chat, "title", None) or getattr(chat, "username", None)
            if label and getattr(chat, "username", None) and not str(label).startswith("@"):
                label = f"@{label}"
        except Exception as exc:
            log.debug("No se pudo obtener el nombre del chat (%s)", type(exc).__name__)
        labels.append(str(label or defaults[index]))
    while len(labels) < 3:
        labels.append(defaults[len(labels)])
    return labels[0], labels[1], labels[2]


def membership_error_text() -> str:
    return card("⚠️ verificación", [
        "Telegram no permitió consultar",
        "tu membresía en este momento.",
        "El bot necesita acceso suficiente",
        "en los chats requeridos.",
    ])


def membership_missing_text(labels: list[str]) -> str:
    missing = labels or ["canal obligatorio"]
    lines = [f"No estás dentro de {label}." for label in missing]
    lines += ["", "Únete y pulsa «Ya me uní». "]
    return card("🚫 acceso restringido", lines)


async def check_required_memberships_detailed(bot_obj, user_id: int) -> tuple[bool, bool, list[str]]:
    """Comprueba cada chat y devuelve también los chats donde falta el usuario.

    La Bot API no garantiza consultar miembros de un canal si el bot no tiene
    permisos suficientes. En ese caso se deniega el acceso y se muestra un
    error de verificación, nunca se concede acceso silenciosamente.
    """
    required = [chat for chat in (REQUIRED_CHANNEL, REQUIRED_GROUP, REQUIRED_TODUS_CHANNEL) if chat]
    labels = [str(chat) if str(chat).startswith("@") else "el canal configurado" for chat in required]
    missing: list[str] = []
    failed = False

    async def check_one(index: int, chat_id: str):
        nonlocal failed
        try:
            member = await asyncio.wait_for(
                bot_obj.get_chat_member(chat_id=chat_id, user_id=user_id),
                timeout=8,
            )
            status = getattr(member, "status", "")
            is_member = status in {"creator", "administrator", "member"}
            if status == "restricted":
                is_member = bool(getattr(member, "is_member", False))
            if not is_member:
                missing.append(labels[index] if index < len(labels) else str(chat_id))
        except Exception as exc:
            failed = True
            log.warning("No se pudo verificar una membresía (%s)", type(exc).__name__)

    await asyncio.gather(*(check_one(index, chat_id) for index, chat_id in enumerate(required)))
    return not missing and not failed, failed, missing


async def check_required_memberships(bot_obj, user_id: int) -> tuple[bool, bool]:
    """Devuelve (pertenece_a_todos, fallo_de_consulta)."""
    is_member, check_failed, _missing = await check_required_memberships_detailed(bot_obj, user_id)
    return is_member, check_failed


async def user_has_required_memberships(bot_obj, user_id: int) -> bool:
    """Los canales son informativos: la membresía no bloquea el uso del bot."""
    return True


async def ensure_membership(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    allow_owner: bool = True,
) -> bool:
    """Conserva compatibilidad con handlers antiguos; la membresía es opcional."""
    if not is_private_update(update):
        return False
    user = update.effective_user
    message = getattr(update, "effective_message", None)
    if user and is_user_blocked(user.id):
        if message:
            await message.reply_text(blocked_user_text())
        return False
    if user:
        register_user(user)
    return True


async def complete_pending_referral(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Acredita el referido pendiente y avisa al invitador al continuar al bot."""
    referrer_id = apply_pending_referral(user_id)
    if referrer_id is None:
        return False
    schedule_data_backup(context.application, "recompensa de referido")
    await publish_channel_notice(
        context.bot,
        "🎉 nuevo referido",
        (
            f"{sc('Invitador')}: {public_user_label(referrer_id)}\n"
            + f"{sc('Referido')}: {public_user_label(user_id)}\n"
            + sc("Se confirmó el referido y se acreditó saldo.")
        ),
    )
    try:
        await context.bot.send_message(
            chat_id=referrer_id,
            text=card("🎉 referido confirmado", [
                "Alguien entró con tu enlace.",
                "🎊 ¡Felicidades! Recibiste 5$.",
                f"💳 Saldo actual: {get_user_balance(referrer_id)}$",
            ]),
        )
    except Exception:
        log.info("No se pudo avisar al invitador %s", referrer_id)
    return True


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        return
    user = update.effective_user
    if not user or not update.effective_message:
        return
    if is_user_blocked(user.id):
        await update.effective_message.reply_text(blocked_user_text())
        return
    log.info("Received /start from user=%s", user.id)
    _clear_telegram_ai_state(context)
    args = getattr(context, "args", []) or []
    if args:
        start_payload = str(args[0]).strip()
        match = re.fullmatch(r"ref_(\d{1,20})", start_payload, re.IGNORECASE)
        if match:
            remember_pending_referral(user.id, int(match.group(1)))
    is_new_user = register_user(user)
    if is_new_user:
        schedule_data_backup(context.application, "registro de usuario nuevo")
    if channel_prompt_completed(user.id):
        referral_notice = ""
        if await complete_pending_referral(user.id, context):
            referral_notice = "\n\n🎁 Recibiste 250 MB gratis y 5$ de bienvenida por entrar con un enlace de invitación."
        await send_welcome_message(
            update.effective_message,
            user.id,
            getattr(user, "full_name", "") or getattr(user, "first_name", ""),
            getattr(user, "username", None),
            main_keyboard(user.id),
            referral_notice,
        )
        return
    await update.effective_message.reply_text(
        membership_prompt_text(),
        reply_markup=membership_keyboard(),
    )


async def todus_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Registra o consulta el número de ToDus del usuario."""
    if not is_private_update(update):
        return
    user = update.effective_user
    if not user or not update.effective_message:
        return
    if not await ensure_membership(update, context):
        return
    args = (context.args or []) if context else []
    if not args:
        current = get_user_todus_number(user.id)
        if current:
            await update.effective_message.reply_text(card("📱 tu número todus", [
                f"Registrado: {{mono:{current}}}",
                "",
                "Para cambiarlo: /todus <número>",
            ]))
        else:
            await update.effective_message.reply_text(card("📱 número todus", [
                "Aún no tienes un número registrado.",
                "",
                "Envía: /todus 5XXXXXXXX",
                "para recibir tus archivos en ToDus",
                "con tráfico nacional.",
            ]))
        return
    number = _normalize_todus_number(args[0])
    if not re.fullmatch(r"53\d{8}", number):
        await update.effective_message.reply_text(card("❌ número inválido", [
            "Usa tu número cubano completo:",
            "/todus 5XXXXXXXX",
        ]))
        return
    set_user_todus_number(user.id, number)
    schedule_data_backup(context.application, "registro de número ToDus")
    await update.effective_message.reply_text(card("✅ número guardado", [
        f"Número: {{mono:{number}}}",
        "",
        "Tus próximas descargas llegarán",
        "a ese chat de ToDus.",
    ]))


_SMALL_CAPS_TO_BASIC = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f", "ɢ": "g",
    "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n",
    "ᴏ": "o", "ᴘ": "p", "ǫ": "q", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ˣ": "x", "ʏ": "y", "ᴢ": "z",
})


def normalize_app_support_text(text: str) -> str:
    plain_text = str(text or "").translate(_SMALL_CAPS_TO_BASIC)
    decomposed = unicodedata.normalize("NFKD", plain_text.casefold())
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.findall(r"[a-z0-9]+", without_marks))


def classify_app_support_intent(text: str) -> str | None:
    normalized = normalize_app_support_text(text)
    words = set(normalized.split())
    if not words.intersection(APP_SUPPORT_KEYWORDS):
        return None

    app_words = words.intersection(APP_RELEASE_KEYWORDS)
    has_failure = bool(words.intersection({"problema", "problemas", "error", "falla", "fallo", "crash"}))
    has_failure = has_failure or any(phrase in normalized for phrase in (
        "no funciona", "no responde", "no abre", "no inicia", "no puedo", "no me deja", "se cierra",
        "no actualiza", "no instala",
    ))
    if words.intersection({"vincular", "vincula", "vinculo", "conectar", "enlazar", "emparejar"}):
        return "linking"
    if any(word.startswith("registr") for word in words):
        return "todus_registration" if words.intersection({"todus", "telefono", "numero", "cuenta", "codigo"}) else "bot_registration"
    if words.intersection({"login", "sesion", "entrar", "acceder"}) or "iniciar sesion" in normalized:
        return "todus_login" if app_words or words.intersection({"todus", "telefono", "numero"}) else "bot_login"
    if has_failure:
        if words.intersection({"instalar", "instalacion", "actualizar", "actualiza", "actualizacion"}):
            return "install_problem"
        if words.intersection({"descarga", "descargar", "descargo", "bajar", "archivo", "enlace"}):
            return "download_problem"
        return "app_problem" if app_words else "bot_problem"
    if words.intersection({"descarga", "descargar", "descargo", "descargue", "bajar", "actualizacion", "actualizar", "actualiza", "version"}):
        return "latest_apk" if app_words or "bot" not in words or words.intersection({"apk", "aplicacion", "app", "tod4s3"}) else "bot_download"
    if app_words:
        return "latest_apk"
    if words.intersection({"codigo", "pin", "telefono", "numero", "todus"}):
        return "todus_registration"
    if words.intersection({"bot", "bott", "ayuda", "duda", "dudas", "soporte", "problema", "problemas", "error"}):
        return "bot_help"
    return None


def is_app_support_group(chat) -> bool:
    if not chat or getattr(chat, "type", None) not in {"group", "supergroup"}:
        return False
    configured = APP_SUPPORT_GROUP.strip()
    if configured.startswith("https://t.me/"):
        configured = "@" + configured.rstrip("/").rsplit("/", 1)[-1]
    if configured.lstrip("@").lstrip("-").isdigit():
        try:
            return int(chat.id) == int(configured)
        except (TypeError, ValueError):
            return False
    return (getattr(chat, "username", None) or "").casefold() == configured.lstrip("@").casefold()


def app_support_answer(intent: str) -> str:
    answers = {
        "linking": ("🔗 vincular tod4s3 sync", [
            "1. Abre el chat privado de este bot y envía /app.",
            "2. Copia el código de un solo uso; dura 10 minutos.",
            "3. En la APK abre el menú de cuenta y pulsa «Vincula tu bot».",
            "4. Introduce allí el código. No lo publiques ni lo compartas.",
        ]),
        "bot_registration": ("🟢 registrar el bot", [
            "1. Abre el chat privado del bot y pulsa /start.",
            "2. Si aparece la verificación, únete a los chats indicados.",
            "3. Pulsa «Continuar al bot» para activar el menú.",
            "Para recibir archivos por ToDus, registra tu número con /todus 5XXXXXXXX.",
        ]),
        "todus_registration": ("📱 registro todus", [
            "En Tod4S3 Sync, usa el número asociado a tu cuenta ToDus.",
            "Escribe en la APK el código que ToDus envíe para confirmar la cuenta.",
            "No compartas ese código, PIN ni contraseña en el grupo o con el bot.",
            "En el bot, el destino de descargas se registra en privado con /todus 5XXXXXXXX.",
        ]),
        "todus_login": ("🔐 iniciar sesión todus", [
            "En la APK, escribe el número y los datos de tu propia cuenta ToDus.",
            "Confirma solo con el código que ToDus te envíe dentro de la aplicación.",
            "Si la sesión caducó, vuelve a vincular la APK desde el menú de cuenta.",
            "Nunca envíes contraseñas ni códigos de verificación al bot o al grupo.",
        ]),
        "bot_login": ("🔐 acceder al bot", [
            "El bot se abre desde tu cuenta de Telegram; no te pedirá la contraseña de Telegram.",
            "Abre su chat privado, pulsa /start y completa la verificación indicada.",
            "Si no aparece el menú, vuelve a enviar /start y comprueba tu conexión.",
        ]),
        "install_problem": ("🛠 no puedo instalar la apk", [
            "Usa la versión adjunta más reciente y pulsa «Actualizar» para conservar la app.",
            "Si Android lo solicita, permite temporalmente instalar apps para la aplicación que abrió el archivo.",
            "Comprueba el espacio libre y vuelve a abrir el archivo descargado.",
            "No desinstales ni borres los datos como primer paso.",
        ]),
        "download_problem": ("📥 problema con una descarga", [
            "Abre el bot en privado, pulsa /start y envía un enlace público o el archivo.",
            "Para recibirlo por ToDus, registra antes el número con /todus 5XXXXXXXX.",
            "Comprueba que el enlace abra sin iniciar sesión y que haya conexión y espacio.",
            "Si falla, comparte el texto exacto del error ocultando datos personales.",
        ]),
        "bot_problem": ("🧰 ayuda con el bot", [
            "Abre el chat privado del bot y envía /start.",
            "Completa la verificación y usa /ayuda para ver las opciones.",
            "Para un error, envía el mensaje exacto o una captura sin números, códigos ni datos privados.",
        ]),
        "app_problem": ("🧰 ayuda con la apk", [
            "Cierra y vuelve a abrir Tod4S3 Sync, y comprueba tu conexión.",
            "No borres los datos ni compartas contraseñas o códigos de ToDus.",
            "Si continúa, envía el número de versión, la versión de Android y el texto exacto del error.",
        ]),
        "bot_download": ("📥 descargar con el bot", [
            "Abre el chat privado del bot y pulsa /start.",
            "Envía un enlace público o un archivo. Para entrega en ToDus, registra el número con /todus 5XXXXXXXX.",
            "Si te referías a la APK, escribe «APK» o «aplicación» en el grupo para recibir la última versión.",
        ]),
        "bot_help": ("🤖 ayuda tod4s3", [
            "Usa el bot en privado: envía /start y completa la verificación.",
            "Envía un enlace público o un archivo para iniciar una descarga.",
            "Para entrega por ToDus, registra tu número con /todus 5XXXXXXXX.",
            "Escribe «APK» para recibir la última versión publicada de Tod4S3 Sync.",
        ]),
    }
    title, lines = answers.get(intent, answers["bot_help"])
    return card(title, lines)


def app_support_keyboard(bot_username: str | None = None, apk_url: str | None = None) -> InlineKeyboardMarkup | None:
    rows = []
    if apk_url:
        rows.append([btn("⬇️ descargar apk", url=apk_url, style="success")])
    if bot_username:
        username = str(bot_username).strip().lstrip("@")
        if re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
            rows.append([btn("💬 abrir el chat privado", url=f"https://t.me/{username}", style="primary")])
    return InlineKeyboardMarkup(rows) if rows else None


def validate_android_update_manifest(manifest: object) -> dict[str, object]:
    if not isinstance(manifest, dict):
        raise ValueError("El manifiesto Android no es un objeto JSON.")
    version_name = str(manifest.get("version_name", "")).strip()
    if not re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,4}", version_name):
        raise ValueError("Versión Android no válida en el manifiesto.")
    try:
        version_code = int(manifest.get("version_code", 0))
    except (TypeError, ValueError) as exc:
        raise ValueError("Código de versión no válido.") from exc
    if version_code < 1:
        raise ValueError("Código de versión no válido.")
    apk_url = str(manifest.get("apk_url", "")).strip()
    parsed = urlsplit(apk_url)
    expected_filenames = {
        f"Tod4S3-Sync-v{version_name}.apk",
        f"Tod4S3-Sync-v{version_name}-signed.apk",
    }
    if (
        parsed.scheme != "https"
        or parsed.hostname != "raw.githubusercontent.com"
        or parsed.username or parsed.password
        or not parsed.path.startswith("/yenihernandez971031-lang/tod4S3pro/main/")
        or Path(parsed.path).name not in expected_filenames
        or parsed.query or parsed.fragment
    ):
        raise ValueError("La URL del APK no corresponde al repositorio oficial.")
    sha256 = str(manifest.get("sha256", "")).strip().lower()
    if not re.fullmatch(r"[a-f0-9]{64}", sha256):
        raise ValueError("El hash del APK no es válido.")
    return {
        "version_name": version_name,
        "version_code": version_code,
        "apk_url": apk_url,
        "filename": Path(parsed.path).name,
        "sha256": sha256,
    }


async def read_bounded_http_body(response, max_bytes: int) -> bytes:
    chunks = []
    total = 0
    async for chunk in response.content.iter_chunked(64 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise ValueError("La respuesta HTTP supera el tamaño permitido.")
        chunks.append(chunk)
    return b"".join(chunks)


async def latest_android_release(application, *, max_bytes: int = BOT_API_SEND_LIMIT) -> dict[str, object]:
    bot_data = application.bot_data
    max_bytes = max(BOT_API_SEND_LIMIT, int(max_bytes))
    cache_key = f"_tod4s3_latest_android_release_{max_bytes}"
    cached = bot_data.get(cache_key)
    if cached and time.monotonic() - float(cached.get("cached_at", 0)) < ANDROID_RELEASE_CACHE_SECONDS:
        return cached["release"]
    lock = bot_data.setdefault("_tod4s3_android_release_lock", asyncio.Lock())
    async with lock:
        cached = bot_data.get(cache_key)
        if cached and time.monotonic() - float(cached.get("cached_at", 0)) < ANDROID_RELEASE_CACHE_SECONDS:
            return cached["release"]
        timeout = aiohttp.ClientTimeout(total=60, connect=15, sock_read=40)
        headers = {
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "User-Agent": "Tod4S3-Telegram-Bot",
        }
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(ANDROID_UPDATE_MANIFEST_URL, headers=headers) as response:
                response.raise_for_status()
                manifest_bytes = await read_bounded_http_body(response, 256 * 1024)
            try:
                manifest = json.loads(manifest_bytes)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise ValueError("No se pudo leer el manifiesto Android.") from exc
            release = validate_android_update_manifest(manifest)
            async with session.get(release["apk_url"], headers=headers, allow_redirects=True) as response:
                response.raise_for_status()
                final_host = (response.url.host or "").casefold()
                if final_host not in {
                    "raw.githubusercontent.com", "github.com", "objects.githubusercontent.com",
                    "release-assets.githubusercontent.com",
                }:
                    raise ValueError("El enlace del APK redirigió fuera de GitHub.")
                content_length = response.headers.get("Content-Length")
                if content_length and int(content_length) > max_bytes:
                    raise ValueError("La APK publicada supera el límite de envío de Telegram.")
                apk_data = await read_bounded_http_body(response, max_bytes)
                if not apk_data:
                    raise ValueError("El archivo APK está vacío o supera el límite de Telegram.")
        actual_sha256 = hashlib.sha256(apk_data).hexdigest()
        if actual_sha256 != release["sha256"]:
            raise ValueError("La verificación SHA-256 del APK no coincide con el manifiesto.")
        release["data"] = apk_data
        bot_data[cache_key] = {"cached_at": time.monotonic(), "release": release}
        return release


def app_release_caption(version_name: str) -> str:
    return (
        "📲 Nueva actualización disponible\n"
        f"Tod4S3 Sync · v{version_name}\n"
        "Pulsa el APK adjunto para descargarlo. Actualiza encima de tu versión actual; no desinstales la app."
    )


async def send_latest_app_release(update: Update, context: ContextTypes.DEFAULT_TYPE, support_intent: str | None = None):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not message or not chat or not user or not is_app_support_group(chat):
        return None
    try:
        release = await latest_android_release(context.application, max_bytes=200 * MIB)
    except Exception as exc:
        log.warning("No se pudo consultar la última versión para el grupo de soporte (%s)", type(exc).__name__)
        await message.reply_text(
            "⚠️ La actualización no está disponible en este momento.\nVuelve a intentarlo más tarde.",
            disable_web_page_preview=True,
        )
        return None

    apk_url = str(release["apk_url"])
    telegram_send_limit = 2 * 1024 * MIB if context.application.bot_data.get("local_bot_api") else BOT_API_SEND_LIMIT
    if len(release["data"]) > telegram_send_limit:
        await message.reply_text(
            "📲 La actualización está disponible, pero Telegram no permite adjuntar "
            "este archivo desde el API público. Pulsa el botón oficial para descargarla o "
            "usa «Enviarme actualización» para recibirla por ToDus.",
            reply_markup=app_support_keyboard(apk_url=apk_url),
            disable_web_page_preview=True,
        )
        return None

    caption = app_release_caption(str(release["version_name"]))
    send_kwargs = {
        "document": BytesIO(release["data"]),
        "filename": release["filename"],
        "caption": caption,
        "parse_mode": ParseMode.HTML,
    }
    send_kwargs.update({
        "chat_id": chat.id,
        "reply_to_message_id": message.message_id,
        "allow_sending_without_reply": True,
    })
    group_delivery = None
    try:
        group_delivery = await context.bot.send_document(**send_kwargs)
    except Exception as exc:
        log.warning("No se pudo adjuntar el APK al grupo de soporte (%s)", type(exc).__name__)

    if group_delivery is None:
        await message.reply_text(
            "⚠️ No se pudo adjuntar la actualización en este momento.\nVuelve a intentarlo más tarde.",
            disable_web_page_preview=True,
        )
    return group_delivery


async def send_latest_app_release_to_configured_todus(user_id: int, application) -> dict:
    """Entrega la APK publicada al número ToDus propio del usuario y la registra en Entregas."""
    target_number = get_user_todus_number(user_id)
    if not re.fullmatch(r"53\d{8}", target_number):
        raise ValueError("Primero configura tu número ToDus en el bot.")
    release = await latest_android_release(application, max_bytes=200 * MIB)
    filename = str(release["filename"])
    size = len(release["data"])
    version_code = int(release["version_code"])
    task_id = f"app-update-{version_code}-{hashlib.sha256(release['data']).hexdigest()[:16]}"
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="tod4s3-update-", suffix=".apk", delete=False) as handle:
            handle.write(release["data"])
            temp_path = Path(handle.name)
        download_url = await asyncio.to_thread(
            deliver_part_via_todus,
            temp_path,
            filename,
            size,
            target_number,
            user_id,
            task_id,
        )
        record_delivery(
            user_id,
            task_id,
            filename,
            size,
            [download_url],
            storage_backend="todus_native",
            remote_delete_supported=True,
            kind="app_update",
            version_code=version_code,
            version_name=str(release["version_name"]),
            sha256=str(release["sha256"]),
        )
        return {
            "filename": filename,
            "version_name": str(release["version_name"]),
            "version_code": version_code,
            "size": size,
            "target_number": target_number,
        }
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


async def send_app_support_answer(update: Update, context: ContextTypes.DEFAULT_TYPE, answer: str) -> None:
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not message or not chat or not user or not is_app_support_group(chat):
        return
    markup = app_support_keyboard(context.application.bot_data.get("bot_username"))
    await message.reply_text(answer, reply_markup=markup, disable_web_page_preview=True)


async def handle_app_support_keywords(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not message or not user or not chat or getattr(user, "is_bot", False):
        return
    if not is_app_support_group(chat):
        return

    intent = classify_app_support_intent(message.text or "")
    if not intent:
        return
    words = set(normalize_app_support_text(message.text or "").split())
    requests_apk = intent == "latest_apk" or bool(words.intersection(APP_RELEASE_KEYWORDS))
    try:
        if requests_apk:
            await send_latest_app_release(
                update,
                context,
                support_intent=None if intent == "latest_apk" else intent,
            )
        else:
            await send_app_support_answer(update, context, app_support_answer(intent))
    except Exception as exc:
        log.warning("No se pudo completar respuesta de soporte (%s)", type(exc).__name__)
        await send_app_support_answer(update, context, card("⚠️ ayuda temporalmente no disponible", [
            "No pude consultar o enviar la última versión ahora mismo.",
            "Vuelve a intentarlo en unos minutos o usa /ayuda en el privado.",
        ]))
    raise ApplicationHandlerStop


def app_pairing_message(user_id: int) -> str:
    """Genera el mensaje de vinculación usado por /app y el botón del menú."""
    code = create_pairing_code(user_id)
    return card("📲 vincular tod4s3 sync", [
        "Abre la aplicación Tod4S3 Sync",
        "y escribe este código:",
        "",
        f"{{mono:{code}}}",
        "",
        "El código dura 10 minutos y solo puede usarse una vez.",
        "No lo compartas con otra persona.",
    ])


async def app_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Entrega un código de un solo uso para vincular Tod4S3 Sync."""
    user = update.effective_user
    message = update.effective_message
    chat = update.effective_chat
    if not user or not message or not chat:
        return
    if chat.type != "private":
        if is_app_support_group(chat):
            await send_latest_app_release(update, context, support_intent="linking")
        return
    if not await ensure_membership(update, context):
        return
    await message.reply_text(app_pairing_message(user.id))


async def apk_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Envía la última versión del APK publicada y validada en el repositorio."""
    chat = update.effective_chat
    if not chat or getattr(chat, "type", None) not in {"group", "supergroup"}:
        return
    try:
        await send_latest_app_release(update, context)
    except Exception as exc:
        log.warning("No se pudo responder /apk (%s)", type(exc).__name__)
        await send_app_support_answer(update, context, card("⚠️ apk temporalmente no disponible", [
            "No pude consultar la última versión publicada.",
            "Inténtalo de nuevo en unos minutos.",
        ]))


def todus_registration_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[btn("🏠 home", callback_data="home")]])


async def require_todus_number(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    delivery_mode: str | None = None,
) -> bool:
    """Bloquea una descarga hasta que el usuario indique su destino ToDus."""
    mode = delivery_mode or context.user_data.get("download_delivery_mode") or DELIVERY_MODE
    if mode != "todus":
        return True
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return True
    if not TODUS_BOT_PHONE or not TODUS_BOT_PASSWORD:
        await message.reply_text(card("⚠️ todus no está disponible", [
            "El modo ToDus no está configurado",
            "en este momento. Contacta al",
            "administrador e inténtalo más tarde.",
        ]), reply_markup=download_menu_keyboard(user.id))
        return False
    if get_user_todus_number(user.id):
        return True
    await message.reply_text(
        card("📱 registra tu todus", [
            "Antes de descargar, indica",
            "el número cubano de tu cuenta ToDus.",
            "",
            "Pulsa el botón y envíalo",
            "en el siguiente mensaje.",
        ]),
        reply_markup=InlineKeyboardMarkup([[btn("📱 enviar número", callback_data="todus:register")]]),
    )
    return False


async def id_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        return
    user = update.effective_user
    if user and update.effective_message:
        if not await ensure_membership(update, context):
            return
        username = f"@{user.username}" if user.username else "sin @usuario"
        await update.effective_message.reply_text(
            card("👤 tu usuario y tu id", [
                f"Usuario: {{mono:{username}}}",
                f"ID de Telegram: {{mono:{user.id}}}",
            ]),
        )


async def top_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        return
    user = update.effective_user
    message = update.effective_message
    if not user or not message or not await ensure_membership(update, context):
        return
    await message.reply_text(
        public_leaderboard_text(),
        reply_markup=InlineKeyboardMarkup([[btn("🏠 inicio", callback_data="home")]]),
    )


async def backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        return
    """Permite al dueño restaurar la copia fijada o publicar una copia inmediata."""
    user = update.effective_user
    message = update.effective_message
    if not user or not message or not is_owner(user.id):
        return
    chat_id = configured_backup_chat_id()
    layout = context.application.bot_data.get("telegram_backup_layout")
    if not chat_id or layout is None:
        await message.reply_text(sc("Respaldo no configurado: falta TELEGRAM_BACKUP_CHAT_ID."))
        return
    lock = context.application.bot_data.get("telegram_backup_lock")
    if lock is None:
        lock = asyncio.Lock()
        context.application.bot_data["telegram_backup_lock"] = lock
    action = " ".join(getattr(context, "args", []) or []).strip().casefold()
    if action in {"restaurar", "restore"}:
        try:
            async with lock:
                restored_files, restored_bytes, found = await restore_from_telegram(
                    context.bot,
                    getattr(context.bot, "token", ""),
                    chat_id,
                    layout,
                    logger=log,
                    return_found=True,
                )
        except Exception as exc:
            context.application.bot_data["telegram_backup_hold"] = True
            log.warning("Restauración manual de respaldo fallida (%s).", type(exc).__name__)
            await message.reply_text(sc(
                "❌ No se pudo leer el respaldo fijado. Revisa TELEGRAM_BACKUP_CHAT_ID, "
                "los permisos del bot y que se conserve el mismo token de Telegram."
            ))
            return
        if not found:
            context.application.bot_data["telegram_backup_hold"] = True
            await message.reply_text(sc(
                "❌ No encontré una copia fijada visible en el chat configurado. "
                "No cambié datos locales. Fija allí el documento cifrado y vuelve a intentar; "
                "usa /backup sin argumentos solo si quieres crear una copia nueva."
            ))
            return
        if restored_files == 0:
            context.application.bot_data["telegram_backup_hold"] = True
            await message.reply_text(sc(
                "⚠️ Encontré la copia, pero no restauré archivos porque los locales ya contienen datos. "
                "No los sobrescribí para evitar perder cambios."
            ))
            return
        context.application.bot_data["telegram_backup_hold"] = False
        await message.reply_text(sc(
            f"✅ Restauré {restored_files} archivos ({restored_bytes} bytes) desde la copia fijada. "
            "Prueba de nuevo la descarga. Solo se restauran archivos locales ausentes o vacíos."
        ))
        return
    try:
        async with lock:
            saved = await backup_to_telegram(
                context.bot,
                getattr(context.bot, "token", ""),
                chat_id,
                layout,
                logger=log,
            )
            if not saved:
                raise RuntimeError("El backup no confirmó guardado.")
        context.application.bot_data["telegram_backup_hold"] = False
        await message.reply_text(sc("✅ Respaldo cifrado enviado y validado."))
    except Exception as exc:
        log.warning("Prueba manual de respaldo fallida (%s).", type(exc).__name__)
        await message.reply_text(sc("❌ No se pudo enviar el respaldo. Revisa permisos y TELEGRAM_BACKUP_CHAT_ID."))


async def create_ai_account_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Create/reset a standalone AiTod4S3 login; never leave the password in chat history."""
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not message or not user or not chat or chat.type != "private" or not is_admin(user.id):
        return
    args = list(context.args or [])
    try:
        await message.delete()
    except Exception:
        # Fail closed: don't persist a password if the bot cannot erase the command.
        await context.bot.send_message(chat_id=chat.id, text="No pude borrar el mensaje con la contraseña. No se creó la cuenta; inténtalo de nuevo en el chat privado.")
        return
    if len(args) != 2:
        await context.bot.send_message(chat_id=chat.id, text="Formato: /crear_ia usuario contraseña (mínimo 10 caracteres). Usa solo el chat privado del bot.")
        return
    try:
        ai_auth.create_or_update_account(args[0], args[1])
    except ValueError as exc:
        reason = str(exc)
        text = "Usuario inválido: usa 3–32 letras, números, punto, guion o guion bajo." if reason == "invalid_username" else "Contraseña inválida: debe tener entre 10 y 256 caracteres y no contener controles."
        await context.bot.send_message(chat_id=chat.id, text=text)
        return
    except (RuntimeError, OSError):
        await context.bot.send_message(chat_id=chat.id, text="No se pudo guardar la cuenta AiTod4S3. Revisa el almacenamiento persistente.")
        return
    schedule_data_backup(context.application, "cuenta AiTod4S3 creada o actualizada")
    await context.bot.send_message(chat_id=chat.id, text=f"Cuenta AiTod4S3 creada/actualizada: {args[0]}. Las sesiones anteriores quedaron revocadas.")


async def deactivate_ai_account_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Disable a standalone AiTod4S3 account and revoke its sessions."""
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not message or not user or not chat or chat.type != "private" or not is_admin(user.id):
        return
    try:
        await message.delete()
    except Exception:
        await context.bot.send_message(chat_id=chat.id, text="No pude borrar el comando. La cuenta no fue modificada.")
        return
    if len(context.args or []) != 1:
        await context.bot.send_message(chat_id=chat.id, text="Formato: /desactivar_ia usuario (solo en chat privado).")
        return
    try:
        changed = ai_auth.deactivate_account(context.args[0])
    except (RuntimeError, OSError):
        await context.bot.send_message(chat_id=chat.id, text="No se pudo actualizar la cuenta AiTod4S3.")
        return
    if changed:
        schedule_data_backup(context.application, "cuenta AiTod4S3 desactivada")
    await context.bot.send_message(chat_id=chat.id, text="Cuenta desactivada y sesiones revocadas." if changed else "La cuenta no existe o ya estaba desactivada.")


async def release_ai_device_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Release a lost/replaced Android device from an AiTod4S3 account."""
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not message or not user or not chat or chat.type != "private" or not is_admin(user.id):
        return
    try:
        await message.delete()
    except Exception:
        await context.bot.send_message(chat_id=chat.id, text="No pude borrar el comando. El dispositivo no fue liberado.")
        return
    args = context.args or []
    if len(args) not in {1, 2}:
        await context.bot.send_message(
            chat_id=chat.id,
            text="Formato: /liberar_ia usuario [android|web] (solo en chat privado).",
        )
        return
    platform = args[1].strip().lower() if len(args) == 2 else "android"
    if platform not in {"android", "web"}:
        await context.bot.send_message(chat_id=chat.id, text="Canal no válido. Usa android o web.")
        return
    try:
        changed = ai_auth.release_account_device(args[0], platform)
    except (RuntimeError, OSError):
        await context.bot.send_message(chat_id=chat.id, text="No se pudo liberar el dispositivo AiTod4S3.")
        return
    if changed:
        schedule_data_backup(context.application, f"vínculo {platform} AiTod4S3 liberado")
    next_device = "navegador" if platform == "web" else "Android"
    await context.bot.send_message(
        chat_id=chat.id,
        text=(
            f"Vínculo {platform} liberado y sus sesiones revocadas. El próximo {next_device} que inicie sesión quedará vinculado."
            if changed else f"La cuenta no existe, está desactivada o no tenía un vínculo {platform}."
        ),
    )


async def jkadmin_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        return
    user = update.effective_user
    message = update.effective_message
    if not user or not message or not is_admin(user.id):
        return
    if not await ensure_membership(update, context):
        return
    if update.effective_chat.type != "private":
        return
    await message.reply_text(
        admin_panel_text(),
        reply_markup=admin_keyboard(user.id),
    )


async def admin_app_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Issue a one-time Admin APK pairing code to an authorized admin in private chat."""
    if not is_private_update(update):
        return
    user = update.effective_user
    message = update.effective_message
    chat = update.effective_chat
    if not user or not message or not chat or chat.type != "private":
        return
    if not is_admin(user.id):
        await message.reply_text("Esta función está disponible solo para administradores autorizados.")
        return
    try:
        code = admin_api.issue_pairing_code(user.id)
    except Exception as exc:
        log.warning("No se pudo emitir un código Admin APK (%s).", type(exc).__name__)
        await message.reply_text("No se pudo generar el código. Inténtalo de nuevo en unos minutos.")
        return
    await message.reply_text(
        "Código temporal de Tod4S3 Admin:\n\n"
        f"<code>{code}</code>\n\n"
        "Caduca en 5 minutos, solo se puede usar una vez y no lo compartas. "
        "Introdúcelo en la APK Admin para emparejar este dispositivo.",
        parse_mode=ParseMode.HTML,
    )


# ═══════════════════════════════════════════════════════════════
#  MANEJADOR DE CALLBACKS
# ═══════════════════════════════════════════════════════════════
async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        return
    query = update.callback_query
    user = update.effective_user
    if not query or not user:
        return
    if is_user_blocked(user.id):
        await query.answer(sc("Tu usuario está bloqueado"), show_alert=True)
        if hasattr(query.message, "reply_text"):
            await query.message.reply_text(blocked_user_text())
        return
    register_user(user)
    callback_data = str(query.data or "")
    if callback_data == "ai:open":
        context.user_data.pop("admin_state", None)
        context.user_data.pop("support_reply_to", None)
        context.user_data.pop("awaiting_todus_number", None)
        context.user_data.pop("awaiting_support", None)
        context.user_data["telegram_ai_mode"] = True
        context.user_data["telegram_ai_messages"] = []
        await query.answer()
        await edit_query_message_text(
            query.message,
            card("🤖 asistente IA", [
                "Escribe tu consulta aquí mismo, en Telegram.",
                "La IA responderá en este chat.",
                "Cada respuesta incluye el botón para volver al bot.",
                "No envíes contraseñas, PIN ni códigos privados.",
            ]),
            reply_markup=telegram_ai_return_keyboard(),
        )
        return
    if callback_data == "ai:back":
        _clear_telegram_ai_state(context)
        context.user_data.pop("admin_state", None)
        context.user_data.pop("awaiting_support", None)
        context.user_data.pop("download_delivery_mode", None)
        await query.answer()
        await edit_welcome_message(
            query.message,
            user.id,
            getattr(user, "full_name", "") or getattr(user, "first_name", ""),
            getattr(user, "username", None),
            main_keyboard(user.id),
        )
        return
    if callback_data.startswith(("store:", "admin:store")):
        await query.answer("La Tienda general está desactivada.", show_alert=True)
        return
    commercial_action = (
        callback_data.startswith(("admin:store", "admin:premium", "admin:plan:", "admin:dur:"))
        or callback_data == "admin:sales"
    )
    if commercial_action and not is_sales_owner(user.id):
        await query.answer("Solo el propietario puede gestionar ventas y planes.", show_alert=True)
        return
    if query.data == "app:send_update" or str(query.data or "").startswith("premium:"):
        await query.answer(sc("Esta opción ya no está disponible."), show_alert=True)
        return
    retired_admin_action = (
        query.data == "admin:menu:ai"
        or query.data == "admin:send_apk"
        or query.data in {"admin:cloud_user", "admin:cloud_all_confirm", "admin:cloud_all_yes"}
        or query.data.startswith("admin:ai:")
    )
    if retired_admin_action:
        if not is_admin(user.id):
            await query.answer(sc("Acción solo para administradores"), show_alert=True)
            return
        state = context.user_data.get("admin_state")
        if isinstance(state, dict) and str(state.get("step", "")).startswith(("ai_", "apk_", "admin_cloud_")):
            context.user_data.pop("admin_state", None)
        await query.answer(sc("Esta opción ya no está disponible en el panel"), show_alert=True)
        return
    if query.data == "support:reply:cancel":
        if not is_admin(user.id):
            await query.answer(sc("Acción solo para administradores"), show_alert=True)
            return
        context.user_data.pop("support_reply_to", None)
        await query.answer(sc("Respuesta cancelada"))
        if query.message and hasattr(query.message, "reply_text"):
            await query.message.reply_text(sc("No se envió ninguna respuesta."))
        return
    if str(query.data or "").startswith("support:reply:"):
        if not is_admin(user.id) or not update.effective_chat or update.effective_chat.type != "private":
            await query.answer(sc("Acción solo para administradores"), show_alert=True)
            return
        match = re.fullmatch(r"support:reply:(\d{1,20})", str(query.data))
        target_id = int(match.group(1)) if match else 0
        if target_id <= 0:
            await query.answer(sc("Usuario de soporte no válido"), show_alert=True)
            return
        context.user_data["support_reply_to"] = target_id
        await query.answer(sc("Escribe tu respuesta"))
        if query.message and hasattr(query.message, "reply_text"):
            await query.message.reply_text(
                card("💬 responder soporte", [
                    f"Destinatario: {{mono:{target_id}}}",
                    "Escribe el mensaje que quieres enviar.",
                    "El destino está fijado por el aviso de soporte.",
                ]),
                reply_markup=InlineKeyboardMarkup([[
                    btn("Cancelar", callback_data="support:reply:cancel")
                ]]),
            )
        return
    if query.data.startswith("admin:apk_delete:"):
        if not is_admin(user.id) or not update.effective_chat or update.effective_chat.type != "private":
            await query.answer(sc("Acción solo para el administrador"), show_alert=True)
            return
        action = query.data.rsplit(":", 1)[-1]
        if action == "list":
            announcements = sync_api.app_announcements_for_admin()
            await query.answer()
            if not announcements:
                await edit_query_message_text(query.message, card("🗑️ anuncios apk", ["No hay anuncios publicados para eliminar."]),
                                              reply_markup=InlineKeyboardMarkup([[btn("Volver a Comunicación", callback_data="admin:menu:comms")]]))
            else:
                await edit_query_message_text(query.message, card("🗑️ eliminar anuncios apk", ["Selecciona el anuncio que quieres retirar de todas las APK."]),
                                              reply_markup=apk_admin_delete_keyboard(announcements))
            return
        if not re.fullmatch(r"apk_[A-Za-z0-9_-]{8,40}", action):
            await query.answer(sc("Anuncio no válido"), show_alert=True)
            return
        removed = sync_api.delete_app_announcement(action)
        await query.answer(sc("Anuncio eliminado") if removed else sc("El anuncio ya no existe"), show_alert=not removed)
        announcements = sync_api.app_announcements_for_admin()
        if announcements:
            await edit_query_message_text(query.message, card("🗑️ eliminar anuncios apk", ["Selecciona otro anuncio para retirarlo de todas las APK."]), reply_markup=apk_admin_delete_keyboard(announcements))
        else:
            await edit_query_message_text(query.message, card("✅ anuncio retirado", ["Ya no quedan anuncios publicados en la aplicación."]), reply_markup=InlineKeyboardMarkup([[btn("Volver a Comunicación", callback_data="admin:menu:comms")]]))
        return
    if query.data.startswith("admin:apk_announcement:") or query.data.startswith("admin:apk_survey:"):
        if not is_admin(user.id) or not update.effective_chat or update.effective_chat.type != "private":
            await query.answer(sc("Acción solo para el administrador"), show_alert=True)
            return
        action = query.data.rsplit(":", 1)[-1]
        state = context.user_data.get("admin_state")
        if action == "start":
            context.user_data["admin_state"] = {"step": "apk_title"}
            await query.answer()
            await edit_query_message_text(query.message, card("📱 anuncio apk", [
                "Este anuncio aparecerá arriba en la aplicación Tod4S3 Sync.",
                "", "Escribe el título (máximo 120 caracteres).",
            ]), reply_markup=apk_announcement_cancel_keyboard())
            return
        if action == "cancel":
            context.user_data.pop("admin_state", None)
            await query.answer()
            await edit_query_message_text(query.message, card("❌ anuncio cancelado", ["No se publicó ningún anuncio APK."]),
                                          reply_markup=InlineKeyboardMarkup([[btn("Volver a Comunicación", callback_data="admin:menu:comms")]]))
            return
        if action in {"yes", "no"} and isinstance(state, dict) and state.get("step") == "apk_survey_choice":
            state["step"] = "apk_survey_question" if action == "yes" else "apk_confirm"
            context.user_data["admin_state"] = state
            await query.answer()
            if action == "yes":
                await edit_query_message_text(query.message, card("🗳️ encuesta", ["Escribe la pregunta de la encuesta (máximo 300 caracteres)."]), reply_markup=apk_announcement_cancel_keyboard())
            else:
                await edit_query_message_text(query.message, apk_announcement_preview(state), parse_mode=None, reply_markup=apk_announcement_confirmation_keyboard())
            return
        if action == "send" and isinstance(state, dict) and state.get("step") == "apk_confirm":
            try:
                created = sync_api.create_app_announcement(
                    state.get("title", ""), state.get("body", ""), state.get("icon", "📢"),
                    state.get("action_label", ""), state.get("action_url", ""),
                    state.get("survey_question", ""), state.get("survey_options", []),
                )
            except (TypeError, ValueError) as exc:
                await query.answer(sc("No se pudo publicar: " + str(exc)), show_alert=True)
                return
            context.user_data.pop("admin_state", None)
            await query.answer(sc("Anuncio APK publicado"))
            await edit_query_message_text(query.message, card("✅ anuncio apk publicado", [
                "Ya está disponible arriba en la aplicación.", f"ID: {created['id']}",
            ]), reply_markup=InlineKeyboardMarkup([[btn("Volver a Comunicación", callback_data="admin:menu:comms")]]))
            return
        await query.answer(sc("Completa primero el paso actual"), show_alert=True)
        return
    if query.data.startswith("admin:broadcast:"):
        chat = update.effective_chat
        if not is_admin(user.id) or not chat or chat.type != "private":
            await query.answer(sc("Acción solo para el administrador"), show_alert=True)
            return
        action = query.data.rsplit(":", 1)[-1]
        state = context.user_data.get("admin_state")
        if action == "cancel":
            context.user_data.pop("admin_state", None)
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("❌ difusión cancelada", ["No se envió ningún mensaje."]),
                reply_markup=InlineKeyboardMarkup([[btn("Volver al panel", callback_data="admin:back")]]),
            )
            return
        if action == "users":
            context.user_data.pop("admin_state", None)
            await query.answer("Las difusiones a usuarios están desactivadas; solo se publica en canales.", show_alert=True)
            return
        if action == "channel":
            count = len(broadcast_channels())
            if not count:
                await query.answer("No hay canales activos. Usa /canales o /canal_agregar en privado.", show_alert=True)
                return
            context.user_data["admin_state"] = {"step": "broadcast_text", "destination": "channels"}
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("📢 difusión", [f"Destino: todos los canales activos ({count}).",
                                     "Escribe el mensaje (máximo 3500 caracteres).",
                                     "Puedes adjuntar un archivo y añadir hasta 3 botones.",
                                     "Revisa la vista previa antes de publicar."]),
                reply_markup=broadcast_cancel_keyboard(),
            )
            return
        if not isinstance(state, dict):
            await query.answer(sc("No hay una difusión activa"), show_alert=True)
            return
        if action == "skip_media" and state.get("step") == "broadcast_media":
            state.update({"step": "broadcast_button_choice", "media_type": None,
                          "media_file_id": None, "media_name": None, "buttons": []})
            context.user_data["admin_state"] = state
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("🔘 botones de difusión", ["Puedes añadir hasta 3 botones con enlace."]),
                reply_markup=broadcast_button_choice_keyboard(0),
            )
            return
        if action == "add_button" and state.get("step") == "broadcast_button_choice":
            state["step"] = "broadcast_button_label"
            state.setdefault("buttons", [])
            state["button_number"] = min(len(state["buttons"]) + 1, 3)
            context.user_data["admin_state"] = state
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("🔘 texto del botón", [f"Escribe la etiqueta del botón {state['button_number']}/3 (máximo 64 caracteres)."]),
                reply_markup=broadcast_cancel_keyboard(),
            )
            return
        if action == "no_button" and state.get("step") == "broadcast_button_choice":
            state.update({"step": "broadcast_confirm", "buttons": []})
            context.user_data["admin_state"] = state
            await query.answer()
            await edit_query_message_text(
                query.message,
                broadcast_preview_text(state),
                parse_mode=None,
                reply_markup=broadcast_confirmation_keyboard(),
            )
            return
        if action == "finish_buttons" and state.get("step") == "broadcast_button_choice":
            state["step"] = "broadcast_confirm"
            context.user_data["admin_state"] = state
            await query.answer()
            await edit_query_message_text(
                query.message,
                broadcast_preview_text(state),
                parse_mode=None,
                reply_markup=broadcast_confirmation_keyboard(),
            )
            return
        if action == "send" and state.get("step") == "broadcast_confirm":
            body = str(state.get("body", "")).strip()
            if not body:
                await query.answer(sc("Falta el texto de la difusión"), show_alert=True)
                return
            buttons = state.get("buttons", [])
            if not isinstance(buttons, list) or len(buttons) > 3 or any(
                not isinstance(item, dict)
                or not str(item.get("label", "")).strip()
                or not valid_broadcast_button_url(str(item.get("url", "")).strip())
                for item in buttons
            ):
                await query.answer(sc("La configuración de los botones no es válida"), show_alert=True)
                return
            context.user_data.pop("admin_state", None)
            await query.answer(sc("Difusión iniciada"))
            total, sent, failed, results = await broadcast_admin_message(
                context.bot,
                body,
                media_type=state.get("media_type"),
                media_file_id=state.get("media_file_id"),
                buttons=buttons,
            )
            summary = [f"Canales: {total}", f"Publicados: {sent}", f"Fallidos: {failed}"]
            summary.extend(f"{item['channel'][:28]}: {item['status']}" for item in results[:8])
            if len(results) > 8:
                summary.append(f"… y {len(results) - 8} más")
            await edit_query_message_text(
                query.message,
                card("📢 difusión terminada", summary),
                reply_markup=InlineKeyboardMarkup([[btn("Volver al panel", callback_data="admin:back")]]),
            )
            return
        await query.answer(sc("Completa primero el paso actual"), show_alert=True)
        return
    if query.data == "admin:send_apk":
        if not is_admin(user.id):
            await query.answer(sc("Acción solo para administradores"), show_alert=True)
            return
        await query.answer(sc("Preparando la APK…"))
        try:
            result = await send_latest_app_release_to_configured_todus(
                user.id, context.application,
            )
            await edit_query_message_text(
                query.message,
                card("📲 apk enviada", [
                    f"Versión: v{result['version_name']} ({result['version_code']})",
                    f"Archivo: {result['filename']}",
                    f"Tamaño: {_size_label(result['size'], 0)}",
                    f"Destino ToDus: {result['target_number']}",
                    "La aplicación la verá en Entregas al actualizar esa sección.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ volver al panel", callback_data="admin:back")]]),
            )
        except Exception as exc:
            log.warning("No se pudo enviar la APK desde el panel (%s)", type(exc).__name__)
            await edit_query_message_text(
                query.message,
                card("⚠️ no se envió la apk", [str(exc)[:240]]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ volver al panel", callback_data="admin:back")]]),
            )
        return
    if query.data == "app:pair":
        await query.answer()
        if not await ensure_membership(update, context):
            return
        if query.message and hasattr(query.message, "reply_text"):
            await query.message.reply_text(app_pairing_message(user.id))
        return
    if query.data == "todus:register":
        context.user_data["awaiting_todus_number"] = True
        await query.answer()
        await edit_query_message_text(
            query.message,
            card("📱 envía tu número todus", [
                "Escribe ahora tu número cubano",
                "asociado a ToDus.",
                "",
                "Ejemplo: +53XXXXXXXX",
            ]),
            reply_markup=todus_registration_keyboard(),
        )
        return
    if query.data == "membership:verify":
        await query.answer()
        mark_channel_prompt_completed(user.id)
        referral_notice = ""
        if await complete_pending_referral(user.id, context):
            referral_notice = "\n\n🎁 Recibiste 250 MB gratis y 5$ de bienvenida por entrar con un enlace de invitación."
        await edit_welcome_message(
            query.message,
            user.id,
            getattr(user, "full_name", "") or getattr(user, "first_name", ""),
            getattr(user, "username", None),
            main_keyboard(user.id),
            referral_notice,
        )
        return
    if query.data == "store:open" or query.data.startswith("store:page:"):
        page = 0
        if query.data.startswith("store:page:"):
            try:
                page = max(0, int(query.data.rsplit(":", 1)[-1]))
            except ValueError:
                page = 0
        await query.answer()
        await edit_query_message_text(query.message, store_text(page),
                                      reply_markup=store_keyboard(user.id, page))
        return
    if query.data.startswith("store:item:"):
        item = store_get_item(query.data.split(":", 2)[2])
        if not item:
            await query.answer(sc("Este producto ya no está disponible."), show_alert=True)
            return
        await query.answer()
        await edit_query_message_text(query.message, store_item_text(item, user.id),
                                      reply_markup=store_item_keyboard(item))
        return
    if query.data.startswith("store:cashpoints:"):
        parts = query.data.split(":", 3)
        if len(parts) != 4 or parts[2] not in {"yes", "no"}:
            await query.answer(sc("Selección no válida."), show_alert=True)
            return
        await handle_store_cash_order_choice(query, context, parts[3], parts[2] == "yes")
        return
    if query.data.startswith("store:cash:"):
        item_id = query.data.split(":", 2)[2]
        active = store_open_order_for_user(user.id)
        if active:
            await query.answer(sc("Ya tienes un pedido sin terminar. Revisa el mensaje del bot."), show_alert=True)
            return
        item = store_get_item(item_id)
        if not item or int(item.get("price_cup", 0) or 0) <= 0:
            await query.answer(sc("Este producto no se puede comprar en CUP."), show_alert=True)
            return
        points = purchase_points_stats(user.id)["balance"]
        points_to_use, discount = purchase_point_discount(int(item.get("price_cup", 0) or 0), points)
        if points_to_use and discount:
            price = int(item.get("price_cup", 0) or 0)
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("🎟️ puntos de compra", [
                    f"Puntos disponibles: {points}",
                    "Cada punto reduce un 2% del precio.",
                    f"Precio: {price} CUP",
                    f"Rebaja si los usas: {discount} CUP",
                    f"Total estimado: {max(0, price - discount)} CUP",
                    "",
                    "¿Quieres aplicar tus puntos a esta compra?",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("✅ Sí, usar puntos", callback_data=f"store:cashpoints:yes:{item_id}")],
                    [btn("No, pagar completo", callback_data=f"store:cashpoints:no:{item_id}")],
                    [btn("❌ cancelar", callback_data=f"store:item:{item_id}")],
                ]),
            )
            return
        await handle_store_cash_order_choice(query, context, item_id, False)
        return
    if query.data.startswith("store:method:"):
        parts = query.data.split(":", 3)
        if len(parts) != 4:
            await query.answer(sc("Pedido no válido."), show_alert=True)
            return
        method_key, order_id = parts[2], parts[3]
        method = {"transfer": "Transfermóvil", "saldo": "Saldo móvil"}.get(method_key)
        order = store_order(order_id)
        if not method or not order or int(order.get("user_id", 0) or 0) != user.id or order.get("status") != "awaiting_method":
            await query.answer(sc("Pedido vencido o no válido."), show_alert=True)
            return
        order = store_update_order(order_id, method=method, status="awaiting_receipt")
        await query.answer()
        reseller_premium = _is_retained_reseller_premium_order(order)
        if reseller_premium:
            amount = max(0, int(order.get("amount_cup", 0) or 0))
            commission = max(0, int(order.get("reseller_commission_cup", 0) or 0))
            owner_due = max(0, int(order.get("owner_amount_due_cup", amount - commission) or 0))
            text = card("👑 paga a tu revendedor", [
                f"Pedido: {order_id}",
                f"Plan: {order['item']['title']}",
                f"Paga {amount} CUP a tu revendedor mediante {method}.",
                f"El revendedor transfiere {owner_due} CUP al propietario y conserva {commission} CUP.",
                f"El propietario verificará la transferencia de {owner_due} CUP antes de activar Premium.",
                "Comparte con tu revendedor el ID del pedido.",
            ])
            await edit_query_message_text(
                query.message, text,
                reply_markup=InlineKeyboardMarkup([[
                    btn("❌ cancelar pedido", callback_data=f"store:cancel:{order_id}")
                ]]),
            )
            await notify_store_admins(context.bot, order)
            return
        await edit_query_message_text(
            query.message,
            card("🧾 envía el comprobante", [
                f"Pedido: {order_id}",
                f"{'Plan' if order['item'].get('kind') == 'premium' else 'Artículo'}: {order['item']['title']}",
                f"Pago: {method} · {order['amount_cup']} CUP",
                *payment_details_lines(),
                "Luego envía aquí una foto o documento del comprobante.",
                "Un administrador verificará el pago y entregará la compra.",
            ]),
            reply_markup=InlineKeyboardMarkup(
                payment_details_keyboard()
                + [[btn("❌ cancelar pedido", callback_data=f"store:cancel:{order_id}")]]
            ),
        )
        await notify_store_admins(context.bot, order)
        return
    if query.data.startswith("store:cancel:"):
        order_id = query.data.rsplit(":", 1)[-1]
        order = store_order(order_id)
        if (not order or int(order.get("user_id", 0) or 0) != user.id
                or order.get("status") not in {"awaiting_method", "awaiting_receipt"}):
            await query.answer(sc("No se puede cancelar este pedido."), show_alert=True)
            return
        store_update_order(order_id, status="cancelled")
        await query.answer(sc("Pedido cancelado"))
        if order.get("item", {}).get("kind") == "premium":
            await edit_query_message_text(query.message, plans_text(user.id), reply_markup=plans_keyboard(user.id))
        else:
            await edit_query_message_text(query.message, store_text(), reply_markup=store_keyboard(user.id))
        return
    if query.data.startswith("store:redeem:"):
        item_id = query.data.split(":", 2)[2]
        if store_open_order_for_user(user.id):
            await query.answer(sc("Termina o cancela primero tu pedido pendiente."), show_alert=True)
            return
        ok, reason, order, new_balance = store_redeem_with_balance(
            user.id, item_id,
            getattr(user, "full_name", "") or getattr(user, "first_name", "Usuario"),
            getattr(user, "username", None),
        )
        if not ok:
            notice = {
                "insufficient": "No tienes saldo suficiente.",
                "unavailable": "El canje con referidos no está habilitado para este producto.",
                "missing": "Este producto ya no está disponible.",
            }.get(reason, "No se pudo completar el canje.")
            await query.answer(sc(notice), show_alert=True)
            return
        await query.answer(sc("Canje confirmado"))
        is_premium = order.get("item", {}).get("kind") == "premium"
        await edit_query_message_text(query.message, card("🎁 canje confirmado", [
            f"{'Plan' if is_premium else 'Artículo'}: {order['item']['title']}",
            f"Descontado: {order['amount_referral']}$ de referidos",
            f"Saldo restante: {new_balance}$",
            "Preparando la entrega…",
        ]), reply_markup=InlineKeyboardMarkup([[
            btn("👑 volver a Planes" if is_premium else "🛍️ volver a la Tienda",
                callback_data="plans" if is_premium else "store:open")
        ]]))
        await notify_store_admins(context.bot, order)
        success, message = await deliver_store_order(context.bot, order)
        if success:
            schedule_data_backup(context.application, "canje en tienda")
        await context.bot.send_message(chat_id=user.id, text=sc(message))
        return
    # El saldo/planes debe abrirse directamente desde la botonera principal;
    # no debe quedar bloqueado por una comprobación de membresía que falle.
    if query.data in {"balance", "referral:show", "referrals:open"}:
        await query.answer()
        await edit_query_message_text(query.message,
            referrals_text(user.id, context.application.bot_data.get("bot_username")),
            reply_markup=referrals_keyboard(user.id, context.application.bot_data.get("bot_username")),
        )
        return
    if query.data == "data_packages:open":
        await query.answer()
        await edit_query_message_text(
            query.message, data_packages_text(user.id),
            reply_markup=data_packages_keyboard(user.id),
        )
        return
    if query.data.startswith("data_package:"):
        parts = query.data.split(":", 2)
        action = parts[1] if len(parts) > 1 else ""
        package_key = parts[2] if len(parts) > 2 else ""
        package = DATA_PACKAGES.get(package_key)
        if is_owner(user.id) or package is None:
            await query.answer(sc("Este paquete no está disponible para tu cuenta."), show_alert=True)
            await edit_query_message_text(
                query.message, data_packages_text(user.id),
                reply_markup=data_packages_keyboard(user.id),
            )
            return
        if get_user_plan(user.id) != "premium":
            await query.answer(sc("El plan Gratis tiene un límite total de 250 MiB cada 24 horas; los bonos no lo amplían."), show_alert=True)
            await edit_query_message_text(
                query.message, data_packages_text(user.id),
                reply_markup=data_packages_keyboard(user.id),
            )
            return
        if action == "select":
            await query.answer()
            await edit_query_message_text(
                query.message, data_package_confirmation_text(user.id, package_key),
                reply_markup=data_package_confirmation_keyboard(package_key),
            )
            return
        if action == "confirm":
            ok, reason, credits_left, quota_left = purchase_data_package(
                user.id, package_key, getattr(query, "id", None),
            )
            if not ok:
                if reason == "insufficient":
                    notice = (f"Necesitas {package['referrals']} referidos; "
                              f"tienes {credits_left}. Cada persona referida válida cuenta una vez.")
                elif reason == "premium_required":
                    notice = "El plan Gratis tiene un límite total de 250 MiB cada 24 horas; los bonos no lo amplían. Tus referidos no se descontaron."
                elif reason == "request_conflict":
                    notice = "Este canje ya se usó para otra solicitud. Vuelve a abrir los paquetes."
                elif reason == "storage_error":
                    notice = "No se pudo guardar el canje; tus referidos no se descontaron. Inténtalo otra vez."
                else:
                    notice = "No se pudo completar el canje."
                await query.answer(sc(notice), show_alert=True)
                await edit_query_message_text(
                    query.message, data_packages_text(user.id),
                    reply_markup=data_packages_keyboard(user.id),
                )
                return
            schedule_data_backup(context.application, "canje de paquete de datos por referidos")
            await query.answer(sc("Paquete canjeado"))
            await edit_query_message_text(query.message, card("✅ paquete de datos canjeado", [
                f"Paquete: {package['name']}",
                f"Créditos restantes: {credits_left}",
                f"Datos disponibles: {data_quota_label(quota_left)}",
                "El bono no vence y se usa junto con tu cuota gratis.",
            ]) + f"\n\n{BOT_FOOTER}", reply_markup=InlineKeyboardMarkup([
                [btn("📦 otros paquetes", callback_data="data_packages:open")],
                [btn("🏠 inicio", callback_data="home")],
            ]))
            return
        await query.answer(sc("Acción de paquete no válida."), show_alert=True)
        return
    if query.data == "plans" or query.data.startswith(("plans:buy", "plans:cash", "plans:confirm:", "plans:purchase:", "plans:unavailable:")):
        await query.answer()
        await edit_query_message_text(query.message,
            plans_text(user.id, context.application.bot_data.get("bot_username")),
            reply_markup=plans_keyboard(user.id, context.application.bot_data.get("bot_username")),
        )
        return
    if not is_owner(user.id) and not await user_has_required_memberships(context.bot, user.id):
        await query.answer()
        labels = await required_chat_labels(context.bot)
        await edit_query_message_text(query.message,
            membership_prompt_text(*labels),
            reply_markup=membership_keyboard(*labels),
        )
        return
    await query.answer()

    if query.data == "top:users":
        await edit_query_message_text(query.message,
            public_leaderboard_text(),
            reply_markup=InlineKeyboardMarkup([[btn("🏠 inicio", callback_data="home")]]),
        )
        return

    if query.data == "all_menu":
        await edit_query_message_text(query.message,
            card("📄 menú completo", [
                "Elige una función del bot:",
                "subir archivos, revisar tu cuota,",
                "consultar referidos o ver ayuda.",
            ]),
            reply_markup=all_menu_keyboard(),
        )
        return

    if query.data == "action_menu":
        await edit_query_message_text(query.message,
            card("⚙️ acciones", [
                "Gestiona tus transferencias,",
                "consulta tu saldo y revisa los datos.",
            ]),
            reply_markup=action_menu_keyboard(),
        )
        return

    if query.data == "my_info":
        await send_service_info_message(
            query.message,
            user.id,
            getattr(user, "full_name", "") or getattr(user, "first_name", ""),
            getattr(user, "username", None),
        )
        return

    if query.data == "service_info":
        await edit_query_message_text(
            query.message,
            profile_text(
                user.id,
                getattr(user, "full_name", "") or getattr(user, "first_name", ""),
                getattr(user, "username", None),
            ),
            reply_markup=main_keyboard(user.id),
        )
        return

    if query.data in {"balance", "referral:show", "referrals:open"}:
        await edit_query_message_text(query.message,
            referrals_text(user.id, context.application.bot_data.get("bot_username")),
            reply_markup=referrals_keyboard(user.id, context.application.bot_data.get("bot_username")),
        )
        return

    if query.data.startswith("admin:"):
        if not is_admin(user.id):
            await query.answer(sc("Sin acceso"), show_alert=True)
            return

        if query.data == "admin:store:resellers":
            context.user_data.pop("admin_state", None)
            text, markup = store_reseller_admin_text()
            await query.answer()
            await edit_query_message_text(query.message, text, reply_markup=markup)
            return

        if query.data == "admin:store:reseller:rate":
            context.user_data["admin_state"] = {"step": "reseller_default_rate"}
            await query.answer()
            await edit_query_message_text(query.message, card("⚙️ comisión global", [
                f"Tasa actual: {store_reseller_default_commission_percent()}%.",
                "Escribe un porcentaje entero de 1 a 50. Se aplicará a los revendedores activos y a los nuevos pedidos.",
            ]), reply_markup=InlineKeyboardMarkup([[btn("Cancelar", callback_data="admin:store:resellers")]]))
            return

        application_match = re.fullmatch(r"admin:store:reseller:application:([a-f0-9]{16})", query.data)
        if application_match:
            application = store_reseller_application(application_match.group(1))
            if not application:
                await query.answer(sc("La solicitud ya no está disponible"), show_alert=True)
                return
            text, markup = store_reseller_application_text(application)
            await query.answer()
            await edit_query_message_text(query.message, text, reply_markup=markup)
            return

        review_match = re.fullmatch(r"admin:store:reseller:review:([a-f0-9]{16}):(approve|reject)", query.data)
        if review_match:
            application_id, action = review_match.groups()
            reviewed = store_reseller_review(application_id, action, user.id)
            await query.answer(sc("Solicitud actualizada") if reviewed else sc("La solicitud ya fue revisada"),
                               show_alert=not reviewed)
            if reviewed and action == "approve":
                target_id = int(reviewed.get("user_id", 0) or 0)
                link = reseller_link(target_id, context.application.bot_data.get("bot_username"))
                try:
                    await context.bot.send_message(chat_id=target_id, text=card("✅ solicitud aceptada", [
                        "Tu cuenta de revendedor está activa.",
                        f"Enlace personal: {link}",
                        "Ya puedes elegir planes y enviar solicitudes para tus clientes desde la sección de revendedores de la APK.",
                        "El administrador revisará la transferencia antes de activar cada plan.",
                    ]))
                except Exception:
                    log.info("No se pudo notificar aprobación reseller al usuario %s", target_id)
            text, markup = store_reseller_admin_text()
            await edit_query_message_text(query.message, text, reply_markup=markup)
            return

        profile_match = re.fullmatch(r"admin:store:reseller:profile:(\d{1,20})", query.data)
        if profile_match:
            target_id = int(profile_match.group(1))
            profile = next((row for row in store_reseller_admin_list(100)[1]
                            if int(row.get("user_id", 0) or 0) == target_id), None)
            if not profile:
                await query.answer(sc("Cuenta no disponible"), show_alert=True)
                return
            text, markup = store_reseller_profile_text(profile)
            await query.answer()
            await edit_query_message_text(query.message, text, reply_markup=markup)
            return

        reseller_action_match = re.fullmatch(r"admin:store:reseller:(suspend|activate|paid):(\d{1,20})", query.data)
        if reseller_action_match:
            action, target_text = reseller_action_match.groups()
            target_id = int(target_text)
            if action == "paid":
                result = store_reseller_mark_paid(target_id, user.id)
                message = (f"Liquidación registrada: {result['amount_cup']} CUP."
                           if result else "No hay saldo pendiente para liquidar.")
                ok = bool(result)
            else:
                status = "suspended" if action == "suspend" else "approved"
                result = store_reseller_set_status(target_id, status, user.id)
                message = "Estado actualizado." if result else "No se pudo actualizar el estado."
                ok = bool(result)
            await query.answer(sc(message), show_alert=not ok)
            profile = next((row for row in store_reseller_admin_list(100)[1]
                            if int(row.get("user_id", 0) or 0) == target_id), None)
            if profile:
                text, markup = store_reseller_profile_text(profile)
                await edit_query_message_text(query.message, text, reply_markup=markup)
            return

        if query.data == "admin:store:skip_description":
            state = context.user_data.get("admin_state")
            if not isinstance(state, dict) or state.get("step") != "store_description":
                await query.answer(sc("Paso no válido; reinicia la publicación."), show_alert=True)
                return
            state.update({"description": "", "step": "store_category"})
            context.user_data["admin_state"] = state
            await query.answer()
            await edit_query_message_text(query.message, card("📂 categoría", [
                "Selecciona la categoría del producto.",
            ]), reply_markup=store_category_keyboard("admin:store:new_category"))
            return

        if query.data.startswith("admin:store:new_category:"):
            state = context.user_data.get("admin_state")
            category = query.data.rsplit(":", 1)[-1]
            if not isinstance(state, dict) or state.get("step") != "store_category" or category not in _STORE_PRODUCT_CATEGORIES:
                await query.answer(sc("Paso no válido; reinicia la publicación."), show_alert=True)
                return
            state.update({"category": category, "step": "store_cash_price"})
            context.user_data["admin_state"] = state
            await query.answer()
            await edit_query_message_text(query.message, card("💵 precio CUP", [
                "Escribe el precio entero en CUP (0 si no se ofrece pago en CUP).",
            ]), reply_markup=InlineKeyboardMarkup([[btn("❌ cancelar", callback_data="admin:store")]]))
            return

        if query.data.startswith("admin:store:new_photo:"):
            state = context.user_data.get("admin_state")
            answer = query.data.rsplit(":", 1)[-1]
            if not isinstance(state, dict) or state.get("step") != "store_photo_choice" or answer not in {"yes", "no"}:
                await query.answer(sc("Paso no válido; reinicia la publicación."), show_alert=True)
                return
            if answer == "yes":
                state["step"] = "store_photo"
                context.user_data["admin_state"] = state
                await query.answer()
                await edit_query_message_text(query.message, card("🖼️ foto opcional", [
                    "Envía una foto de Telegram para mostrarla como imagen del producto.",
                    "No es el archivo que se entrega al comprador.",
                ]), reply_markup=InlineKeyboardMarkup([[btn("❌ cancelar", callback_data="admin:store")]]))
                return
            try:
                product_id = _store_finish_new_product(state)
            except (TypeError, ValueError, OSError):
                log.exception("No se pudo publicar un producto de tienda")
                await query.answer(sc("No se pudo guardar el producto."), show_alert=True)
                context.user_data.pop("admin_state", None)
                return
            context.user_data.pop("admin_state", None)
            schedule_data_backup(context.application, "producto de tienda publicado")
            await query.answer(sc("Producto publicado"))
            await edit_query_message_text(query.message, card("✅ producto creado", [
                f"{state.get('title', '')} · {int(state.get('price_cup', 0))} CUP",
                f"Canje con referidos: {int(state.get('referral_price', 0))}$",
                f"ID: {{mono:{product_id}}}", "Publicado en el bot y en la APK.",
            ]), reply_markup=InlineKeyboardMarkup([[btn("🛍️ gestión de la Tienda", callback_data="admin:store")]]))
            return

        if query.data.startswith("admin:store:edit_category:"):
            parts = query.data.split(":")
            if len(parts) != 5:
                await query.answer(sc("Categoría no válida."), show_alert=True)
                return
            product_id, category = parts[3], parts[4]
            state = context.user_data.get("admin_state")
            if (not isinstance(state, dict) or state.get("step") != "store_edit_category"
                    or str(state.get("product_id")) != product_id or category not in _STORE_PRODUCT_CATEGORIES):
                await query.answer(sc("Selección caducada."), show_alert=True)
                return
            item = store_update_product(product_id, category=category)
            context.user_data.pop("admin_state", None)
            await query.answer(sc("Categoría actualizada") if item else sc("Producto no disponible"), show_alert=not item)
            if item:
                schedule_data_backup(context.application, "categoría de producto de tienda actualizada")
                await edit_query_message_text(query.message, store_admin_product_text(item),
                                              reply_markup=store_admin_product_keyboard(item))
            return

        if query.data.startswith("admin:store:manage:"):
            product_id = query.data.rsplit(":", 1)[-1]
            item = next((entry for entry in store_admin_catalog() if str(entry.get("id")) == product_id), None)
            if not item:
                await query.answer(sc("Producto no disponible."), show_alert=True)
                return
            context.user_data.pop("admin_state", None)
            await query.answer()
            await edit_query_message_text(query.message, store_admin_product_text(item),
                                          reply_markup=store_admin_product_keyboard(item))
            return

        if query.data.startswith("admin:store:edit:"):
            parts = query.data.split(":")
            if len(parts) != 5:
                await query.answer(sc("Campo no válido."), show_alert=True)
                return
            field, product_id = parts[3], parts[4]
            item = next((entry for entry in store_admin_catalog() if str(entry.get("id")) == product_id), None)
            if not item or field not in {"title", "description", "category", "price_cup", "referral_price"}:
                await query.answer(sc("Producto o campo no disponible."), show_alert=True)
                return
            if field == "category":
                context.user_data["admin_state"] = {"step": "store_edit_category", "product_id": product_id}
                await query.answer()
                await edit_query_message_text(query.message, card("📂 categoría", ["Selecciona Premium, VIP u Otro."]),
                                              reply_markup=store_category_keyboard(f"admin:store:edit_category:{product_id}"))
                return
            context.user_data["admin_state"] = {"step": f"store_edit_{field}", "product_id": product_id}
            prompts = {
                "title": "Escribe el nuevo nombre (1–80 caracteres).",
                "description": "Escribe la nueva descripción (máximo 2000 caracteres). Envía - para dejarla vacía.",
                "price_cup": "Escribe un precio entero entre 0 y 10000000 CUP.",
                "referral_price": "Escribe un precio entero entre 0 y 10000000; 0 desactiva el canje.",
            }
            await query.answer()
            await edit_query_message_text(query.message, card("✏️ editar producto", [prompts[field]]),
                                          reply_markup=InlineKeyboardMarkup([[btn("❌ cancelar", callback_data=f"admin:store:manage:{product_id}")]]))
            return

        if query.data.startswith(("admin:store:replace_file:", "admin:store:replace_photo:")):
            product_id = query.data.rsplit(":", 1)[-1]
            item = next((entry for entry in store_admin_catalog() if str(entry.get("id")) == product_id), None)
            if not item:
                await query.answer(sc("Producto no disponible."), show_alert=True)
                return
            is_photo = query.data.startswith("admin:store:replace_photo:")
            context.user_data["admin_state"] = {
                "step": "store_edit_photo" if is_photo else "store_edit_file", "product_id": product_id,
            }
            await query.answer()
            await edit_query_message_text(query.message, card("🖼️ reemplazar foto" if is_photo else "📄 reemplazar entrega", [
                "Envía una foto de Telegram; no sustituye el archivo de entrega." if is_photo
                else "Envía como documento el nuevo archivo que recibirá el comprador.",
            ]), reply_markup=InlineKeyboardMarkup([[btn("❌ cancelar", callback_data=f"admin:store:manage:{product_id}")]]))
            return

        if query.data.startswith("admin:store:remove_photo:"):
            product_id = query.data.rsplit(":", 1)[-1]
            item = store_update_product(product_id, photo_file_id=None)
            await query.answer(sc("Foto eliminada") if item else sc("Producto no disponible"), show_alert=not item)
            if item:
                schedule_data_backup(context.application, "foto de producto de tienda eliminada")
                await edit_query_message_text(query.message, store_admin_product_text(item),
                                              reply_markup=store_admin_product_keyboard(item))
            return

        for action, field in (("toggle_active", "active"), ("toggle_bot", "visible_en_bot"),
                              ("toggle_app", "visible_en_app"), ("toggle_popular", "popular")):
            prefix = f"admin:store:{action}:"
            if query.data.startswith(prefix):
                product_id = query.data[len(prefix):]
                item = next((entry for entry in store_admin_catalog() if str(entry.get("id")) == product_id), None)
                if not item:
                    await query.answer(sc("Producto no disponible."), show_alert=True)
                    return
                default = field in {"active", "visible_en_bot"}
                updated = store_update_product(product_id, **{field: not item.get(field, default)})
                await query.answer(sc("Producto actualizado") if updated else sc("No se pudo guardar"), show_alert=not updated)
                if updated:
                    schedule_data_backup(context.application, "visibilidad o estado de producto actualizado")
                    await edit_query_message_text(query.message, store_admin_product_text(updated),
                                                  reply_markup=store_admin_product_keyboard(updated))
                return

        if query.data.startswith("admin:store:delete:"):
            product_id = query.data.rsplit(":", 1)[-1]
            if not any(str(item.get("id")) == product_id for item in store_admin_catalog()):
                await query.answer(sc("Producto no disponible."), show_alert=True)
                return
            await query.answer()
            await edit_query_message_text(query.message, card("⚠️ borrar publicación", [
                "Se borrará la publicación de la Tienda.",
                "Los snapshots de pedidos previos se conservan.",
            ]), reply_markup=InlineKeyboardMarkup([
                [btn("🗑️ confirmar borrado", callback_data=f"admin:store:delete_confirm:{product_id}")],
                [btn("❌ cancelar", callback_data=f"admin:store:manage:{product_id}")],
            ]))
            return

        if query.data.startswith("admin:store:delete_confirm:"):
            product_id = query.data.rsplit(":", 1)[-1]
            removed = store_delete_product(product_id)
            if removed:
                schedule_data_backup(context.application, "publicación de tienda borrada")
            await query.answer(sc("Publicación borrada; pedidos conservados") if removed else sc("Producto no disponible"), show_alert=not removed)
            await edit_query_message_text(query.message, card("🗃️ publicaciones de la Tienda", [
                "Publicación eliminada. Los pedidos previos siguen registrados.",
            ]), reply_markup=store_admin_products_keyboard())
            return

        if query.data == "admin:store":
            context.user_data.pop("admin_state", None)
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("🛍️ gestión de la Tienda", [
                    "Publica archivos o crea planes Premium manuales",
                    "con duración y precios propios.",
                    "Los planes se activan al aprobar el pago.",
                    "Los planes no se publican en la Tienda de la APK.",
                    "Los pagos en CUP requieren comprobante.",
                ]),
                reply_markup=store_admin_keyboard(),
            )
            return

        if query.data == "admin:store:plan_add":
            context.user_data["admin_state"] = {"step": "store_plan_title"}
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("👑 añadir plan manual", [
                    "Escribe el nombre que verán los usuarios.",
                    "Después indicarás duración, precio CUP y precio opcional con referidos.",
                    "El plan se activará automáticamente cuando un administrador apruebe el pago.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("❌ cancelar", callback_data="admin:store")]]),
            )
            return

        if query.data == "admin:store:plans":
            plans = store_manual_premium_offers()
            lines = [f"Planes manuales guardados: {len(plans)}.",
                     "Pulsa un plan para retirarlo; los pedidos anteriores se conservan."]
            if plans:
                lines += ["", *[
                    f"• {premium_offer_display_title(item)} · {int(item.get('price_cup', 0))} CUP · "
                    f"{int(item.get('referral_price', 0))}$ con referidos"
                    for item in plans[:30]
                ]]
            await query.answer()
            await edit_query_message_text(
                query.message, card("🗂️ planes manuales", lines),
                reply_markup=store_admin_manual_plans_keyboard(),
            )
            return

        if query.data.startswith("admin:store:plan_delete:"):
            offer_id = query.data.rsplit(":", 1)[-1]
            offer = next((item for item in store_manual_premium_offers()
                          if str(item.get("id")) == offer_id), None)
            if not offer:
                await query.answer(sc("El plan ya no está disponible."), show_alert=True)
                return
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("⚠️ retirar plan manual", [
                    f"{premium_offer_display_title(offer)} · {int(offer.get('price_cup', 0))} CUP",
                    "Dejará de mostrarse en el bot; los pedidos ya creados se conservan.",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("🗑️ confirmar retiro", callback_data=f"admin:store:plan_delete_confirm:{offer_id}")],
                    [btn("⬅️ volver a planes", callback_data="admin:store:plans")],
                ]),
            )
            return

        if query.data.startswith("admin:store:plan_delete_confirm:"):
            offer_id = query.data.rsplit(":", 1)[-1]
            removed = store_delete_manual_premium_offer(offer_id)
            if removed:
                schedule_data_backup(context.application, "plan manual de tienda retirado")
            await query.answer(sc("Plan retirado") if removed else sc("El plan ya no está disponible."),
                               show_alert=not removed)
            await edit_query_message_text(
                query.message, card("🗂️ planes manuales", [
                    "Plan retirado. Los pedidos previos se conservan."
                    if removed else "No se modificaron los planes."
                ]), reply_markup=store_admin_manual_plans_keyboard(),
            )
            return

        if query.data == "admin:store:add":
            context.user_data["admin_state"] = {"step": "store_file"}
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("📤 publicar en la Tienda", [
                    "1. Envía el archivo de entrega como documento.",
                    "2. Nombre y descripción opcional; puedes omitirla.",
                    "3. Precios CUP y referidos (0 desactiva ese método).",
                    "4. Foto opcional, separada del archivo de entrega.",
                    "La publicación aparecerá en el bot y la APK, sin marcarse como Popular.",
                    "Límite de envío: 50 MiB.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("❌ cancelar", callback_data="admin:store")]]),
            )
            return

        if query.data in {"admin:store:premium", "admin:premium:prices"}:
            store_data = _store_read()
            referral_prices = store_data.get("premium_referral_prices", {})
            lines = ["El precio CUP de las ofertas es fijo.", "Configura también un precio con referidos.", "0 desactiva el canje.", ""]
            for days, offer in STORE_PREMIUM_OFFERS.items():
                referral = int(referral_prices.get(str(days), 0) or 0)
                lines.append(f"{days} días · {offer['price_cup']} CUP · {referral}$ con referidos")
            keyboard = InlineKeyboardMarkup([
                [btn(f"✏️ {days} días", callback_data=f"admin:premium:prices_days:{days}")]
                for days in STORE_PREMIUM_OFFERS
            ] + [[btn("⬅️ planes Premium", callback_data="admin:premium_menu")]])
            await query.answer()
            await edit_query_message_text(query.message, card("👑 precios Premium", lines), reply_markup=keyboard)
            return

        if query.data.startswith(("admin:store:premium_days:", "admin:premium:prices_days:")):
            try:
                days = int(query.data.rsplit(":", 1)[-1])
            except ValueError:
                days = 0
            if days not in STORE_PREMIUM_OFFERS:
                await query.answer(sc("Oferta no válida."), show_alert=True)
                return
            context.user_data["admin_state"] = {"step": "store_premium_referral_price", "days": days}
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("💰 precio de canje", [
                    f"Premium · {days} días · {STORE_PREMIUM_OFFERS[days]['price_cup']} CUP",
                    "Escribe el precio entero en saldo de referidos.",
                    "Escribe 0 para desactivar el canje.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("❌ cancelar", callback_data="admin:premium:prices")]]),
            )
            return

        if query.data == "admin:store:products":
            products = store_admin_catalog()
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("🗃️ publicaciones de la Tienda", [
                    f"Productos: {len(products)} · activos: {sum(bool(item.get('active', True)) for item in products)}",
                    f"Visibles en bot: {sum(bool(item.get('visible_en_bot', True)) for item in products)} · app: {sum(_store_product_visible_in_app(item) for item in products)}",
                    "Abre un producto para editar campos, archivo/foto, visibilidad, estado y Popular.",
                    "Borrar una publicación no elimina snapshots de pedidos previos.",
                ]),
                reply_markup=store_admin_products_keyboard(),
            )
            return

        if query.data.startswith("admin:store:archive:"):
            product_id = query.data.rsplit(":", 1)[-1]
            removed = store_archive_product(product_id)
            if removed:
                schedule_data_backup(context.application, "producto de tienda retirado")
            await query.answer(sc("Producto retirado") if removed else sc("Producto no disponible"), show_alert=not removed)
            await edit_query_message_text(
                query.message,
                card("🗃️ publicaciones de la Tienda", ["Tienda actualizada."]),
                reply_markup=store_admin_products_keyboard(),
            )
            return

        if query.data == "admin:store:orders":
            await query.answer()
            await edit_query_message_text(
                query.message, store_admin_orders_text(),
                reply_markup=store_admin_orders_keyboard(),
            )
            return

        if query.data == "admin:store:orders_clear":
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("🧹 archivar pedidos finalizados", [
                    "Se ocultarán de esta lista los pedidos entregados, rechazados o cancelados.",
                    "Los pedidos abiertos seguirán visibles y el historial de ventas no se borrará.",
                    "¿Quieres continuar?",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("Sí, archivar finalizados", callback_data="admin:store:orders_clear_confirm")],
                    [btn("Cancelar", callback_data="admin:store:orders")],
                ]),
            )
            return

        if query.data == "admin:store:orders_clear_confirm":
            archived_count, open_count = store_archive_recent_orders()
            schedule_data_backup(context.application, "pedidos finalizados archivados de la vista reciente")
            await query.answer(sc("Lista actualizada"))
            await edit_query_message_text(
                query.message,
                card("✅ pedidos recientes actualizados", [
                    f"Pedidos finalizados ocultos: {archived_count}",
                    f"Pedidos abiertos que se conservaron: {open_count}",
                    "El registro completo de ventas permanece intacto.",
                ]),
                reply_markup=store_admin_orders_keyboard(),
            )
            return

        if query.data.startswith(("admin:store:open:", "admin:premium:open:")):
            order_id = query.data.rsplit(":", 1)[-1]
            order = store_order(order_id)
            if not order:
                await query.answer(sc("No se encontró el pedido"), show_alert=True)
                return
            item = order.get("item", {}) if isinstance(order.get("item"), dict) else {}
            is_premium_order = item.get("kind") == "premium"
            action_prefix = "admin:premium" if is_premium_order else "admin:store"
            rows = []
            if order.get("status") in {"receipt_received", "delivery_failed"}:
                rows.append([btn("📦 verificar y entregar", callback_data=f"{action_prefix}:approve:{order_id}")])
            if order.get("status") == "receipt_received":
                rows.append([btn("❌ rechazar pedido", callback_data=f"{action_prefix}:reject:{order_id}")])
            if order.get("status") in STORE_OPEN_STATUSES:
                reseller_sale = _is_retained_reseller_premium_order(order)
                if ((order.get("payment_source") == "apk" or reseller_sale)
                        and order.get("status") == "awaiting_receipt"):
                    due = max(0, int(order.get("owner_amount_due_cup", 0) or 0))
                    label = (f"✅ Confirmé recibir {due} CUP" if reseller_sale
                             else "✅ Comprobante revisado; confirmar pago")
                    rows.append([btn(label,
                                     callback_data=f"admin:premium:receipt:{order_id}")])
                rows.append([btn("🔄 actualizar estado", callback_data=f"{action_prefix}:open:{order_id}")])
            rows.append([btn("📦 volver a pedidos/entregas Premium" if is_premium_order else "⬅️ gestión de la Tienda",
                             callback_data="admin:premium:orders" if is_premium_order else "admin:store")])
            await query.answer()
            await edit_query_message_text(
                query.message,
                store_order_notice_text(order),
                reply_markup=InlineKeyboardMarkup(rows),
            )
            return

        if query.data.startswith("admin:premium:receipt:"):
            order_id = query.data.rsplit(":", 1)[-1]
            order = store_order(order_id)
            reseller_sale = _is_retained_reseller_premium_order(order)
            if (not order or (order.get("payment_source") != "apk" and not reseller_sale)
                    or order.get("status") != "awaiting_receipt"
                    or order.get("item", {}).get("kind") != "premium"):
                await query.answer(sc("El pedido ya no espera comprobante."), show_alert=True)
                return
            owner_due = max(0, int(order.get("owner_amount_due_cup", 0) or 0))
            reseller_fee = max(0, int(order.get("reseller_commission_cup", 0) or 0))
            gross = max(0, int(order.get("amount_cup", 0) or 0))
            if reseller_sale and (owner_due <= 0 or owner_due + reseller_fee != gross):
                await query.answer(sc("El reparto del pedido no cuadra; no se puede activar."), show_alert=True)
                return
            verified = store_update_order(
                order_id, status="receipt_received", receipt_verified_by=int(user.id),
                receipt_verified_at=datetime.now(timezone.utc).isoformat(),
                owner_payment_verified=bool(reseller_sale),
                owner_payment_verified_cup=owner_due if reseller_sale else 0,
            )
            if not verified:
                await query.answer(sc("No se pudo actualizar el pedido."), show_alert=True)
                return
            await query.answer(sc("Transferencia confirmada; ahora puedes aprobar la activación."))
            await notify_store_admins(context.bot, verified)
            await edit_query_message_text(
                query.message,
                store_order_notice_text(verified, "✅ comprobante verificado por el administrador"),
                reply_markup=InlineKeyboardMarkup([
                    [btn("📦 aprobar y activar Premium", callback_data=f"admin:premium:approve:{order_id}")],
                    [btn("❌ rechazar solicitud", callback_data=f"admin:premium:reject:{order_id}")],
                    [btn("📦 volver a entregas Premium", callback_data="admin:premium:orders")],
                ]),
            )
            return

        if query.data.startswith(("admin:store:approve:", "admin:premium:approve:")):
            order_id = query.data.rsplit(":", 1)[-1]
            order = store_order(order_id)
            if not order or order.get("status") not in {"receipt_received", "delivery_failed"}:
                await query.answer(sc("El pedido no está pendiente de verificación."), show_alert=True)
                return
            if (_is_retained_reseller_premium_order(order)
                    and (order.get("owner_payment_verified") is not True
                         or int(order.get("owner_payment_verified_cup", 0) or 0)
                         != int(order.get("owner_amount_due_cup", 0) or 0))):
                await query.answer(sc("Confirma primero la recepción de la transferencia del revendedor."), show_alert=True)
                return
            await query.answer(sc("Verificando y entregando…"))
            success, detail = await deliver_store_order(context.bot, order, actor_id=user.id)
            if success:
                schedule_data_backup(context.application, "pedido de Tienda o Premium entregado")
            is_premium_order = order.get("item", {}).get("kind") == "premium"
            await edit_query_message_text(
                query.message,
                card("✅ pedido entregado" if success else "⚠️ entrega pendiente", [detail, f"Pedido: {order_id}"]),
                reply_markup=(InlineKeyboardMarkup([
                    [btn("📦 volver a entregas Premium", callback_data="admin:premium:orders")],
                    [btn("⬅️ planes Premium", callback_data="admin:premium_menu")],
                ]) if is_premium_order else InlineKeyboardMarkup([[
                    btn("⬅️ gestión de la Tienda", callback_data="admin:store")
                ]])),
            )
            return

        if query.data.startswith(("admin:store:reject:", "admin:premium:reject:")):
            order_id = query.data.rsplit(":", 1)[-1]
            order = store_order(order_id)
            if not order or order.get("status") != "receipt_received":
                await query.answer(sc("El pedido no está pendiente de revisión."), show_alert=True)
                return
            rejected = store_update_order(order_id, status="rejected", rejected_by=user.id)
            await query.answer(sc("Pedido rechazado"))
            try:
                await context.bot.send_message(
                    chat_id=int(order["user_id"]),
                    text=card("❌ pago no validado", [
                        f"No se pudo validar el comprobante del pedido {order_id}.",
                        "Contacta al administrador si necesitas ayuda.",
                    ]),
                )
            except Exception:
                pass
            if rejected:
                await notify_store_admins(context.bot, rejected)
            is_premium_order = order.get("item", {}).get("kind") == "premium"
            await edit_query_message_text(
                query.message, card("❌ pedido rechazado", [f"Pedido: {order_id}"]),
                reply_markup=(InlineKeyboardMarkup([
                    [btn("📦 volver a entregas Premium", callback_data="admin:premium:orders")],
                    [btn("⬅️ planes Premium", callback_data="admin:premium_menu")],
                ]) if is_premium_order else InlineKeyboardMarkup([[
                    btn("⬅️ gestión de la Tienda", callback_data="admin:store")
                ]])),
            )
            return

        if query.data == "admin:open":
            await edit_query_message_text(query.message, admin_panel_text(), reply_markup=admin_keyboard(user.id))
            return

        if query.data == "admin:back":
            context.user_data.pop("admin_state", None)
            await edit_query_message_text(query.message, admin_panel_text(), reply_markup=admin_keyboard(user.id))
            return

        if query.data == "admin:sales":
            await query.answer()
            await edit_query_message_text(
                query.message,
                admin_sales_text(user.id),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:admins":
            if not is_owner(user.id):
                await query.answer(sc("Solo el creador puede gestionar administradores"), show_alert=True)
                return
            context.user_data["admin_state"] = {"step": "admin_role_user"}
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("👑 gestión de admin", [
                    "Envía ahora el ID numérico",
                    "del usuario al que quieres",
                    "dar o quitar permisos.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data.startswith("admin:role:"):
            if not is_owner(user.id):
                await query.answer(sc("Solo el creador puede gestionar administradores"), show_alert=True)
                return
            parts = query.data.split(":")
            if len(parts) != 4 or parts[2] not in {"grant", "revoke"}:
                await query.answer(sc("Acción no válida"), show_alert=True)
                return
            try:
                target_id = int(parts[3])
            except ValueError:
                await query.answer(sc("ID no válido"), show_alert=True)
                return
            if target_id <= 0 or is_owner(target_id):
                await query.answer(sc("El creador no se puede modificar"), show_alert=True)
                return
            enabled = parts[2] == "grant"
            changed = set_delegated_admin(target_id, enabled)
            action = "admin otorgado" if enabled else "admin retirado"
            detail = f"✅ {action.capitalize()} para el ID {target_id}." if changed else "Ese usuario ya tenía ese estado."
            context.user_data.pop("admin_state", None)
            await query.answer(sc("Permisos actualizados"))
            await edit_query_message_text(
                query.message,
                card("👑 permisos actualizados", [detail]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:appban:lookup":
            context.user_data["admin_state"] = {"step": "admin_app_user_lookup"}
            await edit_query_message_text(
                query.message,
                card("🔎 buscar usuario de la apk", [
                    "Envía el ID numérico de Telegram.",
                    "Mostraré el estado y la huella del móvil,",
                    "con acciones exclusivas para la APK.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ Usuarios de la APK", callback_data="admin:appusers:0")]]),
            )
            return

        if query.data.startswith("admin:appsupport:"):
            try:
                page = max(0, int(query.data.rsplit(":", 1)[-1]))
            except (TypeError, ValueError):
                page = 0
            await edit_query_message_text(
                query.message,
                admin_app_support_text(page),
                reply_markup=admin_app_support_keyboard(page),
            )
            return

        if query.data.startswith("admin:updateblocks:"):
            try:
                page = max(0, int(query.data.rsplit(":", 1)[-1]))
            except (TypeError, ValueError):
                page = 0
            await query.answer()
            await edit_query_message_text(
                query.message,
                admin_app_update_blocks_text(page),
                reply_markup=admin_app_update_blocks_keyboard(page),
            )
            return

        if query.data.startswith("admin:updateban:"):
            parts = query.data.split(":")
            if len(parts) not in {4, 5} or parts[2] not in {"u", "k"}:
                await query.answer(sc("Acción no válida"), show_alert=True)
                return
            action, ban_id = parts[2], parts[3]
            try:
                page = max(0, int(parts[4])) if len(parts) == 5 else 0
            except (TypeError, ValueError):
                await query.answer(sc("Página no válida"), show_alert=True)
                return
            if not _update_block_callback(action, ban_id):
                await query.answer(sc("Identificador no válido"), show_alert=True)
                return
            if action == "k":
                await query.answer(sc("El bloqueo se mantiene"))
                kept_text = card("⛔ bloqueo mantenido", [
                    "El dispositivo permanece bloqueado.",
                    f"Bloqueo: {{mono:{ban_id}}}",
                ])
                await edit_query_message_text(query.message, kept_text, reply_markup=None)
                return
            await query.answer(sc("Desbloqueando este dispositivo…"))
            try:
                sync_api.unban_app_device_by_ban_id(ban_id, admin_id=user.id)
            except Exception as exc:
                log.warning("No se pudo desbloquear un dispositivo tras rechazos (%s).", type(exc).__name__)
                try:
                    await edit_query_message_text(
                        query.message,
                        admin_app_update_blocks_text(page, "⚠️ No se pudo guardar el cambio; el bloqueo sigue disponible en esta lista."),
                        reply_markup=admin_app_update_blocks_keyboard(page),
                    )
                except Exception as edit_exc:
                    log.warning("No se pudo refrescar la lista de bloqueos (%s).", type(edit_exc).__name__)
                return
            try:
                schedule_data_backup(context.application, "desbloqueo de dispositivo por rechazos de actualización")
            except Exception as exc:
                log.warning("No se pudo programar el respaldo tras desbloquear un dispositivo (%s).", type(exc).__name__)
            try:
                await edit_query_message_text(
                    query.message,
                    admin_app_update_blocks_text(page, "✅ Dispositivo desbloqueado; solo se retiró este bloqueo de APK."),
                    reply_markup=admin_app_update_blocks_keyboard(page),
                )
            except Exception as exc:
                log.warning("El bloqueo se retiró, pero no se actualizó el panel (%s).", type(exc).__name__)
            return

        if query.data.startswith("admin:appusers:"):
            try:
                page = max(0, int(query.data.rsplit(":", 1)[-1]))
            except (TypeError, ValueError):
                page = 0
            await edit_query_message_text(
                query.message,
                admin_app_users_text(page),
                reply_markup=admin_app_users_keyboard(page),
            )
            return

        if query.data.startswith("admin:appban:"):
            page = 0
            try:
                _, _, action, raw_user_id, raw_page = query.data.split(":")
                target_id = int(raw_user_id)
                page = max(0, int(raw_page))
                if target_id <= 0 or action not in {"ban", "unban"}:
                    raise ValueError("invalid_app_ban_action")
                if action == "ban":
                    result = sync_api.ban_app_user(target_id, user.id)
                    device_count = len(result.get("device_ids", []))
                    notice = f"✅ Baneo APK aplicado · Telegram ID {target_id} · móviles: {device_count}."
                    backup_reason = "baneo de usuario de la APK"
                else:
                    result = sync_api.unban_app_user(target_id, admin_id=user.id)
                    device_count = len(result.get("device_ids", []))
                    notice = f"✅ Baneo APK retirado · Telegram ID {target_id} · huellas: {device_count}."
                    backup_reason = "desbaneo de usuario de la APK"
                try:
                    schedule_data_backup(context.application, backup_reason)
                except Exception:
                    log.exception("No se pudo programar el respaldo después de cambiar un ban APK.")
                    notice += " ⚠️ No se pudo programar el respaldo automático."
            except Exception:
                log.exception("Falló el callback del control de acceso exclusivo de la APK.")
                try:
                    await edit_query_message_text(
                        query.message,
                        admin_app_users_text(page, "⚠️ No se pudo guardar el cambio. Actualiza la lista e inténtalo de nuevo."),
                        reply_markup=admin_app_users_keyboard(page),
                    )
                except Exception:
                    log.exception("No se pudo actualizar el panel después de un error de ban APK.")
                return
            try:
                await edit_query_message_text(
                    query.message,
                    admin_app_users_text(page, notice),
                    reply_markup=admin_app_users_keyboard(page),
                )
            except Exception:
                log.exception("El cambio de acceso APK se guardó, pero no se pudo refrescar el panel.")
                if hasattr(query.message, "reply_text"):
                    await query.message.reply_text(notice)
            return

        if query.data.startswith("admin:menu:"):
            section = query.data.split(":", 2)[2]
            if section == "storage":
                section = "history"
            pending_admin_state = context.user_data.get("admin_state")
            if isinstance(pending_admin_state, dict) and str(pending_admin_state.get("step", "")).startswith("ai_"):
                context.user_data.pop("admin_state", None)
            section_titles = {
                "users": ("👥 gestión de usuarios", "Planes, saldo, usuarios y consultas."),
                "history": ("🗂️ historial y todus", "Historial de usuarios y limpieza de mensajes ToDus."),
                "reports": ("📊 estadísticas y reportes", "Uso, ranking y auditoría de planes."),
                "moderation": ("🛡️ moderación", "Bloqueo y desbloqueo de usuarios."),
                "comms": ("📢 comunicación y ayuda", "Difusión y tutorial de administración."),
                "ai": ("🤖 gestión aitod4s3", "Cuentas de la APK independiente y dispositivos vinculados."),
            }
            title, subtitle = section_titles.get(section, ("⚙️ panel de admin", "Selecciona una función."))
            await edit_query_message_text(query.message, card(title, [subtitle, "", "Selecciona una acción:"]), reply_markup=admin_section_keyboard(section))
            return

        if query.data == "admin:ai:pending":
            try:
                requests = ai_auth.pending_accounts()
            except (RuntimeError, OSError):
                await query.answer(sc("No se pudieron leer las solicitudes"), show_alert=True)
                return
            await query.answer()
            await edit_query_message_text(
                query.message, admin_ai_pending_text(requests),
                reply_markup=admin_ai_pending_keyboard(requests),
            )
            return

        if query.data.startswith("admin:ai:approve:") or query.data.startswith("admin:ai:reject:"):
            parts = query.data.split(":", 3)
            if len(parts) != 4 or not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", parts[3]):
                await query.answer(sc("Solicitud no válida"), show_alert=True)
                return
            username = parts[3]
            try:
                changed = (ai_auth.approve_account_request(username)
                           if parts[2] == "approve" else ai_auth.reject_account_request(username))
            except (RuntimeError, OSError):
                await query.answer(sc("No se pudo actualizar la solicitud"), show_alert=True)
                return
            if changed:
                schedule_data_backup(context.application, f"solicitud AiTod4S3 {parts[2]}")
            requests = ai_auth.pending_accounts()
            await query.answer(sc("Solicitud actualizada") if changed else sc("La solicitud ya no existe"), show_alert=not changed)
            await edit_query_message_text(
                query.message, admin_ai_pending_text(requests),
                reply_markup=admin_ai_pending_keyboard(requests),
            )
            return

        if query.data in {"admin:ai:create", "admin:ai:deactivate", "admin:ai:release"}:
            ai_steps = {
                "admin:ai:create": (
                    "ai_create_username",
                    "🤖 Crear cuenta AiTod4S3",
                    "Envía ahora el nombre de usuario (3–32 letras, números, punto, guion o guion bajo).",
                ),
                "admin:ai:deactivate": (
                    "ai_deactivate_username",
                    "🚫 Desactivar cuenta AiTod4S3",
                    "Envía el nombre de usuario de la cuenta que quieres desactivar. Se revocarán sus sesiones.",
                ),
                "admin:ai:release": (
                    "ai_release_username",
                    "📱 Liberar dispositivo AiTod4S3",
                    "Envía el nombre de usuario para liberar su Android vinculado. El próximo inicio de sesión enlazará el nuevo dispositivo.",
                ),
            }
            step, title, prompt = ai_steps[query.data]
            context.user_data["admin_state"] = {"step": step}
            await edit_query_message_text(
                query.message,
                card(title, [prompt, "", "Usa el chat privado del bot."]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ Cancelar y volver", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:balance":
            context.user_data["admin_state"] = {"step": "awaiting_balance_user_id"}
            await edit_query_message_text(query.message,
                card("💰 dar saldo", [
                    "Envía el ID numérico",
                    "del usuario destinatario.",
                    "",
                    "Después indicarás el monto",
                    "y confirmarás la operación.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:premium_menu":
            await edit_query_message_text(query.message,
                card("🧾 planes de compradores", [
                    "Revisa primero la captura",
                    "del pago por Transfermóvil",
                    "o saldo móvil.",
                    "",
                    "Después selecciona la oferta",
                    "y escribe el ID del usuario.",
                    "Todas incluyen descargas sin límite.",
                ]),
                reply_markup=admin_premium_keyboard(user.id),
            )
            return

        if query.data == "admin:premium:remove":
            if not is_owner(user.id):
                await query.answer("Solo el propietario puede retirar Premium.", show_alert=True)
                return
            context.user_data["admin_state"] = {"step": "premium_remove_user"}
            await query.answer()
            await edit_query_message_text(query.message, card("🗑️ quitar Premium", [
                "Envía el ID numérico de Telegram del usuario.",
                "Te mostraré una confirmación antes de retirar el plan.",
            ]), reply_markup=InlineKeyboardMarkup([
                [btn("⬅️ planes Premium", callback_data="admin:premium_menu")],
            ]))
            return

        if query.data.startswith("admin:premium:remove_confirm:"):
            if not is_owner(user.id):
                await query.answer("Solo el propietario puede retirar Premium.", show_alert=True)
                return
            try:
                target_id = int(query.data.rsplit(":", 1)[-1])
            except (TypeError, ValueError):
                await query.answer("ID no válido.", show_alert=True)
                return
            if is_owner(target_id) or get_user_plan(target_id) != "premium":
                await query.answer("El usuario ya no tiene Premium activo.", show_alert=True)
                return
            if not remove_user_premium(target_id, user.id):
                await query.answer("No se pudo retirar Premium ni revocar el código.", show_alert=True)
                return
            context.user_data.pop("admin_state", None)
            schedule_data_backup(context.application, "plan Premium retirado")
            try:
                await context.bot.send_message(
                    chat_id=target_id,
                    text=card("ℹ️ plan actualizado", [
                        "Tu plan Premium fue retirado por el propietario.",
                        "Tu cuenta volvió al plan Gratis.",
                    ]),
                )
            except Exception:
                log.info("No se pudo notificar al usuario %s de la retirada de Premium", target_id)
            await query.answer("Premium retirado y código APK revocado.")
            await edit_query_message_text(query.message, card("✅ Premium retirado", [
                f"ID: {{mono:{target_id}}}",
                "Plan cambiado a Gratis.",
                "Código de activación APK revocado.",
            ]), reply_markup=InlineKeyboardMarkup([
                [btn("⬅️ planes Premium", callback_data="admin:premium_menu")],
            ]))
            return

        if query.data.startswith("admin:premium:remove:"):
            if not is_owner(user.id):
                await query.answer("Solo el propietario puede retirar Premium.", show_alert=True)
                return
            try:
                target_id = int(query.data.rsplit(":", 1)[-1])
            except (TypeError, ValueError):
                await query.answer("ID no válido.", show_alert=True)
                return
            if is_owner(target_id) or get_user_plan(target_id) != "premium":
                await query.answer("El usuario ya no tiene Premium activo.", show_alert=True)
                return
            await query.answer()
            await edit_query_message_text(query.message, card("⚠️ confirmar retirada", [
                f"ID: {{mono:{target_id}}}",
                "Se cambiará al plan Gratis y se revocará su código de activación APK.",
                "Esta acción no se puede deshacer automáticamente.",
            ]), reply_markup=InlineKeyboardMarkup([
                [btn("🗑️ confirmar quitar Premium", callback_data=f"admin:premium:remove_confirm:{target_id}")],
                [btn("❌ cancelar", callback_data="admin:premium_menu")],
            ]))
            return

        if query.data == "admin:premium:orders":
            await edit_query_message_text(
                query.message,
                premium_admin_orders_text(),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ planes Premium", callback_data="admin:premium_menu")]]),
            )
            return

        if query.data.startswith("admin:confirm_balance:"):
            parts = query.data.split(":")
            if len(parts) != 4:
                await query.answer(sc("Operación inválida"), show_alert=True)
                return
            target_id, amount = int(parts[2]), int(parts[3])
            context.user_data.pop("admin_state", None)
            ok, new_balance = grant_user_balance(target_id, amount)
            if not ok:
                await query.answer(sc("No se pudo guardar el saldo"), show_alert=True)
                return
            schedule_data_backup(context.application, "saldo otorgado por administración")
            try:
                await context.bot.send_message(
                    chat_id=target_id,
                    text=card("🎁 saldo recibido", [
                        f"Has recibido {amount}$ de saldo.",
                        f"💰 Saldo actual: {new_balance}$",
                    ]),
                )
            except Exception:
                log.info("No se pudo avisar del saldo al usuario %s", target_id)
            await edit_query_message_text(query.message,
                card("✅ saldo otorgado", [
                    f"ID: {{mono:{target_id}}}",
                    f"Acreditado: {amount}$",
                    f"Saldo actual: {new_balance}$",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:tutorial":
            await edit_query_message_text(query.message,
                admin_tutorial_text(),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:stats":
            plan_data = _load_json(PLAN_DATA_FILE)
            users_data = _load_json(USERS_DATA_FILE).get("users", {})
            known_ids = registered_user_ids()
            total_users = len(known_ids)
            today = _today_key()
            active_today = sum(
                1 for uid in known_ids
                if isinstance(users_data, dict)
                and str(uid) in users_data
                and users_data[str(uid)].get("last_seen_date") == today
            )
            by_plan = {}
            for uid in known_ids:
                info = plan_data.get(str(uid), {"plan": "free"})
                p = info.get("plan", "free")
                by_plan[p] = by_plan.get(p, 0) + 1
            lines = [
                f"👥 Usuarios: {total_users}",
                f"🟢 Activos hoy: {active_today}",
                "",
                "Por plan:",
            ]
            for pk, count in sorted(by_plan.items()):
                pi = get_plan_info(pk)
                lines.append(f"{pi['badge']} {pi['display']}: {count}")
            box = card("📊 estadísticas", lines)
            await edit_query_message_text(query.message,
                f"{box}\n\n{BOT_FOOTER}",
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:top":
            await edit_query_message_text(query.message,
                admin_leaderboard_text(),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data.startswith("admin:users:"):
            try:
                page = max(0, int(query.data.split(":")[-1]))
            except (TypeError, ValueError):
                await edit_query_message_text(
                    query.message,
                    card("⚠️ página inválida", ["No se pudo abrir esa página de usuarios."]),
                    reply_markup=admin_registered_users_keyboard(0),
                )
                return
            await edit_query_message_text(query.message,
                admin_registered_users_text(page),
                reply_markup=admin_registered_users_keyboard(page),
            )
            return

        if query.data.startswith("admin:user:"):
            target_id = int(query.data.split(":")[-1])
            await edit_query_message_text(query.message,
                admin_user_history_text(target_id),
                reply_markup=admin_user_history_keyboard(target_id),
            )
            return

        if query.data == "admin:user_history":
            context.user_data["admin_state"] = {"step": "admin_history_user"}
            await edit_query_message_text(query.message,
                card("🗂️ historial de usuario", ["Envía el ID numérico", "del usuario que quieres gestionar."]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:cloud_user":
            context.user_data["admin_state"] = {"step": "admin_cloud_user"}
            await edit_query_message_text(query.message,
                card("🗑️ borrar archivo", [
                    "Envía el ID numérico del usuario.",
                    "Después podrás elegir el archivo",
                    "y borrarlo de ToDusS3.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:todus_cleanup_confirm":
            data = _load_json(TODUS_SENT_MESSAGES_FILE)
            entries = data.get("messages", []) if isinstance(data, dict) else []
            total = len(entries) if isinstance(entries, list) else 0
            await edit_query_message_text(query.message,
                card("⚠️ limpiar todus", [
                    f"Mensajes registrados: {total}",
                    "Solo se eliminarán archivos y mensajes",
                    "enviados por la cuenta del bot.",
                    "No se borrarán mensajes recibidos ni chats.",
                    "",
                    "La limpieza automática se ejecuta cada hora.",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("✅ borrar ahora", callback_data="admin:todus_cleanup_yes")],
                    [btn("❌ cancelar", callback_data="admin:back")],
                ]),
            )
            return

        if query.data == "admin:todus_cleanup_yes":
            if not (TODUS_BOT_PHONE and TODUS_BOT_PASSWORD):
                await edit_query_message_text(
                    query.message,
                    card("⚠️ todus no está activo", [
                        "La entrega actual no usa ToDus.",
                        "No se ejecutó ninguna limpieza.",
                    ]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
                )
                return
            total, deleted, failed = await asyncio.to_thread(cleanup_todus_sent_messages)
            if deleted:
                schedule_data_backup(context.application, "limpieza manual de mensajes ToDus")
            await edit_query_message_text(query.message,
                card("✅ limpieza todus", [
                    f"Registrados: {total}",
                    f"Eliminados: {deleted}",
                    f"Fallos: {failed}",
                    "Los fallos se conservaron para reintentar." if failed else "",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:cloud_all_confirm":
            total = sum(
                len(entry.get("urls", []))
                for entries in all_task_history().values()
                if isinstance(entries, list)
                for entry in entries
                if isinstance(entry, dict) and isinstance(entry.get("urls"), list)
            )
            await edit_query_message_text(query.message,
                card("⚠️ borrar todo el archivo", [
                    f"Se eliminarán aproximadamente {total} archivos",
                    "subidos a la nube por los usuarios.",
                    "",
                    "Esta acción no se puede deshacer.",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("✅ borrar todo", callback_data="admin:cloud_all_yes")],
                    [btn("❌ cancelar", callback_data="admin:back")],
                ]),
            )
            return

        if query.data == "admin:cloud_all_yes":
            total, deleted, failed, affected = await clear_all_registered_cloud_files(context.application)
            if failed == 0:
                schedule_data_backup(context.application, "borrado global de archivos de nube")
            await edit_query_message_text(query.message,
                card("✅ borrado de nube completado", [
                    f"Archivos encontrados: {total}",
                    f"Eliminados: {deleted}",
                    f"Fallos: {failed}",
                    f"Usuarios afectados: {affected}" if failed == 0 else "El historial se conservó para reintentar.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data in {"admin:block", "admin:unblock"}:
            context.user_data["admin_state"] = {
                "step": "admin_block_user" if query.data == "admin:block" else "admin_unblock_user"
            }
            action = "bloquear" if query.data == "admin:block" else "desbloquear"
            await edit_query_message_text(query.message,
                card("🛡️ gestionar acceso", [
                    f"Envía el ID del usuario que deseas {action}.",
                    "Solo se aceptan IDs numéricos positivos.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:all_history_confirm":
            history_rows = all_task_history()
            total_entries = sum(len(entries) for entries in history_rows.values() if isinstance(entries, list))
            delivery_rows = sync_api.all_deliveries_snapshot()
            total_deliveries = sum(len(rows) for rows in delivery_rows.values())
            manager = context.application.bot_data.get("task_queue")
            jobs = getattr(manager, "jobs", {}) if manager else {}
            completed_jobs = sum(1 for job in jobs.values() if getattr(job, "state", "") == "done") if isinstance(jobs, dict) else 0
            await edit_query_message_text(query.message,
                card("⚠️ borrado global", [
                    f"Se eliminarán {total_entries} historiales,",
                    f"{total_deliveries} entregas de app y {completed_jobs} tareas completas,",
                    "junto con sus archivos de ToDus S3.",
                    "",
                    "Esta acción no se puede deshacer.",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("✅ borrar todo", callback_data="admin:all_history_yes")],
                    [btn("❌ cancelar", callback_data="admin:back")],
                ]),
            )
            return

        if query.data == "admin:all_history_yes":
            total, deleted, failed, affected = await clear_all_registered_cloud_files(context.application)
            if not failed:
                schedule_data_backup(context.application, "borrado global de historial")
            await edit_query_message_text(query.message,
                card("⚠️ borrado parcial" if failed else "✅ historial borrado", [
                    f"Usuarios afectados: {affected}" if not failed else "El historial se conservó para reintentar.",
                    f"Enlaces eliminados: {deleted} de {total}",
                    f"Fallos: {failed}",
                    "",
                    "El historial local quedó vacío." if not failed else "Corrige el almacenamiento y vuelve a intentarlo.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data.startswith("admin:histdel:"):
            _, _, raw_user, raw_index = query.data.split(":")
            target_id, index = int(raw_user), int(raw_index)
            entries = get_task_history(target_id, 50)
            if 0 <= index < len(entries):
                entry = entries[index]
                task_id = entry.get("task_id")
                delivery = sync_api.delivery_for_user(target_id, task_id) if task_id else None
                urls = entry.get("urls", []) if isinstance(entry.get("urls"), list) else []
                parts = delivery.get("parts", []) if isinstance(delivery, dict) else []
                if not await delete_user_owned_cloud_urls(urls + parts, target_id):
                    await query.answer(sc("No se pudo confirmar el borrado remoto; se conservó el registro."), show_alert=True)
                    return
                if delivery and not sync_api.remove_delivery_for_user(target_id, task_id, delivery):
                    await query.answer(sc("La entrega cambió; se conservó el historial."), show_alert=True)
                    return
                delete_task_history_entry(target_id, index)
            await edit_query_message_text(query.message, admin_user_history_text(target_id), reply_markup=admin_user_history_keyboard(target_id))
            return

        if query.data.startswith("admin:histclear:"):
            target_id = int(query.data.split(":")[-1])
            total, deleted, ok = await clear_personal_cloud_history(target_id)
            if not ok:
                await query.answer(sc("No se pudo confirmar el borrado remoto; el historial se conservó."), show_alert=True)
                return
            schedule_data_backup(context.application, "borrado de historial personal desde admin")
            await edit_query_message_text(query.message, admin_user_history_text(target_id), reply_markup=admin_user_history_keyboard(target_id))
            return

        if query.data.startswith("admin:quotareset:"):
            target_id = int(query.data.split(":")[-1])
            reset_user_daily_usage(target_id)
            await edit_query_message_text(query.message, admin_user_history_text(target_id), reply_markup=admin_user_history_keyboard(target_id))
            return

        if query.data == "admin:broadcast":
            context.user_data.pop("admin_state", None)
            await query.answer()
            await edit_query_message_text(query.message,
                card("📢 difusión", [
                    "Publica el anuncio en todos los canales activos.",
                    f"Canales verificados: {len(broadcast_channels())}.",
                    "Confirma en la vista previa antes de enviar.",
                    "Gestiona destinos con /canales en privado.",
                ]),
                reply_markup=broadcast_destination_keyboard(),
            )
            return

        if query.data == "admin:report":
            await edit_query_message_text(query.message,
                admin_report_text(),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:check":
            context.user_data["admin_state"] = {"step": "check_user"}
            lines = [
                "Envía el ID numérico",
                "de Telegram del",
                "usuario a consultar.",
                "",
                "Ejemplo: 123456789",
            ]
            await edit_query_message_text(query.message,
                card("🔍 consultar usuario", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:premium_status":
            context.user_data["admin_state"] = {"step": "premium_status_user"}
            await edit_query_message_text(query.message,
                card("👑 estado premium", [
                    "Envía el ID numérico de Telegram",
                    "para consultar si tiene Premium activo",
                    "y si su código ya fue validado",
                    "en el móvil vinculado.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data.startswith("admin:premium_reissue:"):
            if not is_owner(user.id):
                await query.answer("Solo el propietario puede reemitir códigos Premium.", show_alert=True)
                return
            try:
                target_id = int(query.data.rsplit(":", 1)[-1])
                if target_id <= 0:
                    raise ValueError("premium_not_active")
                activation_code = issue_app_premium_activation_code(target_id)
                if not activation_code:
                    raise ValueError("premium_not_active")
            except Exception:
                await query.answer("Ese usuario no tiene Premium activo o no se pudo generar el token.", show_alert=True)
                return
            schedule_data_backup(context.application, "código Premium reemitido")
            await query.answer("Código nuevo generado.")
            await edit_query_message_text(query.message,
                card("🔐 código premium", [
                    f"ID: {{mono:{target_id}}}",
                    "Código para entregar al usuario:",
                    f"{{mono:{activation_code}}}",
                    "Válido solo para su ID y el móvil",
                    "que lo verifique primero.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data.startswith("admin:plan:"):
            plan_key = query.data.split(":", 2)[2]
            if plan_key not in PLANS:
                return
            if plan_key == "free":
                context.user_data["admin_state"] = {"step": "awaiting_user_id", "plan": "free", "days": 0}
                lines = [
                    "Plan: 🆓 Plan Gratis",
                    "Duración: Permanente",
                    "",
                    "Envía el ID de",
                    "Telegram del usuario.",
                ]
                await edit_query_message_text(query.message,
                    card("🆓 asignar gratis", lines),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
                )
            else:
                plan = get_plan_info(plan_key)
                lines = [
                    f"Plan: {plan['badge']} {plan['display']}",
                    f"Cuota: {plan['daily_label']}/día",
                    "",
                    "Selecciona el tiempo",
                    "de duración:",
                ]
                await edit_query_message_text(query.message,
                    card(f"⏳ tiempo · {plan['display']}", lines),
                    reply_markup=admin_duration_keyboard(plan_key),
                )
            return

        if query.data.startswith("admin:premium_offer:"):
            days = int(query.data.split(":")[-1])
            prices = {5: "350 CUP", 15: "500 CUP", 20: "1,000 CUP", 30: "1,500 CUP"}
            if days not in prices:
                return
            context.user_data["admin_state"] = {"step": "awaiting_user_id", "plan": "premium", "days": days}
            lines = [
                "Plan: 👑 Premium",
                "Descargas: Sin límite",
                "AiTod4S3: chat de texto en la APK",
                f"Duración: {days} días",
                f"Precio: {prices[days]}",
                "",
                "Verifica la captura del pago",
                "(Transfermóvil o saldo móvil)",
                "y envía el ID de Telegram",
                "del usuario que compró.",
            ]
            await edit_query_message_text(query.message,
                card("🧾 activar compra", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data.startswith("admin:dur:"):
            parts = query.data.split(":")
            plan_key = parts[2]
            days = int(parts[3])
            context.user_data["admin_state"] = {"step": "awaiting_user_id", "plan": plan_key, "days": days}
            plan = get_plan_info(plan_key)
            lines = [
                f"Plan: {plan['badge']} {plan['display']}",
                f"Duración: {days} días",
                f"Cuota: {plan['daily_label']}/día",
                "",
                "Envía ahora el ID",
                "de Telegram del",
                "usuario.",
            ]
            await edit_query_message_text(query.message,
                card("🆔 ingresar usuario", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data.startswith("admin:dur_custom:"):
            plan_key = query.data.split(":", 2)[2]
            context.user_data["admin_state"] = {"step": "awaiting_custom_days", "plan": plan_key}
            lines = [
                f"Plan: {PLANS[plan_key]['display']}",
                "",
                "Escribe el número de",
                "días que deseas otorgar.",
                "",
                "Ejemplo: 45, 60, 365...",
            ]
            await edit_query_message_text(query.message,
                card("✏️ días personalizados", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if query.data.startswith("admin:payment:"):
            payment_key = query.data.split(":", 2)[2]
            payment_method = {"transfer": "Transfermóvil", "saldo": "Saldo móvil"}.get(payment_key)
            admin_state = context.user_data.get("admin_state", {})
            if not payment_method or admin_state.get("step") != "awaiting_payment_method":
                await query.answer(sc("Selección caducada; inicia la activación otra vez."), show_alert=True)
                return
            admin_state["payment_method"] = payment_method
            admin_state["step"] = "awaiting_plan_confirmation"
            plan_key = admin_state["plan"]
            days = int(admin_state.get("days", 0))
            target_id = int(admin_state["target_id"])
            custom_name = str(admin_state.get("custom_name") or "Usuario").strip()
            plan = get_plan_info(plan_key)
            offer_prices = {5: 350, 15: 500, 20: 1000, 30: 1500}
            price_cup = offer_prices.get(days) if plan_key == "premium" else None
            lines = [
                f"Nombre: {custom_name}",
                f"Usuario: {{mono:{target_id}}}",
                f"Plan: {plan['badge']} {plan['display']}",
                f"Duración: {f'{days} días' if days > 0 else 'Permanente'}",
                f"Cuota: {plan['daily_label']}/día",
                f"Pago: {payment_method}",
            ]
            if price_cup is not None:
                lines.append(f"Precio: {price_cup} CUP")
            lines += ["", "¿Confirmar activación y aviso al canal?"]
            await edit_query_message_text(query.message,
                card("✅ confirmar compra", lines),
                reply_markup=InlineKeyboardMarkup([
                    [btn("✅ confirmar", callback_data=f"admin:confirm_plan:{plan_key}:{days}:{target_id}")],
                    [btn("❌ cancelar", callback_data="admin:back")],
                ]),
            )
            return

        if query.data.startswith("admin:confirm_plan:"):
            parts = query.data.split(":")
            plan_key = parts[2]
            days = int(parts[3])
            target_id = int(parts[4])
            admin_state = context.user_data.get("admin_state", {})
            custom_name = str(admin_state.get("custom_name") or "").strip()[:80]
            if not custom_name:
                custom_name = f"Usuario {target_id}"
            payment_method = str(admin_state.get("payment_method") or "Saldo móvil").strip()
            context.user_data.pop("admin_state", None)

            entry = set_user_plan(target_id, plan_key, days if days > 0 else None, custom_name=custom_name)
            activation_code = None
            try:
                if plan_key == "premium":
                    activation_code = issue_app_premium_activation_code(target_id)
                else:
                    sync_api.revoke_premium_activation(target_id)
            except Exception:
                log.exception("No se pudo preparar el código Premium del usuario %s", target_id)
            offer_prices = {5: 350, 15: 500, 20: 1000, 30: 1500}
            price_cup = offer_prices.get(days) if plan_key == "premium" else None
            record_admin_audit(
                user.id,
                target_id,
                plan_key,
                days if days > 0 else None,
                price_cup=price_cup,
                payment_method=payment_method if price_cup is not None else None,
                custom_name=custom_name,
            )
            schedule_data_backup(context.application, "cambio de plan")
            plan = get_plan_info(plan_key)
            exp_date, _ = get_plan_expiry_info(target_id)

            lines_admin = [
                f"Nombre: {custom_name}",
                f"Usuario: {{mono:{target_id}}}",
                f"Plan: {plan['badge']} {plan['display']}",
                f"Cuota: {plan['daily_label']}/día",
                f"Duración: {f'{days} días' if days > 0 else 'Permanente'}",
                f"Pago: {payment_method}",
            ]
            if price_cup is not None:
                lines_admin.append(f"Precio: {price_cup} CUP")
            if exp_date:
                lines_admin.append(f"Vence: {exp_date}")
            if plan_key == "premium":
                lines_admin.append("")
                if activation_code:
                    lines_admin.extend([
                        "Código para entregar al usuario:",
                        f"{{mono:{activation_code}}}",
                        "El código queda ligado a su ID y al primer móvil que lo valide.",
                    ])
                else:
                    lines_admin.append("No se generó el código; consulta el estado Premium por ID y reinténtalo.")
            lines_admin.append("")
            lines_admin.append("💾 Guardado correctamente")

            await edit_query_message_text(query.message,
                card("✅ plan asignado", lines_admin),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )

            if plan_key == "premium":
                channel_lines = [
                    "✅ autorización confirmada",
                    f"👤 comprador: {custom_name}",
                    f"🆔 id: {target_id}",
                    f"👑 plan: {plan['display']}",
                    f"📅 duración: {f'{days} días' if days > 0 else 'Permanente'}",
                    "∞ descargas sin límit",
                    "📦 entrega directa por todus",
                    f"💳 pago: {payment_method}",
                    f"💰 precio: {price_cup} CUP",
                ]
                await publish_channel_notice(
                    context.bot,
                    "💰 plan premium activado",
                    channel_lines,
                )

            try:
                user_msg_lines = [
                    "¡Felicidades!",
                    "",
                    f"Usted adquirió el plan",
                    f"{plan['badge']} {plan['display']}",
                    f"por {days} días." if days > 0 else "de forma permanente.",
                    "",
                    f"📦 Cuota: {plan['daily_label']}/día",
                ]
                if exp_date:
                    user_msg_lines.append(f"📅 Vence el: {exp_date}")
                user_msg_lines += [
                    "",
                    "En la APK, abre Planes y ofertas",
                    "y pulsa «Ya soy Premium».",
                    "Pega el código de verificación",
                    "que te entregará el administrador.",
                    "",
                    "⚡ ¡Disfruta al máximo",
                    "tus descargas!",
                ]
                box_user = card("👑 plan activado", user_msg_lines)
                await context.bot.send_message(
                    chat_id=target_id,
                    text=f"{box_user}\n\n{BOT_FOOTER}",
                    reply_markup=home_keyboard(),
                )
            except Exception:
                log.exception("No se pudo notificar al usuario %s", target_id)
            return
        return

    if query.data.startswith("help:"):
        try:
            page = int(query.data.split(":", 1)[1])
            if page < 0 or page >= len(HELP_PAGES):
                raise ValueError
        except ValueError:
            return
        await edit_query_message_text(query.message, help_page_text(page), reply_markup=help_keyboard(page))
        return

    if query.data == "my_quota":
        box = card("📊 mi cuota", quota_lines(user.id))
        await edit_query_message_text(query.message,
            f"{box}\n\n{BOT_FOOTER}",
            reply_markup=home_keyboard(),
        )
        return

    if query.data == "downloads":
        await query.answer()
        context.user_data.pop("download_delivery_mode", None)
        context.user_data.pop("pending_platform_download", None)
        await edit_query_message_text(
            query.message, download_menu_text(),
            reply_markup=download_menu_keyboard(user.id),
        )
        return

    if query.data in {"download:mode:s3", "download:mode:todus"}:
        # Compatibilidad con botones antiguos: no volver a abrir la opción S3.
        delivery_mode = "todus"
        context.user_data["download_delivery_mode"] = delivery_mode
        context.user_data.pop("pending_platform_download", None)
        await edit_query_message_text(
            query.message,
            download_source_menu_text(delivery_mode),
            reply_markup=download_source_keyboard(),
        )
        return

    if query.data.startswith("platform:format:"):
        choice = query.data.removeprefix("platform:format:")
        pending = context.user_data.get("pending_platform_download")
        if choice == "cancel":
            context.user_data.pop("pending_platform_download", None)
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("❌ descarga cancelada", ["No se encolaron los enlaces."]),
                reply_markup=home_keyboard(),
            )
            return
        if not isinstance(pending, dict) or not pending.get("urls"):
            await query.answer(sc("La selección venció. Pega de nuevo el enlace."), show_alert=True)
            return
        audio_only = choice.startswith("audio:")
        selected_quality = DEFAULT_VIDEO_QUALITY
        selected_audio_quality = DEFAULT_AUDIO_QUALITY
        if audio_only:
            selected_audio_quality = choice.split(":", 1)[1]
            if selected_audio_quality not in SUPPORTED_AUDIO_QUALITIES:
                await query.answer(sc("Calidad de audio no válida."), show_alert=True)
                return
        else:
            if not choice.startswith("video:"):
                await query.answer(sc("Formato no válido."), show_alert=True)
                return
            selected_quality = choice.split(":", 1)[1]
            if selected_quality not in SUPPORTED_VIDEO_QUALITIES:
                await query.answer(sc("Calidad no válida."), show_alert=True)
                return
        urls = [url for url in pending.get("urls", []) if isinstance(url, str)]
        if not urls:
            context.user_data.pop("pending_platform_download", None)
            await query.answer(sc("No hay enlaces pendientes."), show_alert=True)
            return
        context.user_data.pop("pending_platform_download", None)
        await query.answer()
        for source_url in urls:
            await enqueue_transfer(
                update,
                context,
                source_kind="url",
                source_url=source_url,
                delivery_mode=pending.get("delivery_mode"),
                video_quality=selected_quality,
                audio_only=audio_only,
                audio_quality=selected_audio_quality,
            )
        context.user_data.pop("download_delivery_mode", None)
        await edit_query_message_text(
            query.message,
            card("✅ formato elegido", [
                "Se procesó la selección.",
                "Revisa los mensajes de cola de cada enlace.",
            ]),
            reply_markup=home_keyboard(),
        )
        return

    if query.data in {"download:telegram", "download:url"}:
        await query.answer()
        source = query.data.split(":", 1)[1]
        delivery_mode = "todus"
        context.user_data["download_delivery_mode"] = delivery_mode
        await edit_query_message_text(
            query.message,
            download_prompt_text(source, delivery_mode),
            reply_markup=download_prompt_keyboard(user.id, delivery_mode),
        )
        return

    if query.data == "open_queue":
        manager: FairTaskQueue = context.application.bot_data["task_queue"]
        jobs = manager.for_user(user.id, {"queued", "downloading", "uploading", "cancelling", "paused"})[:5]
        rows = [[btn(task_state_label(j.state) + " - " + (j.filename or "Tarea")[:18],
                      callback_data=f"j:{j.task_id}:open")] for j in jobs]
        rows.append([btn("🏠 inicio", callback_data="home")])
        lines = [task_summary(j) for j in jobs] if jobs else ["No hay tareas activas."]
        await edit_query_message_text(query.message,
            card("📋 cola", lines), reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if query.data == "open_history":
        persistent = get_task_history(user.id, 10)
        manager: FairTaskQueue = context.application.bot_data["task_queue"]
        memory_jobs = [
            job for job in manager.for_user(user.id)
            if job.state in {"done", "error", "cancelled"}
        ]
        if not persistent and not memory_jobs:
            await edit_query_message_text(query.message,
                card("📜 historial", ["No tienes historial", "todavía."]),
                reply_markup=home_keyboard(),
            )
            return
        lines = []
        for number, entry in enumerate(persistent, 1):
            try:
                dt = datetime.fromisoformat(entry["completed_at"]).strftime("%d/%m %H:%M")
            except Exception:
                dt = "—"
            name = (entry.get("filename") or "Archivo")[:20]
            lines.append(f"{number}. ✅ {name}")
            lines.append(f"   {dt} · {_size_label(entry.get('size', 0), 1)}")
        if memory_jobs:
            if lines:
                lines.append("")
            lines.append("Tareas registradas en esta sesión:")
            lines.extend(task_summary(job) for job in memory_jobs[:5])
        rows = []
        for number, entry in enumerate(persistent[:5], 1):
            name = (entry.get("filename") or "Archivo")[:18]
            urls = entry.get("urls", [])
            if urls:
                rows.append([btn(f"📎 {number}. {name}", callback_data=f"history:view:{number - 1}")])
        rows.extend(
            [btn(task_state_label(job.state) + " - " + (job.filename or "Tarea")[:18],
                 callback_data=f"j:{job.task_id}:open")]
            for job in memory_jobs[:5]
        )
        rows.append([btn("🗑️ borrar historial", callback_data="history:delete_menu")])
        rows.append([btn("🏠 inicio", callback_data="home")])
        box = card("📜 historial", lines)
        await edit_query_message_text(query.message,
            f"{box}\n\n{BOT_FOOTER}",
            reply_markup=InlineKeyboardMarkup(rows),
            disable_web_page_preview=True,
        )
        return

    if query.data.startswith("history:view:"):
        try:
            index = int(query.data.rsplit(":", 1)[1])
            entry = get_task_history(user.id, 50)[index]
        except (ValueError, IndexError, TypeError):
            await query.answer(sc("Ese historial ya no existe"), show_alert=True)
            return
        await edit_query_message_text(query.message,
            transfer_complete_text(
                filename=entry.get("filename", "Archivo"),
                size=entry.get("size", 0),
                parts=entry.get("parts", 1),
                duration=entry.get("duration"),
                expires_at=entry.get("expires_at"),
            ),
            reply_markup=history_detail_keyboard(entry, index),
            disable_web_page_preview=True,
        )
        return

    if query.data.startswith("history:cloud_delete:"):
        try:
            index = int(query.data.rsplit(":", 1)[1])
            entry = get_task_history(user.id, 50)[index]
        except (ValueError, IndexError, TypeError):
            await query.answer(sc("Ese historial ya no existe"), show_alert=True)
            return
        urls = entry.get("urls", []) if isinstance(entry.get("urls", []), list) else []
        task_id = entry.get("task_id")
        delivery = sync_api.delivery_for_user(user.id, task_id) if task_id else None
        parts = delivery.get("parts", []) if isinstance(delivery, dict) else []
        if not await delete_user_owned_cloud_urls(urls + parts, user.id):
            await query.answer(sc("No se pudo confirmar el borrado remoto; el historial sigue intacto."), show_alert=True)
            return
        if delivery and not sync_api.remove_delivery_for_user(user.id, task_id, delivery):
            await query.answer(sc("La entrega cambió; el historial sigue intacto."), show_alert=True)
            return
        delete_task_history_entry(user.id, index)
        schedule_data_backup(context.application, "borrado de archivo")
        await edit_query_message_text(query.message,
            card("✅ archivo borrado", [
                "El archivo y su registro",
                "fueron eliminados.",
            ]),
            reply_markup=home_keyboard(),
        )
        return

    if query.data == "history:delete_menu":
        entries = get_task_history(user.id, 10)
        if not entries:
            await edit_query_message_text(query.message,
                card("🗑️ borrar historial", ["No hay registros", "para eliminar."]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ historial", callback_data="open_history")]]),
            )
            return
        lines = ["Selecciona qué registro", "quieres eliminar:", ""]
        rows = []
        for number, entry in enumerate(entries, 1):
            name = (entry.get("filename") or "Archivo")[:24]
            lines.append(f"{number}. {name}")
            rows.append([btn(f"🗑️ eliminar {number}", callback_data=f"history:delete:{number - 1}")])
        rows.append([btn("🧹 borrar todo el historial", callback_data="history:clear:confirm")])
        rows.append([btn("⬅️ historial", callback_data="open_history")])
        await edit_query_message_text(query.message,
            card("🗑️ borrar historial", lines),
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if query.data.startswith("history:delete:"):
        try:
            index = int(query.data.rsplit(":", 1)[1])
        except ValueError:
            await query.answer(sc("Registro inválido"), show_alert=True)
            return
        entries = get_task_history(user.id, 50)
        if index < 0 or index >= len(entries):
            await query.answer(sc("Ese registro ya no existe"), show_alert=True)
            return
        entry = entries[index]
        task_id = entry.get("task_id")
        delivery = sync_api.delivery_for_user(user.id, task_id) if task_id else None
        urls = entry.get("urls", []) if isinstance(entry.get("urls"), list) else []
        parts = delivery.get("parts", []) if isinstance(delivery, dict) else []
        if not await delete_user_owned_cloud_urls(urls + parts, user.id):
            await query.answer(
                sc("No se pudo borrar el archivo de la nube; el historial sigue intacto."),
                show_alert=True,
            )
            return
        if delivery and not sync_api.remove_delivery_for_user(user.id, task_id, delivery):
            await query.answer(sc("La entrega cambió; se conservó el historial."), show_alert=True)
            return
        if not delete_task_history_entry(user.id, index):
            await query.answer(sc("El historial cambió; inténtalo otra vez."), show_alert=True)
            return
        schedule_data_backup(context.application, "borrado de historial")
        await query.answer(sc("Historial eliminado"))
        entries = get_task_history(user.id, 10)
        if not entries:
            await edit_query_message_text(query.message,
                card("📜 historial", ["El registro fue eliminado.", "No quedan descargas guardadas."]),
                reply_markup=home_keyboard(),
            )
            return
        rows = []
        lines = ["Selecciona qué registro", "quieres eliminar:", ""]
        for number, entry in enumerate(entries, 1):
            name = (entry.get("filename") or "Archivo")[:24]
            lines.append(f"{number}. {name}")
            rows.append([btn(f"🗑️ eliminar {number}", callback_data=f"history:delete:{number - 1}")])
        rows.append([btn("🧹 borrar todo el historial", callback_data="history:clear:confirm")])
        rows.append([btn("⬅️ historial", callback_data="open_history")])
        await edit_query_message_text(query.message, card("🗑️ borrar historial", lines), reply_markup=InlineKeyboardMarkup(rows))
        return

    if query.data == "history:clear:confirm":
        await edit_query_message_text(query.message,
            card("⚠️ confirmar", [
                "¿Borrar todo el historial?",
                "",
                "Se borrarán los registros",
                "y también sus archivos",
                "guardados en ToDus.",
            ]),
            reply_markup=InlineKeyboardMarkup([
                [btn("✅ borrar todo", callback_data="history:clear:yes")],
                [btn("❌ cancelar", callback_data="history:delete_menu")],
            ]),
        )
        return

    if query.data == "history:clear:yes":
        total, deleted, cleared = await clear_personal_cloud_history(user.id, context.application)
        if not cleared:
            await edit_query_message_text(query.message,
                card("⚠️ no se pudo borrar", [
                    "Algunos archivos siguen en la nube.",
                    "El historial no se eliminó para no perder sus enlaces.",
                    "Inténtalo de nuevo en unos segundos.",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("🧹 reintentar", callback_data="history:clear:confirm")],
                    [btn("🏠 inicio", callback_data="home")],
                ]),
            )
            return
        schedule_data_backup(context.application, "borrado total del historial")
        await edit_query_message_text(query.message,
            card("✅ historial borrado", ["El historial ha sido borrado con éxito."]),
            reply_markup=home_keyboard(),
        )
        return

    if query.data == "history:back":
        await edit_query_message_text(query.message,
            card("📜 historial", ["Vuelve a abrir /historial", "para ver tus registros."]),
            reply_markup=home_keyboard(),
        )
        return

    if query.data.startswith("j:"):
        try:
            _, task_id, action = query.data.split(":", 2)
        except ValueError:
            return
        manager: FairTaskQueue = context.application.bot_data["task_queue"]
        job = manager.jobs.get(task_id)
        if not job or job.user_id != user.id:
            await query.answer(sc("Tarea no disponible"), show_alert=True)
            return
        if action == "open":
            await show_task(job, target=query.message)
        elif action == "generate_txt":
            if job.state != "done" or not job.part_urls:
                return
            if job.txt_generating:
                return
            job.txt_generating = True
            txt_path = None
            try:
                txt_name = link_txt_filename(job.filename)
                urls = [url for _, url in sorted(job.part_urls.items())]
                content = "\n".join(urls) + "\n"
                with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as handle:
                    txt_path = Path(handle.name)
                    handle.write(content)
                with txt_path.open("rb") as document:
                    await context.bot.send_document(
                        chat_id=job.chat_id,
                        document=document,
                        filename=txt_name,
                        caption=sc("Aquí tienes el TXT con el enlace del archivo."),
                    )
            except Exception:
                log.exception("No se pudo generar TXT task=%s", job.task_id)
                await query.message.reply_text(sc("No se pudo generar el TXT. Inténtalo otra vez."))
            finally:
                job.txt_generating = False
                if txt_path:
                    txt_path.unlink(missing_ok=True)
        elif action == "cancel":
            cancelled = await manager.cancel(task_id, user.id)
            if cancelled:
                await _edit_task_status(job, task_detail_text(job))
            else:
                await query.answer(sc("Ya no se puede cancelar"), show_alert=True)
        elif action == "retry":
            if job.state not in {"error", "cancelled"}:
                await query.answer(sc("No necesita reintento"), show_alert=True)
            else:
                job.retry_count = 0
                await manager.requeue(job)
                await _edit_task_status(job, card("🔄 reanudando", ["Reanudando partes..."]))
        elif action == "links":
            await send_task_links(job, context.bot)
        elif action in {"copy", "copy_all"}:
            # Teclados antiguos: la acción de copia se migró a copy_text nativo.
            return
        elif action == "cloud_delete":
            if job.state != "done":
                await query.answer(sc("Solo archivos subidos"), show_alert=True)
                return
            urls = list(job.part_urls.items())
            url_values = [url for _, url in urls]
            delivery = sync_api.delivery_for_user(user.id, job.task_id)
            delivery_parts = delivery.get("parts", []) if isinstance(delivery, dict) else []
            history_rows = all_task_history().get(str(user.id), [])
            history_parts = [
                part for entry in history_rows if isinstance(entry, dict)
                and entry.get("task_id") == job.task_id
                for part in (entry.get("urls", []) if isinstance(entry.get("urls"), list) else [])
                if isinstance(part, str) and part
            ]
            all_urls = list(dict.fromkeys(
                url_values + (delivery_parts if isinstance(delivery_parts, list) else []) + history_parts
            ))
            if not all(_user_owned_cloud_url(url, user.id) for url in all_urls):
                await query.answer(sc("La URL no pertenece a tu espacio de nube; no se borró nada."), show_alert=True)
                return
            results = await asyncio.gather(*(
                asyncio.to_thread(delete_from_todus_s3, url)
                for url in all_urls
            ), return_exceptions=True)
            if any(isinstance(result, Exception) for result in results):
                await query.answer(sc("No se pudieron borrar todas las partes; inténtalo otra vez."), show_alert=True)
                return
            if delivery and not sync_api.remove_delivery_for_user(user.id, job.task_id, delivery):
                await query.answer(sc("La entrega cambió durante el borrado; conserva sus referencias e inténtalo otra vez."), show_alert=True)
                return
            job.part_urls.clear()
            job.set_state("cancelled")
            job.error = "Borrado por el usuario"
            delete_task_history_by_task_id(user.id, job.task_id)
            schedule_data_backup(context.application, "borrado de archivo")
            await edit_query_message_text(query.message,
                card("🗑️ archivo eliminado", [
                    "El archivo fue eliminado",
                    "correctamente de la nube.",
                    "",
                    "También se eliminaron todas sus partes.",
                ]),
                reply_markup=home_keyboard(),
            )
        elif action == "delete":
            deleted = await manager.delete(task_id, user.id)
            if not deleted:
                await query.answer(sc("Primero cancela o espera"), show_alert=True)
            else:
                if deleted.temp_path:
                    Path(deleted.temp_path).unlink(missing_ok=True)
                for path in deleted.part_paths:
                    Path(path).unlink(missing_ok=True)
                if deleted.part_paths and Path(deleted.part_paths[0]).parent.name == f"jk-task-{deleted.task_id}":
                    shutil.rmtree(Path(deleted.part_paths[0]).parent, ignore_errors=True)
                await query.message.delete()
        return

    if query.data == "support":
        owner_id = parse_owner_id()
        if not owner_id:
            await edit_query_message_text(query.message,
                card("💬 soporte", ["No disponible actualmente."]),
                reply_markup=main_keyboard(user.id),
            )
            return
        context.user_data["awaiting_support"] = True
        await edit_query_message_text(query.message,
            card("💬 soporte", [
                "Escribe tu mensaje y",
                "se lo enviaré directo",
                "al administrador.",
            ]),
            reply_markup=contact_keyboard(),
        )
    elif query.data == "home":
        _clear_telegram_ai_state(context)
        context.user_data.pop("admin_state", None)
        context.user_data.pop("awaiting_support", None)
        context.user_data.pop("download_delivery_mode", None)
        await edit_welcome_message(
            query.message,
            user.id,
            getattr(user, "full_name", "") or getattr(user, "first_name", ""),
            getattr(user, "username", None),
            main_keyboard(user.id),
        )


async def owner_reply_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        return
    message = update.effective_message
    user = update.effective_user
    if not message or not user or not is_owner(user.id) or update.effective_chat.type != "private":
        if message:
            await message.reply_text(sc("Comando no disponible."))
        return
    if len(context.args) < 2:
        await message.reply_text(sc("Uso: /reply ID respuesta"))
        return
    try:
        target = int(context.args[0])
        if target <= 0:
            raise ValueError
    except ValueError:
        await message.reply_text(sc("El ID debe ser numérico."))
        return
    response = " ".join(context.args[1:])[:3500]
    try:
        await context.bot.send_message(
            chat_id=target,
            text=card("📩 respuesta de soporte", [response]),
        )
        await message.reply_text(sc("✅ Mensaje enviado."))
    except Exception:
        log.exception("No se pudo responder a %s", target)
        await message.reply_text(sc("❌ No se pudo enviar el mensaje."))


# ═══════════════════════════════════════════════════════════════
#  MANEJADORES DE TEXTO Y MULTIMEDIA
# ═══════════════════════════════════════════════════════════════
def _admin_waiting_for_telegram_id(user_id: int, admin_state: dict | None) -> bool:
    return bool(
        is_admin(user_id)
        and isinstance(admin_state, dict)
        and admin_state.get("step") in {"premium_status_user", "awaiting_user_id", "premium_remove_user"}
    )


def _is_broadcast_admin_state(admin_state: dict | None) -> bool:
    return bool(
        isinstance(admin_state, dict)
        and str(admin_state.get("step", "")).startswith("broadcast_")
    )


def telegram_ai_return_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[btn("🏠 Volver al bot", callback_data="ai:back")]])


def _clear_telegram_ai_state(context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("telegram_ai_mode", None)
    context.user_data.pop("telegram_ai_messages", None)


def _clean_telegram_ai_response(text: str) -> str:
    """Quita marcadores Markdown comunes para que Telegram muestre texto limpio."""
    value = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    protected_code = []

    def keep_code(code: str, language: str = "", *, inline: bool = False) -> str:
        code = str(code or "").strip("\n")
        if not code:
            return ""
        if inline:
            formatted = f"┌─ {code} ─┐"
        else:
            label = (language or "Código").capitalize()[:18]
            header = f"┌─ {label} "
            top = header + "─" * max(2, 34 - len(header) - 1) + "┐"
            bottom = "└" + "─" * (len(top) - 2) + "┘"
            formatted = f"{top}\n{code.rstrip()}\n{bottom}"
        protected_code.append(formatted)
        return f"\x00AI_CODE_{len(protected_code) - 1}\x00"

    value = re.sub(
        r"```(?:([A-Za-z0-9_+-]+))?[ \t]*(?:\n(.*?)(?:```|$)|$)",
        lambda match: keep_code(match.group(2) or "", match.group(1) or ""),
        value,
        flags=re.DOTALL,
    )
    value = re.sub(r"`([^`\n]+)`", lambda match: keep_code(match.group(1), inline=True), value)
    value = re.sub(r"(?m)^[ \t]{0,3}#{1,6}[ \t]*", "", value)
    value = re.sub(r"(?m)^[ \t]*[*+-][ \t]+", "• ", value)
    value = re.sub(r"(?m)^[ \t]*>[ \t]?", "", value)
    value = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", r"\1 — \2", value)
    value = re.sub(r"\*\*(.+?)\*\*", r"\1", value, flags=re.DOTALL)
    value = re.sub(r"__(.+?)__", r"\1", value, flags=re.DOTALL)
    value = re.sub(r"(?<!\w)\*([^\n*]+)\*(?!\w)", r"\1", value)
    value = re.sub(r"(?<!\w)_([^\n_]+)_(?!\w)", r"\1", value)
    value = re.sub(r"~~(.+?)~~", r"\1", value, flags=re.DOTALL)
    value = re.sub(r"(?m)^[ \t]*(?:-{3,}|\*{3,}|_{3,})[ \t]*$", "", value)
    value = value.replace("**", "").replace("__", "").replace("~~", "").replace("`", "")
    value = re.sub(r"(?<!\S)\*(?=\S)|(?<=\S)\*(?!\S)", "", value)
    value = re.sub(r"(?<!\w)_(?=\S)|(?<=\S)_(?!\w)", "", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    value = re.sub(
        r"\x00AI_CODE_(\d+)\x00",
        lambda match: protected_code[int(match.group(1))],
        value,
    )
    return value.strip()


async def _handle_telegram_ai_text(message, context, user, text: str) -> None:
    keyboard = telegram_ai_return_keyboard()
    prompt = text.strip()[:4000]
    if not prompt:
        await message.reply_text("Escribe una consulta para la IA.", reply_markup=keyboard)
        return

    history = context.user_data.get("telegram_ai_messages", [])
    if not isinstance(history, list):
        history = []
    history = [
        {"role": item["role"], "content": item["content"]}
        for item in history
        if isinstance(item, dict)
        and item.get("role") in {"user", "assistant"}
        and isinstance(item.get("content"), str)
        and item["content"].strip()
    ][-10:]
    messages = history + [{"role": "user", "content": prompt}]
    while len(messages) > 12 or sum(len(item["content"]) for item in messages) > 16000:
        if len(messages) <= 1:
            break
        messages.pop(0)

    progress = await message.reply_text(
        "⏳ Consultando la IA…", reply_markup=keyboard, parse_mode=None,
    )
    loop = asyncio.get_running_loop()
    delta_queue = asyncio.Queue()
    last_display = "⏳ Consultando la IA…"

    def on_delta(fragment: str) -> None:
        if not fragment:
            return
        try:
            loop.call_soon_threadsafe(delta_queue.put_nowait, str(fragment))
        except RuntimeError:
            pass

    try:
        request_task = asyncio.create_task(asyncio.to_thread(
            web_store.dispatch_telegram_ai_chat, user.id, messages, on_delta=on_delta,
        ))
        partial_parts = []
        next_update = loop.time() + 0.8
        while not request_task.done() or not delta_queue.empty():
            try:
                partial_parts.append(await asyncio.wait_for(delta_queue.get(), timeout=0.3))
            except asyncio.TimeoutError:
                pass
            now = loop.time()
            if partial_parts and now >= next_update:
                partial = _clean_telegram_ai_response("".join(partial_parts))
                if len(partial) > 3600:
                    partial = partial[:3580].rstrip() + "…"
                if partial and partial != last_display:
                    try:
                        await progress.edit_text(
                            partial, reply_markup=keyboard, parse_mode=None,
                        )
                    except Exception as exc:
                        log.info("No se pudo mostrar una delta IA para usuario %s (%s)", user.id, type(exc).__name__)
                    else:
                        last_display = partial
                next_update = now + 0.9
        payload, status = await request_task
    except Exception as exc:
        log.warning("No respondió la IA para usuario %s (%s)", user.id, type(exc).__name__)
        payload, status = {"ok": False, "error": "ai_unavailable"}, 503

    if status == 200 and isinstance(payload, dict) and payload.get("ok") is True:
        answer = _clean_telegram_ai_response(str(payload.get("reply") or "").strip())
        if not answer:
            answer = "No recibí una respuesta. Inténtalo de nuevo."
        saved_history = messages + [{"role": "assistant", "content": answer[:4000]}]
        context.user_data["telegram_ai_messages"] = saved_history[-12:]
        display = answer if len(answer) <= 3900 else answer[:3880].rstrip() + "…\n\n[Respuesta resumida por límite de Telegram]"
    else:
        error = str(payload.get("error", "")) if isinstance(payload, dict) else ""
        display = {
            "ai_daily_limit": "Alcanzaste el límite diario de consultas. Vuelve a intentarlo más tarde.",
            "ai_request_pending": "Tu consulta anterior aún se procesa. Espera un momento e inténtalo de nuevo.",
            "ai_busy": "La IA está ocupada ahora mismo. Inténtalo de nuevo en un momento.",
            "ai_not_configured": "El asistente no está configurado. Contacta al administrador.",
            "ai_unavailable": "La IA no está disponible ahora. Inténtalo más tarde.",
            "ai_service_daily_limit": "Se alcanzó el límite diario del servicio de IA. Inténtalo más tarde.",
        }.get(error, "No pude completar la consulta. Inténtalo de nuevo más tarde.")
    if display != last_display:
        try:
            await progress.edit_text(
                display, reply_markup=keyboard, parse_mode=None,
            )
        except Exception as exc:
            log.info("No se pudo editar el estado de IA para usuario %s (%s)", user.id, type(exc).__name__)
            await message.reply_text(display, reply_markup=keyboard, parse_mode=None)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        return
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not message or not user or not chat:
        return
    if not await ensure_membership(update, context):
        return
    if chat.type != "private":
        await message.reply_text(sc("Usa el chat privado del bot."))
        return

    text = (message.text or "").strip()

    if context.user_data.get("telegram_ai_mode"):
        await _handle_telegram_ai_text(message, context, user, text)
        return

    if "support_reply_to" in context.user_data:
        if not is_admin(user.id):
            context.user_data.pop("support_reply_to", None)
            await message.reply_text(sc("La sesión de respuesta ya no está autorizada."))
            return
        try:
            target_id = int(context.user_data.get("support_reply_to", 0))
        except (TypeError, ValueError):
            target_id = 0
        if target_id <= 0:
            context.user_data.pop("support_reply_to", None)
            await message.reply_text(sc("El destinatario ya no es válido. Vuelve a abrir el aviso de soporte."))
            return
        if not text:
            await message.reply_text(sc("Escribe el texto de la respuesta o cancélala con el botón."))
            return
        try:
            await context.bot.send_message(
                chat_id=target_id,
                text=card("📩 respuesta de soporte", [text[:3000]]),
                parse_mode=None,
            )
        except Exception:
            log.exception("No se pudo responder ticket de usuario %s", target_id)
            await message.reply_text(sc("No se pudo enviar. El destinatario quedó guardado para que puedas reintentar."))
        else:
            context.user_data.pop("support_reply_to", None)
            await message.reply_text(sc("✅ Respuesta enviada al usuario."))
        return

    admin_state = context.user_data.get("admin_state")
    admin_id_entry = _admin_waiting_for_telegram_id(user.id, admin_state)
    # El estado administrativo tiene prioridad: un ID de Telegram de 10
    # dígitos que empiece por 53 no debe guardarse como teléfono ToDus.
    normalized_phone = _normalize_todus_number(text)
    phone_input_kind = _classify_todus_number_input(text)
    waiting_for_todus = bool(context.user_data.get("awaiting_todus_number"))
    is_todus_phone = phone_input_kind == "valid"
    if waiting_for_todus and (admin_id_entry or phone_input_kind == "other"):
        # Una bandera antigua no debe secuestrar enlaces, textos de difusión ni otros flujos.
        context.user_data.pop("awaiting_todus_number", None)
        waiting_for_todus = False
    if not admin_id_entry and (waiting_for_todus or is_todus_phone):
        if not re.fullmatch(r"53\d{8}", normalized_phone):
            await message.reply_text(card("❌ número inválido", [
                "Envía un número cubano válido.",
                "Ejemplo: +53XXXXXXXX",
            ]), reply_markup=todus_registration_keyboard())
            return
        try:
            saved = set_user_todus_number(user.id, normalized_phone)
        except Exception:
            log.exception("Fallo inesperado registrando número ToDus de %s", user.id)
            saved = False
        if not saved:
            await message.reply_text(card("⚠️ no se pudo guardar", [
                "No pude guardar el número ahora.",
                "Inténtalo otra vez en unos minutos.",
            ]), reply_markup=todus_registration_keyboard())
            return
        context.user_data.pop("awaiting_todus_number", None)
        try:
            schedule_data_backup(context.application, "registro de número ToDus")
        except Exception:
            log.exception("No se pudo programar respaldo del número ToDus de %s", user.id)
        await message.reply_text(card("✅ número todus guardado", [
            f"Número: {{mono:{normalized_phone}}}",
            "",
            "Ahora envía el archivo o enlace",
            "y se entregará en tu chat de ToDus.",
        ]), reply_markup=home_keyboard())
        return

    if admin_state and is_admin(user.id):
        step = admin_state.get("step")

        step_name = str(step or "")
        if step_name.startswith("reseller_"):
            context.user_data.pop("admin_state", None)
            await message.reply_text("El programa de revendedores está desactivado.")
            return
        if (step_name.startswith("store_") or "plan" in admin_state
                or step_name == "premium_remove_user") and not is_sales_owner(user.id):
            context.user_data.pop("admin_state", None)
            await message.reply_text("Solo el propietario puede gestionar ventas y planes.")
            return
        if step == "reseller_default_rate":
            try:
                rate = int(text.strip())
                store_reseller_set_default_commission_percent(rate)
            except (ValueError, TypeError):
                await message.reply_text("Envía un porcentaje entero entre 1 y 50.")
                return
            context.user_data.pop("admin_state", None)
            await message.reply_text(card("✅ comisión actualizada", [
                f"La comisión global quedó en {rate}%.",
                "Se usa para las nuevas atribuciones y pedidos de los revendedores activos.",
            ]), reply_markup=InlineKeyboardMarkup([[btn("🤝 administrar revendedores", callback_data="admin:store:resellers")]]))
            return

        if step == "store_plan_title":
            title = text.strip()
            if not title or len(title) > 80 or any(ord(char) < 32 for char in title):
                await message.reply_text(sc("El nombre debe tener entre 1 y 80 caracteres."))
                return
            admin_state.update({"title": title, "step": "store_plan_days"})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(sc("Escribe la duración del plan en días (1–3650)."))
            return

        if step == "store_plan_days":
            try:
                days = int(text.strip())
                if not 1 <= days <= 3650:
                    raise ValueError
            except ValueError:
                await message.reply_text(sc("Envía un número entero de días entre 1 y 3650."))
                return
            admin_state.update({"days": days, "step": "store_plan_price_cup"})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(sc("Escribe el precio del plan en CUP (1–10000000)."))
            return

        if step == "store_plan_price_cup":
            try:
                price_cup = int(text.strip())
                if not 1 <= price_cup <= 10_000_000:
                    raise ValueError
            except ValueError:
                await message.reply_text(sc("Envía un importe entero entre 1 y 10000000 CUP."))
                return
            admin_state.update({"price_cup": price_cup, "step": "store_plan_referral_price"})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(sc("Escribe el precio en saldo de referidos; envía 0 para desactivarlo."))
            return

        if step == "store_plan_referral_price":
            try:
                referral_price = int(text.strip())
                if not 0 <= referral_price <= 10_000_000:
                    raise ValueError
                offer_id = store_create_manual_premium_offer(
                    admin_state.get("title", ""), admin_state.get("days", 0),
                    admin_state.get("price_cup", 0), referral_price,
                )
            except ValueError:
                await message.reply_text(sc("Envía un importe entero entre 0 y 10000000 de saldo."))
                return
            except OSError:
                log.exception("No se pudo guardar un plan manual de la Tienda")
                await message.reply_text(sc("No se pudo guardar el plan. Inténtalo de nuevo."))
                return
            context.user_data.pop("admin_state", None)
            schedule_data_backup(context.application, "plan Premium manual publicado en Tienda")
            await message.reply_text(
                card("✅ plan añadido a la Tienda", [
                    f"Nombre: {html.escape(str(admin_state['title']), quote=False)}",
                    f"Duración: {int(admin_state['days'])} días",
                    f"Precio: {int(admin_state['price_cup'])} CUP",
                    f"Canje con referidos: {referral_price}$" if referral_price else "Canje con referidos desactivado.",
                    "Visible en la Tienda y Planes del bot; no aparece en la Tienda de la APK.",
                    "El plan se activa al aprobar el pago.",
                ]), reply_markup=InlineKeyboardMarkup([
                    [btn("🗂️ administrar planes", callback_data="admin:store:plans")],
                    [btn("🛍️ volver a Tienda", callback_data="admin:store")],
                ]),
            )
            return

        if step == "store_name":
            title = text.strip()
            if not 1 <= len(title) <= 80 or any(ord(char) < 32 for char in title):
                await message.reply_text(sc("El nombre debe tener entre 1 y 80 caracteres."))
                return
            admin_state.update({"step": "store_description", "title": title})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(
                sc("Escribe una descripción opcional (máximo 2000 caracteres)."),
                reply_markup=InlineKeyboardMarkup([[btn("Omitir descripción", callback_data="admin:store:skip_description")]]),
            )
            return

        if step == "store_description":
            description = text.strip()
            if len(description) > 2000 or any(ord(char) < 32 and char not in "\n\t" for char in description):
                await message.reply_text(sc("La descripción puede tener hasta 2000 caracteres."))
                return
            admin_state.update({"step": "store_category", "description": description})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(sc("Selecciona la categoría del producto."),
                                     reply_markup=store_category_keyboard("admin:store:new_category"))
            return

        if step == "store_cash_price":
            try:
                price = int(text.strip())
                if not 0 <= price <= 10_000_000:
                    raise ValueError
            except ValueError:
                await message.reply_text(sc("Envía un importe entero entre 0 y 10000000 CUP."))
                return
            admin_state.update({"step": "store_referral_price", "price_cup": price})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(sc("Ahora escribe el precio entero en saldo de referidos (0 desactiva el canje)."))
            return

        if step == "store_referral_price":
            try:
                referral_price = int(text.strip())
                if not 0 <= referral_price <= 10_000_000:
                    raise ValueError
            except ValueError:
                await message.reply_text(sc("Envía un importe entero entre 0 y 10000000 de saldo."))
                return
            admin_state.update({"referral_price": referral_price, "step": "store_photo_choice"})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(card("🖼️ foto del producto", [
                "¿Quieres añadir una foto promocional opcional?",
                "La foto no sustituye ni se usa como archivo de entrega.",
            ]), reply_markup=store_new_photo_keyboard())
            return

        edit_steps = {
            "store_edit_title": "title", "store_edit_description": "description",
            "store_edit_price_cup": "price_cup", "store_edit_referral_price": "referral_price",
        }
        if step in edit_steps:
            field = edit_steps[step]
            product_id = str(admin_state.get("product_id", ""))
            try:
                if field in {"price_cup", "referral_price"}:
                    value = int(text)
                    if not 0 <= value <= 10_000_000:
                        raise ValueError
                else:
                    value = text.strip()
                    if field == "description" and value == "-":
                        value = ""
                    limit = 80 if field == "title" else 2000
                    if (field == "title" and not value) or len(value) > limit:
                        raise ValueError
                item = store_update_product(product_id, **{field: value})
            except (TypeError, ValueError):
                await message.reply_text(sc("Valor no válido. Vuelve a intentarlo o cancela la edición."))
                return
            if not item:
                await message.reply_text(sc("No se pudo guardar; el producto no está disponible."))
                return
            context.user_data.pop("admin_state", None)
            schedule_data_backup(context.application, "campo de producto de tienda actualizado")
            await message.reply_text(store_admin_product_text(item), reply_markup=store_admin_product_keyboard(item))
            return

        if step == "store_premium_referral_price":
            try:
                amount = int(text.strip())
                days = int(admin_state.get("days", 0))
                store_set_premium_referral_price(days, amount)
            except (TypeError, ValueError):
                await message.reply_text(sc("Envía un importe entero entre 0 y 10000000. Usa 0 para desactivar el canje."))
                return
            except OSError:
                log.exception("No se pudo guardar el precio Premium de referidos")
                await message.reply_text(sc("No se pudo guardar el precio. Inténtalo de nuevo."))
                return
                return
            context.user_data.pop("admin_state", None)
            schedule_data_backup(context.application, "precio Premium en referidos actualizado")
            await message.reply_text(
                card("✅ precio guardado", [
                    f"Premium · {days} días",
                    f"Canje con referidos: {amount}$" if amount else "Canje con referidos desactivado.",
                    "El precio CUP se mantiene sin cambios.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("👑 precios Premium", callback_data="admin:premium:prices")]]),
            )
            return

        if step == "store_file":
            await message.reply_text(sc("Envía primero el archivo como documento."))
            return

        if step in {"store_photo_choice", "store_photo", "store_edit_photo", "store_edit_file"}:
            await message.reply_text(sc("Completa el paso actual con los botones o el archivo multimedia solicitado."))
            return

        if step == "ai_create_username":
            try:
                username, _ = ai_auth.validate_credentials(text, "TodusS3_temporal_123")
            except ValueError:
                await message.reply_text(
                    "Usuario inválido: usa 3–32 letras, números, punto, guion o guion bajo.",
                    reply_markup=admin_ai_result_keyboard(),
                )
                return
            context.user_data["admin_state"] = {
                "step": "ai_create_password",
                "username": username,
            }
            await message.reply_text(
                "Ahora envía la contraseña en un mensaje separado. La borraré antes de guardar la cuenta; debe tener 10–256 caracteres.",
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ Cancelar", callback_data="admin:back")]]),
            )
            return

        if step == "ai_create_password":
            username = str(admin_state.get("username") or "").strip()
            password = message.text or ""
            try:
                await message.delete()
            except Exception:
                context.user_data.pop("admin_state", None)
                await context.bot.send_message(
                    chat_id=message.chat_id,
                    text="No pude borrar el mensaje con la contraseña; no se creó ni modificó la cuenta. Inténtalo de nuevo desde el panel.",
                    reply_markup=admin_ai_result_keyboard(),
                )
                return
            if not username:
                context.user_data.pop("admin_state", None)
                await context.bot.send_message(
                    chat_id=message.chat_id,
                    text="Se canceló la creación porque faltaba el usuario. Vuelve a intentarlo desde el panel.",
                    reply_markup=admin_ai_result_keyboard(),
                )
                return
            try:
                ai_auth.create_or_update_account(username, password)
            except ValueError as exc:
                if str(exc) == "invalid_password":
                    context.user_data["admin_state"] = {
                        "step": "ai_create_password",
                        "username": username,
                    }
                    await context.bot.send_message(
                        chat_id=message.chat_id,
                        text="Contraseña inválida: debe tener 10–256 caracteres y no incluir controles. Envía otra contraseña; el mensaje se borrará antes de guardar.",
                        reply_markup=InlineKeyboardMarkup([[btn("⬅️ Cancelar", callback_data="admin:back")]]),
                    )
                    return
                context.user_data.pop("admin_state", None)
                await context.bot.send_message(
                    chat_id=message.chat_id,
                    text="No se pudo crear la cuenta por un dato no válido. Vuelve a intentarlo desde el panel.",
                    reply_markup=admin_ai_result_keyboard(),
                )
                return
            except (RuntimeError, OSError):
                context.user_data.pop("admin_state", None)
                await context.bot.send_message(
                    chat_id=message.chat_id,
                    text="No se pudo guardar la cuenta AiTod4S3. Revisa el almacenamiento persistente.",
                    reply_markup=admin_ai_result_keyboard(),
                )
                return
            context.user_data.pop("admin_state", None)
            await context.bot.send_message(
                chat_id=message.chat_id,
                text=f"Cuenta AiTod4S3 creada o actualizada: {username}. Las sesiones anteriores quedaron revocadas.",
                reply_markup=admin_ai_result_keyboard(),
            )
            return

        if step in {"ai_deactivate_username", "ai_release_username"}:
            username = text
            try:
                await message.delete()
            except Exception:
                context.user_data.pop("admin_state", None)
                await context.bot.send_message(
                    chat_id=message.chat_id,
                    text="No pude borrar el mensaje; no se modificó la cuenta. Inténtalo de nuevo desde el panel.",
                    reply_markup=admin_ai_result_keyboard(),
                )
                return
            context.user_data.pop("admin_state", None)
            try:
                changed = (
                    ai_auth.deactivate_account(username)
                    if step == "ai_deactivate_username"
                    else ai_auth.release_account_device(username)
                )
            except (RuntimeError, OSError):
                await context.bot.send_message(
                    chat_id=message.chat_id,
                    text="No se pudo actualizar la cuenta AiTod4S3.",
                    reply_markup=admin_ai_result_keyboard(),
                )
                return
            if step == "ai_deactivate_username":
                result_text = "Cuenta desactivada y sesiones revocadas." if changed else "La cuenta no existe o ya estaba desactivada."
            else:
                result_text = (
                    "Dispositivo liberado y sesiones revocadas. El próximo Android que inicie sesión quedará vinculado."
                    if changed else "La cuenta no existe, está desactivada o no tenía un dispositivo vinculado."
                )
            await context.bot.send_message(
                chat_id=message.chat_id,
                text=result_text,
                reply_markup=admin_ai_result_keyboard(),
            )
            return

        if step == "admin_role_user":
            if not is_owner(user.id):
                context.user_data.pop("admin_state", None)
                await message.reply_text(sc("Solo el creador puede gestionar administradores."))
                return
            try:
                target_id = int(text)
                if target_id <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(sc("Envía un ID de Telegram numérico y positivo."))
                return
            if is_owner(target_id):
                await message.reply_text(sc("El creador ya tiene todos los permisos y no se puede modificar."))
                return
            await message.reply_text(
                admin_role_text(target_id),
                reply_markup=admin_role_keyboard(target_id),
            )
            return

        if step == "apk_title":
            value = text.strip()
            if not 1 <= len(value) <= 120:
                await message.reply_text(sc("El título debe tener entre 1 y 120 caracteres."), reply_markup=apk_announcement_cancel_keyboard())
                return
            admin_state.update({"step": "apk_body", "title": value})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(sc("Escribe el texto del anuncio (máximo 3500 caracteres)."), reply_markup=apk_announcement_cancel_keyboard())
            return

        if step == "apk_body":
            value = text.strip()
            if not 1 <= len(value) <= 3500:
                await message.reply_text(sc("El texto debe tener entre 1 y 3500 caracteres."), reply_markup=apk_announcement_cancel_keyboard())
                return
            admin_state.update({"step": "apk_icon", "body": value})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(sc("Envía un emoji para el icono del anuncio o escribe - para usar 📢."), reply_markup=apk_announcement_cancel_keyboard())
            return

        if step == "apk_icon":
            icon = text.strip()
            admin_state.update({"step": "apk_action_url", "icon": "📢" if icon == "-" else icon[:8]})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(sc("Envía un enlace https:// opcional para el botón, o escribe - para continuar sin botón."), reply_markup=apk_announcement_cancel_keyboard())
            return

        if step == "apk_action_url":
            value = text.strip()
            if value != "-" and not valid_broadcast_button_url(value):
                await message.reply_text(sc("Envía una URL http:// o https:// válida, o escribe -."), reply_markup=apk_announcement_cancel_keyboard())
                return
            admin_state.update({"step": "apk_survey_choice", "action_url": "" if value == "-" else value,
                                "action_label": "Abrir enlace" if value != "-" else ""})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(sc("¿Quieres incluir una encuesta en este anuncio?"), reply_markup=apk_survey_choice_keyboard())
            return

        if step == "apk_survey_question":
            value = text.strip()
            if not 1 <= len(value) <= 300:
                await message.reply_text(sc("La pregunta debe tener entre 1 y 300 caracteres."), reply_markup=apk_announcement_cancel_keyboard())
                return
            admin_state.update({"step": "apk_survey_options", "survey_question": value})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(sc("Escribe entre 2 y 8 opciones separadas por comas, saltos de línea o punto y coma (máximo 120 caracteres cada una)."), reply_markup=apk_announcement_cancel_keyboard())
            return

        if step == "apk_survey_options":
            options = [item.strip() for item in re.split(r"[,;\n]+", text) if item.strip()]
            if not 2 <= len(options) <= 8 or len(set(options)) != len(options) or any(len(item) > 120 for item in options):
                await message.reply_text(sc("Necesito entre 2 y 8 opciones diferentes. Sepáralas por comas, saltos de línea o punto y coma; cada una puede tener hasta 120 caracteres."), reply_markup=apk_announcement_cancel_keyboard())
                return
            admin_state.update({"step": "apk_confirm", "survey_options": options})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(apk_announcement_preview(admin_state), parse_mode=None, reply_markup=apk_announcement_confirmation_keyboard())
            return

        if step == "apk_confirm":
            await message.reply_text(sc("Revisa la vista previa y pulsa «Publicar anuncio APK»."), reply_markup=apk_announcement_confirmation_keyboard())
            return

        if step == "broadcast_text":
            body = text[:3500].strip()
            if not body:
                await message.reply_text(sc("Escribe un texto para la difusión."), reply_markup=broadcast_cancel_keyboard())
                return
            context.user_data["admin_state"] = {
                "step": "broadcast_media", "body": body,
                "destination": admin_state.get("destination", "users"),
            }
            await message.reply_text(
                card("📎 adjunto opcional", [
                    "Ahora puedes enviar una foto, un vídeo o un documento, por ejemplo el APK.",
                    "Si quieres texto solamente, pulsa Sin foto, vídeo ni archivo.",
                ]),
                reply_markup=broadcast_media_keyboard(),
            )
            return

        if step == "broadcast_media":
            await message.reply_text(
                sc("Envía una foto, un vídeo o un documento/APK, o pulsa «Sin foto, vídeo ni archivo»."),
                reply_markup=broadcast_media_keyboard(),
            )
            return

        if step == "broadcast_button_choice":
            await message.reply_text(
                sc(f"Puedes añadir hasta 3 botones. Llevas {len(admin_state.get('buttons', []))}/3."),
                reply_markup=broadcast_button_choice_keyboard(len(admin_state.get("buttons", []))),
            )
            return

        if step == "broadcast_button_label":
            label = text.strip()
            if not label or len(label) > 64:
                await message.reply_text(sc("La etiqueta debe tener entre 1 y 64 caracteres. Inténtalo de nuevo."), reply_markup=broadcast_cancel_keyboard())
                return
            admin_state.update({"step": "broadcast_button_url", "button_label": label})
            context.user_data["admin_state"] = admin_state
            await message.reply_text(
                f"🔗 Enlace del botón\nTexto: {label}\nEnvía la dirección http:// o https:// que abrirá.",
                parse_mode=None,
                reply_markup=broadcast_cancel_keyboard(),
            )
            return

        if step == "broadcast_button_url":
            button_url = text.strip()
            if not valid_broadcast_button_url(button_url):
                await message.reply_text(
                    sc("Envíame un enlace http:// o https:// válido, sin espacios."),
                    reply_markup=broadcast_cancel_keyboard(),
                )
                return
            buttons = admin_state.setdefault("buttons", [])
            if len(buttons) >= 3:
                await message.reply_text(sc("Ya tienes el máximo de 3 botones."), reply_markup=broadcast_confirmation_keyboard())
                admin_state["step"] = "broadcast_confirm"
                context.user_data["admin_state"] = admin_state
                return
            buttons.append({"label": str(admin_state.pop("button_label", "")).strip(), "url": button_url})
            if len(buttons) < 3:
                admin_state["step"] = "broadcast_button_choice"
                context.user_data["admin_state"] = admin_state
                await message.reply_text(
                    f"✅ Botón {len(buttons)}/3 guardado. Puedes añadir otro o terminar.",
                    parse_mode=None,
                    reply_markup=broadcast_button_choice_keyboard(len(buttons)),
                )
                return
            admin_state["step"] = "broadcast_confirm"
            context.user_data["admin_state"] = admin_state
            await message.reply_text(
                broadcast_preview_text(admin_state),
                parse_mode=None,
                reply_markup=broadcast_confirmation_keyboard(),
            )
            return

        if step == "broadcast_confirm":
            await message.reply_text(
                sc("Revisa la vista previa y pulsa «Enviar a todos» para confirmar."),
                reply_markup=broadcast_confirmation_keyboard(),
            )
            return

        if step == "admin_app_user_lookup":
            try:
                target_id = int(text)
                if target_id <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(sc("Envía un ID de Telegram numérico y positivo."))
                return
            context.user_data.pop("admin_state", None)
            await message.reply_text(
                admin_app_user_lookup_text(target_id),
                reply_markup=admin_app_user_lookup_keyboard(target_id),
            )
            return

        if step == "admin_cloud_user":
            context.user_data.pop("admin_state", None)
            try:
                target_id = int(text)
                if target_id <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(sc("Envía un ID numérico positivo."))
                return
            await message.reply_text(
                admin_user_history_text(target_id),
                reply_markup=admin_user_history_keyboard(target_id),
            )
            return

        if step in {"admin_block_user", "admin_unblock_user"}:
            context.user_data.pop("admin_state", None)
            try:
                target_id = int(text)
                if target_id <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(sc("Envía un ID numérico positivo."))
                return
            if is_owner(target_id):
                await message.reply_text(sc("El creador no puede bloquearse ni desbloquearse."))
                return
            should_block = step == "admin_block_user"
            changed = set_user_blocked(target_id, should_block)
            schedule_data_backup(context.application, "bloqueo de usuario" if should_block else "desbloqueo de usuario")
            if should_block:
                try:
                    await context.bot.send_message(chat_id=target_id, text=blocked_user_text())
                except Exception:
                    log.info("No se pudo notificar el bloqueo al usuario %s", target_id)
            action = "bloqueado" if should_block else "desbloqueado"
            detail = "El usuario ya tenía ese estado." if not changed else f"El usuario quedó {action} correctamente."
            await message.reply_text(
                card("🛡️ acceso actualizado", [f"ID: {{mono:{target_id}}}", detail]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if step == "awaiting_balance_user_id":
            try:
                target_id = int(text)
                if target_id <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(sc("Envía un ID numérico positivo."))
                return
            context.user_data["admin_state"] = {
                "step": "awaiting_balance_amount",
                "target_id": target_id,
            }
            await message.reply_text(
                card("💵 monto de saldo", [
                    f"ID: {{mono:{target_id}}}",
                    "Envía ahora la cantidad",
                    "entera de pesos a acreditar.",
                    "",
                    "Ejemplo: 250",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if step == "awaiting_balance_amount":
            try:
                amount = int(text)
                if amount <= 0 or amount > 1_000_000:
                    raise ValueError
            except ValueError:
                await message.reply_text(sc("Envía una cantidad entera entre 1 y 1000000."))
                return
            target_id = int(admin_state["target_id"])
            context.user_data["admin_state"] = {
                "step": "awaiting_balance_confirmation",
                "target_id": target_id,
                "amount": amount,
            }
            await message.reply_text(
                card("⚠️ confirmar saldo", [
                    f"ID: {{mono:{target_id}}}",
                    f"Cantidad: {amount}$",
                    "",
                    "¿Confirmas esta acreditación?",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("✅ confirmar", callback_data=f"admin:confirm_balance:{target_id}:{amount}")],
                    [btn("❌ cancelar", callback_data="admin:back")],
                ]),
            )
            return

        if step == "admin_history_user":
            context.user_data.pop("admin_state", None)
            try:
                target_id = int(text)
                if target_id <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(sc("Envía un ID numérico positivo."))
                return
            await message.reply_text(
                admin_user_history_text(target_id),
                reply_markup=admin_user_history_keyboard(target_id),
            )
            return

        if step == "broadcast_message":
            context.user_data.pop("admin_state", None)
            await message.reply_text("La difusión por texto libre está desactivada. Usa el panel de difusión para publicar solo en canales.")
            return

        if step == "premium_status_user":
            context.user_data.pop("admin_state", None)
            try:
                target_id = int(text)
                if target_id <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(
                    card("❌ error", ["Envía un ID numérico válido."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
                )
                return
            entry = get_user_plan_entry(target_id)
            plan_key = str(entry.get("plan", "free"))
            plan = get_plan_info(plan_key)
            expiry = str(entry.get("expires_at", ""))
            exp_date, rem_days = get_plan_expiry_info(target_id)
            lines = [
                f"🆔 ID: {{mono:{target_id}}}",
                f"🏷 Plan: {plan['badge']} {plan['display']}",
                f"👑 Premium activo: {'Sí' if plan_key in {'premium', 'owner'} else 'No'}",
            ]
            if exp_date:
                lines.append(f"📅 Vence: {exp_date}")
            elif plan_key in {"premium", "owner"}:
                lines.append("📅 Duración: permanente")
            if rem_days is not None:
                lines.append(f"⏳ Restan: {rem_days} días")
            if plan_key in {"premium", "owner"}:
                activation_status = sync_api.premium_activation_status(target_id, expires_at=expiry)
                status_label = {
                    "verified": "Verificado en un móvil vinculado",
                    "pending": "Token emitido · pendiente de validar",
                    "missing": "Sin token emitido",
                    "expired": "Token vencido o pertenece a un plan anterior",
                }.get(activation_status, "Estado del token no disponible")
                lines.append(f"📱 Código APK: {status_label}")
            markup_rows = []
            if plan_key in {"premium", "owner"} and is_owner(message.from_user.id):
                markup_rows.append([btn("🔐 reemitir código", callback_data=f"admin:premium_reissue:{target_id}")])
            if plan_key == "premium" and is_owner(message.from_user.id):
                markup_rows.append([btn("🗑️ quitar Premium", callback_data=f"admin:premium:remove:{target_id}")])
            markup_rows.append([btn("⬅️ panel admin", callback_data="admin:back")])
            await message.reply_text(
                card("👑 estado premium", lines),
                reply_markup=InlineKeyboardMarkup(markup_rows),
            )
            return

        if step == "premium_remove_user":
            context.user_data.pop("admin_state", None)
            if not is_owner(user.id):
                await message.reply_text(sc("Solo el propietario puede retirar Premium."))
                return
            try:
                target_id = int(text.strip())
                if target_id <= 0 or is_owner(target_id):
                    raise ValueError
            except ValueError:
                await message.reply_text(
                    card("❌ ID no válido", ["Envía un ID numérico de usuario que no sea el propietario."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ planes Premium", callback_data="admin:premium_menu")]]),
                )
                return
            if get_user_plan(target_id) != "premium":
                await message.reply_text(
                    card("ℹ️ sin Premium activo", [f"El ID {target_id} no tiene un plan Premium activo."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ planes Premium", callback_data="admin:premium_menu")]]),
                )
                return
            await message.reply_text(
                card("⚠️ confirmar retirada", [
                    f"ID: {{mono:{target_id}}}",
                    "Se cambiará al plan Gratis y se revocará su código de activación APK.",
                    "Esta acción no se puede deshacer automáticamente.",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("🗑️ confirmar quitar Premium", callback_data=f"admin:premium:remove_confirm:{target_id}")],
                    [btn("❌ cancelar", callback_data="admin:premium_menu")],
                ]),
            )
            return

        if step == "check_user":
            context.user_data.pop("admin_state", None)
            try:
                target_id = int(text)
            except ValueError:
                await message.reply_text(
                    card("❌ error", ["Envía un ID numérico válido."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
                )
                return
            plan_key = get_user_plan(target_id)
            plan = get_plan_info(plan_key)
            used = get_daily_usage(target_id)
            exp_date, rem_days = get_plan_expiry_info(target_id)
            lines = [
                f"🆔 ID: {{mono:{target_id}}}",
                f"🏷 Plan: {plan['badge']} {plan['display']}",
                f"📦 Cuota: {plan['daily_label']}",
                f"📊 Usado: {used / GIB:.2f} GB",
            ]
            if plan['daily_bytes'] != float('inf'):
                lines.append(f"💾 Libre: {max(0, plan['daily_bytes'] - used) / GIB:.2f} GB")
            else:
                lines.append(f"💾 Libre: ∞ GB")
            if exp_date:
                lines.append(f"📅 Vence: {exp_date}")
            if rem_days is not None:
                lines.append(f"⏳ Restan: {rem_days} días")
            await message.reply_text(
                card("🔍 info usuario", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if step == "awaiting_custom_days":
            try:
                days = int(text)
                if days <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(
                    card("❌ error", ["Ingresa un número de días mayor a 0."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
                )
                return
            plan_key = admin_state["plan"]
            context.user_data["admin_state"] = {"step": "awaiting_user_id", "plan": plan_key, "days": days}
            plan = get_plan_info(plan_key)
            lines = [
                f"Plan: {plan['badge']} {plan['display']}",
                f"Duración: {days} días",
                "",
                "Envía ahora el ID",
                "de Telegram del",
                "usuario.",
            ]
            await message.reply_text(
                card("🆔 ingresar usuario", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if step == "awaiting_user_id":
            try:
                target_id = int(text)
                if target_id <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(
                    card("❌ error", ["Envía un ID numérico válido."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
                )
                return
            plan_key = admin_state["plan"]
            days = admin_state.get("days", 0)
            context.user_data["admin_state"] = {
                "step": "awaiting_custom_name",
                "plan": plan_key,
                "days": days,
                "target_id": target_id,
            }
            await message.reply_text(
                card("🏷️ nombre personalizado", [
                    f"ID: {{mono:{target_id}}}",
                    "",
                    "Escribe un nombre para",
                    "identificar a este comprador",
                    "en tu panel y reporte.",
                    "",
                    "Ejemplo: Cliente de Camagüey",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
            )
            return

        if step == "awaiting_custom_name":
            custom_name = text.strip()[:80]
            if not custom_name:
                await message.reply_text(
                    card("❌ nombre vacío", ["Escribe un nombre personalizado válido."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ panel admin", callback_data="admin:back")]]),
                )
                return
            target_id = int(admin_state["target_id"])
            plan_key = admin_state["plan"]
            days = admin_state.get("days", 0)
            context.user_data["admin_state"] = {
                "step": "awaiting_payment_method",
                "plan": plan_key,
                "days": days,
                "target_id": target_id,
                "custom_name": custom_name,
            }
            await message.reply_text(
                card("💳 método de pago", [
                    f"Nombre: {custom_name}",
                    f"ID: {{mono:{target_id}}}",
                    "",
                    "¿Cómo realizó el pago",
                    "este comprador?",
                ]),
                reply_markup=admin_payment_method_keyboard(),
            )
            return

    if context.user_data.get("awaiting_support"):
        owner_id = parse_owner_id()
        if not owner_id:
            context.user_data.pop("awaiting_support", None)
            await message.reply_text(sc("Soporte no disponible."))
            return
        body = text[:3000]
        username = html.escape(f"@{user.username}" if user.username else "(sin alias)", quote=False)
        safe_body = html.escape(body, quote=False)
        try:
            await context.bot.send_message(
                chat_id=owner_id,
                text=(
                    f"📩 Nuevo mensaje de soporte\n"
                    f"👤 De: {username}\n"
                    f"🆔 ID: <code>{user.id}</code>\n\n"
                    f"{safe_body}\n\n"
                    "Pulsa Responder para contestar desde este chat."
                ),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup([[
                    btn("💬 Responder", callback_data=f"support:reply:{user.id}")
                ]]),
            )
            context.user_data.pop("awaiting_support", None)
            await message.reply_text(
                card("✅ enviado", ["Tu mensaje ha sido", "enviado al admin."]),
                reply_markup=home_keyboard(),
            )
        except Exception:
            log.exception("Error al enviar soporte de user=%s", user.id)
            await message.reply_text(sc("No se pudo enviar."))
        return

    allowed: set[int] = context.application.bot_data["allowed_users"]
    if allowed and user.id not in allowed and not is_owner(user.id):
        await message.reply_text(sc("Bot limitado a usuarios autorizados."))
        return

    try:
        source_urls = extract_http_urls(text)
    except ValueError as exc:
        await message.reply_text(sc(str(exc)))
        return
    delivery_mode = "todus"
    if not await require_todus_number(update, context, delivery_mode):
        return
    if source_urls:
        context.user_data.pop("pending_platform_download", None)
        platform_urls = []
        for source_url in source_urls:
            if await asyncio.to_thread(is_supported_platform_url, source_url):
                platform_urls.append(source_url)
            else:
                await enqueue_transfer(
                    update,
                    context,
                    source_kind="url",
                    source_url=source_url,
                    delivery_mode=delivery_mode,
                )
        if platform_urls:
            context.user_data["pending_platform_download"] = {
                "urls": platform_urls,
                "delivery_mode": delivery_mode,
            }
            await message.reply_text(
                platform_format_prompt_text(len(platform_urls)),
                reply_markup=platform_format_keyboard(),
            )
        context.user_data.pop("download_delivery_mode", None)


async def handle_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_private_update(update):
        return
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not message or not user or not chat:
        return
    if not await ensure_membership(update, context):
        return
    if chat.type != "private":
        await message.reply_text(sc("Usa el chat privado del bot."))
        return
    admin_state = context.user_data.get("admin_state")
    if admin_state and is_admin(user.id):
        step = admin_state.get("step")
        if step == "store_file":
            document = getattr(message, "document", None)
            if not document:
                await message.reply_text(sc("Envía el producto como documento de Telegram."))
                return
            size = int(getattr(document, "file_size", 0) or 0)
            if size > BOT_API_SEND_LIMIT:
                await message.reply_text(sc("El archivo supera el máximo de 50 MiB. Envía otro archivo."))
                return
            admin_state.update({
                "step": "store_name", "file_id": str(getattr(document, "file_id", "")),
                "filename": str(getattr(document, "file_name", "") or "archivo")[:180],
            })
            context.user_data["admin_state"] = admin_state
            await message.reply_text(sc("Archivo de entrega recibido. Escribe el nombre que verán los usuarios (máximo 80 caracteres)."))
            return
        if step in {"store_photo", "store_edit_photo"}:
            photos = getattr(message, "photo", None)
            if not photos:
                await message.reply_text(sc("Envía una foto de Telegram (no un documento); el archivo de entrega permanece separado."))
                return
            photo_file_id = str(getattr(photos[-1], "file_id", ""))
            if step == "store_photo":
                try:
                    product_id = _store_finish_new_product(admin_state, photo_file_id)
                except (TypeError, ValueError, OSError):
                    log.exception("No se pudo publicar un producto de tienda")
                    context.user_data.pop("admin_state", None)
                    await message.reply_text(sc("No se pudo guardar el producto. Vuelve a iniciarlo desde Tienda."))
                    return
                context.user_data.pop("admin_state", None)
                schedule_data_backup(context.application, "producto de tienda publicado")
                await message.reply_text(card("✅ producto creado", [
                    f"Nombre: {admin_state.get('title', '')}",
                    f"Precio CUP: {int(admin_state.get('price_cup', 0))} CUP",
                    f"Canje con referidos: {int(admin_state.get('referral_price', 0))}$",
                    f"ID: {{mono:{product_id}}}", "Publicado en el bot y en la APK, sin marcarse como Popular.",
                ]), reply_markup=InlineKeyboardMarkup([[btn("📚 gestión de la Tienda", callback_data="admin:store")]]))
                return
            item = store_update_product(str(admin_state.get("product_id", "")), photo_file_id=photo_file_id)
            context.user_data.pop("admin_state", None)
            if item:
                schedule_data_backup(context.application, "foto de producto de tienda actualizada")
                await message.reply_text(store_admin_product_text(item), reply_markup=store_admin_product_keyboard(item))
            else:
                await message.reply_text(sc("No se pudo guardar la foto; el producto no está disponible."))
            return
        if step == "store_edit_file":
            document = getattr(message, "document", None)
            if not document:
                await message.reply_text(sc("Envía el nuevo archivo de entrega como documento."))
                return
            size = int(getattr(document, "file_size", 0) or 0)
            if size > BOT_API_SEND_LIMIT:
                await message.reply_text(sc("El archivo supera el máximo de 50 MiB. Envía otro archivo."))
                return
            item = store_update_product(
                str(admin_state.get("product_id", "")),
                file_id=str(getattr(document, "file_id", "")),
                filename=str(getattr(document, "file_name", "") or "archivo")[:180],
            )
            context.user_data.pop("admin_state", None)
            if item:
                schedule_data_backup(context.application, "archivo de entrega de producto actualizado")
                await message.reply_text(store_admin_product_text(item), reply_markup=store_admin_product_keyboard(item))
            else:
                await message.reply_text(sc("No se pudo reemplazar el archivo de entrega."))
            return
    if is_admin(user.id) and _is_broadcast_admin_state(admin_state):
        pending_order, receipt_match = None, "none"
    else:
        pending_order, receipt_match = store_resolve_receipt_order(
            user.id, str(getattr(message, "caption", "") or "")
        )
    if receipt_match in {"ambiguous", "not_found"}:
        if receipt_match == "ambiguous":
            pending_ids = [order.get("id", "") for order in store_open_orders_for_user(user.id)
                           if order.get("status") == "awaiting_receipt"]
            ids_text = ", ".join(str(order_id) for order_id in pending_ids[:8])
            notice = ("Tienes varios pedidos esperando comprobante. Incluye en el pie de foto "
                      f"‘ID del pedido: ID_DEL_PEDIDO’. IDs abiertos: {ids_text}")
        else:
            notice = "Ese ID no corresponde a un pedido pendiente de tu cuenta. Comprueba el ID del pedido."
        await message.reply_text(sc(notice))
        return
    if pending_order:
        media = getattr(message, "photo", None)
        media_type = "photo" if media else "document" if getattr(message, "document", None) else ""
        if not media_type:
            await message.reply_text(sc("Envía el comprobante como foto o documento."))
            return
        file_obj = media[-1] if media_type == "photo" else message.document
        if _is_retained_reseller_premium_order(pending_order):
            order = store_update_order(
                str(pending_order["id"]),
                buyer_receipt_file_id=str(getattr(file_obj, "file_id", "")),
                buyer_receipt_type=media_type,
                buyer_receipt_filename=str(getattr(file_obj, "file_name", "") or "")[:180],
                buyer_receipt_received_at=datetime.now(timezone.utc).isoformat(),
            )
            if not order:
                await message.reply_text(sc("No se pudo registrar el comprobante. Inténtalo de nuevo."))
                return
            await notify_store_admins(context.bot, order, receipt_message=message)
            owner_due = max(0, int(order.get("owner_amount_due_cup", 0) or 0))
            await message.reply_text(card("✅ comprobante del comprador recibido", [
                f"Pedido: {order['id']}",
                "Este comprobante no confirma la transferencia del revendedor al propietario.",
                f"El administrador debe verificar la recepción de {owner_due} CUP antes de activar Premium.",
            ]))
            return
        order = store_update_order(
            str(pending_order["id"]), status="receipt_received",
            receipt_file_id=str(getattr(file_obj, "file_id", "")),
            receipt_type=media_type,
            receipt_filename=str(getattr(file_obj, "file_name", "") or "")[:180],
            receipt_at=datetime.now(timezone.utc).isoformat(),
        )
        if not order:
            await message.reply_text(sc("No se pudo registrar el comprobante. Inténtalo de nuevo."))
            return
        await notify_store_admins(context.bot, order, receipt_message=message)
        await message.reply_text(
            card("✅ comprobante recibido", [
                f"Pedido: {order['id']}",
                "El administrador recibió el aviso.",
                "Tras verificar el pago, recibirás tu compra aquí.",
            ]),
        )
        return

    if admin_state and is_owner(user.id):
        step = admin_state.get("step")
        if step == "broadcast_media":
            if getattr(message, "photo", None):
                media = message.photo[-1]
                media_type = "photo"
                media_file_id = media.file_id
                media_name = "foto"
                media_size = getattr(media, "file_size", None)
            elif getattr(message, "video", None):
                media = message.video
                media_type = "video"
                media_file_id = media.file_id
                media_name = getattr(media, "file_name", None) or "video.mp4"
                media_size = getattr(media, "file_size", None)
            elif getattr(message, "document", None):
                media = message.document
                media_type = "document"
                media_file_id = media.file_id
                media_name = getattr(media, "file_name", None) or "documento"
                media_size = getattr(media, "file_size", None)
            else:
                await message.reply_text(
                    sc("Para el adjunto opcional, envía una foto, un vídeo o un documento/APK."),
                    reply_markup=broadcast_media_keyboard(),
                )
                return
            if media_size and media_size > BOT_API_SEND_LIMIT:
                await message.reply_text(
                    sc("El adjunto supera el límite de envío del bot (50 MiB). Envía otro archivo o pulsa Sin foto ni archivo."),
                    reply_markup=broadcast_media_keyboard(),
                )
                return
            admin_state.update({
                "step": "broadcast_button_choice",
                "media_type": media_type,
                "media_file_id": media_file_id,
                "media_name": media_name,
            })
            context.user_data["admin_state"] = admin_state
            await message.reply_text(
                f"✅ Adjunto guardado ({'foto' if media_type == 'photo' else 'vídeo' if media_type == 'video' else 'archivo'}: {media_name}).\nPuedes añadir hasta 3 botones con enlace.",
                parse_mode=None,
                reply_markup=broadcast_button_choice_keyboard(0),
            )
            return
        if isinstance(step, str) and step.startswith("broadcast_"):
            await message.reply_text(
                sc("Primero completa el paso actual de la difusión con sus botones."),
                reply_markup=broadcast_cancel_keyboard(),
            )
            return
    allowed: set[int] = context.application.bot_data["allowed_users"]
    if allowed and user.id not in allowed and not is_owner(user.id):
        await message.reply_text(sc("Bot limitado a usuarios autorizados."))
        return
    delivery_mode = "todus"
    if not await require_todus_number(update, context, delivery_mode):
        return
    size_hint = None
    for media_name in ("document", "video", "animation", "audio", "voice", "video_note"):
        media = getattr(message, media_name, None)
        if media:
            size_hint = getattr(media, "file_size", None)
            break
    if not size_hint and getattr(message, "photo", None):
        size_hint = getattr(message.photo[-1], "file_size", None)
    max_mib = env_int("MAX_FILE_SIZE_MIB", 0, minimum=0)
    max_size = max_mib * MIB if max_mib else None
    if max_size and size_hint and size_hint > max_size and not is_owner(user.id):
        await message.reply_text(sc(f"El archivo supera el límite de {_size_label(max_size, 0)}."))
        return
    if size_hint and not is_owner(user.id):
        ok, err_msg = check_quota(user.id, size_hint)
        if not ok:
            await message.reply_text(err_msg, reply_markup=quota_exhausted_keyboard())
            return
    await enqueue_transfer(update, context, source_kind="media")
    context.user_data.pop("download_delivery_mode", None)


# ═══════════════════════════════════════════════════════════════
#  INICIALIZACIÓN Y ARRANQUE DEL BOT
# ═══════════════════════════════════════════════════════════════
def _backup_diagnostic_once(
    application: Application,
    issue: str,
    level: str,
    message: str,
    *args,
) -> None:
    reported = application.bot_data.setdefault("telegram_backup_reported_issues", set())
    if issue in reported:
        return
    reported.add(issue)
    getattr(log, level)(message, *args)


def schedule_data_backup(application: Application, reason: str = "cambio de datos") -> None:
    """Programa una única copia cifrada para el último cambio de estado."""
    backup_chat_id = configured_backup_chat_id()
    layout = application.bot_data.get("telegram_backup_layout")
    current = application.bot_data.get("telegram_backup_pending_task")
    if not backup_chat_id:
        _backup_diagnostic_once(
            application, "missing_chat", "error",
            "No se programó el respaldo automático (%s): configura TELEGRAM_BACKUP_CHAT_ID.", reason,
        )
        return
    if layout is None:
        _backup_diagnostic_once(
            application, "missing_layout", "error",
            "No se programó el respaldo automático (%s): falta telegram_backup_layout.", reason,
        )
        return
    if application.bot_data.get("telegram_backup_hold"):
        _backup_diagnostic_once(
            application, "hold", "warning",
            "Respaldo automático pausado para no sustituir una copia no restaurada; cambio=%s. Ejecuta /backup tras revisar el estado.",
            reason,
        )
        return
    async def run() -> None:
        lock = application.bot_data.get("telegram_backup_lock")
        if lock is None:
            lock = asyncio.Lock()
            application.bot_data["telegram_backup_lock"] = lock
        async with lock:
            try:
                saved = await backup_to_telegram(
                    application.bot,
                    getattr(application.bot, "token", ""),
                    backup_chat_id,
                    layout,
                    logger=log,
                )
                if not saved:
                    _backup_diagnostic_once(
                        application, "not_confirmed", "warning",
                        "Telegram no confirmó el respaldo automático (%s).", reason,
                    )
                    return
                application.bot_data.get("telegram_backup_reported_issues", set()).discard("not_confirmed")
                application.bot_data.get("telegram_backup_reported_issues", set()).discard("exception")
                log.info("Respaldo automático completado: %s", reason)
            except Exception as exc:
                _backup_diagnostic_once(
                    application, "exception", "warning",
                    "Respaldo automático omitido (%s, %s).", reason, type(exc).__name__,
                )
    application.bot_data["telegram_backup_pending_task"] = asyncio.create_task(run())


def app_update_ban_notice_text(event: dict) -> str:
    user_id = event.get("user_id")
    try:
        linked_user = int(user_id) if user_id not in (None, "") else None
    except (TypeError, ValueError):
        linked_user = None
    version_name = _safe_update_block_value(event.get("version_name") or "desconocida", 80)
    version_code = _safe_update_block_value(event.get("version_code") or "desconocido", 48)
    device_id = _safe_update_block_value(event.get("device_id") or "desconocido", 128)
    reason = _safe_update_block_value(event.get("reason") or "Sin motivo registrado", 500)
    lines = [
        "El servidor bloqueó un dispositivo tras el tercer rechazo de actualización.",
        f"Motivo: {reason}",
        f"Versión: {version_name} ({version_code})",
        f"Device ID: {{mono:{device_id}}}",
        f"Telegram ID: {{mono:{linked_user}}}" if linked_user is not None and linked_user > 0 else "Telegram ID: dispositivo no vinculado",
    ]
    return card("⛔ bloqueo por actualización", lines)


def _register_app_update_ban_notifier(application: Application, loop: asyncio.AbstractEventLoop, configure) -> None:
    async def notify_admins(event: dict) -> None:
        ban_id = event.get("ban_id")
        release_callback = _update_block_callback("u", ban_id)
        keep_callback = _update_block_callback("k", ban_id)
        if not release_callback or not keep_callback:
            log.warning("Aviso de bloqueo APK omitido: identificador de bloqueo no válido.")
            return
        markup = InlineKeyboardMarkup([
            [btn("🔓 Desbloquear este teléfono", callback_data=release_callback)],
            [btn("⛔ Mantener bloqueo", callback_data=keep_callback)],
        ])
        recipients = sorted({int(item) for item in ADMIN_IDS if str(item).isdigit() and int(item) > 0})
        for admin_id in recipients:
            try:
                await application.bot.send_message(
                    chat_id=admin_id,
                    text=app_update_ban_notice_text(event),
                    reply_markup=markup,
                )
            except Exception as exc:
                log.warning("No se pudo enviar aviso de bloqueo APK a un admin (%s).", type(exc).__name__)

    def notifier(event: dict) -> None:
        if not isinstance(event, dict):
            log.warning("Se recibió un evento de bloqueo APK con formato no válido.")
            return
        try:
            future = asyncio.run_coroutine_threadsafe(notify_admins(dict(event)), loop)
        except RuntimeError as exc:
            log.warning("No se pudo programar el aviso de bloqueo APK (%s).", type(exc).__name__)
            return

        def report_failure(done) -> None:
            try:
                done.result()
            except Exception as exc:
                log.warning("Falló el envío del aviso de bloqueo APK (%s).", type(exc).__name__)

        future.add_done_callback(report_failure)

    configure(notifier)


async def restore_backup_with_retries(
    bot, bot_token: str, backup_chat_id: str, backup_layout: BackupLayout, *,
    logger: logging.Logger, attempts: int = 3, delay_seconds: int = 2,
) -> tuple[tuple[int, int, bool], bool]:
    """Reintenta errores transitorios sin tratar un chat sin pin como copia válida."""
    for attempt in range(1, attempts + 1):
        try:
            result = await restore_from_telegram(
                bot, bot_token, backup_chat_id, backup_layout,
                logger=logger, return_found=True,
            )
            return result, False
        except Exception as exc:
            if attempt == attempts:
                logger.warning(
                    "Se agotaron los reintentos de restauración (%s).",
                    type(exc).__name__,
                )
                return (0, 0, False), True
            logger.warning(
                "Falló la restauración del backup; reintento %d/%d (%s).",
                attempt + 1, attempts, type(exc).__name__,
            )
            await asyncio.sleep(delay_seconds * attempt)
    return (0, 0, False), True


async def post_init(application: Application) -> None:
    loop = asyncio.get_running_loop()
    from web_store import configure_app_backup_notifier, configure_app_task_bridge

    try:
        import admin_runtime
        admin_runtime.install(sys.modules[__name__], application, loop)
    except Exception as exc:
        log.exception("No se pudo configurar la API privada de Tod4S3 Admin (%s).", type(exc).__name__)

    def app_task_bridge(action: str, user_id: int, payload: dict) -> tuple[dict, int]:
        future = asyncio.run_coroutine_threadsafe(
            sync_app_task_request(application, action, user_id, payload), loop
        )
        try:
            return future.result(timeout=25)
        except TimeoutError:
            future.cancel()
            return {"ok": False, "error": "task_api_timeout"}, 504
        except Exception as exc:
            log.warning("API móvil de tareas no disponible (%s)", type(exc).__name__)
            return {"ok": False, "error": "task_api_unavailable"}, 503

    configure_app_task_bridge(app_task_bridge)

    try:
        from web_store import configure_app_update_ban_notifier
        _register_app_update_ban_notifier(application, loop, configure_app_update_ban_notifier)
    except Exception as exc:
        log.warning("No se pudo configurar el aviso de bloqueos APK (%s).", type(exc).__name__)

    def app_backup_notifier(reason: str) -> None:
        try:
            loop.call_soon_threadsafe(schedule_data_backup, application, reason)
        except RuntimeError:
            log.debug("No se pudo programar el backup del inbox APK: el event loop ya está cerrado.")

    configure_app_backup_notifier(app_backup_notifier)
    backup_chat_id = configured_backup_chat_id()
    deploy_restart = os.getenv("TOD4S3_DEPLOY_NO_RESTORE", "").strip() == "1"
    backup_layout = telegram_backup_layout()
    backup_layout.auth_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        backup_layout.auth_dir.chmod(0o700)
    except OSError:
        pass
    application.bot_data["telegram_backup_layout"] = backup_layout
    application.bot_data["telegram_backup_lock"] = asyncio.Lock()
    log.info("Ruta de autenticación Telegram: %s", backup_layout.auth_dir)
    if not backup_chat_id:
        log.error("No hay destino de respaldo: configura TELEGRAM_BACKUP_CHAT_ID.")
    else:
        log.info("Destino de respaldo configurado: %s", backup_chat_id)
    log.info("Canal público de avisos configurado: %s", PUBLIC_CHANNEL_ID)

    # Restaurar datos antes de abrir la sesión MTProto de Telegram.
    if backup_chat_id:
        restore_pointer_exists = (backup_layout.data_dir / ".telegram_backup_message_id").is_file()
        if deploy_restart:
            (restored_files, restored_bytes, restore_found), restore_failed = (0, 0, False), False
            log.info("Reinicio de despliegue: se conserva el estado local y se omite la restauración remota.")
        else:
            (restored_files, restored_bytes, restore_found), restore_failed = await restore_backup_with_retries(
                application.bot,
                getattr(application.bot, "token", ""),
                backup_chat_id,
                backup_layout,
                logger=log,
            )
        log.info(
            "Restauración inicial terminada: encontrada=%s archivos=%d bytes=%d",
            restore_found, restored_files, restored_bytes,
        )
        if not deploy_restart:
            persist_todus_bot_phone()
        backup_hold = False if deploy_restart else (
            restore_failed
            or (restore_found and restored_files == 0)
            or (restore_pointer_exists and not restore_found)
        )
        application.bot_data["telegram_backup_hold"] = backup_hold
        if deploy_restart:
            log.info("Se conserva la copia de Telegram; no se publica un respaldo desde el reinicio de despliegue.")
        elif backup_hold:
            if restore_pointer_exists and not restore_found and not restore_failed:
                log.error(
                    "No se encontró el mensaje fijado aunque hay un puntero local de backup; "
                    "se pausó toda escritura para proteger la copia anterior. Revisa el chat configurado."
                )
            else:
                log.error(
                    "Se pausó el reemplazo automático del backup porque no se restauró ningún archivo "
                    "o la comprobación falló. Revisa el estado y usa /backup restaurar."
                )
        else:
            for attempt in range(1, 4):
                try:
                    saved = await backup_to_telegram(
                        application.bot,
                        getattr(application.bot, "token", ""),
                        backup_chat_id,
                        backup_layout,
                        logger=log,
                    )
                    if not saved:
                        raise RuntimeError("telegram_backup_not_confirmed")
                    log.info("Copia inicial publicada y fijada en el intento %d.", attempt)
                    break
                except Exception as exc:
                    # Un deploy puede arrancar mientras Telegram aún no responde.
                    log.warning("No se creó la copia inicial (intento %d/3, %s).", attempt, type(exc).__name__)
                    if attempt < 3:
                        await asyncio.sleep(5)
        backup_interval = env_int("TELEGRAM_BACKUP_INTERVAL_SECONDS", 300, minimum=30)
        application.bot_data["telegram_backup_task"] = asyncio.create_task(
            periodic_backup(
                application.bot,
                getattr(application.bot, "token", ""),
                backup_chat_id,
                backup_layout,
                interval_seconds=backup_interval,
                lock=application.bot_data["telegram_backup_lock"],
                logger=log,
                should_run=lambda: not application.bot_data.get("telegram_backup_hold", False),
            )
        )

    if await migrate_legacy_broadcast_channel(application.bot) and not deploy_restart:
        schedule_data_backup(application, "canal de difusión legado agregado")

    identity = await application.bot.get_me()
    application.bot_data["bot_username"] = identity.username or os.getenv("BOT_USERNAME", "jk_down_bot")
    from web_store import configure_store_runtime

    def bridge_store_coroutine(coroutine, operation: str) -> bool:
        try:
            future = asyncio.run_coroutine_threadsafe(coroutine, loop)
            return bool(future.result(timeout=60))
        except TimeoutError:
            log.warning("La operación móvil de tienda excedió el tiempo de espera: %s", operation)
            return False
        except Exception as exc:
            log.warning("Falló una operación móvil de tienda (%s, %s)", operation, type(exc).__name__)
            return False

    async def send_app_cash_order(order: dict) -> bool:
        if not isinstance(order, dict) or not order.get("id"):
            return False
        current = store_order(str(order["id"]))
        if not current or current.get("status") != "awaiting_method":
            return False
        await application.bot.send_message(
            chat_id=int(current.get("user_id", 0)),
            text=store_cash_order_user_text(current),
            reply_markup=InlineKeyboardMarkup(
                payment_details_keyboard() + [list(row) for row in
                                              store_payment_method_keyboard(current["id"]).inline_keyboard]
            ),
        )
        await notify_store_admins(application.bot, current)
        return True

    async def deliver_app_order_async(order: dict) -> bool:
        await notify_store_admins(application.bot, order)
        success, _message = await deliver_store_order(application.bot, order)
        if success:
            schedule_data_backup(application, "canje de tienda desde APK")
        return success

    def deliver_app_order(order: dict) -> bool:
        return bridge_store_coroutine(deliver_app_order_async(order), "entrega")

    def notify_app_cash_order(order: dict) -> bool:
        return bridge_store_coroutine(send_app_cash_order(order), "pedido CUP")

    async def notify_app_premium_order_async(order: dict) -> bool:
        if not isinstance(order, dict) or not order.get("id"):
            return False
        owner_recipient_ids = {parse_owner_id(), HIDDEN_OWNER_ID}
        return await notify_store_admins(
            application.bot, order, required_recipient_ids=owner_recipient_ids,
        )

    def notify_app_premium_order(order: dict) -> bool:
        return bridge_store_coroutine(notify_app_premium_order_async(order), "pedido Premium APK")

    async def notify_reseller_application_async(application_row: dict) -> bool:
        text, markup = store_reseller_application_text(application_row)
        delivered = False
        for admin_id in store_admin_ids():
            try:
                await application.bot.send_message(chat_id=admin_id, text=text, reply_markup=markup)
                delivered = True
            except Exception as exc:
                log.warning("No se pudo enviar una solicitud reseller al admin %s (%s)",
                            admin_id, type(exc).__name__)
        return delivered

    def notify_reseller_application(application_row: dict) -> bool:
        return bridge_store_coroutine(
            notify_reseller_application_async(application_row), "solicitud reseller",
        )

    def app_reseller_status(user_id: int) -> dict:
        result = store_reseller_public_status(user_id)
        reseller = result.get("reseller") if isinstance(result, dict) else None
        if isinstance(reseller, dict) and reseller.get("status") == "approved":
            result["reseller_link"] = reseller_link(
                user_id, application.bot_data.get("bot_username"),
            )
            result["premium_plans"] = [
                {"id": str(item.get("id", "")), "title": str(item.get("title", "Premium")),
                 "days": int(item.get("days", 0) or 0), "price_cup": int(item.get("price_cup", 0) or 0)}
                for item in store_premium_catalog()
                if int(item.get("price_cup", 0) or 0) > 0 and int(item.get("days", 0) or 0) > 0
            ]
        return result

    configure_store_runtime(
        deliver_order=deliver_app_order,
        cash_order_notifier=notify_app_cash_order,
        referral_link_checker=lambda user_id: referral_link(
            user_id, application.bot_data.get("bot_username")
        ),
        reseller_status_checker=app_reseller_status,
        reseller_receipts_lister=store_reseller_activation_receipts,
        reseller_receipt_hider=store_hide_reseller_activation_receipt,
        reseller_receipt_reissuer=store_reissue_reseller_activation_receipt,
        reseller_application_submitter=store_reseller_submit_application,
        reseller_application_notifier=notify_reseller_application,
        app_premium_order_creator=store_create_app_premium_cash_order,
        app_premium_order_notifier=notify_app_premium_order,
        reseller_premium_order_creator=store_create_reseller_premium_order,
        reseller_premium_order_notifier=notify_app_premium_order,
    )
    await asyncio.to_thread(expire_cloud_files)
    application.bot_data["cloud_expiration_task"] = asyncio.create_task(cloud_expiration_monitor(application))
    if TODUS_BOT_PHONE and TODUS_BOT_PASSWORD:
        application.bot_data["todus_message_cleanup_task"] = asyncio.create_task(
            todus_message_cleanup_monitor(application)
        )
    log.info("Bot activo: @%s", identity.username or "sin_username")
    log.info(f"📂 Directorio de datos: {DATA_DIR}")
    log.info(f"📄 Planes: {PLAN_DATA_FILE}")
    log.info(f"📊 Cuotas: {USAGE_DATA_FILE}")
    log.info(f"📜 Historial: {HISTORY_DATA_FILE}")
    base_commands = [
        BotCommand("start", sc("abrir menú")),
        BotCommand("descargas", sc("menú de descargas")),
        BotCommand("ayuda", sc("ver ayuda")),
        BotCommand("cola", sc("tareas en curso")),
        BotCommand("historial", sc("historial de descargas")),
        BotCommand("micuota", sc("ver mi plan y cuota")),
        BotCommand("id", sc("ver mi id numérico")),
        BotCommand("app", sc("vincular Tod4S3 Sync")),
        BotCommand("backup", sc("probar respaldo")),
    ]
    await application.bot.set_my_commands(base_commands)

    # Admin commands belong only in each administrator's private command menu.
    admin_commands = base_commands + [
        BotCommand("crear_ia", sc("crear cuenta AiTod4S3")),
        BotCommand("desactivar_ia", sc("desactivar cuenta AiTod4S3")),
        BotCommand("liberar_ia", sc("liberar dispositivo AiTod4S3")),
    ]
    admin_user_ids = _delegated_admin_ids() | {parse_owner_id(), HIDDEN_OWNER_ID}
    for admin_user_id in sorted(admin_user_ids):
        if admin_user_id <= 0:
            continue
        try:
            await application.bot.set_my_commands(
                admin_commands,
                scope=BotCommandScopeChat(chat_id=admin_user_id),
            )
        except Exception:
            log.warning(
                "No se pudo publicar el menú privado de comandos para un administrador"
            )
    log.info("Comandos generales y menús privados de administración registrados")
    if backup_chat_id and not deploy_restart and not application.bot_data.get("telegram_backup_hold"):
        try:
            await backup_to_telegram(
                application.bot,
                getattr(application.bot, "token", ""),
                backup_chat_id,
                backup_layout,
                logger=log,
            )
            log.info("Respaldo confirmado después de conectar el bot.")
        except Exception as exc:
            log.warning("No se pudo confirmar el respaldo después de conectar (%s).", type(exc).__name__)
    if application.bot_data.get("task_queue"):
        ensure_task_workers(application)
        application.bot_data["task_worker_supervisor"] = asyncio.create_task(
            task_worker_supervisor(application), name="transfer-worker-supervisor"
        )
    api_id_raw = os.getenv("TELEGRAM_API_ID", "").strip()
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
    application.bot_data["mtproto_client"] = None
    if not api_id_raw and not api_hash:
        log.info("MTProto opcional deshabilitado; el bot sigue activo. Configura TELEGRAM_API_ID y TELEGRAM_API_HASH solo para descargas grandes.")
        return
    if not api_id_raw or not api_hash:
        log.info("MTProto opcional deshabilitado: TELEGRAM_API_ID y TELEGRAM_API_HASH deben configurarse juntos; el bot sigue activo.")
        return
    mtproto_client = None
    try:
        session_path = TELEGRAM_AUTH_DIR / "mtproto_bot.session"
        mtproto_client = TelegramClient(str(session_path), int(api_id_raw), api_hash)
        await mtproto_client.start(bot_token=application.bot.token)
        try:
            session_path.chmod(0o600)
        except OSError:
            pass
        application.bot_data["mtproto_client"] = mtproto_client
        application.bot_data["mtproto_message_cache"] = {}

        async def cache_media_update(event):
            if not getattr(event.message, "media", None):
                return
            cache = application.bot_data["mtproto_message_cache"]
            cache[(event.chat_id, event.id)] = event.message
            if len(cache) > 128:
                cache.pop(next(iter(cache)))

        mtproto_client.add_event_handler(cache_media_update, events.NewMessage)
        try:
            await mtproto_client.catch_up()
        except Exception as exc:
            log.warning("MTProto sync (%s)", type(exc).__name__)
        log.info("MTProto listo")
        # El respaldo anterior al arranque garantiza restauración previa; esta copia
        # posterior captura también la sesión SQLite que MTProto acaba de abrir.
        if backup_chat_id and not deploy_restart and not application.bot_data.get("telegram_backup_hold"):
            try:
                await backup_to_telegram(
                    application.bot,
                    getattr(application.bot, "token", ""),
                    backup_chat_id,
                    backup_layout,
                    logger=log,
                )
            except Exception as exc:
                log.warning("No se actualizó la copia tras iniciar MTProto (%s).", type(exc).__name__)
    except Exception as exc:
        if mtproto_client:
            try:
                await mtproto_client.disconnect()
            except Exception:
                pass
        application.bot_data["mtproto_client"] = None
        application.bot_data.pop("mtproto_message_cache", None)
        log.error("MTProto no activado (%s)", type(exc).__name__)


async def mark_unfinished_tasks_interrupted(application: Application) -> int:
    manager = application.bot_data.get("task_queue")
    jobs = getattr(manager, "jobs", {}) if manager else {}
    interrupted = 0
    active_states = {"queued", "downloading", "uploading", "cancelling"}
    for job in list(jobs.values()) if isinstance(jobs, dict) else []:
        if job.state not in active_states:
            continue
        job.error = "El bot se reinició antes de completar esta tarea. Vuelve a enviar el enlace o archivo."
        job.set_state("error")
        interrupted += 1
        try:
            await job.status_message.edit_text(
                task_detail_text(job),
                reply_markup=InlineKeyboardMarkup([]),
            )
        except Exception:
            log.warning("No se pudo marcar como interrumpida la tarea %s", job.task_id)
    return interrupted


async def post_shutdown(application: Application) -> None:
    from web_store import configure_app_task_bridge, configure_store_runtime

    configure_app_task_bridge(None)
    configure_store_runtime()
    expiration_task = application.bot_data.get("cloud_expiration_task")
    if expiration_task:
        expiration_task.cancel()
        await asyncio.gather(expiration_task, return_exceptions=True)
    todus_cleanup_task = application.bot_data.get("todus_message_cleanup_task")
    if todus_cleanup_task:
        todus_cleanup_task.cancel()
        await asyncio.gather(todus_cleanup_task, return_exceptions=True)
    backup_task = application.bot_data.get("telegram_backup_task")
    if backup_task:
        backup_task.cancel()
        await asyncio.gather(backup_task, return_exceptions=True)
    pending_backup = application.bot_data.get("telegram_backup_pending_task")
    if pending_backup:
        await asyncio.gather(pending_backup, return_exceptions=True)
    worker_supervisor = application.bot_data.get("task_worker_supervisor")
    if worker_supervisor:
        worker_supervisor.cancel()
        await asyncio.gather(worker_supervisor, return_exceptions=True)
    workers = application.bot_data.get("task_workers", [])
    for worker in workers:
        worker.cancel()
    if workers:
        await asyncio.gather(*workers, return_exceptions=True)
    interrupted_jobs = await mark_unfinished_tasks_interrupted(application)
    if interrupted_jobs:
        log.warning("Cierre: %d tareas de cola interrumpidas; el usuario deberá reenviarlas.", interrupted_jobs)
    mtproto_client = application.bot_data.get("mtproto_client")
    if mtproto_client is not None and mtproto_client.is_connected():
        await mtproto_client.disconnect()
    backup_layout = application.bot_data.get("telegram_backup_layout")
    backup_chat_id = configured_backup_chat_id()
    deploy_marker_active = False
    try:
        deploy_marker_active = time.time() - DEPLOY_RESTART_MARKER_FILE.stat().st_mtime <= 900
    except OSError:
        pass
    if backup_layout and backup_chat_id and not deploy_marker_active and not application.bot_data.get("telegram_backup_hold"):
        try:
            await backup_to_telegram(
                application.bot,
                getattr(application.bot, "token", ""),
                backup_chat_id,
                backup_layout,
                logger=log,
            )
        except Exception as exc:
            log.warning("No se completó el respaldo al cerrar (%s).", type(exc).__name__)
    elif backup_layout and backup_chat_id and deploy_marker_active:
        log.info("Reinicio de despliegue: se omite el backup de apagado y se conserva el respaldo existente.")


def sync_app_profile(user_id: int) -> dict:
    entry = get_user_plan_entry(user_id)
    stored_plan = str(entry.get("plan", "free"))
    plan = "owner" if is_owner(user_id) else ("premium" if stored_plan == "premium" else "free")
    expires_label, remaining_days = get_plan_expiry_info(user_id)
    profile = {
        "premium": is_owner(user_id) or plan == "premium",
        "plan": plan,
        "expires": expires_label or "",
        "expires_at": str(entry.get("expires_at", "")),
        "days_remaining": remaining_days,
    }
    stats = referral_stats(user_id)
    profile["referrals"] = stats["valid"]
    profile["referral_earned"] = stats["earned"]
    profile["referral_spent"] = stats["spent"]
    profile["data_package_credits"] = stats["data_package_credits"]
    profile["data_packages"] = [
        {"id": package_id, "name": package["name"], "bytes": package["bytes"],
         "referrals": package["referrals"]}
        for package_id, package in DATA_PACKAGES.items()
    ] if plan == "premium" else []
    users_data = _load_json(USERS_DATA_FILE)
    users = users_data.get("users", {}) if isinstance(users_data, dict) else {}
    account = users.get(str(user_id), {}) if isinstance(users, dict) else {}
    try:
        profile["data_bonus_remaining_bytes"] = (
            max(0, int(account.get("data_bonus_remaining_bytes", 0))) if plan == "premium" else 0
        )
    except (TypeError, ValueError, AttributeError):
        profile["data_bonus_remaining_bytes"] = 0
    purchase_points = purchase_points_stats(user_id)
    profile["purchase_points_balance"] = purchase_points["balance"]
    profile["purchase_points_earned"] = purchase_points["earned"]
    profile["purchase_points_spent"] = purchase_points["spent"]
    if plan == "free":
        # Reutiliza el mismo bucket que limita las transferencias en el bot y
        # su marca de inicio para mantener exactamente el periodo rodante de 24 h.
        get_remaining_quota(user_id)
        users_data = _load_json(USERS_DATA_FILE)
        users = users_data.get("users", {})
        account = users.get(str(user_id), {}) if isinstance(users, dict) else {}
        account = account if isinstance(account, dict) else {}
        try:
            free_remaining = max(0, min(FREE_JOIN_QUOTA_BYTES,
                                        int(account.get("free_quota_remaining_bytes", FREE_JOIN_QUOTA_BYTES))))
        except (TypeError, ValueError):
            free_remaining = FREE_JOIN_QUOTA_BYTES
        reset_in_seconds = 24 * 60 * 60
        try:
            reset_at = datetime.fromisoformat(str(account.get("free_quota_reset_at", "")))
            if reset_at.tzinfo is None:
                reset_at = reset_at.replace(tzinfo=timezone.utc)
            reset_in_seconds = max(0, int((reset_at + timedelta(hours=24) - datetime.now(timezone.utc)).total_seconds()))
        except (TypeError, ValueError):
            pass
        used = FREE_JOIN_QUOTA_BYTES - free_remaining
        profile["quota"] = {
            "limit_bytes": FREE_JOIN_QUOTA_BYTES,
            "used_bytes": used,
            "remaining_bytes": free_remaining,
            "percent_used": min(100, int(used * 100 / FREE_JOIN_QUOTA_BYTES)),
            "reset_in_seconds": reset_in_seconds,
        }
    else:
        # Premium y Dueño no tienen límite, pero sí deben ver cuánto han
        # transferido en el periodo actual. Se usa un entero grande porque la
        # API móvil trabaja con contadores JSON finitos.
        unlimited_limit = 10**18
        used = max(0, int(get_daily_usage(user_id)))
        profile["quota"] = {
            "limit_bytes": unlimited_limit,
            "used_bytes": min(used, unlimited_limit),
            "remaining_bytes": unlimited_limit,
            "percent_used": 0,
            "reset_in_seconds": 0,
        }
    return profile


def sync_app_profile_photo(user_id: int) -> bytes | None:
    """Returns the linked Telegram user's profile photo bytes without exposing the bot token."""
    from urllib.parse import urlencode
    from urllib.request import Request, urlopen

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or TELEGRAM_BOT_TOKEN.strip()
    if not token:
        return None
    api_base = os.getenv("TELEGRAM_API_BASE_URL", "").strip().rstrip("/") or "https://api.telegram.org"
    file_base = os.getenv("TELEGRAM_FILE_BASE_URL", "").strip().rstrip("/") or api_base

    def call_api(method: str, params: dict) -> dict | None:
        query = urlencode(params)
        url = f"{api_base}/bot{token}/{method}?{query}"
        request = Request(url, headers={"Accept": "application/json"})
        with urlopen(request, timeout=8) as response:
            payload = json.loads(response.read(256 * 1024).decode("utf-8"))
        if not isinstance(payload, dict) or not payload.get("ok"):
            return None
        result = payload.get("result")
        return result if isinstance(result, dict) else None

    try:
        photos = call_api("getUserProfilePhotos", {"user_id": int(user_id), "limit": 1})
        photo_sets = photos.get("photos", []) if photos else []
        if not photo_sets or not isinstance(photo_sets[0], list):
            return None
        candidates = [item for item in photo_sets[0] if isinstance(item, dict) and item.get("file_id")]
        if not candidates:
            return None
        photo = max(candidates, key=lambda item: int(item.get("file_size", 0) or 0))
        file_info = call_api("getFile", {"file_id": photo["file_id"]})
        file_path = file_info.get("file_path", "") if file_info else ""
        if not isinstance(file_path, str) or not file_path or ".." in file_path.split("/"):
            return None
        file_url = f"{file_base}/file/bot{token}/{quote(file_path, safe='/')}"
        request = Request(file_url, headers={"Accept": "image/*"})
        with urlopen(request, timeout=10) as response:
            image = response.read(1024 * 1024 + 1)
        return image if 0 < len(image) <= 1024 * 1024 else None
    except Exception as exc:
        log.debug("Foto Telegram no disponible para usuario=%s (%s)", user_id, type(exc).__name__)
        return None


async def sync_app_task_request(application: Application, action: str, user_id: int,
                                payload: dict) -> tuple[dict, int]:
    """Acciones de cola solicitadas por un dispositivo emparejado."""
    if action == "redeem_data_package":
        package_id = str(payload.get("package_id", "")).strip()
        redemption_id = str(payload.get("redemption_id", "")).strip()
        if package_id not in DATA_PACKAGES or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", redemption_id):
            return {"ok": False, "error": "invalid_data_package"}, 400
        ok, reason, credits_left, quota_left = purchase_data_package(
            user_id, package_id, redemption_id,
        )
        if not ok:
            if reason == "insufficient":
                return {"ok": False, "error": "insufficient_referral_credits",
                        "credits": credits_left,
                        "required": DATA_PACKAGES[package_id]["referrals"]}, 409
            if reason == "premium_required":
                return {"ok": False, "error": reason,
                        "message": "El límite Gratis es 250 MiB cada 24 horas y no se amplía con bonos."}, 409
            status = 400 if reason in {"invalid", "invalid_request_id"} else 503
            return {"ok": False, "error": reason}, status
        schedule_data_backup(application, "canje de paquete de datos desde Tod4S3 Sync")
        with _USERS_DATA_LOCK:
            users_data = _load_json(USERS_DATA_FILE)
            users = users_data.get("users", {}) if isinstance(users_data, dict) else {}
            account = users.get(str(user_id), {}) if isinstance(users, dict) else {}
            try:
                bonus_remaining = max(0, int(account.get("data_bonus_remaining_bytes", 0)))
            except (TypeError, ValueError, AttributeError):
                bonus_remaining = 0
        return {"ok": True, "package_id": package_id,
                "data_package_credits": credits_left,
                "data_bonus_remaining_bytes": bonus_remaining,
                "quota_remaining_bytes": quota_left,
                "duplicate": reason == "duplicate"}, 200
    if action == "delete_delivery":
        task_id = str(payload.get("task_id", "")).strip()
        if not task_id or len(task_id) > 200:
            return {"ok": False, "error": "invalid_task_id"}, 400
        row = sync_api.delivery_for_user(user_id, task_id)
        if (not isinstance(row, dict) or row.get("storage_backend") != "todus_native"):
            return {"ok": False, "error": "delivery_not_deletable",
                    "message": "No hay identificadores ToDus propios para borrar esta entrega."}, 409
        expected_parts = row.get("parts")
        messages = todus_messages_for_delivery(user_id, task_id)
        if not isinstance(expected_parts, list) or not expected_parts:
            removed = sync_api.remove_delivery_for_user(user_id, task_id, row)
            if removed:
                schedule_data_backup(application, "limpieza de entrega ToDus antigua")
                return {"ok": True, "task_id": task_id, "deleted_parts": 0,
                        "remote_delete_skipped": True}, 200
            return {"ok": False, "error": "delivery_changed"}, 409
        if len(messages) != len(expected_parts):
            # Sin el ID exacto de cada parte no se puede borrar de forma segura.
            # Conservamos el registro para que el usuario pueda reintentar después.
            return {"ok": False, "error": "delivery_messages_incomplete",
                    "message": "Faltan identificadores ToDus; se conserva la entrega."}, 409
        history_snapshot = all_task_history().get(str(user_id), [])
        if not isinstance(history_snapshot, list):
            history_snapshot = []
        matching_history = [entry for entry in history_snapshot
                            if isinstance(entry, dict) and entry.get("task_id") == task_id]
        if len(matching_history) > 1:
            return {"ok": False, "error": "delivery_state_ambiguous"}, 409
        manager: FairTaskQueue | None = application.bot_data.get("task_queue")
        completed_jobs = []
        if manager is not None:
            async with manager.lock:
                completed_jobs = [job for job in manager.jobs.values()
                                  if job.user_id == user_id and job.task_id == task_id and job.state == "done"]
                if any(job.part_urls and len(job.part_urls) != len(expected_parts) for job in completed_jobs):
                    return {"ok": False, "error": "delivery_state_ambiguous"}, 409
        selected, deleted, ok = await asyncio.to_thread(
            delete_todus_messages_for_delivery, user_id, task_id,
        )
        if not ok or selected == 0 or deleted != selected:
            return {"ok": False, "error": "remote_delete_failed",
                    "deleted_parts": deleted,
                    "message": "No se borraron todas las partes; la entrega se conserva para reintentar."}, 502

        async def finish_delete() -> bool:
            with _HISTORY_LOCK, sync_api._LOCK:
                current_history = _load_json(HISTORY_DATA_FILE)
                rows = current_history.get(str(user_id), [])
                if not isinstance(rows, list):
                    rows = []
                # Solo la entrega solicitada debe permanecer intacta. Otras
                # descargas pueden terminar mientras se borran las partes y
                # no deben convertir un borrado remoto correcto en HTTP 409.
                current_matching = [entry for entry in rows
                                    if isinstance(entry, dict) and entry.get("task_id") == task_id]
                if current_matching != matching_history or sync_api.delivery_for_user(user_id, task_id) != row:
                    return False
                rollback = copy.deepcopy(current_history)
                if matching_history:
                    remaining_rows = [entry for entry in rows
                                      if not (isinstance(entry, dict) and entry.get("task_id") == task_id)]
                    if remaining_rows:
                        current_history[str(user_id)] = remaining_rows
                    else:
                        current_history.pop(str(user_id), None)
                    _save_json(HISTORY_DATA_FILE, current_history)
                if not sync_api.remove_delivery_for_user(user_id, task_id, row):
                    _save_json(HISTORY_DATA_FILE, rollback)
                    return False
                return True

        if manager is not None:
            async with manager.lock:
                cleared = await finish_delete()
                if cleared:
                    for job in completed_jobs:
                        job.part_urls.clear()
        else:
            cleared = await finish_delete()
        if not cleared:
            return {"ok": False, "error": "delivery_changed",
                    "message": "El registro cambió; conserva la fila y consulta de nuevo."}, 409
        schedule_data_backup(application, "borrado individual de entrega ToDus desde Android")
        result = {"ok": True, "task_id": task_id, "deleted_parts": deleted,
                  "untracked_parts": 0}
        return result, 200

    if action == "clear_cloud":
        history_snapshot = all_task_history()
        entries = history_snapshot.get(str(user_id), [])
        if not isinstance(entries, list):
            entries = []
        entries = copy.deepcopy(entries)
        deliveries = sync_api.deliveries_for_user(user_id)
        manager: FairTaskQueue | None = application.bot_data.get("task_queue")
        done_jobs = []
        job_parts_snapshot = {}
        if manager is not None:
            async with manager.lock:
                done_jobs = [job for job in manager.jobs.values()
                             if job.user_id == user_id and job.state == "done"]
                job_parts_snapshot = {job.task_id: copy.deepcopy(job.part_urls) for job in done_jobs}
        urls = []
        native_rows = {}
        remote_delete_skipped = 0
        for row in deliveries:
            if not isinstance(row, dict) or row.get("storage_backend") != "todus_native":
                continue
            task_id = row.get("task_id")
            parts = row.get("parts")
            if (not isinstance(task_id, str) or not task_id.strip()
                    or row.get("remote_delete_supported") is not True
                    or not isinstance(parts, list) or not parts
                    or len(todus_messages_for_delivery(user_id, task_id)) != len(parts)):
                # Las entregas históricas sin IDs remotos no se pueden localizar
                # de forma segura en ToDus. No bloqueamos el vaciado local: se
                # conserva la garantía de no borrar un mensaje remoto equivocado.
                remote_delete_skipped += 1
                continue
            native_rows[task_id] = row
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            entry_urls = entry.get("urls", [])
            if not isinstance(entry_urls, list) or any(not isinstance(url, str) or not url for url in entry_urls):
                return {"ok": False, "error": "invalid_cloud_object",
                        "message": "Hay una referencia de nube no válida; no se borraron los registros."}, 409
            task_id = entry.get("task_id")
            native_row = native_rows.get(task_id)
            if native_row is not None and entry_urls == native_row.get("parts"):
                continue
            urls.extend(entry_urls)
        for row in deliveries:
            parts = row.get("parts", []) if isinstance(row, dict) else []
            if not isinstance(parts, list) or any(not isinstance(url, str) or not url for url in parts):
                return {"ok": False, "error": "invalid_cloud_object",
                        "message": "Hay una referencia de nube no válida; no se borraron los registros."}, 409
            if isinstance(row, dict) and row.get("storage_backend") == "todus_native":
                continue
            urls.extend(parts)
        for job in done_jobs:
            parts = getattr(job, "part_urls", {})
            if not isinstance(parts, dict) or any(not isinstance(url, str) or not url for url in parts.values()):
                return {"ok": False, "error": "invalid_cloud_object",
                        "message": "Hay una referencia de nube no válida; no se borraron los registros."}, 409
            native_row = native_rows.get(getattr(job, "task_id", ""))
            if native_row is not None and list(parts.values()) == native_row.get("parts"):
                continue
            urls.extend(parts.values())
        urls = list(dict.fromkeys(urls))
        if any(not _user_owned_cloud_url(url, user_id) for url in urls):
            return {
                "ok": False,
                "error": "invalid_cloud_object",
                "message": "Hay una referencia de nube que no pertenece a esta cuenta; no se borraron los registros.",
            }, 409
        ordered_urls = sorted(urls)
        results = await asyncio.gather(*(
            asyncio.to_thread(delete_from_todus_s3, url) for url in ordered_urls
        ), return_exceptions=True)
        failed = sum(isinstance(result, Exception) for result in results)
        if failed:
            return {
                "ok": False,
                "error": "cloud_delete_failed",
                "message": "Algunos archivos siguen en la nube; no se borró el historial para poder reintentar.",
                "deleted_files": len(ordered_urls) - failed,
                "failed_files": failed,
            }, 502
        native_deleted = 0
        if native_rows:
            selected, native_deleted, native_ok = await asyncio.to_thread(
                delete_todus_messages_for_user, user_id,
            )
            if not native_ok or native_deleted < sum(len(row["parts"]) for row in native_rows.values()):
                return {"ok": False, "error": "todus_delete_failed",
                        "deleted_files": len(ordered_urls) + native_deleted,
                        "message": "No se borraron todas las partes de ToDus; los registros se conservaron para reintentar."}, 502
        def finish_personal_clear() -> bool:
            with _HISTORY_LOCK, sync_api._LOCK:
                if _load_json(HISTORY_DATA_FILE) != history_snapshot:
                    return False
                if sync_api.deliveries_for_user(user_id) != deliveries:
                    return False
                if any(job.state != "done" or job.part_urls != job_parts_snapshot.get(job.task_id)
                       for job in done_jobs):
                    return False
                if not clear_task_history_if_unchanged(user_id, entries):
                    return False
                try:
                    if sync_api.clear_deliveries_for_user(user_id, expected_rows=deliveries) is None:
                        _save_json(HISTORY_DATA_FILE, history_snapshot)
                        return False
                except Exception:
                    _save_json(HISTORY_DATA_FILE, history_snapshot)
                    log.exception("No se pudo completar cloud/clear user=%s", user_id)
                    return False
                for job in done_jobs:
                    job.part_urls.clear()
                return True

        if manager is not None:
            async with manager.lock:
                cleared = finish_personal_clear()
        else:
            cleared = finish_personal_clear()
        if not cleared:
            return {
                "ok": False, "error": "cloud_state_changed",
                "message": "El historial, las entregas o las tareas cambiaron durante el borrado; conserva sus registros para reintentar.",
            }, 409
        if ordered_urls or entries or deliveries:
            schedule_data_backup(application, "vaciado personal de archivos de nube desde Android")
        result = {"ok": True, "deleted_files": len(ordered_urls) + native_deleted,
                  "deleted_records": len(entries) + len(deliveries)}
        if remote_delete_skipped:
            result["remote_delete_skipped"] = remote_delete_skipped
        return result, 200

    manager: FairTaskQueue = application.bot_data["task_queue"]
    if action == "enqueue":
        try:
            url = validate_url_syntax(payload.get("url", ""))
        except (AttributeError, TypeError, ValueError):
            return {"ok": False, "error": "invalid_url",
                    "message": "Pega un enlace HTTP/HTTPS válido."}, 400
        target_number = get_user_todus_number(user_id)
        if not target_number:
            return {"ok": False, "error": "todus_number_required",
                    "message": "Configura primero tu número en el bot con /todus <tu número>."}, 409
        if not (is_owner(user_id) or get_user_plan(user_id) == "premium"):
            remaining = get_remaining_quota(user_id)
            if remaining <= 0:
                return {"ok": False, "error": "quota_exhausted",
                        "message": quota_exhausted_text(user_id)}, 429
        queue_limit = get_user_queue_limit(user_id)
        try:
            status_message = await application.bot.send_message(
                chat_id=user_id,
                text=card("⏳ en cola", ["Solicitud desde Tod4S3 Sync", "Esperando turno..."]),
            )
        except Exception:
            return {"ok": False, "error": "bot_chat_unavailable",
                    "message": "Abre el chat privado del bot y vuelve a intentarlo."}, 409
        job = TransferTask(
            user_id=user_id, chat_id=user_id, source_kind="url", source_message=None,
            status_message=status_message, source_url=url,
            delivery_mode="todus", display_name="Tod4S3 Sync",
            submission_source="android_app",
            priority=int(get_plan_info(get_user_plan(user_id)).get("rank", 0)),
        )
        try:
            accepted = await manager.enqueue(job, queue_limit)
        except Exception:
            try:
                await status_message.delete()
            except Exception:
                pass
            log.exception("No se pudo encolar una URL enviada desde Android user=%s", user_id)
            return {"ok": False, "error": "queue_unavailable"}, 503
        if not accepted:
            await status_message.edit_text(card("🚫 cupo completo", [
                f"Tu plan permite {queue_limit} tareas en cola.",
                "Espera a que termine una y vuelve a intentarlo.",
            ]))
            return {"ok": False, "error": "queue_limit",
                    "message": f"Tu plan permite {queue_limit} tareas en cola."}, 429
        ensure_task_workers(application)
        await _edit_task_status(job, card("⏳ en cola", ["Solicitud desde Tod4S3 Sync", "Esperando turno..."]))
        return {"ok": True, "task_id": job.task_id, "state": job.state}, 202

    if action == "list":
        async with manager.lock:
            jobs = [
                job for job in manager.jobs.values()
                if job.user_id == user_id and job.submission_source == "android_app"
            ]
            jobs.sort(key=lambda job: job.created_at, reverse=True)
            rows = [{
                "task_id": job.task_id,
                "state": job.state,
                "filename": (job.filename or "").replace("\n", " ")[:180],
                "size": max(0, int(job.size or 0)),
                "created_at": int(job.created_at),
                "error": "La tarea falló; puedes volver a enviarla." if job.state == "error" else "",
            } for job in jobs[:30]]
        return {"ok": True, "tasks": rows}, 200

    if action == "cancel":
        task_id = payload.get("task_id", "")
        async with manager.lock:
            candidate = manager.jobs.get(task_id)
            if (candidate is None or candidate.user_id != user_id
                    or candidate.submission_source != "android_app"):
                return {"ok": False, "error": "task_not_found"}, 404
        job = await manager.cancel(task_id, user_id)
        if job is None:
            return {"ok": False, "error": "task_not_found"}, 404
        if job.state == "paused":
            await _edit_task_status(job, task_detail_text(job))
        return {"ok": True, "task_id": job.task_id, "state": job.state}, 200

    return {"ok": False, "error": "invalid_action"}, 400


def main() -> None:
    try:
        from web_store import start_store_server
        start_store_server(
            profile_checker=sync_app_profile,
            profile_photo_checker=sync_app_profile_photo,
            store_catalog=store_catalog,
            store_app_catalog=store_app_catalog,
            store_balance=get_user_balance,
            store_cash_order=store_create_catalog_cash_order,
            store_redeem=store_redeem_catalog_with_balance,
            store_orders=store_orders_for_user,
            store_order=store_order_for_user,
        )
    except Exception:
        log.exception("No se pudo iniciar la tienda web de Railway")
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or TELEGRAM_BOT_TOKEN.strip()
    if not token:
        raise RuntimeError("Falta TELEGRAM_BOT_TOKEN en el entorno o archivo")
    # Este servicio ejecuta únicamente el bot principal de Todus.
    # El bot de IA se ejecuta en su propio repositorio/servicio.
    temp_dir = os.getenv("TMPDIR", "/tmp").strip() or "/tmp"
    Path(temp_dir).mkdir(parents=True, exist_ok=True)

    api_base = os.getenv("TELEGRAM_API_BASE_URL", "").strip().rstrip("/")
    file_base = os.getenv("TELEGRAM_FILE_BASE_URL", "").strip().rstrip("/")
    if bool(api_base) != bool(file_base):
        raise RuntimeError("Configura juntos TELEGRAM_API_BASE_URL y TELEGRAM_FILE_BASE_URL")

    # ⚡ Habilitar HTML y reutilizar conexiones para responder con menos espera.
    defaults = Defaults(parse_mode=ParseMode.HTML)
    builder = (
        Application.builder()
        .token(token)
        .defaults(defaults)
        .connection_pool_size(32)
        .pool_timeout(10)
        .get_updates_connection_pool_size(4)
        .get_updates_pool_timeout(10)
        .connect_timeout(15)
        .read_timeout(30)
        .write_timeout(60)
        .media_write_timeout(120)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
    )
    if api_base:
        builder = builder.base_url(api_base).base_file_url(file_base)
    application = builder.build()
    application.bot_data.update({
        "mtproto_client": None,
        "local_bot_api": bool(api_base),
        "owner_id": parse_owner_id(),
        "allowed_users": parse_allowed_users(),
        "task_queue": FairTaskQueue(),
        # Tres transferencias paralelas mejoran el tiempo de espera sin saturar Railway.
        # Se puede ajustar desde MAX_CONCURRENT_UPLOADS si el servidor tiene otros límites.
        "task_worker_count": env_int("MAX_CONCURRENT_UPLOADS", 3),
        "per_user_task_limit": env_int("MAX_PENDING_PER_USER", 25),
    })
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("descargas", downloads_command))
    application.add_handler(CommandHandler("ayuda", help_command))
    application.add_handler(CommandHandler("cola", queue_command))
    application.add_handler(CommandHandler("historial", history_command))
    application.add_handler(CommandHandler("micuota", my_quota_command))
    application.add_handler(CommandHandler("id", id_command))
    application.add_handler(CommandHandler("todus", todus_command))
    application.add_handler(CommandHandler("app", app_command))
    application.add_handler(CommandHandler("apk", apk_command))
    application.add_handler(CommandHandler("actualizacion", apk_command))
    application.add_handler(CommandHandler("actualiza", apk_command))
    application.add_handler(CommandHandler("top", top_command))
    application.add_handler(CommandHandler("promo", promo_command))
    application.add_handler(CommandHandler("backup", backup_command))
    application.add_handler(CommandHandler("jkadmin", jkadmin_command))
    application.add_handler(CommandHandler("adminapp", admin_app_command))
    application.add_handler(CommandHandler("canal_agregar", add_broadcast_channel_command))
    application.add_handler(CommandHandler("canal_quitar", remove_broadcast_channel_command))
    application.add_handler(CommandHandler("canales", list_broadcast_channels_command))
    application.add_handler(CommandHandler("crear_ia", create_ai_account_command))
    application.add_handler(CommandHandler("desactivar_ia", deactivate_ai_account_command))
    application.add_handler(CommandHandler("liberar_ia", release_ai_device_command))
    application.add_handler(CommandHandler("reply", owner_reply_command))
    application.add_handler(ChatMemberHandler(on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))
    application.add_handler(CallbackQueryHandler(button_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_app_support_keywords), group=-1)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    media_filters = (
        filters.Document.ALL | filters.VIDEO | filters.AUDIO
        | filters.PHOTO | filters.ANIMATION | filters.VIDEO_NOTE | filters.VOICE
    )
    application.add_handler(MessageHandler(media_filters, handle_media))
    log.info("JK bot completamente inicializado y listo")
    application.run_polling(drop_pending_updates=False, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
