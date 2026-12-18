# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

import asyncio
import contextlib
import time

import pytest

from bridge.config import BridgeConfig
from bridge.rules_engine import RulesEngine

CONFIG_TEMPLATE = """
satel:
  host: "127.0.0.1"
  port: 7094
  integration_key: "x"
  virtual_inputs:
    inputs:
      test_input: 1
  partitions:
    Dom: 1
    Garaz: 2
tuya:
  devices:
    gniazdko_salon: {{id: "d1", ip: "192.0.2.10", local_key: "k", type: "socket"}}
reguły_ruchu:
  - source: satel_zone
    zone_number: 12
    name: "regula_zone_12"
    target_device: gniazdko_salon
    duration_seconds: 60

  - source: satel_zone
    zone_number: 13
    target_device: gniazdko_salon
    duration_seconds: 60
    time_window: {{start: "08:00", end: "09:00"}}

  - source: satel_zone
    zone_number: 14
    target_device: gniazdko_salon
    duration_seconds: 60
    escalation: {{threshold_count: 3, window_seconds: 5, escalated_scene: "wykryto_intruza"}}

  - source: satel_zone
    zone_number: 15
    trigger_on: restored
    target_device: gniazdko_salon
    action: turn_off

  - source: satel_zone
    zone_number: 16
    target_device: gniazdko_salon
    dimmer_level_percent: 40

  - source: satel_zone
    zone_number: 17
    name: "regula_wylaczona"
    enabled: false
    target_device: gniazdko_salon
    duration_seconds: 30

  - source: satel_zone
    zone_number: 18
    name: "regula_lancuch_do_wylaczonej"
    target_device: gniazdko_salon
    duration_seconds: 30
    then_trigger_rule: "regula_wylaczona"

  - source: satel_zone
    zone_number: 19
    target_system: satel_output
    target_device: "Brama"
    duration_seconds: 0.01

  - source: satel_zone
    zone_number: 20
    target_system: satel_output
    target_device: "Brama"
    action: turn_off

  - source: satel_zone
    zone_number: 21
    target_system: satel_output
    target_device: "Brama"

reguły_swiatlo_do_satela:
  - source_device: gniazdko_salon
    virtual_input: test_input

reguły_kamera_alarm:
  - source: unifi_protect
    camera_id: "cam1"
    action: virtual_input
    virtual_input: test_input
    cooldown_seconds: 5

  - source: unifi_protect
    camera_id: "cam2"
    scene: "wykryto_intruza"

scenes:
  - name: "wykryto_intruza"
    actions:
      - {{type: tuya_on, device: gniazdko_salon}}

  - name: "scena_wylaczona"
    enabled: false
    actions:
      - {{type: tuya_on, device: gniazdko_salon}}

ebus:
  mqtt_host: "127.0.0.1"
  sensors_file: "sensors.yaml"

dashboard:
  db_path: "{db_path}"
"""

SENSORS_YAML = """
sensors:
  - name: kociol_temp
    label: "Temperatura"
    mqtt_topic: "ebusd/x/y"
    targets:
      history: true
      mqtt_publish: false
      tuya_virtual_device: false
      tuya_dp: ""
"""


@pytest.fixture
async def engine(tmp_path, fake_tuya, fake_satel):
    (tmp_path / "sensors.yaml").write_text(SENSORS_YAML, encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        CONFIG_TEMPLATE.format(db_path=str(tmp_path / "history.db")), encoding="utf-8",
    )
    config = BridgeConfig.load(tmp_path / "config.yaml")
    rules_engine = RulesEngine(config)
    rules_engine.tuya = fake_tuya
    rules_engine.satel = fake_satel
    rules_engine.scenes.tuya = fake_tuya
    rules_engine.scenes.satel = fake_satel
    return rules_engine


def _repatch_fakes(engine, fake_tuya=None, fake_satel=None, fake_virtual_inputs=None):
    if fake_tuya is not None:
        engine.tuya = fake_tuya
        engine.scenes.tuya = fake_tuya
    if fake_satel is not None:
        engine.satel = fake_satel
        engine.scenes.satel = fake_satel
    if fake_virtual_inputs is not None:
        engine.satel_virtual_inputs = fake_virtual_inputs
        engine.scenes.satel_virtual_inputs = fake_virtual_inputs


class TestMotionRules:
    async def test_basic_motion_turns_on_device(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 12)
        await asyncio.sleep(0)
        assert any(c[0] == "on_for" and c[1] == "gniazdko_salon" for c in fake_tuya.calls)

    async def test_unmatched_zone_does_nothing(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 999)
        assert fake_tuya.calls == []

    async def test_default_violated_rule_ignores_restored_trigger(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 12, trigger="restored")
        assert fake_tuya.calls == []

    async def test_turn_off_action_fires_on_restored_trigger(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 15, trigger="restored")
        assert ("off", "gniazdko_salon") in fake_tuya.calls

    async def test_turn_off_action_updates_cached_tuya_status_immediately(self, engine, fake_tuya):
        engine.history.set_status("tuya:gniazdko_salon", "tuya", "włączone", label="gniazdko_salon")
        await engine.handle_motion("satel_zone", 15, trigger="restored")
        assert engine.history.get_status_value("tuya:gniazdko_salon") == "wyłączone"

    async def test_until_restored_rule_updates_cached_tuya_status_immediately(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 16, trigger="violated")
        assert engine.history.get_status_value("tuya:gniazdko_salon") == "włączone"

    async def test_named_rule_passes_reason_to_tuya(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 12)
        await asyncio.sleep(0)
        assert "reguła ruchu 'regula_zone_12'" in fake_tuya.reasons

    async def test_turn_off_rule_does_not_fire_on_violated_trigger(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 15, trigger="violated")
        assert fake_tuya.calls == []

    async def test_turn_off_action_replaces_pending_on_timer(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 12)
        await asyncio.sleep(0)
        assert "gniazdko_salon" in engine._active_timers

        await engine.handle_motion("satel_zone", 15, trigger="restored")
        assert ("off", "gniazdko_salon") in fake_tuya.calls

    async def test_blank_duration_turns_on_immediately_on_violated(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 16, trigger="violated")
        assert ("on", "gniazdko_salon", 40) in fake_tuya.calls
        assert not any(c[0] == "on_for" for c in fake_tuya.calls)

    async def test_blank_duration_turns_off_on_restored(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 16, trigger="restored")
        assert ("off", "gniazdko_salon") in fake_tuya.calls

    async def test_duration_zero_is_equivalent_to_blank(self, engine, fake_tuya):
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [{
                "source": "satel_zone", "zone_number": 16,
                "target_device": "gniazdko_salon", "duration_seconds": 0,
            }],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)

        await engine.handle_motion("satel_zone", 16, trigger="violated")
        assert ("on", "gniazdko_salon", None) in fake_tuya.calls
        assert not any(c[0] == "on_for" for c in fake_tuya.calls)

        await engine.handle_motion("satel_zone", 16, trigger="restored")
        assert ("off", "gniazdko_salon") in fake_tuya.calls

    async def test_blank_duration_rule_reacts_to_both_triggers_regardless_of_trigger_on(
        self, engine, fake_tuya,
    ):
        await engine.handle_motion("satel_zone", 16, trigger="violated")
        await engine.handle_motion("satel_zone", 16, trigger="restored")
        assert ("on", "gniazdko_salon", 40) in fake_tuya.calls
        assert ("off", "gniazdko_salon") in fake_tuya.calls

    async def test_disabled_rule_does_not_fire(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 17)
        assert fake_tuya.calls == []

    async def test_chain_trigger_skips_disabled_target_rule(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 18)
        await asyncio.sleep(0)
        assert fake_tuya.calls == [("on_for", "gniazdko_salon", 30, None)]

    async def test_time_window_outside_blocks_rule(self, engine, fake_tuya, monkeypatch):
        import datetime as dt
        import bridge.rules_engine as re_module

        class FixedDatetime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return dt.datetime(2026, 1, 15, 20, 0)

        monkeypatch.setattr(re_module, "datetime", FixedDatetime)
        await engine.handle_motion("satel_zone", 13)
        assert fake_tuya.calls == []

    async def test_time_window_inside_allows_rule(self, engine, fake_tuya, monkeypatch):
        import datetime as dt
        import bridge.rules_engine as re_module

        class FixedDatetime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return dt.datetime(2026, 1, 15, 8, 30)

        monkeypatch.setattr(re_module, "datetime", FixedDatetime)
        await engine.handle_motion("satel_zone", 13)
        await asyncio.sleep(0)
        assert any(c[1] == "gniazdko_salon" for c in fake_tuya.calls)

    async def test_escalation_triggers_scene_after_threshold(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 14)
        await engine.handle_motion("satel_zone", 14)
        fake_tuya.calls.clear()
        await engine.handle_motion("satel_zone", 14)
        assert ("on", "gniazdko_salon", None) in fake_tuya.calls

    async def test_escalation_logs_event(self, engine):
        await engine.handle_motion("satel_zone", 14)
        await engine.handle_motion("satel_zone", 14)
        await engine.handle_motion("satel_zone", 14)
        events = engine.history.get_events("escalation", 0, time.time() + 1)
        assert len(events) == 1


class TestVirtualInputMotionRuleAction:

    async def _reload_with_rule(self, engine, fake_tuya, fake_satel, rule):
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [rule],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya, fake_satel=fake_satel)
        fake_satel.virtual_inputs = {"motion_hall_camera": 17}

    async def test_no_duration_fires_on_violated(self, engine, fake_tuya, fake_satel):
        await self._reload_with_rule(engine, fake_tuya, fake_satel, {
            "source": "satel_zone", "zone_number": 12, "virtual_input": "motion_hall_camera",
        })
        await engine.handle_motion("satel_zone", 12, trigger="violated")
        assert fake_satel.calls == [("output", 17, True)]
        assert fake_tuya.calls == []

    async def test_no_duration_toggles_off_on_restored(self, engine, fake_tuya, fake_satel):
        await self._reload_with_rule(engine, fake_tuya, fake_satel, {
            "source": "satel_zone", "zone_number": 12, "virtual_input": "motion_hall_camera",
        })
        await engine.handle_motion("satel_zone", 12, trigger="violated")
        await engine.handle_motion("satel_zone", 12, trigger="restored")
        assert fake_satel.calls == [("output", 17, True), ("output", 17, False)]

    async def test_duration_zero_behaves_like_blank(self, engine, fake_tuya, fake_satel):
        await self._reload_with_rule(engine, fake_tuya, fake_satel, {
            "source": "satel_zone", "zone_number": 12, "virtual_input": "motion_hall_camera",
            "duration_seconds": 0,
        })
        await engine.handle_motion("satel_zone", 12, trigger="violated")
        await engine.handle_motion("satel_zone", 12, trigger="restored")
        assert fake_satel.calls == [("output", 17, True), ("output", 17, False)]

    async def test_explicit_duration_turns_on_then_off_after_timeout(self, engine, fake_tuya, fake_satel):
        await self._reload_with_rule(engine, fake_tuya, fake_satel, {
            "source": "satel_zone", "zone_number": 12, "virtual_input": "motion_hall_camera",
            "duration_seconds": 0.02,
        })
        await engine.handle_motion("satel_zone", 12, trigger="restored")
        await asyncio.sleep(0)
        assert fake_satel.calls == []

        await engine.handle_motion("satel_zone", 12, trigger="violated")
        await asyncio.sleep(0)
        assert fake_satel.calls == [("output", 17, True)]
        await asyncio.sleep(0.05)
        assert fake_satel.calls == [("output", 17, True), ("output", 17, False)]

    async def test_works_for_device_state_source(self, engine, fake_tuya, fake_satel):
        await self._reload_with_rule(engine, fake_tuya, fake_satel, {
            "source": "tuya_state", "source_device": "gniazdko_salon", "trigger_value": "włączone",
            "virtual_input": "motion_hall_camera",
        })
        await engine.handle_device_state("tuya_state", "gniazdko_salon", "włączone")
        assert ("output", 17, True) in fake_satel.calls

    async def test_unknown_virtual_input_name_is_skipped_without_crash(self, engine, fake_tuya, fake_satel):
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [{
                "source": "satel_zone", "zone_number": 12, "virtual_input": "nieznane_wejscie",
            }],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya, fake_satel=fake_satel)
        fake_satel.virtual_inputs = {}
        await engine.handle_motion("satel_zone", 12, trigger="violated")
        assert fake_satel.calls == []


class TestVirtualInputHttpMode:

    async def _reload_with_rule(self, engine, fake_tuya, fake_satel, fake_virtual_inputs, rule):
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [rule],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya, fake_satel=fake_satel, fake_virtual_inputs=fake_virtual_inputs)
        engine._vi_mode = "http"

    async def test_no_duration_restore_does_not_repulse(self, engine, fake_tuya, fake_satel, fake_virtual_inputs):
        await self._reload_with_rule(engine, fake_tuya, fake_satel, fake_virtual_inputs, {
            "source": "satel_zone", "zone_number": 12, "virtual_input": "motion_hall_camera",
        })
        await engine.handle_motion("satel_zone", 12, trigger="violated")
        await engine.handle_motion("satel_zone", 12, trigger="restored")
        assert fake_virtual_inputs.calls == [("trigger", "motion_hall_camera")]
        assert fake_satel.calls == []

    async def test_explicit_duration_fires_once_off_is_noop(
        self, engine, fake_tuya, fake_satel, fake_virtual_inputs,
    ):
        await self._reload_with_rule(engine, fake_tuya, fake_satel, fake_virtual_inputs, {
            "source": "satel_zone", "zone_number": 12, "virtual_input": "motion_hall_camera",
            "duration_seconds": 0.02,
        })
        await engine.handle_motion("satel_zone", 12, trigger="violated")
        await asyncio.sleep(0)
        assert fake_virtual_inputs.calls == [("trigger", "motion_hall_camera")]
        await asyncio.sleep(0.05)
        assert fake_virtual_inputs.calls == [("trigger", "motion_hall_camera")]


class TestSatelOutputTarget:

    async def test_fixed_duration_turns_output_on_then_off(self, engine, fake_satel, fake_tuya):
        fake_satel.monitored_outputs = {"Brama": 5}
        await engine.handle_motion("satel_zone", 19)
        await asyncio.sleep(0.05)
        assert fake_satel.calls == [("output", 5, True), ("output", 5, False)]
        assert fake_tuya.calls == []

    async def test_turn_off_action_sets_output_false(self, engine, fake_satel):
        fake_satel.monitored_outputs = {"Brama": 5}
        await engine.handle_motion("satel_zone", 20)
        assert ("output", 5, False) in fake_satel.calls

    async def test_until_restored_toggles_output_with_zone(self, engine, fake_satel):
        fake_satel.monitored_outputs = {"Brama": 5}
        await engine.handle_motion("satel_zone", 21, trigger="violated")
        assert ("output", 5, True) in fake_satel.calls
        await engine.handle_motion("satel_zone", 21, trigger="restored")
        assert ("output", 5, False) in fake_satel.calls

    async def test_unknown_output_name_is_skipped_without_crash(self, engine, fake_satel):
        fake_satel.monitored_outputs = {}
        await engine.handle_motion("satel_zone", 20)
        assert fake_satel.calls == []


class TestSetTargetStateToggle:
    """on=None ('zmiana stanu') odwraca AKTUALNY stan celu zamiast go wymuszać."""

    async def test_satel_output_toggle_reads_current_state_and_inverts(self, engine, fake_satel):
        fake_satel.monitored_outputs = {"Brama": 5}
        await engine._set_target_state("satel_output", "Brama", None)
        assert fake_satel.calls == [("output", 5, True)]
        await engine._set_target_state("satel_output", "Brama", None)
        assert fake_satel.calls == [("output", 5, True), ("output", 5, False)]

    async def test_tuya_toggle_delegates_to_controller(self, engine, fake_tuya):
        await engine._set_target_state("tuya", "gniazdko", None)
        assert fake_tuya.calls == [("toggle", "gniazdko")]

    async def test_satel_virtual_input_library_mode_toggle(self, engine, fake_satel):
        fake_satel.virtual_inputs = {"kamera": 9}
        engine._vi_mode = "library"
        await engine._set_target_state("satel_virtual_input", "kamera", None)
        assert fake_satel.calls == [("output", 9, True)]

    async def test_satel_virtual_input_http_mode_toggle_sends_pulse(
        self, engine, fake_virtual_inputs,
    ):
        engine._vi_mode = "http"
        engine.satel_virtual_inputs = fake_virtual_inputs
        await engine._set_target_state("satel_virtual_input", "kamera", None)
        assert fake_virtual_inputs.calls == [("trigger", "kamera")]


class TestAutomationRunningStatus:

    async def test_seeded_as_idle_for_named_scene_and_duration_rule(self, engine):
        await engine.start()
        assert engine.history.get_status_value("automation:regula_zone_12") == "bezczynna"
        assert engine.history.get_status_value("automation:wykryto_intruza") == "bezczynna"

    async def test_seed_does_not_overwrite_already_running_status(self, engine):
        engine.history.set_status("automation:regula_zone_12", "automation", "uruchomiona", label="regula_zone_12")
        engine._seed_automation_status_labels()
        assert engine.history.get_status_value("automation:regula_zone_12") == "uruchomiona"

    async def test_unnamed_rule_is_not_seeded(self, engine):
        await engine.start()
        assert engine.history.get_status_value("automation:13") is None

    async def test_named_duration_rule_ends_idle_after_firing(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 12)
        await asyncio.sleep(0)
        assert engine.history.get_status_value("automation:regula_zone_12") == "bezczynna"

    async def test_scene_fired_via_rule_ends_idle_after_firing(self, engine, fake_tuya):
        await engine.handle_motion("satel_zone", 14)
        await engine.handle_motion("satel_zone", 14)
        await engine.handle_motion("satel_zone", 14)
        assert engine.history.get_status_value("automation:wykryto_intruza") == "bezczynna"


class TestMotionRuleCondition:

    async def _reload_with_rule(self, engine, rule: dict, fake_tuya=None, fake_satel=None, fake_virtual_inputs=None):
        engine.config.store.set("automations", {
            "scenes": [], "reguły_ruchu": [rule], "presence_simulation": {"enabled": False},
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya, fake_satel, fake_virtual_inputs)

    async def test_state_condition_blocks_when_not_met(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "satel_zone", "zone_number": 20,
            "target_device": "gniazdko_salon", "duration_seconds": 5,
            "condition": {"type": "state", "key": "satel_input:9", "equals": "naruszone"},
        }, fake_tuya=fake_tuya)
        await engine.handle_motion("satel_zone", 20)
        assert fake_tuya.calls == []

    async def test_state_condition_allows_when_met(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "satel_zone", "zone_number": 20,
            "target_device": "gniazdko_salon", "duration_seconds": 5,
            "condition": {"type": "state", "key": "satel_input:9", "equals": "naruszone"},
        }, fake_tuya=fake_tuya)
        engine.history.set_status("satel_input:9", "satel_input", "naruszone")
        await engine.handle_motion("satel_zone", 20)
        await asyncio.sleep(0)
        assert any(c[1] == "gniazdko_salon" for c in fake_tuya.calls)

    async def test_nested_and_not_condition(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "satel_zone", "zone_number": 20,
            "target_device": "gniazdko_salon", "duration_seconds": 5,
            "condition": {
                "type": "and",
                "conditions": [
                    {"type": "state", "key": "satel_input:9", "equals": "naruszone"},
                    {"type": "not", "conditions": [
                        {"type": "state", "key": "satel_output:5", "equals": "włączone"},
                    ]},
                ],
            },
        }, fake_tuya=fake_tuya)
        engine.history.set_status("satel_input:9", "satel_input", "naruszone")
        engine.history.set_status("satel_output:5", "satel_output", "wyłączone")
        await engine.handle_motion("satel_zone", 20)
        await asyncio.sleep(0)
        assert any(c[1] == "gniazdko_salon" for c in fake_tuya.calls)

    async def test_nested_and_not_condition_blocks_when_negated_part_true(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "satel_zone", "zone_number": 20,
            "target_device": "gniazdko_salon", "duration_seconds": 5,
            "condition": {
                "type": "and",
                "conditions": [
                    {"type": "state", "key": "satel_input:9", "equals": "naruszone"},
                    {"type": "not", "conditions": [
                        {"type": "state", "key": "satel_output:5", "equals": "włączone"},
                    ]},
                ],
            },
        }, fake_tuya=fake_tuya)
        await engine.handle_motion("satel_zone", 20)
        assert fake_tuya.calls == []

    async def test_malformed_condition_fails_safe_without_crashing(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "satel_zone", "zone_number": 20,
            "target_device": "gniazdko_salon", "duration_seconds": 5,
            "condition": {"type": "state"},
        }, fake_tuya=fake_tuya)
        await engine.handle_motion("satel_zone", 20)
        assert fake_tuya.calls == []


class TestDeviceStateTrigger:

    async def _reload_with_rule(self, engine, rule: dict, fake_tuya=None, fake_satel=None, fake_virtual_inputs=None):
        engine.config.store.set("automations", {
            "scenes": [], "reguły_ruchu": [rule], "presence_simulation": {"enabled": False},
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya, fake_satel, fake_virtual_inputs)

    async def test_tuya_state_matching_value_fires_action(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "tuya_state", "source_device": "czujnik_drzwi", "trigger_value": "włączone",
            "target_device": "gniazdko_salon", "duration_seconds": 5,
        }, fake_tuya=fake_tuya)
        await engine.handle_device_state("tuya_state", "czujnik_drzwi", "włączone")
        await asyncio.sleep(0)
        assert any(c[0] == "on_for" and c[1] == "gniazdko_salon" for c in fake_tuya.calls)

    async def test_tuya_state_non_matching_value_does_not_fire(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "tuya_state", "source_device": "czujnik_drzwi", "trigger_value": "włączone",
            "target_device": "gniazdko_salon", "duration_seconds": 5,
        }, fake_tuya=fake_tuya)
        await engine.handle_device_state("tuya_state", "czujnik_drzwi", "wyłączone")
        assert fake_tuya.calls == []

    async def test_wrong_source_device_does_not_fire(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "tuya_state", "source_device": "czujnik_drzwi", "trigger_value": "włączone",
            "target_device": "gniazdko_salon", "duration_seconds": 5,
        }, fake_tuya=fake_tuya)
        await engine.handle_device_state("tuya_state", "inne_urzadzenie", "włączone")
        assert fake_tuya.calls == []

    async def test_repeated_identical_value_does_not_refire(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "tuya_state", "source_device": "czujnik_drzwi", "trigger_value": "włączone",
            "target_device": "gniazdko_salon", "duration_seconds": 5,
        }, fake_tuya=fake_tuya)
        await engine.handle_device_state("tuya_state", "czujnik_drzwi", "włączone")
        await asyncio.sleep(0)
        fake_tuya.calls.clear()
        await engine.handle_device_state("tuya_state", "czujnik_drzwi", "włączone")
        await asyncio.sleep(0)
        assert fake_tuya.calls == []

    async def test_homewhiz_state_matching_value_fires_action(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "homewhiz_state", "source_device": "Zmywarka", "trigger_value": "finished",
            "target_device": "gniazdko_salon", "duration_seconds": 5,
        }, fake_tuya=fake_tuya)
        await engine.handle_device_state("homewhiz_state", "Zmywarka", "finished")
        await asyncio.sleep(0)
        assert any(c[0] == "on_for" and c[1] == "gniazdko_salon" for c in fake_tuya.calls)

    async def test_until_restored_turns_on_then_off_on_value_change(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "tuya_state", "source_device": "czujnik_drzwi", "trigger_value": "włączone",
            "target_device": "gniazdko_salon",
        }, fake_tuya=fake_tuya)
        await engine.handle_device_state("tuya_state", "czujnik_drzwi", "włączone")
        assert ("on", "gniazdko_salon", None) in fake_tuya.calls
        assert not any(c[0] == "on_for" for c in fake_tuya.calls)

        await engine.handle_device_state("tuya_state", "czujnik_drzwi", "wyłączone")
        assert ("off", "gniazdko_salon") in fake_tuya.calls

    async def test_duration_zero_is_equivalent_to_blank_for_until_restored(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "tuya_state", "source_device": "czujnik_drzwi", "trigger_value": "włączone",
            "target_device": "gniazdko_salon", "duration_seconds": 0,
        }, fake_tuya=fake_tuya)
        await engine.handle_device_state("tuya_state", "czujnik_drzwi", "włączone")
        assert ("on", "gniazdko_salon", None) in fake_tuya.calls
        assert not any(c[0] == "on_for" for c in fake_tuya.calls)

    async def test_disabled_rule_is_not_matched(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "tuya_state", "source_device": "czujnik_drzwi", "trigger_value": "włączone",
            "target_device": "gniazdko_salon", "duration_seconds": 5, "enabled": False,
        }, fake_tuya=fake_tuya)
        await engine.handle_device_state("tuya_state", "czujnik_drzwi", "włączone")
        assert fake_tuya.calls == []


class TestInstantTuyaStatePropagation:
    """`_set_target_state`/`SceneRunner` włączające/wyłączające Tuya muszą od
    razu wywołać `handle_device_state` - bez tego inny flow/reguła
    nasłuchujący na stan TEGO SAMEGO urządzenia (np. reguła B reagująca na
    akcję reguły A) widziałby zmianę dopiero przy najbliższym cyklu
    odpytywania Tuya (status_poll_interval_seconds, domyślnie 30s), co dla
    użytkownika wygląda jak "trigger w ogóle się nie odpala"."""

    async def test_motion_rule_action_immediately_fires_another_rules_trigger(self, engine, fake_tuya):
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [
                {"source": "tuya_state", "source_device": "czujnik_drzwi", "trigger_value": "włączone",
                 "target_device": "gniazdko_salon"},
                {"source": "tuya_state", "source_device": "gniazdko_salon", "trigger_value": "włączone",
                 "target_device": "inne_urzadzenie", "duration_seconds": 5},
            ],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)

        await engine.handle_device_state("tuya_state", "czujnik_drzwi", "włączone")
        await asyncio.sleep(0)

        assert ("on", "gniazdko_salon", None) in fake_tuya.calls
        assert any(c[0] == "on_for" and c[1] == "inne_urzadzenie" for c in fake_tuya.calls)
        assert engine.history.get_status_value("tuya:gniazdko_salon") == "włączone"

    async def test_scene_tuya_on_immediately_fires_rule_trigger(self, engine, fake_tuya):
        engine.config.store.set("automations", {
            "scenes": [{"name": "wlacz_pomocnicze", "actions": [{"type": "tuya_on", "device": "gniazdko_salon"}]}],
            "presence_simulation": {"enabled": False},
            "reguły_ruchu": [
                {"source": "tuya_state", "source_device": "gniazdko_salon", "trigger_value": "włączone",
                 "target_device": "inne_urzadzenie", "duration_seconds": 5},
            ],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)

        await engine.scenes.run("wlacz_pomocnicze")
        await asyncio.sleep(0)

        assert any(c[0] == "on_for" and c[1] == "inne_urzadzenie" for c in fake_tuya.calls)
        assert engine.history.get_status_value("tuya:gniazdko_salon") == "włączone"

    async def test_scene_tuya_off_updates_status_and_fires_trigger(self, engine, fake_tuya):
        engine.config.store.set("automations", {
            "scenes": [{"name": "wylacz", "actions": [{"type": "tuya_off", "device": "gniazdko_salon"}]}],
            "presence_simulation": {"enabled": False},
            "reguły_ruchu": [
                {"source": "tuya_state", "source_device": "gniazdko_salon", "trigger_value": "wyłączone",
                 "target_device": "inne_urzadzenie", "duration_seconds": 5},
            ],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)

        await engine.scenes.run("wylacz")
        await asyncio.sleep(0)

        assert engine.history.get_status_value("tuya:gniazdko_salon") == "wyłączone"
        assert any(c[0] == "on_for" and c[1] == "inne_urzadzenie" for c in fake_tuya.calls)

    async def test_motion_rule_on_for_duration_immediately_fires_another_rules_trigger(self, engine, fake_tuya):
        """Reguła A ma WŁASNY `duration_seconds` (Tuya "włącz na X sekund") -
        to osobna ścieżka (`_run_on_for_duration` -> `tuya.turn_on_for_duration`)
        niż zwykłe włączenie/wyłączenie przez `_set_target_state`, i miała ten
        sam brak propagacji co ta klasa testów naprawiała gdzie indziej -
        reguła B nasłuchująca na "gniazdko_salon = włączone" nie odpalała się
        od razu po włączeniu przez regułę A."""
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [
                {"source": "tuya_state", "source_device": "czujnik_drzwi", "trigger_value": "włączone",
                 "target_device": "gniazdko_salon", "duration_seconds": 600},
                {"source": "tuya_state", "source_device": "gniazdko_salon", "trigger_value": "włączone",
                 "target_device": "inne_urzadzenie", "duration_seconds": 5},
            ],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)

        await engine.handle_device_state("tuya_state", "czujnik_drzwi", "włączone")
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        assert any(c[0] == "on_for" and c[1] == "gniazdko_salon" for c in fake_tuya.calls)
        assert any(c[0] == "on_for" and c[1] == "inne_urzadzenie" for c in fake_tuya.calls)
        assert engine.history.get_status_value("tuya:gniazdko_salon") == "włączone"

    async def test_scene_tuya_on_for_duration_immediately_fires_rule_trigger(self, engine, fake_tuya):
        engine.config.store.set("automations", {
            "scenes": [{"name": "impuls", "actions": [
                {"type": "tuya_on_for_duration", "device": "gniazdko_salon", "duration_seconds": 600},
            ]}],
            "presence_simulation": {"enabled": False},
            "reguły_ruchu": [
                {"source": "tuya_state", "source_device": "gniazdko_salon", "trigger_value": "włączone",
                 "target_device": "inne_urzadzenie", "duration_seconds": 5},
            ],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)

        await engine.scenes.run("impuls")
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        assert any(c[0] == "on_for" and c[1] == "inne_urzadzenie" for c in fake_tuya.calls)
        assert engine.history.get_status_value("tuya:gniazdko_salon") == "włączone"


class TestMotionRuleMultiSourceAndAction:

    async def _reload_with_rule(self, engine, rule: dict, fake_tuya=None, fake_satel=None, fake_virtual_inputs=None):
        engine.config.store.set("automations", {
            "scenes": [], "reguły_ruchu": [rule], "presence_simulation": {"enabled": False},
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya, fake_satel, fake_virtual_inputs)

    async def test_or_either_zone_source_fires(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "sources": [
                {"source": "satel_zone", "zone_number": 30},
                {"source": "satel_zone", "zone_number": 31},
            ],
            "target_device": "gniazdko_salon", "duration_seconds": 60,
        }, fake_tuya=fake_tuya)

        await engine.handle_motion("satel_zone", 30)
        await asyncio.sleep(0)
        assert ("on_for", "gniazdko_salon", 60, None) in fake_tuya.calls

        fake_tuya.calls.clear()
        await engine.handle_motion("satel_zone", 31)
        await asyncio.sleep(0)
        assert ("on_for", "gniazdko_salon", 60, None) in fake_tuya.calls

    async def test_or_unrelated_zone_does_not_fire(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "sources": [
                {"source": "satel_zone", "zone_number": 30},
                {"source": "satel_zone", "zone_number": 31},
            ],
            "target_device": "gniazdko_salon", "duration_seconds": 60,
        }, fake_tuya=fake_tuya)
        await engine.handle_motion("satel_zone", 999)
        assert fake_tuya.calls == []

    async def test_or_mixed_zone_and_device_state_sources(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "sources": [
                {"source": "satel_zone", "zone_number": 30},
                {"source": "tuya_state", "source_device": "czujnik_drzwi", "trigger_value": "włączone"},
            ],
            "target_device": "gniazdko_salon", "duration_seconds": 10,
        }, fake_tuya=fake_tuya)

        await engine.handle_motion("satel_zone", 30)
        await asyncio.sleep(0)
        assert ("on_for", "gniazdko_salon", 10, None) in fake_tuya.calls

        fake_tuya.calls.clear()
        await engine.handle_device_state("tuya_state", "czujnik_drzwi", "włączone")
        await asyncio.sleep(0)
        assert ("on_for", "gniazdko_salon", 10, None) in fake_tuya.calls

    async def test_and_requires_all_sources_violated(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "sources": [
                {"source": "satel_zone", "zone_number": 30},
                {"source": "satel_zone", "zone_number": 31},
            ],
            "source_combinator": "and",
            "target_device": "gniazdko_salon",
        }, fake_tuya=fake_tuya)

        await engine.handle_motion("satel_zone", 30, trigger="violated")
        assert fake_tuya.calls == []

        await engine.handle_motion("satel_zone", 31, trigger="violated")
        assert ("on", "gniazdko_salon", None) in fake_tuya.calls

    async def test_and_does_not_refire_on_duplicate_update(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "sources": [
                {"source": "satel_zone", "zone_number": 30},
                {"source": "satel_zone", "zone_number": 31},
            ],
            "source_combinator": "and",
            "target_device": "gniazdko_salon",
        }, fake_tuya=fake_tuya)

        await engine.handle_motion("satel_zone", 30, trigger="violated")
        await engine.handle_motion("satel_zone", 31, trigger="violated")
        fake_tuya.calls.clear()

        await engine.handle_motion("satel_zone", 30, trigger="violated")
        assert fake_tuya.calls == []

    async def test_and_restores_when_any_source_clears(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "sources": [
                {"source": "satel_zone", "zone_number": 30},
                {"source": "satel_zone", "zone_number": 31},
            ],
            "source_combinator": "and",
            "target_device": "gniazdko_salon",
        }, fake_tuya=fake_tuya)

        await engine.handle_motion("satel_zone", 30, trigger="violated")
        await engine.handle_motion("satel_zone", 31, trigger="violated")
        fake_tuya.calls.clear()

        await engine.handle_motion("satel_zone", 30, trigger="restored")
        assert ("off", "gniazdko_salon") in fake_tuya.calls

    async def test_multiple_actions_all_receive_on_for(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "satel_zone", "zone_number": 30,
            "actions": [
                {"target_device": "gniazdko_salon"},
                {"target_device": "wiatrak"},
            ],
            "duration_seconds": 45,
        }, fake_tuya=fake_tuya)

        await engine.handle_motion("satel_zone", 30)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert ("on_for", "gniazdko_salon", 45, None) in fake_tuya.calls
        assert ("on_for", "wiatrak", 45, None) in fake_tuya.calls

    async def test_multiple_actions_turn_off_all(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "satel_zone", "zone_number": 30, "trigger_on": "restored", "action": "turn_off",
            "actions": [
                {"target_device": "gniazdko_salon"},
                {"target_device": "wiatrak"},
            ],
        }, fake_tuya=fake_tuya)

        await engine.handle_motion("satel_zone", 30, trigger="restored")
        assert ("off", "gniazdko_salon") in fake_tuya.calls
        assert ("off", "wiatrak") in fake_tuya.calls

    async def test_multiple_actions_until_restored_all(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "satel_zone", "zone_number": 30,
            "actions": [
                {"target_device": "gniazdko_salon", "dimmer_level_percent": 70},
                {"target_device": "wiatrak"},
            ],
        }, fake_tuya=fake_tuya)

        await engine.handle_motion("satel_zone", 30, trigger="violated")
        assert ("on", "gniazdko_salon", 70) in fake_tuya.calls
        assert ("on", "wiatrak", None) in fake_tuya.calls

        await engine.handle_motion("satel_zone", 30, trigger="restored")
        assert ("off", "gniazdko_salon") in fake_tuya.calls
        assert ("off", "wiatrak") in fake_tuya.calls

    async def test_retrigger_cancels_pending_group_timer(self, engine, fake_tuya):
        await self._reload_with_rule(engine, {
            "source": "satel_zone", "zone_number": 30,
            "actions": [
                {"target_device": "gniazdko_salon"},
                {"target_device": "wiatrak"},
            ],
            "duration_seconds": 60,
        }, fake_tuya=fake_tuya)

        await engine.handle_motion("satel_zone", 30)
        await asyncio.sleep(0)
        assert "gniazdko_salon" in engine._active_timers
        assert "wiatrak" in engine._active_timers
        first_task = engine._active_timers["gniazdko_salon"]

        await engine.handle_motion("satel_zone", 30)
        await asyncio.sleep(0)
        assert engine._active_timers["gniazdko_salon"] is not first_task
        assert engine._active_timers["wiatrak"] is not first_task


class TestMotionRuleChaining:

    async def _reload_with_rules(self, engine, rules: list[dict], fake_tuya=None, fake_satel=None, fake_virtual_inputs=None):
        engine.config.store.set("automations", {
            "scenes": [{"name": "wykryto_intruza", "actions": [{"type": "tuya_on", "device": "gniazdko_salon"}]}],
            "reguły_ruchu": rules, "presence_simulation": {"enabled": False},
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya, fake_satel, fake_virtual_inputs)

    async def test_chain_triggers_second_rule(self, engine, fake_tuya):
        await self._reload_with_rules(engine, [
            {
                "source": "satel_zone", "zone_number": 21, "name": "regula_a",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
                "then_trigger_rule": "regula_b",
            },
            {
                "source": "satel_zone", "zone_number": 22, "name": "regula_b",
                "scene": "wykryto_intruza",
            },
        ], fake_tuya=fake_tuya)
        await engine.handle_motion("satel_zone", 21)
        await asyncio.sleep(0)
        assert any(c == ("on_for", "gniazdko_salon", 5, None) for c in fake_tuya.calls)
        assert ("on", "gniazdko_salon", None) in fake_tuya.calls

    async def test_chain_logs_event_with_chain_source(self, engine, fake_tuya):
        await self._reload_with_rules(engine, [
            {
                "source": "satel_zone", "zone_number": 21, "name": "regula_a",
                "scene": "wykryto_intruza", "then_trigger_rule": "regula_b",
            },
            {
                "source": "satel_zone", "zone_number": 22, "name": "regula_b",
                "scene": "wykryto_intruza",
            },
        ], fake_tuya=fake_tuya)
        await engine.handle_motion("satel_zone", 21)
        assert fake_tuya.calls == [("on", "gniazdko_salon", None)] * 2
        events = engine.history.get_events("motion", 0, time.time() + 1)
        assert any(e["source"] == "chain:regula_a" for e in events)

    async def test_unknown_chain_target_logs_warning_but_first_rule_still_fires(self, engine, fake_tuya, caplog):
        await self._reload_with_rules(engine, [
            {
                "source": "satel_zone", "zone_number": 21, "name": "regula_a",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
                "then_trigger_rule": "nie_istnieje",
            },
        ], fake_tuya=fake_tuya)
        with caplog.at_level("WARNING", logger="bridge.rules"):
            await engine.handle_motion("satel_zone", 21)
        await asyncio.sleep(0)
        assert any(c[0] == "on_for" for c in fake_tuya.calls)
        assert any("nieznaną/usuniętą" in r.message for r in caplog.records)

    async def test_chain_respects_target_rule_time_window(self, engine, fake_tuya, monkeypatch):
        import datetime as dt
        import bridge.rules_engine as re_module

        class FixedDatetime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return dt.datetime(2026, 1, 15, 20, 0)

        monkeypatch.setattr(re_module, "datetime", FixedDatetime)
        await self._reload_with_rules(engine, [
            {
                "source": "satel_zone", "zone_number": 21, "name": "regula_a",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
                "then_trigger_rule": "regula_b",
            },
            {
                "source": "satel_zone", "zone_number": 22, "name": "regula_b",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
                "time_window": {"start": "08:00", "end": "09:00"},
            },
        ], fake_tuya=fake_tuya)
        await engine.handle_motion("satel_zone", 21)
        await asyncio.sleep(0)
        assert len([c for c in fake_tuya.calls if c[0] == "on_for"]) == 1

    async def test_cycle_is_bounded_by_depth_guard(self, engine, caplog):
        await self._reload_with_rules(engine, [
            {
                "source": "satel_zone", "zone_number": 21, "name": "regula_a",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
                "then_trigger_rule": "regula_b",
            },
            {
                "source": "satel_zone", "zone_number": 22, "name": "regula_b",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
                "then_trigger_rule": "regula_a",
            },
        ])
        with caplog.at_level("WARNING", logger="bridge.rules"):
            await engine.handle_motion("satel_zone", 21)
        assert any("zbyt duża głębokość" in r.message for r in caplog.records)


class TestSatelZoneOutputCallbackShape:

    async def test_zone_change_updates_correct_zone_not_bogus_key(self, engine, fake_satel):
        fake_satel.monitored_zones = {"Czujka salon": 12}
        await engine.start()
        await fake_satel._zone_cb({12: 1})

        statuses = {s["key"]: s["value"] for s in engine.history.get_status("satel_input")}
        assert statuses["satel_input:12"] == "naruszone"
        assert "satel_input:zones" not in statuses

    async def test_output_change_updates_correct_output_not_bogus_key(self, engine, fake_satel):
        fake_satel.monitored_outputs = {"Brama": 9}
        await engine.start()
        await fake_satel._output_cb({9: 1})

        statuses = {s["key"]: s["value"] for s in engine.history.get_status("satel_output")}
        assert statuses["satel_output:9"] == "włączone"
        assert "satel_output:outputs" not in statuses

    async def test_zone_violation_still_triggers_motion_rule(self, engine, fake_satel, fake_tuya):
        fake_satel.monitored_zones = {"Czujka": 12}
        await engine.start()
        await fake_satel._zone_cb({12: 1})
        await asyncio.sleep(0)
        assert any(c[0] == "on_for" and c[1] == "gniazdko_salon" for c in fake_tuya.calls)

    async def test_zone_restore_triggers_restored_rule(self, engine, fake_satel, fake_tuya):
        fake_satel.monitored_zones = {"Czujka": 15}
        await engine.start()
        await fake_satel._zone_cb({15: 0})
        await asyncio.sleep(0)
        assert ("off", "gniazdko_salon") in fake_tuya.calls

    async def test_zone_violation_does_not_fire_restored_only_rule(self, engine, fake_satel, fake_tuya):
        fake_satel.monitored_zones = {"Czujka": 15}
        await engine.start()
        await fake_satel._zone_cb({15: 1})
        await asyncio.sleep(0)
        assert fake_tuya.calls == []


class TestEncryptionEnabledGatesEncryptionKey:

    def _build_engine(self, tmp_path, extra_satel_yaml: str) -> RulesEngine:
        (tmp_path / "sensors.yaml").write_text("", encoding="utf-8")
        (tmp_path / "config.yaml").write_text(
            f"""
satel:
  host: "127.0.0.1"
  port: 7094
  integration_key: "x"
{extra_satel_yaml}
tuya:
  devices: {{}}
ebus:
  sensors: []
dashboard:
  db_path: "{tmp_path / 'history.db'}"
""",
            encoding="utf-8",
        )
        config = BridgeConfig.load(tmp_path / "config.yaml")
        return RulesEngine(config)

    async def test_key_not_passed_when_encryption_disabled(self, tmp_path):
        engine = self._build_engine(tmp_path, '  encryption_key: "AESKEY"\n  encryption_enabled: false\n')
        assert engine.satel.encryption_key is None

    async def test_key_not_passed_when_encryption_enabled_missing(self, tmp_path):
        engine = self._build_engine(tmp_path, '  encryption_key: "AESKEY"\n')
        assert engine.satel.encryption_key is None

    async def test_key_passed_when_encryption_enabled(self, tmp_path):
        engine = self._build_engine(tmp_path, '  encryption_key: "AESKEY"\n  encryption_enabled: true\n')
        assert engine.satel.encryption_key == "AESKEY"


class TestIntegrationKeyOptional:

    def _build_engine(self, tmp_path, satel_yaml: str) -> RulesEngine:
        (tmp_path / "sensors.yaml").write_text("", encoding="utf-8")
        (tmp_path / "config.yaml").write_text(
            f"""
satel:
  host: "127.0.0.1"
  port: 7094
{satel_yaml}
tuya:
  devices: {{}}
ebus:
  sensors: []
dashboard:
  db_path: "{tmp_path / 'history.db'}"
""",
            encoding="utf-8",
        )
        config = BridgeConfig.load(tmp_path / "config.yaml")
        return RulesEngine(config)

    async def test_construction_succeeds_with_empty_key(self, tmp_path):
        engine = self._build_engine(tmp_path, '  integration_key: ""\n')
        assert engine.satel.integration_key == ""

    async def test_construction_succeeds_with_key_field_absent(self, tmp_path):
        engine = self._build_engine(tmp_path, "")
        assert engine.satel.integration_key == ""


class TestLightToSatelRule:

    async def test_light_on_triggers_virtual_input(self, engine, fake_satel):
        fake_satel.virtual_inputs = {"test_input": 1}
        await engine.handle_light_state_change("gniazdko_salon", True)
        assert ("output", 1, True) in fake_satel.calls

    async def test_light_off_does_not_trigger(self, engine, fake_satel):
        fake_satel.virtual_inputs = {"test_input": 1}
        await engine.handle_light_state_change("gniazdko_salon", False)
        assert fake_satel.calls == []


class TestCameraRules:
    async def test_camera_motion_triggers_action(self, engine, fake_satel):
        fake_satel.virtual_inputs = {"test_input": 1}
        await engine.handle_camera_motion("unifi_protect", "cam1")
        assert ("output", 1, True) in fake_satel.calls

    async def test_camera_cooldown_suppresses_repeat(self, engine, fake_satel):
        fake_satel.virtual_inputs = {"test_input": 1}
        await engine.handle_camera_motion("unifi_protect", "cam1")
        fake_satel.calls.clear()
        await engine.handle_camera_motion("unifi_protect", "cam1")
        assert fake_satel.calls == []

    async def test_camera_scene_action(self, engine, fake_tuya):
        await engine.handle_camera_motion("unifi_protect", "cam2")
        assert ("on", "gniazdko_salon", None) in fake_tuya.calls

    async def test_unmatched_camera_does_nothing(self, engine, fake_satel, fake_tuya):
        fake_satel.virtual_inputs = {"test_input": 1}
        await engine.handle_camera_motion("unifi_protect", "nieznana_kamera")
        assert fake_satel.calls == []
        assert fake_tuya.calls == []


class TestBoilerValueRouting:
    def test_history_only_sensor_not_published(self, engine):
        sensor_cfg = {
            "name": "kociol_temp", "label": "Temperatura",
            "targets": {"history": True, "mqtt_publish": False, "tuya_virtual_device": False},
        }
        engine.handle_boiler_value(sensor_cfg, 72.5)
        history_data = engine.history.get_history("kociol_temp", 0, time.time() + 1)
        assert len(history_data) == 1
        assert history_data[0]["v"] == 72.5
        assert "mqtt" not in engine.boiler_publishers

    def test_text_value_updates_status_but_not_readings(self, engine):
        sensor_cfg = {
            "name": "kociol_status", "label": "Status",
            "targets": {"history": True, "mqtt_publish": False, "tuya_virtual_device": False},
        }
        engine.handle_boiler_value(sensor_cfg, "heating")
        assert engine.history.get_history("kociol_status", 0, time.time() + 1) == []
        statuses = engine.history.get_status("boiler")
        assert any(s["value"] == "heating" for s in statuses)


class TestExecuteCommandRestartProcess:

    async def test_marks_command_done_and_schedules_exit(self, engine, monkeypatch):
        import bridge.rules_engine as re_module

        exit_calls = []
        monkeypatch.setattr(re_module.os, "_exit", lambda code: exit_calls.append(code))

        cmd_id = engine.history.enqueue_command("restart_process", {})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        assert engine.history.get_command(cmd_id)["status"] == "done"
        await asyncio.sleep(0.6)
        assert exit_calls == [0]


class TestExecuteCommandRunScene:

    async def test_runs_enabled_scene_and_marks_done(self, engine, fake_tuya):
        cmd_id = engine.history.enqueue_command("run_scene", {"name": "wykryto_intruza"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        assert ("on", "gniazdko_salon", None) in fake_tuya.calls
        assert engine.history.get_command(cmd_id)["status"] == "done"

    async def test_disabled_scene_marks_done_but_does_not_run_actions(self, engine, fake_tuya):
        cmd_id = engine.history.enqueue_command("run_scene", {"name": "scena_wylaczona"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        assert fake_tuya.calls == []
        assert engine.history.get_command(cmd_id)["status"] == "done"

    async def test_unknown_scene_marks_command_error(self, engine):
        cmd_id = engine.history.enqueue_command("run_scene", {"name": "nie_istnieje"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        result = engine.history.get_command(cmd_id)
        assert result["status"] == "error"
        assert "nie_istnieje" in result["result"]["error"]


class TestExecuteCommandRunFlow:

    async def test_runs_flow_and_marks_done(self, engine, fake_tuya):
        engine.flow_engine.update_flows([{
            "id": "f1", "name": "f", "enabled": True,
            "nodes": [
                {"id": "trig", "type": "trigger", "config": {"source": "satel_zone", "zone_number": 1}, "wires": [["dev"]]},
                {"id": "dev", "type": "device", "config": {"target_device": "gniazdko_salon", "value": "on"}, "wires": []},
            ],
        }])
        cmd_id = engine.history.enqueue_command("run_flow", {"flow_id": "f1"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)
        await asyncio.sleep(0.01)

        assert ("on", "gniazdko_salon", None) in fake_tuya.calls
        assert engine.history.get_command(cmd_id)["status"] == "done"

    async def test_unknown_flow_marks_command_error(self, engine):
        cmd_id = engine.history.enqueue_command("run_flow", {"flow_id": "nope"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        result = engine.history.get_command(cmd_id)
        assert result["status"] == "error"
        assert "nope" in result["result"]["error"]


class TestExecuteCommandMqttPublish:

    async def test_publishes_and_marks_done(self, engine):
        assert engine.state_mqtt is not None
        cmd_id = engine.history.enqueue_command(
            "mqtt_publish", {"topic": "satel/manual_test", "payload": "1", "retain": True},
        )
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        assert engine.history.get_command(cmd_id)["status"] == "done"
        entries = {e["label"]: e["value"] for e in engine.history.get_status("mqtt_topic")}
        assert entries["satel/manual_test"] == "1"

    async def test_no_publisher_available_marks_command_error(self, engine):
        engine.state_mqtt = None
        engine.ha_mqtt = None
        engine.boiler_publishers.pop("mqtt", None)
        cmd_id = engine.history.enqueue_command("mqtt_publish", {"topic": "satel/x", "payload": "1"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        result = engine.history.get_command(cmd_id)
        assert result["status"] == "error"


class TestExecuteCommandTuya:

    async def test_tuya_on_calls_turn_on_and_marks_done(self, engine, fake_tuya):
        cmd_id = engine.history.enqueue_command("tuya_on", {"name": "gniazdko_salon"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        assert ("on", "gniazdko_salon", None) in fake_tuya.calls
        assert engine.history.get_command(cmd_id)["status"] == "done"

    async def test_tuya_off_calls_turn_off_and_marks_done(self, engine, fake_tuya):
        cmd_id = engine.history.enqueue_command("tuya_off", {"name": "gniazdko_salon"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        assert ("off", "gniazdko_salon") in fake_tuya.calls
        assert engine.history.get_command(cmd_id)["status"] == "done"

    async def test_tuya_on_failure_marks_command_error(self, engine, fake_tuya):
        fake_tuya.fail_devices.add("gniazdko_salon")
        cmd_id = engine.history.enqueue_command("tuya_on", {"name": "gniazdko_salon"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        result = engine.history.get_command(cmd_id)
        assert result["status"] == "error"
        assert "symulowana awaria" in result["result"]["error"]

    async def test_tuya_on_schedules_status_refresh(self, engine, fake_tuya, monkeypatch):
        scheduled = []
        monkeypatch.setattr(engine, "_schedule_tuya_status_refresh", lambda name: scheduled.append(name))
        cmd_id = engine.history.enqueue_command("tuya_on", {"name": "gniazdko_salon"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        assert scheduled == ["gniazdko_salon"]

    async def test_tuya_off_schedules_status_refresh(self, engine, fake_tuya, monkeypatch):
        scheduled = []
        monkeypatch.setattr(engine, "_schedule_tuya_status_refresh", lambda name: scheduled.append(name))
        cmd_id = engine.history.enqueue_command("tuya_off", {"name": "gniazdko_salon"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        assert scheduled == ["gniazdko_salon"]

    async def test_tuya_on_passes_panel_reason(self, engine, fake_tuya):
        cmd_id = engine.history.enqueue_command("tuya_on", {"name": "gniazdko_salon"})
        cmd = engine.history.get_command(cmd_id)
        await engine._execute_command(cmd)

        assert "panel (ręcznie)" in fake_tuya.reasons


class TestScheduleTuyaStatusRefresh:

    async def test_refreshes_status_in_history_after_delay(self, engine, fake_tuya):
        engine._schedule_tuya_status_refresh("gniazdko_salon", delay_seconds=0)
        await asyncio.sleep(0.05)

        statuses = engine.history.get_status("tuya")
        assert any(s["key"] == "tuya:gniazdko_salon" and s["value"] == "włączone" for s in statuses)

    async def test_get_status_error_is_logged_not_raised(self, engine, fake_tuya, monkeypatch, caplog):
        async def boom(device):
            raise ConnectionError("symulowana awaria odczytu")

        monkeypatch.setattr(fake_tuya, "get_status", boom)
        with caplog.at_level("ERROR"):
            engine._schedule_tuya_status_refresh("gniazdko_salon", delay_seconds=0)
            await asyncio.sleep(0.05)

        assert "odświeżyć statusu" in caplog.text


class TestBuildTuyaController:

    def test_returns_dispatcher_wrapping_local_and_cloud(self):
        from bridge.rules_engine import _build_tuya_controller
        from bridge.tuya_dispatch import TuyaController
        from bridge.tuya_cloud import TuyaCloudController
        from bridge.tuya_local import TuyaLocalController

        tuya_cfg = {
            "devices": {"gniazdko": {"id": "d1", "ip": "192.0.2.10", "local_key": "k"}},
            "cloud_devices": {"lampa": {"id": "c1", "switch_code": "switch_1"}},
            "cloud_accounts": {"domyślne": {"api_region": "eu", "access_id": "aid", "access_key": "akey"}},
        }
        controller = _build_tuya_controller(tuya_cfg)
        assert isinstance(controller, TuyaController)
        assert isinstance(controller.local, TuyaLocalController)
        assert isinstance(controller.cloud, TuyaCloudController)
        assert "gniazdko" in controller.local.devices_cfg
        assert "lampa" in controller.cloud.devices_cfg
        assert controller.cloud.accounts_cfg == {
            "domyślne": {"api_region": "eu", "access_id": "aid", "access_key": "akey"},
        }

    def test_works_with_missing_cloud_devices_and_credentials(self):
        from bridge.rules_engine import _build_tuya_controller

        controller = _build_tuya_controller({"devices": {}})
        assert controller.cloud.devices_cfg == {}
        assert controller.local.devices_cfg == {}


class TestReloadConfig:

    async def test_ebus_listener_none_does_not_crash_reload(self, engine):
        assert engine.ebus_listener is None
        await engine.reload_config()

    async def test_config_object_is_replaced(self, engine, tmp_path):
        old_config = engine.config
        await engine.reload_config()
        assert engine.config is not old_config

    async def test_picks_up_new_tuya_device_without_restart(self, engine, tmp_path):
        engine.config.store.set("tuya_devices", {
            "devices": {"nowe_urzadzenie": {"id": "dNEW", "ip": "1.2.3.9", "local_key": "k9", "type": "socket"}},
        })
        await engine.reload_config()
        assert "nowe_urzadzenie" in engine.tuya.devices_cfg

    async def test_picks_up_new_cloud_device_without_restart(self, engine, tmp_path):
        engine.config.store.set("tuya_devices", {
            "cloud_devices": {"lampa_taras": {"id": "cNEW", "category": "kg", "switch_code": "switch_1"}},
        })
        await engine.reload_config()
        assert "lampa_taras" in engine.tuya.cloud.devices_cfg
        assert "lampa_taras" in engine.tuya.devices_cfg

    async def test_picks_up_new_location_without_restart(self, engine):
        config = engine.config.store.get("config")
        config["location"] = {"latitude": 52.23, "longitude": 21.01}
        engine.config.store.set("config", config)
        await engine.reload_config()
        assert engine._location_cfg == {"latitude": 52.23, "longitude": 21.01}

    async def test_reload_updates_presence_simulation_location_cfg(self, engine):
        config = engine.config.store.get("config")
        config["location"] = {"latitude": 52.23, "longitude": 21.01}
        engine.config.store.set("config", config)
        await engine.reload_config()
        assert engine.presence_simulation.location_cfg == {"latitude": 52.23, "longitude": 21.01}

    async def test_local_device_takes_precedence_over_cloud_after_local_configured(self, engine, tmp_path):
        engine.config.store.set("tuya_devices", {
            "devices": {"gniazdko_hybryda": {"id": "dLOCAL", "ip": "1.2.3.8", "local_key": "klocal", "type": "socket"}},
            "cloud_devices": {"gniazdko_hybryda": {"id": "cCLOUD", "category": "kg", "switch_code": "switch_1"}},
        })
        await engine.reload_config()
        assert engine.tuya._resolve("gniazdko_hybryda") is engine.tuya.local

    async def test_picks_up_new_satel_zone_without_restart(self, engine, tmp_path):
        engine.config.store.set("satel_fields", {
            "monitored_zones": {"Nowe_wejscie": 99},
            "monitored_outputs": {},
            "partitions": {"Dom": 1},
            "virtual_inputs": {},
        })
        await engine.reload_config()
        assert engine.satel.monitored_zones == {"Nowe_wejscie": 99}

    async def test_satel_object_itself_is_not_replaced(self, engine, tmp_path):
        old_satel = engine.satel
        await engine.reload_config()
        assert engine.satel is old_satel

    async def test_reload_config_updates_satel_poll_interval_live(self, engine, tmp_path, fake_satel):
        raw = engine.config.store.get("config")
        raw["satel"]["status_poll_interval_seconds"] = 5
        engine.config.store.set("config", raw)

        await engine.reload_config()
        assert engine.satel.status_poll_interval_seconds == 5

    async def test_reload_config_updates_tuya_poll_interval_live(self, engine, tmp_path):
        raw = engine.config.store.get("config")
        raw["tuya"]["status_poll_interval_seconds"] = 7
        engine.config.store.set("config", raw)

        await engine.reload_config()
        assert engine.config.tuya.get("status_poll_interval_seconds") == 7

    async def test_picks_up_new_scene_without_restart(self, engine, tmp_path):
        engine.config.store.set("automations", {
            "scenes": [{"name": "nowa_scena", "actions": [{"type": "tuya_on", "device": "gniazdko_salon"}]}],
            "reguły_ruchu": [],
            "presence_simulation": {"enabled": False},
        })
        await engine.reload_config()
        assert engine.scenes.exists("nowa_scena")

    async def test_presence_simulation_object_identity_preserved(self, engine, tmp_path):
        old_presence = engine.presence_simulation
        engine.config.store.set("automations", {
            "scenes": [], "reguły_ruchu": [],
            "presence_simulation": {
                "enabled": True, "devices": ["gniazdko_salon"],
                "min_interval_minutes": 5, "max_interval_minutes": 10,
            },
        })
        await engine.reload_config()
        assert engine.presence_simulation is old_presence
        assert engine.presence_simulation.cfg["enabled"] is True
        assert engine.presence_simulation.cfg["devices"] == ["gniazdko_salon"]

    async def test_picks_up_new_alarm_rule_without_restart(self, engine, tmp_path):
        raw = engine.config.store.get("config")
        raw["alarm_rules"] = [{"name": "test", "sensor": "kociol_temp", "condition": "above", "threshold": 90}]
        engine.config.store.set("config", raw)
        await engine.reload_config()
        assert len(engine.alarms.rules) == 1

    async def test_ebus_listener_update_sensors_called_when_present(self, engine, tmp_path):
        calls = []

        class FakeEbusListener:
            def update_sensors(self, cfg):
                calls.append(cfg)

        engine.ebus_listener = FakeEbusListener()
        await engine.reload_config()
        assert len(calls) == 1
        assert "sensors" in calls[0]


class TestStaleStatusPruning:

    async def test_removed_satel_zone_prunes_stale_status(self, engine):
        engine.config.store.set("satel_fields", {
            "monitored_zones": {"Wejscie_A": 50}, "monitored_outputs": {},
            "partitions": {}, "virtual_inputs": {},
        })
        await engine.reload_config()
        assert engine.history.get_status_value("satel_input:50") is not None

        engine.config.store.set("satel_fields", {
            "monitored_zones": {}, "monitored_outputs": {},
            "partitions": {}, "virtual_inputs": {},
        })
        await engine.reload_config()
        assert engine.history.get_status_value("satel_input:50") is None

    async def test_renamed_satel_zone_removes_old_number_but_keeps_new(self, engine):
        engine.config.store.set("satel_fields", {
            "monitored_zones": {"Wejscie_A": 50}, "monitored_outputs": {},
            "partitions": {}, "virtual_inputs": {},
        })
        await engine.reload_config()
        engine.config.store.set("satel_fields", {
            "monitored_zones": {"Wejscie_A": 51}, "monitored_outputs": {},
            "partitions": {}, "virtual_inputs": {},
        })
        await engine.reload_config()
        assert engine.history.get_status_value("satel_input:50") is None
        assert engine.history.get_status_value("satel_input:51") is not None

    async def test_removed_satel_output_prunes_stale_status(self, engine):
        engine.config.store.set("satel_fields", {
            "monitored_zones": {}, "monitored_outputs": {"Brama_garaz": 7},
            "partitions": {}, "virtual_inputs": {},
        })
        await engine.reload_config()
        assert engine.history.get_status_value("satel_output:7") is not None

        engine.config.store.set("satel_fields", {
            "monitored_zones": {}, "monitored_outputs": {},
            "partitions": {}, "virtual_inputs": {},
        })
        await engine.reload_config()
        assert engine.history.get_status_value("satel_output:7") is None

    async def test_removed_tuya_device_prunes_stale_status(self, engine):
        await engine.reload_config()
        assert engine.history.get_status_value("tuya:gniazdko_salon") is not None

        engine.config.store.set("tuya_devices", {"devices": {}})
        await engine.reload_config()
        assert engine.history.get_status_value("tuya:gniazdko_salon") is None

    async def test_tuya_brightness_key_survives_reload_of_same_device(self, engine):
        engine.history.set_status("tuya:gniazdko_salon:brightness", "tuya", "50")
        await engine.reload_config()
        assert engine.history.get_status_value("tuya:gniazdko_salon:brightness") == "50"

    async def test_removed_scene_prunes_stale_automation_status(self, engine):
        await engine.start()
        assert engine.history.get_status_value("automation:wykryto_intruza") is not None

        engine.config.store.set("automations", {
            "scenes": [], "reguły_ruchu": [], "presence_simulation": {"enabled": False},
        })
        await engine.reload_config()
        assert engine.history.get_status_value("automation:wykryto_intruza") is None


class TestPluginDisabledHealthStatus:

    async def test_disabled_satel_writes_neutral_status_without_connecting(self, engine):
        engine.config.satel["enabled"] = False
        await engine.start()
        assert engine.history.get_status_value("health:satel") == "wyłączono (wtyczka)"

    async def test_disabled_tuya_writes_neutral_status(self, engine):
        engine.config.tuya["enabled"] = False
        await engine.start()
        assert engine.history.get_status_value("health:tuya_local") == "wyłączono (wtyczka)"

    async def test_disabled_ebus_writes_neutral_status(self, engine):
        engine.config.ebus["enabled"] = False
        await engine.start()
        assert engine.history.get_status_value("health:ebus_mqtt") == "wyłączono (wtyczka)"

    async def test_enabled_plugins_do_not_get_neutral_status(self, engine):
        await engine.start()
        assert engine.history.get_status_value("health:satel") != "wyłączono (wtyczka)"
        assert engine.history.get_status_value("health:tuya_local") != "wyłączono (wtyczka)"
        assert engine.history.get_status_value("health:ebus_mqtt") != "wyłączono (wtyczka)"

    async def test_disabled_satel_overwrites_frozen_zone_status(self, engine, fake_satel):
        fake_satel.monitored_zones = {"Zmywarka": 1}
        engine.history.set_status("satel_input:1", "satel_input", "OK", label="Zmywarka")
        engine.config.satel["enabled"] = False
        await engine.start()
        assert engine.history.get_status_value("satel_input:1") == "brak danych (wtyczka wyłączona)"

    async def test_disabled_satel_overwrites_frozen_output_status(self, engine, fake_satel):
        fake_satel.monitored_outputs = {"Brama": 7}
        engine.history.set_status("satel_output:7", "satel_output", "włączone", label="Brama")
        engine.config.satel["enabled"] = False
        await engine.start()
        assert engine.history.get_status_value("satel_output:7") == "brak danych (wtyczka wyłączona)"

    async def test_disabled_satel_overwrites_frozen_partition_status(self, engine):
        engine.history.set_status("satel_partition:1", "satel_partition", "rozbrojona", label="Dom")
        engine.config.satel["enabled"] = False
        await engine.start()
        assert engine.history.get_status_value("satel_partition:1") == "brak danych (wtyczka wyłączona)"

    async def test_enabled_satel_seeds_ok_not_placeholder(self, engine, fake_satel):
        fake_satel.monitored_zones = {"Zmywarka": 1}
        await engine.start()
        assert engine.history.get_status_value("satel_input:1") == "OK"

    async def test_enabled_satel_does_not_overwrite_live_zone_status(self, engine, fake_satel):
        fake_satel.monitored_zones = {"Zmywarka": 1}
        engine.history.set_status("satel_input:1", "satel_input", "naruszone", label="Zmywarka")
        await engine.start()
        assert engine.history.get_status_value("satel_input:1") == "naruszone"


class TestHomeWhizStatusSeeding:

    def _set_homewhiz_cfg(self, engine, appliances: dict) -> None:
        raw = engine.config.store.get("config")
        raw["homewhiz"] = {"username": "u", "password": "p", "appliances": appliances}
        engine.config.store.set("config", raw)

    async def test_seeded_as_unknown_for_configured_appliance(self, engine):
        self._set_homewhiz_cfg(engine, {"Zmywarka": {"appliance_id": "abc123"}})
        await engine.reload_config()
        assert engine.history.get_status_value("homewhiz:Zmywarka") == "nieznany"

    async def test_seed_does_not_overwrite_already_running_status(self, engine):
        self._set_homewhiz_cfg(engine, {"Zmywarka": {"appliance_id": "abc123"}})
        await engine.reload_config()
        engine.history.set_status("homewhiz:Zmywarka", "homewhiz", "running", label="Zmywarka")
        engine._seed_homewhiz_status_labels()
        assert engine.history.get_status_value("homewhiz:Zmywarka") == "running"

    async def test_removed_appliance_prunes_stale_status(self, engine):
        self._set_homewhiz_cfg(engine, {"Zmywarka": {"appliance_id": "abc123"}})
        await engine.reload_config()
        assert engine.history.get_status_value("homewhiz:Zmywarka") is not None

        self._set_homewhiz_cfg(engine, {})
        await engine.reload_config()
        assert engine.history.get_status_value("homewhiz:Zmywarka") is None

    async def test_no_homewhiz_config_is_a_noop(self, engine):
        await engine.reload_config()
        assert engine.history.get_status("homewhiz") == []


class TestLgThinqStatusSeeding:

    def _set_lg_thinq_cfg(self, engine, devices: dict) -> None:
        raw = engine.config.store.get("config")
        raw["lg_thinq"] = {"personal_access_token": "pat", "client_id": "c1", "devices": devices}
        engine.config.store.set("config", raw)

    async def test_seeded_as_unknown_for_configured_device(self, engine):
        self._set_lg_thinq_cfg(engine, {"Pralka": {"device_id": "dev-123"}})
        await engine.reload_config()
        assert engine.history.get_status_value("lg_thinq:Pralka") == "nieznany"

    async def test_seed_does_not_overwrite_already_running_status(self, engine):
        self._set_lg_thinq_cfg(engine, {"Pralka": {"device_id": "dev-123"}})
        await engine.reload_config()
        engine.history.set_status("lg_thinq:Pralka", "lg_thinq", "pranie", label="Pralka")
        engine._seed_lg_thinq_status_labels()
        assert engine.history.get_status_value("lg_thinq:Pralka") == "pranie"

    async def test_removed_device_prunes_stale_status(self, engine):
        self._set_lg_thinq_cfg(engine, {"Pralka": {"device_id": "dev-123"}})
        await engine.reload_config()
        assert engine.history.get_status_value("lg_thinq:Pralka") is not None

        self._set_lg_thinq_cfg(engine, {})
        await engine.reload_config()
        assert engine.history.get_status_value("lg_thinq:Pralka") is None

    async def test_no_lg_thinq_config_is_a_noop(self, engine):
        await engine.reload_config()
        assert engine.history.get_status("lg_thinq") == []


class TestLgThinqStateCallback:

    async def test_publishes_state_as_status(self, engine):
        await engine._on_lg_thinq_state("Pralka", "pranie")
        assert engine.history.get_status_value("lg_thinq:Pralka") == "pranie"
        rows = engine.history.get_status("lg_thinq")
        assert rows[0]["label"] == "Pralka"

    async def test_also_dispatches_to_device_state_motion_rules(self, engine, fake_tuya):
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [{
                "source": "lg_thinq_state", "source_device": "Pralka", "trigger_value": "zakończone",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
            }],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)

        await engine._on_lg_thinq_state("Pralka", "zakończone")
        await asyncio.sleep(0)
        assert any(c[0] == "on_for" and c[1] == "gniazdko_salon" for c in fake_tuya.calls)


class TestIquaStatusSeeding:

    def _set_iqua_cfg(self, engine, devices: dict) -> None:
        raw = engine.config.store.get("config")
        raw["iqua"] = {"username": "user@example.com", "password": "haslo", "devices": devices}
        engine.config.store.set("config", raw)

    async def test_seeded_as_unknown_for_configured_device(self, engine):
        self._set_iqua_cfg(engine, {"Zmiękczacz": {"serial_number": "DSN1"}})
        await engine.reload_config()
        assert engine.history.get_status_value("iqua:Zmiękczacz") == "nieznany"

    async def test_seed_does_not_overwrite_already_running_status(self, engine):
        self._set_iqua_cfg(engine, {"Zmiękczacz": {"serial_number": "DSN1"}})
        await engine.reload_config()
        engine.history.set_status("iqua:Zmiękczacz", "iqua", "online", label="Zmiękczacz")
        engine._seed_iqua_status_labels()
        assert engine.history.get_status_value("iqua:Zmiękczacz") == "online"

    async def test_removed_device_prunes_stale_status(self, engine):
        self._set_iqua_cfg(engine, {"Zmiękczacz": {"serial_number": "DSN1"}})
        await engine.reload_config()
        assert engine.history.get_status_value("iqua:Zmiękczacz") is not None

        self._set_iqua_cfg(engine, {})
        await engine.reload_config()
        assert engine.history.get_status_value("iqua:Zmiękczacz") is None

    async def test_no_iqua_config_is_a_noop(self, engine):
        await engine.reload_config()
        assert engine.history.get_status("iqua") == []

    async def test_sub_reading_keys_survive_seeding_prune(self, engine):
        self._set_iqua_cfg(engine, {"Zmiękczacz": {"serial_number": "DSN1"}})
        await engine.reload_config()
        engine.history.set_status(
            "iqua:Zmiękczacz:salt_level_percent", "iqua", "80%", label="Zmiękczacz (poziom soli)",
        )
        engine._seed_iqua_status_labels()
        assert engine.history.get_status_value("iqua:Zmiękczacz:salt_level_percent") == "80%"


class TestIquaStateCallback:

    def _fake_iqua_data(self, state="Online", salt_level_percent=80, today_use=12, out_of_salt_estimated_days=30):
        return type("FakeIquaSoftenerData", (), {
            "state": type("S", (), {"value": state})(),
            "salt_level_percent": salt_level_percent,
            "today_use": today_use,
            "out_of_salt_estimated_days": out_of_salt_estimated_days,
        })()

    async def test_publishes_state_and_sub_readings_as_status(self, engine):
        await engine._on_iqua_state("Zmiękczacz", self._fake_iqua_data(salt_level_percent=65, today_use=40))
        assert engine.history.get_status_value("iqua:Zmiękczacz") == "online"
        assert engine.history.get_status_value("iqua:Zmiękczacz:salt_level_percent") == "65%"
        assert engine.history.get_status_value("iqua:Zmiękczacz:today_use") == "40"
        rows = engine.history.get_status("iqua")
        assert any(r["label"] == "Zmiękczacz" for r in rows)

    async def test_also_dispatches_to_device_state_motion_rules(self, engine, fake_tuya):
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [{
                "source": "iqua_state", "source_device": "Zmiękczacz", "trigger_value": "offline",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
            }],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)

        await engine._on_iqua_state("Zmiękczacz", self._fake_iqua_data(state="Offline"))
        await asyncio.sleep(0)
        assert any(c[0] == "on_for" and c[1] == "gniazdko_salon" for c in fake_tuya.calls)


class TestSmartThingsStatusSeeding:

    def _set_smartthings_cfg(self, engine, devices: dict) -> None:
        raw = engine.config.store.get("config")
        raw["smartthings"] = {"personal_access_token": "pat", "devices": devices}
        engine.config.store.set("config", raw)

    async def test_seeded_as_unknown_for_configured_device(self, engine):
        self._set_smartthings_cfg(engine, {"Lampka": {"device_id": "d1"}})
        await engine.reload_config()
        assert engine.history.get_status_value("smartthings:Lampka") == "nieznany"

    async def test_seed_does_not_overwrite_already_running_status(self, engine):
        self._set_smartthings_cfg(engine, {"Lampka": {"device_id": "d1"}})
        await engine.reload_config()
        engine.history.set_status("smartthings:Lampka", "smartthings", "włączone", label="Lampka")
        engine._seed_smartthings_status_labels()
        assert engine.history.get_status_value("smartthings:Lampka") == "włączone"

    async def test_removed_device_prunes_stale_status(self, engine):
        self._set_smartthings_cfg(engine, {"Lampka": {"device_id": "d1"}})
        await engine.reload_config()
        assert engine.history.get_status_value("smartthings:Lampka") is not None

        self._set_smartthings_cfg(engine, {})
        await engine.reload_config()
        assert engine.history.get_status_value("smartthings:Lampka") is None

    async def test_no_smartthings_config_is_a_noop(self, engine):
        await engine.reload_config()
        assert engine.history.get_status("smartthings") == []


class TestSmartThingsStateCallback:

    async def test_publishes_state_as_status(self, engine):
        await engine._on_smartthings_state("Lampka", "włączone")
        assert engine.history.get_status_value("smartthings:Lampka") == "włączone"
        rows = engine.history.get_status("smartthings")
        assert rows[0]["label"] == "Lampka"

    async def test_also_dispatches_to_device_state_motion_rules(self, engine, fake_tuya):
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [{
                "source": "smartthings_state", "source_device": "Lampka", "trigger_value": "wyłączone",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
            }],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)

        await engine._on_smartthings_state("Lampka", "wyłączone")
        await asyncio.sleep(0)
        assert any(c[0] == "on_for" and c[1] == "gniazdko_salon" for c in fake_tuya.calls)


class TestHomeWhizStateCallback:

    async def test_publishes_state_as_status(self, engine):
        await engine._on_homewhiz_state("Zmywarka", "running")
        assert engine.history.get_status_value("homewhiz:Zmywarka") == "running"
        rows = engine.history.get_status("homewhiz")
        assert rows[0]["label"] == "Zmywarka"

    async def test_also_dispatches_to_device_state_motion_rules(self, engine, fake_tuya):
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [{
                "source": "homewhiz_state", "source_device": "Zmywarka", "trigger_value": "finished",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
            }],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)

        await engine._on_homewhiz_state("Zmywarka", "finished")
        await asyncio.sleep(0)
        assert any(c[0] == "on_for" and c[1] == "gniazdko_salon" for c in fake_tuya.calls)


class TestApplyTuyaDeviceStatus:

    async def test_local_device_without_schema_still_uses_raw_key_1(self, engine):
        await engine._apply_tuya_device_status("gniazdko_salon", {"1": True})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon"] == "włączone"

    async def test_sensor_device_without_schema_shows_raw_dp_values_instead_of_question_mark(self, engine):
        await engine._apply_tuya_device_status("gniazdko_salon", {"4": 235, "9": "auto"})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon"] != "?"
        assert "4: 235" in statuses["tuya:gniazdko_salon"]

    async def test_local_device_with_schema_shows_readable_labels(self, engine):
        engine.config.tuya["devices"]["gniazdko_salon"]["dp_schema"] = {
            "1": {"code": "switch_1", "type": "Boolean", "values": "{}"},
            "4": {"code": "va_temperature", "type": "Value", "values": '{"scale":1,"unit":"C"}'},
        }
        await engine._apply_tuya_device_status("gniazdko_salon", {"1": False, "4": 235})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon"] == "wyłączone"

    async def test_pure_sensor_device_with_schema_has_no_toggle_state(self, engine):
        engine.config.tuya["devices"]["gniazdko_salon"]["dp_schema"] = {
            "2": {"code": "co2_value", "type": "Value", "values": "{}"},
        }
        await engine._apply_tuya_device_status("gniazdko_salon", {"2": 420})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon"] == "CO2: 420"

    async def test_cloud_device_uses_configured_switch_code(self, engine):
        engine.config.tuya.setdefault("cloud_devices", {})["kamera"] = {"id": "c1", "switch_code": "power_toggle"}
        await engine._apply_tuya_device_status("kamera", {"power_toggle": True, "other_field": 5})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:kamera"] == "włączone"

    async def test_unreachable_local_device_marked_poza_siecia(self, engine):
        await engine._apply_tuya_device_status("gniazdko_salon", None)
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon"] == "poza siecią"

    async def test_unreachable_cloud_device_still_marked_niedostepne(self, engine):
        engine.config.tuya.setdefault("cloud_devices", {})["kamera"] = {"id": "c1"}
        await engine._apply_tuya_device_status("kamera", None)
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:kamera"] == "niedostępne"

    async def test_sensor_readings_forwarded_to_homekit_even_without_switch_dp(self, engine):
        class FakeHomeKit:
            def __init__(self):
                self.sensor_calls = []

            def update_tuya_state(self, *a, **kw):
                pass

            def update_tuya_sensor_state(self, device_name, readings):
                self.sensor_calls.append((device_name, readings))

        engine.homekit = FakeHomeKit()
        engine.config.tuya["devices"]["gniazdko_salon"]["dp_schema"] = {
            "4": {"code": "va_temperature", "type": "Value", "values": '{"scale":1,"unit":"C"}'},
        }
        await engine._apply_tuya_device_status("gniazdko_salon", {"4": 235})
        assert engine.homekit.sensor_calls == [("gniazdko_salon", {"temperature_celsius": 23.5})]

    async def test_soil_humidity_published_as_separate_status_key(self, engine):
        engine.config.tuya["devices"]["gniazdko_salon"]["dp_schema"] = {
            "5": {"code": "va_humidity", "type": "Value", "values": "{}"},
            "6": {"code": "humidity_value", "type": "Value", "values": "{}"},
        }
        await engine._apply_tuya_device_status("gniazdko_salon", {"5": 55, "6": 32})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon:soil_humidity"] == "32.0%"

    async def test_no_soil_humidity_key_when_only_one_humidity_dp(self, engine):
        engine.config.tuya["devices"]["gniazdko_salon"]["dp_schema"] = {
            "5": {"code": "va_humidity", "type": "Value", "values": "{}"},
        }
        await engine._apply_tuya_device_status("gniazdko_salon", {"5": 55})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert "tuya:gniazdko_salon:soil_humidity" not in statuses

    async def test_contact_published_as_separate_tak_nie_status_key(self, engine):
        engine.config.tuya["devices"]["gniazdko_salon"]["dp_schema"] = {
            "1": {"code": "doorcontact_state", "type": "Boolean", "values": "{}"},
        }
        await engine._apply_tuya_device_status("gniazdko_salon", {"1": True})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon:contact"] == "tak"

        await engine._apply_tuya_device_status("gniazdko_salon", {"1": False})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon:contact"] == "nie"

    async def test_leak_published_as_separate_tak_nie_status_key(self, engine):
        engine.config.tuya["devices"]["gniazdko_salon"]["dp_schema"] = {
            "1": {"code": "watersensor_state", "type": "Boolean", "values": "{}"},
        }
        await engine._apply_tuya_device_status("gniazdko_salon", {"1": True})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon:leak"] == "tak"

    async def test_battery_published_as_separate_status_key(self, engine):
        engine.config.tuya["devices"]["gniazdko_salon"]["dp_schema"] = {
            "1": {"code": "battery_percentage", "type": "Value", "values": "{}"},
        }
        await engine._apply_tuya_device_status("gniazdko_salon", {"1": 87})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon:battery"] == "87.0%"

    async def test_humidity_published_as_separate_status_key(self, engine):
        engine.config.tuya["devices"]["gniazdko_salon"]["dp_schema"] = {
            "5": {"code": "va_humidity", "type": "Value", "values": "{}"},
        }
        await engine._apply_tuya_device_status("gniazdko_salon", {"5": 55})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon:humidity"] == "55.0%"

    async def test_temperature_published_as_separate_status_key(self, engine):
        engine.config.tuya["devices"]["gniazdko_salon"]["dp_schema"] = {
            "4": {"code": "va_temperature", "type": "Value", "values": '{"scale":1,"unit":"C"}'},
        }
        await engine._apply_tuya_device_status("gniazdko_salon", {"4": 235})
        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:gniazdko_salon:temperature"] == "23.5°C"

    async def test_no_sensor_call_when_no_recognized_sensor_dps(self, engine):
        class FakeHomeKit:
            def __init__(self):
                self.sensor_calls = []

            def update_tuya_state(self, *a, **kw):
                pass

            def update_tuya_sensor_state(self, device_name, readings):
                self.sensor_calls.append((device_name, readings))

        engine.homekit = FakeHomeKit()
        await engine._apply_tuya_device_status("gniazdko_salon", {"1": True})
        assert engine.homekit.sensor_calls == []


class TestHomeKitReload:
    """reload_config() musi podmienić instancję HomeKitBridge na nową zbudowaną
    z przeładowanej konfiguracji - inaczej dodanie/usunięcie urządzenia Tuya (albo
    strefy/sceny) w configu nigdy nie pojawi się w Home.app bez pełnego restartu
    procesu (akcesoria HAP-python są budowane raz w konstruktorze)."""

    class _FakeHomeKit:
        def __init__(self, label):
            self.label = label
            self.started = False
            self.stopped = False

        async def async_start(self):
            self.started = True

        async def async_stop(self):
            self.stopped = True

    async def test_reload_rebuilds_and_swaps_homekit_instance(self, engine, monkeypatch):
        old = self._FakeHomeKit("old")
        new = self._FakeHomeKit("new")
        engine.homekit = old
        monkeypatch.setattr(engine, "_build_homekit", lambda config: new)

        await engine.reload_config()

        assert old.stopped is True
        assert engine.homekit is new
        assert new.started is True

    async def test_reload_starts_homekit_when_newly_enabled(self, engine, monkeypatch):
        engine.homekit = None
        new = self._FakeHomeKit("new")
        monkeypatch.setattr(engine, "_build_homekit", lambda config: new)

        await engine.reload_config()

        assert engine.homekit is new
        assert new.started is True

    async def test_reload_stops_homekit_when_newly_disabled(self, engine, monkeypatch):
        old = self._FakeHomeKit("old")
        engine.homekit = old
        monkeypatch.setattr(engine, "_build_homekit", lambda config: None)

        await engine.reload_config()

        assert old.stopped is True
        assert engine.homekit is None

    async def test_reload_is_a_noop_when_homekit_stays_disabled(self, engine, monkeypatch):
        engine.homekit = None
        monkeypatch.setattr(engine, "_build_homekit", lambda config: None)

        await engine.reload_config()

        assert engine.homekit is None


class TestTuyaStatusPollLoop:

    async def test_cloud_only_device_does_not_crash_loop_for_other_devices(self, engine, fake_tuya):
        fake_tuya.devices_cfg = {
            "T & H Sensor": {"id": "cloud1"},
            "gniazdko_salon": {"id": "dev1", "ip": "192.168.1.50", "local_key": "key1"},
        }
        try:
            await asyncio.wait_for(engine._tuya_status_poll_loop(), timeout=0.05)
        except asyncio.TimeoutError:
            pass

        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert "tuya:gniazdko_salon" in statuses
        assert "tuya:T & H Sensor" in statuses

    async def test_poll_loop_dispatches_to_device_state_motion_rules(self, engine, fake_tuya):
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [{
                "source": "tuya_state", "source_device": "czujnik_ruchu", "trigger_value": "włączone",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
            }],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)
        fake_tuya.devices_cfg = {"czujnik_ruchu": {"id": "dev2", "ip": "192.0.2.10", "local_key": "k"}}

        try:
            await asyncio.wait_for(engine._tuya_status_poll_loop(), timeout=0.05)
        except asyncio.TimeoutError:
            pass

        assert any(c[0] == "on_for" and c[1] == "gniazdko_salon" for c in fake_tuya.calls)


class TestSeedTuyaStatusLabels:

    async def test_dedicated_sensor_sub_keys_survive_prune(self, engine, fake_tuya):
        fake_tuya.devices_cfg = {"drzwi_wejsciowe": {"id": "dev1", "ip": "192.0.2.10", "local_key": "k"}}
        engine.history.set_status("tuya:drzwi_wejsciowe:contact", "tuya", "tak", label="Drzwi (kontaktron)")
        engine.history.set_status("tuya:drzwi_wejsciowe:leak", "tuya", "nie", label="Drzwi (zalanie)")
        engine.history.set_status("tuya:drzwi_wejsciowe:battery", "tuya", "87.0%", label="Drzwi (bateria)")
        engine.history.set_status("tuya:drzwi_wejsciowe:humidity", "tuya", "55.0%", label="Drzwi (wilgotność)")
        engine.history.set_status("tuya:drzwi_wejsciowe:temperature", "tuya", "23.5°C", label="Drzwi (temperatura)")
        engine.history.set_status("tuya:drzwi_wejsciowe:soil_humidity", "tuya", "32.0%", label="Drzwi (gleba)")

        engine._seed_tuya_status_labels()

        statuses = {s["key"]: s["value"] for s in engine.history.get_status("tuya")}
        assert statuses["tuya:drzwi_wejsciowe:contact"] == "tak"
        assert statuses["tuya:drzwi_wejsciowe:leak"] == "nie"
        assert statuses["tuya:drzwi_wejsciowe:battery"] == "87.0%"
        assert statuses["tuya:drzwi_wejsciowe:humidity"] == "55.0%"
        assert statuses["tuya:drzwi_wejsciowe:temperature"] == "23.5°C"
        assert statuses["tuya:drzwi_wejsciowe:soil_humidity"] == "32.0%"

    async def test_dedicated_sensor_sub_keys_survive_reload_config(self, engine, fake_tuya):
        engine.history.set_status("tuya:gniazdko_salon:contact", "tuya", "tak", label="Gniazdko (kontaktron)")

        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)

        assert engine.history.get_status_value("tuya:gniazdko_salon:contact") == "tak"

    async def test_sub_key_for_removed_device_is_still_pruned(self, engine, fake_tuya):
        fake_tuya.devices_cfg = {}
        engine.history.set_status("tuya:usuniete_urzadzenie:contact", "tuya", "tak", label="Usunięte (kontaktron)")

        engine._seed_tuya_status_labels()

        assert engine.history.get_status_value("tuya:usuniete_urzadzenie:contact") is None


class TestWeatherPollLoop:

    async def test_publishes_precipitation_status_keys(self, engine, monkeypatch):
        engine._location_cfg = {"latitude": 52.23, "longitude": 21.01}

        async def fake_fetch_forecast(lat, lon):
            assert (lat, lon) == (52.23, 21.01)
            return {"precipitation_probability_percent": 80, "precipitation_sum_mm": 5.2}

        monkeypatch.setattr("bridge.rules_engine.fetch_forecast", fake_fetch_forecast)
        try:
            await asyncio.wait_for(engine._weather_poll_loop(interval_seconds=100), timeout=0.05)
        except asyncio.TimeoutError:
            pass

        statuses = {s["key"]: s["value"] for s in engine.history.get_status("weather")}
        assert statuses["weather:precipitation_probability_percent"] == "80"
        assert statuses["weather:precipitation_sum_mm"] == "5.2"

    async def test_none_forecast_does_not_crash_loop(self, engine, monkeypatch):
        engine._location_cfg = {"latitude": 52.23, "longitude": 21.01}

        async def fake_fetch_forecast(lat, lon):
            return None

        monkeypatch.setattr("bridge.rules_engine.fetch_forecast", fake_fetch_forecast)
        try:
            await asyncio.wait_for(engine._weather_poll_loop(interval_seconds=100), timeout=0.05)
        except asyncio.TimeoutError:
            pass
        assert engine.history.get_status("weather") == []

    async def test_exception_does_not_crash_loop(self, engine, monkeypatch):
        engine._location_cfg = {"latitude": 52.23, "longitude": 21.01}

        async def failing_fetch_forecast(lat, lon):
            raise ConnectionError("brak sieci")

        monkeypatch.setattr("bridge.rules_engine.fetch_forecast", failing_fetch_forecast)
        try:
            await asyncio.wait_for(engine._weather_poll_loop(interval_seconds=100), timeout=0.05)
        except asyncio.TimeoutError:
            pass
        assert engine.history.get_status("weather") == []


class TestSetTuyaDp:

    async def test_delegates_to_tuya_controller(self, engine, fake_tuya):
        await engine._set_tuya_dp("nawadnianie", "manual_delay", "1")
        assert ("set_dp", "nawadnianie", "manual_delay", "1") in fake_tuya.calls

    async def test_uses_fresh_tuya_reference_after_reload(self, engine):
        old_tuya = engine.tuya
        await engine.reload_config()
        assert engine.tuya is not old_tuya
        with pytest.raises(KeyError):
            await engine._set_tuya_dp("nieznane_urzadzenie", "manual_delay", "1")


class TestStaleCheckLoop:

    async def test_survives_exception_in_check_stale_sensors_and_keeps_looping(self, engine, monkeypatch):
        real_sleep = asyncio.sleep
        monkeypatch.setattr(asyncio, "sleep", lambda *a, **k: real_sleep(0))

        calls = {"count": 0}

        async def _raising_check():
            calls["count"] += 1
            raise RuntimeError("baza zablokowana")

        monkeypatch.setattr(engine.alarms, "check_stale_sensors", _raising_check)

        task = asyncio.create_task(engine._stale_check_loop())
        for _ in range(30):
            await real_sleep(0.001)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

        assert calls["count"] >= 2, (
            "Pętla sprawdzania nieaktywnych czujników zatrzymała się trwale po jednym błędzie"
        )


class TestHeartbeatLoop:

    async def test_writes_timestamp_file_next_to_config_db(self, engine):
        heartbeat_path = engine.config.db_path.parent / ".bridge_heartbeat"
        assert not heartbeat_path.exists()

        task = asyncio.create_task(engine._heartbeat_loop(interval_seconds=1000))
        try:
            for _ in range(50):
                await asyncio.sleep(0.001)
                if heartbeat_path.exists():
                    break
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

        assert heartbeat_path.exists()
        assert float(heartbeat_path.read_text()) > 0

    async def test_survives_write_error_and_keeps_looping(self, engine, monkeypatch, tmp_path):
        real_sleep = asyncio.sleep
        monkeypatch.setattr(asyncio, "sleep", lambda *a, **k: real_sleep(0))

        calls = {"count": 0}
        original_write_text = type(engine.config.db_path).write_text

        def _raising_write_text(self, *a, **k):
            calls["count"] += 1
            raise OSError("dysk pełny")

        monkeypatch.setattr(type(engine.config.db_path), "write_text", _raising_write_text)

        task = asyncio.create_task(engine._heartbeat_loop())
        for _ in range(30):
            await real_sleep(0.001)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        monkeypatch.setattr(type(engine.config.db_path), "write_text", original_write_text)

        assert calls["count"] >= 2, "Pętla heartbeat zatrzymała się trwale po błędzie zapisu"


class TestStateMqttPublisher:

    def _build_engine(self, tmp_path, extra_yaml=""):
        (tmp_path / "sensors.yaml").write_text("sensors: []\n", encoding="utf-8")
        (tmp_path / "config.yaml").write_text(
            CONFIG_TEMPLATE.format(db_path=str(tmp_path / "history.db")) + extra_yaml, encoding="utf-8",
        )
        config = BridgeConfig.load(tmp_path / "config.yaml")
        return RulesEngine(config)

    async def test_created_by_default_when_ebus_mqtt_configured(self, tmp_path):
        engine = self._build_engine(tmp_path)
        assert engine.state_mqtt is not None
        assert engine._satel_mqtt_topic == "satel"
        assert engine._tuya_mqtt_topic == "tuya"
        assert engine._wmbus_mqtt_topic == "wmbus"
        assert engine._esphome_mqtt_topic == "esphome"

    async def test_can_be_disabled_via_config(self, tmp_path):
        engine = self._build_engine(tmp_path, "\nmqtt_publish:\n  enabled: false\n")
        assert engine.state_mqtt is None

    async def test_custom_topics_from_config(self, tmp_path):
        engine = self._build_engine(
            tmp_path,
            "\nmqtt_publish:\n  enabled: true\n  topics:\n    satel: alarm\n    tuya: smart_home\n"
            "    wmbus: liczniki\n    esphome: urzadzenia\n",
        )
        assert engine.state_mqtt is not None
        assert engine._satel_mqtt_topic == "alarm"
        assert engine._tuya_mqtt_topic == "smart_home"
        assert engine._wmbus_mqtt_topic == "liczniki"
        assert engine._esphome_mqtt_topic == "urzadzenia"

    async def test_wmbus_reading_published_to_state_mqtt(self, tmp_path, mocker):
        engine = self._build_engine(tmp_path)
        mocker.patch.object(engine, "boiler_automation")
        engine.boiler_automation.on_value = mocker.AsyncMock()
        publish_mock = mocker.patch.object(engine.state_mqtt, "publish_state")
        meter = {"name": "kuchnia", "label": "Licznik kuchnia", "home_assistant": False,
                 "phases": 1, "min_history_interval_seconds": 0}
        engine._wmbus_meters = {"kuchnia": meter}
        engine.handle_wmbus_reading(meter, {"total_energy_consumption_kwh": 15.5})
        publish_mock.assert_any_call("wmbus/kuchnia/total_energy_consumption_kwh/state", 15.5)

    async def test_independent_of_home_assistant_enabled(self, tmp_path):
        engine = self._build_engine(tmp_path)
        assert engine.ha_mqtt is None
        assert engine.state_mqtt is not None


class TestAlarmStatusCallback:

    async def test_callback_accepts_no_arguments(self, engine, fake_satel):
        fake_satel.armed_partition_numbers = {1}
        await engine._handle_alarm_status_change()

    async def test_updates_status_for_all_configured_partitions(self, engine, fake_satel):
        fake_satel.armed_partition_numbers = {1}
        await engine._handle_alarm_status_change()
        statuses = {s["label"]: s["value"] for s in engine.history.get_status("satel_partition")}
        assert statuses["Dom"] == "uzbrojona"
        assert statuses["Garaz"] == "rozbrojona"

    async def test_no_armed_partitions_marks_all_disarmed(self, engine, fake_satel):
        fake_satel.armed_partition_numbers = set()
        await engine._handle_alarm_status_change()
        statuses = {s["label"]: s["value"] for s in engine.history.get_status("satel_partition")}
        assert statuses["Dom"] == "rozbrojona"
        assert statuses["Garaz"] == "rozbrojona"


class TestAlarmStatusDebounce:

    async def test_does_not_apply_immediately(self, engine, fake_satel):
        fake_satel.armed_partition_numbers = {1}
        await engine._on_alarm_status_change()
        assert engine.history.get_status("satel_partition") == []

    async def test_applies_after_debounce_delay(self, engine, fake_satel):
        fake_satel.armed_partition_numbers = {1}
        await engine._on_alarm_status_change()
        await asyncio.sleep(0.25)
        statuses = {s["label"]: s["value"] for s in engine.history.get_status("satel_partition")}
        assert statuses["Dom"] == "uzbrojona"

    async def test_burst_of_calls_applies_only_the_final_state(self, engine, fake_satel):
        fake_satel.armed_partition_numbers = {1}
        await engine._on_alarm_status_change()
        fake_satel.armed_partition_numbers = set()
        await engine._on_alarm_status_change()
        fake_satel.armed_partition_numbers = {1, 2}
        await engine._on_alarm_status_change()

        await asyncio.sleep(0.25)

        statuses = {s["label"]: s["value"] for s in engine.history.get_status("satel_partition")}
        assert statuses["Dom"] == "uzbrojona"
        assert statuses["Garaz"] == "uzbrojona"


def _fake_esphome_entity(object_id="relay", name="Przekaźnik", key=1):
    return type("FakeEntityInfo", (), {"object_id": object_id, "name": name, "key": key})()


class TestEsphomeEntitiesCallback:

    async def test_writes_meta_status_for_each_entity(self, engine):
        entity = _fake_esphome_entity()
        await engine._on_esphome_entities("gama350", [entity])
        rows = engine.history.get_status("esphome_meta")
        assert any(
            r["key"] == "esphome_meta:gama350:relay" and r["label"] == "Przekaźnik" and r["value"] == "FakeEntityInfo"
            for r in rows
        )

    async def test_falls_back_to_key_when_object_id_missing(self, engine):
        entity = _fake_esphome_entity(object_id="", key=7)
        await engine._on_esphome_entities("gama350", [entity])
        assert engine.history.get_status_value("esphome_meta:gama350:7") is not None


class TestEsphomeStateCallback:

    async def test_numeric_value_written_to_history_and_alarms(self, engine, mocker):
        engine.boiler_automation.on_value = mocker.AsyncMock()
        alarm_mock = mocker.patch.object(engine.alarms, "on_value")
        entity = _fake_esphome_entity(object_id="power", name="Moc chwilowa")
        await engine._on_esphome_state("gama350", entity, 1234.5)

        assert engine.history.get_status_value("esphome:gama350:power") == "1234.5"
        rows = {r["label"]: r for r in engine.history.get_status("esphome")}
        assert rows["gama350: Moc chwilowa"]["value"] == "1234.5"
        assert engine.history.get_history("esphome_gama350_power", 0, time.time() + 1)
        alarm_mock.assert_any_call("esphome_gama350_power", 1234.5)

    async def test_boolean_value_formatted_as_wlaczone_wylaczone(self, engine, mocker):
        engine.boiler_automation.on_value = mocker.AsyncMock()
        entity = _fake_esphome_entity(object_id="relay", name="Przekaźnik")

        await engine._on_esphome_state("gama350", entity, True)
        assert engine.history.get_status_value("esphome:gama350:relay") == "włączone"

        await engine._on_esphome_state("gama350", entity, False)
        assert engine.history.get_status_value("esphome:gama350:relay") == "wyłączone"

    async def test_also_dispatches_to_device_state_motion_rules(self, engine, fake_tuya, mocker):
        engine.boiler_automation.on_value = mocker.AsyncMock()
        engine.config.store.set("automations", {
            "scenes": [], "presence_simulation": {"enabled": False},
            "reguły_ruchu": [{
                "source": "esphome_state", "source_device": "gama350:ruch", "trigger_value": "włączone",
                "target_device": "gniazdko_salon", "duration_seconds": 5,
            }],
        })
        await engine.reload_config()
        _repatch_fakes(engine, fake_tuya=fake_tuya)
        engine.boiler_automation.on_value = mocker.AsyncMock()

        entity = _fake_esphome_entity(object_id="ruch", name="Czujnik ruchu")
        await engine._on_esphome_state("gama350", entity, True)
        await asyncio.sleep(0)
        assert any(c[0] == "on_for" and c[1] == "gniazdko_salon" for c in fake_tuya.calls)

    async def test_published_to_state_mqtt_when_configured(self, tmp_path, mocker):
        engine = TestStateMqttPublisher()._build_engine(tmp_path)
        mocker.patch.object(engine, "boiler_automation")
        engine.boiler_automation.on_value = mocker.AsyncMock()
        publish_mock = mocker.patch.object(engine.state_mqtt, "publish_state")

        entity = _fake_esphome_entity(object_id="power", name="Moc")
        await engine._on_esphome_state("gama350", entity, 42.0)

        publish_mock.assert_any_call("esphome/gama350:power/state", 42.0)


class TestExecuteCommandEsphome:

    class _FakeDevice:
        def __init__(self, error: Exception | None = None):
            self._error = error
            self.switch_calls = []
            self.light_calls = []
            self.button_calls = []

        def _maybe_raise(self):
            if self._error is not None:
                raise self._error

        def switch_set(self, object_id, state):
            self._maybe_raise()
            self.switch_calls.append((object_id, state))

        def light_set(self, object_id, state, brightness=None):
            self._maybe_raise()
            self.light_calls.append((object_id, state, brightness))

        def button_press(self, object_id):
            self._maybe_raise()
            self.button_calls.append(object_id)

    class _FakeManager:
        def __init__(self, devices: dict):
            self._devices = devices

        def get_device(self, name):
            return self._devices.get(name)

    async def test_switch_command_marks_done(self, engine):
        device = self._FakeDevice()
        engine.esphome_manager = self._FakeManager({"gama350": device})
        cmd_id = engine.history.enqueue_command(
            "esphome_switch", {"device": "gama350", "object_id": "relay", "state": True},
        )
        await engine._execute_command(engine.history.get_command(cmd_id))

        assert device.switch_calls == [("relay", True)]
        assert engine.history.get_command(cmd_id)["status"] == "done"

    async def test_light_command_with_brightness_marks_done(self, engine):
        device = self._FakeDevice()
        engine.esphome_manager = self._FakeManager({"gama350": device})
        cmd_id = engine.history.enqueue_command(
            "esphome_light", {"device": "gama350", "object_id": "lamp", "state": True, "brightness": 0.5},
        )
        await engine._execute_command(engine.history.get_command(cmd_id))

        assert device.light_calls == [("lamp", True, 0.5)]
        assert engine.history.get_command(cmd_id)["status"] == "done"

    async def test_button_command_marks_done(self, engine):
        device = self._FakeDevice()
        engine.esphome_manager = self._FakeManager({"gama350": device})
        cmd_id = engine.history.enqueue_command("esphome_button", {"device": "gama350", "object_id": "restart"})
        await engine._execute_command(engine.history.get_command(cmd_id))

        assert device.button_calls == ["restart"]
        assert engine.history.get_command(cmd_id)["status"] == "done"

    async def test_unknown_device_marks_error(self, engine):
        engine.esphome_manager = self._FakeManager({})
        cmd_id = engine.history.enqueue_command(
            "esphome_switch", {"device": "nieznane", "object_id": "relay", "state": True},
        )
        await engine._execute_command(engine.history.get_command(cmd_id))

        result = engine.history.get_command(cmd_id)
        assert result["status"] == "error"
        assert "nieznane" in result["result"]["error"]

    async def test_no_manager_configured_marks_error(self, engine):
        assert engine.esphome_manager is None
        cmd_id = engine.history.enqueue_command(
            "esphome_switch", {"device": "gama350", "object_id": "relay", "state": True},
        )
        await engine._execute_command(engine.history.get_command(cmd_id))

        assert engine.history.get_command(cmd_id)["status"] == "error"

    async def test_device_connection_error_marks_command_error(self, engine):
        from bridge.esphome_client import EsphomeError

        device = self._FakeDevice(error=EsphomeError("urządzenie nie jest połączone"))
        engine.esphome_manager = self._FakeManager({"gama350": device})
        cmd_id = engine.history.enqueue_command(
            "esphome_switch", {"device": "gama350", "object_id": "relay", "state": True},
        )
        await engine._execute_command(engine.history.get_command(cmd_id))

        result = engine.history.get_command(cmd_id)
        assert result["status"] == "error"
        assert "połączone" in result["result"]["error"]


@pytest.mark.parametrize("command", ["satel_arm", "satel_disarm"])
async def test_alarm_command_expires_even_after_reading_queue(engine, fake_satel, monkeypatch, command):
    command_id = engine.history.enqueue_command(command, {"partitions": [1]})
    cmd, = engine.history.get_pending_commands()
    monkeypatch.setattr(time, "time", lambda: cmd["ts"] + 31)
    await engine._execute_command(cmd)
    assert fake_satel.calls == []
    assert engine.history.get_command(command_id)["status"] == "error"
    assert engine.history.get_pending_commands() == []


async def test_recent_alarm_command_executes(engine, fake_satel):
    command_id = engine.history.enqueue_command("satel_disarm", {"partitions": [1]})
    await engine._execute_command(engine.history.get_command(command_id))
    assert fake_satel.calls == [("disarm", [1])]
    assert engine.history.get_command(command_id)["status"] == "done"


async def test_other_output_keeps_its_timer(engine, fake_satel):
    fake_satel.monitored_outputs = {"A": 1, "B": 2}
    targets = [{"target_system": "satel_output", "target_device": name} for name in ("A", "B")]
    await engine._fire_motion_rule(
        {"actions": targets, "duration_seconds": 0.05, "name": "pair"}, "group", "satel_zone", 30,
    )
    await asyncio.sleep(0)
    assert fake_satel.violated_outputs == [1, 2]
    await engine._fire_motion_rule(
        {**targets[0], "action": "turn_off"}, "single", "satel_zone", 31,
    )
    await asyncio.sleep(0)
    assert engine.history.get_status_value("automation:pair") == "uruchomiona"
    await asyncio.gather(*engine._active_timers.values(), return_exceptions=True)
    assert fake_satel.violated_outputs == []
    assert engine.history.get_status_value("automation:pair") == "bezczynna"


@pytest.mark.parametrize("system, mapping", [
    ("satel_output", "monitored_outputs"), ("satel_virtual_input", "virtual_inputs"),
])
async def test_timer_keeps_original_output_number(engine, fake_satel, system, mapping):
    setattr(fake_satel, mapping, {"A": 1})
    task = asyncio.create_task(engine._run_on_for_duration(system, "A", 0.05, None, None))
    await asyncio.sleep(0)
    assert fake_satel.violated_outputs == [1]
    setattr(fake_satel, mapping, {"A": 2})
    await task
    assert fake_satel.calls == [("output", 1, True), ("output", 1, False)]


async def test_restored_after_window_closes(engine, fake_satel):
    from datetime import datetime
    from unittest.mock import patch

    fake_satel.monitored_outputs = {"Brama": 5}
    rule = next(r for r in engine.config.motion_rules if r.get("zone_number") == 21)
    rule["time_window"] = {"start": "08:00", "end": "09:00"}
    with patch("bridge.rules_engine.datetime") as clock:
        clock.now.return_value = datetime(2026, 1, 1, 8, 59)
        await engine.handle_motion("satel_zone", 21)
        assert fake_satel.violated_outputs == [5]
        clock.now.return_value = datetime(2026, 1, 1, 9, 1)
        await engine.handle_motion("satel_zone", 21, "restored")
    assert fake_satel.violated_outputs == [], fake_satel.calls

    # Kolejne przywrócenie poza oknem nie może wyłączyć ręcznie włączonego wyjścia.
    with patch("bridge.rules_engine.datetime") as clock:
        clock.now.return_value = datetime(2026, 1, 1, 10, 0)
        await engine.handle_motion("satel_zone", 21, "restored")
    assert fake_satel.calls == [("output", 5, True), ("output", 5, False)]


@pytest.mark.parametrize("params", [{}, {"partitions": []}, {"partitions": [99]}])
async def test_invalid_queued_disarm_is_rejected(engine, fake_satel, params):
    command_id = engine.history.enqueue_command("satel_disarm", params)
    await engine._execute_command(engine.history.get_command(command_id))
    assert fake_satel.calls == []
    assert engine.history.get_command(command_id)["status"] == "error"
