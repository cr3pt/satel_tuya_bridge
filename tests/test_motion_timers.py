# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

import asyncio
import time
from unittest.mock import AsyncMock

import pytest

from bridge.history_store import HistoryStore
from bridge.rules_engine import RulesEngine
from tests.test_rules_engine import engine


async def persist(engine, system="satel_output", device="A"):
    engine.satel.monitored_outputs = {"A": 1}
    if system == "tuya":
        async def timed_on(*args, on_state_change, **kwargs):
            await on_state_change(True)
            await asyncio.sleep(60)

        engine.tuya.turn_on_for_duration = timed_on
    task = asyncio.create_task(engine._run_on_for_duration(system, device, 60, None, "Korytarz"))
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    timer, = engine.history.motion_timers()
    return timer


def restart(engine, timer, delay=0):
    timer["deadline"] = time.time() + delay
    engine.history.save_motion_timer(timer)
    new = RulesEngine(engine.config)
    new.satel = engine.satel
    new.satel.is_connected = True
    new.satel.calls.clear()
    return new


async def wait_for_timers(engine):
    await asyncio.wait_for(asyncio.gather(*engine._active_timers.values()), 1)


async def test_restart_sends_only_one_off_at_original_deadline(engine):
    timer = await persist(engine)
    new = restart(engine, timer, 0.05)
    new.motion.restore(new)
    await asyncio.sleep(0)
    assert not new.satel.calls
    await wait_for_timers(new)
    assert new.satel.calls == [("output", 1, False)]
    assert not engine.history.motion_timers()
    assert "po restarcie" in new.history.motion_trace()[0]["message"]


@pytest.mark.parametrize("reason", ["disabled", "remapped", "late", "external", "already_off"])
async def test_no_obsolete_off_after_restart(engine, reason):
    timer = await persist(engine)
    new = restart(engine, timer, -301 if reason == "late" else 0)
    if reason == "disabled":
        new.config.satel["enabled"] = False
    if reason == "remapped":
        new.satel.monitored_outputs = {"A": 2}
    new.motion.restore(new)
    if reason == "external":
        new.supersede_satel_output(1)
    if reason == "already_off":
        await new._on_satel_output_change({1: False})
    await wait_for_timers(new)
    assert not new.satel.calls
    assert not new.history.motion_timers()
    assert new.history.motion_trace()[0]["outcome"] in ("skip", "error")


async def test_restart_waits_for_panel_and_manual_override_wins(engine):
    new = restart(engine, await persist(engine))
    new.satel.is_connected = False
    new.motion.restore(new)
    await asyncio.sleep(0.01)
    assert new.history.motion_timers()
    new.supersede_satel_output(1)
    for task in new._active_timers.values():
        task.cancel()
    await asyncio.gather(*new._active_timers.values(), return_exceptions=True)
    assert not new.satel.calls
    assert not new.history.motion_timers()


@pytest.mark.parametrize("action", ["resume", "manual", "replace"])
async def test_tuya_recovery(engine, action):
    timer = await persist(engine, "tuya", "gniazdko_salon")
    new = restart(engine, timer)
    new.tuya.local.turn_off = AsyncMock()
    if action == "replace":
        new.config.tuya["devices"]["gniazdko_salon"]["id"] = "new-device"
    new.motion.restore(new)
    if action == "manual":
        new.tuya.cancel_pending_off("gniazdko_salon")
    await wait_for_timers(new)
    assert new.tuya.local.turn_off.await_count == int(action == "resume")
    assert not new.history.motion_timers()


async def test_completed_and_replaced_timers(engine):
    engine.satel.monitored_outputs = {"A": 1}
    old = engine.motion.remember(engine, "satel_output", "A", "A", 30)
    new = engine.motion.remember(engine, "satel_output", "A", "B", 60)
    engine.history.remove_motion_timer(old["target"], old["token"])
    assert engine.history.motion_timers() == [new]
    await engine._run_on_for_duration("satel_output", "A", 0.01, None, "Korytarz")
    assert not engine.history.motion_timers()


async def test_trace_explains_skip(engine):
    rule = engine.config.motion_rules[0]
    rule["condition"] = {"type": "state", "key": "light", "lt": 20}
    engine.history.set_status("light", "sensor", "45")
    await engine.handle_motion("satel_zone", 12)
    event = engine.history.motion_trace()[0]
    assert event["outcome"] == "skip"
    assert "45" in event["message"] and "< 20" in event["message"]
    assert not engine.tuya.calls


def test_trace_bounded_across_connections(history):
    for i in range(310):
        history.trace_motion("A", "ok", str(i))
    events = HistoryStore(history.db_path).motion_trace()
    assert len(events) == 300
    assert events[0]["message"] == "309"
    assert events[-1]["message"] == "10"
