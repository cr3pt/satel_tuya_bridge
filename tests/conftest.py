# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

from __future__ import annotations

import asyncio
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from tests import offline

_network_patches = pytest.MonkeyPatch()
offline.install(_network_patches)

from bridge.history_store import HistoryStore


@pytest.fixture(scope="session", autouse=True)
def offline_homekit():
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("pyhap.util.get_local_address", lambda: "127.0.0.1")
        yield


def pytest_unconfigure(config):
    _network_patches.undo()


def pytest_sessionfinish(session, exitstatus):
    if offline.blocked:
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter:
            reporter.write_sep("=", "Blocked external network operations")
            for message in sorted(set(offline.blocked)):
                reporter.write_line(message)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture
def history(tmp_path) -> HistoryStore:
    return HistoryStore(str(tmp_path / "test_history.db"))


class FakeTuya:

    def __init__(self):
        self.calls: list[tuple] = []
        self.reasons: list = []
        self.fail_devices: set[str] = set()
        self.devices_cfg: dict = {}
        self.cancelled: list[str] = []

    def cancel_pending_off(self, device):
        self.cancelled.append(device)

    async def turn_on(self, device, dimmer_level_percent=None, reason=None):
        if device in self.fail_devices:
            raise ConnectionError(f"symulowana awaria: {device}")
        self.calls.append(("on", device, dimmer_level_percent))
        self.reasons.append(reason)

    async def turn_off(self, device, reason=None):
        if device in self.fail_devices:
            raise ConnectionError(f"symulowana awaria: {device}")
        self.calls.append(("off", device))
        self.reasons.append(reason)

    async def toggle(self, device, reason=None):
        if device in self.fail_devices:
            raise ConnectionError(f"symulowana awaria: {device}")
        self.calls.append(("toggle", device))
        self.reasons.append(reason)

    async def turn_on_for_duration(self, device, duration, dimmer_level_percent=None, reason=None,
                                    on_state_change=None, still_valid=None):
        self.calls.append(("on_for", device, duration, dimmer_level_percent))
        self.reasons.append(reason)
        if on_state_change:
            await on_state_change(True)

    async def get_status(self, device):
        return {"1": device not in self.fail_devices}

    async def get_all_statuses(self):
        return {name: await self.get_status(name) for name in self.devices_cfg}

    async def set_dp(self, device, dp_code, value, reason=None):
        self.calls.append(("set_dp", device, dp_code, value))
        self.reasons.append(reason)


class FakeSatel:

    def __init__(self):
        self.calls: list[tuple] = []
        self.monitored_zones: dict = {}
        self.monitored_outputs: dict = {}
        self.virtual_inputs: dict = {}
        self.armed_partition_numbers: set[int] = set()
        self.triggered_partition_numbers: set[int] = set()
        self.violated_outputs: list[int] = []
        self._zone_cb = None
        self._output_cb = None
        self._alarm_status_cb = None
        self._own_output_ts: dict[int, float] = {}

    def recent_own_output(self, number, within_seconds):
        ts = self._own_output_ts.get(number)
        return ts is not None and time.monotonic() - ts <= within_seconds

    async def set_output(self, number, state):
        self._own_output_ts[number] = time.monotonic()
        self.calls.append(("output", number, state))
        if state:
            if number not in self.violated_outputs:
                self.violated_outputs.append(number)
        elif number in self.violated_outputs:
            self.violated_outputs.remove(number)

    async def arm(self, mode=0, partitions=None):
        self.calls.append(("arm", mode, partitions))

    async def disarm(self, partitions=None):
        self.calls.append(("disarm", partitions))

    def register_zone_callback(self, callback):
        self._zone_cb = callback

    def register_output_callback(self, callback):
        self._output_cb = callback

    def register_alarm_status_callback(self, callback):
        self._alarm_status_cb = callback

    async def run_forever(self):
        await asyncio.sleep(999)


class FakeVirtualInputs:

    def __init__(self):
        self.calls: list[tuple] = []

    async def trigger(self, name, retries=1):
        self.calls.append(("trigger", name))


@pytest.fixture
def fake_tuya() -> FakeTuya:
    return FakeTuya()


@pytest.fixture
def fake_satel() -> FakeSatel:
    return FakeSatel()


@pytest.fixture
def fake_virtual_inputs() -> FakeVirtualInputs:
    return FakeVirtualInputs()


@pytest.fixture
def warsaw_location() -> dict:
    return {"latitude": 52.23, "longitude": 21.01}
