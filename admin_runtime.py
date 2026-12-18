"""Bridge seguro entre la API Admin y las funciones actuales del bot."""
from __future__ import annotations

import asyncio
import html
import re
import time
from datetime import datetime, timezone
from typing import Any

import admin_api
import sync_api


def _text(value: object, limit: int = 240) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f]", " ", str(value or ""))
    return " ".join(cleaned.split())[:limit]


def _item(label: str, value: object, detail: str = "") -> dict[str, str]:
    result = {"label": _text(label, 80), "value": _text(value, 240)}
    if detail:
        result["detail"] = _text(detail, 500)
    return result


def _field(name: str, label: str, kind: str = "text", required: bool = True) -> dict[str, Any]:
    if kind == "number":
        kind = "integer"
    return {"name": name, "label": label, "type": kind, "required": required}


def _action(action_id: str, label: str, fields: list[dict[str, Any]] | None = None,
            *, danger: bool = False, confirm: str | bool = False) -> dict[str, Any]:
    return {"id": action_id, "label": label, "fields": fields or [],
            "danger": danger, "confirm": confirm}


def _require_admin(bot: Any, user_id: int) -> None:
    if not bot.is_admin(int(user_id)):
        raise PermissionError("admin_required")


def _require_owner(bot: Any, user_id: int) -> None:
    _require_admin(bot, user_id)
    if not bot.is_owner(int(user_id)):
        raise PermissionError("owner_required")


def _sections(bot: Any, user_id: int) -> list[dict[str, str]]:
    _require_admin(bot, user_id)
    sections = [
        ("overview", "Inicio"),
        ("bot_users", "Usuarios del bot"),
        ("apk_users", "Control de la APK"),
        ("plans", "Planes Premium"),
        ("store", "Tienda"),
        ("orders", "Pedidos"),
        ("support", "Soporte"),
        ("deliveries", "Entregas"),
        ("queue", "Cola"),
        ("referrals", "Referidos y saldo"),
        ("stats", "Estadísticas"),
        ("announcements", "Avisos"),
        ("backups", "Respaldos"),
    ]
    result = [{"id": key, "title": title} for key, title in sections]
    if bot.is_owner(int(user_id)):
        result.append({"id": "admins", "title": "Administradores"})
    return result


def _queue_snapshot(application: Any) -> tuple[list[Any], int, int]:
    manager = application.bot_data.get("task_queue")
    if manager is None:
        return [], 0, 0
    states = {"queued", "downloading", "uploading", "cancelling", "paused"}
    jobs = [job for job in manager.jobs.values() if getattr(job, "state", "") in states]
    queued = sum(1 for job in jobs if getattr(job, "state", "") == "queued")
    active = sum(1 for job in jobs if getattr(job, "state", "") in {"downloading", "uploading", "cancelling"})
    jobs.sort(key=lambda job: getattr(job, "created_at", 0), reverse=True)
    return jobs[:25], queued, active


def _actions_for(bot: Any, user_id: int, section: str) -> list[dict[str, Any]]:
    _require_admin(bot, user_id)
    confirmation = lambda phrase: _field("confirm_text", f"Escribe {phrase} para confirmar", required=True)
    if section == "bot_users":
        return [
            _action("bot_block_user", "Bloquear usuario del bot", [
                _field("user_id", "ID de Telegram", "number"), confirmation("BLOQUEAR")
            ], danger=True, confirm="Se bloqueará el acceso del usuario al bot."),
            _action("bot_unblock_user", "Desbloquear usuario del bot", [
                _field("user_id", "ID de Telegram", "number"), confirmation("DESBLOQUEAR")
            ], confirm="Confirma que deseas retirar el bloqueo."),
            _action("set_user_plan", "Asignar o cambiar plan", [
                _field("user_id", "ID de Telegram", "number"),
                _field("plan", "Plan: free, vip_basic, vip_medium o premium"),
                _field("days", "Duración en días (0 = permanente)", "number"),
                confirmation("ACTIVAR"),
            ], danger=True, confirm="El plan del usuario será actualizado."),
        ]
    if section == "apk_users":
        return [
            _action("apk_ban_user", "Bloquear acceso a la APK", [
                _field("user_id", "ID de Telegram", "number"), confirmation("BLOQUEAR")
            ], danger=True, confirm="Se bloquearán la cuenta APK y los dispositivos asociados."),
            _action("apk_unban_user", "Quitar bloqueo APK", [
                _field("user_id", "ID de Telegram", "number"), confirmation("DESBLOQUEAR")
            ], confirm="Confirma que deseas restablecer el acceso a la APK."),
        ]
    if section == "plans":
        return [_action("set_user_plan", "Asignar o cambiar plan", [
            _field("user_id", "ID de Telegram", "number"),
            _field("plan", "Plan: free, vip_basic, vip_medium o premium"),
            _field("days", "Duración en días (0 = permanente)", "number"),
            confirmation("ACTIVAR"),
        ], danger=True, confirm="Esta acción modifica el plan vigente del usuario.")]
    if section == "store":
        return [
            _action("store_create_manual_plan", "Añadir plan manual", [
                _field("title", "Nombre del plan"),
                _field("days", "Duración en días", "number"),
                _field("price_cup", "Precio CUP", "number"),
                _field("referral_price", "Precio con saldo de referidos (0 si no aplica)", "number"),
                confirmation("CREAR"),
            ], confirm="Se publicará un nuevo plan manual en la Tienda."),
            _action("store_toggle_active", "Activar / pausar publicación", [
                _field("product_id", "ID del producto")
            ]),
            _action("store_toggle_bot", "Mostrar / ocultar en el bot", [
                _field("product_id", "ID del producto")
            ]),
            _action("store_toggle_app", "Mostrar / ocultar en Sync", [
                _field("product_id", "ID del producto")
            ]),
            _action("store_update_price", "Cambiar precio CUP", [
                _field("product_id", "ID del producto"),
                _field("price_cup", "Nuevo precio CUP", "number"),
                confirmation("CAMBIAR"),
            ], confirm="Confirma el cambio de precio; se aplicará a pedidos nuevos."),
            _action("store_delete_product", "Eliminar publicación", [
                _field("product_id", "ID del producto"), confirmation("ELIMINAR")
            ], danger=True, confirm="La publicación se eliminará; los pedidos anteriores conservarán su copia."),
            _action("store_delete_manual_plan", "Eliminar plan manual", [
                _field("offer_id", "ID del plan"), confirmation("ELIMINAR")
            ], danger=True, confirm="El plan desaparecerá de la Tienda; los pedidos anteriores no cambian."),
        ]
    if section == "orders":
        return [
            _action("order_deliver", "Verificar y entregar pedido", [
                _field("order_id", "ID del pedido"), confirmation("ENTREGAR")
            ], danger=True, confirm="Se enviará la entrega al comprador o se activará su plan."),
            _action("order_reject", "Rechazar pedido", [
                _field("order_id", "ID del pedido"), confirmation("RECHAZAR")
            ], danger=True, confirm="Se rechazará el pedido y se reembolsarán puntos de compra usados, si corresponde."),
            _action("orders_clear_recent", "Archivar pedidos finalizados", [
                confirmation("VACIAR")
            ], danger=True, confirm="Solo se ocultarán pedidos entregados, rechazados o cancelados de la lista reciente. Los abiertos y el registro de ventas se conservarán."),
        ]
    if section == "support":
        return [_action("support_reply", "Responder ticket de soporte", [
            _field("ticket_id", "ID del ticket"),
            _field("message", "Respuesta para el usuario", "multiline"),
        ])]
    if section == "deliveries":
        return [_action("history_delete", "Eliminar registro de historial", [
            _field("user_id", "ID de Telegram", "number"),
            _field("task_id", "ID de tarea"), confirmation("BORRAR")
        ], danger=True, confirm="Se eliminará el registro del historial; no se borran archivos de Telegram." )]
    if section == "queue":
        return [_action("queue_cancel", "Cancelar tarea activa", [
            _field("task_id", "ID de tarea"), confirmation("PARAR")
        ], danger=True, confirm="Se solicitará cancelar la descarga o transferencia seleccionada.")]
    if section == "referrals":
        return [_action("grant_referral_balance", "Acreditar saldo de referidos", [
            _field("user_id", "ID de Telegram", "number"),
            _field("amount", "Cantidad de saldo", "number"), confirmation("ACREDITAR")
        ], danger=True, confirm="Se acreditará saldo virtual en la cuenta del usuario.")]
    if section == "announcements":
        return [
            _action("apk_announcement_create", "Publicar aviso en Sync", [
                _field("title", "Título"), _field("body", "Mensaje", "multiline"),
                _field("icon", "Icono (opcional)", required=False),
                _field("action_label", "Texto del botón opcional", required=False),
                _field("action_url", "URL opcional", required=False),
                confirmation("PUBLICAR"),
            ], danger=True, confirm="El aviso se mostrará a los usuarios de la APK."),
            _action("apk_announcement_delete", "Eliminar aviso de Sync", [
                _field("announcement_id", "ID del aviso"), confirmation("ELIMINAR")
            ], danger=True, confirm="El aviso dejará de mostrarse a los usuarios de la APK."),
            _action("telegram_broadcast", "Difundir mensaje a usuarios del bot", [
                _field("message", "Mensaje de texto", "multiline"), confirmation("ENVIAR")
            ], danger=True, confirm="La difusión enviará un mensaje a los usuarios registrados del bot."),
        ]
    if section == "backups":
        actions = [_action("create_backup", "Crear respaldo ahora", [], confirm="Se creará un respaldo con la configuración actual.")]
        if bot.is_owner(user_id):
            actions.append(_action("restore_backup", "Restaurar respaldo de Telegram", [
                confirmation("RESTAURAR")
            ], danger=True, confirm="La restauración puede reemplazar archivos de datos actuales. Solo el propietario puede ejecutarla."))
        return actions
    if section == "admins" and bot.is_owner(user_id):
        return [
            _action("admin_grant", "Conceder rol de administrador", [
                _field("user_id", "ID de Telegram", "number"), confirmation("CONCEDER")
            ], danger=True, confirm="El usuario podrá administrar el bot y esta APK."),
            _action("admin_revoke", "Revocar rol de administrador", [
                _field("user_id", "ID de Telegram", "number"), confirmation("REVOCAR")
            ], danger=True, confirm="Se revocará el acceso y la sesión de ese administrador dejará de funcionar."),
        ]
    return []


def _user_label(bot: Any, user_id: int) -> str:
    data = bot._load_json(bot.USERS_DATA_FILE)
    users = data.get("users", {}) if isinstance(data, dict) else {}
    entry = users.get(str(int(user_id)), {}) if isinstance(users, dict) else {}
    entry = entry if isinstance(entry, dict) else {}
    name = _text(entry.get("full_name") or entry.get("first_name") or "Sin nombre", 72)
    username = _text(entry.get("username", ""), 32).lstrip("@")
    return f"{name} (@{username}) · {int(user_id)}" if username else f"{name} · {int(user_id)}"


def _read_section_sync(bot: Any, application: Any, user_id: int, section: str) -> dict[str, Any]:
    _require_admin(bot, user_id)
    actions = _actions_for(bot, user_id, section)
    items: list[dict[str, str]] = []
    summary = "Datos conectados al bot Tod4S3."
    title = section
    if section == "overview":
        title = "Inicio"
        user_ids = bot.registered_user_ids()
        manager = application.bot_data.get("task_queue")
        queue_jobs, queued, active = _queue_snapshot(application)
        store = bot._store_read()
        orders = [row for row in store.get("orders", []) if isinstance(row, dict)]
        open_orders = sum(1 for row in orders if row.get("status") in bot.STORE_OPEN_STATUSES)
        products = bot.store_admin_catalog()
        apk_users, apk_total = sync_api.app_users_page(0, 100)
        items = [
            _item("Usuarios registrados del bot", len(user_ids)),
            _item("Usuarios con móvil Sync", apk_total),
            _item("Tareas activas / en espera", f"{active} / {queued}"),
            _item("Pedidos abiertos", open_orders),
            _item("Publicaciones de Tienda", sum(1 for p in products if p.get("active", True))),
        ]
        summary = "Resumen en vivo. Las operaciones con impacto muestran confirmación reforzada."
    elif section == "bot_users":
        title = "Usuarios del bot"
        users_data = bot._load_json(bot.USERS_DATA_FILE)
        user_rows = users_data.get("users", {}) if isinstance(users_data, dict) else {}
        blocked = users_data.get("blocked_users", {}) if isinstance(users_data, dict) else {}
        blocked = blocked if isinstance(blocked, dict) else {}
        ids = bot.registered_user_ids()
        items.append(_item("Usuarios conocidos", len(ids), f"Bloqueados: {len(blocked)}"))
        for target in ids[-18:][::-1]:
            entry = user_rows.get(str(target), {}) if isinstance(user_rows, dict) else {}
            entry = entry if isinstance(entry, dict) else {}
            plan = bot.get_user_plan(target)
            status = "Bloqueado" if str(target) in blocked else "Activo"
            items.append(_item(_user_label(bot, target), f"{status} · {plan}",
                               f"Saldo referidos: {bot.get_user_balance(target)} · Uso: {bot.get_total_usage(target) / bot.GIB:.2f} GB"))
        summary = "Bloqueos del bot, planes y datos básicos de los usuarios registrados. Usa el ID exacto para operar."
    elif section == "apk_users":
        title = "Control de la APK"
        users, total = sync_api.app_users_page(0, 18)
        items.append(_item("Cuentas móviles", total, "El bloqueo aquí afecta a Sync, no al bot."))
        user_data = bot._load_json(bot.USERS_DATA_FILE).get("users", {})
        user_data = user_data if isinstance(user_data, dict) else {}
        for row in users:
            uid = int(row.get("user_id", 0) or 0)
            entry = user_data.get(str(uid), {})
            entry = entry if isinstance(entry, dict) else {}
            name = _text(entry.get("full_name") or entry.get("first_name") or "Sin nombre", 60)
            seen = int(row.get("last_seen_at", 0) or 0)
            when = datetime.fromtimestamp(seen, timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if seen else "sin actividad"
            devices = row.get("device_ids", [])
            items.append(_item(f"{name} · {uid}", "Baneado" if row.get("banned") else "Permitido",
                               f"Móviles: {len(devices)} · Última actividad: {when}"))
        summary = "Bloqueos por cuenta/dispositivo y estado de actividad de Tod4S3 Sync."
    elif section == "plans":
        title = "Planes Premium"
        data = bot._load_json(bot.PLAN_DATA_FILE)
        plans = data if isinstance(data, dict) else {}
        counts: dict[str, int] = {}
        for entry in plans.values():
            key = str(entry.get("plan", "free")) if isinstance(entry, dict) else "free"
            counts[key] = counts.get(key, 0) + 1
        for key in ("free", "vip_basic", "vip_medium", "premium"):
            items.append(_item(key, counts.get(key, 0), "Asignación vigente en el archivo de planes."))
        recent = bot._load_json(bot.ADMIN_AUDIT_FILE).get("events", [])
        for event in (recent if isinstance(recent, list) else [])[:8]:
            if isinstance(event, dict):
                items.append(_item(f"Usuario {event.get('target_id', '?')} · {event.get('plan', '?')}",
                                   event.get("days") or "permanente", str(event.get("at", ""))[:16]))
        summary = "Conteo y últimas asignaciones del registro administrativo."
    elif section == "store":
        title = "Tienda"
        products = bot.store_admin_catalog()
        manual = bot.store_manual_premium_offers()
        items.append(_item("Publicaciones", len(products), f"Planes manuales: {len(manual)}"))
        for product in products[:15]:
            item_id = str(product.get("id", ""))
            visible_app = bot._store_product_visible_in_app(product)
            items.append(_item(f"{_text(product.get('title', 'Producto'), 70)} · {item_id}",
                               f"{'Activo' if product.get('active', True) else 'Pausado'} · {int(product.get('price_cup', 0) or 0)} CUP",
                               f"Bot: {'sí' if product.get('visible_en_bot', True) else 'no'} · Sync: {'sí' if visible_app else 'no'}"))
        for offer in manual[:10]:
            items.append(_item(f"Plan {offer.get('title', 'Plan')} · {offer.get('id', '')}",
                               f"{offer.get('days', 0)} días · {offer.get('price_cup', 0)} CUP"))
        summary = "Administra publicaciones existentes y añade planes manuales. Los pedidos conservan sus snapshots históricos."
    elif section == "orders":
        title = "Pedidos"
        store_data = bot._store_read()
        all_rows = store_data.get("orders", [])
        all_rows = [row for row in all_rows if isinstance(row, dict)] if isinstance(all_rows, list) else []
        rows = bot.store_admin_recent_orders(18)
        archived_ids = store_data.get("admin_archived_order_ids", [])
        archived_count = len(set(str(value) for value in archived_ids)) if isinstance(archived_ids, list) else 0
        items.append(_item("Pedidos recientes visibles", len(rows),
                            f"Abiertos: {sum(1 for x in all_rows if x.get('status') in bot.STORE_OPEN_STATUSES)} · archivados de esta vista: {archived_count}"))
        for order in rows:
            product = order.get("item", {}) if isinstance(order.get("item"), dict) else {}
            uid = int(order.get("user_id", 0) or 0)
            phone = _text(order.get("buyer_phone") or bot.get_user_todus_number(uid), 24)
            amount = order.get("amount_cup", order.get("amount_referral", 0))
            profile_name, profile_username = bot.store_registered_buyer_identity(uid, "", None)
            buyer_name = _text(order.get("buyer_name") or profile_name or "Usuario", 60)
            username = _text(order.get("username") or profile_username, 32).lstrip("@")
            buyer = f"{buyer_name} (@{username})" if username else buyer_name
            items.append(_item(f"{_text(product.get('title', 'Pedido'), 55)} · #{_text(order.get('id', ''), 24)}",
                               f"{order.get('status', 'desconocido')} · {amount} {('CUP' if order.get('amount_cup') else 'saldo')}",
                               f"Comprador: {buyer} · ID {uid} · Tel. {phone or 'no informado'}"))
        summary = "La acción de vaciado archiva solo pedidos cerrados; los pendientes de pago/entrega y el historial financiero se conservan."
    elif section == "support":
        title = "Soporte APK"
        tickets, total = sync_api.app_support_messages_page(0, 12)
        items.append(_item("Tickets recibidos", total))
        for ticket in tickets:
            created = datetime.fromtimestamp(int(ticket.get("created_at", 0) or 0), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            items.append(_item(f"Ticket {ticket.get('id', '?')} · usuario {ticket.get('user_id', '?')}",
                               str(ticket.get("status", "open")).upper(),
                               f"{created} · {_text(ticket.get('message', ''), 280)}"))
        summary = "Responde al ID del ticket; la respuesta se envía por Telegram al usuario vinculado."
    elif section == "deliveries":
        title = "Entregas e historial"
        history = bot.all_task_history()
        rows = []
        for uid, entries in history.items():
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if isinstance(entry, dict):
                    rows.append((str(uid), entry))
        rows.sort(key=lambda pair: str(pair[1].get("created_at", pair[1].get("timestamp", ""))), reverse=True)
        items.append(_item("Registros históricos", len(rows), "Solo muestra metadatos; no descarga archivos."))
        for uid, entry in rows[:16]:
            items.append(_item(f"{_text(entry.get('filename', 'Archivo'), 64)} · usuario {uid}",
                               f"{entry.get('size', 0)} bytes · tarea {_text(entry.get('task_id', 'sin id'), 32)}",
                               _text(entry.get("created_at", entry.get("timestamp", "")), 48)))
        summary = "Consulta y limpieza individual de registros del historial Tod4S3."
    elif section == "queue":
        title = "Cola de tareas"
        jobs, queued, active = _queue_snapshot(application)
        items.extend([_item("En espera", queued), _item("En proceso", active), _item("Tareas visibles", len(jobs))])
        for job in jobs[:15]:
            items.append(_item(f"{_text(getattr(job, 'filename', '') or 'Archivo', 64)} · {_text(getattr(job, 'task_id', ''), 24)}",
                               _text(getattr(job, "state", ""), 32),
                               f"Usuario {int(getattr(job, 'user_id', 0) or 0)} · origen {_text(getattr(job, 'submission_source', ''), 32)}"))
        summary = "Cancela una tarea activa por su ID. La cancelación usa la cola existente y no elimina historial."
    elif section == "referrals":
        title = "Referidos y saldo"
        data = bot._load_json(bot.USERS_DATA_FILE)
        users = data.get("users", {}) if isinstance(data, dict) else {}
        users = users if isinstance(users, dict) else {}
        rows = []
        for key, value in users.items():
            if not isinstance(value, dict):
                continue
            try:
                uid = int(key)
            except (TypeError, ValueError):
                continue
            referred = 0
            for item in users.values():
                if not isinstance(item, dict):
                    continue
                try:
                    referred += int(int(item.get("referred_by", 0) or 0) == uid)
                except (TypeError, ValueError):
                    continue
            rows.append((uid, int(value.get("balance", 0) or 0), referred))
        rows.sort(key=lambda row: (row[2], row[1]), reverse=True)
        items.append(_item("Usuarios con registro", len(users), "El saldo mostrado es el monedero de referidos, separado de los puntos de compra."))
        for uid, balance, referrals in rows[:15]:
            items.append(_item(_user_label(bot, uid), f"{balance}$ · {referrals} referidos", "Puntos de compra no incluidos en este saldo."))
        summary = "Consulta referidos y acredita saldo virtual; los puntos por compra permanecen separados."
    elif section == "stats":
        title = "Estadísticas"
        ids = bot.registered_user_ids()
        history = bot.all_task_history()
        total_tasks = sum(len(value) for value in history.values() if isinstance(value, list))
        total_bytes = sum(bot.get_total_usage(uid) for uid in ids)
        usage = bot._load_json(bot.USAGE_DATA_FILE)
        daily = sum(max(0, int(row.get("bytes", 0) or 0)) for row in usage.values() if isinstance(row, dict)) if isinstance(usage, dict) else 0
        store = bot._store_read()
        orders = store.get("orders", [])
        orders = [row for row in orders if isinstance(row, dict)] if isinstance(orders, list) else []
        items = [
            _item("Usuarios conocidos", len(ids)),
            _item("Archivos en historial", total_tasks),
            _item("Transferencia acumulada", f"{total_bytes / bot.GIB:.2f} GB"),
            _item("Uso diario registrado", f"{daily / bot.GIB:.2f} GB"),
            _item("Pedidos", len(orders)),
            _item("Ventas completadas", sum(1 for row in orders if row.get("status") == "delivered")),
        ]
        summary = "Métricas calculadas desde los datos persistentes actuales; no son estimaciones."
    elif section == "announcements":
        title = "Avisos y difusión"
        notices = sync_api.app_announcements_for_admin()
        items.append(_item("Avisos APK publicados", len(notices)))
        for notice in notices[:15]:
            created = datetime.fromtimestamp(int(notice.get("created_at", 0) or 0), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            items.append(_item(f"{notice.get('icon', '📢')} {_text(notice.get('title', ''), 72)} · {notice.get('id', '')}",
                               f"Respuestas: {notice.get('response_count', 0)}", created))
        items.append(_item("Usuarios registrados para difusión", len(bot.registered_user_ids()), "La difusión de Telegram requiere confirmación escrita."))
        status = application.bot_data.get("admin_broadcast_status", {})
        if isinstance(status, dict) and status:
            state = str(status.get("state", ""))
            if state == "running":
                items.append(_item("Última difusión", f"En curso · {status.get('total', 0)} usuarios"))
            elif state == "completed":
                items.append(_item("Última difusión", f"{status.get('sent', 0)}/{status.get('total', 0)} enviados · {status.get('failed', 0)} fallidos",
                                   f"Canal: {'sí' if status.get('channel_sent') else 'no'} · {status.get('completed_at', '')}"))
            elif state == "error":
                items.append(_item("Última difusión", "Falló", str(status.get("error", "Error interno"))))
        summary = "Publica avisos visibles en Sync o envía un texto a usuarios registrados del bot."
    elif section == "backups":
        title = "Respaldos"
        layout = application.bot_data.get("telegram_backup_layout")
        chat_configured = bool(bot.configured_backup_chat_id())
        held = bool(application.bot_data.get("telegram_backup_hold"))
        pending = application.bot_data.get("telegram_backup_pending_task")
        pending_state = "En curso" if pending is not None and not pending.done() else "Sin respaldo en curso"
        items = [
            _item("Destino Telegram configurado", "Sí" if chat_configured else "No"),
            _item("Directorio de datos", str(getattr(layout, "data_dir", "no disponible"))),
            _item("Protección de restauración", "En pausa" if held else "Activa"),
            _item("Trabajo de respaldo", pending_state),
        ]
        restore_status = application.bot_data.get("admin_restore_status", {})
        if isinstance(restore_status, dict) and restore_status:
            restore_state = str(restore_status.get("state", ""))
            if restore_state == "running":
                items.append(_item("Última restauración", "En curso"))
            elif restore_state == "completed":
                items.append(_item("Última restauración", "Completada",
                                   f"Archivos: {restore_status.get('files', 0)} · {restore_status.get('size', 0)} bytes · {restore_status.get('completed_at', '')}"))
            elif restore_state == "error":
                items.append(_item("Última restauración", "Falló", str(restore_status.get("error", "Error interno"))))
        summary = "La restauración está restringida al propietario y exige escribir RESTAURAR. El bot protege respaldos no restaurados."
    elif section == "admins" and bot.is_owner(user_id):
        title = "Administradores"
        owner_id = bot.parse_owner_id()
        admins = sorted(bot._delegated_admin_ids())
        items.append(_item("Propietario", owner_id, "Rol superior del servicio."))
        items.append(_item("Administradores delegados", len(admins)))
        for admin_id in admins[:30]:
            items.append(_item(_user_label(bot, admin_id), "Administrador", "Su sesión móvil se invalidará al revocarle el rol."))
        summary = "Solo el propietario puede conceder o revocar los roles administrativos actuales."
    else:
        raise KeyError(section)
    return {"id": section, "title": title, "summary": summary, "items": items, "actions": actions}


def _int_arg(args: dict[str, Any], key: str, minimum: int = 1, maximum: int = 10_000_000) -> int:
    raw = args.get(key)
    try:
        if isinstance(raw, bool) or raw is None:
            raise ValueError
        if isinstance(raw, int):
            value = raw
        elif isinstance(raw, float):
            if not raw.is_integer():
                raise ValueError
            value = int(raw)
        elif isinstance(raw, str) and re.fullmatch(r"[+-]?\d+", raw.strip()):
            value = int(raw.strip())
        else:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("invalid_number")
    if value < minimum or value > maximum:
        raise ValueError("invalid_number")
    return value


def _str_arg(args: dict[str, Any], key: str, limit: int, *, required: bool = True) -> str:
    value = args.get(key, "")
    if not isinstance(value, (str, int, float)):
        raise ValueError("invalid_field")
    result = str(value).strip()
    if required and not result:
        raise ValueError("missing_field")
    if len(result) > limit or any(ord(c) < 32 and c not in "\n\t" for c in result):
        raise ValueError("invalid_field")
    return result


def _confirm(args: dict[str, Any], expected: str) -> None:
    if _str_arg(args, "confirm_text", 32).upper() != expected:
        raise ValueError("confirmation_required")


def _known_fields(args: dict[str, Any], allowed: set[str]) -> None:
    if set(args) - allowed:
        raise ValueError("invalid_action_data")


def _find_product(bot: Any, product_id: str) -> dict[str, Any] | None:
    return next((item for item in bot.store_admin_catalog() if str(item.get("id")) == product_id), None)


async def _execute_action(bot: Any, application: Any, actor_id: int,
                          action: str, raw_args: dict[str, Any]) -> dict[str, Any]:
    _require_admin(bot, actor_id)
    args = dict(raw_args)
    if action in {"bot_block_user", "bot_unblock_user"}:
        _known_fields(args, {"user_id", "confirm_text"})
        target = _int_arg(args, "user_id")
        blocking = action == "bot_block_user"
        _confirm(args, "BLOQUEAR" if blocking else "DESBLOQUEAR")
        if bot.is_admin(target) or bot.is_owner(target):
            raise PermissionError("protected_account")
        changed = bot.set_user_blocked(target, blocking)
        return {"ok": True, "message": ("Usuario bloqueado." if blocking else "Usuario desbloqueado.") if changed else "No había cambios: el estado ya era el solicitado."}
    if action == "set_user_plan":
        _known_fields(args, {"user_id", "plan", "days", "confirm_text"})
        target = _int_arg(args, "user_id")
        plan = _str_arg(args, "plan", 24).lower()
        days = _int_arg(args, "days", 0, 3650)
        _confirm(args, "ACTIVAR")
        if bot.is_owner(target) or plan not in {"free", "vip_basic", "vip_medium", "premium"}:
            raise ValueError("invalid_plan")
        updated = bot.set_user_plan(target, plan, days if days > 0 else None)
        saved = bot._load_json(bot.PLAN_DATA_FILE)
        if not isinstance(updated, dict) or not isinstance(saved, dict) or saved.get(str(target)) != updated:
            raise ValueError("plan_persistence_failed")
        bot.record_admin_audit(actor_id, target, plan, days if days > 0 else None)
        return {"ok": True, "message": f"Plan {plan} asignado a {target}" + (f" por {days} días." if days else " sin vencimiento.")}
    if action == "apk_ban_user" or action == "apk_unban_user":
        _known_fields(args, {"user_id", "confirm_text"})
        target = _int_arg(args, "user_id")
        is_ban = action == "apk_ban_user"
        _confirm(args, "BLOQUEAR" if is_ban else "DESBLOQUEAR")
        result = sync_api.ban_app_user(target, actor_id) if is_ban else sync_api.unban_app_user(target, actor_id)
        return {"ok": True, "message": ("Acceso a la APK bloqueado." if is_ban else "Acceso a la APK restablecido.") + f" Dispositivos: {len(result.get('device_ids', []))}."}
    if action == "grant_referral_balance":
        _known_fields(args, {"user_id", "amount", "confirm_text"})
        target = _int_arg(args, "user_id")
        amount = _int_arg(args, "amount", 1, 1_000_000)
        _confirm(args, "ACREDITAR")
        if bot.is_owner(target):
            raise ValueError("owner_balance_not_supported")
        success, balance = bot.grant_user_balance(target, amount)
        if not success:
            raise ValueError("balance_update_failed")
        return {"ok": True, "message": f"Acreditado. Nuevo saldo de referidos: {balance}$."}
    if action in {"store_toggle_active", "store_toggle_bot", "store_toggle_app"}:
        _known_fields(args, {"product_id"})
        product_id = _str_arg(args, "product_id", 80)
        product = _find_product(bot, product_id)
        if not product:
            raise KeyError("product_not_found")
        if action == "store_toggle_active":
            field, value = "active", not bool(product.get("active", True))
        elif action == "store_toggle_bot":
            field, value = "visible_en_bot", not bool(product.get("visible_en_bot", True))
        else:
            field, value = "visible_en_app", not bool(bot._store_product_visible_in_app(product))
        updated = bot.store_update_product(product_id, **{field: value})
        if not updated:
            raise ValueError("product_update_failed")
        return {"ok": True, "message": f"Publicación actualizada: {field} = {'sí' if value else 'no'}."}
    if action == "store_update_price":
        _known_fields(args, {"product_id", "price_cup", "confirm_text"})
        product_id = _str_arg(args, "product_id", 80)
        price = _int_arg(args, "price_cup", 0, 10_000_000)
        _confirm(args, "CAMBIAR")
        if not _find_product(bot, product_id):
            raise KeyError("product_not_found")
        if not bot.store_update_product(product_id, price_cup=price):
            raise ValueError("product_update_failed")
        return {"ok": True, "message": f"Nuevo precio CUP guardado: {price}."}
    if action == "store_delete_product":
        _known_fields(args, {"product_id", "confirm_text"})
        product_id = _str_arg(args, "product_id", 80)
        _confirm(args, "ELIMINAR")
        if not bot.store_delete_product(product_id):
            raise KeyError("product_not_found")
        return {"ok": True, "message": "Publicación eliminada; los pedidos anteriores conservan sus snapshots."}
    if action == "store_create_manual_plan":
        _known_fields(args, {"title", "days", "price_cup", "referral_price", "confirm_text"})
        title = _str_arg(args, "title", 80)
        days = _int_arg(args, "days", 1, 3650)
        price = _int_arg(args, "price_cup", 1, 10_000_000)
        referral_price = _int_arg(args, "referral_price", 0, 10_000_000)
        _confirm(args, "CREAR")
        offer_id = bot.store_create_manual_premium_offer(title, days, price, referral_price)
        return {"ok": True, "message": f"Plan manual creado: {offer_id}."}
    if action == "store_delete_manual_plan":
        _known_fields(args, {"offer_id", "confirm_text"})
        offer_id = _str_arg(args, "offer_id", 80)
        _confirm(args, "ELIMINAR")
        if not bot.store_delete_manual_premium_offer(offer_id):
            raise KeyError("offer_not_found")
        return {"ok": True, "message": "Plan manual eliminado."}
    if action == "order_deliver":
        _known_fields(args, {"order_id", "confirm_text"})
        order_id = _str_arg(args, "order_id", 40)
        _confirm(args, "ENTREGAR")
        order = bot.store_order(order_id)
        if not order:
            raise KeyError("order_not_found")
        if order.get("status") not in {"processing", "receipt_received", "delivery_failed"}:
            raise ValueError("order_not_ready")
        ok, message = await bot.deliver_store_order(application.bot, order, actor_id)
        if not ok:
            return {"ok": False, "error": _text(message, 120)}
        return {"ok": True, "message": message}
    if action == "orders_clear_recent":
        _known_fields(args, {"confirm_text"})
        _confirm(args, "VACIAR")
        archived_count, open_count = bot.store_archive_recent_orders()
        return {"ok": True, "message": f"Pedidos finalizados ocultos de la lista: {archived_count}. Pedidos abiertos conservados: {open_count}. El registro íntegro de ventas sigue guardado."}
    if action == "order_reject":
        _known_fields(args, {"order_id", "confirm_text"})
        order_id = _str_arg(args, "order_id", 40)
        _confirm(args, "RECHAZAR")
        order = bot.store_order(order_id)
        if not order or order.get("status") not in bot.STORE_OPEN_STATUSES:
            raise KeyError("order_not_found_or_closed")
        updated = bot.store_update_order(order_id, status="rejected", rejected_at=datetime.now(timezone.utc).isoformat(), rejected_by=actor_id)
        if not updated:
            raise ValueError("order_update_failed")
        try:
            await application.bot.send_message(chat_id=int(order.get("user_id", 0)),
                text="Tu pedido de la Tienda fue rechazado. Si usaste puntos de compra, el sistema ya procesó el reembolso.")
        except Exception:
            pass
        return {"ok": True, "message": "Pedido rechazado; el reembolso de puntos se aplicó si correspondía."}
    if action == "support_reply":
        _known_fields(args, {"ticket_id", "message"})
        ticket_id = _str_arg(args, "ticket_id", 40).upper()
        message = _str_arg(args, "message", 2000)
        ticket = sync_api.app_support_message_by_id(ticket_id)
        if not ticket:
            raise KeyError("ticket_not_found")
        target = int(ticket.get("user_id", 0) or 0)
        if target <= 0:
            raise ValueError("invalid_support_target")
        await application.bot.send_message(chat_id=target, text=f"Respuesta de soporte Tod4S3:\n\n{message}", parse_mode=None)
        recorded = sync_api.record_app_support_reply(ticket_id, actor_id, message)
        if not recorded:
            raise ValueError("support_reply_sent_but_not_recorded")
        return {"ok": True, "message": f"Respuesta enviada al usuario {target}."}
    if action == "history_delete":
        _known_fields(args, {"user_id", "task_id", "confirm_text"})
        target = _int_arg(args, "user_id")
        task_id = _str_arg(args, "task_id", 80)
        _confirm(args, "BORRAR")
        if not bot.delete_task_history_by_task_id(target, task_id):
            raise KeyError("history_entry_not_found")
        return {"ok": True, "message": "Registro de historial eliminado; no se borró ningún archivo remoto."}
    if action == "queue_cancel":
        _known_fields(args, {"task_id", "confirm_text"})
        task_id = _str_arg(args, "task_id", 40)
        _confirm(args, "PARAR")
        manager = application.bot_data.get("task_queue")
        if manager is None:
            raise ValueError("queue_unavailable")
        async with manager.lock:
            job = manager.jobs.get(task_id)
            owner = int(getattr(job, "user_id", 0) or 0) if job is not None else 0
        if not owner:
            raise KeyError("task_not_found")
        cancelled = await manager.cancel(task_id, owner)
        if cancelled is None:
            raise ValueError("task_not_cancellable")
        return {"ok": True, "message": f"Cancelación solicitada para {task_id}; estado: {cancelled.state}."}
    if action == "create_backup":
        _known_fields(args, set())
        if not bot.configured_backup_chat_id() or application.bot_data.get("telegram_backup_layout") is None:
            raise ValueError("backup_not_configured")
        if application.bot_data.get("telegram_backup_hold"):
            raise ValueError("backup_restore_hold")
        bot.schedule_data_backup(application, "solicitado desde Tod4S3 Admin")
        return {"ok": True, "message": "Respaldo programado en Telegram."}
    if action == "restore_backup":
        _known_fields(args, {"confirm_text"})
        _require_owner(bot, actor_id)
        _confirm(args, "RESTAURAR")
        pending_restore = application.bot_data.get("admin_restore_task")
        if pending_restore is not None and not pending_restore.done():
            raise ValueError("backup_restore_already_running")
        chat_id = bot.configured_backup_chat_id()
        layout = application.bot_data.get("telegram_backup_layout")
        if not chat_id or layout is None:
            raise ValueError("backup_not_configured")
        lock = application.bot_data.get("telegram_backup_lock")
        if lock is None:
            lock = asyncio.Lock()
            application.bot_data["telegram_backup_lock"] = lock
        application.bot_data["telegram_backup_hold"] = True
        application.bot_data["admin_restore_status"] = {"state": "running", "started_at": datetime.now(timezone.utc).isoformat()}

        async def restore_in_background() -> None:
            try:
                async with lock:
                    result, failed = await bot.restore_backup_with_retries(
                        application.bot, getattr(application.bot, "token", ""), chat_id, layout,
                        logger=bot.log,
                    )
                files, size, found = result
                if failed or not found:
                    raise ValueError("backup_restore_failed_or_not_found")
                application.bot_data["telegram_backup_hold"] = False
                application.bot_data["admin_restore_status"] = {
                    "state": "completed", "files": int(files), "size": int(size),
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                }
            except Exception as exc:
                application.bot_data["admin_restore_status"] = {
                    "state": "error", "error": "backup_restore_failed_or_not_found" if isinstance(exc, ValueError) else type(exc).__name__,
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                }
                bot.log.exception("Falló la restauración solicitada desde Tod4S3 Admin")

        application.bot_data["admin_restore_task"] = asyncio.create_task(restore_in_background())
        return {"ok": True, "message": "Restauración iniciada. Actualiza Respaldos para consultar el resultado; no vuelvas a iniciarla mientras figure en curso."}
    if action == "apk_announcement_create":
        _known_fields(args, {"title", "body", "icon", "action_label", "action_url", "confirm_text"})
        _confirm(args, "PUBLICAR")
        notice = sync_api.create_app_announcement(
            _str_arg(args, "title", 120), _str_arg(args, "body", 3500),
            _str_arg(args, "icon", 8, required=False) or "📢",
            _str_arg(args, "action_label", 48, required=False),
            _str_arg(args, "action_url", 2048, required=False),
        )
        return {"ok": True, "message": f"Aviso publicado: {notice.get('id', '')}."}
    if action == "apk_announcement_delete":
        _known_fields(args, {"announcement_id", "confirm_text"})
        _confirm(args, "ELIMINAR")
        notice_id = _str_arg(args, "announcement_id", 80)
        if not sync_api.delete_app_announcement(notice_id):
            raise KeyError("announcement_not_found")
        return {"ok": True, "message": "Aviso eliminado de la APK."}
    if action == "telegram_broadcast":
        _known_fields(args, {"message", "confirm_text"})
        message = _str_arg(args, "message", 3500)
        _confirm(args, "ENVIAR")
        recipient_ids = bot.registered_user_ids()
        if not recipient_ids:
            raise ValueError("no_registered_users")
        pending = application.bot_data.get("admin_broadcast_task")
        if pending is not None and not pending.done():
            raise ValueError("broadcast_already_running")
        async def send_batch() -> None:
            application.bot_data["admin_broadcast_status"] = {
                "state": "running", "total": len(recipient_ids),
                "started_at": datetime.now(timezone.utc).isoformat(),
            }
            try:
                total, sent, failed, channel_sent = await bot.broadcast_admin_message(
                    application.bot, message, include_users=True
                )
                application.bot_data["admin_broadcast_status"] = {
                    "state": "completed", "total": total, "sent": sent,
                    "failed": failed, "channel_sent": bool(channel_sent),
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                }
                bot.log.info("Difusión Admin terminada: enviados=%d/%d fallidos=%d canal=%s actor=%d",
                             sent, total, failed, bool(channel_sent), actor_id)
            except Exception as exc:
                application.bot_data["admin_broadcast_status"] = {
                    "state": "error", "error": type(exc).__name__,
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                }
                bot.log.exception("Falló difusión Admin actor=%d", actor_id)

        application.bot_data["admin_broadcast_task"] = asyncio.create_task(send_batch())
        application.bot_data["admin_broadcast_status"] = {"state": "running", "total": len(recipient_ids)}
        return {"ok": True, "message": f"Difusión iniciada para {len(recipient_ids)} usuarios. Actualiza Avisos para consultar los resultados finales."}
    if action == "admin_grant":
        _known_fields(args, {"user_id", "confirm_text"})
        _require_owner(bot, actor_id)
        target = _int_arg(args, "user_id")
        _confirm(args, "CONCEDER")
        if bot.is_owner(target):
            raise ValueError("owner_is_not_delegated_admin")
        changed = bot.set_delegated_admin(target, True)
        return {"ok": True, "message": "Rol de administrador concedido." if changed else "El usuario ya era administrador."}
    if action == "admin_revoke":
        _known_fields(args, {"user_id", "confirm_text"})
        _require_owner(bot, actor_id)
        target = _int_arg(args, "user_id")
        _confirm(args, "REVOCAR")
        if bot.is_owner(target):
            raise ValueError("owner_is_not_delegated_admin")
        changed = bot.set_delegated_admin(target, False)
        return {"ok": True, "message": "Rol revocado; la sesión Admin será invalidada." if changed else "El usuario no era administrador."}
    raise KeyError("action_not_found")


def install(bot: Any, application: Any, loop: asyncio.AbstractEventLoop) -> None:
    """Install the live bot permission checks and safe bridge for HTTP worker threads."""
    admin_api.configure_state_file(f"{bot.DATA_DIR}/admin_app_state.json")
    def run(coro: Any, timeout: int = 30) -> Any:
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        try:
            return future.result(timeout=timeout)
        except TimeoutError:
            future.cancel()
            raise

    def read_section(user_id: int, section: str) -> dict[str, Any]:
        if not bot.is_admin(int(user_id)):
            raise PermissionError("admin_required")
        return run(_read_section_async(bot, application, int(user_id), str(section)), 20)

    def do_action(user_id: int, action: str, args: dict[str, Any]) -> dict[str, Any]:
        if not bot.is_admin(int(user_id)):
            raise PermissionError("admin_required")
        if not isinstance(args, dict):
            raise ValueError("invalid_action_data")
        return run(_execute_action(bot, application, int(user_id), str(action), args), 90)

    admin_api.configure_runtime(
        admin_checker=bot.is_admin,
        owner_checker=bot.is_owner,
        section_list=lambda user_id: _sections(bot, int(user_id)),
        section_reader=read_section,
        action_executor=do_action,
    )


async def _read_section_async(bot: Any, application: Any, user_id: int, section: str) -> dict[str, Any]:
    _require_admin(bot, user_id)
    if section == "queue":
        manager = application.bot_data.get("task_queue")
        if manager is not None:
            async with manager.lock:
                return _read_section_sync(bot, application, user_id, section)
    return _read_section_sync(bot, application, user_id, section)
