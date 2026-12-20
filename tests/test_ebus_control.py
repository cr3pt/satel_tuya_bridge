# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

from types import SimpleNamespace

import pytest

import plugins.ebus.routes as ebus_routes
from bridge import ebus_control
from bridge.ebus_control import (
    ControlError, EbusController, effective_controls, parse_numeric_payload, validate_value,
)
from tests.test_dashboard_api import _basic_auth_header, client  # noqa: F401 (fixture)


class FakeClient:
    """Udaje paho: zapis /set zmienia wartość w module, /get odsyła ją na temat odczytu."""

    def __init__(self, module_value=23.0, apply_write=True, answer=True, retained_first=None):
        self.module_value = module_value
        self.apply_write = apply_write
        self.answer = answer
        self.retained_first = retained_first
        self.published = []
        self.subscribed = []
        self.on_message = None
        self.connected = None
        self.disconnected = False

    def connect(self, host, port, keepalive=60):
        self.connected = (host, port)

    def loop_start(self):
        pass

    def loop_stop(self):
        pass

    def disconnect(self):
        self.disconnected = True

    def subscribe(self, topic, qos=0):
        self.subscribed.append(topic)
        if self.retained_first is not None:
            self._deliver(topic, self.retained_first, retain=True)

    def publish(self, topic, payload=None, qos=0, retain=False):
        self.published.append((topic, payload))
        if topic.endswith("/set") and self.apply_write:
            self.module_value = float(payload)
        elif topic.endswith("/get") and self.answer:
            self._deliver(topic[:-4], f'{{"value": {{"value": {self.module_value}}}}}')

    def _deliver(self, topic, payload, retain=False):
        self.on_message(self, None, SimpleNamespace(topic=topic, payload=payload.encode(), retain=retain))


CFG = {"mqtt_host": "10.0.0.5", "mqtt_port": 1883}


def _controller(fake, cfg=None, **kw):
    kw.setdefault("readback_timeout", 0.05)
    kw.setdefault("readback_attempts", 2)
    return EbusController(cfg or CFG, client_factory=lambda: fake, **kw)


def test_write_confirmed_by_readback():
    fake = FakeClient()
    result = _controller(fake).set_value("room_setpoint", 21.5)
    assert result == {"id": "room_setpoint", "target": 21.5, "confirmed": True, "readback": 21.5, "attempts": 1}
    assert fake.connected == ("10.0.0.5", 1883)
    assert ("ebusd/rm2/TempRoomSet/set", "21.5") in fake.published
    assert ("ebusd/bm/Temp_ECO_ABS/get", "") in fake.published
    assert fake.subscribed == ["ebusd/bm/Temp_ECO_ABS"]
    assert fake.disconnected


def test_unconfirmed_when_module_keeps_old_value():
    fake = FakeClient(apply_write=False)
    result = _controller(fake).set_value("room_setpoint", 21.5)
    assert result["confirmed"] is False
    assert result["readback"] == 23.0
    assert sum(1 for t, _ in fake.published if t.endswith("/get")) == 2


def test_unconfirmed_without_any_readback():
    result = _controller(FakeClient(answer=False)).set_value("room_setpoint", 22)
    assert result["confirmed"] is False and result["readback"] is None


def test_retained_value_is_not_a_confirmation():
    fake = FakeClient(apply_write=False, answer=False, retained_first="21.5")
    assert _controller(fake).set_value("room_setpoint", 21.5)["confirmed"] is False


@pytest.mark.parametrize("value", [14.5, 26.5, "abc", None, float("nan"), float("inf"), True, 21.3])
def test_rejects_bad_values_before_sending(value):
    fake = FakeClient()
    with pytest.raises(ControlError):
        _controller(fake).set_value("room_setpoint", value)
    assert fake.published == [] and fake.connected is None


def test_unknown_control_rejected():
    fake = FakeClient()
    with pytest.raises(ControlError, match="bezpiecznej listy"):
        _controller(fake).set_value("hg06", 60)
    assert fake.published == []


def test_config_can_only_narrow_range_and_disable():
    cfg = {**CFG, "controls": {"room_setpoint": {"min": 10, "max": 22}, "evil": {"max": 90}}}
    ctrl = effective_controls(cfg)[0]
    assert ctrl["id"] == "room_setpoint"
    assert "evil" not in [c["id"] for c in effective_controls(cfg)]
    assert (ctrl["min"], ctrl["max"]) == (15.0, 22.0)
    with pytest.raises(ControlError, match="zakresem"):
        _controller(FakeClient(), cfg).set_value("room_setpoint", 23)

    off = {**CFG, "controls": {"room_setpoint": {"enabled": False}}}
    with pytest.raises(ControlError, match="wyłączone"):
        _controller(FakeClient(), off).set_value("room_setpoint", 21)


def test_rate_limit_between_writes():
    ctl = _controller(FakeClient(), min_interval=60)
    assert ctl.set_value("room_setpoint", 21.5)["confirmed"]
    with pytest.raises(ControlError, match="Zbyt częste"):
        ctl.set_value("room_setpoint", 22)


def test_custom_ebusd_prefix():
    fake = FakeClient()
    _controller(fake, {**CFG, "ebusd_prefix": "kociol/"}).set_value("room_setpoint", 20)
    assert ("kociol/rm2/TempRoomSet/set", "20") in fake.published


def test_missing_broker():
    with pytest.raises(ControlError, match="mqtt_host"):
        EbusController({}, client_factory=FakeClient).set_value("room_setpoint", 21)


@pytest.mark.parametrize("raw,expected", [
    (b'{"value": {"value": 21.5}}', 21.5),
    (b'{"value": 23.0}', 23.0),
    (b"21.5", 21.5),
    (b"-", None),
    (b'{"a": 1, "b": 2}', None),
    (b"true", None),
])
def test_parse_numeric_payload(raw, expected):
    assert parse_numeric_payload(raw) == expected


def test_validate_value_rounding_step():
    ctrl = effective_controls({})[0]
    assert validate_value(ctrl, "21.5") == 21.5
    assert validate_value(ctrl, 15) == 15.0


class TestControlsApi:
    @pytest.fixture(autouse=True)
    def _fake_mqtt(self, monkeypatch):
        self.fake = FakeClient()
        ebus_routes._controllers.clear()
        orig = ebus_control.EbusController.__init__

        def _init(ctl, cfg, **kw):
            orig(ctl, cfg, client_factory=lambda: self.fake, readback_timeout=0.05, readback_attempts=2)

        monkeypatch.setattr(ebus_control.EbusController, "__init__", _init)

    async def test_list_controls(self, client):  # noqa: F811
        resp = await client.get("/api/plugins/ebus/controls", headers=_basic_auth_header("test_haslo_123"))
        assert resp.status_code == 200
        data = await resp.get_json()
        assert [c["id"] for c in data] == ["room_setpoint", "radiator_setpoint", "dhw_setpoint"]

    async def test_write_requires_auth(self, client):  # noqa: F811
        resp = await client.post("/api/plugins/ebus/controls/room_setpoint", json={"value": 21.5})
        assert resp.status_code == 401
        assert self.fake.published == []

    async def test_write_ok(self, client):  # noqa: F811
        resp = await client.post("/api/plugins/ebus/controls/room_setpoint", json={"value": 21.5},
                                 headers=_basic_auth_header("test_haslo_123"))
        assert resp.status_code == 200
        assert (await resp.get_json())["confirmed"] is True

    async def test_write_out_of_range(self, client):  # noqa: F811
        resp = await client.post("/api/plugins/ebus/controls/room_setpoint", json={"value": 30},
                                 headers=_basic_auth_header("test_haslo_123"))
        assert resp.status_code == 400
        assert self.fake.published == []

    async def test_write_unconfirmed_returns_504(self, client):  # noqa: F811
        self.fake.apply_write = False
        resp = await client.post("/api/plugins/ebus/controls/room_setpoint", json={"value": 21.5},
                                 headers=_basic_auth_header("test_haslo_123"))
        assert resp.status_code == 504
        assert "23" in (await resp.get_json())["error"]


def test_radiator_and_dhw_controls():
    fake = FakeClient()
    ctl = _controller(fake)
    assert ctl.set_value("radiator_setpoint", 22)["confirmed"]
    assert ("ebusd/bm/RadiatorRoomSet/set", "22") in fake.published
    assert ("ebusd/bm/RadiatorRoomSet/get", "") in fake.published
    fake2 = FakeClient()
    assert _controller(fake2).set_value("dhw_setpoint", 55)["confirmed"]
    assert ("ebusd/bm/DhwSet/set", "55") in fake2.published


@pytest.mark.parametrize("value", [39, 61, 50.5])
def test_dhw_limits(value):
    fake = FakeClient()
    with pytest.raises(ControlError):
        _controller(fake).set_value("dhw_setpoint", value)
    assert fake.published == []


class TestTopicsApi:
    async def test_topics_reads_broker_and_caches(self, client, monkeypatch):  # noqa: F811
        calls = []

        def fake_snapshot(host, port, prefix, seconds=3.0):
            calls.append((host, port, prefix))
            return {"ebusd/bm/DhwSet": "45.0", "ebusd/bm/DhwSet/get": ""}

        monkeypatch.setattr(ebus_routes, "snapshot_topics", fake_snapshot)
        auth = _basic_auth_header("test_haslo_123")
        data = await (await client.get("/api/plugins/ebus/topics", headers=auth)).get_json()
        assert list(data["topics"]) == ["ebusd/bm/DhwSet"]
        assert data["error"] is None and data["last_snapshot"]
        await client.get("/api/plugins/ebus/topics", headers=auth)
        assert len(calls) == 1  # świeży katalog - bez ponownego łączenia z brokerem
        await client.get("/api/plugins/ebus/topics?refresh=1", headers=auth)
        assert calls == [("127.0.0.1", 1883, "ebusd")] * 2

    async def test_topics_broker_down_returns_catalog_with_error(self, client, monkeypatch):  # noqa: F811
        def broken(*a, **kw):
            raise ConnectionError("Nie udało się połączyć")

        monkeypatch.setattr(ebus_routes, "snapshot_topics", broken)
        data = await (await client.get("/api/plugins/ebus/topics",
                                       headers=_basic_auth_header("test_haslo_123"))).get_json()
        assert data["topics"] == {} and "połączyć" in data["error"]


def test_daily_scan_runs_full_listen_once_per_day(tmp_path, monkeypatch):
    from bridge.config_store import ConfigStore
    from bridge.ebus_client import EbusTopicCatalog

    store = ConfigStore(tmp_path / "c.db")
    calls = []

    def fake_snapshot(host, port, prefix, seconds=3.0):
        calls.append(seconds)
        return {"ebusd/fha/FlowTemp": "40.0"}

    monkeypatch.setattr(ebus_routes, "snapshot_topics", fake_snapshot)
    cfg = {"ebus": {"mqtt_host": "10.0.0.2"}}

    class StopAfter:
        n = 0

        def wait(self, timeout):
            StopAfter.n += 1
            return StopAfter.n > 3  # start + 2 sprawdzenia, potem koniec

    ebus_routes._daily_scan_loop(lambda: cfg, lambda: store, initial_delay=0, check_every=0, stop_event=StopAfter())
    assert calls == [ebus_routes.FULL_SCAN_SECONDS]  # drugie sprawdzenie: mniej niż doba od skanu
    data = EbusTopicCatalog(store).load()
    assert "ebusd/fha/FlowTemp" in data["topics"] and data["last_full_scan"]
