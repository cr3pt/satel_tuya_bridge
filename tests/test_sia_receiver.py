# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

import asyncio
import socket
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from bridge import plugin_lifecycle as pl
from bridge import sia_receiver as sia
from tests.test_plugin_routes import _basic_auth_header, client  # noqa: F401 - fixture

KEY_HEX = "00112233445566778899AABBCCDDEEFF"
KEY = bytes.fromhex(KEY_HEX)


def ts(offset: float = 0.0) -> str:
    return sia.format_timestamp(datetime.fromtimestamp(time.time() + offset, timezone.utc))


def panel_frame(body: str) -> bytes:
    """Ramka tak, jak wysyła ją centrala (bez LF/CR na brzegach)."""
    return sia.frame(body)[1:-1]


def encrypted_body(content: str, account: str = "1234", key: bytes = KEY, msg: str = "SIA-DCS") -> str:
    return f'"*{msg}"0007R1L0#{account}[' + sia.encrypt(key, content)


def accounts(key: bytes | None = KEY, mode: str = "utc", drift: int = 60) -> dict:
    return {"1234": sia.SiaAccountCfg("1234", key, timestamp_mode=mode, max_time_drift_seconds=drift)}


def parse_response(resp: bytes) -> str:
    assert resp.startswith(b"\n") and resp.endswith(b"\r")
    inner = resp[1:-1].decode()
    body = inner[8:]
    assert int(inner[:4], 16) == sia.crc16(body.encode())
    assert int(inner[4:8], 16) == len(body)
    return body


class TestProtocol:
    def test_crc16_arc_check_value(self):
        assert sia.crc16(b"123456789") == 0xBB3D

    def test_encrypt_decrypt_roundtrip_pads_with_allowed_chars(self):
        text = sia.decrypt(KEY, sia.encrypt(KEY, "|Nri1/BA01]_10:00:00,01-01-2026"))
        assert text.endswith("|Nri1/BA01]_10:00:00,01-01-2026")
        assert len(text) % 16 == 0
        pad = text[: text.index("|")]
        assert not set(pad) & set("|[]")

    def test_plain_event_for_keyless_account_is_acked(self):
        res = sia.process_frame(panel_frame('"SIA-DCS"0002R1L0#1234[#1234|Nri1/BA01]'), accounts(None))
        assert res.status == "ack"
        assert parse_response(res.response) == '"ACK"0002R1L0#1234[]'
        (event,) = res.events
        assert event["code"] == "BA" and event["number"] == "01" and event["zone"] == "1"
        assert event["kind"] == "alarm" and event["description"] == "Alarm włamaniowy"

    def test_encrypted_event_is_acked_with_encrypted_response(self):
        res = sia.process_frame(panel_frame(encrypted_body(f"|Nri2/CL005]{ts()}")), accounts())
        assert res.status == "ack", res.reason
        body = parse_response(res.response)
        assert body.startswith('"*ACK"0007R1L0#1234[')
        plain = sia.decrypt(KEY, body.split("[", 1)[1])
        assert "]_" in plain
        assert res.events[0]["code"] == "CL" and res.events[0]["encrypted"] is True

    def test_encrypted_event_with_account_inside_content(self):
        res = sia.process_frame(panel_frame(encrypted_body(f"|#1234|Nri1/FA03]{ts()}")), accounts())
        assert res.status == "ack" and res.events[0]["code"] == "FA"

    def test_multiple_codes_in_one_frame(self):
        res = sia.process_frame(panel_frame(encrypted_body(f"|Nri1/BA01/BA02]{ts()}")), accounts())
        assert [e["number"] for e in res.events] == ["01", "02"]

    def test_null_heartbeat_is_acked_without_events(self):
        res = sia.process_frame(panel_frame(encrypted_body(f"]{ts()}", msg="NULL")), accounts())
        assert res.status == "ack" and res.events == []

    def test_adm_cid_event(self):
        res = sia.process_frame(panel_frame(encrypted_body(f"|#1234|1130 01 015]{ts()}", msg="ADM-CID")), accounts())
        (event,) = res.events
        assert event["kind"] == "alarm" and event["zone"] == "015" and event["partition"] == "01"
        res = sia.process_frame(panel_frame(encrypted_body(f"|3130 01 015]{ts()}", msg="ADM-CID")), accounts())
        assert res.events[0]["kind"] == "restore"

    @pytest.mark.parametrize("mutate,reason", [
        (lambda f: b"0000" + f[4:], "CRC"),
        (lambda f: f[:4] + b"0FFF" + f[8:], ""),
    ])
    def test_damaged_frame_is_nakked(self, mutate, reason):
        raw = panel_frame(encrypted_body(f"|Nri1/BA01]{ts()}"))
        res = sia.process_frame(mutate(raw), accounts())
        assert res.status == "nak" and reason in res.reason
        assert parse_response(res.response).startswith('"NAK"0000R0L0A0[]_')
        assert res.events == []

    def test_unknown_account_is_nakked(self):
        res = sia.process_frame(panel_frame(encrypted_body(f"|Nri1/BA01]{ts()}", account="9999")), accounts())
        assert res.status == "nak" and "9999" in res.reason

    def test_plain_frame_for_keyed_account_is_rejected(self):
        res = sia.process_frame(panel_frame('"SIA-DCS"0002R1L0#1234[#1234|Nri1/BA01]'), accounts())
        assert res.status == "nak" and "szyfrowania" in res.reason
        assert res.events == []

    def test_wrong_key_is_nakked(self):
        wrong = bytes(16)
        res = sia.process_frame(panel_frame(encrypted_body(f"|Nri1/BA01]{ts()}", key=wrong)), accounts())
        assert res.status == "nak"

    def test_stale_timestamp_is_nakked_unless_check_disabled(self):
        body = encrypted_body(f"|Nri1/BA01]{ts(-600)}")
        assert sia.process_frame(panel_frame(body), accounts()).status == "nak"
        assert sia.process_frame(panel_frame(body), accounts(mode="off")).status == "ack"
        assert sia.process_frame(panel_frame(body), accounts(drift=900)).status == "ack"

    def test_encrypted_frame_without_timestamp_is_nakked(self):
        res = sia.process_frame(panel_frame(encrypted_body("|Nri1/BA01]")), accounts())
        assert res.status == "nak" and "znacznika" in res.reason

    def test_unparseable_content_gets_duh(self):
        res = sia.process_frame(panel_frame(encrypted_body(f"|nonsense]{ts()}")), accounts())
        assert res.status == "duh"
        assert parse_response(res.response) == '"DUH"0007R1L0#1234[]'

    def test_key_is_never_echoed_in_response(self):
        res = sia.process_frame(panel_frame(f'"SIA-DCS"0002R1L0#1234[#1234|Nri1/BA01][Kxx][Mtext]'), accounts(None))
        assert res.status == "ack"
        assert KEY_HEX.encode() not in res.response
        assert res.events[0]["xdata"] == ["Mtext"]
        res = sia.process_frame(panel_frame(encrypted_body(f"|Nri1/BA01][Kxx]{ts()}")), accounts())
        assert KEY_HEX.encode() not in res.response and KEY not in res.response

    def test_iter_frames_splits_joins_and_drops_garbage(self):
        one = sia.frame('"NULL"0001L0#1234[]')
        buf = bytearray(b"junk" + one + one[:10])
        assert sia.iter_frames(buf) == [one[1:-1]]
        buf.extend(one[10:])
        assert sia.iter_frames(buf) == [one[1:-1]]
        assert buf == bytearray()


class TestConfig:
    @pytest.mark.parametrize("length", [32, 48, 64])
    def test_hex_keys_of_16_24_32_bytes_are_valid(self, length):
        assert len(sia.parse_key("A" * length)) == length // 2

    @pytest.mark.parametrize("key", ["A" * 31, "A" * 16, "G" * 32, "A" * 66])
    def test_bad_hex_keys_are_rejected(self, key):
        with pytest.raises(sia.SiaConfigError):
            sia.parse_key(key)

    def test_ascii_key_format(self):
        assert sia.parse_key("0123456789abcdef", "ascii") == b"0123456789abcdef"
        with pytest.raises(sia.SiaConfigError):
            sia.parse_key("short", "ascii")

    def test_validate_form_defaults_and_normalization(self):
        section = sia.validate_form({"account": "#ab12", "key": "00112233 44556677 8899aabb ccddeeff"}, {})
        assert section["port"] == 3910 and section["protocol"] == "both"
        assert section["account"] == "AB12"
        assert section["key"] == KEY_HEX
        assert section["allowed_hosts"] == []

    def test_validate_form_keeps_and_clears_key(self):
        existing = {"enabled": True, "account": "1234", "key": KEY_HEX, "key_format": "hex"}
        assert sia.validate_form({"account": "1234"}, existing)["key"] == KEY_HEX
        assert sia.validate_form({"account": "1234", "clear_key": True}, existing)["key"] == ""
        assert sia.validate_form({"account": "1234"}, existing)["enabled"] is True

    def test_validate_form_collects_errors(self):
        with pytest.raises(sia.SiaConfigError) as exc:
            sia.validate_form({"port": "70000", "account": "x", "key": "123", "allowed_hosts": "nie-ip",
                               "protocol": "sctp"}, {})
        errors = exc.value.args[0]
        assert len(errors) == 5

    def test_allowed_hosts_accepts_ips_and_networks(self):
        assert sia.parse_allowed_hosts("192.168.1.20, 10.0.0.0/8") == ["192.168.1.20/32", "10.0.0.0/8"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def receiver_cfg(**overrides) -> dict:
    cfg = {"enabled": True, "port": free_port(), "protocol": "both", "host": "127.0.0.1",
           "account": "1234", "key": KEY_HEX, "key_format": "hex"}
    cfg.update(overrides)
    return cfg


class FakeHistory:
    def __init__(self):
        self.statuses = {}

    def set_status(self, key, category, value, label=None):
        self.statuses[key] = value


class TestServer:
    async def test_tcp_and_udp_end_to_end(self):
        events = []

        async def on_event(event):
            events.append(event)

        history = FakeHistory()
        cfg = receiver_cfg()
        receiver = sia.SiaReceiver(cfg, on_event, history=history)
        await receiver.start()
        try:
            assert history.statuses[sia.HEALTH_KEY].startswith("połączono (nasłuch TCP+UDP")
            reader, writer = await asyncio.open_connection("127.0.0.1", cfg["port"])
            writer.write(sia.frame(encrypted_body(f"|Nri1/BA01]{ts()}")))
            await writer.drain()
            resp = await asyncio.wait_for(reader.readuntil(b"\r"), 5)
            assert parse_response(resp).startswith('"*ACK"')
            writer.close()

            loop = asyncio.get_running_loop()
            got = loop.create_future()

            class Client(asyncio.DatagramProtocol):
                def datagram_received(self, data, addr):
                    got.set_result(data)

            transport, _ = await loop.create_datagram_endpoint(Client, remote_addr=("127.0.0.1", cfg["port"]))
            transport.sendto(sia.frame(encrypted_body(f"|Nri3/OP002]{ts()}")))
            resp = await asyncio.wait_for(got, 5)
            transport.close()
            assert parse_response(resp).startswith('"*ACK"')
            for _ in range(50):
                if len(events) == 2:
                    break
                await asyncio.sleep(0.02)
            assert [e["code"] for e in events] == ["BA", "OP"]
            assert events[0]["remote"] == "127.0.0.1"
        finally:
            await receiver.stop()
        assert history.statuses[sia.HEALTH_KEY] == "wyłączono (wtyczka)"

    async def test_disallowed_host_is_dropped_without_response(self):
        cfg = receiver_cfg(protocol="tcp", allowed_hosts=["10.0.0.0/8"])

        async def on_event(event):
            raise AssertionError("nie powinno dotrzeć")

        receiver = sia.SiaReceiver(cfg, on_event)
        await receiver.start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", cfg["port"])
            writer.write(sia.frame(encrypted_body(f"|Nri1/BA01]{ts()}")))
            try:
                assert await asyncio.wait_for(reader.read(), 5) == b""
            except ConnectionResetError:
                pass  # serwer zamknął gniazdo z nieprzeczytanymi danymi - też odrzucenie
            assert receiver.stats["rejected_host"] == 1
        finally:
            await receiver.stop()

    async def test_port_in_use_reports_error(self):
        cfg = receiver_cfg(protocol="tcp")
        blocker = await asyncio.start_server(lambda r, w: None, "127.0.0.1", cfg["port"])
        history = FakeHistory()
        try:
            with pytest.raises(OSError):
                await sia.SiaReceiver(cfg, None, history=history).start()
            assert history.statuses[sia.HEALTH_KEY].startswith("błąd:")
        finally:
            blocker.close()
            await blocker.wait_closed()


class TestLifecycle:
    def engine(self):
        async def on_event(event):
            pass
        return SimpleNamespace(history=FakeHistory(), _on_sia_event=on_event, sia_receiver=None)

    async def test_start_restart_unchanged_stop(self):
        engine = self.engine()
        cfg = receiver_cfg(protocol="tcp")
        assert await pl.sync_sia(engine, SimpleNamespace(raw={"sia": cfg})) == "started"
        first = engine.sia_receiver
        assert await pl.sync_sia(engine, SimpleNamespace(raw={"sia": {**cfg, "notify_alarms": False}})) == "unchanged"
        assert engine.sia_receiver is first
        cfg2 = {**cfg, "port": free_port()}
        assert await pl.sync_sia(engine, SimpleNamespace(raw={"sia": cfg2})) == "restarted"
        assert engine.sia_receiver is not first and engine.sia_receiver.port == cfg2["port"]
        assert await pl.sync_sia(engine, SimpleNamespace(raw={"sia": {**cfg2, "enabled": False}})) == "stopped"
        assert engine.sia_receiver is None
        assert engine.history.statuses[sia.HEALTH_KEY] == "wyłączono (wtyczka)"

    async def test_invalid_config_does_not_start(self):
        engine = self.engine()
        result = await pl.sync_sia(engine, SimpleNamespace(raw={"sia": receiver_cfg(key="123")}))
        assert result == "error" and engine.sia_receiver is None
        assert engine.history.statuses[sia.HEALTH_KEY].startswith("błąd")


class TestRulesEngineHandler:
    async def test_alarm_event_is_logged_and_notified(self):
        from bridge.rules_engine import RulesEngine

        written, statuses, sent = [], {}, []
        history = SimpleNamespace(
            write_event=lambda *a, **k: written.append((a, k)),
            set_status=lambda key, cat, value, label=None: statuses.__setitem__(key, value),
        )

        async def send(title, message, priority="default"):
            sent.append((title, priority))

        engine = SimpleNamespace(history=history, config=SimpleNamespace(raw={"sia": {"notify_alarms": True}}),
                                 notifier=SimpleNamespace(enabled=True, send=send))
        event = {"account": "1234", "code": "BA", "number": "01", "zone": "1",
                 "description": "Alarm włamaniowy", "kind": "alarm"}
        await RulesEngine._on_sia_event(engine, event)
        assert written[0][0][0] == "sia" and written[0][1]["source"] == "1234"
        assert statuses["sia:1234:last"].startswith("BA Alarm włamaniowy")
        assert sent == [("🚨 SIA: Alarm włamaniowy", "urgent")]

        engine.config.raw["sia"]["notify_alarms"] = False
        await RulesEngine._on_sia_event(engine, event)
        assert len(sent) == 1


class TestRoutes:
    async def test_config_requires_auth_and_masks_key(self, client):  # noqa: F811
        assert (await client.post("/api/plugins/sia/config", json={"account": "1234"})).status_code == 401
        resp = await client.post("/api/plugins/sia/config", json={"port": 3910, "account": "1234", "key": KEY_HEX},
                                 headers=_basic_auth_header("test_haslo_123"))
        assert resp.status_code == 200, await resp.get_json()
        data = await (await client.get("/api/plugins/sia/config", headers=_basic_auth_header("test_haslo_123"))).get_json()
        assert data["account"] == "1234" and data["port"] == 3910 and data["key_set"] is True
        assert "key" not in data and KEY_HEX not in str(data)

    async def test_invalid_key_length_is_rejected(self, client):  # noqa: F811
        resp = await client.post("/api/plugins/sia/config", json={"account": "1234", "key": "ABCD"},
                                 headers=_basic_auth_header("test_haslo_123"))
        assert resp.status_code == 400
        details = (await resp.get_json())["details"]
        assert any("32, 48 albo 64" in d for d in details)

    async def test_enable_requires_config_and_page_renders(self, client):  # noqa: F811
        auth = _basic_auth_header("test_haslo_123")
        resp = await client.post("/api/plugins/sia/settings", json={"enabled": True}, headers=auth)
        assert resp.status_code == 400
        await client.post("/api/plugins/sia/config", json={"account": "1234", "key": KEY_HEX}, headers=auth)
        resp = await client.post("/api/plugins/sia/settings", json={"enabled": True}, headers=auth)
        assert resp.status_code == 200
        page = await client.get("/plugins/sia", headers=auth)
        assert page.status_code == 200 and "SIA DC-09" in (await page.get_data(as_text=True))
        status = await (await client.get("/api/plugins/sia/status", headers=auth)).get_json()
        assert status["events"] == []
