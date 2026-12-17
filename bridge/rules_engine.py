# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime

from .config import BridgeConfig
from .logging_config import apply_log_levels
from .satel_client import SatelIntegraClient, SatelVirtualInputTrigger
from .tuya_local import TuyaLocalController, format_tuya_dps, extract_tuya_sensor_readings
from .tuya_cloud import TuyaCloudController
from .tuya_dispatch import TuyaController
from .tuya_cloud_events import TuyaCameraMotionListener
from .unifi_protect_events import UnifiProtectMotionListener
from .homewhiz_client import HomeWhizClient
from .iqua_client import IquaClient
from .esphome_client import EsphomeManager
from .lg_thinq_client import LgThinqClient
from .smartthings_client import SmartThingsClient
from .ebus_client import EbusMqttListener
from . import energy_meters, wmbus
from .plugin_lifecycle import sync_plugin_lifecycle, sync_sia
from .weather_client import fetch_forecast
from .boiler_output import build_boiler_publishers, MqttBoilerPublisher, TuyaVirtualDevicePublisher
from .history_store import HistoryStore
from .alarms import AlarmEngine
from .notifier import Notifier
from .resilience import HealthReporter
from .scheduling import is_within_window
from .conditions import evaluate_condition
from .scenes import SceneRunner
from .presence_simulation import PresenceSimulation
from .alarm_commands import MAX_COMMAND_AGE_SECONDS, selected_partitions
from .boiler_automation import BoilerAutomation
from .maintenance import run_maintenance
from .ha_discovery import build_wmbus_field_entity, wmbus_state_topic, build_all_entities
from .ha_mqtt import HomeAssistantMqttBridge
from .homekit_bridge import HomeKitBridge, resolve_homekit_config
from .flow_engine import FlowEngine
from .motion_timers import MotionTimers

logger = logging.getLogger("bridge.rules")

_SWITCH_STATES = ("włączone", "wyłączone")
OWN_ECHO_GRACE_SECONDS = 10.0


def _build_tuya_controller(tuya_cfg: dict) -> TuyaController:
    local = TuyaLocalController(tuya_cfg["devices"], tuya_cfg.get("zigbee_gateways"))
    cloud = TuyaCloudController(tuya_cfg.get("cloud_devices", {}), tuya_cfg.get("cloud_accounts", {}))
    return TuyaController(local, cloud)


class RulesEngine:
    def __init__(self, config: BridgeConfig):
        self.config = config

        self.history = HistoryStore(config.raw.get("dashboard", {}).get("db_path", "bridge_history.db"))
        notify_cfg = config.raw.get("notifications")
        if notify_cfg and not notify_cfg.get("enabled", True):
            notify_cfg = None
        self.alarms = AlarmEngine(
            config.raw.get("alarm_rules", []),
            self.history,
            notify_cfg=notify_cfg,
        )
        grace_seconds = (notify_cfg or {}).get("grace_seconds", 120)

        self.motion = MotionTimers(self.history)
        self.tuya = _build_tuya_controller(config.tuya)
        self.tuya.on_timer_cancel = lambda name: self.motion.cancel(f"tuya:{name}")
        self.satel = SatelIntegraClient(
            config.satel["host"],
            config.satel["port"],
            config.satel.get("integration_key") or "",
            config.satel.get("partition", 1),
            monitored_zones=config.satel.get("monitored_zones"),
            monitored_outputs=config.satel.get("monitored_outputs"),
            virtual_inputs=config.satel.get("virtual_inputs", {}).get("inputs"),
            encryption_key=(
                config.satel.get("encryption_key") if config.satel.get("encryption_enabled") else None
            ),
            history=self.history,
            notify_cfg=notify_cfg,
            grace_seconds=grace_seconds,
            status_poll_interval_seconds=config.satel.get("status_poll_interval_seconds", 3),
        )
        self._vi_mode = config.satel.get("virtual_inputs", {}).get("mode", "library")
        self.satel_virtual_inputs = SatelVirtualInputTrigger(
            config.satel["host"], config.satel.get("virtual_inputs", {}),
        )
        self._active_timers: dict[str | tuple[str, int | str], asyncio.Task] = {}
        self._running_targets: dict[str, int] = {}
        self._until_restored: dict[str, dict] = {}
        self._device_state_last_value: dict[tuple[str, str], str] = {}
        self._own_change_ts: dict[str, float] = {}
        self._target_gen: dict[tuple[str, int], int] = {}
        self._output_last: dict[int, bool] = {}
        self._zone_violated_state: dict[int, bool] = {}
        self._rule_and_state: dict[str, bool] = {}
        self._alarm_status_debounce_task: asyncio.Task | None = None
        self.boiler_publishers = build_boiler_publishers(config, history=self.history)
        self.ebus_listener: EbusMqttListener | None = None
        self.wmbus_listener: wmbus.WmbusMqttListener | None = None
        self._wmbus_last_history_write: dict[str, float] = {}
        self._wmbus_phases_seen: dict[str, set[int]] = {}
        self._wmbus_announced: set[tuple[str, str]] = set()
        self._wmbus_meters: dict[str, dict] = {}
        self._notify_cfg = notify_cfg
        self.notifier = Notifier(notify_cfg)
        self._satel_alarm_notify = bool((notify_cfg or {}).get("satel_alarm", True))
        self._notified_triggered: set[int] = set()
        self._grace_seconds = grace_seconds
        self._tuya_health: HealthReporter | None = None

        self._location_cfg = config.raw.get("location")

        self._rule_name_index = self._build_rule_name_index()

        self.scenes = SceneRunner(
            config.raw.get("scenes", []), self.tuya, self.satel,
            satel_virtual_inputs=self.satel_virtual_inputs, virtual_input_mode=self._vi_mode,
            history=self.history, on_tuya_state=self._apply_tuya_own_state,
            on_satel_output=self.supersede_satel_output,
        )
        self.boiler_automation = BoilerAutomation(config.raw.get("boiler_rules", []), self.scenes)
        self.esphome_manager: EsphomeManager | None = None
        self.sia_receiver = None
        self.presence_simulation = PresenceSimulation(
            config.raw.get("presence_simulation", {}), self.tuya, location_cfg=self._location_cfg, history=self.history,
        )
        self.flow_engine = FlowEngine(
            config.raw.get("flows", []), set_target_state=self._set_target_state,
            run_scene=lambda name: self.scenes.run(name), notify_cfg=notify_cfg,
            mqtt_cfg=config.raw.get("mqtt_publish", {}), location_cfg=self._location_cfg,
            get_status_value=self.history.get_status_value, set_tuya_dp=self._set_tuya_dp,
            write_event=self.history.write_event,
        )

        self._escalation_history: dict[str, list[float]] = {}
        self._camera_rule_last_triggered: dict[str, float] = {}

        self._loop = asyncio.get_event_loop()
        self.alarms.set_loop(self._loop)
        self._setup_wmbus(config)
        self.alarms.resolve_orphaned_alerts()

        self.ha_mqtt: HomeAssistantMqttBridge | None = None
        self._ha_topic_prefix = config.raw.get("home_assistant", {}).get("state_topic_prefix", "home/bridge")
        if config.raw.get("home_assistant", {}).get("enabled"):
            boiler_topic_prefix = config.boiler_output.get("mqtt", {}).get("topic_prefix", "home/boiler")
            entities = build_all_entities(config, boiler_topic_prefix)
            self.ha_mqtt = HomeAssistantMqttBridge(
                config.raw["home_assistant"], entities, history=self.history,
                notify_cfg=notify_cfg, grace_seconds=grace_seconds,
            )

        self.state_mqtt: HomeAssistantMqttBridge | None = None
        mqtt_publish_cfg = config.raw.get("mqtt_publish", {})
        self._satel_mqtt_topic = mqtt_publish_cfg.get("topics", {}).get("satel", "satel")
        self._tuya_mqtt_topic = mqtt_publish_cfg.get("topics", {}).get("tuya", "tuya")
        self._homewhiz_mqtt_topic = mqtt_publish_cfg.get("topics", {}).get("homewhiz", "homewhiz")
        self._lg_thinq_mqtt_topic = mqtt_publish_cfg.get("topics", {}).get("lg_thinq", "lg_thinq")
        self._iqua_mqtt_topic = mqtt_publish_cfg.get("topics", {}).get("iqua", "iqua")
        self._smartthings_mqtt_topic = mqtt_publish_cfg.get("topics", {}).get("smartthings", "smartthings")
        self._wmbus_mqtt_topic = mqtt_publish_cfg.get("topics", {}).get("wmbus", "wmbus")
        self._esphome_mqtt_topic = mqtt_publish_cfg.get("topics", {}).get("esphome", "esphome")
        if mqtt_publish_cfg.get("enabled", True) and config.ebus.get("mqtt_host"):
            self.state_mqtt = HomeAssistantMqttBridge(
                {"mqtt_host": config.ebus["mqtt_host"], "mqtt_port": config.ebus.get("mqtt_port", 1883)},
                entities=[], history=self.history, notify_cfg=notify_cfg, grace_seconds=grace_seconds,
            )

        self.homekit: HomeKitBridge | None = self._build_homekit(config)

    def _build_homekit(self, config: BridgeConfig) -> HomeKitBridge | None:
        """Buduje świeżą instancję HomeKitBridge (i jej akcesoria) z aktualnej
        konfiguracji. Akcesoria HAP-python są budowane raz w konstruktorze i nie
        da się ich potem dodawać/usuwać na żywo - jedyny sposób, żeby dodanie albo
        usunięcie urządzenia Tuya (albo strefy/sceny) faktycznie pojawiło się w
        Home.app bez pełnego restartu procesu, to zbudowanie nowej instancji i
        podmiana starej (patrz reload_config: stop starej, potem start nowej)."""
        homekit_cfg = config.raw.get("homekit", {})
        if not homekit_cfg.get("enabled"):
            return None
        resolved = resolve_homekit_config(config.raw)
        enabled_partitions = {
            name: info["number"] for name, info in resolved["partitions"].items() if info["enabled"]
        }
        exposed_devices = {name: info for name, info in resolved["devices"].items() if info["type"]}
        exposed_scene_names = {name for name, info in resolved["scenes"].items() if info["enabled"]}
        return HomeKitBridge(
            homekit_cfg, self.satel, self.tuya, self.scenes,
            enabled_partitions, exposed_devices, exposed_scene_names,
            persist_path=config.db_path.parent / "homekit_state.json",
            loop=self._loop, history=self.history,
        )

    def _build_rule_name_index(self) -> dict[str, int]:
        return {
            rule["name"]: idx
            for idx, rule in enumerate(self.config.motion_rules)
            if rule.get("name")
        }

    def _rule_gate_open(self, rule: dict, now: datetime, label: str) -> bool:
        if not is_within_window(rule.get("time_window"), self._location_cfg, now):
            window = rule.get("time_window") or {}
            self.motion.trace(label, "skip", f"Poza oknem czasowym {window.get('start')}–{window.get('end')}")
            return False
        condition = rule.get("condition")
        if not condition:
            return True
        try:
            checks = {}

            def read_status(key):
                checks[key] = self.history.get_status_value(key)
                return checks[key]

            allowed = evaluate_condition(
                condition, get_status_value=read_status,
                location_cfg=self._location_cfg, now=now,
            )
            if not allowed:
                message = "Niespełniony dodatkowy warunek reguły"
                if condition.get("type") == "state":
                    key = condition["key"]
                    message += f" · {key}"
                    for op, symbol in (("gt", ">"), ("gte", "≥"), ("lt", "<"), ("lte", "≤")):
                        if op in condition:
                            try:
                                actual = f"{float(checks[key]):g}"
                                threshold = f"{float(condition[op]):g}"
                            except (ValueError, TypeError):
                                message += " · brak wartości liczbowej"
                            else:
                                message += f" · odczyt {actual}, wymagane {symbol} {threshold}"
                            break
                self.motion.trace(label, "skip", message)
            return allowed
        except Exception:
            self.motion.trace(label, "error", "Błąd sprawdzania warunku")
            logger.exception(
                "Błąd ewaluacji warunku reguły ruchu '%s' - traktuję jako niespełniony",
                rule.get("name", "?"),
            )
            return False

    @staticmethod
    def _rule_sources(rule: dict) -> list[dict]:
        """Normalizuje źródła reguły do listy - reguły bez pola "sources" (stary,
        pojedynczy format) zwracają listę z jednym elementem zbudowanym z
        legacy pól "source"/"zone_number"/"source_device"/"trigger_value",
        więc cała reszta silnika może zawsze operować na liście."""
        sources = rule.get("sources")
        if sources:
            return sources
        entry = {"source": rule.get("source")}
        if rule.get("source") == "satel_zone":
            entry["zone_number"] = rule.get("zone_number")
        else:
            entry["source_device"] = rule.get("source_device")
            entry["trigger_value"] = rule.get("trigger_value")
        return [entry]

    def _source_is_active(self, entry: dict) -> bool:
        if entry.get("source") == "satel_zone":
            return self._zone_violated_state.get(entry.get("zone_number"), False)
        key = (entry.get("source"), entry.get("source_device"))
        return self._device_state_last_value.get(key) == entry.get("trigger_value")

    def _resolve_and_trigger(self, rule: dict, rule_key: str, sources: list[dict]) -> str | None:
        """Dla combinator="and": przelicza, czy WSZYSTKIE źródła są aktualnie
        aktywne, i zwraca "violated"/"restored" tylko na zboczu (przejściu
        stanu), albo None gdy nic się nie zmieniło - unika wielokrotnego
        odpalania reguły przy każdej aktualizacji jednego z wielu źródeł."""
        all_active = all(self._source_is_active(s) for s in sources)
        was_active = self._rule_and_state.get(rule_key, False)
        self._rule_and_state[rule_key] = all_active
        if all_active == was_active:
            return None
        return "violated" if all_active else "restored"

    async def handle_motion(self, source: str, zone_or_device_id, trigger: str = "violated") -> None:
        if source == "satel_zone":
            self._zone_violated_state[zone_or_device_id] = (trigger == "violated")

        await self.flow_engine.handle_motion(source, zone_or_device_id, trigger)

        now = datetime.now()
        for idx, rule in enumerate(self.config.motion_rules):
            if not rule.get("enabled", True):
                continue

            sources = self._rule_sources(rule)
            if not any(
                s.get("source") == source and (
                    source != "satel_zone" or s.get("zone_number") == zone_or_device_id
                )
                for s in sources
            ):
                continue

            rule_key = f"motion_rule_{idx}"
            if rule.get("source_combinator") == "and" and len(sources) > 1:
                effective_trigger = self._resolve_and_trigger(rule, rule_key, sources)
                if effective_trigger is None:
                    self.motion.trace(rule.get("name") or rule_key, "skip", "Bez zmiany łącznego stanu źródeł AND")
                    continue
            else:
                effective_trigger = trigger

            if not self._rule_matches_trigger(rule, effective_trigger):
                self.motion.trace(rule.get("name") or rule_key, "skip", "Inny typ zdarzenia niż ustawiony w regule")
                continue

            if not self._motion_allowed(rule, rule_key, effective_trigger, now):
                continue

            await self._fire_motion_rule(rule, rule_key, source, zone_or_device_id, effective_trigger)

    async def handle_device_state(self, source: str, device_name: str, value: str, own: bool = False) -> None:
        if source == "tuya_state" and value == "wyłączone" and not own:
            self.motion.observed_off(f"tuya:{device_name}")
        state_key = (source, device_name)
        old_value = self._device_state_last_value.get(state_key)
        self._device_state_last_value[state_key] = value
        now_mono = time.monotonic()
        if source == "tuya_state" and own:
            self._own_change_ts[device_name] = now_mono
        if old_value == value:
            return

        external = (
            source == "tuya_state" and not own
            and old_value in _SWITCH_STATES and value in _SWITCH_STATES
            and now_mono - self._own_change_ts.get(device_name, float("-inf")) > OWN_ECHO_GRACE_SECONDS
        )
        if external:
            self.tuya.cancel_pending_off(device_name)
            self.scenes.invalidate_device("tuya", device_name)
        await self.flow_engine.handle_device_state(source, device_name, value, external=external)

        now = datetime.now()
        for idx, rule in enumerate(self.config.motion_rules):
            if not rule.get("enabled", True):
                continue

            sources = self._rule_sources(rule)
            matching = [s for s in sources if s.get("source") == source and s.get("source_device") == device_name]
            if not matching:
                continue

            rule_key = f"motion_rule_{idx}"
            if rule.get("source_combinator") == "and" and len(sources) > 1:
                trigger = self._resolve_and_trigger(rule, rule_key, sources)
                if trigger is None:
                    self.motion.trace(rule.get("name") or rule_key, "skip", "Bez zmiany łącznego stanu źródeł AND")
                    continue
            else:
                trigger_value = matching[0].get("trigger_value")
                if value == trigger_value:
                    trigger = "violated"
                elif self._is_until_restored(rule) and old_value == trigger_value:
                    trigger = "restored"
                else:
                    continue

            if not self._motion_allowed(rule, rule_key, trigger, now):
                continue

            await self._fire_motion_rule(rule, rule_key, source, device_name, trigger)

    def _motion_allowed(self, rule: dict, key: str, trigger: str, now: datetime) -> bool:
        # Domknij tylko tę regułę, którą wcześniej uruchomiono w otwartym oknie.
        if trigger == "restored" and self._until_restored.get(key) == rule:
            return True
        return self._rule_gate_open(rule, now, rule.get("name") or key)

    @staticmethod
    def _is_until_restored(rule: dict) -> bool:
        return (
            "scene" not in rule
            and rule.get("action") != "turn_off"
            and rule.get("duration_seconds") in (None, 0)
        )

    @staticmethod
    def _rule_matches_trigger(rule: dict, trigger: str) -> bool:
        if RulesEngine._is_until_restored(rule):
            return True
        return rule.get("trigger_on", "violated") == trigger

    async def _fire_motion_rule(
        self, rule: dict, rule_key: str, source: str, zone_or_device_id,
        trigger: str = "violated", _chain_depth: int = 0,
    ) -> None:
        rule_name = rule.get("name")
        label = rule_name or rule_key
        event = "ustanie naruszenia" if trigger == "restored" else "aktywacja"
        self.motion.trace(label, "start", f"{source} · {zone_or_device_id} · {event}")
        reason = f"reguła ruchu '{rule_name}'" if rule_name else None
        escalation_cfg = rule.get("escalation")
        if escalation_cfg and not (trigger == "restored" and self._is_until_restored(rule)):
            history = self._escalation_history.setdefault(rule_key, [])
            history.append(time.time())
            cutoff = time.time() - escalation_cfg["window_seconds"]
            history[:] = [t for t in history if t >= cutoff]
            if len(history) >= escalation_cfg["threshold_count"]:
                logger.warning(
                    "Eskalacja reguły ruchu '%s': %d naruszeń w %ds -> scena '%s'",
                    rule_key, len(history), escalation_cfg["window_seconds"], escalation_cfg["escalated_scene"],
                )
                self.history.write_event(
                    "escalation", source=f"{source}:{zone_or_device_id}",
                    detail={"count": len(history), "scene": escalation_cfg["escalated_scene"]},
                )
                self.motion.trace(label, "start", f"Eskalacja · scena {escalation_cfg['escalated_scene']}")
                await self.scenes.run(escalation_cfg["escalated_scene"])
                history.clear()
                await self._chain_trigger(rule, trigger, _chain_depth)
                return

        if "scene" in rule:
            self.motion.trace(label, "start", f"Wywołanie sceny · {rule['scene']}")
            await self.scenes.run(rule["scene"])
            self.history.write_event(
                "motion", source=f"{source}:{zone_or_device_id}", detail={"scene": rule["scene"]},
            )
            await self._chain_trigger(rule, trigger, _chain_depth)
            return

        targets = self._rule_targets(rule)

        for target in targets:
            device, system = self._resolve_target(target, rule)
            timer = self._active_timers.get(self._timer_key(system, device))
            if timer and not timer.done():
                timer.cancel()
                identity = self.motion.identity(self, system, device)
                if identity:
                    self.motion.cancel(identity[0])

        if rule.get("action") == "turn_off":
            for target in targets:
                device, target_system = self._resolve_target(target, rule)
                await self._set_target_state(target_system, device, False, reason=reason)
                self.motion.trace(label, "ok", f"{device} · polecenie wyłączenia")
                logger.info(
                    "Reguła ruchu: %s(%s) -> wyłączenie %s (%s)",
                    source, zone_or_device_id, device, target_system,
                )
                self.history.write_event(
                    "motion", source=f"{source}:{zone_or_device_id}",
                    detail={"target_device": device, "target_system": target_system, "action": "turn_off"},
                )
            await self._chain_trigger(rule, trigger, _chain_depth)
            return

        if self._is_until_restored(rule):
            for target in targets:
                device, target_system = self._resolve_target(target, rule)
                dimmer = target.get("dimmer_level_percent", rule.get("dimmer_level_percent"))
                await self._set_target_state(target_system, device, trigger != "restored", dimmer, reason=reason)
                action = "wyłączenia" if trigger == "restored" else "włączenia"
                self.motion.trace(label, "ok", f"{device} · polecenie {action}")
                logger.info(
                    "Reguła ruchu: %s(%s) -> %s %s (%s, do ustania naruszenia)",
                    source, zone_or_device_id, "wyłączenie" if trigger == "restored" else "włączenie",
                    device, target_system,
                )
                self.history.write_event(
                    "motion", source=f"{source}:{zone_or_device_id}",
                    detail={
                        "target_device": device, "target_system": target_system,
                        "until_restored": True, "trigger": trigger,
                    },
                )
            if trigger == "restored":
                self._until_restored.pop(rule_key, None)
            else:
                self._until_restored[rule_key] = rule
            await self._chain_trigger(rule, trigger, _chain_depth)
            return

        duration = rule.get("duration_seconds")
        for target in targets:
            device, target_system = self._resolve_target(target, rule)
            dimmer = target.get("dimmer_level_percent", rule.get("dimmer_level_percent"))
            key = self._timer_key(target_system, device)
            self._active_timers[key] = asyncio.create_task(
                self._run_on_for_duration(target_system, device, duration, dimmer, rule_name, trace_label=label)
            )
        logger.info(
            "Reguła ruchu: %s(%s) -> %d cel(e) na %ss",
            source, zone_or_device_id, len(targets), duration,
        )
        self.history.write_event(
            "motion", source=f"{source}:{zone_or_device_id}",
            detail={
                "targets": [self._resolve_target(t, rule)[0] for t in targets],
                "duration_seconds": duration,
            },
        )
        await self._chain_trigger(rule, trigger, _chain_depth)

    @staticmethod
    def _rule_targets(rule: dict) -> list[dict]:
        """Normalizuje cele akcji reguły do listy - reguły bez pola "actions"
        (stary, pojedynczy format) zwracają listę z jednym elementem zbudowanym
        z legacy pól "virtual_input"/"target_device"/"target_system"."""
        if rule.get("actions"):
            return rule["actions"]
        if "virtual_input" in rule:
            return [{"virtual_input": rule["virtual_input"]}]
        return [{"target_device": rule["target_device"], "target_system": rule.get("target_system", "tuya")}]

    @staticmethod
    def _resolve_target(target: dict, rule: dict) -> tuple[str, str]:
        if "virtual_input" in target:
            return target["virtual_input"], "satel_virtual_input"
        return target["target_device"], target.get("target_system", rule.get("target_system", "tuya"))

    def _satel_output_number(self, target_system: str, device: str) -> int | None:
        if target_system == "satel_output":
            return self.satel.monitored_outputs.get(device)
        if target_system == "satel_virtual_input" and self._vi_mode != "http":
            return self.satel.virtual_inputs.get(device)
        return None

    def supersede_satel_output(self, output_number: int) -> int:
        self.motion.cancel(f"satel:{output_number}")
        key = ("satel_output", output_number)
        self._target_gen[key] = self._target_gen.get(key, 0) + 1
        return self._target_gen[key]

    def _external_satel_change(self, output_number: int) -> None:
        self.supersede_satel_output(output_number)
        for name, number in self.satel.monitored_outputs.items():
            if number == output_number:
                self.flow_engine.invalidate_device("satel_output", name)
        for name, number in self.satel.virtual_inputs.items():
            if number == output_number:
                self.flow_engine.invalidate_device("satel_virtual_input", name)
        self.scenes.invalidate_device("satel_output", output_number)

    async def _set_target_state(
        self, target_system: str, device: str, on: bool | None, dimmer: int | None = None,
        reason: str | None = None, supersede: bool = True,
    ) -> None:
        """`on=None` oznacza "zmiana stanu" (toggle) - odwrócenie AKTUALNEGO stanu
        celu zamiast wymuszenia konkretnego. Dla `satel_output` i `satel_virtual_input`
        (tryb library) stan aktualny czytamy z `SatelIntegraClient.violated_outputs`
        (na żywo, bez zapytania) - dla Tuya przez `TuyaController.toggle`. `reason`
        trafia do logu Tuya (np. nazwa reguły ruchu/flow/sceny), żeby dało się
        ustalić, co wyzwoliło daną komendę.

        Po udanym turn_on/turn_off aktualizujemy status "tuya:<device>" w historii
        OD RAZU (zanim przyjdzie potwierdzenie z kolejnego pollingu/Pulsara) - bez
        tego węzeł "Warunek stanu" reguły/flow odpalonej wielokrotnie pod rząd (np.
        strefa ruchu zgłaszająca "naruszona" co kilka sekund, dopóki trwa ruch)
        czytałby wciąż nieaktualny, stary stan i wysyłał tę samą komendę do Tuya
        wielokrotnie zamiast raz."""
        if supersede:
            number = self._satel_output_number(target_system, device)
            if number is not None:
                self.supersede_satel_output(number)
        if target_system == "satel_output":
            output_number = self.satel.monitored_outputs.get(device)
            if output_number is None:
                logger.warning(
                    "Reguła ruchu wskazuje na nieznane wyjście Satela '%s' (sprawdź zakładkę "
                    "⚙ Ustawienia -> Satel) - pomijam", device,
                )
                return
            if on is None:
                on = output_number not in self.satel.violated_outputs
            await self.satel.set_output(output_number, on)
        elif target_system == "satel_virtual_input":
            await self._trigger_virtual_input(device, on)
        elif on is None:
            await self.tuya.toggle(device, reason=reason)
        elif on:
            await self.tuya.turn_on(device, dimmer, reason=reason)
            await self._apply_tuya_own_state(device, "włączone")
        else:
            await self.tuya.turn_off(device, reason=reason)
            await self._apply_tuya_own_state(device, "wyłączone")

    async def _apply_tuya_own_state(self, device: str, value: str) -> None:
        """Jak w docstringu _set_target_state - aktualizacja statusu Tuya OD
        RAZU po własnej komendzie, ale w odróżnieniu od samego
        history.set_status, przechodzi też przez handle_device_state.

        UWAGA: bez tego druga część "docstringu" była prawdziwa tylko dla
        WŁASNEGO węzła "Warunek stanu" (bo ten czyta wprost history), ale NIE
        dla triggera innego flow/reguły nasłuchującego na TO SAMO urządzenie
        (np. "gdy gniazdko się włączy") - taki trigger czekał na najbliższy
        cykl odpytywania Tuya (status_poll_interval_seconds, domyślnie 30s),
        zamiast zauważyć zmianę, którą bridge SAM WŁAŚNIE wykonał. Dotyczyło
        to też przypadku zgłoszonego jako "trigger nie odpala" - jeśli
        urządzenie zostało włączone przez inny flow/regułę/scenę (a nie
        fizycznie/z apki), reakcja przychodziła z opóźnieniem do 30s zamiast
        natychmiast."""
        self.history.set_status(f"tuya:{device}", "tuya", value, label=device)
        await self.handle_device_state("tuya_state", device, value, own=True)

    async def _set_tuya_dp(self, device: str, dp_code: str, value: object, reason: str | None = None) -> None:
        """Wrapper wołany przez FlowEngine (węzeł "Ustaw pole Tuya") - jak
        _set_target_state, dereferencjonuje self.tuya na bieżąco (a nie w
        momencie budowy FlowEngine), żeby przetrwać podmianę self.tuya przy
        reload_config()."""
        await self.tuya.set_dp(device, dp_code, value, reason=reason)

    async def _run_on_for_duration(
        self, target_system: str, device: str, duration: float, dimmer: int | None, rule_name: str | None,
        reason: str | None = None, trace_label: str | None = None,
    ) -> None:
        label = trace_label or rule_name
        saved = None
        if reason is None:
            reason = f"reguła ruchu '{rule_name}'" if rule_name else None
        if rule_name:
            self._running_targets[rule_name] = self._running_targets.get(rule_name, 0) + 1
            self.history.set_status(f"automation:{rule_name}", "automation", "uruchomiona", label=rule_name)
        try:
            if target_system in ("satel_output", "satel_virtual_input"):
                number = self._satel_output_number(target_system, device)
                generation = self.supersede_satel_output(number) if number is not None else None
                await self._set_target_state(target_system, device, True, reason=reason, supersede=False)
                if number is not None and self._target_gen.get(("satel_output", number)) == generation:
                    saved = self.motion.remember(self, target_system, device, label, duration)
                await asyncio.sleep(duration)
                if number is not None and self._target_gen.get(("satel_output", number)) != generation:
                    logger.info(
                        "Pominięto wyłączenie '%s' po czasie - odliczanie zostało zastąpione lub anulowane", device,
                    )
                    return
                # HTTP wysyła tylko impuls. Nie rozwiązuj nazwy ponownie po reload_config.
                if number is not None:
                    await self.satel.set_output(number, False)
                    self.motion.finish(saved, "ok", "wyłączono po czasie")
            else:
                async def _on_state_change(is_on: bool, device=device) -> None:
                    nonlocal saved
                    if is_on:
                        saved = self.motion.remember(self, target_system, device, label, duration)
                    else:
                        self.motion.finish(saved, "ok", "wyłączono po czasie")
                    await self._apply_tuya_own_state(device, "włączone" if is_on else "wyłączone")

                await self.tuya.turn_on_for_duration(
                    device, duration, dimmer, reason=reason, on_state_change=_on_state_change,
                )
                if saved and self.motion.pending.get(saved["target"]) is saved:
                    self.motion.finish(saved, "error", "brak potwierdzenia wyłączenia")
        except Exception as exc:
            self.motion.trace(label, "error", f"{device} · błąd sterowania ({type(exc).__name__})")
            raise
        finally:
            if rule_name:
                self._running_targets[rule_name] -= 1
                if not self._running_targets[rule_name]:
                    del self._running_targets[rule_name]
                    self.history.set_status(f"automation:{rule_name}", "automation", "bezczynna", label=rule_name)

    def _timer_key(self, system: str, device: str) -> str | tuple[str, int | str]:
        number = self._satel_output_number(system, device)
        if number is not None:
            return ("satel_output", number)
        return device if system == "tuya" else (system, device)

    async def _chain_trigger(self, rule: dict, trigger: str, _chain_depth: int) -> None:
        chain_name = (rule.get("then_trigger_rule") or "").strip()
        if not chain_name:
            return
        if _chain_depth >= 5:
            logger.warning(
                "Łańcuch reguł ruchu przerwany (then_trigger_rule) - zbyt duża głębokość "
                "(możliwa pętla) przed wyzwoleniem '%s'", chain_name,
            )
            return

        idx = self._rule_name_index.get(chain_name)
        if idx is None or idx >= len(self.config.motion_rules):
            logger.warning(
                "Reguła '%s' ma then_trigger_rule wskazujące na nieznaną/usuniętą regułę '%s'",
                rule.get("name", "?"), chain_name,
            )
            return

        target = self.config.motion_rules[idx]
        if not target.get("enabled", True):
            logger.debug(
                "Łańcuchowe wyzwolenie '%s' pominięte - reguła docelowa wyłączona w edytorze", chain_name,
            )
            return
        now = datetime.now()
        if not self._motion_allowed(target, f"motion_rule_{idx}", trigger, now):
            logger.debug(
                "Łańcuchowe wyzwolenie '%s' pominięte - okno czasowe/warunek docelowej reguły niespełniony",
                chain_name,
            )
            return

        logger.info(
            "Reguła ruchu '%s' wyzwala kolejną regułę '%s' (then_trigger_rule)",
            rule.get("name", "?"), chain_name,
        )
        await self._fire_motion_rule(
            target, f"motion_rule_{idx}", "chain", rule.get("name", "?"), trigger, _chain_depth + 1,
        )

    async def _trigger_virtual_input(self, name: str, state: bool | None = True) -> None:
        if self._vi_mode == "http":
            if state is False:
                logger.info(
                    "Wirtualne wejście IP '%s': akcja WYŁĄCZ pominięta - tryb HTTP (ETHM-1 Plus) "
                    "obsługuje TYLKO wyzwolenie (impuls naruszenia) wejścia, nie ma odpowiednika "
                    "'wyłącz' na poziomie protokołu. Wcześniej WYŁĄCZ błędnie wysyłało dokładnie "
                    "ten sam impuls co WŁĄCZ, co powodowało samopodtrzymujące się przełączanie "
                    "(flapowanie) w regułach/flow typu włącz->opóźnienie->wyłącz.",
                    name,
                )
                return
            await self.satel_virtual_inputs.trigger(name)
            return
        output_number = self.satel.virtual_inputs.get(name)
        if output_number is None:
            logger.warning(
                "Nieznane wirtualne wejście IP Satela '%s' (sprawdź zakładkę "
                "⚙ Ustawienia -> Satel) - pomijam", name,
            )
            return
        if state is None:
            state = output_number not in self.satel.violated_outputs
        await self.satel.set_output(output_number, state)

    async def handle_light_state_change(self, device_name: str, is_on: bool) -> None:
        if not is_on:
            return
        for rule in self.config.light_to_satel_rules:
            if rule["source_device"] == device_name:
                await self._trigger_virtual_input(rule["virtual_input"])
                self.history.write_event(
                    "light_to_satel", source=f"tuya:{device_name}",
                    detail={"virtual_input": rule["virtual_input"]},
                )

    async def _on_homewhiz_state(self, appliance_name: str, state_name: str) -> None:
        self.history.set_status(f"homewhiz:{appliance_name}", "homewhiz", state_name, label=appliance_name)
        await self.handle_device_state("homewhiz_state", appliance_name, state_name)

        if self.ha_mqtt:
            self.ha_mqtt.publish_state(f"{self._ha_topic_prefix}/homewhiz/{appliance_name}/state", state_name)
        if self.state_mqtt:
            self.state_mqtt.publish_state(f"{self._homewhiz_mqtt_topic}/{appliance_name}/state", state_name)

    async def _on_lg_thinq_state(self, device_name: str, state_name: str) -> None:
        self.history.set_status(f"lg_thinq:{device_name}", "lg_thinq", state_name, label=device_name)
        await self.handle_device_state("lg_thinq_state", device_name, state_name)

        if self.ha_mqtt:
            self.ha_mqtt.publish_state(f"{self._ha_topic_prefix}/lg_thinq/{device_name}/state", state_name)
        if self.state_mqtt:
            self.state_mqtt.publish_state(f"{self._lg_thinq_mqtt_topic}/{device_name}/state", state_name)

    async def _on_iqua_state(self, device_name: str, data) -> None:
        """`data` to całe `IquaSoftenerData` (patrz bridge/iqua_client.py), nie
        gotowy string jak dla LG ThinQ/HomeWhiz - poziom soli i zużycie wody
        zmieniają się niezależnie od stanu połączenia (online/offline), więc
        zapisujemy je jako osobne statusy, tym samym wzorem co sub-odczyty
        Tuya (`:brightness`/`:battery` w _apply_tuya_device_status) - dzięki
        temu można ich użyć jako liczbowy warunek stanu (np. "poziom soli < 20%")
        bez żadnego dodatkowego okablowania w UI (ten sam generyczny picker
        kluczy statusu co wszędzie indziej)."""
        state_name = data.state.value.lower() if data.state is not None else "nieznany"
        self.history.set_status(f"iqua:{device_name}", "iqua", state_name, label=device_name)
        self.history.set_status(
            f"iqua:{device_name}:salt_level_percent", "iqua", f"{data.salt_level_percent}%",
            label=f"{device_name} (poziom soli)",
        )
        self.history.set_status(
            f"iqua:{device_name}:out_of_salt_estimated_days", "iqua", str(data.out_of_salt_estimated_days),
            label=f"{device_name} (dni do wyczerpania soli)",
        )
        self.history.set_status(
            f"iqua:{device_name}:today_use", "iqua", str(data.today_use),
            label=f"{device_name} (zużycie wody dziś)",
        )
        await self.handle_device_state("iqua_state", device_name, state_name)

        if self.ha_mqtt:
            self.ha_mqtt.publish_state(f"{self._ha_topic_prefix}/iqua/{device_name}/state", state_name)
        if self.state_mqtt:
            self.state_mqtt.publish_state(f"{self._iqua_mqtt_topic}/{device_name}/state", state_name)

    async def _on_smartthings_state(self, device_name: str, state_name: str) -> None:
        self.history.set_status(f"smartthings:{device_name}", "smartthings", state_name, label=device_name)
        await self.handle_device_state("smartthings_state", device_name, state_name)

        if self.ha_mqtt:
            self.ha_mqtt.publish_state(f"{self._ha_topic_prefix}/smartthings/{device_name}/state", state_name)
        if self.state_mqtt:
            self.state_mqtt.publish_state(f"{self._smartthings_mqtt_topic}/{device_name}/state", state_name)

    async def _on_esphome_state(self, device_name: str, entity, value) -> None:
        """W odróżnieniu od Tuya/HomeWhiz/LG ThinQ (jedno urządzenie = jeden
        stan on/off), urządzenie ESPHome wystawia wiele niezależnych encji
        (czujniki, przełączniki, światła...) - stąd każda encja jest tu
        traktowana jak odrębny "wirtualny" czujnik/urządzenie (klucz
        `urządzenie:object_id`), żeby dało się ją użyć w regułach ruchu i
        alarmach dokładnie tak samo jak dowolny inny stan."""
        object_id = entity.object_id or str(entity.key)
        sensor_key = f"{device_name}:{object_id}"
        label = f"{device_name}: {entity.name}" if entity.name else sensor_key
        value_text = ("włączone" if value else "wyłączone") if isinstance(value, bool) else str(value)

        self.history.set_status(f"esphome:{sensor_key}", "esphome", value_text, label=label)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            self.history.write_reading(f"esphome_{device_name}_{object_id}", value)
        await self.handle_device_state("esphome_state", sensor_key, value_text)
        self.alarms.on_value(f"esphome_{device_name}_{object_id}", value_text if isinstance(value, bool) else value)

        if self.ha_mqtt:
            self.ha_mqtt.publish_state(f"{self._ha_topic_prefix}/esphome/{sensor_key}/state", value)
        if self.state_mqtt:
            self.state_mqtt.publish_state(f"{self._esphome_mqtt_topic}/{sensor_key}/state", value)

    async def _on_esphome_entities(self, device_name: str, entities) -> None:
        """Wywoływane raz po (re)połączeniu z urządzeniem - zapisuje METADANE
        (typ encji) dla WSZYSTKICH encji, w tym przycisków, które nigdy nie
        wysyłają stanu (patrz komentarz przy `OnEntities` w esphome_client.py),
        żeby panel mógł je wyświetlić i obsłużyć zaraz po starcie, zanim
        nadejdzie pierwszy odczyt."""
        for info in entities:
            object_id = info.object_id or str(info.key)
            sensor_key = f"{device_name}:{object_id}"
            self.history.set_status(
                f"esphome_meta:{sensor_key}", "esphome_meta", type(info).__name__,
                label=info.name or sensor_key,
            )

    async def _on_sia_event(self, event: dict) -> None:
        """Zdarzenie przyjęte (ACK) przez odbiornik SIA DC-09 - patrz bridge/sia_receiver.py."""
        account = event.get("account", "")
        number = event.get("zone") or event.get("number") or ""
        text = f"{event.get('code', '')} {event.get('description', '')}" + (f" (nr {number})" if number else "")
        self.history.write_event("sia", source=account, detail=event)
        self.history.set_status(f"sia:{account}:last", "sia", text, label=f"SIA {account}: ostatnie zdarzenie")
        sia_cfg = self.config.raw.get("sia") or {}
        if not sia_cfg.get("notify_alarms", True) or not self.notifier.enabled:
            return
        if event.get("kind") == "alarm":
            await self.notifier.send(f"🚨 SIA: {event.get('description', 'alarm')}", f"Konto {account}: {text}.",
                                     priority="urgent")
        elif event.get("kind") == "restore":
            await self.notifier.send(f"✅ SIA: {event.get('description', 'koniec alarmu')}",
                                     f"Konto {account}: {text}.", priority="default")

    async def handle_camera_motion(self, source: str, camera_id: str) -> None:
        now = datetime.now()
        for idx, rule in enumerate(self.config.camera_alarm_rules):
            if rule["source"] != source or rule["camera_id"] != camera_id:
                continue

            if not is_within_window(rule.get("time_window"), self._location_cfg, now):
                continue

            rule_key = f"camera_rule_{idx}"
            cooldown = rule.get("cooldown_seconds", 0)
            if cooldown:
                last = self._camera_rule_last_triggered.get(rule_key, 0)
                if time.time() - last < cooldown:
                    logger.debug(
                        "Reguła kamery '%s' pominięta - w okresie karencji (%ds)", rule_key, cooldown,
                    )
                    continue
                self._camera_rule_last_triggered[rule_key] = time.time()

            if "scene" in rule:
                await self.scenes.run(rule["scene"])
                self.history.write_event(
                    "camera_alarm", source=f"{source}:{camera_id}", detail={"scene": rule["scene"]},
                )
                continue

            action = rule["action"]
            if action == "virtual_input":
                await self._trigger_virtual_input(rule["virtual_input"])
            elif action == "output":
                await self.satel.set_output(rule["output_number"], True)
            elif action == "arm":
                await self.satel.arm(rule.get("arm_mode", 0), rule.get("partitions"))
            logger.info("Reguła kamery: %s(%s) -> %s", source, camera_id, action)
            self.history.write_event(
                "camera_alarm", source=f"{source}:{camera_id}", detail={"action": action},
            )

    def handle_boiler_value(self, sensor_cfg: dict, value) -> None:
        name = sensor_cfg["name"]
        label = sensor_cfg.get("label", name)
        targets = sensor_cfg.get("targets", {})
        is_numeric = isinstance(value, (int, float))

        if targets.get("history", True):
            if is_numeric:
                self.history.write_reading(name, value)
            self.history.set_status(f"boiler:{name}", "boiler", value, label=label)

        self.alarms.on_value(name, value)

        asyncio.run_coroutine_threadsafe(self.boiler_automation.on_value(name, value), self._loop)

        if targets.get("mqtt_publish") and "mqtt" in self.boiler_publishers:
            self.boiler_publishers["mqtt"].publish(name, value)

        if targets.get("tuya_virtual_device") and "tuya" in self.boiler_publishers:
            dp_code = targets.get("tuya_dp")
            if not dp_code:
                logger.warning(
                    "Czujnik '%s' ma tuya_virtual_device=true, ale brak targets.tuya_dp w config.yaml - pomijam", name,
                )
            elif not is_numeric:
                logger.warning(
                    "Czujnik '%s' ma wartość tekstową ('%s') - wirtualne urządzenia Tuya (DP typu 'value') "
                    "oczekują zwykle liczby; sprawdź typ DP na platformie Tuya, jeśli chcesz wysyłać tekst/status.",
                    name, value,
                )
                self.boiler_publishers["tuya"].publish_to_dp(dp_code, value)
            else:
                self.boiler_publishers["tuya"].publish_to_dp(dp_code, value)

    def _setup_wmbus(self, config) -> None:
        """Wczytuje liczniki i rejestruje alarmy ciszy (stale). Wołane też po
        reloadzie, bo reload tworzy nowy AlarmEngine."""
        wm = config.raw.get("wmbus", {}) or {}
        self._wmbus_meters = {}
        if not wm.get("enabled"):
            return
        for raw_meter in wm.get("meters", []) or []:
            m = wmbus.normalize_meter(raw_meter)
            self._wmbus_meters[m["name"]] = m
            if m["max_silence_minutes"] > 0:
                self.alarms.add_rule({
                    "name": f"Brak telegramów wM-Bus: {m['label']}", "sensor": f"wmbus_{m['name']}",
                    "condition": "stale", "max_age_seconds": m["max_silence_minutes"] * 60,
                })

    def handle_wmbus_reading(self, meter_cfg: dict, telegram: dict) -> None:
        meter = self._wmbus_meters.get(meter_cfg["name"]) or wmbus.normalize_meter(meter_cfg)
        name, label = meter["name"], meter["label"]
        now = time.time()
        self.alarms.on_value(f"wmbus_{name}", "telegram")

        fields = wmbus.numeric_fields(telegram)
        write_history = (now - self._wmbus_last_history_write.get(name, 0)) >= meter["min_history_interval_seconds"]
        if write_history:
            self._wmbus_last_history_write[name] = now

        for field, value in fields.items():
            sensor = f"wmbus_{name}_{field}"
            phase = wmbus.detect_phase(field)
            field_label = f"{label}: {field}" + (f" [L{phase}]" if phase else "")
            if write_history:
                self.history.write_reading(sensor, value)
            self.history.set_status(f"wmbus:{name}:{field}", "wmbus", value, label=field_label)
            if phase and wmbus.is_voltage_field(field):
                self._ensure_wmbus_voltage_rules(meter, sensor, phase)
            self.alarms.on_value(sensor, value)
            asyncio.run_coroutine_threadsafe(self.boiler_automation.on_value(sensor, value), self._loop)
            if self.ha_mqtt and meter["home_assistant"]:
                self._publish_wmbus_to_ha(meter, field, value)
            if self.state_mqtt:
                self.state_mqtt.publish_state(f"{self._wmbus_mqtt_topic}/{name}/{field}/state", value)

        if isinstance(telegram.get("status"), str):
            self.history.set_status(f"wmbus:{name}:status", "wmbus", telegram["status"], label=f"{label}: status")
        self._track_wmbus_phases(meter, fields)

    def _ensure_wmbus_voltage_rules(self, meter: dict, sensor: str, phase: int) -> None:
        label = meter["label"]
        if "voltage_min" in meter:
            self.alarms.add_rule({
                "name": f"Niskie napięcie L{phase}: {label}", "sensor": sensor,
                "condition": "below", "threshold": meter["voltage_min"], "hysteresis": 2,
            })
        if "voltage_max" in meter:
            self.alarms.add_rule({
                "name": f"Wysokie napięcie L{phase}: {label}", "sensor": sensor,
                "condition": "above", "threshold": meter["voltage_max"], "hysteresis": 2,
            })

    def _track_wmbus_phases(self, meter: dict, fields: dict) -> None:
        """Które fazy licznik faktycznie raportuje (suma z wielu telegramów -
        część liczników rozdziela fazy na różne telegramy)."""
        name = meter["name"]
        seen = self._wmbus_phases_seen.setdefault(name, set())
        before = set(seen)
        seen |= wmbus.phases_in(fields)
        if meter["phases"] != 3 and not seen:
            return
        expected = {1, 2, 3} if meter["phases"] == 3 else seen
        missing = expected - seen
        text = " ".join(f"L{p}" for p in sorted(seen)) or "brak"
        if missing:
            text += " (brak: " + ", ".join(f"L{p}" for p in sorted(missing)) + ")"
        self.history.set_status(f"wmbus:{name}:phases", "wmbus", text, label=f"{meter['label']}: fazy")
        if seen != before:
            self.history.write_event("wmbus", source=name, detail={"phases": sorted(seen), "missing": sorted(missing)})

    def _publish_wmbus_to_ha(self, meter: dict, field: str, value) -> None:
        ha_cfg = self.config.raw.get("home_assistant", {})
        if (meter["name"], field) not in self._wmbus_announced:
            self._wmbus_announced.add((meter["name"], field))
            self.ha_mqtt.publish_discovery(build_wmbus_field_entity(meter, field, ha_cfg, self._ha_topic_prefix))
        self.ha_mqtt.publish_state(wmbus_state_topic(self._ha_topic_prefix, meter["name"], field), str(value))

    async def _stale_check_loop(self) -> None:
        while True:
            await asyncio.sleep(60)
            try:
                await self.alarms.check_stale_sensors()
            except Exception:
                logger.exception("Błąd w pętli sprawdzania nieaktywnych czujników")

    async def _heartbeat_loop(self, interval_seconds: float = 20.0) -> None:
        heartbeat_path = self.config.db_path.parent / ".bridge_heartbeat"
        while True:
            try:
                heartbeat_path.write_text(str(time.time()))
            except OSError:
                logger.exception("Nie udało się zapisać pliku heartbeat (%s)", heartbeat_path)
            await asyncio.sleep(interval_seconds)

    async def _maintenance_loop(self) -> None:
        maint_cfg = self.config.raw.get("maintenance", {})
        if not maint_cfg.get("run_in_process", True):
            logger.info("Automatyczna rotacja/backup wyłączona w procesie (maintenance.run_in_process: false)")
            return

        interval_seconds = maint_cfg.get("interval_hours", 24) * 3600
        await asyncio.sleep(60)
        loop = asyncio.get_event_loop()
        while True:
            try:
                summary = await loop.run_in_executor(None, run_maintenance, self.config)
                logger.info("Automatyczna rotacja/backup bazy zakończona: %s", summary)
                self.history.write_event("system", detail={"message": "Rotacja/backup bazy zakończone", **summary})
            except Exception:
                logger.exception("Błąd podczas automatycznej rotacji/backupu bazy")
            await asyncio.sleep(interval_seconds)

    async def _command_poll_loop(self, interval_seconds: float = 1.5) -> None:
        while True:
            try:
                for cmd in self.history.get_pending_commands():
                    await self._execute_command(cmd)
            except Exception:
                logger.exception("Błąd w pętli wykonywania komend z panelu")
            await asyncio.sleep(interval_seconds)

    async def _execute_command(self, cmd: dict) -> None:
        try:
            if cmd["command"] in ("satel_arm", "satel_disarm"):
                # Sprawdź tuż przed wykonaniem, także po oczekiwaniu na inne polecenia.
                if not 0 <= time.time() - cmd["ts"] <= MAX_COMMAND_AGE_SECONDS:
                    self.history.mark_command_error(cmd["id"], "Polecenie alarmowe utraciło ważność")
                    return
                partitions = selected_partitions(
                    {"partitions": cmd["params"].get("partitions")}, self.config.satel.get("partitions", {}),
                )
            if cmd["command"] == "satel_arm":
                mode = cmd["params"].get("mode", 0)
                await self.satel.arm(mode=mode, partitions=partitions)
                self.history.mark_command_done(cmd["id"], {"message": f"Uzbrojono strefy {partitions}"})
            elif cmd["command"] == "satel_disarm":
                await self.satel.disarm(partitions=partitions)
                self.history.mark_command_done(cmd["id"], {"message": f"Rozbrojono strefy {partitions}"})
            elif cmd["command"] == "satel_virtual_input":
                name = cmd["params"]["name"]
                await self._trigger_virtual_input(name)
                self.history.mark_command_done(cmd["id"], {"message": f"Aktywowano wirtualne wejście '{name}'"})
            elif cmd["command"] == "tuya_on":
                name = cmd["params"]["name"]
                await self.tuya.turn_on(name, reason="panel (ręcznie)")
                self.history.mark_command_done(cmd["id"], {"message": f"Włączono '{name}'"})
                self._schedule_tuya_status_refresh(name)
            elif cmd["command"] == "tuya_off":
                name = cmd["params"]["name"]
                await self.tuya.turn_off(name, reason="panel (ręcznie)")
                self.history.mark_command_done(cmd["id"], {"message": f"Wyłączono '{name}'"})
                self._schedule_tuya_status_refresh(name)
            elif cmd["command"] == "run_scene":
                name = cmd["params"]["name"]
                if not self.scenes.exists(name):
                    self.history.mark_command_error(cmd["id"], f"Nieznana scena: '{name}'")
                else:
                    await self.scenes.run(name)
                    self.history.mark_command_done(cmd["id"], {"message": f"Uruchomiono scenę '{name}'"})
            elif cmd["command"] == "run_flow":
                flow_id = cmd["params"]["flow_id"]
                try:
                    await self.flow_engine.run_flow(flow_id)
                    self.history.mark_command_done(cmd["id"], {"message": f"Uruchomiono flow '{flow_id}'"})
                except ValueError as exc:
                    self.history.mark_command_error(cmd["id"], str(exc))
            elif cmd["command"] == "mqtt_publish":
                topic = cmd["params"]["topic"]
                payload = cmd["params"].get("payload", "")
                retain = cmd["params"].get("retain", False)
                publisher = self.state_mqtt or self.ha_mqtt or self.boiler_publishers.get("mqtt")
                if publisher is None:
                    self.history.mark_command_error(
                        cmd["id"],
                        "Brak aktywnego połączenia MQTT (włącz 'Publikacja stanu do MQTT', "
                        "Home Assistant, albo powiąż czujnik kotła z MQTT)",
                    )
                else:
                    publisher.publish_raw(topic, payload, retain=retain)
                    self.history.mark_command_done(cmd["id"], {"message": f"Opublikowano na '{topic}'"})
            elif cmd["command"] in ("esphome_switch", "esphome_light", "esphome_button"):
                device_name = cmd["params"]["device"]
                object_id = cmd["params"]["object_id"]
                device = self.esphome_manager.get_device(device_name) if self.esphome_manager else None
                if device is None:
                    self.history.mark_command_error(cmd["id"], f"Nieznane urządzenie ESPHome: '{device_name}'")
                elif cmd["command"] == "esphome_switch":
                    device.switch_set(object_id, bool(cmd["params"]["state"]))
                    self.history.mark_command_done(cmd["id"], {"message": f"Przełącznik '{object_id}' ustawiony"})
                elif cmd["command"] == "esphome_light":
                    device.light_set(
                        object_id, bool(cmd["params"]["state"]), brightness=cmd["params"].get("brightness"),
                    )
                    self.history.mark_command_done(cmd["id"], {"message": f"Światło '{object_id}' ustawione"})
                else:
                    device.button_press(object_id)
                    self.history.mark_command_done(cmd["id"], {"message": f"Przycisk '{object_id}' naciśnięty"})
            elif cmd["command"] == "reload_config":
                result = await self.reload_config()
                self.history.mark_command_done(cmd["id"], result)
            elif cmd["command"] == "restart_process":
                self.history.mark_command_done(cmd["id"], {"message": "Restartuję proces bridge'a"})
                self.history.write_event("system", detail={"message": "Restart procesu bridge'a zażądany z panelu"})
                asyncio.get_event_loop().call_later(0.5, os._exit, 0)
            else:
                self.history.mark_command_error(cmd["id"], f"Nieznana komenda: {cmd['command']}")
        except Exception as exc:
            logger.exception("Błąd wykonania komendy #%s (%s)", cmd["id"], cmd["command"])
            self.history.mark_command_error(cmd["id"], str(exc))

    def _prune_esphome_health(self) -> None:
        """Usuwa stan połączenia ESPHome urządzeń, z którymi bridge się NIE
        łączy (wtyczka albo urządzenie wyłączone, urządzenie usunięte) - inaczej
        w panelu wisiał ostatni "rozłączono" sprzed wyłączenia."""
        active = {f"health:esphome_{name}" for name in (self.esphome_manager.devices if self.esphome_manager else {})}
        for row in self.history.get_status("system_health"):
            if row["key"].startswith("health:esphome_") and row["key"] not in active:
                self.history.delete_status(row["key"])

    async def reload_config(self) -> dict:
        new_config = BridgeConfig.load(self.config.db_path)
        self.config = new_config
        self._until_restored = {
            key: rule for i, rule in enumerate(new_config.motion_rules)
            if self._until_restored.get(key := f"motion_rule_{i}") == rule
        }
        apply_log_levels(new_config.raw)
        self._rule_name_index = self._build_rule_name_index()
        self._location_cfg = new_config.raw.get("location")

        self.tuya = _build_tuya_controller(new_config.tuya)
        self.tuya.on_timer_cancel = lambda name: self.motion.cancel(f"tuya:{name}")

        self.satel.monitored_zones = new_config.satel.get("monitored_zones", {})
        self.satel.monitored_outputs = new_config.satel.get("monitored_outputs", {})
        self.satel.virtual_inputs = new_config.satel.get("virtual_inputs", {}).get("inputs", {})
        self._vi_mode = new_config.satel.get("virtual_inputs", {}).get("mode", "library")
        self.satel_virtual_inputs = SatelVirtualInputTrigger(
            new_config.satel["host"], new_config.satel.get("virtual_inputs", {}),
        )
        self.satel.status_poll_interval_seconds = new_config.satel.get("status_poll_interval_seconds", 3)

        self.scenes = SceneRunner(
            new_config.raw.get("scenes", []), self.tuya, self.satel,
            satel_virtual_inputs=self.satel_virtual_inputs, virtual_input_mode=self._vi_mode,
            history=self.history, on_tuya_state=self._apply_tuya_own_state,
            on_satel_output=self.supersede_satel_output,
        )
        self.flow_engine.update_flows(new_config.raw.get("flows", []))
        self.flow_engine.location_cfg = self._location_cfg
        self.boiler_automation = BoilerAutomation(new_config.raw.get("boiler_rules", []), self.scenes)
        self.alarms = AlarmEngine(new_config.raw.get("alarm_rules", []), self.history, notify_cfg=self._notify_cfg)
        self.alarms.set_loop(self._loop)
        self._setup_wmbus(new_config)
        self.alarms.resolve_orphaned_alerts()
        if self.wmbus_listener is not None:
            self.wmbus_listener.update_meters(list(self._wmbus_meters.values()))
        await sync_plugin_lifecycle(self, new_config)

        self.presence_simulation.cfg = new_config.raw.get("presence_simulation", {})
        self.presence_simulation.location_cfg = self._location_cfg

        old_homekit = self.homekit
        if old_homekit is not None:
            await old_homekit.async_stop()
        self.homekit = self._build_homekit(new_config)
        if self.homekit is not None:
            await self.homekit.async_start()

        if self.ebus_listener is not None:
            self.ebus_listener.update_sensors(new_config.ebus)

        sensors = new_config.ebus.get("sensors", [])
        if any(s.get("targets", {}).get("mqtt_publish") for s in sensors) and "mqtt" not in self.boiler_publishers:
            self.boiler_publishers["mqtt"] = MqttBoilerPublisher(
                new_config.boiler_output["mqtt"], history=self.history, notify_cfg=self._notify_cfg,
            )
        if any(s.get("targets", {}).get("tuya_virtual_device") for s in sensors) and "tuya" not in self.boiler_publishers:
            try:
                self.boiler_publishers["tuya"] = TuyaVirtualDevicePublisher(
                    new_config.tuya["cloud"], new_config.boiler_output["tuya_virtual_device"],
                )
            except Exception:
                logger.exception(
                    "Nie udało się zainicjować wirtualnego urządzenia Tuya przy przeładowaniu "
                    "konfiguracji - ten kanał zostanie wyłączony, reszta reloadu się powiodła."
                )

        self._seed_satel_status_labels()
        self._seed_tuya_status_labels()
        self._seed_homewhiz_status_labels()
        self._seed_lg_thinq_status_labels()
        self._seed_iqua_status_labels()
        self._seed_smartthings_status_labels()
        self._seed_automation_status_labels()
        energy_meters.sync_energy_sensors(self.history, self.config.raw.get("energy"))

        logger.info("Konfiguracja przeładowana bez restartu procesu")
        self.history.write_event("system", detail={"message": "Konfiguracja przeładowana (bez restartu procesu)"})
        return {
            "message": "Konfiguracja przeładowana bez restartu procesu (czujniki eBUS, pola Satela, "
                       "urządzenia Tuya, automatyzacje, alarmy progowe). Zmiany połączeń (host/port/"
                       "klucze/brokery MQTT, zakładka 🔌 Połączenia) wciąż wymagają pełnego restartu.",
        }

    async def _apply_tuya_device_status(self, device_name: str, dps: dict | None) -> None:
        if dps is None:
            is_local = device_name in self.config.tuya.get("devices", {})
            tuya_value = "poza siecią" if is_local else "niedostępne"
            self.history.set_status(f"tuya:{device_name}", "tuya", tuya_value, label=device_name)
            await self.handle_device_state("tuya_state", device_name, tuya_value)
            return
        local_cfg = self.config.tuya.get("devices", {}).get(device_name)
        cloud_cfg = self.config.tuya.get("cloud_devices", {}).get(device_name)
        schema = (local_cfg or {}).get("dp_schema") or {}
        preferred_switch_key = (cloud_cfg or {}).get("switch_code")
        is_on, extra_status = format_tuya_dps(dps, schema=schema, preferred_switch_key=preferred_switch_key)
        if is_on:
            tuya_value = "włączone"
        elif is_on is not None:
            tuya_value = "wyłączone"
        else:
            tuya_value = extra_status or "?"
        self.history.set_status(f"tuya:{device_name}", "tuya", tuya_value, label=device_name)
        await self.handle_device_state("tuya_state", device_name, tuya_value)
        if self.ha_mqtt and is_on is not None:
            self.ha_mqtt.publish_state(
                f"{self._ha_topic_prefix}/tuya/{device_name}/state",
                "ON" if is_on else "OFF",
            )
        if self.state_mqtt and is_on is not None:
            self.state_mqtt.publish_state(
                f"{self._tuya_mqtt_topic}/{device_name}/state",
                "ON" if is_on else "OFF",
            )
        percent = None
        if local_cfg and local_cfg.get("type") == "dimmer" and local_cfg.get("dimmer_dp") in dps:
            lo, hi = local_cfg.get("dimmer_range", [10, 1000])
            raw = dps[local_cfg["dimmer_dp"]]
            percent = round((raw - lo) / (hi - lo) * 100) if hi > lo else 0
            self.history.set_status(
                f"tuya:{device_name}:brightness", "tuya", f"{percent}%",
                label=f"{device_name} (jasność)",
            )
        if self.homekit and is_on is not None:
            self.homekit.update_tuya_state(device_name, is_on, percent)
        sensor_readings = extract_tuya_sensor_readings(dps, schema)
        if "soil_humidity_percent" in sensor_readings:
            self.history.set_status(
                f"tuya:{device_name}:soil_humidity", "tuya", f"{sensor_readings['soil_humidity_percent']}%",
                label=f"{device_name} (wilgotność gleby)",
            )
        if "humidity_percent" in sensor_readings:
            self.history.set_status(
                f"tuya:{device_name}:humidity", "tuya", f"{sensor_readings['humidity_percent']}%",
                label=f"{device_name} (wilgotność)",
            )
        if "temperature_celsius" in sensor_readings:
            self.history.set_status(
                f"tuya:{device_name}:temperature", "tuya", f"{sensor_readings['temperature_celsius']}°C",
                label=f"{device_name} (temperatura)",
            )
        if "contact_open" in sensor_readings:
            self.history.set_status(
                f"tuya:{device_name}:contact", "tuya", "tak" if sensor_readings["contact_open"] else "nie",
                label=f"{device_name} (kontaktron)",
            )
        if "leak_detected" in sensor_readings:
            self.history.set_status(
                f"tuya:{device_name}:leak", "tuya", "tak" if sensor_readings["leak_detected"] else "nie",
                label=f"{device_name} (czujnik zalania)",
            )
        if "battery_percent" in sensor_readings:
            self.history.set_status(
                f"tuya:{device_name}:battery", "tuya", f"{sensor_readings['battery_percent']}%",
                label=f"{device_name} (bateria)",
            )
        if self.homekit and sensor_readings:
            self.homekit.update_tuya_sensor_state(device_name, sensor_readings)

    def _schedule_tuya_status_refresh(self, device_name: str, delay_seconds: float = 1.5) -> None:
        async def _refresh() -> None:
            await asyncio.sleep(delay_seconds)
            try:
                dps = await self.tuya.get_status(device_name)
            except Exception:
                logger.exception("Nie udało się odświeżyć statusu Tuya '%s' po komendzie", device_name)
                return
            await self._apply_tuya_device_status(device_name, dps)

        asyncio.ensure_future(_refresh())

    async def _tuya_status_poll_loop(self) -> None:
        self._tuya_health = HealthReporter(
            "tuya_local", history=self.history, notify_cfg=self._notify_cfg, grace_seconds=self._grace_seconds,
        )
        while True:
            try:
                statuses = await self.tuya.get_all_statuses()
                unreachable = [name for name, dps in statuses.items() if dps is None]
                all_unreachable = statuses and len(unreachable) == len(statuses)
                self._tuya_health.report(
                    not all_unreachable,
                    f"niedostępne: {', '.join(unreachable)}" if unreachable else "",
                )
                for device_name, dps in statuses.items():
                    await self._apply_tuya_device_status(device_name, dps)
            except Exception:
                logger.exception("Błąd w pętli odpytywania statusów Tuya")
            await asyncio.sleep(self.config.tuya.get("status_poll_interval_seconds", 15))

    async def _weather_poll_loop(self, interval_seconds: float = 3 * 3600) -> None:
        """Cyklicznie pobiera prognozę opadów dla lokalizacji ustawionej w
        sekcji "🌍 Lokalizacja" (ta sama, co dla wschodu/zachodu słońca) i
        publikuje ją jako statusy widoczne na panelu głównym oraz do użycia
        w Warunku stanu (Flow) / dodatkowym warunku reguły ruchu - np.
        "weather:precipitation_probability_percent >= 60" jako warunek
        blokujący podlewanie. Bez skonfigurowanej lokalizacji pętla w ogóle
        się nie uruchamia (patrz start())."""
        while True:
            try:
                forecast = await fetch_forecast(
                    self._location_cfg["latitude"], self._location_cfg["longitude"],
                )
                if forecast is not None:
                    self.history.set_status(
                        "weather:precipitation_probability_percent", "weather",
                        str(forecast["precipitation_probability_percent"]), label="Prawdopodobieństwo opadów (%)",
                    )
                    self.history.set_status(
                        "weather:precipitation_sum_mm", "weather",
                        str(forecast["precipitation_sum_mm"]), label="Suma opadów dziś (mm)",
                    )
            except Exception:
                logger.exception("Błąd w pętli odpytywania prognozy pogody")
            await asyncio.sleep(interval_seconds)

    def _seed_satel_status_labels(self) -> None:
        satel_enabled = self.config.satel.get("enabled", True)
        seen = set() if not satel_enabled else (
            {s["key"] for s in self.history.get_status("satel_input")}
            | {s["key"] for s in self.history.get_status("satel_output")}
            | {s["key"] for s in self.history.get_status("satel_partition")}
        )
        input_keys = {f"satel_input:{number}" for number in self.satel.monitored_zones.values()}
        output_keys = {f"satel_output:{number}" for number in self.satel.monitored_outputs.values()}
        partition_keys = {
            f"satel_partition:{number}" for number in self.config.satel.get("partitions", {}).values()
        }
        unavailable = "brak danych (wtyczka wyłączona)"
        for name, number in self.satel.monitored_zones.items():
            key = f"satel_input:{number}"
            if key not in seen:
                self.history.set_status(key, "satel_input", unavailable if not satel_enabled else "OK", label=name)
        for name, number in self.satel.monitored_outputs.items():
            key = f"satel_output:{number}"
            if key not in seen:
                self.history.set_status(
                    key, "satel_output", unavailable if not satel_enabled else "wyłączone", label=name,
                )
        for name, number in self.config.satel.get("partitions", {}).items():
            key = f"satel_partition:{number}"
            if key not in seen:
                self.history.set_status(
                    key, "satel_partition", unavailable if not satel_enabled else "nieznany", label=name,
                )

        self.history.prune_status("satel_input", input_keys)
        self.history.prune_status("satel_output", output_keys)
        self.history.prune_status("satel_partition", partition_keys)

    def _seed_tuya_status_labels(self) -> None:
        seen = {s["key"] for s in self.history.get_status("tuya")}
        for name in self.tuya.devices_cfg:
            key = f"tuya:{name}"
            if key not in seen:
                self.history.set_status(key, "tuya", "?", label=name)

        tuya_status_suffixes = (
            "brightness", "soil_humidity", "contact", "leak", "battery", "humidity", "temperature",
        )
        tuya_keys = {f"tuya:{name}" for name in self.tuya.devices_cfg}
        for suffix in tuya_status_suffixes:
            tuya_keys |= {f"tuya:{name}:{suffix}" for name in self.tuya.devices_cfg}
        self.history.prune_status("tuya", tuya_keys)

    def _seed_homewhiz_status_labels(self) -> None:
        homewhiz_cfg = self.config.homewhiz or {}
        appliance_names = set((homewhiz_cfg.get("appliances") or {}).keys())
        seen = {s["key"] for s in self.history.get_status("homewhiz")}
        for name in appliance_names:
            key = f"homewhiz:{name}"
            if key not in seen:
                self.history.set_status(key, "homewhiz", "nieznany", label=name)

        homewhiz_keys = {f"homewhiz:{name}" for name in appliance_names}
        self.history.prune_status("homewhiz", homewhiz_keys)

    def _seed_lg_thinq_status_labels(self) -> None:
        lg_thinq_cfg = self.config.lg_thinq or {}
        device_names = set((lg_thinq_cfg.get("devices") or {}).keys())
        seen = {s["key"] for s in self.history.get_status("lg_thinq")}
        for name in device_names:
            key = f"lg_thinq:{name}"
            if key not in seen:
                self.history.set_status(key, "lg_thinq", "nieznany", label=name)

        lg_thinq_keys = {f"lg_thinq:{name}" for name in device_names}
        self.history.prune_status("lg_thinq", lg_thinq_keys)

    def _seed_iqua_status_labels(self) -> None:
        iqua_cfg = self.config.iqua or {}
        device_names = set((iqua_cfg.get("devices") or {}).keys())
        seen = {s["key"] for s in self.history.get_status("iqua")}
        for name in device_names:
            key = f"iqua:{name}"
            if key not in seen:
                self.history.set_status(key, "iqua", "nieznany", label=name)

        iqua_suffixes = ("salt_level_percent", "out_of_salt_estimated_days", "today_use")
        iqua_keys = {f"iqua:{name}" for name in device_names}
        for suffix in iqua_suffixes:
            iqua_keys |= {f"iqua:{name}:{suffix}" for name in device_names}
        self.history.prune_status("iqua", iqua_keys)

    def _seed_smartthings_status_labels(self) -> None:
        smartthings_cfg = self.config.smartthings or {}
        device_names = set((smartthings_cfg.get("devices") or {}).keys())
        seen = {s["key"] for s in self.history.get_status("smartthings")}
        for name in device_names:
            key = f"smartthings:{name}"
            if key not in seen:
                self.history.set_status(key, "smartthings", "nieznany", label=name)

        smartthings_keys = {f"smartthings:{name}" for name in device_names}
        self.history.prune_status("smartthings", smartthings_keys)

    def _seed_automation_status_labels(self) -> None:
        seen = {s["key"] for s in self.history.get_status("automation")}
        valid_keys = {f"automation:{scene_name}" for scene_name in self.scenes.scenes}
        for scene_name in self.scenes.scenes:
            key = f"automation:{scene_name}"
            if key not in seen:
                self.history.set_status(key, "automation", "bezczynna", label=scene_name)
        for rule in self.config.motion_rules:
            name = rule.get("name")
            if name and "scene" not in rule and rule.get("action") != "turn_off":
                key = f"automation:{name}"
                valid_keys.add(key)
                if key not in seen:
                    self.history.set_status(key, "automation", "bezczynna", label=name)

        self.history.prune_status("automation", valid_keys)

    async def _on_satel_output_change(self, status: dict) -> None:
        output_name_by_number = {v: k for k, v in self.satel.monitored_outputs.items()}
        for output_number, active in status.items():
            if not active:
                self.motion.observed_off(f"satel:{output_number}")
            previous = self._output_last.get(output_number)
            self._output_last[output_number] = bool(active)
            if (previous is not None and previous != bool(active)
                    and not self.satel.recent_own_output(output_number, OWN_ECHO_GRACE_SECONDS)):
                self._external_satel_change(output_number)
            self.history.set_status(
                f"satel_output:{output_number}", "satel_output",
                "włączone" if active else "wyłączone",
                label=output_name_by_number.get(output_number, f"wyjście {output_number}"),
            )
            if self.ha_mqtt:
                self.ha_mqtt.publish_state(
                    f"{self._ha_topic_prefix}/satel/output/{output_number}/state",
                    "ON" if active else "OFF",
                )
            if self.state_mqtt:
                self.state_mqtt.publish_state(
                    f"{self._satel_mqtt_topic}/output/{output_number}/state",
                    "ON" if active else "OFF",
                )

    async def _on_alarm_status_change(self) -> None:
        if self._alarm_status_debounce_task is not None and not self._alarm_status_debounce_task.done():
            self._alarm_status_debounce_task.cancel()
        self._alarm_status_debounce_task = asyncio.create_task(self._debounced_alarm_status_change())

    async def _debounced_alarm_status_change(self) -> None:
        try:
            await asyncio.sleep(0.15)
        except asyncio.CancelledError:
            return
        await self._handle_alarm_status_change()

    async def _handle_alarm_status_change(self) -> None:
        armed_numbers = self.satel.armed_partition_numbers
        triggered_numbers = self.satel.triggered_partition_numbers
        partition_name_by_number = {v: k for k, v in self.config.satel.get("partitions", {}).items()}
        await self._notify_satel_alarm(triggered_numbers, partition_name_by_number)
        for partition_number in self.config.satel.get("partitions", {}).values():
            armed = partition_number in armed_numbers
            self.history.set_status(
                f"satel_partition:{partition_number}", "satel_partition",
                "uzbrojona" if armed else "rozbrojona",
                label=partition_name_by_number.get(partition_number, f"strefa {partition_number}"),
            )
            if self.ha_mqtt:
                self.ha_mqtt.publish_state(
                    f"{self._ha_topic_prefix}/satel/partition/{partition_number}/state",
                    "ON" if armed else "OFF",
                )
            if self.state_mqtt:
                self.state_mqtt.publish_state(
                    f"{self._satel_mqtt_topic}/partition/{partition_number}/state",
                    "ON" if armed else "OFF",
                )
            if self.homekit:
                self.homekit.update_partition_state(
                    partition_number, armed, triggered=partition_number in triggered_numbers,
                )


    async def _notify_satel_alarm(self, triggered_numbers: set[int], names: dict[int, str]) -> None:
        newly = set(triggered_numbers) - self._notified_triggered
        cleared = self._notified_triggered - set(triggered_numbers)
        self._notified_triggered = set(triggered_numbers)
        if not newly and not cleared:
            return

        def label(numbers: set[int]) -> str:
            return ", ".join(names.get(n, f"strefa {n}") for n in sorted(numbers))

        if newly:
            violated = [r["label"] for r in self.history.get_status("satel_input") if r["value"] == "naruszone"]
            detail = {"partitions": sorted(newly), "violated_inputs": violated}
            self.history.write_event("alarm", source="satel", detail=detail)
            text = f"Alarm w strefie: {label(newly)}."
            if violated:
                text += " Naruszone wejścia: " + ", ".join(violated) + "."
            logger.warning("ALARM Satel: %s", text)
            if self._satel_alarm_notify and self.notifier.enabled:
                await self.notifier.send("🚨 ALARM - naruszenie", text, priority="urgent")
        if cleared:
            self.history.write_event("alarm", source="satel", detail={"cleared_partitions": sorted(cleared)})
            if self._satel_alarm_notify and self.notifier.enabled:
                await self.notifier.send("✅ Alarm ustał", f"Strefa: {label(cleared)}.", priority="default")

    async def start(self) -> None:
        self.history.write_event("system", detail={"message": "Bridge uruchomiony"})
        asyncio.create_task(self._stale_check_loop())
        asyncio.create_task(self._heartbeat_loop())
        self.motion.restore(self)
        self.flow_engine.start()

        self._seed_satel_status_labels()
        self._seed_tuya_status_labels()
        self._seed_homewhiz_status_labels()
        self._seed_lg_thinq_status_labels()
        self._seed_iqua_status_labels()
        self._seed_smartthings_status_labels()
        self._seed_automation_status_labels()
        energy_meters.sync_energy_sensors(self.history, self.config.raw.get("energy"))

        async def _on_zone_change(status: dict) -> None:
            zone_name_by_number = {v: k for k, v in self.satel.monitored_zones.items()}
            for zone_number, violated in status.items():
                self.history.set_status(
                    f"satel_input:{zone_number}", "satel_input",
                    "naruszone" if violated else "OK",
                    label=zone_name_by_number.get(zone_number, f"wejście {zone_number}"),
                )
                if self.ha_mqtt:
                    self.ha_mqtt.publish_state(
                        f"{self._ha_topic_prefix}/satel/input/{zone_number}/state",
                        "ON" if violated else "OFF",
                    )
                if self.state_mqtt:
                    self.state_mqtt.publish_state(
                        f"{self._satel_mqtt_topic}/input/{zone_number}/state",
                        "ON" if violated else "OFF",
                    )
                await self.handle_motion(
                    "satel_zone", zone_number,
                    trigger="violated" if violated else "restored",
                )

        self.satel.register_zone_callback(_on_zone_change)
        self.satel.register_output_callback(self._on_satel_output_change)
        self.satel.register_alarm_status_callback(self._on_alarm_status_change)

        if self.config.satel.get("enabled", True):
            asyncio.create_task(self.satel.run_forever())
        else:
            logger.info("Satel wyłączony w ustawieniach (🧩 Wtyczki) - pomijam nawiązanie połączenia")
            self.history.set_status("health:satel", "system_health", "wyłączono (wtyczka)", label="satel")
        if self.config.tuya.get("enabled", True):
            asyncio.create_task(self._tuya_status_poll_loop())
        else:
            logger.info("Tuya lokalnie wyłączone w ustawieniach (🧩 Wtyczki) - pomijam odpytywanie")
            self.history.set_status("health:tuya_local", "system_health", "wyłączono (wtyczka)", label="tuya_local")
        asyncio.create_task(self.presence_simulation.run_forever())
        asyncio.create_task(self._command_poll_loop())
        asyncio.create_task(self._maintenance_loop())
        if self._location_cfg:
            asyncio.create_task(self._weather_poll_loop())

        if self.config.ebus.get("enabled", True):
            self.ebus_listener = EbusMqttListener(
                self.config.ebus, self.handle_boiler_value, history=self.history,
                notify_cfg=self._notify_cfg, grace_seconds=self._grace_seconds,
            )
            self.ebus_listener.start()
        else:
            logger.info("eBUS wyłączony w ustawieniach (🧩 Wtyczki) - pomijam połączenie MQTT")
            self.history.set_status("health:ebus_mqtt", "system_health", "wyłączono (wtyczka)", label="ebus_mqtt")

        wm_cfg = self.config.raw.get("wmbus", {}) or {}
        if wm_cfg.get("enabled"):
            # Uruchamiamy nasłuch MQTT nawet bez skonfigurowanych liczników
            # (lista pusta) - dzięki temu "odkrywanie liczników z MQTT" w
            # panelu (/plugins/wmbus) działa od razu, zanim dodasz pierwszy
            # licznik, a nie dopiero po nim.
            self.wmbus_listener = wmbus.WmbusMqttListener(
                {
                    "mqtt_host": wm_cfg.get("mqtt_host") or self.config.ebus.get("mqtt_host") or "127.0.0.1",
                    "mqtt_port": wm_cfg.get("mqtt_port") or self.config.ebus.get("mqtt_port", 1883),
                    "topic_prefix": wm_cfg.get("topic_prefix", "wmbusmeters"),
                },
                list(self._wmbus_meters.values()), self.handle_wmbus_reading,
                history=self.history, notify_cfg=self._notify_cfg,
                grace_seconds=self._grace_seconds, loop=self._loop,
            )
            self.wmbus_listener.start()

        if "cloud" in self.config.tuya:
            camera_listener = TuyaCameraMotionListener(
                self.config.tuya["cloud"],
                lambda cam_id: self.handle_camera_motion("tuya_cloud", cam_id),
                history=self.history,
                notify_cfg=self._notify_cfg,
                grace_seconds=self._grace_seconds,
            )
            asyncio.create_task(camera_listener.run_forever())

        if self.config.unifi_protect and self.config.unifi_protect.get("enabled", True):
            unifi_listener = UnifiProtectMotionListener(
                self.config.unifi_protect,
                lambda cam_id: self.handle_camera_motion("unifi_protect", cam_id),
                history=self.history,
                notify_cfg=self._notify_cfg,
                grace_seconds=self._grace_seconds,
            )
            asyncio.create_task(unifi_listener.run_forever())

        if self.config.homewhiz and self.config.homewhiz.get("enabled", True):
            homewhiz_client = HomeWhizClient(
                self.config.homewhiz, self._on_homewhiz_state,
                history=self.history, notify_cfg=self._notify_cfg, grace_seconds=self._grace_seconds,
            )
            asyncio.create_task(homewhiz_client.run_forever())

        if self.config.lg_thinq and self.config.lg_thinq.get("enabled", True):
            lg_thinq_client = LgThinqClient(
                self.config.lg_thinq, self._on_lg_thinq_state,
                history=self.history, notify_cfg=self._notify_cfg, grace_seconds=self._grace_seconds,
            )
            asyncio.create_task(lg_thinq_client.run_forever())

        if self.config.iqua and self.config.iqua.get("enabled", True):
            iqua_client = IquaClient(
                self.config.iqua, self._on_iqua_state,
                history=self.history, notify_cfg=self._notify_cfg, grace_seconds=self._grace_seconds,
            )
            asyncio.create_task(iqua_client.run_forever())

        if self.config.smartthings and self.config.smartthings.get("enabled", True):
            smartthings_client = SmartThingsClient(
                self.config.smartthings, self._on_smartthings_state,
                history=self.history, notify_cfg=self._notify_cfg, grace_seconds=self._grace_seconds,
            )
            asyncio.create_task(smartthings_client.run_forever())

        if self.config.esphome and self.config.esphome.get("enabled", True):
            self.esphome_manager = EsphomeManager(
                self.config.esphome, self._on_esphome_state, self._on_esphome_entities,
                history=self.history, notify_cfg=self._notify_cfg, grace_seconds=self._grace_seconds,
            )
            asyncio.create_task(self.esphome_manager.run_forever())
        self._prune_esphome_health()

        await sync_sia(self, self.config)

        if self.ha_mqtt:
            def _make_tuya_handler(name):
                async def _handler(payload: str) -> None:
                    if payload.upper() == "ON":
                        await self.tuya.turn_on(name, reason="Home Assistant (MQTT)")
                    else:
                        await self.tuya.turn_off(name, reason="Home Assistant (MQTT)")
                    self.ha_mqtt.publish_state(f"{self._ha_topic_prefix}/tuya/{name}/state", payload.upper())
                return _handler

            for device_name in self.config.tuya["devices"]:
                topic = f"{self._ha_topic_prefix}/tuya/{device_name}/set"
                self.ha_mqtt.register_command_handler(topic, _make_tuya_handler(device_name))

            def _make_output_handler(number):
                async def _handler(payload: str) -> None:
                    await self.satel.set_output(number, payload.upper() == "ON")
                return _handler

            for output_name, output_number in self.satel.monitored_outputs.items():
                output_topic = f"{self._ha_topic_prefix}/satel/output/{output_number}/set"
                self.ha_mqtt.register_command_handler(output_topic, _make_output_handler(output_number))

            self.ha_mqtt.start()

        if self.state_mqtt:
            self.state_mqtt.start()

        if self.homekit:
            await self.homekit.async_start()

        logger.info("Silnik reguł uruchomiony i gotowy")
