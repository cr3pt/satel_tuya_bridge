#!/usr/bin/env bash
# Copyright (c) 2026 cr3pt. BSD-3-Clause with Commons Clause (no selling). See LICENSE.
# SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause
#
# Zbiera dane z działającego ebusd (stan, wynik skanu, znane i nieznane
# komunikaty, surowy ruch z magistrali) przez zadany czas i pakuje je do
# jednego archiwum .tar.gz. Instrukcja: tools/EBUSD_COLLECT.md
#
#   tools/ebusd_collect.sh [opcje]          - zbieranie
#   tools/ebusd_collect.sh -b [opcje]       - zbieranie w tle (można się wylogować)
#   tools/ebusd_collect.sh mark "tekst"     - znacznik zdarzenia (z innego terminala)
#   tools/ebusd_collect.sh status | stop    - stan / zakończenie zbierania w tle

set -u
set -o pipefail

VERSION_MIN_RECOMMENDED="26.1"

HOST="127.0.0.1"
PORT="8888"
DURATION="24h"
OUT_BASE="."
LOGFILE=""
DOCKER_CONTAINER=""
JOURNAL_UNIT=""
RAW_MODE="messages"   # messages | bytes | off
SNAPSHOT_EVERY="15m"
MQTT_HOST=""
MQTT_PORT="1883"
MQTT_PREFIX="ebusd"
CMD_TIMEOUT=30
# Nie w XDG_RUNTIME_DIR: systemd usuwa go po wylogowaniu, a zbieranie w tle trwa dalej.
STATE_FILE="${EBUSD_COLLECT_STATE_DIR:-/tmp}/ebusd_collect.current"
BACKGROUND=0
MQTT_IMAGE="eclipse-mosquitto:2"
MQTT_CONTAINER=""
FORCE=0
SIGNAL_CHECK_S="${EBUSD_COLLECT_SIGNAL_CHECK:-60}"
COLLECT_LOG=""

usage() {
  cat <<'EOF'
Użycie: tools/ebusd_collect.sh [opcje]
        tools/ebusd_collect.sh mark "co zmieniłeś na panelu"
        tools/ebusd_collect.sh status | stop

Opcje:
  -H, --host HOST         host ebusd (domyślnie 127.0.0.1)
  -p, --port PORT         port poleceń ebusd (domyślnie 8888)
  -d, --duration CZAS     czas zbierania: 90s, 30m, 6h, 2d (domyślnie 24h)
  -o, --out KATALOG       gdzie zapisać wyniki (domyślnie bieżący katalog)
  -l, --logfile PLIK      plik logu ebusd (domyślnie /var/log/ebusd.log, jeśli jest)
  -c, --docker KONTENER   log ebusd z kontenera Docker (NAZWA kontenera; bez -c
                          wykrywany sam, jeśli działa jeden kontener z obrazu ebusd)
  -j, --journal JEDNOSTKA log ebusd z journald (np. ebusd)
  -r, --raw TRYB          surowy ruch: messages (domyślnie), bytes (każdy bajt,
                          bardzo duży log - tylko na krótko) albo off
  -s, --snapshot CZAS     co ile zrzucać wartości i nieznane komunikaty (domyślnie 15m, 0 = wyłącz)
  -m, --mqtt HOST[:PORT]  dodatkowo nagrywaj tematy MQTT ebusd (mosquitto_sub albo Docker)
      --mqtt-prefix P     prefiks tematów ebusd w MQTT (domyślnie ebusd)
  -b, --background        uruchom w tle i wróć do konsoli (sesję SSH można zamknąć)
  -f, --force             zbieraj mimo braku sygnału z magistrali (no signal)
  -h, --help              ta pomoc

W trakcie zbierania wpisz w terminalu notatkę i naciśnij Enter, żeby dodać
znacznik czasu (np. "CWU 50->55"). Z innego terminala: ./ebusd_collect.sh mark "tekst".
Ctrl+C kończy wcześniej - archiwum i tak zostanie utworzone.
W tle: status pokazuje postęp, stop kończy i pakuje archiwum.
Uruchomione przez sudo - mark/status/stop też wywołuj przez sudo.
EOF
}

log() {
  local line
  line="$(printf '[%s] %s' "$(date '+%Y-%m-%d %H:%M:%S')" "$*")"
  printf '%s\n' "$line" >&2
  [[ -n "$COLLECT_LOG" ]] && printf '%s\n' "$line" >>"$COLLECT_LOG"
  return 0
}
die() { log "BŁĄD: $*"; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

to_seconds() {
  local v="$1" n unit
  [[ "$v" =~ ^([0-9]+)([smhd]?)$ ]] || return 1
  n="${BASH_REMATCH[1]}"; unit="${BASH_REMATCH[2]}"
  case "$unit" in
    ""|s) echo "$n" ;;
    m) echo $((n * 60)) ;;
    h) echo $((n * 3600)) ;;
    d) echo $((n * 86400)) ;;
  esac
}

add_marker() {
  local dir="$1"; shift
  printf '%s\t%s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" >>"$dir/markers.tsv"
}

# Czy proces żyje - także cudzy (np. zbieranie przez sudo, a status bez sudo):
# kill -0 na procesie roota zwraca "Operation not permitted", więc dopytujemy /proc i ps.
pid_alive() {
  kill -0 "$1" 2>/dev/null && return 0
  [[ -d "/proc/$1" ]] && return 0
  ps -p "$1" >/dev/null 2>&1
}

# Czy proces należy do innego użytkownika (wtedy podpowiadamy sudo).
pid_foreign() {
  pid_alive "$1" && ! kill -0 "$1" 2>/dev/null
}

# Plik stanu: linia 1 - katalog zbierania, linia 2 - PID procesu.
running_pid() {
  local pid
  [[ -r "$STATE_FILE" ]] || return 1
  pid="$(sed -n 2p "$STATE_FILE")"
  [[ "$pid" =~ ^[0-9]+$ ]] && pid_alive "$pid" && echo "$pid"
}

# --- podkomendy mark / status / stop ----------------------------------------
case "${1:-}" in
  mark)
    shift
    [[ $# -gt 0 ]] || die "podaj treść znacznika, np. mark \"CWU 50->55\""
    [[ -r "$STATE_FILE" ]] || die "nie widzę trwającego zbierania ($STATE_FILE)"
    dir="$(sed -n 1p "$STATE_FILE")"
    [[ -d "$dir" ]] || die "katalog zbierania $dir nie istnieje"
    add_marker "$dir" "$*" 2>/dev/null || die "nie mogę zapisać do $dir/markers.tsv (zbieranie przez sudo? użyj sudo)"
    log "Znacznik zapisany w $dir/markers.tsv"
    exit 0 ;;
  status)
    [[ -r "$STATE_FILE" ]] || { log "Nie trwa żadne zbieranie."; exit 1; }
    dir="$(sed -n 1p "$STATE_FILE")"
    if pid="$(running_pid)"; then
      log "Zbieranie trwa (PID $pid), katalog: $dir"
      pid_foreign "$pid" && log "Proces należy do innego użytkownika (start przez sudo) - zatrzymanie: sudo $0 stop"
      [[ -f "$dir/meta.txt" ]] && grep -E '^(start|czas):' "$dir/meta.txt" >&2
      [[ -f "$dir/ebusd.log" ]] && log "ebusd.log: $(du -h "$dir/ebusd.log" | cut -f1)"
      log "Znaczniki: $(wc -l <"$dir/markers.tsv" 2>/dev/null || echo 0)"
      [[ -f "$dir/collect.log" ]] && { log "Ostatnie wpisy collect.log:"; tail -n 5 "$dir/collect.log" >&2; }
      exit 0
    fi
    log "Proces zbierania nie działa (plik stanu został po przerwanym zbieraniu): $dir"
    exit 1 ;;
  stop)
    pid="$(running_pid)" || die "nie trwa żadne zbieranie w tle"
    dir="$(sed -n 1p "$STATE_FILE")"
    kill -TERM "$pid" 2>/dev/null || die "nie mogę zatrzymać PID $pid - zbieranie uruchomiono przez sudo, użyj: sudo $0 stop"
    log "Kończę zbieranie (PID $pid), pakowanie może potrwać chwilę..."
    for _ in $(seq 1 120); do pid_alive "$pid" || break; sleep 1; done
    if pid_alive "$pid"; then die "proces $pid wciąż działa - sprawdź $dir/collect.log"; fi
    [[ -f "$dir.tar.gz" ]] && log "Gotowe: $dir.tar.gz" || log "Brak archiwum - sprawdź $dir/collect.log"
    exit 0 ;;
esac

# --- argumenty --------------------------------------------------------------
ORIG_ARGS=("$@")
while [[ $# -gt 0 ]]; do
  case "$1" in
    -H|--host) HOST="${2:?}"; shift 2 ;;
    -p|--port) PORT="${2:?}"; shift 2 ;;
    -d|--duration) DURATION="${2:?}"; shift 2 ;;
    -o|--out) OUT_BASE="${2:?}"; shift 2 ;;
    -l|--logfile) LOGFILE="${2:?}"; shift 2 ;;
    -c|--docker) DOCKER_CONTAINER="${2:?}"; shift 2 ;;
    -j|--journal) JOURNAL_UNIT="${2:?}"; shift 2 ;;
    -r|--raw) RAW_MODE="${2:?}"; shift 2 ;;
    -s|--snapshot) SNAPSHOT_EVERY="${2:?}"; shift 2 ;;
    -m|--mqtt) MQTT_HOST="${2:?}"; shift 2 ;;
    --mqtt-prefix) MQTT_PREFIX="${2:?}"; shift 2 ;;
    -f|--force) FORCE=1; shift ;;
    -b|--background) BACKGROUND=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "nieznana opcja: $1" ;;
  esac
done

DURATION_S="$(to_seconds "$DURATION")" || die "zły format czasu: $DURATION"
SNAPSHOT_S="$(to_seconds "$SNAPSHOT_EVERY")" || die "zły format czasu: $SNAPSHOT_EVERY"
[[ "$PORT" =~ ^[0-9]+$ ]] || die "zły port: $PORT"
case "$RAW_MODE" in messages|bytes|off) ;; *) die "--raw: messages, bytes albo off" ;; esac
if [[ "$MQTT_HOST" == *:* ]]; then MQTT_PORT="${MQTT_HOST##*:}"; MQTT_HOST="${MQTT_HOST%:*}"; fi

# Bez -c/-l/-j i bez /var/log/ebusd.log: jeśli działa dokładnie jeden
# kontener z obrazu ebusd, bierzemy log z niego (np. kontener "ebus").
if [[ -z "$LOGFILE$DOCKER_CONTAINER$JOURNAL_UNIT" && ! -r /var/log/ebusd.log ]] && have docker; then
  mapfile -t found < <(docker ps --format '{{.Names}} {{.Image}}' 2>/dev/null | awk '$2 ~ /ebusd/ {print $1}')
  if [[ ${#found[@]} -eq 1 ]]; then
    DOCKER_CONTAINER="${found[0]}"
    log "Wykryto kontener ebusd: $DOCKER_CONTAINER"
  elif [[ ${#found[@]} -gt 1 ]]; then
    die "kilka kontenerów ebusd (${found[*]}) - wskaż jeden przez -c"
  fi
fi

# Zła nazwa kontenera dawała pusty log dopiero w podsumowaniu po dobie.
if [[ -n "$DOCKER_CONTAINER" ]]; then
  have docker || die "brak polecenia docker"
  if ! docker inspect --type container "$DOCKER_CONTAINER" >/dev/null 2>&1; then
    hint="$(docker ps --format '{{.Names}} ({{.Image}})' 2>/dev/null | grep -i ebus | tr '\n' ' ')"
    die "nie ma kontenera '$DOCKER_CONTAINER' (-c podaje NAZWĘ kontenera, nie obrazu).${hint:+ Kontenery z ebusd: $hint}"
  fi
fi

# Plik stanu po starym zbieraniu (np. bez sudo) blokował zapis: w /tmp
# (sticky + fs.protected_regular) nawet root nie nadpisze cudzego pliku.
# Zapis przez plik tymczasowy + mv działa; martwy plik stanu usuwamy.
write_state() {
  local tmp
  tmp="$(mktemp "${STATE_FILE}.XXXXXX")" || return 1
  printf '%s\n%s\n' "$1" "$2" >"$tmp" && chmod 644 "$tmp" && mv -f "$tmp" "$STATE_FILE" || { rm -f "$tmp"; return 1; }
}
if [[ -e "$STATE_FILE" ]] && ! running_pid >/dev/null; then
  rm -f "$STATE_FILE" 2>/dev/null || mv -f "$STATE_FILE" "$STATE_FILE.old.$$" 2>/dev/null
fi
if [[ -e "$STATE_FILE" ]] && ! running_pid >/dev/null; then
  die "nie mogę usunąć starego pliku stanu $STATE_FILE (należy do innego użytkownika) - usuń go: sudo rm $STATE_FILE"
fi

if pid="$(running_pid)"; then
  die "zbieranie już trwa (PID $pid, $(sed -n 1p "$STATE_FILE")) - najpierw: $0 stop"
fi

# --- start w tle ------------------------------------------------------------
# Uruchamia ten sam skrypt bez -b w osobnej sesji (setsid + nohup), więc
# zamknięcie SSH go nie przerywa. Czeka chwilę, żeby pokazać błędy startu.
if [[ $BACKGROUND -eq 1 ]]; then
  child_args=()
  for a in "${ORIG_ARGS[@]}"; do [[ "$a" == "-b" || "$a" == "--background" ]] || child_args+=("$a"); done
  mkdir -p "$OUT_BASE" || die "nie mogę utworzyć $OUT_BASE"
  console="$(cd "$OUT_BASE" && pwd)/ebusd_collect_$(date '+%Y%m%d_%H%M%S').out"
  if have setsid; then
    setsid nohup bash "$0" "${child_args[@]}" </dev/null >"$console" 2>&1 &
  else
    nohup bash "$0" "${child_args[@]}" </dev/null >"$console" 2>&1 &
  fi
  child=$!
  # Start trwa ~15 s (zrzuty, test surowego ruchu, MQTT). O porażce decyduje
  # to, czy proces żyje - nie samo słowo BŁĄD w komunikatach.
  for _ in $(seq 1 45); do
    sleep 1
    grep -q 'Zbieram do' "$console" 2>/dev/null && break
    kill -0 "$child" 2>/dev/null || break
  done
  cat "$console" >&2
  if ! pid="$(running_pid)"; then
    kill -0 "$child" 2>/dev/null && log "Uwaga: proces $child działa, ale nie zapisał pliku stanu - zatrzymaj go: sudo kill $child"
    die "zbieranie w tle nie wystartowało (wyżej komunikaty, plik $console)"
  fi
  log "Działa w tle (PID $pid). Możesz zamknąć sesję."
  log "Postęp: $0 status   Znacznik: $0 mark \"tekst\"   Koniec wcześniej: $0 stop"
  exit 0
fi

# --- komunikacja z ebusd ----------------------------------------------------
# ebusctl, jeśli jest; w przeciwnym razie bezpośrednio przez TCP (bash /dev/tcp).
ebus_cmd() {
  # Gdy finish() rusza z pułapki Ctrl+C w trakcie "IFS= read", tymczasowe
  # IFS= nadal obowiązuje i "$*" skleiłoby słowa ("find-a-F..." -> ERR).
  local IFS=$' \t\n'
  if have ebusctl; then
    timeout "$CMD_TIMEOUT" ebusctl -s "$HOST" -p "$PORT" "$@"
    return
  fi
  local fd line
  exec {fd}<>"/dev/tcp/$HOST/$PORT" 2>/dev/null || return 1
  printf '%s\n' "$*" >&"$fd"
  while IFS= read -r -t "$CMD_TIMEOUT" -u "$fd" line; do
    line="${line%$'\r'}"
    [[ -z "$line" ]] && break
    printf '%s\n' "$line"
  done
  exec {fd}>&-
}

save_cmd() {  # save_cmd PLIK polecenie...
  local file="$1"; shift
  if ! ebus_cmd "$@" >"$file" 2>&1; then
    log "Uwaga: polecenie '$*' nie powiodło się (szczegóły w $(basename "$file"))"
  fi
}

version_lt() {  # version_lt A B -> prawda, gdy A < B
  [[ "$1" != "$2" ]] && [[ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n1)" == "$1" ]]
}

# --- start ------------------------------------------------------------------
state="$(ebus_cmd state 2>&1)" || die "brak połączenia z ebusd na $HOST:$PORT ($state)"
[[ "$state" == ERR* ]] && die "ebusd odpowiada błędem: $state"
if [[ "$state" == *"no signal"* ]]; then
  if [[ $FORCE -eq 1 ]]; then
    log "Uwaga: ebusd nie ma sygnału z magistrali (no signal) - zbieram mimo to (--force)"
  else
    die "ebusd nie ma sygnału z magistrali (no signal): sprawdź adapter eBUS i przewody. Zbieranie przerwane, żeby nie powstało puste archiwum (wymuś: --force)."
  fi
fi
log "ebusd: $state"

STAMP="$(date '+%Y%m%d_%H%M%S')"
NAME="ebusd_collect_${STAMP}"
mkdir -p "$OUT_BASE" || die "nie mogę utworzyć $OUT_BASE"
OUT="$(cd "$OUT_BASE" && pwd)/$NAME"
mkdir -p "$OUT/snapshots" || die "nie mogę utworzyć $OUT"
write_state "$OUT" "$$" || die "nie mogę zapisać pliku stanu $STATE_FILE"
: >"$OUT/markers.tsv"
COLLECT_LOG="$OUT/collect.log"
log "Start zbierania: ebusd $HOST:$PORT, $state"

PIDS=()
RAW_TOGGLED=0
PREV_BUS_LEVEL=""
FINISHED=0

# Podsumowanie na końcu: wypisuje (i zapisuje do collect.log) wszystko, co
# wskazuje, że danych nie ma albo są niepełne.
summarize() {
  local problems=0 n f
  log "--- Podsumowanie ---"
  if [[ -f "$OUT/ebusd.log" ]]; then
    if grep -qE 'Error response from daemon|No such container' "$OUT/ebusd.log"; then
      log "PROBLEM: ebusd.log zawiera błąd Dockera: $(grep -m1 -E 'Error response from daemon|No such container' "$OUT/ebusd.log")"; problems=$((problems + 1))
    elif [[ ! -s "$OUT/ebusd.log" ]]; then
      log "PROBLEM: ebusd.log jest pusty - log ebusd nie dopisywał nic (złe źródło logu? -l/-c/-j)"; problems=$((problems + 1))
    elif [[ "$RAW_MODE" != "off" ]]; then
      n="$(grep -Ec '[<>][0-9a-fA-F]{2}' "$OUT/ebusd.log")"
      if [[ "$n" -eq 0 ]]; then
        log "PROBLEM: brak telegramów (surowego ruchu) w ebusd.log"; problems=$((problems + 1))
      else
        log "Telegramy w ebusd.log: $n linii"
      fi
    fi
  else
    log "PROBLEM: brak logu ebusd - są tylko zrzuty"; problems=$((problems + 1))
  fi
  if [[ ! -s "$OUT/grab_end.txt" ]] || grep -q '^ERR' "$OUT/grab_end.txt"; then
    log "PROBLEM: grab_end.txt pusty albo z błędem - brak nieznanych komunikatów do dekodowania"; problems=$((problems + 1))
  fi
  for f in "$OUT"/*.txt "$OUT"/*.csv; do
    [[ -f "$f" ]] || continue
    if grep -q '^ERR' "$f"; then
      log "PROBLEM: $(basename "$f"): $(grep -m1 '^ERR' "$f")"; problems=$((problems + 1))
    fi
  done
  if [[ -s "$OUT/signal.tsv" ]] && grep -qv $'\tok\t' "$OUT/signal.tsv"; then
    log "PROBLEM: w trakcie zbierania były przerwy w sygnale lub połączeniu (signal.tsv)"; problems=$((problems + 1))
  fi
  if [[ -n "$MQTT_HOST" ]] && ! grep -q "^[0-9]" "$OUT/mqtt.log" 2>/dev/null; then
    log "PROBLEM: mqtt.log bez wiadomości z $MQTT_HOST:$MQTT_PORT ($MQTT_PREFIX/#)"; problems=$((problems + 1))
  fi
  if [[ ! -s "$OUT/markers.tsv" ]]; then
    log "Uwaga: brak znaczników zdarzeń - trudniej będzie powiązać bajty z nastawami"
  fi
  if [[ $problems -eq 0 ]]; then
    log "Podsumowanie: bez problemów"
  else
    log "Podsumowanie: $problems problem(ów) - szczegóły wyżej i w collect.log"
  fi
}

finish() {
  [[ $FINISHED -eq 1 ]] && return
  FINISHED=1
  log "Kończę zbieranie..."
  for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null; done
  [[ -n "$MQTT_CONTAINER" ]] && docker rm -f "$MQTT_CONTAINER" >/dev/null 2>&1
  wait 2>/dev/null

  save_cmd "$OUT/info_end.txt" info
  save_cmd "$OUT/find_end.csv" find -a -F circuit,name,fields
  save_cmd "$OUT/grab_end.txt" grab result all
  save_cmd "$OUT/grab_decode_end.txt" grab result decode

  if [[ $RAW_TOGGLED -eq 1 ]]; then
    if [[ "$RAW_MODE" == "bytes" ]]; then ebus_cmd raw bytes >/dev/null 2>&1; else ebus_cmd raw >/dev/null 2>&1; fi
    log "Przywrócono logowanie surowego ruchu do stanu sprzed zbierania"
  fi
  if [[ -n "$PREV_BUS_LEVEL" ]]; then
    ebus_cmd log bus "$PREV_BUS_LEVEL" >/dev/null 2>&1
    log "Przywrócono poziom logu bus: $PREV_BUS_LEVEL"
  fi

  rm -f "$OUT/.raw_toggled" "$OUT/.bus_level"
  summarize
  date '+%Y-%m-%dT%H:%M:%S%z' >"$OUT/ended_at.txt"
  COLLECT_LOG=""
  rm -f "$STATE_FILE"
  local archive="$OUT.tar.gz"
  if tar -czf "$archive" -C "$(dirname "$OUT")" "$NAME"; then
    log "Gotowe: $archive ($(du -h "$archive" | cut -f1))"
    log "Wrzuć ten plik do folderu projektu (uploads/)."
  else
    log "Nie udało się spakować - dane zostały w $OUT"
  fi
}
trap 'finish; exit 0' INT TERM HUP

{
  echo "start: $(date '+%Y-%m-%dT%H:%M:%S%z')"
  echo "host: $HOST:$PORT"
  echo "czas: $DURATION ($DURATION_S s)"
  echo "raw: $RAW_MODE"
  echo "snapshot: $SNAPSHOT_EVERY"
  echo "skrypt: ebusd_collect.sh"
} >"$OUT/meta.txt"

log "Zrzut stanu początkowego..."
echo "$state" >"$OUT/state.txt"
save_cmd "$OUT/info.txt" info
save_cmd "$OUT/scan.txt" scan result
save_cmd "$OUT/find.csv" find -a -F circuit,name,fields
save_cmd "$OUT/find_verbose.txt" find -a -V
save_cmd "$OUT/log_levels.txt" log
ebus_cmd grab >/dev/null 2>&1   # włącz zbieranie nieznanych komunikatów (zwykle już włączone)
save_cmd "$OUT/grab.txt" grab result all

ver="$(sed -n 's/^version: ebusd \([0-9][0-9.]*\).*/\1/p' "$OUT/info.txt" | head -n1)"
if [[ -n "$ver" ]]; then
  echo "ebusd: $ver" >>"$OUT/meta.txt"
  if version_lt "$ver" "$VERSION_MIN_RECOMMENDED"; then
    log "Uwaga: ebusd $ver jest starszy niż $VERSION_MIN_RECOMMENDED - warto zaktualizować (poprawki błędów i bezpieczeństwa)."
  fi
fi

# Po restarcie ebusd surowy ruch i poziom logu wracają do ustawień startowych,
# więc to, co włączyliśmy (flagi w $OUT), trzeba włączyć ponownie.
reapply_after_restart() {
  local i
  for i in $(seq 1 24); do
    ebus_cmd state >/dev/null 2>&1 && break
    sleep 5
  done
  printf '%s\t%s\t%s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "restart" "ebusd uruchomiony ponownie" >>"$OUT/signal.tsv"
  if [[ -f "$OUT/.bus_level" ]]; then ebus_cmd log bus info >/dev/null 2>&1; fi
  if [[ -f "$OUT/.raw_toggled" ]]; then
    if [[ "$RAW_MODE" == "bytes" ]]; then ebus_cmd raw bytes >/dev/null 2>&1; else ebus_cmd raw >/dev/null 2>&1; fi
    log "Po restarcie ebusd ponownie włączono surowy ruch ($RAW_MODE)"
  fi
}

# --- źródło logu ------------------------------------------------------------
if [[ -z "$LOGFILE$DOCKER_CONTAINER$JOURNAL_UNIT" && -r /var/log/ebusd.log ]]; then
  LOGFILE=/var/log/ebusd.log
fi
LOG_OUT="$OUT/ebusd.log"
if [[ -n "$DOCKER_CONTAINER" ]]; then
  have docker || die "brak polecenia docker"
  # "docker logs -f" kończy się przy restarcie kontenera - wtedy wznawiamy
  # odczyt i ponownie włączamy surowy ruch (restart ebusd go wyłącza).
  : >"$LOG_OUT"
  (
    trap 'kill "$follower" 2>/dev/null; exit 0' INT TERM
    since="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    while :; do
      docker logs -f --since "$since" "$DOCKER_CONTAINER" >>"$LOG_OUT" 2>&1 &
      follower=$!
      wait "$follower"
      since="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
      log "Log z kontenera $DOCKER_CONTAINER przerwany (restart ebusd?) - wznawiam"
      until [[ "$(docker inspect -f '{{.State.Running}}' "$DOCKER_CONTAINER" 2>/dev/null)" == "true" ]]; do
        sleep 5 & follower=$!; wait "$follower"
      done
      reapply_after_restart
    done
  ) &
  PIDS+=($!)
  log "Log z kontenera $DOCKER_CONTAINER"
elif [[ -n "$JOURNAL_UNIT" ]]; then
  have journalctl || die "brak polecenia journalctl"
  journalctl -f -n0 -o short-iso -u "$JOURNAL_UNIT" >"$LOG_OUT" 2>&1 &
  PIDS+=($!)
  log "Log z journald ($JOURNAL_UNIT)"
elif [[ -n "$LOGFILE" ]]; then
  [[ -r "$LOGFILE" ]] || die "nie mogę czytać $LOGFILE (spróbuj sudo albo -l)"
  tail -n0 -F "$LOGFILE" >"$LOG_OUT" 2>/dev/null &
  PIDS+=($!)
  log "Log z pliku $LOGFILE"
else
  log "Uwaga: nie znalazłem logu ebusd - zbiorę tylko zrzuty. Podaj -l, -c albo -j."
fi

# --- poziom logu i surowy ruch ---------------------------------------------

PREV_BUS_LEVEL="$(sed -n 's/^bus: *\([a-z]*\).*/\1/p' "$OUT/log_levels.txt" | head -n1)"
if [[ -n "$PREV_BUS_LEVEL" && "$PREV_BUS_LEVEL" != "info" && "$PREV_BUS_LEVEL" != "debug" ]]; then
  ebus_cmd log bus info >/dev/null 2>&1 && touch "$OUT/.bus_level" && log "Poziom logu bus: info (było $PREV_BUS_LEVEL)"
else
  PREV_BUS_LEVEL=""
fi

if [[ "$RAW_MODE" != "off" ]]; then
  # "raw" w ebusd przełącza stan, więc najpierw sprawdzamy, czy surowe linie
  # już nie płyną (ebusd uruchomiony z --lograwdata) - wtedy nie ruszamy.
  already=0
  if [[ -s "$LOG_OUT" ]] || sleep 5; then
    grep -Eq '[<>][0-9a-fA-F]{2}' "$LOG_OUT" 2>/dev/null && already=1
  fi
  if [[ $already -eq 1 ]]; then
    log "Surowy ruch już jest logowany (--lograwdata) - zostawiam bez zmian"
  else
    if [[ "$RAW_MODE" == "bytes" ]]; then resp="$(ebus_cmd raw bytes 2>&1)"; else resp="$(ebus_cmd raw 2>&1)"; fi
    if [[ $? -eq 0 && "$resp" != ERR* ]]; then
      RAW_TOGGLED=1
      touch "$OUT/.raw_toggled"
      log "Włączono logowanie surowego ruchu ($RAW_MODE)"
    else
      log "Uwaga: nie udało się włączyć surowego ruchu: $resp"
    fi
  fi
fi

# --- MQTT (opcjonalnie) -----------------------------------------------------
if [[ -n "$MQTT_HOST" ]]; then
  MQTT_ARGS=(-h "$MQTT_HOST" -p "$MQTT_PORT" -t "$MQTT_PREFIX/#" -v -F '%I %t %p')
  if have mosquitto_sub; then
    mosquitto_sub "${MQTT_ARGS[@]}" >"$OUT/mqtt.log" 2>&1 &
    PIDS+=($!)
    log "Nagrywam MQTT z brokera $MQTT_HOST:$MQTT_PORT, tematy $MQTT_PREFIX/#"
  elif have docker; then
    # Brak klienta na hoście: ten sam obraz co broker w docker-compose.yml.
    MQTT_CONTAINER="ebusd_collect_mqtt_$$"
    docker run --rm --name "$MQTT_CONTAINER" --network host "$MQTT_IMAGE" \
      mosquitto_sub "${MQTT_ARGS[@]}" >"$OUT/mqtt.log" 2>&1 &
    PIDS+=($!)
    log "Brak mosquitto_sub na hoście - nagrywam MQTT z brokera $MQTT_HOST:$MQTT_PORT przez Dockera ($MQTT_IMAGE)"
  else
    log "BŁĄD: nie nagram MQTT z brokera $MQTT_HOST:$MQTT_PORT - brak mosquitto_sub (sudo apt install mosquitto-clients) i brak Dockera. Zbieranie z ebusd trwa dalej."
    MQTT_HOST=""
  fi
  if [[ -n "$MQTT_HOST" ]]; then
    sleep 5
    # Tylko linie bez znacznika czasu to komunikaty klienta; treść wiadomości
    # ebusd (np. "error: ERR: ...") nie może być brana za błąd połączenia.
    # (treść JSON bywa wielowierszowa, np. pole "error" z 05 03 - to nie błąd)
    mqtt_err="$(grep -m1 -E '^(Error|Unable|Connection|docker: |Client .* (error|refused))' "$OUT/mqtt.log" 2>/dev/null)"
    if [[ -n "$mqtt_err" ]]; then
      log "Uwaga: klient MQTT zgłasza problem (zbieranie z ebusd trwa dalej): $mqtt_err"
    fi
  fi
fi

# --- pilnowanie sygnału -----------------------------------------------------
# Co minutę sprawdza "state" i zapisuje każdą zmianę (utrata / powrót sygnału,
# brak odpowiedzi ebusd) do collect.log i signal.tsv.
(
  trap 'kill "$sleeper" 2>/dev/null; exit 0' INT TERM
  last="ok"
  raw_prev=-1
  reapplied=0
  while sleep "$SIGNAL_CHECK_S" & sleeper=$!; wait "$sleeper"; do
    st="$(ebus_cmd state 2>&1)"
    if [[ $? -ne 0 || -z "$st" ]]; then cur="noconn"
    elif [[ "$st" == *"no signal"* || "$st" == ERR* ]]; then cur="nosignal"
    else cur="ok"; fi
    # Bez Dockera restart ebusd poznajemy po tym, że surowe linie przestały
    # przybywać przy działającej magistrali (z Dockerem pilnuje tego odczyt logu).
    if [[ -z "$DOCKER_CONTAINER" && -f "$OUT/.raw_toggled" && "$cur" == "ok" ]]; then
      raw_now="$(grep -Ec '[<>][0-9a-fA-F]{2}' "$LOG_OUT" 2>/dev/null)"
      # Tylko gdy surowe linie już płynęły, i najwyżej raz do czasu, aż znów
      # zaczną przybywać ("raw" przełącza stan - drugie wysłanie by go wyłączyło).
      if [[ "$raw_prev" -gt 0 && "$raw_now" -eq "$raw_prev" && "$reapplied" -eq 0 ]]; then
        reapply_after_restart
        reapplied=1
      elif [[ "$raw_now" -gt "$raw_prev" ]]; then
        reapplied=0
      fi
      raw_prev="$(grep -Ec '[<>][0-9a-fA-F]{2}' "$LOG_OUT" 2>/dev/null)"
    fi
    if [[ "$cur" != "$last" ]]; then
      printf '%s\t%s\t%s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$cur" "$st" >>"$OUT/signal.tsv"
      case "$cur" in
        ok) log "Sygnał wrócił: $st" ;;
        nosignal) log "BŁĄD: utrata sygnału z magistrali: $st" ;;
        noconn) log "BŁĄD: ebusd przestał odpowiadać na $HOST:$PORT" ;;
      esac
      last="$cur"
    fi
  done
) &
PIDS+=($!)

# --- okresowe zrzuty --------------------------------------------------------
if [[ "$SNAPSHOT_S" -gt 0 ]]; then
  (
    trap 'kill "$sleeper" 2>/dev/null; exit 0' INT TERM
    while sleep "$SNAPSHOT_S" & sleeper=$!; wait "$sleeper"; do
      t="$(date '+%Y%m%d_%H%M%S')"
      save_cmd "$OUT/snapshots/find_$t.csv" find -a -F circuit,name,fields
      save_cmd "$OUT/snapshots/grab_$t.txt" grab result all
    done
  ) &
  PIDS+=($!)
fi

# --- czekanie ze znacznikami ------------------------------------------------
END=$(( $(date +%s) + DURATION_S ))
log "Zbieram do $(date -d "@$END" '+%Y-%m-%d %H:%M' 2>/dev/null || echo "+$DURATION")."
log "Katalog: $OUT"
if [[ -t 0 ]]; then
  log "Wpisz notatkę i Enter, żeby oznaczyć zdarzenie (np. \"CWU 50->55\"). Ctrl+C kończy wcześniej."
else
  log "Znaczniki z innego terminala: $0 mark \"tekst\""
fi
while :; do
  now=$(date +%s)
  (( now >= END )) && break
  left=$(( END - now )); (( left > 5 )) && left=5
  if [[ -t 0 ]]; then
    if IFS= read -r -t "$left" note; then
      [[ -n "$note" ]] && add_marker "$OUT" "$note" && log "Znacznik: $note"
    fi
  else
    sleep "$left"
  fi
done

finish
