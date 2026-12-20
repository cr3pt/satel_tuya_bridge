# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause
"""Konfiguracja zakładki Ogrzewanie: obwody grzewcze i ciepła woda (CWU).

Obwód to nazwana grupa czujników temperatury z opcjonalnie przypisanym
sterowaniem z bridge.ebus_control.SAFE_CONTROLS (zamknięta lista bezpiecznych
zapisów). Konfiguracja niczego nie zapisuje do kotła sama - wskazuje tylko,
którym bezpiecznym sterowaniem ustawia się temperaturę danego obwodu.
Dokument trzymany w config_store pod kluczem "heating".
"""
from __future__ import annotations

import re

MAX_CIRCUITS = 12
MAX_SENSORS_PER_CIRCUIT = 30
_ID_RE = re.compile(r"[^a-z0-9_]+")

DEFAULT_HEATING = {"circuits": [], "dhw": {"sensor": "", "setpoint_sensor": "", "control": "", "charge_control": ""}}


def _sensor_name(value, where: str) -> tuple[str, str | None]:
    if value is None or value == "":
        return "", None
    if not isinstance(value, str) or len(value) > 200:
        return "", f"{where}: nazwa czujnika musi być tekstem (do 200 znaków)"
    return value.strip(), None


def _control_id(value, known: set[str], where: str) -> tuple[str, str | None]:
    if value is None or value == "":
        return "", None
    if not isinstance(value, str) or value not in known:
        return "", f"{where}: nieznane sterowanie '{value}' - dozwolone tylko bezpieczne parametry eBUS"
    return value, None


def validate_heating(raw, known_controls) -> tuple[dict | None, str | None]:
    known = set(known_controls)
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        return None, "Oczekiwano obiektu z polami 'circuits' i 'dhw'"
    circuits_raw = raw.get("circuits") or []
    if not isinstance(circuits_raw, list):
        return None, "'circuits' musi być listą"
    if len(circuits_raw) > MAX_CIRCUITS:
        return None, f"Maksymalna liczba obwodów to {MAX_CIRCUITS}"
    circuits: list[dict] = []
    seen: set[str] = set()
    for idx, item in enumerate(circuits_raw):
        if not isinstance(item, dict):
            return None, f"Obwód #{idx + 1}: oczekiwano obiektu"
        name = str(item.get("name") or "").strip()[:60]
        if not name:
            return None, f"Obwód #{idx + 1}: podaj nazwę"
        where = f"Obwód '{name}'"
        cid = _ID_RE.sub("_", str(item.get("id") or "").strip().lower())[:40].strip("_")
        if not cid:
            cid = f"obwod_{idx + 1}"
        while cid in seen:
            cid = f"{cid[:34]}_{idx + 1}"
        seen.add(cid)
        sensors = item.get("sensors") or []
        if not isinstance(sensors, list) or len(sensors) > MAX_SENSORS_PER_CIRCUIT:
            return None, f"{where}: 'sensors' musi być listą (maks. {MAX_SENSORS_PER_CIRCUIT})"
        clean_sensors: list[str] = []
        for s in sensors:
            val, err = _sensor_name(s, where)
            if err:
                return None, err
            if val and val not in clean_sensors:
                clean_sensors.append(val)
        temp_sensor, err = _sensor_name(item.get("temp_sensor"), where)
        if err:
            return None, err
        setpoint_sensor, err = _sensor_name(item.get("setpoint_sensor"), where)
        if err:
            return None, err
        control, err = _control_id(item.get("control"), known, where)
        if err:
            return None, err
        circuits.append({
            "id": cid, "name": name, "sensors": clean_sensors,
            "temp_sensor": temp_sensor, "setpoint_sensor": setpoint_sensor, "control": control,
        })
    dhw_raw = raw.get("dhw") or {}
    if not isinstance(dhw_raw, dict):
        return None, "'dhw' musi być obiektem"
    dhw: dict[str, str] = {}
    for key in ("sensor", "setpoint_sensor"):
        val, err = _sensor_name(dhw_raw.get(key), "Ciepła woda")
        if err:
            return None, err
        dhw[key] = val
    for key in ("control", "charge_control"):
        val, err = _control_id(dhw_raw.get(key), known, "Ciepła woda")
        if err:
            return None, err
        dhw[key] = val
    return {"circuits": circuits, "dhw": dhw}, None
