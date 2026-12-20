# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause

import os
import shutil
import socketserver
import subprocess
import tarfile
import threading
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "ebusd_collect.sh"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("ebusctl") is not None,
    reason="test używa bash /dev/tcp (bez ebusctl)",
)

RESPONSES = {
    "state": "signal acquired, 45 symbols/sec (197 max), 3 masters",
    "info": "version: ebusd 23.3.p20231119\nsignal: acquired\naddress 08: slave #25, scanned \"MF=Wolf;ID=BAI00\"",
    "scan result": "08;Wolf;BAI00;0204;9602",
    "find -a -F circuit,name,fields": "bai,FlowTemp,FlowTemp=45.5",
    "find -a -V": "bai FlowTemp temp=45.5 °C",
    "log": "main: notice\nnetwork: notice\nbus: notice\nupdate: notice\nother: notice",
    "grab": "done",
    "grab result all": "3008b5100100 / 0101 = 12",
    "grab result decode": "3008b5100100 / 0101 = 12",
    "raw": "done",
    "log bus info": "done",
    "log bus notice": "done",
}


class FakeEbusd(socketserver.StreamRequestHandler):
    commands: list[str] = []

    state_sequence: list[str] = []

    def handle(self):
        line = self.rfile.readline().decode().strip()
        FakeEbusd.commands.append(line)
        if line == "state" and FakeEbusd.state_sequence:
            body = FakeEbusd.state_sequence.pop(0) if len(FakeEbusd.state_sequence) > 1 else FakeEbusd.state_sequence[0]
        else:
            body = RESPONSES.get(line, "ERR: command not found")
        self.wfile.write((body + "\n\n").encode())


@pytest.fixture
def fake_ebusd():
    FakeEbusd.commands = []
    FakeEbusd.state_sequence = []
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FakeEbusd)
    server.daemon_threads = True
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def test_collect_creates_archive_and_restores_state(fake_ebusd, tmp_path):
    logfile = tmp_path / "ebusd.log"
    logfile.write_text("")
    out = tmp_path / "out"
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path))
    proc = subprocess.run(
        ["bash", str(SCRIPT), "-p", str(fake_ebusd), "-d", "2s", "-s", "0", "-l", str(logfile), "-o", str(out)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, env=env,
    )
    assert proc.returncode == 0, proc.stderr
    assert "starszy niż 26.1" in proc.stderr

    archives = list(out.glob("ebusd_collect_*.tar.gz"))
    assert len(archives) == 1
    with tarfile.open(archives[0]) as tar:
        names = {Path(n).name for n in tar.getnames()}
        prefix = archives[0].name.removesuffix(".tar.gz")
        info = tar.extractfile(f"{prefix}/info.txt").read().decode()
        grab = tar.extractfile(f"{prefix}/grab.txt").read().decode()
    for expected in ("info.txt", "scan.txt", "find.csv", "grab.txt", "grab_end.txt",
                     "grab_decode_end.txt", "markers.tsv", "meta.txt", "ebusd.log", "collect.log"):
        assert expected in names
    assert "ebusd 23.3" in info
    # pusty log ebusd i brak znaczników muszą być zgłoszone w podsumowaniu
    assert "PROBLEM: ebusd.log jest pusty" in proc.stderr
    assert "brak znaczników" in proc.stderr
    assert "3008b5100100" in grab

    # surowy ruch włączony i wyłączony, poziom logu przywrócony
    assert FakeEbusd.commands.count("raw") == 2
    assert "log bus info" in FakeEbusd.commands
    assert "log bus notice" in FakeEbusd.commands
    assert not (tmp_path / "ebusd_collect.current").exists()


def test_mark_appends_to_running_collection(tmp_path):
    run_dir = tmp_path / "ebusd_collect_x"
    run_dir.mkdir()
    (tmp_path / "ebusd_collect.current").write_text(str(run_dir))
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path))
    proc = subprocess.run(["bash", str(SCRIPT), "mark", "CWU 50->55"],
                          capture_output=True, text=True, timeout=10, env=env)
    assert proc.returncode == 0, proc.stderr
    assert "\tCWU 50->55" in (run_dir / "markers.tsv").read_text()


def test_unreachable_ebusd_fails(tmp_path):
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path))
    proc = subprocess.run(["bash", str(SCRIPT), "-p", "1", "-d", "1s", "-o", str(tmp_path)],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30, env=env)
    assert proc.returncode != 0
    assert "brak połączenia" in proc.stderr


def _run(port, tmp_path, *extra, duration="2s", env_extra=None):
    logfile = tmp_path / "ebusd.log"
    logfile.touch()
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path), **(env_extra or {}))
    return subprocess.run(
        ["bash", str(SCRIPT), "-p", str(port), "-d", duration, "-s", "0", "-r", "off",
         "-l", str(logfile), "-o", str(tmp_path / "out"), *extra],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, env=env,
    )


def test_no_signal_aborts_without_archive(fake_ebusd, tmp_path):
    FakeEbusd.state_sequence = ["no signal"]
    proc = _run(fake_ebusd, tmp_path)
    assert proc.returncode != 0
    assert "no signal" in proc.stderr and "--force" in proc.stderr
    assert not list((tmp_path / "out").glob("*.tar.gz"))


def test_no_signal_with_force_collects(fake_ebusd, tmp_path):
    FakeEbusd.state_sequence = ["no signal"]
    proc = _run(fake_ebusd, tmp_path, "--force")
    assert proc.returncode == 0, proc.stderr
    assert len(list((tmp_path / "out").glob("*.tar.gz"))) == 1


def test_signal_loss_during_collection_is_logged(fake_ebusd, tmp_path):
    FakeEbusd.state_sequence = ["signal acquired, 45 symbols/sec", "no signal"]
    proc = _run(fake_ebusd, tmp_path, duration="4s", env_extra={"EBUSD_COLLECT_SIGNAL_CHECK": "1"})
    assert proc.returncode == 0, proc.stderr
    assert "utrata sygnału" in proc.stderr
    assert "przerwy w sygnale" in proc.stderr
    archive = next((tmp_path / "out").glob("*.tar.gz"))
    with tarfile.open(archive) as tar:
        prefix = archive.name.removesuffix(".tar.gz")
        collect_log = tar.extractfile(f"{prefix}/collect.log").read().decode()
        signal = tar.extractfile(f"{prefix}/signal.tsv").read().decode()
    assert "utrata sygnału" in collect_log
    assert "nosignal" in signal


def test_mqtt_uses_given_broker(fake_ebusd, tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "mosquitto_sub"
    stub.write_text('#!/bin/sh\necho "2026-12-18T17:00:00+0100 ebusd/bai/FlowTemp 45.5 args: $*"\nexec sleep 30\n')
    stub.chmod(0o755)
    proc = _run(fake_ebusd, tmp_path, "-m", "192.168.1.50:1884", duration="1s",
                env_extra={"PATH": f"{bindir}:{os.environ['PATH']}"})
    assert proc.returncode == 0, proc.stderr
    assert "brokera 192.168.1.50:1884" in proc.stderr
    assert "mqtt.log bez wiadomości" not in proc.stderr
    archive = next((tmp_path / "out").glob("*.tar.gz"))
    with tarfile.open(archive) as tar:
        mqtt = tar.extractfile(f"{archive.name.removesuffix('.tar.gz')}/mqtt.log").read().decode()
    assert "-h 192.168.1.50 -p 1884 -t ebusd/#" in mqtt


@pytest.mark.skipif(bool(shutil.which("mosquitto_sub") or shutil.which("docker")), reason="wymaga braku klienta MQTT")
def test_mqtt_without_client_reports_error(fake_ebusd, tmp_path):
    proc = _run(fake_ebusd, tmp_path, "-m", "192.168.1.50")
    assert proc.returncode == 0, proc.stderr
    assert "BŁĄD: nie nagram MQTT z brokera 192.168.1.50:1883" in proc.stderr


def test_background_status_and_stop(fake_ebusd, tmp_path):
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path))
    logfile = tmp_path / "ebusd.log"
    logfile.touch()
    out = tmp_path / "out"
    start = subprocess.run(
        ["bash", str(SCRIPT), "-b", "-p", str(fake_ebusd), "-d", "1h", "-s", "0", "-r", "off",
         "-l", str(logfile), "-o", str(out)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30, env=env,
    )
    assert start.returncode == 0, start.stderr
    assert "Działa w tle" in start.stderr

    # drugie zbieranie naraz jest odrzucane
    again = subprocess.run(["bash", str(SCRIPT), "-p", str(fake_ebusd), "-d", "1s", "-o", str(out)],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30, env=env)
    assert again.returncode != 0 and "już trwa" in again.stderr

    status = subprocess.run(["bash", str(SCRIPT), "status"], capture_output=True, text=True, timeout=10, env=env)
    assert status.returncode == 0 and "Zbieranie trwa" in status.stderr

    stop = subprocess.run(["bash", str(SCRIPT), "stop"], capture_output=True, text=True, timeout=150, env=env)
    assert stop.returncode == 0, stop.stderr
    assert "Gotowe:" in stop.stderr
    assert len(list(out.glob("ebusd_collect_*.tar.gz"))) == 1
    assert len(list(out.glob("ebusd_collect_*.out"))) == 1


def test_background_start_error_is_reported(tmp_path):
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path))
    proc = subprocess.run(["bash", str(SCRIPT), "-b", "-p", "1", "-o", str(tmp_path / "out")],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30, env=env)
    assert proc.returncode != 0
    assert "brak połączenia" in proc.stderr and "nie wystartowało" in proc.stderr


def test_ctrl_c_during_interactive_wait_keeps_commands_intact(fake_ebusd, tmp_path):
    # Ctrl+C w trakcie "IFS= read" - polecenia końcowe nie mogą się skleić
    # ("find-a-F..." -> ERR: command not found).
    import pty
    import signal
    import time

    master, slave = pty.openpty()
    logfile = tmp_path / "ebusd.log"
    logfile.touch()
    out = tmp_path / "out"
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path))
    proc = subprocess.Popen(
        ["bash", str(SCRIPT), "-p", str(fake_ebusd), "-d", "1h", "-s", "0", "-r", "off",
         "-l", str(logfile), "-o", str(out)],
        stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
    )
    try:
        deadline = time.time() + 30
        while time.time() < deadline and not any(out.glob("*/collect.log")):
            time.sleep(0.2)
        collect_log = next(out.glob("*/collect.log"))
        while time.time() < deadline and "Zbieram do" not in collect_log.read_text():
            time.sleep(0.2)
        time.sleep(1)
        proc.send_signal(signal.SIGINT)
        _, err = proc.communicate(timeout=60)
    finally:
        os.close(master)
        os.close(slave)
        if proc.poll() is None:
            proc.kill()
    run_dir = collect_log.parent
    assert "bai,FlowTemp" in (run_dir / "find_end.csv").read_text(), err
    assert "3008b5100100" in (run_dir / "grab_end.txt").read_text(), err


def test_wrong_docker_container_name_fails_fast_with_hint(fake_ebusd, tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "docker"
    stub.write_text(
        '#!/bin/sh\n'
        'case "$1" in\n'
        '  inspect) echo "Error: No such container: $4" >&2; exit 1 ;;\n'
        '  ps) echo "satel_tuya_bridge-ebusd-1 (john30/ebusd)"; echo "mosquitto (eclipse-mosquitto:2)" ;;\n'
        'esac\n'
    )
    stub.chmod(0o755)
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path), PATH=f"{bindir}:{os.environ['PATH']}")
    proc = subprocess.run(["bash", str(SCRIPT), "-p", str(fake_ebusd), "-c", "ebusd", "-d", "1s",
                           "-o", str(tmp_path / "out")],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30, env=env)
    assert proc.returncode != 0
    assert "nie ma kontenera 'ebusd'" in proc.stderr
    assert "satel_tuya_bridge-ebusd-1 (john30/ebusd)" in proc.stderr
    assert not (tmp_path / "out").exists() or not list((tmp_path / "out").glob("*.tar.gz"))


@pytest.mark.skipif(os.access("/var/log/ebusd.log", os.R_OK), reason="lokalny /var/log/ebusd.log ma pierwszeństwo")
def test_docker_container_autodetected_by_image(fake_ebusd, tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "docker"
    stub.write_text(
        '#!/bin/sh\n'
        'case "$1" in\n'
        '  ps) echo "ebus john30/ebusd"; echo "mosquitto eclipse-mosquitto:2" ;;\n'
        '  inspect) [ "$4" = "ebus" ] ;;\n'
        '  logs) echo "2026-12-18 17:10:06 [bus notice] <aa >1008b5"; exec sleep 30 ;;\n'
        'esac\n'
    )
    stub.chmod(0o755)
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path), PATH=f"{bindir}:{os.environ['PATH']}")
    out = tmp_path / "out"
    proc = subprocess.run(["bash", str(SCRIPT), "-p", str(fake_ebusd), "-d", "1s", "-s", "0", "-o", str(out)],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, env=env)
    assert proc.returncode == 0, proc.stderr
    assert "Wykryto kontener ebusd: ebus" in proc.stderr
    assert "brak telegramów" not in proc.stderr
    archive = next(out.glob("*.tar.gz"))
    with tarfile.open(archive) as tar:
        log = tar.extractfile(f"{archive.name.removesuffix('.tar.gz')}/ebusd.log").read().decode()
    assert "<aa" in log


def test_background_start_not_failed_by_error_text_in_mqtt_payload(fake_ebusd, tmp_path):
    # Treść wiadomości ebusd ze słowem "error" nie może zatrzymać startu w tle.
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "mosquitto_sub"
    stub.write_text('#!/bin/sh\necho \'2026-12-20T06:23:30+0000 ebusd/scan.08 "error: ERR: argument value out of valid range"\'\n'
                    'echo \'2026-12-20T06:31:28+0000 ebusd/fha/FHA_status_a {\'\n'
                    'echo \'     "error": {"value": 0},\'\n'
                    'exec sleep 300\n')
    stub.chmod(0o755)
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path), PATH=f"{bindir}:{os.environ['PATH']}")
    logfile = tmp_path / "ebusd.log"
    logfile.touch()
    out = tmp_path / "out"
    start = subprocess.run(["bash", str(SCRIPT), "-b", "-p", str(fake_ebusd), "-d", "1h", "-s", "0", "-r", "off",
                            "-l", str(logfile), "-m", "127.0.0.1", "-o", str(out)],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, env=env)
    try:
        assert start.returncode == 0, start.stderr
        assert "Działa w tle" in start.stderr
        assert "klient MQTT zgłasza problem" not in start.stderr
    finally:
        subprocess.run(["bash", str(SCRIPT), "stop"], capture_output=True, text=True, timeout=150, env=env)


def test_stale_state_file_is_replaced(fake_ebusd, tmp_path):
    # Plik stanu po przerwanym zbieraniu (martwy PID) nie może blokować nowego.
    (tmp_path / "ebusd_collect.current").write_text(f"{tmp_path}/stary\n999999\n")
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path))
    logfile = tmp_path / "ebusd.log"
    logfile.touch()
    out = tmp_path / "out"
    start = subprocess.run(["bash", str(SCRIPT), "-b", "-p", str(fake_ebusd), "-d", "1h", "-s", "0", "-r", "off",
                            "-l", str(logfile), "-o", str(out)],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, env=env)
    try:
        assert start.returncode == 0, start.stderr
        status = subprocess.run(["bash", str(SCRIPT), "status"], capture_output=True, text=True, timeout=10, env=env)
        assert "Zbieranie trwa" in status.stderr and str(out) in status.stderr
    finally:
        subprocess.run(["bash", str(SCRIPT), "stop"], capture_output=True, text=True, timeout=150, env=env)


def test_mqtt_client_error_is_reported(fake_ebusd, tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "mosquitto_sub"
    stub.write_text('#!/bin/sh\necho "Error: Connection refused" >&2\nexit 1\n')
    stub.chmod(0o755)
    proc = _run(fake_ebusd, tmp_path, "-m", "192.168.1.50", duration="1s",
                env_extra={"PATH": f"{bindir}:{os.environ['PATH']}"})
    assert proc.returncode == 0, proc.stderr
    assert "klient MQTT zgłasza problem (zbieranie z ebusd trwa dalej): Error: Connection refused" in proc.stderr


def test_docker_container_restart_reenables_raw(fake_ebusd, tmp_path):
    # Restart kontenera ebusd w trakcie zbierania: odczyt logu wznawiany,
    # surowy ruch włączany ponownie, a na końcu wyłączany (raw x3).
    bindir = tmp_path / "bin"
    bindir.mkdir()
    counter = tmp_path / "logs_calls"
    stub = bindir / "docker"
    stub.write_text(
        '#!/bin/sh\n'
        'case "$1" in\n'
        '  ps) echo "ebus john30/ebusd" ;;\n'
        '  inspect) if [ "$2" = "-f" ]; then echo true; else [ "$4" = "ebus" ]; fi ;;\n'
        f'  logs) n=$(cat {counter} 2>/dev/null || echo 0); n=$((n+1)); echo $n > {counter}\n'
        '        if [ "$n" -eq 1 ]; then echo "[main notice] run 1"; sleep 8; exit 0; fi\n'
        '        echo "[bus notice] <aa >1008b5 run $n"\n'
        '        exec sleep 60 ;;\n'
        'esac\n'
    )
    stub.chmod(0o755)
    env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(tmp_path), PATH=f"{bindir}:{os.environ['PATH']}")
    out = tmp_path / "out"
    proc = subprocess.run(["bash", str(SCRIPT), "-p", str(fake_ebusd), "-d", "16s", "-s", "0", "-o", str(out)],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, env=env)
    assert proc.returncode == 0, proc.stderr
    assert FakeEbusd.commands.count("raw") == 3, FakeEbusd.commands
    assert "przerwany (restart ebusd?)" in proc.stderr
    assert "ponownie włączono surowy ruch" in proc.stderr
    archive = next(out.glob("*.tar.gz"))
    with tarfile.open(archive) as tar:
        prefix = archive.name.removesuffix(".tar.gz")
        log = tar.extractfile(f"{prefix}/ebusd.log").read().decode()
        names = tar.getnames()
    assert "run 1" in log and "run 2" in log
    assert not any(n.endswith(".raw_toggled") for n in names)


@pytest.mark.skipif(os.geteuid() != 0 or not shutil.which("setpriv"), reason="wymaga roota i setpriv")
def test_status_sees_collection_started_by_another_user():
    # Zbieranie przez sudo (proces roota), status bez sudo: kill -0 daje EPERM,
    # a proces żyje - nie wolno go uznać za martwy ani usunąć pliku stanu.
    import tempfile
    base = Path(tempfile.mkdtemp(prefix="ebusd_collect_test_"))  # tmp_path pytesta jest 0700
    try:
        base.chmod(0o777)
        state = base / "ebusd_collect.current"
        state.write_text(f"{base}/zbieranie\n1\n")
        state.chmod(0o644)
        script = base / "ebusd_collect.sh"
        shutil.copy(SCRIPT, script)
        script.chmod(0o755)
        env = dict(os.environ, EBUSD_COLLECT_STATE_DIR=str(base))
        as_nobody = ["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups", "bash", str(script)]
        status = subprocess.run(as_nobody + ["status"], capture_output=True, text=True, timeout=10, env=env, cwd=base)
        assert status.returncode == 0, status.stderr
        assert "Zbieranie trwa (PID 1)" in status.stderr
        assert "sudo" in status.stderr
        stop = subprocess.run(as_nobody + ["stop"], capture_output=True, text=True, timeout=10, env=env, cwd=base)
        assert stop.returncode != 0
        assert "sudo" in stop.stderr and "stop" in stop.stderr
        assert state.exists()
    finally:
        shutil.rmtree(base, ignore_errors=True)
