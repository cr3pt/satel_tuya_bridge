# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

from __future__ import annotations

import json
import time

from quart import Quart, jsonify, render_template, request

from bridge import sia_receiver
from plugins import PluginMeta, register_settings_route


def describe_state(config_raw: dict) -> dict:
    cfg = config_raw.get("sia") or {}
    configured = bool(cfg.get("account"))
    detail = "nieskonfigurowane"
    if configured:
        detail = f"port {cfg.get('port', sia_receiver.DEFAULT_PORT)}, konto {cfg['account']}"
        detail += ", AES" if cfg.get("key") else ", bez szyfrowania"
    return {
        "enabled": bool(cfg.get("enabled", False)) and configured,
        "configured": configured,
        "detail": detail,
    }


META = PluginMeta(
    id="sia",
    name="SIA Alarm Systems",
    icon="📡",
    description="Odbiornik (stacja monitorująca) protokołu SIA DC-09 po TCP/UDP - zdarzenia z centrali "
                "(np. Satel SIA-IP) z szyfrowaniem AES, potwierdzane ACK/NAK, z powiadomieniami o alarmach.",
    config_url="/plugins/sia",
    config_key="sia",
    describe_state=describe_state,
    category="Ochrona",
)


def public_view(section: dict) -> dict:
    return {
        "configured": bool(section.get("account")),
        "port": section.get("port", sia_receiver.DEFAULT_PORT),
        "protocol": section.get("protocol", "both"),
        "host": section.get("host", "0.0.0.0"),
        "account": section.get("account", ""),
        "key_set": bool(section.get("key")),
        "key_format": section.get("key_format", "hex"),
        "timestamp_mode": section.get("timestamp_mode", "utc"),
        "max_time_drift_seconds": section.get("max_time_drift_seconds", sia_receiver.DEFAULT_MAX_TIME_DRIFT),
        "allowed_hosts": ", ".join(section.get("allowed_hosts") or []),
        "notify_alarms": bool(section.get("notify_alarms", True)),
    }


def register(app: Quart, *, require_auth, get_auth_guard, get_config_store, get_history,
             reload_bridge_config, enqueue_bridge_reload, **_ignored) -> PluginMeta:

    def _get_section() -> dict:
        return get_config_store().get("config").get("sia") or {}

    def _save_section(section: dict) -> None:
        current = get_config_store().get("config")
        current["sia"] = section
        get_config_store().set("config", current)

    @app.route("/plugins/sia")
    async def sia_plugin_page():
        return await render_template("sia/index.html")

    @app.route("/api/plugins/sia/config", methods=["GET"])
    async def api_plugin_sia_config_get():
        return jsonify(public_view(_get_section()))

    @app.route("/api/plugins/sia/config", methods=["POST"])
    @require_auth(get_guard=get_auth_guard)
    async def api_plugin_sia_config_post():
        form = await request.get_json(silent=True)
        if not isinstance(form, dict):
            return jsonify({"error": "Nieprawidłowe dane"}), 400
        try:
            section = sia_receiver.validate_form(form, _get_section())
        except sia_receiver.SiaConfigError as exc:
            details = exc.args[0] if isinstance(exc.args[0], list) else [str(exc)]
            return jsonify({"error": "Popraw błędy:", "details": details}), 400
        _save_section(section)
        reload_bridge_config()
        enqueue_bridge_reload()
        message = "Zapisano. Odbiornik przeładuje się sam w ciągu ok. 1-2s (bez restartu)."
        if not section.get("key"):
            message += " UWAGA: bez klucza AES transmisja nie jest szyfrowana ani uwierzytelniona."
        return jsonify({"message": message, "config": public_view(section)})

    @app.route("/api/plugins/sia/status", methods=["GET"])
    async def api_plugin_sia_status():
        history = get_history()
        health = next((s for s in history.get_status("system_health") if s["key"] == sia_receiver.HEALTH_KEY), None)
        now = time.time()
        events = []
        for row in history.get_events("sia", now - 30 * 86400, now, limit=50):
            detail = row.get("detail")
            if isinstance(detail, str):
                try:
                    detail = json.loads(detail)
                except ValueError:
                    detail = {}
            events.append({"ts": row["ts"], "account": row.get("source", ""), **(detail or {})})
        return jsonify({
            "health": health["value"] if health else "brak danych (bridge nie wystartował?)",
            "events": events,
        })

    def _validate_enable() -> str | None:
        return sia_receiver.config_error(_get_section()) and \
            "Najpierw zapisz poprawną konfigurację odbiornika (port, numer konta, klucz) niżej, zanim włączysz wtyczkę."

    register_settings_route(
        app, "sia", require_auth=require_auth, get_auth_guard=get_auth_guard,
        get_section=_get_section, save_section=_save_section,
        reload_bridge_config=reload_bridge_config, enqueue_bridge_reload=enqueue_bridge_reload,
        default_enabled=False, validate_enable=_validate_enable,
    )

    return META
