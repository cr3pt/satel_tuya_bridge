# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

"""Trwałe terminy wyłączenia dla reguł ruchu. Nigdy nie odtwarzaj włączenia."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import uuid

logger = logging.getLogger("bridge.motion_timers")
MAX_LATENESS = 300


class MotionTimers:
    def __init__(self, history):
        self.history = history
        self.resumed = set()
        self.pending = {row["target"]: row for row in history.motion_timers()}

    def trace(self, rule, outcome, message):
        try:
            self.history.trace_motion(rule or "Reguła bez nazwy", outcome, message)
        except Exception:
            logger.exception("Nie udało się zapisać przebiegu reguły")

    @staticmethod
    def identity(engine, system, device):
        if system in ("satel_output", "satel_virtual_input"):
            number = engine._satel_output_number(system, device)
            if number is None:
                return None
            cfg = engine.config.satel
            target = f"satel:{number}"
            identity = (getattr(engine.satel, "host", cfg["host"]),
                        getattr(engine.satel, "port", cfg["port"]), number)
        elif system == "tuya":
            cfg = engine.config.tuya
            local = cfg.get("devices", {}).get(device)
            entry = local or cfg.get("cloud_devices", {}).get(device)
            if not entry or not entry.get("id"):
                return None
            target = f"tuya:{device}"
            identity = (bool(local), entry["id"], entry.get("switch_code"), entry.get("cid"),
                        entry.get("cloud_account"), entry.get("gateway_id"))
        else:
            return None
        return target, hashlib.sha256(repr(identity).encode()).hexdigest()

    def remember(self, engine, system, device, rule, duration):
        identity = self.identity(engine, system, device)
        if not identity:
            return None
        target, fingerprint = identity
        timer = dict(target=target, fingerprint=fingerprint, token=uuid.uuid4().hex,
                     device=device, system=system, rule=rule or "Reguła bez nazwy",
                     deadline=time.time() + duration)
        try:
            self.history.save_motion_timer(timer)
        except Exception:
            # Awaria zapisu nie może zatrzymać odliczania w pamięci.
            logger.exception("Nie zapisano terminu wyłączenia %s", device)
            return None
        self.resumed.discard(target)
        self.pending[target] = timer
        self.trace(rule, "timer", f"{device} · włączono na {duration} s")
        return timer

    def finish(self, timer, outcome, message):
        if timer is None or self.pending.get(timer["target"]) is not timer:
            return
        self.pending.pop(timer["target"])
        self.resumed.discard(timer["target"])
        self.history.remove_motion_timer(timer["target"], timer["token"])
        self.trace(timer["rule"], outcome, f"{timer['device']} · {message}")

    def cancel(self, target):
        self.finish(self.pending.get(target), "skip", "anulowano odliczanie po zmianie stanu lub poleceniu")

    def observed_off(self, target):
        if target in self.resumed:
            self.finish(self.pending.get(target), "skip", "urządzenie jest już wyłączone")

    def restore(self, engine):
        for timer in list(self.pending.values()):
            key = engine._timer_key(timer["system"], timer["device"])
            if not self.matches(engine, timer):
                self.finish(timer, "skip", "zmieniono konfigurację lub wyłączono integrację")
                continue
            if timer["target"] in self.resumed:
                continue
            self.resumed.add(timer["target"])
            self.trace(timer["rule"], "timer", f"{timer['device']} · wznowiono odliczanie")
            engine._active_timers[key] = asyncio.create_task(self._resume(engine, timer))

    def matches(self, engine, timer):
        system = timer["system"]
        cfg = engine.config.tuya if system == "tuya" else engine.config.satel
        return cfg.get("enabled", True) and self.identity(engine, system, timer["device"]) == (
            timer["target"], timer["fingerprint"],
        )

    async def _resume(self, engine, timer):
        deadline = timer["deadline"]
        await asyncio.sleep(max(0, deadline - time.time()))
        while self.pending.get(timer["target"]) is timer:
            if time.time() > deadline + MAX_LATENESS:
                self.finish(timer, "error", "przekroczono termin o 5 min, sprawdź stan ręcznie")
                return
            if not self.matches(engine, timer):
                self.finish(timer, "skip", "zmieniono konfigurację lub wyłączono integrację")
                return
            try:
                if timer["system"] == "tuya":
                    await engine.tuya.finish_restored_timer(timer["device"])
                else:
                    if not engine.satel.is_connected:
                        await asyncio.sleep(2)
                        continue
                    await engine.satel.set_output(int(timer["target"].split(":")[1]), False)
            except Exception as exc:
                self.trace(timer["rule"], "error", f"{timer['device']} · błąd wyłączenia ({type(exc).__name__})")
                await asyncio.sleep(10)
                continue
            if self.pending.get(timer["target"]) is not timer:
                return
            self.finish(timer, "ok", "wyłączono po restarcie")
            if timer["system"] == "tuya":
                await engine._apply_tuya_own_state(timer["device"], "wyłączone")
            return
