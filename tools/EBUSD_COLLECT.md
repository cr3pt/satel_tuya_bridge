# Zbieranie danych z ebusd (`tools/ebusd_collect.sh`)

Skrypt jednym poleceniem zbiera z działającego `ebusd` wszystko, co jest
potrzebne do zdekodowania brakujących komunikatów kotła i reszty systemu,
a na końcu pakuje to do jednego archiwum `ebusd_collect_RRRRMMDD_GGMMSS.tar.gz`.

## Co trafia do archiwum

| Plik | Zawartość |
|---|---|
| `info.txt`, `info_end.txt` | `ebusctl info` na początku i na końcu (wersja, urządzenia, statystyki) |
| `scan.txt` | `ebusctl scan result` (wykryte urządzenia na magistrali) |
| `find.csv`, `find_end.csv` | `ebusctl find -a -F circuit,name,fields` (znane komunikaty i wartości) |
| `find_verbose.txt` | `ebusctl find -a -V` (jednostki, komentarze) |
| `grab.txt`, `grab_end.txt` | `ebusctl grab result all` (**nieznane komunikaty** do zdekodowania) |
| `grab_decode_end.txt` | `ebusctl grab result decode` (podpowiedzi typów dla bajtów) |
| `snapshots/` | okresowe zrzuty `find` i `grab` (domyślnie co 15 min) |
| `ebusd.log` | log ebusd z czasu zbierania, z surowym ruchem z magistrali |
| `mqtt.log` | (opcjonalnie) wszystkie tematy `ebusd/#` z MQTT ze znacznikami czasu |
| `markers.tsv` | Twoje notatki z godziną (co zmieniłeś na panelu) |
| `collect.log` | log samego skryptu: ostrzeżenia, błędy i podsumowanie na końcu |
| `signal.tsv` | (gdy były) utraty i powroty sygnału z magistrali lub połączenia z ebusd |
| `meta.txt`, `state.txt`, `log_levels.txt`, `ended_at.txt` | parametry zbierania |

## Szybki start

Na maszynie, na której działa `ebusd` (albo skąd jest dostępny jego port 8888):

```bash
# 24 h, log z /var/log/ebusd.log (domyślnie)
sudo tools/ebusd_collect.sh -d 24h -o ~/ebusd_dane

# ebusd w Dockerze (kontener wykryje się sam) + nagrywanie MQTT z lokalnego brokera
tools/ebusd_collect.sh -d 2d -m 127.0.0.1

# ebusd jako usługa systemd
sudo tools/ebusd_collect.sh -d 24h -j ebusd
```

Nie trzeba restartować `ebusd`. Skrypt sam, przez port poleceń:

- włącza logowanie surowego ruchu (`raw`), chyba że już działa
  (`--lograwdata`), i wyłącza je na końcu,
- podnosi poziom logu `bus` do `info` i przywraca poprzedni na końcu,
- włącza `grab` (zbieranie nieznanych komunikatów).

`ebusctl` nie jest wymagany: gdy go nie ma, skrypt rozmawia z ebusd
bezpośrednio przez TCP.

## Znaczniki zdarzeń (ważne)

Najwięcej daje zbieranie **w czasie, gdy coś zmieniasz**: grzanie CWU,
zmiana nastawy temperatury, trybu pracy, programu czasowego, krzywej
grzewczej. Każdą zmianę oznacz, wtedy da się powiązać bajty z parametrem:

- w terminalu, w którym działa skrypt: wpisz notatkę i naciśnij Enter,
  np. `CWU 50->55`,
- z innego terminala albo gdy skrypt działa w tle (`-b`):

  ```bash
  tools/ebusd_collect.sh mark "tryb grzania: auto -> komfort"
  ```

Najlepiej zmieniać jedną rzecz naraz i odczekać 2–3 minuty przed następną.

## Zbieranie w tle (bez trzymania sesji SSH)

Dodaj `-b`: skrypt sprawdzi połączenie z ebusd, pokaże pierwsze komunikaty
i wróci do konsoli, a zbieranie leci dalej po wylogowaniu.

```bash
sudo tools/ebusd_collect.sh -b -d 24h -m 127.0.0.1 -o ~/ebusd_dane

sudo tools/ebusd_collect.sh status            # postęp i ostatnie wpisy collect.log
sudo tools/ebusd_collect.sh mark "CWU 50->55" # znacznik zdarzenia
sudo tools/ebusd_collect.sh stop              # zakończ wcześniej i spakuj
```

Gdy skrypt działa przez `sudo`, `status`, `mark` i `stop` też wywołuj przez
`sudo`. Wyjście konsoli zapisuje się w `ebusd_collect_*.out` obok archiwum.
Na raz może działać tylko jedno zbieranie.

Bez `-b`: `Ctrl+C` kończy wcześniej, a archiwum i tak powstaje.

## Opcje

| Opcja | Znaczenie | Domyślnie |
|---|---|---|
| `-H`, `--host` | host ebusd | `127.0.0.1` |
| `-p`, `--port` | port poleceń ebusd | `8888` |
| `-d`, `--duration` | czas: `90s`, `30m`, `6h`, `2d` | `24h` |
| `-o`, `--out` | katalog wyników | bieżący |
| `-l`, `--logfile` | plik logu ebusd | `/var/log/ebusd.log` |
| `-c`, `--docker` | log z kontenera Docker (nazwa kontenera, nie obrazu) | wykrywany sam, gdy działa jeden kontener z obrazu ebusd |
| `-j`, `--journal` | log z journald (jednostka) | – |
| `-r`, `--raw` | `messages`, `bytes` albo `off` | `messages` |
| `-s`, `--snapshot` | co ile zrzuty `find`/`grab` (`0` = wyłącz) | `15m` |
| `-m`, `--mqtt` | `HOST[:PORT]` brokera do nagrania `ebusd/#` (używa `mosquitto_sub`, a gdy go nie ma - obrazu `eclipse-mosquitto:2` w Dockerze) | – |
| `--mqtt-prefix` | prefiks tematów ebusd | `ebusd` |
| `-b`, `--background` | uruchom w tle (można zamknąć sesję) | – |
| `-f`, `--force` | zbieraj mimo braku sygnału z magistrali | – |

`--raw messages` loguje każdy kompletny telegram i w zupełności wystarcza
do dekodowania. `--raw bytes` loguje każdy bajt osobno (odpowiednik
`--lograwdata=bytes`): to setki MB na dobę, więc używaj go tylko przez
kilkanaście minut przy konkretnym problemie.

## Gdy danych nie ma

- **ebusd nie odpowiada** albo zwraca błąd: skrypt od razu kończy się
  komunikatem `BŁĄD` i nie tworzy archiwum.
- **Brak sygnału z magistrali** (`no signal`, np. odpięty adapter): skrypt
  przerywa na starcie, żeby nie powstało puste archiwum. `--force` wymusza
  zbieranie.
- **Utrata sygnału w trakcie**: co minutę skrypt sprawdza `state` i zapisuje
  każdą przerwę (oraz powrót) w `collect.log` i `signal.tsv`.
- **Na końcu** skrypt wypisuje podsumowanie i zapisuje je w `collect.log`:
  pusty `ebusd.log`, brak telegramów, pusty `grab`, polecenia zakończone `ERR`,
  przerwy w sygnale, brak znaczników. `Podsumowanie: bez problemów` oznacza,
  że dane są kompletne.

## Co dalej

Wrzuć powstały plik `.tar.gz` do folderu projektu (`uploads/`). Archiwum zawiera
ruch z magistrali eBUS, odczyty kotła i log ebusd (bez haseł do MQTT, ale
jeśli chcesz, przejrzyj `ebusd.log` przed wysłaniem).

Jeśli skrypt ostrzeże, że wersja `ebusd` jest starsza niż 26.1, warto ją
zaktualizować (poprawki błędów, m.in. sprawdzanie zakresów dla typów o
zmiennej długości).

## Analiza cykli palnika Wolf FGB-28

Po rozpakowaniu archiwum uruchom w katalogu Satuy (Python 3.9 lub nowszy)

    python3 tools/ebusd_cykle.py /ścieżka/do/mqtt.log --blokada-min 20 > cykle.csv

Analizator działa offline. Korzysta z pola flame w ebusd/fha/FHA_status_a
i status w ebusd/kaskada/Demand_f1_10. Rozróżnia CO i CWU. Sprzeczne lub
brakujące żądania oznacza jako niepewne. Żądanie jest ważne przez 100 s.
Pomija niepełne cykle i cykle z przerwą między próbkami płomienia ponad 90 s.

Raport pokazuje czas polski. Ostatnia kolumna porównuje postój między
kolejnymi pełnymi cyklami CO z podaną blokadą. Domyślne 20 minut służy
wyłącznie do obliczeń. Skrypt nie zmienia ustawień kotła.

## Dekoder i testy ramek FGB-28

    echo '{"tn371":190,"uflags4":5}' | python3 tools/fgb_decode.py

Testy domyślnie korzystają z lokalnej kopii fgb28.csv z wersji adc975d.
Aby zweryfikować aktualny plik z repozytorium konfiguracji, uruchom w Satuy

    FGB28_CSV=../ebusd-configuration-wolf/fgb28.csv sh tests/run_offline.sh tests/test_fgb_frames.py
