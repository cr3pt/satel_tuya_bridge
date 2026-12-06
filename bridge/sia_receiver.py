# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

"""Odbiornik (stacja monitorująca) protokołu SIA DC-09 - "SIA Alarm Systems".

Centrala alarmowa (np. Satel Integra z ETHM-1 Plus, format "SIA-IP") wysyła
zdarzenia po TCP lub UDP na wskazany port. Odbiornik sprawdza ramkę (CRC,
długość, numer konta), odszyfrowuje ją kluczem AES (tryb CBC, zerowy wektor IV
- tak definiuje to norma ANSI/SIA DC-09), weryfikuje znacznik czasu i
odpowiada:

- ``ACK`` - zdarzenie przyjęte (dla konta z kluczem odpowiedź jest szyfrowana),
- ``NAK`` - błędne CRC/długość, nieznane konto, zła ramka, nieaktualny
  znacznik czasu albo ramka niezaszyfrowana dla konta, które ma klucz,
- ``DUH`` - ramka poprawna, ale treść niezrozumiała (centrala nie ponawia).

Dlaczego własna implementacja zamiast pakietu ``pysiaalarm``: ta biblioteka
(3.2.2) dokleja klucz konta (``[K<klucz>]``) do odpowiedzi, gdy ramka ma
jakiekolwiek dane rozszerzone - także do odpowiedzi NIEZASZYFROWANEJ - oraz
przyjmuje niezaszyfrowane ramki dla konta, które ma klucz (podszycie się pod
centralę bez znajomości klucza). Tutaj obie sytuacje kończą się ``NAK``.
Szyfrowanie robi pakiet ``cryptography``, i tak już obecny w zależnościach.
"""
from __future__ import annotations

import asyncio
import binascii
import contextlib
import ipaddress
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

logger = logging.getLogger("bridge.sia")

HEALTH_KEY = "health:sia"
DEFAULT_PORT = 3910
DEFAULT_MAX_TIME_DRIFT = 60
PROTOCOLS = ("tcp", "udp", "both")
KEY_FORMATS = ("hex", "ascii")
TIMESTAMP_MODES = ("utc", "local", "off")
MAX_FRAME_LEN = 2048
MAX_TCP_BUFFER = 8192
TCP_IDLE_TIMEOUT = 120
MAX_TCP_CONNECTIONS = 16

# Opisy najczęstszych kodów SIA (SIA DC-03). Nieznany kod też jest przyjmowany
# (ACK) i zapisywany - opis jest tylko dla czytelności w panelu/powiadomieniach.
SIA_CODES: dict[str, str] = {
    "BA": "Alarm włamaniowy", "BR": "Koniec alarmu włamaniowego", "BH": "Koniec alarmu włamaniowego",
    "BB": "Wejście zablokowane", "BU": "Wejście odblokowane", "BT": "Awaria wejścia", "BJ": "Koniec awarii wejścia",
    "FA": "Alarm pożarowy", "FR": "Koniec alarmu pożarowego", "FH": "Koniec alarmu pożarowego",
    "FT": "Awaria czujki pożarowej", "FJ": "Koniec awarii czujki pożarowej",
    "PA": "Alarm napadowy", "PR": "Koniec alarmu napadowego", "PH": "Koniec alarmu napadowego",
    "HA": "Napad pod przymusem", "HR": "Koniec alarmu napadu pod przymusem", "HH": "Koniec alarmu napadu pod przymusem",
    "MA": "Alarm medyczny", "MR": "Koniec alarmu medycznego", "MH": "Koniec alarmu medycznego",
    "GA": "Alarm gazowy", "GR": "Koniec alarmu gazowego", "GH": "Koniec alarmu gazowego",
    "WA": "Alarm zalania", "WR": "Koniec alarmu zalania", "WH": "Koniec alarmu zalania",
    "KA": "Alarm temperaturowy", "KR": "Koniec alarmu temperaturowego", "KH": "Koniec alarmu temperaturowego",
    "QA": "Alarm pomocy", "QR": "Koniec alarmu pomocy",
    "UA": "Alarm nietypowy", "UR": "Koniec alarmu nietypowego",
    "SA": "Alarm tryskaczy", "SR": "Koniec alarmu tryskaczy",
    "ZA": "Alarm zamrożenia", "ZR": "Koniec alarmu zamrożenia",
    "TA": "Sabotaż", "TR": "Koniec sabotażu",
    "CL": "Uzbrojenie", "CG": "Uzbrojenie strefy", "CP": "Automatyczne uzbrojenie", "CQ": "Uzbrojenie zdalne",
    "CS": "Uzbrojenie przełącznikiem", "NL": "Uzbrojenie nocne / częściowe",
    "OP": "Rozbrojenie", "OG": "Rozbrojenie strefy", "OQ": "Rozbrojenie zdalne", "OS": "Rozbrojenie przełącznikiem",
    "CR": "Niedawne uzbrojenie", "OR": "Rozbrojenie po alarmie", "CI": "Nieudane uzbrojenie",
    "EA": "Wyjście/wejście naruszone", "JA": "Sabotaż klawiatury (zły kod)",
    "AT": "Awaria zasilania 230V", "AR": "Powrót zasilania 230V",
    "YT": "Awaria akumulatora", "YR": "Akumulator sprawny", "YM": "Brak akumulatora",
    "YP": "Awaria zasilacza", "YQ": "Zasilacz sprawny",
    "LT": "Awaria linii telefonicznej", "LR": "Linia telefoniczna sprawna",
    "YC": "Błąd komunikacji", "YK": "Komunikacja przywrócona", "YS": "Awaria komunikacji", "YX": "Wymagany serwis",
    "ET": "Awaria ekspandera", "ER": "Ekspander sprawny",
    "XT": "Awaria nadajnika (słaba bateria)", "XR": "Nadajnik sprawny", "XQ": "Zakłócenia radiowe",
    "RP": "Test okresowy", "RX": "Test ręczny", "RY": "Koniec testu", "RR": "Uruchomienie systemu",
    "RS": "Zdalne programowanie zakończone", "RB": "Początek zdalnego programowania",
    "LB": "Początek programowania lokalnego", "LX": "Koniec programowania lokalnego",
    "TS": "Początek testu", "TE": "Koniec testu",
    "JT": "Zmiana czasu", "JV": "Zmiana kodu użytkownika",
    "UX": "Nieznane zdarzenie", "YN": "Nieprawidłowe zdarzenie",
}

ALARM_CODES = frozenset({"BA", "FA", "PA", "HA", "MA", "GA", "WA", "KA", "QA", "UA", "SA", "ZA", "TA", "JA"})
RESTORE_CODES = frozenset({
    "BR", "BH", "FR", "FH", "PR", "PH", "HR", "HH", "MR", "MH", "GR", "GH", "WR", "WH",
    "KR", "KH", "QR", "UR", "SR", "ZR", "TR",
})

# Ademco Contact ID (komunikaty "ADM-CID") - opisy grup zdarzeń.
CID_EVENTS: dict[str, str] = {
    "100": "Alarm medyczny", "110": "Alarm pożarowy", "120": "Alarm napadowy", "121": "Napad pod przymusem",
    "122": "Napad cichy", "123": "Napad głośny", "130": "Alarm włamaniowy", "131": "Alarm obwodowy",
    "132": "Alarm wewnętrzny", "133": "Alarm 24h", "134": "Alarm wejścia/wyjścia", "137": "Sabotaż",
    "144": "Sabotaż czujki", "151": "Alarm gazowy", "154": "Alarm zalania", "158": "Wysoka temperatura",
    "159": "Niska temperatura", "301": "Awaria zasilania 230V", "302": "Słaby akumulator",
    "305": "Restart systemu", "309": "Awaria akumulatora", "350": "Awaria komunikacji",
    "373": "Awaria obwodu pożarowego", "383": "Sabotaż czujki", "384": "Słaba bateria nadajnika",
    "400": "Uzbrojenie/rozbrojenie", "401": "Uzbrojenie/rozbrojenie przez użytkownika",
    "403": "Automatyczne uzbrojenie/rozbrojenie", "407": "Zdalne uzbrojenie/rozbrojenie",
    "408": "Szybkie uzbrojenie", "441": "Uzbrojenie nocne", "461": "Zły kod", "570": "Blokada wejścia",
    "602": "Test okresowy", "601": "Test ręczny",
}


class SiaConfigError(ValueError):
    pass


# ---------------------------------------------------------------- konfiguracja

def parse_key(key: str, key_format: str = "hex") -> bytes:
    """Zamienia klucz z konfiguracji na bajty klucza AES (16/24/32 bajty).

    ``hex`` (domyślnie): 32/48/64 znaki szesnastkowe -> AES-128/192/256.
    ``ascii``: 16/24/32 znaki brane dosłownie jako bajty klucza (konwencja
    integracji "SIA Alarm Systems" w Home Assistant / pysiaalarm).
    """
    key = (key or "").strip()
    if key_format == "hex":
        cleaned = key.replace(" ", "").replace(":", "")
        if not re.fullmatch(r"[0-9A-Fa-f]*", cleaned):
            raise SiaConfigError("Klucz HEX może zawierać tylko znaki 0-9 i A-F")
        if len(cleaned) not in (32, 48, 64):
            raise SiaConfigError(
                f"Klucz HEX musi mieć 32, 48 albo 64 znaki (16/24/32 bajty, AES-128/192/256) - podano {len(cleaned)}"
            )
        return binascii.unhexlify(cleaned)
    if key_format == "ascii":
        if not key.isascii() or not key.isprintable():
            raise SiaConfigError("Klucz tekstowy może zawierać tylko drukowalne znaki ASCII")
        if len(key) not in (16, 24, 32):
            raise SiaConfigError(f"Klucz tekstowy musi mieć 16, 24 albo 32 znaki - podano {len(key)}")
        return key.encode("ascii")
    raise SiaConfigError(f"Nieznany format klucza: {key_format}")


def normalize_account(account: str) -> str:
    account = (account or "").strip().upper().lstrip("#")
    if not re.fullmatch(r"[0-9A-F]{3,16}", account):
        raise SiaConfigError("Numer konta (account) musi mieć 3-16 znaków szesnastkowych (0-9, A-F)")
    return account


def parse_allowed_hosts(value) -> list[str]:
    if isinstance(value, str):
        items = [v.strip() for v in re.split(r"[,\s]+", value) if v.strip()]
    else:
        items = [str(v).strip() for v in (value or []) if str(v).strip()]
    result = []
    for item in items:
        try:
            result.append(str(ipaddress.ip_network(item, strict=False)))
        except ValueError as exc:
            raise SiaConfigError(f"Nieprawidłowy adres/sieć w liście dozwolonych: {item}") from exc
    return result


def validate_form(form: dict, existing: dict) -> dict:
    """Waliduje dane z panelu i zwraca nową sekcję ``sia`` (bez pola enabled).

    Puste pole klucza = zostaw dotychczasowy (klucz nigdy nie wraca do
    przeglądarki); ``clear_key: true`` usuwa klucz (transmisja bez szyfrowania).
    Rzuca SiaConfigError z listą błędów w args[0].
    """
    errors: list[str] = []
    section = {k: v for k, v in (existing or {}).items() if k in ("enabled", "log_level")}

    try:
        raw_port = form.get("port")
        port = int(str(raw_port).strip()) if raw_port not in (None, "") else DEFAULT_PORT
        if not 1 <= port <= 65535:
            raise ValueError
        section["port"] = port
    except (TypeError, ValueError):
        errors.append("Port musi być liczbą 1-65535")

    protocol = (form.get("protocol") or "both").strip().lower()
    if protocol not in PROTOCOLS:
        errors.append("Protokół musi być jednym z: tcp, udp, both")
    section["protocol"] = protocol

    try:
        section["account"] = normalize_account(form.get("account") or "")
    except SiaConfigError as exc:
        errors.append(str(exc))

    key_format = (form.get("key_format") or existing.get("key_format") or "hex").strip().lower()
    if key_format not in KEY_FORMATS:
        errors.append("Format klucza musi być 'hex' albo 'ascii'")
        key_format = "hex"
    section["key_format"] = key_format

    new_key = (form.get("key") or "").strip()
    if form.get("clear_key"):
        section["key"] = ""
    elif new_key:
        try:
            parse_key(new_key, key_format)
            section["key"] = new_key.replace(" ", "").replace(":", "").upper() if key_format == "hex" else new_key
        except SiaConfigError as exc:
            errors.append(str(exc))
    else:
        old_key = existing.get("key") or ""
        if old_key:
            try:
                parse_key(old_key, key_format)
            except SiaConfigError as exc:
                errors.append(f"Zapisany klucz nie pasuje do wybranego formatu - wpisz go ponownie. {exc}")
        section["key"] = old_key

    timestamp_mode = (form.get("timestamp_mode") or "utc").strip().lower()
    if timestamp_mode not in TIMESTAMP_MODES:
        errors.append("Tryb znacznika czasu musi być jednym z: utc, local, off")
    section["timestamp_mode"] = timestamp_mode

    try:
        drift = int(form.get("max_time_drift_seconds") or DEFAULT_MAX_TIME_DRIFT)
        if not 5 <= drift <= 3600:
            raise ValueError
        section["max_time_drift_seconds"] = drift
    except (TypeError, ValueError):
        errors.append("Dopuszczalna różnica czasu musi być liczbą 5-3600 sekund")

    try:
        section["allowed_hosts"] = parse_allowed_hosts(form.get("allowed_hosts"))
    except SiaConfigError as exc:
        errors.append(str(exc))

    section["host"] = (form.get("host") or existing.get("host") or "0.0.0.0").strip()
    try:
        ipaddress.ip_address(section["host"])
    except ValueError:
        errors.append("Adres nasłuchu musi być adresem IP (np. 0.0.0.0)")
    section["notify_alarms"] = bool(form.get("notify_alarms", True))

    if errors:
        raise SiaConfigError(errors)
    return section


def config_error(cfg: dict) -> str | None:
    """Zwraca opis błędu, jeśli zapisanej sekcji nie da się uruchomić."""
    if not cfg.get("account"):
        return "Brak numeru konta (account)"
    try:
        normalize_account(cfg["account"])
        if cfg.get("key"):
            parse_key(cfg["key"], cfg.get("key_format", "hex"))
        parse_allowed_hosts(cfg.get("allowed_hosts"))
    except SiaConfigError as exc:
        return str(exc)
    return None


# ------------------------------------------------------------------ protokół

def crc16(data: bytes) -> int:
    """CRC-16/ARC (wielomian 0x8005 odbity, start 0) - suma kontrolna z DC-09."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _aes(key: bytes):
    return Cipher(algorithms.AES(key), modes.CBC(b"\x00" * 16))


def encrypt(key: bytes, text: str) -> str:
    """Szyfruje tekst, dopełniając go z przodu losowymi znakami (DC-09 6.4.4)."""
    data = text.encode("ascii")
    pad_len = 16 - len(data) % 16
    alphabet = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    pad = bytes(alphabet[b % len(alphabet)] for b in os.urandom(pad_len))
    enc = _aes(key).encryptor()
    return (enc.update(pad + data) + enc.finalize()).hex().upper()


def decrypt(key: bytes, hex_text: str) -> str:
    raw = bytes.fromhex(hex_text)
    if not raw or len(raw) % 16:
        raise ValueError("długość szyfrogramu nie jest wielokrotnością 16 bajtów")
    dec = _aes(key).decryptor()
    return (dec.update(raw) + dec.finalize()).decode("ascii")


def format_timestamp(when: datetime | None = None) -> str:
    when = when or datetime.now(timezone.utc)
    return when.strftime("_%H:%M:%S,%m-%d-%Y")


def frame(body: str) -> bytes:
    encoded = body.encode("ascii")
    return b"\n" + f"{crc16(encoded):04X}{len(encoded):04X}".encode("ascii") + encoded + b"\r"


_HEADER_RE = re.compile(
    r'^"(?P<enc>\*)?(?P<id>SIA-DCS|ADM-CID|NULL)"(?P<seq>\d{4})'
    r"(?:R(?P<rcvr>[0-9A-Fa-f]{1,6}))?L(?P<line>[0-9A-Fa-f]{1,6})"
    r"#(?P<acct>[0-9A-Fa-f]{3,16})\[(?P<rest>.*)$",
    re.S,
)
_TIMESTAMP_RE = re.compile(r"_(\d{2}:\d{2}:\d{2},\d{2}-\d{2}-\d{4})$")
_SIA_TOKEN_RE = re.compile(
    r"(?P<tag>ti|id|ri|pi)(?P<tagval>[0-9:]+)|(?P<code>[A-Z]{2})(?P<num>[0-9]*)(?:\^(?P<text>[^^]*)\^)?"
)
_CID_RE = re.compile(r"^(?P<q>[136])(?P<ev>\d{3}) ?(?P<part>[0-9A-F]{2}) ?(?P<zone>[0-9A-F]{3})")


@dataclass
class SiaResult:
    response: bytes | None
    events: list[dict] = field(default_factory=list)
    status: str = "ack"
    reason: str = ""


@dataclass
class SiaAccountCfg:
    account: str
    key: bytes | None
    timestamp_mode: str = "utc"
    max_time_drift_seconds: int = DEFAULT_MAX_TIME_DRIFT

    @classmethod
    def from_cfg(cls, cfg: dict) -> "SiaAccountCfg":
        return cls(
            account=normalize_account(cfg.get("account") or ""),
            key=parse_key(cfg["key"], cfg.get("key_format", "hex")) if cfg.get("key") else None,
            timestamp_mode=cfg.get("timestamp_mode", "utc"),
            max_time_drift_seconds=int(cfg.get("max_time_drift_seconds") or DEFAULT_MAX_TIME_DRIFT),
        )


def _nak() -> bytes:
    return frame(f'"NAK"0000R0L0A0[]{format_timestamp()}')


def _reply(kind: str, m: re.Match, account: SiaAccountCfg) -> bytes:
    rcvr = f"R{m['rcvr']}" if m["rcvr"] else ""
    head = f"{m['seq']}{rcvr}L{m['line']}#{m['acct']}["
    if account.key and kind == "ACK":
        return frame(f'"*{kind}"{head}' + encrypt(account.key, f"]{format_timestamp()}"))
    return frame(f'"{kind}"{head}]')


def _check_timestamp(ts_text: str | None, account: SiaAccountCfg, now: float) -> str | None:
    if account.timestamp_mode == "off":
        return None
    if not ts_text:
        return "brak znacznika czasu" if account.key else None
    try:
        naive = datetime.strptime(ts_text, "%H:%M:%S,%m-%d-%Y")
    except ValueError:
        return f"nieprawidłowy znacznik czasu {ts_text}"
    if account.timestamp_mode == "local":
        sent = naive.astimezone().timestamp()
    else:
        sent = naive.replace(tzinfo=timezone.utc).timestamp()
    drift = sent - now
    if abs(drift) > account.max_time_drift_seconds:
        return f"znacznik czasu {ts_text} różni się o {int(drift)} s od zegara serwera"
    return None


def _parse_sia_events(data: str) -> list[dict]:
    data = data[1:] if data[:1] in ("N", "O") else data
    events: list[dict] = []
    tags: dict[str, str] = {}
    for tok in _SIA_TOKEN_RE.finditer(data):
        if tok["tag"]:
            tags[tok["tag"]] = tok["tagval"]
            continue
        code = tok["code"]
        events.append({
            "code": code,
            "number": tok["num"] or "",
            "zone": tags.get("ri", ""),
            "user": tags.get("id", ""),
            "time": tags.get("ti", ""),
            "text": tok["text"] or "",
            "description": SIA_CODES.get(code, f"Kod SIA {code}"),
            "kind": "alarm" if code in ALARM_CODES else "restore" if code in RESTORE_CODES else "info",
        })
    return events


def _parse_cid_events(data: str) -> list[dict]:
    m = _CID_RE.match(data)
    if not m:
        return []
    qualifier, ev = m["q"], m["ev"]
    desc = CID_EVENTS.get(ev, f"Contact ID {ev}")
    is_alarm_group = ev[0] == "1"
    if qualifier == "3":
        desc += " - koniec" if is_alarm_group else " - przywrócenie"
    kind = "info"
    if is_alarm_group:
        kind = "alarm" if qualifier == "1" else "restore" if qualifier == "3" else "info"
    return [{
        "code": f"{qualifier}{ev}", "number": m["zone"], "zone": m["zone"], "partition": m["part"],
        "user": "", "time": "", "text": "", "description": desc, "kind": kind,
    }]


def process_frame(raw: bytes, accounts: dict[str, SiaAccountCfg], now: float | None = None) -> SiaResult:
    """Przetwarza jedną ramkę (bez znaków LF/CR) i zwraca odpowiedź + zdarzenia."""
    now = time.time() if now is None else now
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return SiaResult(_nak(), status="nak", reason="znaki spoza ASCII")
    if len(text) < 9:
        return SiaResult(_nak(), status="nak", reason="za krótka ramka")
    crc_text, len_text, body = text[:4], text[4:8], text[8:]
    try:
        if int(crc_text, 16) != crc16(body.encode("ascii")):
            return SiaResult(_nak(), status="nak", reason="błędne CRC")
        if int(len_text, 16) != len(body):
            return SiaResult(_nak(), status="nak", reason="błędna długość")
    except ValueError:
        return SiaResult(_nak(), status="nak", reason="błędny nagłówek CRC/długości")

    m = _HEADER_RE.match(body)
    if not m:
        return SiaResult(_nak(), status="nak", reason="nierozpoznany format ramki")
    acct = m["acct"].upper()
    account = accounts.get(acct)
    if account is None:
        return SiaResult(_nak(), status="nak", reason=f"nieznane konto {acct}")

    encrypted = bool(m["enc"])
    rest = m["rest"]
    if account.key and not encrypted:
        return SiaResult(_nak(), status="nak", reason=f"konto {acct} wymaga szyfrowania, a ramka jest jawna")
    if encrypted:
        if not account.key:
            return SiaResult(_nak(), status="nak", reason=f"ramka szyfrowana, a konto {acct} nie ma klucza")
        try:
            rest = decrypt(account.key, rest)
        except (ValueError, UnicodeDecodeError) as exc:
            return SiaResult(_nak(), status="nak", reason=f"nie udało się odszyfrować ({exc}) - sprawdź klucz")
        # Dopełnienie z przodu nie zawiera znaków '|', '[', ']'.
        cut = min((i for i in (rest.find("|"), rest.find("]")) if i >= 0), default=-1)
        if cut < 0:
            return SiaResult(_nak(), status="nak", reason="błędny klucz albo uszkodzona ramka")
        rest = rest[cut + 1:] if rest[cut] == "|" else rest[cut:]

    ts_match = _TIMESTAMP_RE.search(rest)
    ts_error = _check_timestamp(ts_match.group(1) if ts_match else None, account, now)
    if ts_error:
        return SiaResult(_nak(), status="nak", reason=ts_error)

    end = rest.find("]")
    if end < 0:
        return SiaResult(_reply("DUH", m, account), status="duh", reason="brak znaku ']' w danych")
    data = rest[:end]
    if "|" in data:
        data = data.split("|", 1)[1]
    elif data.startswith("#"):
        data = ""
    xdata = re.findall(r"\[([^\[\]]*)\]", rest[end + 1:])

    msg_id = m["id"]
    if msg_id == "NULL":
        events = []
    elif msg_id == "SIA-DCS":
        events = _parse_sia_events(data)
    else:
        events = _parse_cid_events(data)
    if msg_id != "NULL" and not events:
        return SiaResult(_reply("DUH", m, account), status="duh", reason=f"niezrozumiałe dane: {data!r}")

    common = {
        "account": acct, "message_type": msg_id, "sequence": m["seq"], "encrypted": encrypted,
        "panel_time": ts_match.group(1) if ts_match else "",
        "xdata": [x for x in xdata if not x.startswith("K")],
    }
    return SiaResult(_reply("ACK", m, account), [{**common, **e} for e in events], status="ack")


def iter_frames(buffer: bytearray) -> list[bytes]:
    """Wycina z bufora kompletne ramki LF...CR (zostawia niepełną końcówkę)."""
    frames = []
    while True:
        start = buffer.find(b"\n")
        if start < 0:
            buffer.clear()
            return frames
        if start:
            del buffer[:start]
        end = buffer.find(b"\r", 1)
        if end < 0:
            if len(buffer) > MAX_FRAME_LEN:
                buffer.clear()
            return frames
        chunk = bytes(buffer[1:end])
        del buffer[:end + 1]
        if chunk and len(chunk) <= MAX_FRAME_LEN:
            frames.append(chunk.strip(b"\n"))


# ------------------------------------------------------------------- serwer

EventCallback = Callable[[dict], Awaitable[None]]


class SiaReceiver:
    def __init__(self, cfg: dict, on_event: EventCallback, history=None):
        self.cfg = dict(cfg)
        self.on_event = on_event
        self.history = history
        account = SiaAccountCfg.from_cfg(cfg)
        self.accounts = {account.account: account}
        self.allowed = [ipaddress.ip_network(n) for n in parse_allowed_hosts(cfg.get("allowed_hosts"))]
        self.port = int(cfg.get("port") or DEFAULT_PORT)
        self.host = cfg.get("host") or "0.0.0.0"
        self.protocol = cfg.get("protocol") or "both"
        self._tcp_server: asyncio.base_events.Server | None = None
        self._udp_transport: asyncio.DatagramTransport | None = None
        self._tasks: set[asyncio.Task] = set()
        self._connections = 0
        self.stats = {"ack": 0, "nak": 0, "duh": 0, "rejected_host": 0}

    def _report(self, value: str) -> None:
        if self.history is None:
            return
        try:
            self.history.set_status(HEALTH_KEY, "system_health", value, label="sia")
        except Exception:
            logger.exception("Nie zapisano statusu odbiornika SIA")

    def host_allowed(self, ip: str) -> bool:
        if not self.allowed:
            return True
        try:
            addr = ipaddress.ip_address(ip.split("%", 1)[0])
        except ValueError:
            return False
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        return any(addr in net for net in self.allowed)

    def handle(self, raw: bytes, peer: str) -> bytes | None:
        result = process_frame(raw, self.accounts)
        self.stats[result.status] = self.stats.get(result.status, 0) + 1
        if result.status != "ack":
            logger.warning("SIA od %s: odpowiedź %s - %s", peer, result.status.upper(), result.reason)
        for event in result.events:
            event["remote"] = peer
            logger.info("SIA od %s: konto %s, %s %s (%s)", peer, event["account"], event["code"],
                        event["number"], event["description"])
            task = asyncio.get_running_loop().create_task(self._dispatch(event))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return result.response

    async def _dispatch(self, event: dict) -> None:
        try:
            await self.on_event(event)
        except Exception:
            logger.exception("Błąd obsługi zdarzenia SIA")

    async def _handle_tcp(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peername = writer.get_extra_info("peername") or ("?", 0)
        peer = str(peername[0])
        if not self.host_allowed(peer) or self._connections >= MAX_TCP_CONNECTIONS:
            self.stats["rejected_host"] += 1
            logger.warning("SIA: odrzucono połączenie TCP z %s", peer)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            return
        self._connections += 1
        buffer = bytearray()
        try:
            while True:
                try:
                    data = await asyncio.wait_for(reader.read(1024), timeout=TCP_IDLE_TIMEOUT)
                except (asyncio.TimeoutError, ConnectionError):
                    break
                if not data:
                    break
                buffer.extend(data)
                if len(buffer) > MAX_TCP_BUFFER:
                    buffer.clear()
                for chunk in iter_frames(buffer):
                    response = self.handle(chunk, peer)
                    if response:
                        writer.write(response)
                        await writer.drain()
        finally:
            self._connections -= 1
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    def _handle_datagram(self, data: bytes, addr) -> None:
        peer = str(addr[0])
        if not self.host_allowed(peer):
            self.stats["rejected_host"] += 1
            return
        buffer = bytearray(data[:MAX_TCP_BUFFER])
        if b"\r" not in buffer:
            buffer.extend(b"\r")
        if not buffer.startswith(b"\n"):
            buffer[:0] = b"\n"
        for chunk in iter_frames(buffer):
            response = self.handle(chunk, peer)
            if response and self._udp_transport is not None:
                self._udp_transport.sendto(response, addr)

    async def start(self) -> None:
        parts = []
        try:
            if self.protocol in ("tcp", "both"):
                self._tcp_server = await asyncio.start_server(self._handle_tcp, self.host, self.port)
                parts.append("TCP")
            if self.protocol in ("udp", "both"):
                receiver = self

                class _Udp(asyncio.DatagramProtocol):
                    def datagram_received(self, data, addr):
                        receiver._handle_datagram(data, addr)

                loop = asyncio.get_running_loop()
                self._udp_transport, _ = await loop.create_datagram_endpoint(
                    _Udp, local_addr=(self.host, self.port))
                parts.append("UDP")
        except OSError as exc:
            await self.stop(report=False)
            self._report(f"błąd: nie można otworzyć portu {self.port} ({exc.strerror or exc})")
            logger.error("SIA: nie można nasłuchiwać na porcie %s: %s", self.port, exc)
            raise
        self._report(f"połączono (nasłuch {'+'.join(parts)} :{self.port})")
        logger.info("Odbiornik SIA DC-09 nasłuchuje na %s:%s (%s), konto %s, %s",
                    self.host, self.port, "+".join(parts), next(iter(self.accounts)),
                    "szyfrowanie AES" if next(iter(self.accounts.values())).key else "BEZ szyfrowania")

    async def stop(self, report: bool = True) -> None:
        if self._tcp_server is not None:
            self._tcp_server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._tcp_server.wait_closed(), timeout=5)
            self._tcp_server = None
        if self._udp_transport is not None:
            self._udp_transport.close()
            self._udp_transport = None
        if report:
            self._report("wyłączono (wtyczka)")
