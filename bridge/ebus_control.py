# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause
"""Bezpieczne sterowanie parametrami kotła przez ebusd (MQTT).

Zapisywać można WYŁĄCZNIE parametry z listy SAFE_CONTROLS - każdy z nich został
podpatrzony na magistrali (format zapisu jak w oryginalnym panelu) i przetestowany
z odczytem zwrotnym. Konfiguracja (ebus.controls) może sterowanie wyłączyć albo
zawęzić zakres, ale nigdy go nie rozszerzy ani nie doda nowego parametru.

Zapis wysyłamy na <prefiks>/<obwód>/<nazwa>/set, a potwierdzenie bierzemy
z osobnego odczytu (<prefiks>/<obwód>/<nazwa>/get). ebusd przy tych zapisach
zgłasza "read timeout" (moduł tylko potwierdza telegram, bez odpowiedzi),
więc o powodzeniu decyduje wyłącznie odczyt zwrotny.
"""

from __future__ import annotations

import json
import logging
import math
import queue
import threading
import time
from dataclasses import dataclass

import paho.mqtt.client as mqtt

logger = logging.getLogger("bridge.ebus_control")


@dataclass(frozen=True)
class SafeControl:
    id: str
    label: str
    set_topic: str        # <obwód>/<nazwa> wiadomości "w" w ebusd
    readback_topic: str   # <obwód>/<nazwa> wiadomości "r" potwierdzającej zapis
    min: float
    max: float
    step: float
    unit: str
    note: str = ""


# Lista zamknięta. Nowy parametr trafia tu dopiero po podpatrzeniu zapisu panelu
# i udanym teście z odczytem zwrotnym.
SAFE_CONTROLS: dict[str, SafeControl] = {
    "room_setpoint": SafeControl(
        id="room_setpoint",
        label="Zadana temperatura pokojowa (RM-2 / BM-2)",
        # 75.csv: w,rm2,TempRoomSet -> 85 5023 tag+1701+wartość (jak RM-2)
        set_topic="rm2/TempRoomSet",
        # 35..bm.csv: r,,Temp_ECO_ABS -> 85 5022 1701 (ta sama komórka w BM-2)
        readback_topic="bm/Temp_ECO_ABS",
        min=15.0, max=26.0, step=0.5, unit="°C",
        note="Panel RM-2 przejmuje nową wartość z BM-2 z opóźnieniem kilku-kilkunastu minut.",
    ),
    "radiator_setpoint": SafeControl(
        id="radiator_setpoint",
        label="Zadana temperatura pokojowa - grzejniki (BM-2, obwód bezpośredni)",
        # config_bm2.csv: w/r,bm,RadiatorRoomSet -> 35 5023/5022 param 0x277d
        set_topic="bm/RadiatorRoomSet",
        readback_topic="bm/RadiatorRoomSet",
        min=15.0, max=26.0, step=0.5, unit="°C",
    ),
    "dhw_setpoint": SafeControl(
        id="dhw_setpoint",
        label="Zadana temperatura ciepłej wody (BM-2)",
        # config_bm2.csv: w/r,bm,DhwSet -> 35 5023/5022 param 0x0013
        set_topic="bm/DhwSet",
        readback_topic="bm/DhwSet",
        min=40.0, max=60.0, step=1.0, unit="°C",
        note="Podniesienie nastawy powyżej bieżącej temperatury zasobnika od razu uruchamia ładowanie CWU.",
    ),
}

MIN_INTERVAL_SECONDS = 10.0


class ControlError(ValueError):
    """Zapis odrzucony przed wysłaniem (zły parametr, wartość poza zakresem itp.)."""


def _num(value, default: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def effective_controls(ebus_cfg: dict | None) -> list[dict]:
    """Lista dostępnych sterowań po nałożeniu konfiguracji (tylko zawężenie)."""
    overrides = (ebus_cfg or {}).get("controls") or {}
    if not isinstance(overrides, dict):
        overrides = {}
    result = []
    for ctrl in SAFE_CONTROLS.values():
        ov = overrides.get(ctrl.id) or {}
        if not isinstance(ov, dict):
            ov = {}
        lo = max(ctrl.min, _num(ov.get("min"), ctrl.min))
        hi = min(ctrl.max, _num(ov.get("max"), ctrl.max))
        if lo > hi:
            lo, hi = ctrl.min, ctrl.max
        result.append({
            "id": ctrl.id,
            "label": ctrl.label,
            "enabled": bool(ov.get("enabled", True)),
            "min": lo,
            "max": hi,
            "step": ctrl.step,
            "unit": ctrl.unit,
            "note": ctrl.note,
            "set_topic": ctrl.set_topic,
            "readback_topic": ctrl.readback_topic,
        })
    return result


def validate_value(control: dict, value) -> float:
    if isinstance(value, bool):
        raise ControlError("Wartość musi być liczbą")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ControlError("Wartość musi być liczbą") from None
    if not math.isfinite(number):
        raise ControlError("Wartość musi być liczbą")
    step = control["step"]
    rounded = round(round(number / step) * step, 2)
    if abs(rounded - number) > 1e-6:
        raise ControlError(f"Wartość musi być wielokrotnością {step:g} {control['unit']}")
    if not control["min"] <= rounded <= control["max"]:
        raise ControlError(
            f"Wartość {rounded:g} poza dozwolonym zakresem "
            f"{control['min']:g}-{control['max']:g} {control['unit']}"
        )
    return rounded


def parse_numeric_payload(raw: bytes | str) -> float | None:
    text = raw.decode(errors="replace") if isinstance(raw, bytes) else raw
    text = text.strip()
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        parsed = text
    # ebusd JSON: {"value": {"value": 21.5}} albo {"value": 21.5}
    for _ in range(3):
        if isinstance(parsed, dict):
            if "value" in parsed:
                parsed = parsed["value"]
            elif len(parsed) == 1:
                parsed = next(iter(parsed.values()))
            else:
                return None
    if isinstance(parsed, bool):
        return None
    try:
        number = float(parsed)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


class EbusController:
    def __init__(self, ebus_cfg: dict, *, client_factory=None,
                 readback_timeout: float = 8.0, readback_attempts: int = 4,
                 min_interval: float = MIN_INTERVAL_SECONDS):
        self.cfg = ebus_cfg or {}
        self.prefix = (self.cfg.get("ebusd_prefix") or "ebusd").strip("/") or "ebusd"
        self._client_factory = client_factory or (
            lambda: mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
        )
        self.readback_timeout = readback_timeout
        self.readback_attempts = readback_attempts
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._last_write: dict[str, float] = {}

    def controls(self) -> list[dict]:
        return effective_controls(self.cfg)

    def _control(self, control_id: str) -> dict:
        for ctrl in self.controls():
            if ctrl["id"] == control_id:
                if not ctrl["enabled"]:
                    raise ControlError(f"Sterowanie '{control_id}' jest wyłączone w konfiguracji")
                return ctrl
        raise ControlError(f"Nieznany parametr '{control_id}' - zapis dozwolony tylko z bezpiecznej listy")

    def set_value(self, control_id: str, value) -> dict:
        ctrl = self._control(control_id)
        target = validate_value(ctrl, value)
        host = self.cfg.get("mqtt_host")
        if not host:
            raise ControlError("Brak adresu brokera MQTT ebusd (ebus.mqtt_host)")
        port = int(self.cfg.get("mqtt_port", 1883))

        if not self._lock.acquire(blocking=False):
            raise ControlError("Trwa inny zapis na eBUS - spróbuj za chwilę")
        try:
            last = self._last_write.get(control_id)
            now = time.monotonic()
            if last is not None and now - last < self.min_interval:
                raise ControlError(
                    f"Zbyt częste zapisy - odczekaj {math.ceil(self.min_interval - (now - last))} s"
                )
            self._last_write[control_id] = now
            return self._write_and_confirm(ctrl, target, host, port)
        finally:
            self._lock.release()

    def _write_and_confirm(self, ctrl: dict, target: float, host: str, port: int) -> dict:
        set_topic = f"{self.prefix}/{ctrl['set_topic']}/set"
        rb_topic = f"{self.prefix}/{ctrl['readback_topic']}"
        values: queue.Queue = queue.Queue()

        def _on_message(client, userdata, msg) -> None:
            if msg.retain:  # stara wartość z brokera - nie jest potwierdzeniem
                return
            number = parse_numeric_payload(msg.payload)
            if number is not None:
                values.put(number)

        client = self._client_factory()
        client.on_message = _on_message
        try:
            client.connect(host, port, keepalive=30)
        except OSError as exc:
            raise ConnectionError(f"Nie udało się połączyć z brokerem MQTT {host}:{port}: {exc}") from exc
        client.loop_start()
        last_seen = None
        try:
            client.subscribe(rb_topic, qos=1)
            payload = f"{target:g}"
            logger.warning("Zapis eBUS: %s = %s %s (%s)", ctrl["id"], payload, ctrl["unit"], set_topic)
            client.publish(set_topic, payload=payload, qos=1)
            for attempt in range(1, self.readback_attempts + 1):
                client.publish(f"{rb_topic}/get", payload="", qos=1)
                deadline = time.monotonic() + self.readback_timeout
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        number = values.get(timeout=remaining)
                    except queue.Empty:
                        break
                    last_seen = number
                    if abs(number - target) < 0.05:
                        logger.info("Zapis eBUS %s potwierdzony odczytem (%s, próba %d)",
                                    ctrl["id"], number, attempt)
                        return {"id": ctrl["id"], "target": target, "confirmed": True,
                                "readback": number, "attempts": attempt}
        finally:
            client.loop_stop()
            client.disconnect()

        logger.error("Zapis eBUS %s = %s NIEPOTWIERDZONY (ostatni odczyt: %s)",
                     ctrl["id"], target, last_seen)
        return {"id": ctrl["id"], "target": target, "confirmed": False,
                "readback": last_seen, "attempts": self.readback_attempts}
