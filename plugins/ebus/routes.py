# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path

import yaml

from quart import Quart, jsonify, render_template, request

from bridge.ebus_client import (
    discover_topics as discover_ebus_topics, BackgroundTopicDiscovery, EbusTopicCatalog, snapshot_topics,
)
from bridge.ebus_control import ControlError, EbusController, effective_controls
from dashboard.setup import (
    clean_sensors_payload,
    ebus_connection_to_form, build_ebus_connection_patch, validate_ebus_connection,
)
from plugins import PluginMeta, register_settings_route

def describe_state(config_raw: dict) -> dict:
    ebus = config_raw.get("ebus", {}) or {}
    ebus_sensors = ebus.get("sensors", []) or []
    return {
        "enabled": ebus.get("enabled", True) and bool(ebus.get("mqtt_host")),
        "configured": bool(ebus.get("mqtt_host")),
        "detail": f"{len(ebus_sensors)} czujników" if ebus.get("mqtt_host") else "brak brokera MQTT",
    }


META = PluginMeta(
    id="ebus",
    name="eBUS / kocioł (dane grzewcze)",
    icon="🔥",
    description="Odczyt czujników kotła (ebusd) przez MQTT - historia, alarmy progowe, automatyka.",
    config_url="/plugins/ebus",
    config_key="ebus",
    describe_state=describe_state,
    category="Dom",
)

_background_discovery = BackgroundTopicDiscovery()
logger = logging.getLogger("plugins.ebus")

SNAPSHOT_MAX_AGE = 600          # odczyt retained z brokera przy wejściu na stronę, najwyżej co 10 min
FULL_SCAN_INTERVAL = 24 * 3600  # pełny nasłuch (także tematy bez retain) raz na dobę
FULL_SCAN_SECONDS = 300
_daily_scan_started = False
_daily_scan_lock = threading.Lock()


def _ebusd_prefix(ebus_cfg: dict) -> str:
    return (ebus_cfg.get("ebusd_prefix") or "ebusd").strip("/") or "ebusd"


def _daily_scan_loop(get_config_raw, get_config_store, *, initial_delay: float = 60.0,
                     check_every: float = 3600.0, stop_event: threading.Event | None = None) -> None:
    stop_event = stop_event or threading.Event()
    if stop_event.wait(initial_delay):
        return
    while True:
        try:
            ebus_cfg = get_config_raw().get("ebus", {}) or {}
            host = ebus_cfg.get("mqtt_host")
            catalog = EbusTopicCatalog(get_config_store())
            last = catalog.load().get("last_full_scan") or 0
            if host and time.time() - last >= FULL_SCAN_INTERVAL:
                logger.info("Dobowy nasłuch tematów ebusd (%s s)", FULL_SCAN_SECONDS)
                values = snapshot_topics(host, int(ebus_cfg.get("mqtt_port", 1883)), _ebusd_prefix(ebus_cfg),
                                         seconds=FULL_SCAN_SECONDS)
                data = catalog.merge(values, full_scan=True)
                logger.info("Dobowy nasłuch ebusd: %d tematów w katalogu", len(data["topics"]))
        except Exception:
            logger.exception("Dobowy nasłuch tematów ebusd nie powiódł się - ponowię za godzinę")
        if stop_event.wait(check_every):
            return
_controllers: dict[tuple, EbusController] = {}


def _controller_for(ebus_cfg: dict) -> EbusController:
    # Jeden kontroler na zestaw ustawień - limit częstotliwości zapisów działa między żądaniami.
    key = (ebus_cfg.get("mqtt_host"), ebus_cfg.get("mqtt_port", 1883), ebus_cfg.get("ebusd_prefix"),
           repr(ebus_cfg.get("controls")))
    ctrl = _controllers.get(key)
    if ctrl is None:
        _controllers.clear()
        ctrl = _controllers[key] = EbusController(ebus_cfg)
    return ctrl


def _wolf_profile(ebus_cfg: dict) -> list[dict]:
    profile = Path(__file__).with_name("wolf_fgb28.yaml")
    sensors = yaml.safe_load(profile.read_text(encoding="utf-8"))["sensors"]
    prefix = _ebusd_prefix(ebus_cfg)
    for sensor in sensors:
        sensor["mqtt_topic"] = prefix + "/" + sensor["mqtt_topic"].split("/", 1)[1]
    return sensors


def register(app: Quart, *, require_auth, get_auth_guard, get_config_raw, get_config_store,
             reload_bridge_config, enqueue_bridge_reload, **_ignored) -> PluginMeta:

    @app.route("/plugins/ebus")
    async def ebus_plugin_page():
        return await render_template("ebus/index.html")

    @app.route("/api/plugins/ebus/profiles/wolf-fgb28", methods=["GET"])
    @require_auth(get_guard=get_auth_guard)
    async def api_wolf_fgb28_profile():
        return jsonify(_wolf_profile(get_config_raw().get("ebus") or {}))

    @app.route("/api/plugins/ebus/sensors", methods=["GET"])
    async def api_plugin_ebus_sensors_get():
        return jsonify(get_config_store().get("sensors").get("sensors", []))

    @app.route("/api/plugins/ebus/sensors", methods=["POST"])
    @require_auth(get_guard=get_auth_guard)
    async def api_plugin_ebus_sensors_post():
        payload = await request.get_json(silent=True)
        cleaned, error = clean_sensors_payload(payload)
        if error:
            return jsonify({"error": error}), 400

        get_config_store().set("sensors", {"sensors": cleaned})
        reload_bridge_config()
        enqueue_bridge_reload()

        return jsonify({
            "saved": len(cleaned),
            "message": "Zapisano. Bridge sam przeładuje konfigurację w ciągu ok. 1-2s, bez restartu procesu.",
        })

    @app.before_serving
    async def _start_daily_topic_scan():
        global _daily_scan_started
        with _daily_scan_lock:
            if _daily_scan_started:
                return
            _daily_scan_started = True
        threading.Thread(target=_daily_scan_loop, args=(get_config_raw, get_config_store),
                         name="ebus-topic-scan", daemon=True).start()

    @app.route("/api/plugins/ebus/topics", methods=["GET"])
    async def api_plugin_ebus_topics():
        catalog = EbusTopicCatalog(get_config_store())
        data = catalog.load()
        ebus_cfg = get_config_raw().get("ebus", {}) or {}
        host = ebus_cfg.get("mqtt_host")
        stale = not data["last_snapshot"] or time.time() - data["last_snapshot"] > SNAPSHOT_MAX_AGE
        error = None
        if host and (request.args.get("refresh") or stale):
            try:
                values = await asyncio.get_event_loop().run_in_executor(
                    None, snapshot_topics, host, int(ebus_cfg.get("mqtt_port", 1883)), _ebusd_prefix(ebus_cfg),
                )
                data = catalog.merge(values)
            except ConnectionError as exc:
                error = str(exc)
        elif not host:
            error = "Brak adresu brokera MQTT"
        return jsonify({**data, "error": error})

    @app.route("/api/plugins/ebus/discover", methods=["POST"])
    async def api_plugin_ebus_discover():
        payload = await request.get_json(silent=True) or {}
        ebus_cfg = get_config_raw().get("ebus", {})
        mqtt_host = payload.get("mqtt_host") or ebus_cfg.get("mqtt_host")
        mqtt_port = payload.get("mqtt_port") or ebus_cfg.get("mqtt_port", 1883)
        if not mqtt_host:
            return jsonify({"error": "Brak adresu brokera MQTT"}), 400
        try:
            topics = await asyncio.get_event_loop().run_in_executor(
                None, discover_ebus_topics, mqtt_host, int(mqtt_port), _ebusd_prefix(ebus_cfg),
            )
        except ConnectionError as exc:
            return jsonify({"error": str(exc)}), 502
        except Exception as exc:
            return jsonify({"error": f"Błąd wykrywania: {exc}"}), 502
        return jsonify({"topics": topics})

    @app.route("/api/plugins/ebus/discover/start", methods=["POST"])
    async def api_plugin_ebus_discover_start():
        payload = await request.get_json(silent=True) or {}
        ebus_cfg = get_config_raw().get("ebus", {})
        mqtt_host = payload.get("mqtt_host") or ebus_cfg.get("mqtt_host")
        mqtt_port = payload.get("mqtt_port") or ebus_cfg.get("mqtt_port", 1883)
        if not mqtt_host:
            return jsonify({"error": "Brak adresu brokera MQTT"}), 400
        try:
            duration_seconds = min(float(payload.get("duration_seconds") or 300), 600)
        except (TypeError, ValueError):
            duration_seconds = 300.0

        try:
            _background_discovery.start(mqtt_host, int(mqtt_port), _ebusd_prefix(ebus_cfg),
                                       duration_seconds=duration_seconds)
        except RuntimeError as exc:
            return jsonify({"error": str(exc)}), 409
        except ConnectionError as exc:
            return jsonify({"error": str(exc)}), 502
        except Exception as exc:
            return jsonify({"error": f"Błąd uruchamiania nasłuchu: {exc}"}), 502

        return jsonify(_background_discovery.status())

    merged_runs: set = set()

    def _merge_finished_discovery(status: dict) -> dict:
        # Wynik ręcznego nasłuchu trafia do katalogu raz, po jego zakończeniu.
        run_id = _background_discovery._started_at
        if not status.get("running") and status.get("values") and run_id not in merged_runs:
            merged_runs.add(run_id)
            EbusTopicCatalog(get_config_store()).merge(status["values"], full_scan=True)
        return status

    @app.route("/api/plugins/ebus/discover/status")
    async def api_plugin_ebus_discover_status():
        return jsonify(_merge_finished_discovery(_background_discovery.status()))

    @app.route("/api/plugins/ebus/discover/stop", methods=["POST"])
    async def api_plugin_ebus_discover_stop():
        return jsonify(_merge_finished_discovery(_background_discovery.stop()))

    @app.route("/api/plugins/ebus/connection", methods=["GET"])
    async def api_plugin_ebus_connection_get():
        current = get_config_store().get("config")
        return jsonify(ebus_connection_to_form(current.get("ebus", {}), current.get("boiler_output", {})))

    @app.route("/api/plugins/ebus/connection", methods=["POST"])
    @require_auth(get_guard=get_auth_guard)
    async def api_plugin_ebus_connection_post():
        form = await request.get_json(silent=True)
        if not isinstance(form, dict):
            return jsonify({"error": "Nieprawidłowe dane formularza"}), 400

        errors = validate_ebus_connection(form)
        if errors:
            return jsonify({"error": "Popraw błędy:", "details": errors}), 400

        current = get_config_store().get("config")
        new_config = build_ebus_connection_patch(form, current)
        get_config_store().set("config", new_config)

        return jsonify({
            "message": "Zapisano. Zmiany zaczną działać po restarcie procesu bridge'a - "
                       "użyj przycisku restartu w zakładce ⚙ Ustawienia -> Ogólne.",
        })

    @app.route("/api/plugins/ebus/controls", methods=["GET"])
    async def api_plugin_ebus_controls_get():
        return jsonify(effective_controls(get_config_raw().get("ebus", {})))

    @app.route("/api/plugins/ebus/controls/<control_id>", methods=["POST"])
    @require_auth(get_guard=get_auth_guard)
    async def api_plugin_ebus_control_set(control_id: str):
        payload = await request.get_json(silent=True)
        if not isinstance(payload, dict) or "value" not in payload:
            return jsonify({"error": "Brak wartości do zapisu"}), 400
        controller = _controller_for(get_config_raw().get("ebus", {}) or {})
        try:
            result = await asyncio.get_event_loop().run_in_executor(
                None, controller.set_value, control_id, payload["value"],
            )
        except ControlError as exc:
            return jsonify({"error": str(exc)}), 400
        except ConnectionError as exc:
            return jsonify({"error": str(exc)}), 502
        if not result["confirmed"]:
            seen = result["readback"]
            return jsonify({**result, "error": "Zapis wysłany, ale odczyt zwrotny go nie potwierdził"
                            + (f" (odczyt: {seen:g})" if seen is not None else " (brak odczytu)")}), 504
        return jsonify(result)

    def _get_ebus_section() -> dict:
        return get_config_store().get("config").get("ebus", {})

    def _save_ebus_section(section: dict) -> None:
        current = get_config_store().get("config")
        current["ebus"] = section
        get_config_store().set("config", current)

    register_settings_route(
        app, "ebus", require_auth=require_auth, get_auth_guard=get_auth_guard,
        get_section=_get_ebus_section, save_section=_save_ebus_section,
        reload_bridge_config=reload_bridge_config, enqueue_bridge_reload=enqueue_bridge_reload,
    )

    return META
