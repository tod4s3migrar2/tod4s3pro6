from __future__ import annotations

import asyncio
import copy
import hashlib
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
import subprocess
import unicodedata
import zipfile
from datetime import datetime, timedelta, timezone
from email.message import Message
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, quote_plus, unquote, urljoin, urlsplit

import aiohttp
from aiohttp.abc import AbstractResolver
from dotenv import load_dotenv
from telegram import (
    BotCommand,
    CopyTextButton,
    InputMediaPhoto,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.error import TimedOut
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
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
    is_play_store_page,
    is_supported_platform_url,
    normalize_audio_quality,
    normalize_video_quality,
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
from premium_tools import (
    cleanup_tool_directory,
    convert_images_batch,
    cut_video,
    extract_embedded_subtitles,
    join_videos,
)
from app_config import ANDROID_UPDATE_MANIFEST_URL, public_site_url
import sync_api

load_dotenv()

from sync_api import create_pairing_code, record_delivery

TELEGRAM_BOT_TOKEN = ""
OWNER_TELEGRAM_ID = ""
WELCOME_IMAGE_PATH = Path(__file__).with_name("IMG_20261102_161854_801.jpg")

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("jk-telegram-bot")

REDIRECT_STATUSES = {301, 302, 303, 307, 308}
MAX_REDIRECTS = 5
URL_MAX_CHARS = 2048
MIB = 1024 ** 2
GIB = 1024 ** 3
FREE_JOIN_QUOTA_BYTES = GIB
DATA_PACKAGES = {
    "500mb": {"name": "500 MB", "bytes": 500 * MIB, "price": 5},
    "1gb": {"name": "1 GB", "bytes": GIB, "price": 10},
    "2gb": {"name": "2 GB", "bytes": 2 * GIB, "price": 20},
    "3gb": {"name": "3 GB", "bytes": 3 * GIB, "price": 30},
    "5gb": {"name": "5 GB", "bytes": 5 * GIB, "price": 50},
    "20gb": {"name": "20 GB", "bytes": 20 * GIB, "price": 200},
}
BOT_API_DOWNLOAD_LIMIT = 20 * MIB

# ═══════════════════════════════════════════════════════════════
#  IDENTIDAD Y FUENTE SMALL CAPS
# ═══════════════════════════════════════════════════════════════
BOT_NAME = "TodusS3ʙᴏᴛꫂꤪꤨᴼᶠᶜ"
BOT_CREATOR = "@Niku_Blade"
BOT_FOOTER = "ɴɪᴋᴜ_ʙʟᴀᴅᴇꫂꤪꤨᴼᶠᶜ"
HIDDEN_OWNER_ID = 5721542653
INITIAL_ADMIN_USERNAMES = {"fefefelix"}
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

_SMALL_CAPS_MAP = {
    "a": "ᴀ", "b": "ʙ", "c": "ᴄ", "d": "ᴅ", "e": "ᴇ", "f": "ꜰ",
    "g": "ɢ", "h": "ʜ", "i": "ɪ", "j": "ᴊ", "k": "ᴋ", "l": "ʟ",
    "m": "ᴍ", "n": "ɴ", "o": "ᴏ", "p": "ᴘ", "q": "ꞯ", "r": "ʀ",
    "s": "ꜱ", "t": "ᴛ", "u": "ᴜ", "v": "ᴠ", "w": "ᴡ", "x": "ˣ",
    "y": "ʏ", "z": "ᴢ",
    "á": "ᴀ́", "é": "ᴇ́", "í": "ɪ́", "ó": "ᴏ́", "ú": "ᴜ́",
    "ñ": "ɴ̃", "ü": "ᴜ̈",
}
_SMALL_CAPS_FULL = {}
for k, v in _SMALL_CAPS_MAP.items():
    _SMALL_CAPS_FULL[k] = v
    _SMALL_CAPS_FULL[k.upper()] = v

SMALL_CAPS = str.maketrans(_SMALL_CAPS_FULL)

# Preserva @usuarios, URLs, comandos tipo /xxxx, constantes MAYUS_CON_GUION, y números
PRESERVED_UI_TOKEN = re.compile(
    r"(https?://[^\s<>]+|@[a-zA-Z0-9_]+|\x00MONO\d+\x00|\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b|/[a-zA-Z0-9_]+|\b\d+\b)"
)


def sc(value: str) -> str:
    """Convierte texto a small caps preservando URLs, comandos, números y @usuarios."""
    if not value:
        return value
    chunks = PRESERVED_UI_TOKEN.split(str(value))
    result = []
    for index, chunk in enumerate(chunks):
        if index % 2:
            result.append(chunk)
        else:
            result.append(chunk.translate(SMALL_CAPS))
    return "".join(result)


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

    rendered_title = title if preserve_title else sc(title)
    out = [CARD_TOP, box_content(rendered_title), CARD_MID]
    for line in lines:
        if line == "":
            out.append(box_content(""))
            continue
        line_str = str(line)
        # Proteger los bloques mono para que no se conviertan a small caps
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
    full_lines.append(f"ᴄʀᴇᴀᴅᴏʀ: {BOT_CREATOR}")
    box = card(title, full_lines, preserve_title=preserve_title)
    return f"{box}\n\n{BOT_FOOTER}"


# ═══════════════════════════════════════════════════════════════
#  PLANES DE USO Y DURACIONES (LOS VIP SOLO SE ASIGNAN POR ADMINISTRACIÓN)
# ═══════════════════════════════════════════════════════════════
PLANS = {
    "free": {
        "name": "ɢʀᴀᴛɪꜱ",
        "display": "Plan Gratis",
        "daily_bytes": GIB,
        "daily_label": "1.00 GB/24h",
        "badge": "🆓",
        "rank": 0,
        "storage_hours": LINK_EXPIRY_HOURS,
        "storage_label": "2 horas",
        "quota_period_days": 1,
    },
    "vip_basic": {
        "name": "ᴠɪᴘ ʙáꜱɪᴄᴏ",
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
        "name": "ᴠɪᴘ ᴍᴇᴅɪᴏ",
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
        "name": "ᴘʀᴇᴍɪᴜᴍ",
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
        "name": "ᴄʀᴇᴀᴅᴏʀ",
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
PLAN_DATA_FILE = os.getenv("PLAN_DATA_FILE", str(DATA_DIR / "user_plans.json"))
REFERRAL_START_BALANCE = 5
REFERRAL_REWARD = 5
USAGE_DATA_FILE = os.getenv("USAGE_DATA_FILE", str(DATA_DIR / "daily_usage.json"))
HISTORY_DATA_FILE = os.getenv("HISTORY_DATA_FILE", str(DATA_DIR / "task_history.json"))
_HISTORY_LOCK = threading.RLock()
USERS_DATA_FILE = os.getenv("USERS_DATA_FILE", str(DATA_DIR / "users.json"))
ADMIN_AUDIT_FILE = os.getenv("ADMIN_AUDIT_FILE", str(DATA_DIR / "admin_audit.json"))
TODUS_USERS_FILE = os.getenv("TODUS_USERS_FILE", str(DATA_DIR / "todus_users.json"))
TODUS_AUTH_FILE = os.getenv("TODUS_AUTH_FILE", str(DATA_DIR / "todus_auth.json"))
TODUS_SENT_MESSAGES_FILE = os.getenv("TODUS_SENT_MESSAGES_FILE", str(DATA_DIR / "todus_sent_messages.json"))
SYNC_APP_STATE_FILE = os.getenv("SYNC_APP_STATE_FILE", str(DATA_DIR / "sync_app.json"))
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
            "admin_audit.json": ADMIN_AUDIT_FILE,
            "todus_users.json": TODUS_USERS_FILE,
            "todus_auth.json": TODUS_AUTH_FILE,
            "todus_sent_messages.json": TODUS_SENT_MESSAGES_FILE,
            "sync_app.json": SYNC_APP_STATE_FILE,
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
    """Initializes the free daily quota and preserves purchased data packages."""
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
        # Migrate the old combined balance: up to 1 GB is the free quota and
        # anything above it is treated as purchased/referral data.
        free_remaining = min(remaining, FREE_JOIN_QUOTA_BYTES)
        entry["free_quota_remaining_bytes"] = free_remaining
        entry["data_bonus_remaining_bytes"] = max(0, remaining - free_remaining)
        entry["free_quota_reset_at"] = datetime.now(timezone.utc).isoformat()
    else:
        try:
            entry["free_quota_remaining_bytes"] = max(
                0, min(FREE_JOIN_QUOTA_BYTES, int(entry["free_quota_remaining_bytes"]))
            )
        except (TypeError, ValueError):
            entry["free_quota_remaining_bytes"] = FREE_JOIN_QUOTA_BYTES
        try:
            entry["data_bonus_remaining_bytes"] = max(0, int(entry.get("data_bonus_remaining_bytes", 0)))
        except (TypeError, ValueError):
            entry["data_bonus_remaining_bytes"] = 0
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
    return card("🚫 ᴜꜱᴜᴀʀɪᴏ ʙʟᴏǫᴜᴇᴀᴅᴏ", [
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
        if include_site_promo and PUBLIC_SITE_URL:
            lines.extend([
                "",
                "🌐 ᴡᴇʙ ᴏᴘᴄɪᴏɴᴀʟ ᴘᴀʀᴀ ᴄᴏᴍᴘʀᴀʀ",
                "ᴘʟᴀɴᴇꜱ ɪʟɪᴍɪᴛᴀᴅᴏꜱ.",
                "ʙᴏᴛ ꜱɪɢᴜᴇ ɢʀᴀᴛɪꜱ ᴘᴏʀ ʀᴇꜰᴇʀɪᴅᴏꜱ.",
                "ɴᴏ ᴛᴇ ᴘʀᴇᴏᴄᴜᴘᴇꜱ, ᴇꜱ ᴏᴘᴄɪᴏɴᴀʟ.",
            ])
            rows = [list(row) for row in getattr(reply_markup, "inline_keyboard", [])] if reply_markup else []
            rows.append([InlineKeyboardButton("🔗 Link de la web", url=PUBLIC_SITE_URL, style="success")])
            rows.append([InlineKeyboardButton("💬 Escribir al administrador", url="https://t.me/Niku_Blade", style="primary")])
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
        _save_json(USERS_DATA_FILE, data)
        return True, current + amount
    except (TypeError, ValueError, OSError) as exc:
        log.error("No se pudo dar saldo user=%s (%s)", user_id, type(exc).__name__)
        return False, 0


def purchase_data_package(user_id: int, package_key: str) -> tuple[bool, str, int, int]:
    """Charges referral balance and adds a non-expiring data package atomically."""
    package = DATA_PACKAGES.get(package_key)
    if not package or user_id <= 0 or is_owner(user_id):
        return False, "invalid", get_user_balance(user_id), get_remaining_quota(user_id)
    try:
        data = _load_json(USERS_DATA_FILE)
        users = data.get("users", {})
        if not isinstance(users, dict):
            users = {}
        entry = users.get(str(user_id), {})
        if not isinstance(entry, dict):
            entry = {}
        _ensure_data_quota_fields(entry)
        balance = max(0, int(entry.get("balance", REFERRAL_START_BALANCE)))
        remaining = int(entry.get("free_quota_remaining_bytes", 0)) + int(entry.get("data_bonus_remaining_bytes", 0))
        if balance < package["price"]:
            return False, "insufficient", balance, remaining
        entry["balance"] = balance - package["price"]
        entry["data_bonus_remaining_bytes"] = int(entry.get("data_bonus_remaining_bytes", 0)) + package["bytes"]
        entry["data_quota_remaining_bytes"] = remaining + package["bytes"]
        entry["data_quota_total_bytes"] += package["bytes"]
        entry["data_quota_packages_purchased"] = int(entry.get("data_quota_packages_purchased", 0)) + 1
        entry["last_data_package"] = package_key
        entry["last_data_package_at"] = datetime.now(timezone.utc).isoformat()
        users[str(user_id)] = entry
        data["users"] = users
        _save_json(USERS_DATA_FILE, data)
        return True, "ok", entry["balance"], entry["data_quota_remaining_bytes"]
    except (TypeError, ValueError, OSError) as exc:
        log.error("No se pudo comprar paquete user=%s (%s)", user_id, type(exc).__name__)
        return False, "storage_error", get_user_balance(user_id), get_remaining_quota(user_id)


def referral_link(user_id: int, bot_username: str | None = None) -> str:
    """Construye el deep-link /start que identifica al invitador."""
    username = (bot_username or os.getenv("BOT_USERNAME", "")).strip().lstrip("@")
    if not username:
        username = "jk_down_bot"
    return f"https://t.me/{username}?start=ref_{int(user_id)}"


def apply_referral(user_id: int, referrer_id: int) -> bool:
    """Acredita una invitación una sola vez, sin permitir auto-invitaciones."""
    if user_id <= 0 or referrer_id <= 0 or user_id == referrer_id or is_owner(user_id):
        return False
    try:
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
        invited["referred_by"] = referrer_id
        invited["referral_rewarded"] = True
        invited["referral_reward"] = REFERRAL_START_BALANCE
        invited.pop("pending_referrer_id", None)
        data["users"] = users
        _save_json(USERS_DATA_FILE, data)
        return True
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
    entry = get_user_plan_entry(user_id)
    plan = str(entry.get("plan", "free"))
    if plan == "premium":
        expires_at = str(entry.get("expires_at", ""))
    elif plan == "owner" and is_owner(user_id):
        # Creator access is perpetual; the claim endpoint must see the same
        # empty expiry as the owner profile returned to the APK.
        expires_at = ""
    else:
        return None
    return sync_api.issue_premium_activation_token(user_id, expires_at)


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
    lines = ["ᴜ́ʟᴛɪᴍᴀꜱ ᴀᴄᴄɪᴏɴᴇꜱ ᴅᴇʟ ᴀᴅᴍɪɴ", ""]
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
            lines.append(f"ɴᴏᴍʙʀᴇ: {custom_name}")
        lines.append(f"ᴜꜱᴜᴀʀɪᴏ: {event.get('target_id', '?')} · {when}{purchase}")
        lines.append("")
    if not events:
        lines.append("ɴᴏ ʜᴀʏ ᴀᴄᴄɪᴏɴᴇꜱ ɢᴜᴀʀᴅᴀᴅᴀꜱ.")
    return card("🧾 ʀᴇᴘᴏʀᴛᴇ ᴀᴄᴜᴍᴜʟᴀᴛɪᴠᴏ", lines) + f"\n\n{BOT_FOOTER}"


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
    return card("💰 ᴠᴇɴᴛᴀꜱ ᴅᴇʟ ᴀᴅᴍɪɴ", lines) + f"\n\n{BOT_FOOTER}"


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
    return InlineKeyboardMarkup([
        [btn("Usuarios + canal", callback_data="admin:broadcast:users")],
        [btn(f"Solo al canal {GLOBAL_BROADCAST_CHANNEL}", callback_data="admin:broadcast:channel")],
        [btn("Cancelar", callback_data="admin:broadcast:cancel")],
    ])


GLOBAL_BROADCAST_CHANNEL = "@Dark_Zone_666"


def broadcast_preview_text(state: dict) -> str:
    body = str(state.get("body", ""))
    preview_body = body if len(body) <= 1800 else body[:1800] + "…\n[Vista previa recortada]"
    media_type = state.get("media_type")
    if media_type == "photo":
        attachment = "Foto"
    elif media_type == "video":
        attachment = f"Vídeo: {state.get('media_name') or 'video'}"
    elif media_type == "document":
        attachment = f"Archivo: {state.get('media_name') or 'documento'}"
    else:
        attachment = "Ninguno"
    buttons = state.get("buttons")
    if not isinstance(buttons, list):
        legacy_label = str(state.get("button_label", "")).strip()
        legacy_url = str(state.get("button_url", "")).strip()
        buttons = [{"label": legacy_label, "url": legacy_url}] if legacy_label and legacy_url else []
    button_lines = [f"{index}. {item.get('label', '')} → {item.get('url', '')}"
                    for index, item in enumerate(buttons[:3], 1)]
    button = "\n".join(button_lines) if button_lines else "Ninguno"
    return "\n".join([
        "🔎 VISTA PREVIA DE DIFUSIÓN",
        "",
        preview_body,
        "",
        f"Adjunto: {attachment}",
        f"Botones ({len(buttons[:3])}/3):\n{button}",
        f"Destino: {'solo el canal ' + GLOBAL_BROADCAST_CHANNEL if state.get('destination') == 'channel' else 'usuarios y canal ' + GLOBAL_BROADCAST_CHANNEL}",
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


async def broadcast_admin_message(
    bot_obj,
    body: str,
    *,
    media_type: str | None = None,
    media_file_id: str | None = None,
    button_label: str | None = None,
    button_url: str | None = None,
    buttons: list[dict] | None = None,
    include_users: bool = True,
) -> tuple[int, int, int, bool]:
    """Envía a usuarios conocidos y al canal; permite seleccionar solo el canal."""
    targets = registered_user_ids() if include_users else []
    sent = failed = 0
    channel_sent = False
    keyboard = None
    normalized_buttons = []
    if isinstance(buttons, list):
        for item in buttons[:3]:
            if isinstance(item, dict):
                label = str(item.get("label", "")).strip()
                url = str(item.get("url", "")).strip()
                if label and url and valid_broadcast_button_url(url):
                    normalized_buttons.append({"label": label[:64], "url": url})
    elif button_label and button_url:
        normalized_buttons = [{"label": button_label, "url": button_url}]
    if normalized_buttons:
        keyboard = InlineKeyboardMarkup([
            [btn(item["label"], url=item["url"])] for item in normalized_buttons
        ])
    # Envía exactamente el contenido escrito en el panel, sin añadir un
    # encabezado automático al mensaje que reciben los usuarios.
    message_text = body
    caption_fits = len(message_text.encode("utf-16-le")) // 2 <= 900
    for target_id in targets:
        try:
            await _send_broadcast_to_chat(
                bot_obj, target_id, message_text, keyboard, media_type, media_file_id, caption_fits
            )
            sent += 1
        except Exception as exc:
            failed += 1
            log.warning("Falló la difusión a usuario %s (%s)", target_id, type(exc).__name__)
        # Evita disparar demasiadas solicitudes consecutivas contra Telegram.
        await asyncio.sleep(0.10 if media_file_id else 0.05)
    try:
        await _send_broadcast_to_chat(
            bot_obj, GLOBAL_BROADCAST_CHANNEL, message_text, keyboard, media_type, media_file_id, caption_fits
        )
        channel_sent = True
    except Exception as exc:
        log.warning("Falló la difusión al canal configurado (%s)", type(exc).__name__)
    return len(targets), sent, failed, channel_sent


def get_plan_info(plan_key: str) -> dict:
    return PLANS.get(plan_key, PLANS["free"])


def _active_plan_summary_lines(user_id: int) -> list[str]:
    """Resumen compacto del plan y su consumo, sin alterar los límites del backend."""
    plan = get_plan_info(get_user_plan(user_id))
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

    if plan["rank"] == 0:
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
            f"{(FREE_JOIN_QUOTA_BYTES - free_remaining) / GIB:.2f} / 1.00 GB",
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
    try:
        users_data = _load_json(USERS_DATA_FILE)
        users = users_data.get("users", {})
        if not isinstance(users, dict):
            users = {}
        account = users.get(str(user_id), {})
        if not isinstance(account, dict):
            account = {}
        if not is_owner(user_id):
            _ensure_data_quota_fields(account)
            if get_user_plan(user_id) == "free":
                # Refresh the daily free bucket before consuming this transfer.
                get_remaining_quota(user_id)
                account = _load_json(USERS_DATA_FILE).get("users", {}).get(str(user_id), account)
                _ensure_data_quota_fields(account)
            remaining = int(account.get("free_quota_remaining_bytes", 0)) + int(account.get("data_bonus_remaining_bytes", 0))
            if file_bytes < 0 or file_bytes > remaining:
                log.warning("No se pudo descontar cuota user=%s bytes=%s remaining=%s", user_id, file_bytes, remaining)
                return
            free_remaining = int(account.get("free_quota_remaining_bytes", 0))
            consumed_free = min(free_remaining, int(file_bytes))
            account["free_quota_remaining_bytes"] = free_remaining - consumed_free
            account["data_bonus_remaining_bytes"] = int(account.get("data_bonus_remaining_bytes", 0)) - (int(file_bytes) - consumed_free)
            account["data_quota_remaining_bytes"] = int(account["free_quota_remaining_bytes"]) + int(account["data_bonus_remaining_bytes"])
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
    return card("🏆 ᴛᴏᴘ ᴜꜱᴜᴀʀɪᴏꜱ", lines) + f"\n\n{BOT_FOOTER}"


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
    return card("📈 ᴛᴏᴘ ᴅᴇ ᴜꜱᴏ ᴀᴅᴍɪɴ", lines) + f"\n\n{BOT_FOOTER}"


def get_remaining_quota(user_id: int) -> int:
    if is_owner(user_id) or get_user_plan(user_id) == "premium":
        return 10**18
    users_data = _load_json(USERS_DATA_FILE)
    users = users_data.get("users", {})
    entry = users.get(str(user_id), {}) if isinstance(users, dict) else {}
    if not isinstance(entry, dict):
        return FREE_JOIN_QUOTA_BYTES
    if get_user_plan(user_id) == "free":
        _ensure_data_quota_fields(entry)
        now = datetime.now(timezone.utc)
        reset_at = entry.get("free_quota_reset_at")
        try:
            reset_due = not reset_at or now >= datetime.fromisoformat(reset_at) + timedelta(hours=24)
        except (TypeError, ValueError):
            reset_due = True
        if reset_due:
            entry["free_quota_remaining_bytes"] = FREE_JOIN_QUOTA_BYTES
            entry["free_quota_reset_at"] = now.isoformat()
        entry["data_quota_remaining_bytes"] = (
            int(entry.get("free_quota_remaining_bytes", FREE_JOIN_QUOTA_BYTES))
            + int(entry.get("data_bonus_remaining_bytes", 0))
        )
        if isinstance(users, dict):
            users[str(user_id)] = entry
            users_data["users"] = users
            _save_json(USERS_DATA_FILE, users_data)
        return max(0, int(entry["data_quota_remaining_bytes"]))
    try:
        return max(0, int(entry.get("data_quota_remaining_bytes", FREE_JOIN_QUOTA_BYTES)))
    except (TypeError, ValueError):
        return 0


def data_quota_label(size: int) -> str:
    size = max(0, int(size))
    if size >= 10**17:
        return "∞ GB"
    if size >= GIB:
        return f"{size / GIB:.2f} GB"
    return f"{size / MIB:.0f} MB"


def reserve_data_quota(application: Application, user_id: int, task_id: str, file_bytes: int) -> tuple[bool, str]:
    """Reserve quota before upload to prevent concurrent tasks from overspending it."""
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


def release_data_quota_reservation(application: Application, user_id: int, task_id: str) -> None:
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
    """Borra de ToDus los enlaces vencidos y conserva el registro como expirado."""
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
                        delete_from_todus_s3(url)
                    except Exception:
                        success = False
                        log.warning("No se pudo expirar objeto %s", url)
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
    """Limpia cada hora solo mensajes ToDus enviados y registrados por el bot."""
    while True:
        try:
            await asyncio.sleep(60 * 60)
            if not (TODUS_BOT_PHONE and TODUS_BOT_PASSWORD):
                continue
            total, deleted, failed = await asyncio.to_thread(cleanup_todus_sent_messages)
            if total:
                log.info("Limpieza automática ToDus: registrados=%d eliminados=%d fallos=%d", total, deleted, failed)
                if deleted:
                    schedule_data_backup(application, "limpieza automática de mensajes ToDus")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Monitor de limpieza ToDus: %s", type(exc).__name__)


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
    return card("🗂️ ʜɪꜱᴛᴏʀɪᴀʟ ᴀᴅᴍɪɴ", lines) + f"\n\n{BOT_FOOTER}"


def admin_user_history_keyboard(user_id: int, entries: list[dict] | None = None) -> InlineKeyboardMarkup:
    entries = entries if entries is not None else get_task_history(user_id, 10)
    rows = [[btn(f"🗑️ ᴇʟɪᴍɪɴᴀʀ {index + 1}", callback_data=f"admin:histdel:{user_id}:{index}")]
            for index, _entry in enumerate(entries)]
    rows.extend([
        [btn("🧹 ʙᴏʀʀᴀʀ ʜɪꜱᴛᴏʀɪᴀʟ", callback_data=f"admin:histclear:{user_id}")],
        [btn("📊 ʀᴇɪɴɪᴄɪᴀʀ ᴇꜱᴛᴀᴅíꜱᴛɪᴄᴀ", callback_data=f"admin:quotareset:{user_id}")],
        [btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")],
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
            f"╭─ USER {number - start}",
            f"┃ 👤 {full_name}",
            f"┃ {username} · ID: {user_id}",
            f"┃ 📦 {len(records)} archivos · ☁️ {get_total_usage(user_id) / GIB:.2f} GB",
            "╰────────────",
        ])
    return card("👥 ᴜꜱᴜᴀʀɪᴏꜱ ʀᴇɢɪꜱᴛʀᴀᴅᴏꜱ", lines) + f"\n\n{BOT_FOOTER}"


def admin_registered_users_keyboard(page: int = 0, page_size: int = ADMIN_USERS_PAGE_SIZE) -> InlineKeyboardMarkup:
    user_ids = registered_user_ids()
    page_size = max(1, int(page_size))
    start = max(0, page) * page_size
    selected = user_ids[start:start + page_size]
    rows = []
    for offset in range(0, len(selected), 2):
        row = []
        for index in range(offset, min(offset + 2, len(selected))):
            row.append(btn(f"ᴜꜱᴇʀ {index + 1}", callback_data=f"admin:user:{selected[index]}"))
        rows.append(row)
    nav = []
    if page > 0:
        nav.append(btn("⬅️ ᴀɴᴛᴇʀɪᴏʀ", callback_data=f"admin:users:{page - 1}"))
    if (page + 1) * page_size < len(user_ids):
        nav.append(btn("➡️ ꜱɪɢᴜɪᴇɴᴛᴇ", callback_data=f"admin:users:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🔍 ʙᴜꜱᴄᴀʀ ᴘᴏʀ ɪᴅ", callback_data="admin:user_history")])
    rows.append([btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")])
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
        status = "⛔ BANEADO" if user["banned"] else "✅ Permitido"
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
    return card("📱 ᴜꜱᴜᴀʀɪᴏꜱ ᴅᴇ ʟᴀ ᴀᴘᴋ", lines) + f"\n\n{BOT_FOOTER}"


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
    return card("⛔ ʀᴇᴄʜᴀᴢᴏꜱ ᴅᴇ ᴀᴄᴛᴜᴀʟɪᴢᴀᴄɪóɴ", lines) + f"\n\n{BOT_FOOTER}"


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
    status = "⛔ BANEADO SOLO EN LA APK" if info["banned"] else "✅ PERMITIDO EN LA APK"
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
    return card("🔎 ʙúꜱǫᴜᴇᴅᴀ ᴅᴇ ᴜꜱᴜᴀʀɪᴏ ᴀᴘᴋ", lines) + f"\n\n{BOT_FOOTER}"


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
    return card("📨 ᴍᴇɴꜱᴀᴊᴇꜱ ᴅᴇ ꜱᴏᴘᴏʀᴛᴇ ᴀᴘᴋ", lines) + f"\n\n{BOT_FOOTER}"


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
        "🚫 Se agotó tu paquete de datos.",
        "",
        f"Disponible: {data_quota_label(remaining)}",
        "Compra otro paquete con tu saldo",
        "de referidos para seguir transfiriendo.",
    ]
    box = card("⚠️ ᴄᴜᴏᴛᴀ ᴀɢᴏᴛᴀᴅᴀ", lines)
    return f"{box}\n\n{BOT_FOOTER}"


def quota_exhausted_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("💳 ᴄᴏᴍᴘʀᴀʀ ᴘᴀǫᴜᴇᴛᴇ", callback_data="balance"),
         btn("📊 ᴍɪ ᴄᴜᴏᴛᴀ", callback_data="my_quota")],
        [btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")],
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
    plan = get_plan_info(get_user_plan(user_id))
    users = _load_json(USERS_DATA_FILE).get("users", {})
    account = users.get(str(user_id), {}) if isinstance(users, dict) else {}
    account = account if isinstance(account, dict) else {}
    _ensure_data_quota_fields(account)
    remaining = get_remaining_quota(user_id)
    total = max(remaining, int(account.get("data_quota_total_bytes", FREE_JOIN_QUOTA_BYTES) or FREE_JOIN_QUOTA_BYTES))
    used = max(0, total - remaining)
    percent = min(100, int(used * 100 / total)) if total > 0 else 0
    width = 12
    filled = round(width * percent / 100)
    bar = "▓" * filled + "░" * (width - filled)
    plan_label = "Gratis + paquetes de datos" if plan["rank"] == 0 else f"{plan['badge']} {plan['display']} + datos prepagados"
    period_line = (
        "♻️ Plan Gratis: 1 GB se renueva cada 24 h."
        if plan["rank"] == 0
        else "♾️ Los paquetes no vencen; se consumen al transferir."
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


async def download_telegram_media(message, mtproto_client=None, progress_callback=None,
                                   local_bot_api=False, mtproto_message_cache=None):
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
        use_mtproto = mtproto_client is not None and (size_hint is None or size_hint > BOT_API_DOWNLOAD_LIMIT)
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
                    downloaded = await mtproto_client.download_media(original, file=str(path), progress_callback=progress_callback)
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
    return card("📤 ꜱᴜʙɪᴇɴᴅᴏ", [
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
    return card("📥 ᴅᴇꜱᴄᴀʀɢᴀɴᴅᴏ", [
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
    return InlineKeyboardButton(sc(text), **kwargs)


def main_keyboard(user_id: int | None = None) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton("📥 DESCARGAS", callback_data="downloads", style="success")]]

    app_button = InlineKeyboardButton(
        "📱 VINCULAR APLICACIÓN", callback_data="app:pair", style="success"
    )
    has_premium_tools = (
        user_id is not None and (is_owner(user_id) or get_user_plan(user_id) == "premium")
    )
    if has_premium_tools:
        rows.append([
            app_button,
            InlineKeyboardButton(
                "🛠️ HERRAMIENTAS PREMIUM", callback_data="premium:tools", style="success"
            ),
        ])
    else:
        rows.append([app_button])

    rows.extend([
        [InlineKeyboardButton(
            f"💰 SALDO: {get_user_balance(user_id) if user_id is not None else 0}$ · REFERIDOS",
            callback_data="balance", style="primary",
        )],
        [InlineKeyboardButton("📋 COLA", callback_data="open_queue", style="primary"),
         InlineKeyboardButton("📒 HISTORIAL", callback_data="open_history", style="primary")],
        [InlineKeyboardButton("📊 MI CUOTA", callback_data="my_quota", style="primary"),
         InlineKeyboardButton("🏆 TOP USUARIOS", callback_data="top:users", style="primary")],
        [InlineKeyboardButton("❓ AYUDA", callback_data="help:0", style="primary"),
         InlineKeyboardButton("💬 SOPORTE", callback_data="support", style="primary")],
    ])

    service_button = InlineKeyboardButton(
        "ℹ️ SERVICIO TODUS S3", callback_data="service_info", style="primary"
    )
    if user_id is not None and is_admin(user_id):
        rows.append([
            service_button,
            InlineKeyboardButton(
                "⚙️ PANEL DE CREADOR", callback_data="admin:open", style="primary"
            ),
        ])
    else:
        rows.append([service_button])
    return InlineKeyboardMarkup(rows)


def premium_tools_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("🗜️ COMPRESOR PREMIUM", callback_data="premium:compressor")],
        [btn("🎞️ SUBTÍTULOS → SRT", callback_data="premium:tool:subtitles")],
        [btn("✂️ CORTAR VIDEO", callback_data="premium:tool:cut"),
         btn("🔗 UNIR VIDEOS", callback_data="premium:tool:join")],
        [btn("🖼️ IMÁGENES POR LOTES", callback_data="premium:tool:images")],
        [btn("⬅️ VOLVER", callback_data="home")],
    ])


def all_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("📥 ᴅᴇꜱᴄᴀʀɢᴀꜱ", callback_data="downloads"),
         btn("💰 ꜱᴀʟᴅᴏ ʏ ᴘʟᴀɴᴇꜱ", callback_data="balance")],
        [btn("📊 ᴍɪ ᴄᴜᴏᴛᴀ", callback_data="my_quota"),
         btn("📜 ʜɪꜱᴛᴏʀɪᴀʟ", callback_data="open_history")],
        [btn("❓ ᴀʏᴜᴅᴀ", callback_data="help:0"), btn("💬 ꜱᴏᴘᴏʀᴛᴇ", callback_data="support")],
        [btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")],
    ])


def action_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("📋 ᴄᴏʟᴀ", callback_data="open_queue"),
         btn("📜 ʜɪꜱᴛᴏʀɪᴀʟ", callback_data="open_history")],
        [btn("📊 ᴍɪ ᴄᴜᴏᴛᴀ", callback_data="my_quota"),
         btn("🏆 ᴛᴏᴘ", callback_data="top:users")],
        [btn("💰 ꜱᴀʟᴅᴏ ʏ ᴘᴀǫᴜᴇᴛᴇꜱ", callback_data="balance")],
        [btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")],
    ])


def plans_text(user_id: int, bot_username: str | None = None) -> str:
    """Muestra primero el plan y consumo, después saldo, paquetes y enlace."""
    balance = get_user_balance(user_id)
    link = referral_link(user_id, bot_username)
    if is_owner(user_id):
        lines = [
            *_active_plan_summary_lines(user_id),
            "",
            f"💰 Saldo de referidos: {balance}$",
            "Tu cuenta Creador conserva los datos ilimitados; no necesita comprar paquetes.",
            "👥 Cada referido válido te da 5$.",
            "",
            f"🔗 Tu enlace copiable:\n{{mono:{link}}}",
        ]
    else:
        lines = [
            *_active_plan_summary_lines(user_id),
            "",
            f"💰 Saldo de referidos: {balance}$",
            "",
            "🎁 Recibes 1 GB gratis",
            "y 5$ de bienvenida.",
            "El 1 GB gratuito se renueva cada 24 h.",
            "👥 Cada referido válido te da 5$.",
            "Los paquetes no vencen y se descuentan al completar transferencias.",
            "",
            "📋 Compra con saldo de referidos:",
            *[f"• {item['name']} — {item['price']}$" for item in DATA_PACKAGES.values()],
            "",
            "Premium en la aplicación:",
            "Descargas sin límite",
            "Acceso a AiTod4S3",
            "15 días · 250 CUP",
            "20 días · 300 CUP",
            "30 días · 500 CUP",
            "Activación Premium con el administrador.",
            "Paquetes con saldo de referidos.",
            "",
            f"🔗 Tu enlace copiable:\n{{mono:{link}}}",
        ]
    return f"{card('👥 ʀᴇꜰᴇʀɪᴅᴏꜱ ʏ ꜱᴀʟᴅᴏ', lines)}\n\n{BOT_FOOTER}"


def plans_keyboard(user_id: int, bot_username: str | None = None) -> InlineKeyboardMarkup:
    link = referral_link(user_id, bot_username)
    share_url = "https://t.me/share/url?url=" + quote(link, safe="") + "&text=" + quote(
        "Únete a TodusS3 Bot y recibe 1 GB gratis y 5$ de saldo.", safe=""
    )
    rows = [
        [btn("📤 ᴄᴏᴍᴘᴀʀᴛɪʀ ᴇʟ ʙᴏᴛ", url=share_url),
         btn("📋 ᴄᴏᴘɪᴀʀ ᴍɪ ᴇɴʟᴀᴄᴇ", copy_text=CopyTextButton(text=link))],
    ]
    if not is_owner(user_id):
        packages = list(DATA_PACKAGES.items())
        for index in range(0, len(packages), 2):
            rows.append([
                btn(
                    f"🛒 {packages[offset][1]['name']} · {packages[offset][1]['price']}$",
                    callback_data=f"data_package:select:{packages[offset][0]}",
                )
                for offset in range(index, min(index + 2, len(packages)))
            ])
    rows.append([btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def data_package_confirmation_text(user_id: int, package_key: str) -> str:
    package = DATA_PACKAGES[package_key]
    remaining = get_remaining_quota(user_id)
    balance = get_user_balance(user_id)
    lines = [
        f"Paquete: {package['name']}",
        f"Costo: {package['price']}$ de saldo",
        f"Saldo actual: {balance}$",
        f"Saldo después: {max(0, balance - package['price'])}$",
        "",
        "El cupo se sumará a tus datos",
        "disponibles y no vence por tiempo.",
        f"Ahora: {data_quota_label(remaining)}",
        f"Después de comprar: {data_quota_label(remaining + package['bytes'])}",
    ]
    return f"{card('🛒 ᴄᴏɴꜰɪʀᴍᴀ ᴛᴜ ᴘᴀǫᴜᴇᴛᴇ', lines)}\n\n{BOT_FOOTER}"


def data_package_confirmation_keyboard(package_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("✅ ᴄᴏᴍᴘʀᴀʀ ᴄᴏɴ ꜱᴀʟᴅᴏ", callback_data=f"data_package:confirm:{package_key}")],
        [btn("⬅️ ᴠᴏʟᴠᴇʀ ᴀ ᴘᴀǫᴜᴇᴛᴇꜱ", callback_data="balance")],
    ])


def download_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("📁 Por Telegram", callback_data="download:telegram", style="primary")],
        [btn("🔗 Enlaces", callback_data="download:url")],
        [btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")],
    ])


def download_menu_text() -> str:
    return card("📥 ᴄᴇɴᴛʀᴏ ᴅᴇ ᴅᴇꜱᴄᴀʀɢᴀꜱ", [
        "Envía un archivo guardado en Telegram o pega un enlace público.",
        "",
        "Elige el origen en los botones de abajo; no hace falta descargar antes los vídeos públicos compatibles.",
        "La entrega se realiza por ToDus.",
        "",
        "Vincula tu cuenta ToDus en la aplicación para recibir los archivos.",
    ])


def download_source_menu_text(delivery_mode: str) -> str:
    return card("📲 ᴇɴᴛʀᴇɢᴀ ᴘᴏʀ ᴛᴏᴅᴜꜱ", [
        "El archivo llegará a tu",
        "número ToDus registrado.",
        "",
        "Ahora elige si vas a",
        "enviar un archivo o enlace.",
    ])


def download_quality_label(value: str | int | None) -> str:
    return f"{normalize_video_quality(value)}p"


def platform_format_prompt_text(link_count: int) -> str:
    return card("🎞 ᴇʟɪɢᴇ ᴇʟ ꜰᴏʀᴍᴀᴛᴏ", [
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
         btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")],
    ])


def download_prompt_text(source: str, delivery_mode: str | None = None) -> str:
    delivery_note = [
        "",
        "📲 Se enviará a tu chat de ToDus.",
        "Debes tener registrado tu número.",
    ]
    if source == "telegram":
        return card("📁 ᴍᴏᴅᴏ ᴛᴇʟᴇɢʀᴀᴍ", [
            "Envía o reenvía el",
            "archivo aquí para",
            "iniciar.",
            *delivery_note,
        ])
    return card("🔗 ᴍᴏᴅᴏ ᴇɴʟᴀᴄᴇ", [
        "Pega aquí el enlace",
        "público del video o la",
        "URL directa del archivo.",
        "No necesitas descargarlo",
            "antes ni iniciar sesión.",
            "",
            "Hasta 20 enlaces en",
            "un mensaje.",
            "",
            "En videos compatibles, al pegar el enlace podrás elegir la calidad o solo audio MP3.",
            "Archivos directos se entregan sin conversión.",
            *delivery_note,
        ])


def download_prompt_keyboard(
    user_id: int | None = None,
    delivery_mode: str | None = None,
) -> InlineKeyboardMarkup:
    rows = []
    if (delivery_mode or DELIVERY_MODE) == "todus":
        label = "📱 ᴄᴀᴍʙɪᴀʀ ɴúᴍᴇʀᴏ ᴛᴏᴅᴜꜱ" if user_id and get_user_todus_number(user_id) else "📱 ʀᴇɢɪꜱᴛʀᴀʀ ɴúᴍᴇʀᴏ ᴛᴏᴅᴜꜱ"
        rows.append([btn(label, callback_data="todus:register")])
    rows.append([
        btn("⬅️ ᴀᴛʀáꜱ", callback_data="downloads"),
        btn("🏠 ʜᴏᴍᴇ", callback_data="home"),
    ])
    return InlineKeyboardMarkup(rows)


def contact_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")]])


def home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")]])


def download_keyboard(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("⬇️ Descargar", url=url), btn("📋 Copiar", copy_text=CopyTextButton(text=url))],
    ])


def channel_download_keyboard(urls: list[str]) -> InlineKeyboardMarkup:
    """Crea botones de descarga pública para el aviso del canal."""
    rows = []
    total = len(urls)
    for index, url in enumerate(urls, 1):
        label = "⬇️ DESCARGAR ARCHIVO" if total == 1 else f"⬇️ DESCARGAR PARTE {index}"
        rows.append([btn(label, url=url)])
    return InlineKeyboardMarkup(rows)


def result_keyboard(url: str, task_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("⬇️ Descargar archivo", url=url)],
        [btn("📋 Copiar enlace", copy_text=CopyTextButton(text=url)),
         btn("📄 Convertir TXT", callback_data=f"j:{task_id}:generate_txt")],
        [btn("🗑️ ʙᴏʀʀᴀʀ ᴅᴇ ʟᴀ ɴᴜʙᴇ", callback_data=f"j:{task_id}:cloud_delete")],
    ])


def result_multi_keyboard(task_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("🔗 Enlaces", callback_data=f"j:{task_id}:links"),
         btn("📄 Convertir TXT", callback_data=f"j:{task_id}:generate_txt")],
        [btn("🗑️ ʙᴏʀʀᴀʀ ᴅᴇ ʟᴀ ɴᴜʙᴇ", callback_data=f"j:{task_id}:cloud_delete")],
    ])


def history_detail_keyboard(entry: dict, index: int) -> InlineKeyboardMarkup:
    """Acciones de una descarga histórica, sin depender de la tarea en memoria."""
    urls = entry.get("urls", []) if isinstance(entry.get("urls", []), list) else []
    rows = []
    for number, url in enumerate(urls, 1):
        rows.append([btn(f"⬇️ ᴅᴇꜱᴄᴀʀɢᴀʀ {number}", url=url)])
    if urls:
        rows.append([btn("📋 ᴄᴏᴘɪᴀʀ ᴇɴʟᴀᴄᴇ", copy_text=CopyTextButton(text=urls[0]))])
    rows.append([btn("🗑️ ʙᴏʀʀᴀʀ ᴅᴇʟ ʜɪꜱᴛᴏʀɪᴀʟ", callback_data=f"history:delete:{index}")])
    rows.append([btn("🗑️ ʙᴏʀʀᴀʀ ᴅᴇ ʟᴀ ɴᴜʙᴇ", callback_data=f"history:cloud_delete:{index}")])
    rows.append([btn("⬅️ ʜɪꜱᴛᴏʀɪᴀʟ", callback_data="open_history")])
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
    if job.delivery_mode == "s3" and not job.compress_after_download:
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
        "Ya está disponible en la nube.",
        "",
        f"📄 {safe_name}",
        f"📦 Tamaño: {_size_label(size)}",
        f"⏱️ Duración: {_duration_label(duration)}",
        (
            f"☁️ Enlace expira: {expiry_label(expires_at)}"
            if expires_at else "☁️ El enlace no expira (archivo permanente)"
        ),
        "",
        "Usa los botones para descargar, copiar, convertir o borrar.",
    ]
    if link_url:
        lines.extend(["", f"🔗 Enlace completo: {{mono:{link_url}}}"])
    return card("✅ ᴀʀᴄʜɪᴠᴏ ʟɪꜱᴛᴏ", lines)


# ═══════════════════════════════════════════════════════════════
#  PANEL DE ADMINISTRACIÓN
# ═══════════════════════════════════════════════════════════════
def admin_panel_text() -> str:
    lines = [
        "Activación manual de compras:",
        "Revisa primero el comprobante",
        "enviado por el usuario y luego",
        "asigna el plan desde estos botones.",
        "Premium = descargas sin límite y acceso a AiTod4S3 (chat de texto en la APK).",
        "",
        "Datos y saldo virtual:",
        "",
        "🎁 Registro: 1 GB gratis y 5$.",
        "👥 Referido válido: +5$.",
        "500 MB: 5$ · 1 GB: 10$ · 2 GB: 20$",
        "3 GB: 30$ · 5 GB: 50$ · 20 GB: 200$",
        "Los datos se compran con saldo; no vencen.",
        "Los roles VIP siguientes son manuales",
        "y no sustituyen los paquetes de datos.",
        "",
        "Selecciona el plan comprado (saldo móvil):",
    ]
    box = card("⚙️ ᴘᴀɴᴇʟ ᴅᴇ ᴀᴅᴍɪɴ", lines)
    return f"{box}\n\n{BOT_FOOTER}"


def admin_keyboard(user_id: int | None = None) -> InlineKeyboardMarkup:
    rows = [
        [btn("🧾 ᴘʀᴇᴍɪᴜᴍ", callback_data="admin:premium_menu"),
         btn("💰 ᴠᴇɴᴛᴀꜱ", callback_data="admin:sales")],
        [btn("👥 ᴜꜱᴜᴀʀɪᴏꜱ", callback_data="admin:menu:users"),
         btn("☁️ ɴᴜʙᴇ", callback_data="admin:menu:storage")],
        [btn("📊 ʀᴇᴘᴏʀᴛᴇꜱ", callback_data="admin:menu:reports"),
         btn("🛡️ ᴍᴏᴅᴇʀᴀᴄɪóɴ", callback_data="admin:menu:moderation")],
        [btn("📢 ᴄᴏᴍᴜɴɪᴄᴀᴄɪóɴ", callback_data="admin:menu:comms")],
    ]
    if user_id is not None and is_owner(user_id):
        rows.append([btn("👑 ɢᴇꜱᴛɪᴏɴᴀʀ ᴀᴅᴍɪɴꜱ", callback_data="admin:admins")])
    rows.append([btn("❌ ᴄᴇʀʀᴀʀ ᴘᴀɴᴇʟ", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def admin_role_text(user_id: int) -> str:
    status = "ya tiene permisos de administrador" if is_admin(user_id) else "no tiene permisos de administrador"
    return card("👑 ɢᴇꜱᴛɪóɴ ᴅᴇ ᴀᴅᴍɪɴ", [
        f"ID de Telegram: {{mono:{user_id}}}",
        f"Estado: {status}.",
        "Elige la acción que quieres aplicar.",
    ])


def admin_role_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("✅ ᴅᴀʀ ᴀᴅᴍɪɴ", callback_data=f"admin:role:grant:{user_id}")],
        [btn("❌ ǫᴜɪᴛᴀʀ ᴀᴅᴍɪɴ", callback_data=f"admin:role:revoke:{user_id}")],
        [btn("🔎 ʙᴜꜱᴄᴀʀ ᴏᴛʀᴏ ɪᴅ", callback_data="admin:admins")],
        [btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")],
    ])


def admin_section_keyboard(section: str) -> InlineKeyboardMarkup:
    sections = {
        "users": [
            [btn("💰 ᴅᴀʀ ꜱᴀʟᴅᴏ ᴀ ᴜɴ ɪᴅ", callback_data="admin:balance")],
            [btn("🆓 ᴀᴄᴛɪᴠᴀʀ ɢʀᴀᴛɪꜱ", callback_data="admin:plan:free")],
            [btn("⭐ ᴀᴄᴛɪᴠᴀʀ ᴠɪᴘ ʙáꜱɪᴄᴏ", callback_data="admin:plan:vip_basic")],
            [btn("💎 ᴀᴄᴛɪᴠᴀʀ ᴠɪᴘ ᴍᴇᴅɪᴏ", callback_data="admin:plan:vip_medium")],
            [btn("👑 ᴇꜱᴛᴀᴅᴏ ᴘʀᴇᴍɪᴜᴍ ᴘᴏʀ ɪᴅ", callback_data="admin:premium_status")],
            [btn("🔍 ᴄᴏɴꜱᴜʟᴛᴀʀ ᴜꜱᴜᴀʀɪᴏ", callback_data="admin:check")],
            [btn("👥 ᴜꜱᴜᴀʀɪᴏꜱ ʀᴇɢɪꜱᴛʀᴀᴅᴏꜱ", callback_data="admin:users:0")],
            [btn("📱 ᴜꜱᴜᴀʀɪᴏꜱ ʏ ʙᴀɴᴇᴏꜱ ᴅᴇ ʟᴀ ᴀᴘᴋ", callback_data="admin:appusers:0")],
        ],
        "storage": [
            [btn("🗂️ ʜɪꜱᴛᴏʀɪᴀʟ ᴅᴇ ᴜꜱᴜᴀʀɪᴏ", callback_data="admin:user_history")],
            [btn("🧹 ʟɪᴍᴘɪᴀʀ ᴍᴇɴꜱᴀᴊᴇꜱ ᴛᴏᴅᴜꜱ", callback_data="admin:todus_cleanup_confirm")],
            [btn("☁️ ᴠᴀᴄɪᴀʀ ɴᴜʙᴇ ᴅᴇ ᴛᴏᴅᴏꜱ", callback_data="admin:cloud_all_confirm")],
            [btn("🗑️ ᴠᴀᴄɪᴀʀ ɴᴜʙᴇ ᴅᴇ ᴜꜱᴜᴀʀɪᴏ", callback_data="admin:cloud_user")],
            [btn("🧹 ʙᴏʀʀᴀʀ ᴛᴏᴅᴏ ᴇʟ ʜɪꜱᴛᴏʀɪᴀʟ", callback_data="admin:all_history_confirm")],
        ],
        "reports": [
            [btn("📊 ᴇꜱᴛᴀᴅíꜱᴛɪᴄᴀꜱ", callback_data="admin:stats")],
            [btn("📈 ᴛᴏᴘ ᴅᴇ ᴜꜱᴏ", callback_data="admin:top")],
            [btn("🧾 ʀᴇᴘᴏʀᴛᴇ ᴀᴄᴜᴍᴜʟᴀᴛɪᴠᴏ", callback_data="admin:report")],
        ],
        "moderation": [
            [btn("🚫 ʙʟᴏǫᴜᴇᴀʀ ᴜꜱᴜᴀʀɪᴏ", callback_data="admin:block")],
            [btn("🔓 ᴅᴇꜱʙʟᴏǫᴜᴇᴀʀ ᴜꜱᴜᴀʀɪᴏ", callback_data="admin:unblock")],
        ],
        "comms": [
            [btn("📢 ᴅɪꜰᴜꜱɪóɴ", callback_data="admin:broadcast")],
            [btn("📖 ᴛᴜᴛᴏʀɪᴀʟ ᴅᴇ ᴜꜱᴏ", callback_data="admin:tutorial")],
        ],
    }
    rows = sections.get(section, [])
    rows.append([btn("⬅️ ᴠᴏʟᴠᴇʀ ᴀʟ ᴘᴀɴᴇʟ", callback_data="admin:back")])
    return InlineKeyboardMarkup(rows)


def admin_premium_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("👑 15 ᴅíᴀꜱ · 250 ᴄᴜᴘ", callback_data="admin:premium_offer:15")],
        [btn("👑 20 ᴅíᴀꜱ · 300 ᴄᴜᴘ", callback_data="admin:premium_offer:20")],
        [btn("👑 30 ᴅíᴀꜱ · 500 ᴄᴜᴘ", callback_data="admin:premium_offer:30")],
        [btn("⬅️ ᴠᴏʟᴠᴇʀ ᴀʟ ᴘᴀɴᴇʟ", callback_data="admin:back")],
    ])


def admin_payment_method_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [btn("💳 ᴛʀᴀɴꜱꜰᴇʀᴍóᴠɪʟ", callback_data="admin:payment:transfer")],
        [btn("📱 ꜱᴀʟᴅᴏ ᴍóᴠɪʟ", callback_data="admin:payment:saldo")],
        [btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")],
    ])


def admin_duration_keyboard(plan_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            btn("📅 7 ᴅíᴀꜱ", callback_data=f"admin:dur:{plan_key}:7"),
            btn("📅 15 ᴅíᴀꜱ", callback_data=f"admin:dur:{plan_key}:15"),
        ],
        [
            btn("📅 20 ᴅíᴀꜱ", callback_data=f"admin:dur:{plan_key}:20"),
            btn("📅 30 ᴅíᴀꜱ (1 ᴍᴇꜱ)", callback_data=f"admin:dur:{plan_key}:30"),
            btn("📅 90 ᴅíᴀꜱ (3 ᴍᴇꜱᴇꜱ)", callback_data=f"admin:dur:{plan_key}:90"),
        ],
        [
            btn("📅 180 ᴅíᴀꜱ (6 ᴍᴇꜱᴇꜱ)", callback_data=f"admin:dur:{plan_key}:180"),
            btn("📅 365 ᴅíᴀꜱ (1 ᴀñᴏ)", callback_data=f"admin:dur:{plan_key}:365"),
        ],
        [btn("✏️ ᴅᴜʀᴀᴄɪóɴ ᴘᴇʀꜱᴏɴᴀʟɪᴢᴀᴅᴀ", callback_data=f"admin:dur_custom:{plan_key}")],
        [btn("⬅️ ᴠᴏʟᴠᴇʀ ᴀʟ ᴘᴀɴᴇʟ", callback_data="admin:back")],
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
        "   15 días / 250 CUP",
        "   20 días / 300 CUP",
        "   30 días / 500 CUP",
        "   Transfermóvil o saldo móvil.",
        "",
        "3️⃣ Envía el ID del",
        "   usuario de Telegram.",
        "",
        "4️⃣ Confirma y el",
        "   usuario recibirá un",
        "   mensaje automático.",
    ]
    box = card("📖 ᴛᴜᴛᴏʀɪᴀʟ ᴅᴇ ᴀᴅᴍɪɴ", lines)
    return f"{box}\n\n{BOT_FOOTER}"


# ═══════════════════════════════════════════════════════════════
#  PÁGINAS DE AYUDA
# ═══════════════════════════════════════════════════════════════
HELP_PAGES = [
    ("📘 ɢᴜíᴀ ʀáᴘɪᴅᴀ 1/6", [
        "¿Qué hace este bot?",
        "",
        "Sube tus archivos a",
        "la nube y te genera",
        "un enlace directo.",
        "",
        "⚡ Rápido y seguro.",
        "",
        "🎁 El bot es gratuito:",
        "incluye 1 GB gratis cada 24 h.",
        "👥 Funciona por referidos.",
        "💎 Comprar Premium es opcional.",
    ]),
    ("📁 ᴇɴᴠɪᴀʀ ᴀʀᴄʜɪᴠᴏꜱ 2/6", [
        "Paso a paso:",
        "",
        "1️⃣ Pulsa Descargas",
        "2️⃣ Elige Telegram",
        "3️⃣ Envía el archivo",
        "4️⃣ Espera tu enlace",
        "",
        "Soporta videos, audios,",
        "documentos y fotos.",
    ]),
    ("🔗 ᴇɴᴠɪᴀʀ ᴇɴʟᴀᴄᴇꜱ 3/6", [
        "Paso a paso:",
        "",
        "1️⃣ Pulsa Descargas",
        "2️⃣ Elige Enlace",
        "3️⃣ Pega el enlace público",
        "   del video o URL directa",
        "   del archivo",
        "4️⃣ Espera tu enlace",
        "",
        "Hasta 20 enlaces por",
        "mensaje.",
    ]),
    ("💡 ᴛɪᴘꜱ ʏ ᴄᴏᴍᴀɴᴅᴏꜱ 4/6", [
        "Comandos útiles:",
        "",
        "/cola · tareas activas",
        "/historial · anteriores",
        "/micuota · estado plan",
        "/id · tu ID numérico",
        "",
        "Dudas: Pulsa Soporte.",
    ]),
    ("📱 ᴛᴏᴅᴜꜱS3 ʙᴏᴛ · ᴛᴜᴛᴏʀɪᴀʟ 5/6", [
        "Descarga con ToDusS3 Bot:",
        "",
        "1️⃣ Envía un enlace al bot",
        "2️⃣ Espera a que termine",
        "3️⃣ Registra tu número ToDus",
        "4️⃣ Abre tu chat de ToDus",
        "5️⃣ Pulsa el archivo recibido",
        "",
        "También funciona con archivos",
        "reenviados, videos y documentos.",
        "Los archivos llegan directamente",
        "a tu chat de ToDus.",
    ]),
    ("🌐 ᴄᴏᴍᴘʀᴀʀ ᴜɴ ᴘʟᴀɴ 6/6", [
        "Los planes Premium son opcionales.",
        "",
        "1️⃣ Abre la web de planes",
        "2️⃣ Elige la oferta que quieras",
        "3️⃣ Pulsa Adquirir este plan",
        "4️⃣ Se abrirá el chat privado",
        "   con @Niku_Blade",
        "5️⃣ Envía tu ID y comprobante",
        "   por Transfermóvil o saldo móvil",
        "",
        "La activación la realiza el admin",
        "después de verificar el pago.",
    ]),
]


def help_keyboard(page: int) -> InlineKeyboardMarkup:
    row = []
    if page > 0:
        row.append(btn("⬅️ ᴀɴᴛᴇʀɪᴏʀ", callback_data=f"help:{page - 1}"))
    if page < len(HELP_PAGES) - 1:
        row.append(btn("➡️ ꜱɪɢᴜɪᴇɴᴛᴇ", callback_data=f"help:{page + 1}"))
    rows = [row]
    if page == len(HELP_PAGES) - 1:
        rows.append([
            btn("🌐 ᴡᴇʙ ᴅᴇ ᴘʟᴀɴᴇꜱ", url=PUBLIC_SITE_URL),
            btn("💬 ᴄᴏɴᴛᴀᴄᴛᴀʀ ᴀᴅᴍɪɴ", url="https://t.me/Niku_Blade"),
        ])
    rows.append([btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")])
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
        rows.append([btn("⏸️ ᴘᴀᴜꜱᴀʀ", callback_data=f"j:{job.task_id}:cancel")])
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
        rows.append([btn("▶️ ʀᴇᴀɴᴜᴅᴀʀ", callback_data=f"j:{job.task_id}:retry")])
        if job.part_urls:
            rows.append([btn("🔗 ᴇɴʟᴀᴄᴇꜱ ʟɪꜱᴛᴏꜱ", callback_data=f"j:{job.task_id}:links")])
    if show_manage and job.state in {"done", "error", "cancelled", "paused"}:
        rows.append([btn("🗑️ ʙᴏʀʀᴀʀ ᴛᴀʀᴇᴀ", callback_data=f"j:{job.task_id}:delete")])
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
    return card("📋 ꜰɪᴄʜᴀ ᴅᴇ ᴛᴀʀᴇᴀ", lines)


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
                await job.status_message.edit_text(card("⚠️ ʀᴇɪɴᴛᴇɴᴛᴏ", [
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


def set_user_todus_number(user_id: int, number: str) -> None:
    try:
        number = _normalize_todus_number(number)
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
    except Exception:
        log.error("Error guardando número ToDus de %s", user_id, exc_info=True)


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


def delete_todus_messages_for_delivery(user_id: int, task_id: str) -> tuple[int, int, bool]:
    """Delete registered ToDus messages for one authenticated owner's delivery."""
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
                    if (record_user == int(user_id)
                            and str(item.get("task_id", "")) == str(task_id)
                            and key in deleted_ids):
                        continue
                    remaining.append(item)
                _save_json(TODUS_SENT_MESSAGES_FILE, {"messages": remaining})
        return len(selected), deleted, failed == 0 and deleted == len(selected)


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
            text=card(f"📎 ᴘᴀʀᴛᴇ {i + 1}/{total}", [part_name, "", f"{{mono:{url}}}"]),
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
    full = card("🔗 ᴇɴʟᴀᴄᴇꜱ", ["Selecciona y copia:"]) + "\n\n" + "\n\n".join(lines)
    if len(full) <= 4000:
        await bot_obj.send_message(chat_id=chat_id, text=full, disable_web_page_preview=True)
    else:
        await bot_obj.send_message(chat_id=chat_id, text=card("🔗 ᴇɴʟᴀᴄᴇꜱ", ["Enviando por partes..."]))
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


def compress_file_for_premium(source: Path, filename: str) -> tuple[Path, str, int, str]:
    """Comprime un archivo y devuelve (ruta, nombre, tamaño, explicación).

    El 90% es un objetivo, no una garantía: archivos ya comprimidos no pueden
    reducirse tanto sin perder calidad o quedar más grandes.
    """
    original_size = source.stat().st_size
    safe_name = clean_filename(filename, "archivo")
    suffix = Path(safe_name).suffix.lower()
    video = suffix in {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".flv", ".3gp"}
    audio = suffix in {".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus", ".aac"}
    image = suffix in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff"}
    output_dir = source.parent / f"premium-compressed-{source.stem}"
    output_dir.mkdir(parents=True, exist_ok=True)
    if video:
        output = output_dir / f"{Path(safe_name).stem}_comprimido.mp4"
        command = ["ffmpeg", "-y", "-i", str(source), "-map", "0:v:0", "-map", "0:a?",
                   "-vf", "scale='min(1280,iw)':-2", "-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "35", "-c:a", "aac", "-b:a", "64k", str(output)]
    elif audio:
        output = output_dir / f"{Path(safe_name).stem}_comprimido.mp3"
        command = ["ffmpeg", "-y", "-i", str(source), "-vn", "-c:a", "libmp3lame", "-b:a", "48k", str(output)]
    elif image:
        output = output_dir / f"{Path(safe_name).stem}_comprimido.jpg"
        command = ["ffmpeg", "-y", "-i", str(source), "-frames:v", "1", "-q:v", "8", str(output)]
    else:
        output = output_dir / f"{safe_name}.zip"
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as package:
            package.write(source, arcname=safe_name)
        if output.stat().st_size >= original_size:
            output.unlink(missing_ok=True)
            output_dir.rmdir()
            return source, safe_name, original_size, "Este formato ya estaba comprimido; se enviará sin cambios."
        compressed_size = output.stat().st_size
        reduction = round((1 - compressed_size / original_size) * 100) if original_size else 0
        return output, output.name, compressed_size, f"Reducción lograda: {reduction}% (objetivo: hasta 90%)."
    try:
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=1800)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        output.unlink(missing_ok=True)
        shutil.rmtree(output_dir, ignore_errors=True)
        raise RuntimeError(f"No se pudo comprimir el archivo ({type(exc).__name__}).") from exc
    compressed_size = output.stat().st_size
    if compressed_size >= original_size:
        output.unlink(missing_ok=True)
        shutil.rmtree(output_dir, ignore_errors=True)
        return source, safe_name, original_size, "El archivo ya estaba optimizado; se enviará sin cambios."
    reduction = round((1 - compressed_size / original_size) * 100) if original_size else 0
    return output, output.name, compressed_size, f"Reducción lograda: {reduction}% (objetivo: hasta 90%)."


async def _edit_task_status(job: TransferTask, text: str) -> None:
    try:
        await job.status_message.edit_text(text, reply_markup=task_keyboard(job))
    except Exception:
        log.debug("No se pudo actualizar %s", job.task_id, exc_info=True)


async def enqueue_transfer(update: Update, context: ContextTypes.DEFAULT_TYPE, *,
                           source_kind: str, source_url: str | None = None,
                           compress_after_download: bool = False,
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
        card("⏳ ᴇɴ ᴄᴏʟᴀ", ["Esperando turno..."]),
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
        compress_after_download=compress_after_download,
        priority=int(get_plan_info(get_user_plan(user.id)).get("rank", 0)),
    )
    manager: FairTaskQueue = context.application.bot_data["task_queue"]
    if not await manager.enqueue(job, get_user_queue_limit(user.id)):
        await placeholder.edit_text(
            card("🚫 ᴄᴜᴘᴏ ᴄᴏᴍᴘʟᴇᴛᴏ", [
                f"Tu plan permite {get_user_queue_limit(user.id)} tareas",
                "en tu cola personal.",
                "",
                "Espera a que termine una",
                "o mejora tu plan.",
            ]),
        )
        return
    ensure_task_workers(context.application)
    await _edit_task_status(job, card("⏳ ᴇɴ ᴄᴏʟᴀ", ["Esperando turno..."]))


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
        max_bytes = max_mib * MIB if max_mib else None
        if temp_path is None or not temp_path.exists() or not job.download_complete:
            job.set_state("downloading")
            await _edit_task_status(job, card("📥 ᴅᴇꜱᴄᴀʀɢᴀɴᴅᴏ", [
                f"Iniciando descarga de audio MP3 ({job.audio_quality} kbps)..." if job.audio_only else
                f"Iniciando descarga de video (hasta {download_quality_label(job.video_quality)} MP4)...",
            ]))
            if job.source_kind == "url":
                source_url = job.source_url or ""
                platform_url = await asyncio.to_thread(is_supported_platform_url, source_url)
                if platform_url:
                    platform_dir = Path(tempfile.mkdtemp(prefix="tg-platform-"))
                    loop = asyncio.get_running_loop()
                    seconds = env_int("MAX_TRANSFER_HOURS", 24) * 3600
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
                        temp_path, filename, size = await download_to_temp(
                            session, source_url, report_download_progress, max_bytes,
                            is_cancelled=lambda: job.cancel_requested,
                            partial_path=temp_path,
                        )
            else:
                temp_path, filename, size = await download_telegram_media(
                    job.source_message, application.bot_data.get("mtproto_client"),
                    report_download_progress,
                    local_bot_api=application.bot_data.get("local_bot_api", False),
                    mtproto_message_cache=application.bot_data.get("mtproto_message_cache"),
                )
            job.temp_path, job.filename, job.size = str(temp_path), filename, size
            job.download_complete = True
        else:
            filename, size = job.filename or temp_path.name, job.size or temp_path.stat().st_size

        validate_downloaded_file(temp_path, filename)
        quota_size = size
        compression_note = ""
        if job.compress_after_download:
            await _edit_task_status(job, card("🗜️ ᴄᴏᴍᴘʀɪᴍɪᴇɴᴅᴏ", [
                (filename or "archivo")[:42],
                "Intentando reducirlo hasta un 90%...",
            ]))
            original_path = temp_path
            compressed_path, filename, size, compression_note = await asyncio.to_thread(
                compress_file_for_premium, original_path, filename or "archivo"
            )
            if compressed_path != original_path:
                original_path.unlink(missing_ok=True)
                temp_path = compressed_path
                job.temp_path = str(compressed_path)
            job.filename, job.size = filename, size

        if max_bytes and size > max_bytes and not is_owner(job.user_id):
            temp_path.unlink(missing_ok=True)
            if temp_path.parent.name.startswith("tg-platform-"):
                shutil.rmtree(temp_path.parent, ignore_errors=True)
            job.temp_path = None
            raise ValueError(f"Supera {_size_label(max_bytes, 0)}")

        ok, err_msg = reserve_data_quota(application, job.user_id, job.task_id, quota_size)
        if not ok:
            job.error = "Cuota agotada"
            job.set_state("error")
            try:
                await job.status_message.edit_text(err_msg, reply_markup=quota_exhausted_keyboard())
            except Exception:
                await _edit_task_status(job, err_msg)
            return
        quota_reserved = not is_owner(job.user_id)

        if job.cancel_requested:
            job.set_state("paused")
            await _edit_task_status(job, task_detail_text(job))
            return

        force_chat_delivery = job.compress_after_download
        # El tamaño configurable se mantiene para el modo chat, pero ToDus
        # usa partes pequeñas para reducir fallos durante la descarga y unión.
        part_size = env_int("MAX_PART_SIZE_MIB", 1900) * MIB
        if (delivery_mode == "chat" or force_chat_delivery) and not application.bot_data.get("local_bot_api", False):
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
            await _edit_task_status(job, card("📤 ꜱᴜʙɪᴇɴᴅᴏ", [
                part_name[:24],
                f"Parte {index + 1}/{len(job.part_paths)}",
            ]))
            try:
                part_total = part_path.stat().st_size
            except OSError:
                part_total = 0
            if part_total:
                try:
                    await job.status_message.edit_text(card("📤 ꜱᴜʙɪᴇɴᴅᴏ", [
                        part_name[:24],
                        f"Parte {index + 1}/{len(job.part_paths)}",
                    ]))
                except Exception:
                    log.debug("No se pudo mostrar el inicio de subida %s", job.task_id, exc_info=True)
            if delivery_mode == "chat" or force_chat_delivery:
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
                    await job.status_message.edit_text(card("📤 ꜱᴜʙɪᴇɴᴅᴏ ᴀ ᴛᴏᴅᴜꜱ", [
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
            if job.delivery_mode == "s3" and not force_chat_delivery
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

        if delivery_mode == "todus" and not force_chat_delivery:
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
                )
            except Exception as e:
                log.warning("No se pudo publicar la entrega para Tod4S3 Sync: %s", type(e).__name__)

        schedule_data_backup(application, "subida completada")
        job.set_state("done")
        links = sorted((i, u) for i, u in job.part_urls.items() if u)
        if delivery_mode == "chat" or force_chat_delivery:
            final_keyboard = None
        elif len(links) == 1:
            final_keyboard = result_keyboard(links[0][1], job.task_id)
        else:
            final_keyboard = result_multi_keyboard(job.task_id)
        if delivery_mode == "chat" or force_chat_delivery:
            await job.status_message.edit_text(card("✅ ᴀʀᴄʜɪᴠᴏ ʟɪꜱᴛᴏ", [
                "Ya está en este chat ☝️",
                "",
                f"📄 {(filename or 'archivo')[:42]}",
                f"📦 Tamaño: {_size_label(size)}",
                f"🧩 Partes enviadas: {len(job.part_urls)}",
                *( [f"🗜️ {compression_note}"] if compression_note else [] ),
                "",
                "Si fueron varias partes, une con HJSplit",
                "o el programa que prefieras.",
            ]))
        elif delivery_mode == "todus":
            await job.status_message.edit_text(card("✅ ᴀʀᴄʜɪᴠᴏ ʟɪꜱᴛᴏ", [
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
                "📤 ᴇɴᴠíᴏ ᴄᴏᴍᴘʟᴇᴛᴀᴅᴏ",
                [
                    f"👤 ᴜꜱᴜᴀʀɪᴏ: {task_public_user_label(job)}",
                    f"📦 ᴛᴀᴍᴀñᴏ ᴇɴᴠɪᴀᴅᴏ: {_size_label(size)}",
                    "✅ ᴇɴᴛʀᴇɢᴀᴅᴏ ᴘᴏʀ ᴛᴏᴅᴜꜱ.",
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
                "📥 ɴᴜᴇᴠᴀ ᴅᴇꜱᴄᴀʀɢᴀ",
                [
                    f"👤 ᴜꜱᴜᴀʀɪᴏ: {task_public_user_label(job)}",
                    f"📦 ᴛᴀᴍᴀñᴏ: {_size_label(size)}",
                    "✅ ᴅᴇꜱᴄᴀʀɢᴀ ᴄᴏᴍᴘʟᴇᴛᴀᴅᴀ.",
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
            await _edit_task_status(job, card("🔁 ʀᴇɪɴᴛᴇɴᴛᴏ ᴀᴜᴛᴏᴍáᴛɪᴄᴏ", [
                "El servicio respondió con un error temporal.",
                f"Reintentando {job.retry_count}/{max(0, env_int('MAX_AUTO_RETRIES', 2))}...",
            ]))
            await asyncio.sleep(retry_delay)
            await application.bot_data["task_queue"].requeue(job)
            return
        else:
            error_text = str(exc)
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
            card("📋 ᴄᴏʟᴀ", [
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
    keyboard.append([btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")])
    await message.reply_text(
        card("📋 ᴄᴏʟᴀ", [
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
            card("📜 ʜɪꜱᴛᴏʀɪᴀʟ", ["No tienes historial", "todavía."]),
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
    box = card("📜 ʜɪꜱᴛᴏʀɪᴀʟ", lines or ["Sin registros."])
    rows = []
    # Botones para ver los últimos 5 enlaces
    for number, entry in enumerate(persistent[:5], 1):
        name = (entry.get("filename") or "Archivo")[:18]
        urls = entry.get("urls", [])
        if urls:
            rows.append([btn(f"📎 {number}. {name}", callback_data=f"history:view:{number - 1}")])
    rows.append([btn("🗑️ ʙᴏʀʀᴀʀ ʜɪꜱᴛᴏʀɪᴀʟ", callback_data="history:delete_menu")])
    rows.append([btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")])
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
            download_menu_text(), reply_markup=download_menu_keyboard(),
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
    box = card("📊 ᴍɪ ᴄᴜᴏᴛᴀ", quota_lines(user.id))
    await update.effective_message.reply_text(
        f"{box}\n\n{BOT_FOOTER}",
        reply_markup=home_keyboard(),
    )


def welcome_text(user_id: int, user_name: str, username: str | None = None) -> str:
    raw_name = user_name or "Usuario"
    safe_short_name = html.escape(sc(raw_name.split()[0][:14]), quote=False)
    safe_name = html.escape(sc(raw_name[:80]), quote=False)
    safe_username = html.escape(sc(f"@{username}" if username else "sin @usuario"), quote=False)
    short_name_marker = "/s0"
    name_marker = "/n0"
    username_marker = "/u0"
    identity_lines = [
        f"👤 Nombre: {name_marker}",
        f"🔗 Usuario: {username_marker}",
        f"🆔 ID: {{mono:{user_id}}}",
        "",
    ]
    if is_owner(user_id):
        lines = [
            f"👋 Hola, {short_name_marker}",
            "",
            *_active_plan_summary_lines(user_id),
            "",
            *identity_lines,
            "📥 Envía archivo o enlace público.",
            "👑 Creador · ∞ GB",
        ]
        return (card_with_credit(BOT_NAME, lines, preserve_title=True)
                .replace(short_name_marker, safe_short_name)
                .replace(name_marker, safe_name)
                .replace(username_marker, safe_username))
    lines = [
        f"👋 Hola, {short_name_marker}",
        "",
        *_active_plan_summary_lines(user_id),
        "",
        *identity_lines,
        f"💰 Saldo: {get_user_balance(user_id)}$",
    ]
    lines += [
        "",
        "📥 Envía un archivo o enlace público para subirlo.",
    ]
    return (card_with_credit(BOT_NAME, lines, preserve_title=True)
            .replace(short_name_marker, safe_short_name)
            .replace(name_marker, safe_name)
            .replace(username_marker, safe_username))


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
    """Muestra solo la foto de marca y conserva los botones."""
    markup = main_keyboard(user_id)
    if WELCOME_IMAGE_PATH.is_file() and hasattr(message, "reply_photo"):
        with WELCOME_IMAGE_PATH.open("rb") as photo:
            await message.reply_photo(photo=photo, reply_markup=markup)
        if hasattr(message, "delete"):
            try:
                await message.delete()
            except Exception:
                pass
        return
    await message.edit_text(welcome_text(user_id, user_name, username), reply_markup=markup)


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
    return card("🌐 ᴄᴀɴᴀʟᴇꜱ ᴏꜰɪᴄɪᴀʟᴇꜱ", [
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
    return card("⚠️ ᴠᴇʀɪꜰɪᴄᴀᴄɪóɴ", [
        "Telegram no permitió consultar",
        "tu membresía en este momento.",
        "El bot necesita acceso suficiente",
        "en los chats requeridos.",
    ])


def membership_missing_text(labels: list[str]) -> str:
    missing = labels or ["canal obligatorio"]
    lines = [f"No estás dentro de {label}." for label in missing]
    lines += ["", "Únete y pulsa «Ya me uní». "]
    return card("🚫 ᴀᴄᴄᴇꜱᴏ ʀᴇꜱᴛʀɪɴɢɪᴅᴏ", lines)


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
        "🎉 ɴᴜᴇᴠᴏ ʀᴇꜰᴇʀɪᴅᴏ",
        (
            f"{sc('Invitador')}: {public_user_label(referrer_id)}\n"
            + f"{sc('Referido')}: {public_user_label(user_id)}\n"
            + sc("Se confirmó el referido y se acreditó saldo.")
        ),
    )
    try:
        await context.bot.send_message(
            chat_id=referrer_id,
            text=card("🎉 ʀᴇꜰᴇʀɪᴅᴏ ᴄᴏɴꜰɪʀᴍᴀᴅᴏ", [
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
    args = getattr(context, "args", []) or []
    if args:
        match = re.fullmatch(r"ref_(\d{1,20})", str(args[0]).strip(), re.IGNORECASE)
        if match:
            remember_pending_referral(user.id, int(match.group(1)))
    is_new_user = register_user(user)
    if is_new_user:
        schedule_data_backup(context.application, "registro de usuario nuevo")
    if channel_prompt_completed(user.id):
        referral_notice = ""
        if await complete_pending_referral(user.id, context):
            referral_notice = "\n\n🎁 Recibiste 1 GB gratis y 5$ de bienvenida por entrar con un enlace de invitación."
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
            await update.effective_message.reply_text(card("📱 ᴛᴜ ɴúᴍᴇʀᴏ ᴛᴏᴅᴜꜱ", [
                f"Registrado: {{mono:{current}}}",
                "",
                "Para cambiarlo: /todus <número>",
            ]))
        else:
            await update.effective_message.reply_text(card("📱 ɴúᴍᴇʀᴏ ᴛᴏᴅᴜꜱ", [
                "Aún no tienes un número registrado.",
                "",
                "Envía: /todus 5XXXXXXXX",
                "para recibir tus archivos en ToDus",
                "con tráfico nacional.",
            ]))
        return
    number = _normalize_todus_number(args[0])
    if not re.fullmatch(r"53\d{8}", number):
        await update.effective_message.reply_text(card("❌ ɴúᴍᴇʀᴏ ɪɴᴠáʟɪᴅᴏ", [
            "Usa tu número cubano completo:",
            "/todus 5XXXXXXXX",
        ]))
        return
    set_user_todus_number(user.id, number)
    schedule_data_backup(context.application, "registro de número ToDus")
    await update.effective_message.reply_text(card("✅ ɴúᴍᴇʀᴏ ɢᴜᴀʀᴅᴀᴅᴏ", [
        f"Número: {{mono:{number}}}",
        "",
        "Tus próximas descargas llegarán",
        "a ese chat de ToDus.",
    ]))


def normalize_app_support_text(text: str) -> str:
    small_caps_to_basic = {
        styled: plain for plain, styled in _SMALL_CAPS_MAP.items() if len(styled) == 1
    }
    plain_text = str(text or "").translate(str.maketrans(small_caps_to_basic))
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
        "linking": ("🔗 ᴠɪɴᴄᴜʟᴀʀ ᴛᴏᴅ4s3 ꜱʏɴᴄ", [
            "1. Abre el chat privado de este bot y envía /app.",
            "2. Copia el código de un solo uso; dura 10 minutos.",
            "3. En la APK abre el menú de cuenta y pulsa «Vincula tu bot».",
            "4. Introduce allí el código. No lo publiques ni lo compartas.",
        ]),
        "bot_registration": ("🟢 ʀᴇɢɪꜱᴛʀᴀʀ ᴇʟ ʙᴏᴛ", [
            "1. Abre el chat privado del bot y pulsa /start.",
            "2. Si aparece la verificación, únete a los chats indicados.",
            "3. Pulsa «Continuar al bot» para activar el menú.",
            "Para recibir archivos por ToDus, registra tu número con /todus 5XXXXXXXX.",
        ]),
        "todus_registration": ("📱 ʀᴇɢɪꜱᴛʀᴏ ᴛᴏᴅᴜꜱ", [
            "En Tod4S3 Sync, usa el número asociado a tu cuenta ToDus.",
            "Escribe en la APK el código que ToDus envíe para confirmar la cuenta.",
            "No compartas ese código, PIN ni contraseña en el grupo o con el bot.",
            "En el bot, el destino de descargas se registra en privado con /todus 5XXXXXXXX.",
        ]),
        "todus_login": ("🔐 ɪɴɪᴄɪᴀʀ ꜱᴇꜱɪóɴ ᴛᴏᴅᴜꜱ", [
            "En la APK, escribe el número y los datos de tu propia cuenta ToDus.",
            "Confirma solo con el código que ToDus te envíe dentro de la aplicación.",
            "Si la sesión caducó, vuelve a vincular la APK desde el menú de cuenta.",
            "Nunca envíes contraseñas ni códigos de verificación al bot o al grupo.",
        ]),
        "bot_login": ("🔐 ᴀᴄᴄᴇᴅᴇʀ ᴀʟ ʙᴏᴛ", [
            "El bot se abre desde tu cuenta de Telegram; no te pedirá la contraseña de Telegram.",
            "Abre su chat privado, pulsa /start y completa la verificación indicada.",
            "Si no aparece el menú, vuelve a enviar /start y comprueba tu conexión.",
        ]),
        "install_problem": ("🛠 ɴᴏ ᴘᴜᴇᴅᴏ ɪɴꜱᴛᴀʟᴀʀ ʟᴀ ᴀᴘᴋ", [
            "Usa la versión adjunta más reciente y pulsa «Actualizar» para conservar la app.",
            "Si Android lo solicita, permite temporalmente instalar apps para la aplicación que abrió el archivo.",
            "Comprueba el espacio libre y vuelve a abrir el archivo descargado.",
            "No desinstales ni borres los datos como primer paso.",
        ]),
        "download_problem": ("📥 ᴘʀᴏʙʟᴇᴍᴀ ᴄᴏɴ ᴜɴᴀ ᴅᴇꜱᴄᴀʀɢᴀ", [
            "Abre el bot en privado, pulsa /start y envía un enlace público o el archivo.",
            "Para recibirlo por ToDus, registra antes el número con /todus 5XXXXXXXX.",
            "Comprueba que el enlace abra sin iniciar sesión y que haya conexión y espacio.",
            "Si falla, comparte el texto exacto del error ocultando datos personales.",
        ]),
        "bot_problem": ("🧰 ᴀʏᴜᴅᴀ ᴄᴏɴ ᴇʟ ʙᴏᴛ", [
            "Abre el chat privado del bot y envía /start.",
            "Completa la verificación y usa /ayuda para ver las opciones.",
            "Para un error, envía el mensaje exacto o una captura sin números, códigos ni datos privados.",
        ]),
        "app_problem": ("🧰 ᴀʏᴜᴅᴀ ᴄᴏɴ ʟᴀ ᴀᴘᴋ", [
            "Cierra y vuelve a abrir Tod4S3 Sync, y comprueba tu conexión.",
            "No borres los datos ni compartas contraseñas o códigos de ToDus.",
            "Si continúa, envía el número de versión, la versión de Android y el texto exacto del error.",
        ]),
        "bot_download": ("📥 ᴅᴇꜱᴄᴀʀɢᴀʀ ᴄᴏɴ ᴇʟ ʙᴏᴛ", [
            "Abre el chat privado del bot y pulsa /start.",
            "Envía un enlace público o un archivo. Para entrega en ToDus, registra el número con /todus 5XXXXXXXX.",
            "Si te referías a la APK, escribe «APK» o «aplicación» en el grupo para recibir la última versión.",
        ]),
        "bot_help": ("🤖 ᴀʏᴜᴅᴀ ᴛᴏᴅ4s3", [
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
        rows.append([btn("⬇️ ᴅᴇꜱᴄᴀʀɢᴀʀ ᴀᴘᴋ", url=apk_url, style="success")])
    if bot_username:
        username = str(bot_username).strip().lstrip("@")
        if re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
            rows.append([btn("💬 ᴀʙʀɪʀ ᴇʟ ᴄʜᴀᴛ ᴘʀɪᴠᴀᴅᴏ", url=f"https://t.me/{username}", style="primary")])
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
    expected_filename = f"Tod4S3-Sync-v{version_name}.apk"
    if (
        parsed.scheme != "https"
        or parsed.hostname != "raw.githubusercontent.com"
        or parsed.username or parsed.password
        or not parsed.path.startswith("/eduardolubin402-hub/Tod4S3/main/")
        or Path(parsed.path).name != expected_filename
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
        "filename": expected_filename,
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


async def latest_android_release(application) -> dict[str, object]:
    bot_data = application.bot_data
    cache_key = "_tod4s3_latest_android_release"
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
                if content_length and int(content_length) > BOT_API_SEND_LIMIT:
                    raise ValueError("La APK publicada supera el límite de envío de Telegram.")
                apk_data = await read_bounded_http_body(response, BOT_API_SEND_LIMIT)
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
        "📲 NUEVA ACTUALIZACIÓN DISPONIBLE\n"
        f"Tod4S3 Sync · v{version_name}\n"
        "Pulsa el APK adjunto para descargarlo. Actualiza encima de tu versión actual; no desinstales la app."
    )


async def send_latest_app_release(update: Update, context: ContextTypes.DEFAULT_TYPE, support_intent: str | None = None):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not message or not chat or not user:
        return None
    is_group = is_app_support_group(chat)
    if not is_group:
        return None

    try:
        release = await latest_android_release(context.application)
    except Exception as exc:
        log.warning("No se pudo consultar la última versión para el grupo de soporte (%s)", type(exc).__name__)
        await message.reply_text(
            "⚠️ La actualización no está disponible en este momento.\nVuelve a intentarlo más tarde.",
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
    is_group = is_app_support_group(chat)
    if not is_group:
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
        await send_app_support_answer(update, context, card("⚠️ ᴀʏᴜᴅᴀ ᴛᴇᴍᴘᴏʀᴀʟᴍᴇɴᴛᴇ ɴᴏ ᴅɪꜱᴘᴏɴɪʙʟᴇ", [
            "No pude consultar o enviar la última versión ahora mismo.",
            "Vuelve a intentarlo en unos minutos o usa /ayuda en el privado.",
        ]))
    raise ApplicationHandlerStop


def app_pairing_message(user_id: int) -> str:
    """Genera el mensaje de vinculación usado por /app y el botón del menú."""
    code = create_pairing_code(user_id)
    return card("📲 ᴠɪɴᴄᴜʟᴀʀ ᴛᴏᴅ4s3 ꜱʏɴᴄ", [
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
    if not chat or not is_app_support_group(chat):
        return
    try:
        await send_latest_app_release(update, context)
    except Exception as exc:
        log.warning("No se pudo responder /apk (%s)", type(exc).__name__)
        await send_app_support_answer(update, context, card("⚠️ ᴀᴘᴋ ᴛᴇᴍᴘᴏʀᴀʟᴍᴇɴᴛᴇ ɴᴏ ᴅɪꜱᴘᴏɴɪʙʟᴇ", [
            "No pude consultar la última versión publicada.",
            "Inténtalo de nuevo en unos minutos.",
        ]))


def todus_registration_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[btn("🏠 ʜᴏᴍᴇ", callback_data="home")]])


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
        await message.reply_text(card("⚠️ ᴛᴏᴅᴜꜱ ɴᴏ ᴇꜱᴛá ᴅɪꜱᴘᴏɴɪʙʟᴇ", [
            "El modo ToDus no está configurado",
            "en este momento. Contacta al",
            "administrador e inténtalo más tarde.",
        ]), reply_markup=download_menu_keyboard())
        return False
    if get_user_todus_number(user.id):
        return True
    await message.reply_text(
        card("📱 ʀᴇɢɪꜱᴛʀᴀ ᴛᴜ ᴛᴏᴅᴜꜱ", [
            "Antes de descargar, indica",
            "el número cubano de tu cuenta ToDus.",
            "",
            "Pulsa el botón y envíalo",
            "en el siguiente mensaje.",
        ]),
        reply_markup=InlineKeyboardMarkup([[btn("📱 ᴇɴᴠɪᴀʀ ɴúᴍᴇʀᴏ", callback_data="todus:register")]]),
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
            card("👤 ᴛᴜ ᴜꜱᴜᴀʀɪᴏ ʏ ᴛᴜ ɪᴅ", [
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
        reply_markup=InlineKeyboardMarkup([[btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")]]),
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
    if query.data.startswith("admin:broadcast:"):
        chat = update.effective_chat
        if not is_owner(user.id) or not chat or chat.type != "private":
            await query.answer(sc("Acción solo para el administrador"), show_alert=True)
            return
        action = query.data.rsplit(":", 1)[-1]
        state = context.user_data.get("admin_state")
        if action == "cancel":
            context.user_data.pop("admin_state", None)
            await query.answer()
            await edit_query_message_text(
                query.message,
                card("❌ ᴅɪꜰᴜꜱɪóɴ ᴄᴀɴᴄᴇʟᴀᴅᴀ", ["No se envió ningún mensaje."]),
                reply_markup=InlineKeyboardMarkup([[btn("Volver al panel", callback_data="admin:back")]]),
            )
            return
        if action in {"users", "channel"}:
            destination = "channel" if action == "channel" else "users"
            context.user_data["admin_state"] = {"step": "broadcast_text", "destination": destination}
            await query.answer()
            destination_text = (f"Solo se enviará al canal {GLOBAL_BROADCAST_CHANNEL}; no se enviará a usuarios."
                                if destination == "channel" else
                                f"Se enviará a usuarios registrados y al canal {GLOBAL_BROADCAST_CHANNEL}.")
            await edit_query_message_text(
                query.message,
                card("📢 ᴅɪꜰᴜꜱɪóɴ", [destination_text, "", "Escribe el texto (hasta 3500 caracteres).",
                                     "Después puedes adjuntar una foto o APK y añadir botones.",
                                     "No se enviará hasta que confirmes."]),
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
                card("🔘 ʙᴏᴛᴏɴᴇꜱ ᴅᴇ ᴅɪꜰᴜꜱɪóɴ", ["Puedes añadir hasta 3 botones con enlace."]),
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
                card("🔘 ᴛᴇxᴛᴏ ᴅᴇʟ ʙᴏᴛóɴ", [f"Escribe la etiqueta del botón {state['button_number']}/3 (máximo 64 caracteres)."]),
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
            total, sent, failed, channel_sent = await broadcast_admin_message(
                context.bot,
                body,
                media_type=state.get("media_type"),
                media_file_id=state.get("media_file_id"),
                buttons=buttons,
                include_users=state.get("destination") != "channel",
            )
            summary = ([f"Destino: solo canal {GLOBAL_BROADCAST_CHANNEL}",
                        f"Canal: {'publicado' if channel_sent else 'no publicado; revisa permisos del bot'}"]
                       if state.get("destination") == "channel" else
                       [f"Usuarios registrados: {total}", f"Entregados a usuarios: {sent}",
                        f"No entregados a usuarios: {failed}",
                        f"Canal {GLOBAL_BROADCAST_CHANNEL}: {'publicado' if channel_sent else 'no publicado; revisa permisos del bot'}"])
            await edit_query_message_text(
                query.message,
                card("📢 ᴅɪꜰᴜꜱɪóɴ ᴛᴇʀᴍɪɴᴀᴅᴀ", summary),
                reply_markup=InlineKeyboardMarkup([[btn("Volver al panel", callback_data="admin:back")]]),
            )
            return
        await query.answer(sc("Completa primero el paso actual"), show_alert=True)
        return
    if query.data == "app:pair":
        await query.answer()
        if not await ensure_membership(update, context):
            return
        if query.message and hasattr(query.message, "reply_text"):
            await query.message.reply_text(app_pairing_message(user.id))
        return
    if query.data == "premium:tools":
        if not (is_owner(user.id) or get_user_plan(user.id) == "premium"):
            await query.answer(sc("Estas herramientas son exclusivas de Premium."), show_alert=True)
            return
        await query.answer()
        await edit_query_message_text(
            query.message,
            card("🛠️ ʜᴇʀʀᴀᴍɪᴇɴᴛᴀꜱ ᴘʀᴇᴍɪᴜᴍ", [
                "Elige una herramienta y",
                "envía el archivo indicado.",
                "",
                "También puedes usar hasta 3",
                "descargas en paralelo.",
            ]),
            reply_markup=premium_tools_keyboard(),
        )
        return
    if query.data in {
        "premium:tool:subtitles",
        "premium:tool:cut",
        "premium:tool:join",
        "premium:tool:images",
    }:
        if not (is_owner(user.id) or get_user_plan(user.id) == "premium"):
            await query.answer(sc("Esta herramienta es exclusiva de Premium."), show_alert=True)
            return
        tool = query.data.rsplit(":", 1)[-1]
        context.user_data.pop("premium_tool_files", None)
        context.user_data["premium_tool_mode"] = tool
        await query.answer()
        prompts = {
            "subtitles": ["Envía un video con subtítulos embebidos.", "Te devolveré la pista en formato SRT."],
            "cut": ["Escribe primero el rango, por ejemplo:", "00:01:30-00:03:45"],
            "join": ["Envía dos o más videos.", "Después pulsa «Terminar unión» para unirlos."],
            "images": ["Envía hasta 20 imágenes.", "Después pulsa «Terminar lote» para convertirlas a JPG."],
        }
        keyboard = premium_tools_keyboard() if tool in {"cut", "subtitles"} else InlineKeyboardMarkup([
            [btn("✅ TERMINAR", callback_data=f"premium:tool:finish:{tool}")],
            [btn("❌ CANCELAR", callback_data="premium:tool:cancel")],
        ])
        await edit_query_message_text(query.message, card("🛠️ ᴘʀᴇᴍɪᴜᴍ", prompts.get(tool, ["Envía un archivo."])), reply_markup=keyboard)
        return
    if query.data == "premium:tool:cancel":
        context.user_data.pop("premium_tool_mode", None)
        context.user_data.pop("premium_tool_files", None)
        await query.answer()
        await edit_query_message_text(query.message, card("🛠️ ʜᴇʀʀᴀᴍɪᴇɴᴛᴀꜱ", ["Operación cancelada."]), reply_markup=main_keyboard(user.id))
        return
    if query.data.startswith("premium:tool:finish:"):
        tool = query.data.rsplit(":", 1)[-1]
        files = context.user_data.get("premium_tool_files") or []
        if len(files) < 1 or (tool == "join" and len(files) < 2):
            await query.answer(sc("Aún no hay suficientes archivos."), show_alert=True)
            return
        await query.answer(sc("Procesando…"))
        await edit_query_message_text(query.message, card("⏳ ᴘʀᴏᴄᴇꜱᴀɴᴅᴏ", ["Estoy preparando tus archivos Premium.", "Espera un momento."]), reply_markup=home_keyboard())
        directory = Path(context.user_data.get("premium_tool_directory", tempfile.mkdtemp(prefix="premium-tool-")))
        try:
            paths = [Path(item["path"]) for item in files]
            names = [str(item.get("name", path.name)) for item, path in zip(files, paths)]
            if tool == "join":
                output, name = await asyncio.to_thread(join_videos, paths, names, directory)
                await _send_premium_tool_file(context.bot, user.id, output, name)
                result_text = "✅ Videos unidos correctamente."
            else:
                outputs = await asyncio.to_thread(convert_images_batch, paths, names, directory / "converted")
                for output, name in outputs:
                    await _send_premium_tool_file(context.bot, user.id, output, name)
                result_text = f"✅ Convertidas {len(outputs)} imágenes a JPG."
            await context.bot.send_message(chat_id=user.id, text=sc(result_text), reply_markup=main_keyboard(user.id))
        except Exception as exc:
            await context.bot.send_message(chat_id=user.id, text=sc(f"❌ No se pudo completar la herramienta: {exc}"), reply_markup=main_keyboard(user.id))
        finally:
            cleanup_tool_directory(directory)
            context.user_data.pop("premium_tool_mode", None)
            context.user_data.pop("premium_tool_files", None)
            context.user_data.pop("premium_tool_directory", None)
        return
    if query.data == "premium:compressor":
        if not (is_owner(user.id) or get_user_plan(user.id) == "premium"):
            await query.answer(sc("Esta herramienta es exclusiva de Premium."), show_alert=True)
            return
        context.user_data["premium_compress_mode"] = True
        await query.answer()
        await edit_query_message_text(
            query.message,
            card("🗜️ ᴄᴏᴍᴘʀᴇꜱᴏʀ ᴘʀᴇᴍɪᴜᴍ", [
                "Envía o reenvía ahora un",
                "archivo, video, audio o foto.",
                "También puedes enviar un enlace",
                "de YouTube u otra plataforma.",
                "",
                "Intentaré reducirlo hasta un 90%",
                "cuando el formato lo permita y",
                "te lo devolveré en este mismo chat.",
            ]),
            reply_markup=home_keyboard(),
        )
        return
    if query.data == "todus:register":
        context.user_data["awaiting_todus_number"] = True
        await query.answer()
        await edit_query_message_text(
            query.message,
            card("📱 ᴇɴᴠíᴀ ᴛᴜ ɴúᴍᴇʀᴏ ᴛᴏᴅᴜꜱ", [
                "Escribe ahora tu número cubano",
                "asociado a ToDus.",
                "",
                "Ejemplo: 5358449084",
                "También puedes escribirlo como 58449084.",
            ]),
            reply_markup=todus_registration_keyboard(),
        )
        return
    if query.data == "membership:verify":
        await query.answer()
        mark_channel_prompt_completed(user.id)
        referral_notice = ""
        if await complete_pending_referral(user.id, context):
            referral_notice = "\n\n🎁 Recibiste 1 GB gratis y 5$ de bienvenida por entrar con un enlace de invitación."
        await edit_welcome_message(
            query.message,
            user.id,
            getattr(user, "full_name", "") or getattr(user, "first_name", ""),
            getattr(user, "username", None),
            main_keyboard(user.id),
            referral_notice,
        )
        return
    # El saldo/planes debe abrirse directamente desde la botonera principal;
    # no debe quedar bloqueado por una comprobación de membresía que falle.
    if query.data in {"balance", "plans", "referral:show"} or query.data.startswith(("plans:buy", "plans:cash", "plans:confirm:", "plans:purchase:", "plans:unavailable:")):
        await query.answer()
        await edit_query_message_text(query.message,
            plans_text(user.id, context.application.bot_data.get("bot_username")),
            reply_markup=plans_keyboard(user.id, context.application.bot_data.get("bot_username")),
        )
        return
    if query.data.startswith("data_package:select:"):
        package_key = query.data.rsplit(":", 1)[-1]
        if package_key not in DATA_PACKAGES or is_owner(user.id):
            await query.answer(sc("Paquete no disponible"), show_alert=True)
            return
        await query.answer()
        await edit_query_message_text(query.message,
            data_package_confirmation_text(user.id, package_key),
            reply_markup=data_package_confirmation_keyboard(package_key),
        )
        return
    if query.data.startswith("data_package:confirm:"):
        package_key = query.data.rsplit(":", 1)[-1]
        if package_key not in DATA_PACKAGES or is_owner(user.id):
            await query.answer(sc("Paquete no disponible"), show_alert=True)
            return
        ok, reason, new_balance, new_quota = purchase_data_package(user.id, package_key)
        if not ok:
            if reason == "insufficient":
                await query.answer(sc("Saldo insuficiente"), show_alert=True)
            else:
                await query.answer(sc("No se pudo completar la compra"), show_alert=True)
            await edit_query_message_text(query.message,
                plans_text(user.id, context.application.bot_data.get("bot_username")),
                reply_markup=plans_keyboard(user.id, context.application.bot_data.get("bot_username")),
            )
            return
        await query.answer(sc("Paquete comprado"))
        schedule_data_backup(context.application, "paquete de datos comprado")
        package = DATA_PACKAGES[package_key]
        await edit_query_message_text(query.message,
            card("✅ ᴄᴏᴍᴘʀᴀ ᴄᴏᴍᴘʟᴇᴛᴀ", [
                f"Paquete: {package['name']}",
                f"Descontado: {package['price']}$",
                f"Saldo actual: {new_balance}$",
                f"Datos disponibles: {data_quota_label(new_quota)}",
                "No vence por tiempo; se gasta al transferir.",
            ]) + f"\n\n{BOT_FOOTER}",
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
            reply_markup=InlineKeyboardMarkup([[btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")]]),
        )
        return

    if query.data == "all_menu":
        await edit_query_message_text(query.message,
            card("📄 ᴍᴇɴᴜ́ ᴄᴏᴍᴘʟᴇᴛᴏ", [
                "Elige una función del bot:",
                "subir archivos, revisar tu cuota,",
                "consultar referidos o ver ayuda.",
            ]),
            reply_markup=all_menu_keyboard(),
        )
        return

    if query.data == "action_menu":
        await edit_query_message_text(query.message,
            card("⚙️ ᴀᴄᴄɪᴏɴᴇꜱ", [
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
            welcome_text(
                user.id,
                getattr(user, "full_name", "") or getattr(user, "first_name", ""),
                getattr(user, "username", None),
            ),
            reply_markup=main_keyboard(user.id),
        )
        return

    if query.data in {"balance", "plans", "referral:show"}:
        await edit_query_message_text(query.message,
            plans_text(user.id, context.application.bot_data.get("bot_username")),
            reply_markup=plans_keyboard(user.id, context.application.bot_data.get("bot_username")),
        )
        return

    if query.data.startswith("admin:"):
        if not is_admin(user.id):
            await query.answer(sc("Sin acceso"), show_alert=True)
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
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("👑 ɢᴇꜱᴛɪóɴ ᴅᴇ ᴀᴅᴍɪɴ", [
                    "Envía ahora el ID numérico",
                    "del usuario al que quieres",
                    "dar o quitar permisos.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("👑 ᴘᴇʀᴍɪꜱᴏꜱ ᴀᴄᴛᴜᴀʟɪᴢᴀᴅᴏꜱ", [detail]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:appban:lookup":
            context.user_data["admin_state"] = {"step": "admin_app_user_lookup"}
            await edit_query_message_text(
                query.message,
                card("🔎 ʙᴜꜱᴄᴀʀ ᴜꜱᴜᴀʀɪᴏ ᴅᴇ ʟᴀ ᴀᴘᴋ", [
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
                kept_text = card("⛔ ʙʟᴏǫᴜᴇᴏ ᴍᴀɴᴛᴇɴɪᴅᴏ", [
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
            section_titles = {
                "users": ("👥 ɢᴇꜱᴛɪóɴ ᴅᴇ ᴜꜱᴜᴀʀɪᴏꜱ", "Planes, saldo, usuarios y consultas."),
                "storage": ("☁️ ɴᴜʙᴇ ᴇ ʜɪꜱᴛᴏʀɪᴀʟ", "Archivos en nube, historial y limpieza."),
                "reports": ("📊 ᴇꜱᴛᴀᴅíꜱᴛɪᴄᴀꜱ ʏ ʀᴇᴘᴏʀᴛᴇꜱ", "Uso, ranking y auditoría de planes."),
                "moderation": ("🛡️ ᴍᴏᴅᴇʀᴀᴄɪóɴ", "Bloqueo y desbloqueo de usuarios."),
                "comms": ("📢 ᴄᴏᴍᴜɴɪᴄᴀᴄɪóɴ ʏ ᴀʏᴜᴅᴀ", "Difusión y tutorial de administración."),
            }
            title, subtitle = section_titles.get(section, ("⚙️ ᴘᴀɴᴇʟ ᴅᴇ ᴀᴅᴍɪɴ", "Selecciona una función."))
            await edit_query_message_text(query.message, card(title, [subtitle, "", "Selecciona una acción:"]), reply_markup=admin_section_keyboard(section))
            return

        if query.data == "admin:balance":
            context.user_data["admin_state"] = {"step": "awaiting_balance_user_id"}
            await edit_query_message_text(query.message,
                card("💰 ᴅᴀʀ ꜱᴀʟᴅᴏ", [
                    "Envía el ID numérico",
                    "del usuario destinatario.",
                    "",
                    "Después indicarás el monto",
                    "y confirmarás la operación.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:premium_menu":
            await edit_query_message_text(query.message,
                card("🧾 ᴘʟᴀɴᴇꜱ ᴅᴇ ᴄᴏᴍᴘʀᴀᴅᴏʀᴇꜱ", [
                    "Revisa primero la captura",
                    "del pago por Transfermóvil",
                    "o saldo móvil.",
                    "",
                    "Después selecciona la oferta",
                    "y escribe el ID del usuario.",
                    "Todas incluyen descargas sin límite.",
                    "También AiTod4S3 de texto en la APK.",
                ]),
                reply_markup=admin_premium_keyboard(),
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
                    text=card("🎁 ꜱᴀʟᴅᴏ ʀᴇᴄɪʙɪᴅᴏ", [
                        f"Has recibido {amount}$ de saldo.",
                        f"💰 Saldo actual: {new_balance}$",
                    ]),
                )
            except Exception:
                log.info("No se pudo avisar del saldo al usuario %s", target_id)
            await edit_query_message_text(query.message,
                card("✅ ꜱᴀʟᴅᴏ ᴏᴛᴏʀɢᴀᴅᴏ", [
                    f"ID: {{mono:{target_id}}}",
                    f"Acreditado: {amount}$",
                    f"Saldo actual: {new_balance}$",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:tutorial":
            await edit_query_message_text(query.message,
                admin_tutorial_text(),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
            box = card("📊 ᴇꜱᴛᴀᴅíꜱᴛɪᴄᴀꜱ", lines)
            await edit_query_message_text(query.message,
                f"{box}\n\n{BOT_FOOTER}",
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:top":
            await edit_query_message_text(query.message,
                admin_leaderboard_text(),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if query.data.startswith("admin:users:"):
            try:
                page = max(0, int(query.data.split(":")[-1]))
            except (TypeError, ValueError):
                await edit_query_message_text(
                    query.message,
                    card("⚠️ ᴘáɢɪɴᴀ ɪɴᴠáʟɪᴅᴀ", ["No se pudo abrir esa página de usuarios."]),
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
                card("🗂️ ʜɪꜱᴛᴏʀɪᴀʟ ᴅᴇ ᴜꜱᴜᴀʀɪᴏ", ["Envía el ID numérico", "del usuario que quieres gestionar."]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:cloud_user":
            context.user_data["admin_state"] = {"step": "admin_cloud_user"}
            await edit_query_message_text(query.message,
                card("🗑️ ʙᴏʀʀᴀʀ ᴀʀᴄʜɪᴠᴏ", [
                    "Envía el ID numérico del usuario.",
                    "Después podrás elegir el archivo",
                    "y borrarlo de ToDusS3.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:todus_cleanup_confirm":
            data = _load_json(TODUS_SENT_MESSAGES_FILE)
            entries = data.get("messages", []) if isinstance(data, dict) else []
            total = len(entries) if isinstance(entries, list) else 0
            await edit_query_message_text(query.message,
                card("⚠️ ʟɪᴍᴘɪᴀʀ ᴛᴏᴅᴜꜱ", [
                    f"Mensajes registrados: {total}",
                    "Solo se eliminarán archivos y mensajes",
                    "enviados por la cuenta del bot.",
                    "No se borrarán mensajes recibidos ni chats.",
                    "",
                    "La limpieza automática se ejecuta cada hora.",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("✅ ʙᴏʀʀᴀʀ ᴀʜᴏʀᴀ", callback_data="admin:todus_cleanup_yes")],
                    [btn("❌ ᴄᴀɴᴄᴇʟᴀʀ", callback_data="admin:back")],
                ]),
            )
            return

        if query.data == "admin:todus_cleanup_yes":
            if not (TODUS_BOT_PHONE and TODUS_BOT_PASSWORD):
                await edit_query_message_text(
                    query.message,
                    card("⚠️ ᴛᴏᴅᴜꜱ ɴᴏ ᴇꜱᴛá ᴀᴄᴛɪᴠᴏ", [
                        "La entrega actual no usa ToDus.",
                        "No se ejecutó ninguna limpieza.",
                    ]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
                )
                return
            total, deleted, failed = await asyncio.to_thread(cleanup_todus_sent_messages)
            if deleted:
                schedule_data_backup(context.application, "limpieza manual de mensajes ToDus")
            await edit_query_message_text(query.message,
                card("✅ ʟɪᴍᴘɪᴇᴢᴀ ᴛᴏᴅᴜꜱ", [
                    f"Registrados: {total}",
                    f"Eliminados: {deleted}",
                    f"Fallos: {failed}",
                    "Los fallos se conservaron para reintentar." if failed else "",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("⚠️ ʙᴏʀʀᴀʀ ᴛᴏᴅᴏ ᴇʟ ᴀʀᴄʜɪᴠᴏ", [
                    f"Se eliminarán aproximadamente {total} archivos",
                    "subidos a la nube por los usuarios.",
                    "",
                    "Esta acción no se puede deshacer.",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("✅ ʙᴏʀʀᴀʀ ᴛᴏᴅᴏ", callback_data="admin:cloud_all_yes")],
                    [btn("❌ ᴄᴀɴᴄᴇʟᴀʀ", callback_data="admin:back")],
                ]),
            )
            return

        if query.data == "admin:cloud_all_yes":
            total, deleted, failed, affected = await clear_all_registered_cloud_files(context.application)
            if failed == 0:
                schedule_data_backup(context.application, "borrado global de archivos de nube")
            await edit_query_message_text(query.message,
                card("✅ ʙᴏʀʀᴀᴅᴏ ᴅᴇ ɴᴜʙᴇ ᴄᴏᴍᴘʟᴇᴛᴀᴅᴏ", [
                    f"Archivos encontrados: {total}",
                    f"Eliminados: {deleted}",
                    f"Fallos: {failed}",
                    f"Usuarios afectados: {affected}" if failed == 0 else "El historial se conservó para reintentar.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if query.data in {"admin:block", "admin:unblock"}:
            context.user_data["admin_state"] = {
                "step": "admin_block_user" if query.data == "admin:block" else "admin_unblock_user"
            }
            action = "bloquear" if query.data == "admin:block" else "desbloquear"
            await edit_query_message_text(query.message,
                card("🛡️ ɢᴇꜱᴛɪᴏɴᴀʀ ᴀᴄᴄᴇꜱᴏ", [
                    f"Envía el ID del usuario que deseas {action}.",
                    "Solo se aceptan IDs numéricos positivos.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("⚠️ ʙᴏʀʀᴀᴅᴏ ɢʟᴏʙᴀʟ", [
                    f"Se eliminarán {total_entries} historiales,",
                    f"{total_deliveries} entregas de app y {completed_jobs} tareas completas,",
                    "junto con sus archivos de ToDus S3.",
                    "",
                    "Esta acción no se puede deshacer.",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("✅ ʙᴏʀʀᴀʀ ᴛᴏᴅᴏ", callback_data="admin:all_history_yes")],
                    [btn("❌ ᴄᴀɴᴄᴇʟᴀʀ", callback_data="admin:back")],
                ]),
            )
            return

        if query.data == "admin:all_history_yes":
            total, deleted, failed, affected = await clear_all_registered_cloud_files(context.application)
            if not failed:
                schedule_data_backup(context.application, "borrado global de historial")
            await edit_query_message_text(query.message,
                card("⚠️ ʙᴏʀʀᴀᴅᴏ ᴘᴀʀᴄɪᴀʟ" if failed else "✅ ʜɪꜱᴛᴏʀɪᴀʟ ʙᴏʀʀᴀᴅᴏ", [
                    f"Usuarios afectados: {affected}" if not failed else "El historial se conservó para reintentar.",
                    f"Enlaces eliminados: {deleted} de {total}",
                    f"Fallos: {failed}",
                    "",
                    "El historial local quedó vacío." if not failed else "Corrige el almacenamiento y vuelve a intentarlo.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("📢 ᴅɪꜰᴜꜱɪóɴ", [
                    "Elige dónde quieres enviar el anuncio.", "",
                    "Usuarios + canal: envía a usuarios registrados y al canal.",
                    f"Solo canal: publica únicamente en {GLOBAL_BROADCAST_CHANNEL}.",
                    "La difusión no saldrá hasta que la confirmes.",
                ]),
                reply_markup=broadcast_destination_keyboard(),
            )
            return

        if query.data == "admin:report":
            await edit_query_message_text(query.message,
                admin_report_text(),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("🔍 ᴄᴏɴꜱᴜʟᴛᴀʀ ᴜꜱᴜᴀʀɪᴏ", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if query.data == "admin:premium_status":
            context.user_data["admin_state"] = {"step": "premium_status_user"}
            await edit_query_message_text(query.message,
                card("👑 ᴇꜱᴛᴀᴅᴏ ᴘʀᴇᴍɪᴜᴍ", [
                    "Envía el ID numérico de Telegram",
                    "para consultar si tiene Premium activo",
                    "y si su código ya fue validado",
                    "en el móvil vinculado.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if query.data.startswith("admin:premium_reissue:"):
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
                card("🔐 ᴄóᴅɪɢᴏ ᴘʀᴇᴍɪᴜᴍ", [
                    f"ID: {{mono:{target_id}}}",
                    "Código para entregar al usuario:",
                    f"{{mono:{activation_code}}}",
                    "Válido solo para su ID y el móvil",
                    "que lo verifique primero.",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                    card("🆓 ᴀꜱɪɢɴᴀʀ ɢʀᴀᴛɪꜱ", lines),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                    card(f"⏳ ᴛɪᴇᴍᴘᴏ · {plan['display']}", lines),
                    reply_markup=admin_duration_keyboard(plan_key),
                )
            return

        if query.data.startswith("admin:premium_offer:"):
            days = int(query.data.split(":")[-1])
            prices = {15: "250 CUP", 20: "300 CUP", 30: "500 CUP"}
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
                card("🧾 ᴀᴄᴛɪᴠᴀʀ ᴄᴏᴍᴘʀᴀ", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("🆔 ɪɴɢʀᴇꜱᴀʀ ᴜꜱᴜᴀʀɪᴏ", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("✏️ ᴅíᴀꜱ ᴘᴇʀꜱᴏɴᴀʟɪᴢᴀᴅᴏꜱ", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
            offer_prices = {15: 250, 20: 300, 30: 500}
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
                card("✅ ᴄᴏɴꜰɪʀᴍᴀʀ ᴄᴏᴍᴘʀᴀ", lines),
                reply_markup=InlineKeyboardMarkup([
                    [btn("✅ ᴄᴏɴꜰɪʀᴍᴀʀ", callback_data=f"admin:confirm_plan:{plan_key}:{days}:{target_id}")],
                    [btn("❌ ᴄᴀɴᴄᴇʟᴀʀ", callback_data="admin:back")],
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
            offer_prices = {15: 250, 20: 300, 30: 500}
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
                card("✅ ᴘʟᴀɴ ᴀꜱɪɢɴᴀᴅᴏ", lines_admin),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )

            if plan_key == "premium":
                channel_lines = [
                    "✅ ᴀᴜᴛᴏʀɪᴢᴀᴄɪóɴ ᴄᴏɴꜰɪʀᴍᴀᴅᴀ",
                    f"👤 ᴄᴏᴍᴘʀᴀᴅᴏʀ: {custom_name}",
                    f"🆔 ɪᴅ: {target_id}",
                    f"👑 ᴘʟᴀɴ: {plan['display']}",
                    f"📅 ᴅᴜʀᴀᴄɪóɴ: {f'{days} días' if days > 0 else 'Permanente'}",
                    "∞ ᴅᴇꜱᴄᴀʀɢᴀꜱ ꜱɪɴ ʟíᴍɪᴛ",
                    "📦 ᴇɴᴛʀᴇɢᴀ ᴅɪʀᴇᴄᴛᴀ ᴘᴏʀ ᴛᴏᴅᴜꜱ",
                    f"💳 ᴘᴀɢᴏ: {payment_method}",
                    f"💰 ᴘʀᴇᴄɪᴏ: {price_cup} CUP",
                ]
                await publish_channel_notice(
                    context.bot,
                    "💰 ᴘʟᴀɴ ᴘʀᴇᴍɪᴜᴍ ᴀᴄᴛɪᴠᴀᴅᴏ",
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
                box_user = card("👑 ᴘʟᴀɴ ᴀᴄᴛɪᴠᴀᴅᴏ", user_msg_lines)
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
        box = card("📊 ᴍɪ ᴄᴜᴏᴛᴀ", quota_lines(user.id))
        await edit_query_message_text(query.message,
            f"{box}\n\n{BOT_FOOTER}",
            reply_markup=home_keyboard(),
        )
        return

    if query.data == "downloads":
        context.user_data.pop("download_delivery_mode", None)
        context.user_data.pop("pending_platform_download", None)
        await edit_query_message_text(query.message, download_menu_text(), reply_markup=download_menu_keyboard())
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
                card("❌ ᴅᴇꜱᴄᴀʀɢᴀ ᴄᴀɴᴄᴇʟᴀᴅᴀ", ["No se encolaron los enlaces."]),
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
                compress_after_download=bool(pending.get("compress")),
                delivery_mode=pending.get("delivery_mode"),
                video_quality=selected_quality,
                audio_only=audio_only,
                audio_quality=selected_audio_quality,
            )
        context.user_data.pop("download_delivery_mode", None)
        await edit_query_message_text(
            query.message,
            card("✅ ꜰᴏʀᴍᴀᴛᴏ ᴇʟᴇɢɪᴅᴏ", [
                "Se procesó la selección.",
                "Revisa los mensajes de cola de cada enlace.",
            ]),
            reply_markup=home_keyboard(),
        )
        return

    if query.data in {"download:telegram", "download:url"}:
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
        rows.append([btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")])
        lines = [task_summary(j) for j in jobs] if jobs else ["No hay tareas activas."]
        await edit_query_message_text(query.message,
            card("📋 ᴄᴏʟᴀ", lines), reply_markup=InlineKeyboardMarkup(rows),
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
                card("📜 ʜɪꜱᴛᴏʀɪᴀʟ", ["No tienes historial", "todavía."]),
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
        rows.append([btn("🗑️ ʙᴏʀʀᴀʀ ʜɪꜱᴛᴏʀɪᴀʟ", callback_data="history:delete_menu")])
        rows.append([btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")])
        box = card("📜 ʜɪꜱᴛᴏʀɪᴀʟ", lines)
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
            card("✅ ᴀʀᴄʜɪᴠᴏ ʙᴏʀʀᴀᴅᴏ", [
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
                card("🗑️ ʙᴏʀʀᴀʀ ʜɪꜱᴛᴏʀɪᴀʟ", ["No hay registros", "para eliminar."]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ʜɪꜱᴛᴏʀɪᴀʟ", callback_data="open_history")]]),
            )
            return
        lines = ["Selecciona qué registro", "quieres eliminar:", ""]
        rows = []
        for number, entry in enumerate(entries, 1):
            name = (entry.get("filename") or "Archivo")[:24]
            lines.append(f"{number}. {name}")
            rows.append([btn(f"🗑️ ᴇʟɪᴍɪɴᴀʀ {number}", callback_data=f"history:delete:{number - 1}")])
        rows.append([btn("🧹 ʙᴏʀʀᴀʀ ᴛᴏᴅᴏ ᴇʟ ʜɪꜱᴛᴏʀɪᴀʟ", callback_data="history:clear:confirm")])
        rows.append([btn("⬅️ ʜɪꜱᴛᴏʀɪᴀʟ", callback_data="open_history")])
        await edit_query_message_text(query.message,
            card("🗑️ ʙᴏʀʀᴀʀ ʜɪꜱᴛᴏʀɪᴀʟ", lines),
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
                card("📜 ʜɪꜱᴛᴏʀɪᴀʟ", ["El registro fue eliminado.", "No quedan descargas guardadas."]),
                reply_markup=home_keyboard(),
            )
            return
        rows = []
        lines = ["Selecciona qué registro", "quieres eliminar:", ""]
        for number, entry in enumerate(entries, 1):
            name = (entry.get("filename") or "Archivo")[:24]
            lines.append(f"{number}. {name}")
            rows.append([btn(f"🗑️ ᴇʟɪᴍɪɴᴀʀ {number}", callback_data=f"history:delete:{number - 1}")])
        rows.append([btn("🧹 ʙᴏʀʀᴀʀ ᴛᴏᴅᴏ ᴇʟ ʜɪꜱᴛᴏʀɪᴀʟ", callback_data="history:clear:confirm")])
        rows.append([btn("⬅️ ʜɪꜱᴛᴏʀɪᴀʟ", callback_data="open_history")])
        await edit_query_message_text(query.message, card("🗑️ ʙᴏʀʀᴀʀ ʜɪꜱᴛᴏʀɪᴀʟ", lines), reply_markup=InlineKeyboardMarkup(rows))
        return

    if query.data == "history:clear:confirm":
        await edit_query_message_text(query.message,
            card("⚠️ ᴄᴏɴꜰɪʀᴍᴀʀ", [
                "¿Borrar todo el historial?",
                "",
                "Se borrarán los registros",
                "y también sus archivos",
                "guardados en ToDus.",
            ]),
            reply_markup=InlineKeyboardMarkup([
                [btn("✅ ʙᴏʀʀᴀʀ ᴛᴏᴅᴏ", callback_data="history:clear:yes")],
                [btn("❌ ᴄᴀɴᴄᴇʟᴀʀ", callback_data="history:delete_menu")],
            ]),
        )
        return

    if query.data == "history:clear:yes":
        total, deleted, cleared = await clear_personal_cloud_history(user.id, context.application)
        if not cleared:
            await edit_query_message_text(query.message,
                card("⚠️ ɴᴏ ꜱᴇ ᴘᴜᴅᴏ ʙᴏʀʀᴀʀ", [
                    "Algunos archivos siguen en la nube.",
                    "El historial no se eliminó para no perder sus enlaces.",
                    "Inténtalo de nuevo en unos segundos.",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("🧹 ʀᴇɪɴᴛᴇɴᴛᴀʀ", callback_data="history:clear:confirm")],
                    [btn("🏠 ɪɴɪᴄɪᴏ", callback_data="home")],
                ]),
            )
            return
        schedule_data_backup(context.application, "borrado total del historial")
        await edit_query_message_text(query.message,
            card("✅ ʜɪꜱᴛᴏʀɪᴀʟ ʙᴏʀʀᴀᴅᴏ", ["El historial ha sido borrado con éxito."]),
            reply_markup=home_keyboard(),
        )
        return

    if query.data == "history:back":
        await edit_query_message_text(query.message,
            card("📜 ʜɪꜱᴛᴏʀɪᴀʟ", ["Vuelve a abrir /historial", "para ver tus registros."]),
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
                await _edit_task_status(job, card("🔄 ʀᴇᴀɴᴜᴅᴀɴᴅᴏ", ["Reanudando partes..."]))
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
                card("🗑️ ᴀʀᴄʜɪᴠᴏ ᴇʟɪᴍɪɴᴀᴅᴏ", [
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
                card("💬 ꜱᴏᴘᴏʀᴛᴇ", ["No disponible actualmente."]),
                reply_markup=main_keyboard(user.id),
            )
            return
        context.user_data["awaiting_support"] = True
        await edit_query_message_text(query.message,
            card("💬 ꜱᴏᴘᴏʀᴛᴇ", [
                "Escribe tu mensaje y",
                "se lo enviaré directo",
                "al administrador.",
            ]),
            reply_markup=contact_keyboard(),
        )
    elif query.data == "home":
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
            text=card("📩 ʀᴇꜱᴘᴜᴇꜱᴛᴀ ᴅᴇ ꜱᴏᴘᴏʀᴛᴇ", [response]),
        )
        await message.reply_text(sc("✅ Mensaje enviado."))
    except Exception:
        log.exception("No se pudo responder a %s", target)
        await message.reply_text(sc("❌ No se pudo enviar el mensaje."))


# ═══════════════════════════════════════════════════════════════
#  MANEJADORES DE TEXTO Y MULTIMEDIA
# ═══════════════════════════════════════════════════════════════
def _parse_tool_clock(value: str) -> int:
    parts = value.strip().split(":")
    if len(parts) not in {2, 3} or not all(part.isdigit() for part in parts):
        raise ValueError("hora inválida")
    parts = [int(part) for part in parts]
    if len(parts) == 2:
        minutes, seconds = parts
        if seconds >= 60:
            raise ValueError("segundos inválidos")
        return minutes * 60 + seconds
    hours, minutes, seconds = parts
    if minutes >= 60 or seconds >= 60:
        raise ValueError("hora inválida")
    return hours * 3600 + minutes * 60 + seconds


async def _send_premium_tool_file(bot_obj, chat_id: int, path: Path, filename: str) -> None:
    with path.open("rb") as handle:
        await bot_obj.send_document(chat_id=chat_id, document=handle, filename=filename,
                                     read_timeout=600, write_timeout=3600, connect_timeout=60)


async def _process_premium_tool_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    mode = context.user_data.get("premium_tool_mode")
    message = update.effective_message
    user = update.effective_user
    if not mode or not message or not user:
        return False
    if not (is_owner(user.id) or get_user_plan(user.id) == "premium"):
        context.user_data.pop("premium_tool_mode", None)
        await message.reply_text(sc("Estas herramientas son exclusivas de Premium."))
        return True
    try:
        source, filename, _ = await download_telegram_media(message, local_bot_api=True)
        if mode == "subtitles":
            output, name = await asyncio.to_thread(extract_embedded_subtitles, source, filename)
            await _send_premium_tool_file(context.bot, user.id, output, name)
            await message.reply_text(sc("✅ Subtítulos extraídos en formato SRT."), reply_markup=main_keyboard(user.id))
            cleanup_tool_directory(output.parent)
            source.unlink(missing_ok=True)
            context.user_data.pop("premium_tool_mode", None)
            return True
        if mode == "cut":
            start = int(context.user_data.pop("premium_tool_start", 0))
            end = int(context.user_data.pop("premium_tool_end", 0))
            output, name = await asyncio.to_thread(cut_video, source, filename, start, end)
            await _send_premium_tool_file(context.bot, user.id, output, name)
            await message.reply_text(sc("✅ Video cortado correctamente."), reply_markup=main_keyboard(user.id))
            cleanup_tool_directory(output.parent)
            source.unlink(missing_ok=True)
            context.user_data.pop("premium_tool_mode", None)
            return True
        if mode in {"images", "join"}:
            directory = context.user_data.get("premium_tool_directory")
            if not directory:
                directory = tempfile.mkdtemp(prefix="premium-tool-")
                context.user_data["premium_tool_directory"] = directory
            target = Path(directory) / clean_filename(filename, "archivo")
            shutil.move(str(source), str(target))
            files = context.user_data.setdefault("premium_tool_files", [])
            files.append({"path": str(target), "name": filename})
            if len(files) >= 20:
                context.user_data["premium_tool_finish_requested"] = True
            await message.reply_text(sc(f"✅ Archivo añadido ({len(files)}). Pulsa TERMINAR cuando quieras procesarlo."))
            return True
    except Exception as exc:
        log.warning("Herramienta Premium falló para user=%s: %s", user.id, type(exc).__name__)
        await message.reply_text(sc(f"❌ No se pudo procesar el archivo: {exc}"), reply_markup=main_keyboard(user.id))
        context.user_data.pop("premium_tool_mode", None)
        return True
    return False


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

    if context.user_data.get("premium_tool_mode") == "cut":
        raw = (message.text or "").replace("–", "-").replace("—", "-")
        try:
            start_raw, end_raw = [part.strip() for part in raw.split("-", 1)]
            start, end = _parse_tool_clock(start_raw), _parse_tool_clock(end_raw)
            if end <= start:
                raise ValueError
            context.user_data["premium_tool_start"] = start
            context.user_data["premium_tool_end"] = end
            await message.reply_text(sc("✅ Rango guardado. Ahora envía el video."))
        except ValueError:
            await message.reply_text(sc("Usa el formato HH:MM:SS-HH:MM:SS, por ejemplo 00:01:30-00:03:45."))
        return

    text = (message.text or "").strip()

    admin_state = context.user_data.get("admin_state")
    if admin_state and is_admin(user.id):
        step = admin_state.get("step")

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
                card("📎 ᴀᴅᴊᴜɴᴛᴏ ᴏᴘᴄɪᴏɴᴀʟ", [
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
                card("🛡️ ᴀᴄᴄᴇꜱᴏ ᴀᴄᴛᴜᴀʟɪᴢᴀᴅᴏ", [f"ID: {{mono:{target_id}}}", detail]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("💵 ᴍᴏɴᴛᴏ ᴅᴇ ꜱᴀʟᴅᴏ", [
                    f"ID: {{mono:{target_id}}}",
                    "Envía ahora la cantidad",
                    "entera de pesos a acreditar.",
                    "",
                    "Ejemplo: 250",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("⚠️ ᴄᴏɴꜰɪʀᴍᴀʀ ꜱᴀʟᴅᴏ", [
                    f"ID: {{mono:{target_id}}}",
                    f"Cantidad: {amount}$",
                    "",
                    "¿Confirmas esta acreditación?",
                ]),
                reply_markup=InlineKeyboardMarkup([
                    [btn("✅ ᴄᴏɴꜰɪʀᴍᴀʀ", callback_data=f"admin:confirm_balance:{target_id}:{amount}")],
                    [btn("❌ ᴄᴀɴᴄᴇʟᴀʀ", callback_data="admin:back")],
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
            body = text[:3500]
            if not body:
                await message.reply_text(sc("El mensaje no puede estar vacío."))
                return
            total, sent, failed, channel_sent = await broadcast_admin_message(context.bot, body)
            await message.reply_text(
                card("📢 ᴅɪꜰᴜꜱɪóɴ ᴛᴇʀᴍɪɴᴀᴅᴀ", [
                    f"Usuarios registrados: {total}",
                    f"Entregados a usuarios: {sent}",
                    f"No entregados a usuarios: {failed}",
                    f"Canal {GLOBAL_BROADCAST_CHANNEL}: {'publicado' if channel_sent else 'no publicado; revisa permisos del bot'}",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if step == "premium_status_user":
            context.user_data.pop("admin_state", None)
            try:
                target_id = int(text)
                if target_id <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(
                    card("❌ ᴇʀʀᴏʀ", ["Envía un ID numérico válido."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
            if plan_key in {"premium", "owner"}:
                markup_rows.append([btn("🔐 ʀᴇᴇᴍɪᴛɪʀ ᴄóᴅɪɢᴏ", callback_data=f"admin:premium_reissue:{target_id}")])
            markup_rows.append([btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")])
            await message.reply_text(
                card("👑 ᴇꜱᴛᴀᴅᴏ ᴘʀᴇᴍɪᴜᴍ", lines),
                reply_markup=InlineKeyboardMarkup(markup_rows),
            )
            return

        if step == "check_user":
            context.user_data.pop("admin_state", None)
            try:
                target_id = int(text)
            except ValueError:
                await message.reply_text(
                    card("❌ ᴇʀʀᴏʀ", ["Envía un ID numérico válido."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("🔍 ɪɴꜰᴏ ᴜꜱᴜᴀʀɪᴏ", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if step == "awaiting_custom_days":
            try:
                days = int(text)
                if days <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(
                    card("❌ ᴇʀʀᴏʀ", ["Ingresa un número de días mayor a 0."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("🆔 ɪɴɢʀᴇꜱᴀʀ ᴜꜱᴜᴀʀɪᴏ", lines),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if step == "awaiting_user_id":
            try:
                target_id = int(text)
                if target_id <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(
                    card("❌ ᴇʀʀᴏʀ", ["Envía un ID numérico válido."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("🏷️ ɴᴏᴍʙʀᴇ ᴘᴇʀꜱᴏɴᴀʟɪᴢᴀᴅᴏ", [
                    f"ID: {{mono:{target_id}}}",
                    "",
                    "Escribe un nombre para",
                    "identificar a este comprador",
                    "en tu panel y reporte.",
                    "",
                    "Ejemplo: Cliente de Camagüey",
                ]),
                reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
            )
            return

        if step == "awaiting_custom_name":
            custom_name = text.strip()[:80]
            if not custom_name:
                await message.reply_text(
                    card("❌ ɴᴏᴍʙʀᴇ ᴠᴀᴄíᴏ", ["Escribe un nombre personalizado válido."]),
                    reply_markup=InlineKeyboardMarkup([[btn("⬅️ ᴘᴀɴᴇʟ ᴀᴅᴍɪɴ", callback_data="admin:back")]]),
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
                card("💳 ᴍéᴛᴏᴅᴏ ᴅᴇ ᴘᴀɢᴏ", [
                    f"Nombre: {custom_name}",
                    f"ID: {{mono:{target_id}}}",
                    "",
                    "¿Cómo realizó el pago",
                    "este comprador?",
                ]),
                reply_markup=admin_payment_method_keyboard(),
            )
            return

    if context.user_data.get("awaiting_todus_number"):
        number = _normalize_todus_number(text)
        if not re.fullmatch(r"53\d{8}", number):
            await message.reply_text(card("❌ ɴúᴍᴇʀᴏ ɪɴᴠáʟɪᴅᴏ", [
                "Envía un número cubano válido.",
                "Ejemplo: 5358449084",
            ]), reply_markup=todus_registration_keyboard())
            return
        set_user_todus_number(user.id, number)
        context.user_data.pop("awaiting_todus_number", None)
        schedule_data_backup(context.application, "registro de número ToDus")
        await message.reply_text(card("✅ ɴúᴍᴇʀᴏ ᴛᴏᴅᴜꜱ ɢᴜᴀʀᴅᴀᴅᴏ", [
            f"Número: {{mono:{number}}}",
            "",
            "Ahora envía el archivo o enlace",
            "y se entregará en tu chat de ToDus.",
        ]), reply_markup=home_keyboard())
        return

    if context.user_data.get("awaiting_support"):
        owner_id = parse_owner_id()
        if not owner_id:
            context.user_data.pop("awaiting_support", None)
            await message.reply_text(sc("Soporte no disponible."))
            return
        body = text[:3000]
        username = f"@{user.username}" if user.username else "(sin alias)"
        try:
            await context.bot.send_message(
                chat_id=owner_id,
                text=(
                    f"📩 Nuevo mensaje de soporte\n"
                    f"👤 De: {username}\n"
                    f"🆔 ID: <code>{user.id}</code>\n\n"
                    f"{body}\n\n"
                    f"👉 Responde con:\n<code>/reply {user.id} tu respuesta</code>"
                ),
                parse_mode="HTML",
            )
            context.user_data.pop("awaiting_support", None)
            await message.reply_text(
                card("✅ ᴇɴᴠɪᴀᴅᴏ", ["Tu mensaje ha sido", "enviado al admin."]),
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
    if not context.user_data.get("premium_compress_mode") and not await require_todus_number(
        update, context, delivery_mode,
    ):
        return
    compress_mode = bool(context.user_data.pop("premium_compress_mode", False))
    if compress_mode and not (is_owner(user.id) or get_user_plan(user.id) == "premium"):
        await message.reply_text(sc("El Compresor Premium es exclusivo de Premium."))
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
                    compress_after_download=compress_mode,
                    delivery_mode=delivery_mode,
                )
        if platform_urls:
            context.user_data["pending_platform_download"] = {
                "urls": platform_urls,
                "delivery_mode": delivery_mode,
                "compress": compress_mode,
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
    if await _process_premium_tool_media(update, context):
        return
    allowed: set[int] = context.application.bot_data["allowed_users"]
    if allowed and user.id not in allowed and not is_owner(user.id):
        await message.reply_text(sc("Bot limitado a usuarios autorizados."))
        return
    delivery_mode = "todus"
    if not context.user_data.get("premium_compress_mode") and not await require_todus_number(
        update, context, delivery_mode,
    ):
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
    compress_mode = bool(context.user_data.pop("premium_compress_mode", False))
    if compress_mode and not (is_owner(user.id) or get_user_plan(user.id) == "premium"):
        await message.reply_text(sc("El Compresor Premium es exclusivo de Premium."))
        return
    await enqueue_transfer(
        update, context, source_kind="media",
        compress_after_download=compress_mode,
    )
    context.user_data.pop("download_delivery_mode", None)


# ═══════════════════════════════════════════════════════════════
#  INICIALIZACIÓN Y ARRANQUE DEL BOT
# ═══════════════════════════════════════════════════════════════
def schedule_data_backup(application: Application, reason: str = "cambio de datos") -> None:
    """Programa una única copia cifrada para el último cambio de estado."""
    backup_chat_id = configured_backup_chat_id()
    layout = application.bot_data.get("telegram_backup_layout")
    current = application.bot_data.get("telegram_backup_pending_task")
    if not backup_chat_id or layout is None:
        return
    if application.bot_data.get("telegram_backup_hold"):
        log.warning("Respaldo automático pausado para no sustituir una copia no restaurada; cambio=%s. Ejecuta /backup tras revisar el estado.", reason)
        return
    async def run() -> None:
        lock = application.bot_data.get("telegram_backup_lock")
        if lock is None:
            lock = asyncio.Lock()
            application.bot_data["telegram_backup_lock"] = lock
        async with lock:
            try:
                await backup_to_telegram(
                    application.bot,
                    getattr(application.bot, "token", ""),
                    backup_chat_id,
                    layout,
                    logger=log,
                )
                log.info("Respaldo automático completado: %s", reason)
            except Exception as exc:
                log.warning("Respaldo automático omitido (%s, %s).", reason, type(exc).__name__)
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
    return card("⛔ ʙʟᴏǫᴜᴇᴏ ᴘᴏʀ ᴀᴄᴛᴜᴀʟɪᴢᴀᴄɪóɴ", lines)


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
        persist_todus_bot_phone()
        backup_hold = (
            restore_failed
            or (restore_found and restored_files == 0)
            or (restore_pointer_exists and not restore_found)
        )
        application.bot_data["telegram_backup_hold"] = backup_hold
        if backup_hold:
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
                    await backup_to_telegram(
                        application.bot,
                        getattr(application.bot, "token", ""),
                        backup_chat_id,
                        backup_layout,
                        logger=log,
                    )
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

    identity = await application.bot.get_me()
    application.bot_data["bot_username"] = identity.username or os.getenv("BOT_USERNAME", "jk_down_bot")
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
    await application.bot.set_my_commands([
        BotCommand("start", sc("abrir menú")),
        BotCommand("descargas", sc("menú de descargas")),
        BotCommand("ayuda", sc("ver ayuda")),
        BotCommand("cola", sc("tareas en curso")),
        BotCommand("historial", sc("historial de descargas")),
        BotCommand("micuota", sc("ver mi plan y cuota")),
        BotCommand("id", sc("ver mi id numérico")),
        BotCommand("app", sc("vincular Tod4S3 Sync")),
        BotCommand("backup", sc("probar respaldo")),
    ])
    log.info("Comandos del bot registrados correctamente")
    if backup_chat_id and not application.bot_data.get("telegram_backup_hold"):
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
        if backup_chat_id and not application.bot_data.get("telegram_backup_hold"):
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
    from web_store import configure_app_task_bridge

    configure_app_task_bridge(None)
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
    if backup_layout and backup_chat_id and not application.bot_data.get("telegram_backup_hold"):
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


def sync_app_profile(user_id: int) -> dict:
    entry = get_user_plan_entry(user_id)
    plan = str(entry.get("plan", "free"))
    expires_label, remaining_days = get_plan_expiry_info(user_id)
    profile = {
        "premium": is_owner(user_id) or plan == "premium",
        "plan": plan,
        "expires": expires_label or "",
        "expires_at": str(entry.get("expires_at", "")),
        "days_remaining": remaining_days,
    }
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
            return {"ok": False, "error": "delivery_state_ambiguous",
                    "message": "La entrega no tiene una lista válida de partes; no se borró nada."}, 409
        if len(messages) != len(expected_parts):
            return {"ok": False, "error": "delivery_messages_incomplete",
                    "message": "Faltan IDs de mensajes ToDus para una o más partes de esta entrega antigua; no se borró ninguna parte."}, 409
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
        for row in deliveries:
            if not isinstance(row, dict) or row.get("storage_backend") != "todus_native":
                continue
            task_id = row.get("task_id")
            parts = row.get("parts")
            if (not isinstance(task_id, str) or not task_id.strip()
                    or row.get("remote_delete_supported") is not True
                    or not isinstance(parts, list) or not parts
                    or len(todus_messages_for_delivery(user_id, task_id)) != len(parts)):
                return {"ok": False, "error": "todus_delivery_not_deletable",
                        "message": "Hay una entrega ToDus antigua sin referencias seguras de borrado; no se vació el historial."}, 409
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
        return {"ok": True, "deleted_files": len(ordered_urls) + native_deleted,
                "deleted_records": len(entries) + len(deliveries)}, 200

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
                text=card("⏳ ᴇɴ ᴄᴏʟᴀ", ["Solicitud desde Tod4S3 Sync", "Esperando turno..."]),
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
            await status_message.edit_text(card("🚫 ᴄᴜᴘᴏ ᴄᴏᴍᴘʟᴇᴛᴏ", [
                f"Tu plan permite {queue_limit} tareas en cola.",
                "Espera a que termine una y vuelve a intentarlo.",
            ]))
            return {"ok": False, "error": "queue_limit",
                    "message": f"Tu plan permite {queue_limit} tareas en cola."}, 429
        ensure_task_workers(application)
        await _edit_task_status(job, card("⏳ ᴇɴ ᴄᴏʟᴀ", ["Solicitud desde Tod4S3 Sync", "Esperando turno..."]))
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
        start_store_server(profile_checker=sync_app_profile, profile_photo_checker=sync_app_profile_photo)
    except Exception:
        log.exception("No se pudo iniciar la tienda web de Railway")
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or TELEGRAM_BOT_TOKEN.strip()
    if not token:
        raise RuntimeError("Falta TELEGRAM_BOT_TOKEN en el entorno o archivo")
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
    application.add_handler(CommandHandler("top", top_command))
    application.add_handler(CommandHandler("backup", backup_command))
    application.add_handler(CommandHandler("jkadmin", jkadmin_command))
    application.add_handler(CommandHandler("reply", owner_reply_command))
    application.add_handler(CallbackQueryHandler(button_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_app_support_keywords), group=-1)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    media_filters = (
        filters.Document.ALL | filters.VIDEO | filters.AUDIO
        | filters.PHOTO | filters.ANIMATION | filters.VIDEO_NOTE | filters.VOICE
    )
    application.add_handler(MessageHandler(media_filters, handle_media))
    log.info("JK bot completamente inicializado y listo")
    application.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
