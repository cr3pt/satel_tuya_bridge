# Dekodowanie ruchu eBUS: archiwum z 18.12.2026

Źródło: `ebusd_collect_20261218_170123.tar.gz`, czyli pierwsze uruchomienie
`tools/ebusd_collect.sh` (5 minut, ebusd 26.1, adapter v5 `10.0.35.100:9999`).

## Ograniczenia tego archiwum

- `ebusd.log` jest pusty, bo kontener nie nazywa się `ebusd`
  (`No such container: ebusd`). Nie ma więc surowych telegramów z czasem.
- Zrzuty końcowe (`find_end.csv`, `grab_end.txt`) zawierają `ERR: command not found`.
  To był błąd skryptu przy Ctrl+C, naprawiony w tym samym PR.
- Brak znaczników zdarzeń, więc nie da się jeszcze powiązać bajtów z nastawami
  na panelu.
- **Mimo to** `grab.txt` zawiera statystykę z ok. 2 dni pracy ebusd: 1267
  kluczy, w tym 1069 bez definicji, a przy każdym liczbę wystąpień danej
  wartości. To wystarczyło do zdekodowania struktury większości komunikatów.

## Urządzenia na magistrali

| Master | Slave | Identyfikacja (scan) | Co to jest (wniosek) |
|---|---|---|---|
| 03 | 08 | `MF=65` – błąd skanu, brak oficjalnej konfiguracji | sterownik kotła (Kromschröder), obsługiwany przez własne pliki `feuerung`/`fha`/`cha` |
| 10 | 15 | Kromschröder SW 0420 | menedżer kaskady/hybrydy: steruje kotłem 03 przez 05 07 i odpowiada regulatorom f1/30/70 |
| 30 | 35 | Wolf SW 0204 HW 0100, `wolf/35..bm.csv` | BM-2 (panel) |
| 70 | 75 | Wolf ID 7 SW 0130 | moduł (MM1 – mieszacz) |
| f1 | f6 | Kromschröder SW 0204 HW 8080 | regulator (drugi panel / sterownik pompy ciepła) |
| – | 50, 51 | Kromschröder SW 0420 | moduły mieszacza (`mm` = 51) |
| – | 91 | Wolf ID 7 SW 0130 | moduł (drugi MM) |
| – | 85 | nie odpowiada na skan identyfikacji | odpowiada na odczyty `50 22` (np. `bm TempRoom` = 23,0 °C, `TempOutdoorAvg`) – część panelu BM-2; adres docelowy zapisów `bm` |
| 31 | 36 | – | ebusd |

## Zdekodowane komunikaty standardowe eBUS (nowe)

### 05 07 – dane regulatora dla automatu palnika

Nadawcy: `10→03` (do kotła), `f1→10`, `30→10`, `70→10`. Dane: 9 bajtów.

| Bajt | Znaczenie | Typ | Obserwacje |
|---|---|---|---|
| 1 | tryb | UCH | `aa` grzanie, `bb` CWU (od regulatorów); `ee` stop regulatora, `66` CWU (od 10 do kotła) |
| 2 | akcja / bity | UCH | 00, 01, 03 |
| 3–4 | zadana temp. zasilania | D2C (/16) | 27,7–44,0 °C |
| 5–6 | zadane ciśnienie | D2B | zawsze `8000` (brak) |
| 7 | wymuszona moc / stopień modulacji | UCH % | od 10: 0–6; od regulatorów: `ff` (brak) |
| 8 | zadana temp. CWU | D1C (/2) | 10,0 °C (CWU nieaktywna) albo 45,0 °C |
| 9 | paliwo / zarezerwowany | UCH | 00 / ff |

Wniosek: regulatory zgłaszają zapotrzebowanie do menedżera 10, a ten steruje
kotłem w trybie „stop regulatora” z zadaną temperaturą i mocą. To główny
kanał, którym kocioł dostaje polecenia.

### 08 00 – wartości zadane (10→f1)

`10f1080008 6621 0080 00 00 002d`: zasilanie D2B 33,4 °C (zakres 27,7–44,0),
temp. zewnętrzna `8000` (brak), wymuszenie 0, status 0, CWU D2B 45,0 / 10,0 °C.
Ta sama struktura co znane już `bm BM2_target`.

### 05 03 blok 1 – dane automatu palnika (10→f1)

`01 00 00 MM TT ff 00 3f`: błąd 00, status 00, bajt 4 = 0–40 (prawdopodobnie
modulacja %), bajt 5 = temperatura kotła D1C 27,5–55,5 °C, `ff`/`3f` = brak
czujnika powrotu i temp. zewnętrznej. Przez 2 dni nie było żadnego błędu.

### FE 01 – komunikat błędu (10→broadcast)

ASCII `E000 17:59` – kod błędu (E000 = brak) i godzina. Dobry kandydat na
czujnik „błąd instalacji” w bridge'u.

### 07 00 – data i czas (f1, 70 → broadcast)

`0080 10 11 16 18 12 05 26` = brak temp. zewn., 16:11:10, 18.12.2026, piątek (BCD).

### 03 01 – temperatury (f1, 70 → broadcast)

Ta sama struktura co znane `bm PM091...` od 30 (zewn. SIN/10, pokój UCH/10).
f1: 5,2 °C / 22,9 °C; 70: −1,4 °C (zgodne z `bm A05`). Wystarczy rozszerzyć
istniejącą definicję na nadawców f1 i 70.

## Parametry Wolf 50 22 (`cc` + numer) – nowe z realnymi wartościami

Odczyt: `QQ ZZ 5022 03 cc <numer LE>`, odpowiedź `02 <wartość UIN/SIN LE>`.

| ZZ | Numer | Wartości (liczba wystąpień) | Interpretacja |
|---|---|---|---|
| 08 | 364 | 0 (33358) | odpytywany najczęściej ze wszystkich; prawdopodobnie status/kod błędu (0 = OK) |
| 08 | 553 | 0 | starsze słowo licznika `op_hrs_supply` (552), jak para PM032L/H 550/551 |
| 08 | 10013 | 555, 320, 298 | temperatura /10: 55,5 / 32,0 / 29,8 °C (prawdopodobnie zadana kotła) |
| 15 | 2604 | 555, 323, 344 | temperatura /10, ta sama wielkość co 08/10013 po stronie menedżera |
| 15 | 829 | 65359 (= −17,7), 39, 18 | SIN /10: −17,7 / 3,9 / 1,8 °C – czujnik temperatury (−17,7 może znaczyć brak czujnika) |
| 15 | 44 | 0, 1, 4 | stan / tryb |
| 15 | 140 | 0, 1 | flaga wł./wył. |
| 15 | 2593 | 3 | stała konfiguracja |
| 15 | 20033 | 0 | flaga |
| 51 | 2603 | 306, 288 | temperatura /10: 30,6 / 28,8 °C (wejście czujnika obok `eingang_e2`) |

## Parametry nieobsługiwane (zawsze `0x8000`)

Urządzenie odpowiada, ale wartością „brak”, więc **nie dodawać ich do bridge'a**:

- 08: 1113, 2751 (FQ031), 5000 (FQ032), 10002–10004, 10007 (PM046), 10009,
  10033 (PM048), 10034, 10039 (PM049), 10073 (PM053), 10074, 10084, 10090,
  10711–10713, 10804–10807 (PM093/094), 10833, 10870, 10876, 10888 (FQ066),
  12057 (PM129),
- 08: **12391–12394 (`cha` – status pompy ciepła)**: ten sterownik ich nie ma,
- 08: `feuerung hg06`, `hg11`, `hg22` zwracają 32768 / 3276,8 (= `0x8000`),
- 15: 2605; 51: 14 (Pa005), 101, 1601, 1608, 2601, 27021.

Część z nich (10002–10096, 10711+, 10804+) jest jednak cyklicznie odpytywana
przez panel, więc ruch na magistrali zajmują „puste” zapytania. To normalne.

## Zapis parametrów – uwagi przed sterowaniem z bridge'a

Definicje z możliwością zapisu (`active write`):

- `bm2`: programmwahl, sollwertkorrektur_dhk, korrektur_aussentemperatur,
  sockeltemperatur/vorlauftemperatur/startpunkt/normaussentemperatur_heizkurve,
  antilegionellenfunktion – odczyt i zapis do **35** (spójne),
- `bm`: DhwMode, HtgMode (35) oraz **TempDay, TempDayClg, TempDhwSet,
  SetValCorrection do 85**. Adres 85 nie odpowiada na skan, ale odpowiada na
  odczyty tych samych parametrów (archiwum 2), więc zapis tam jest prawdopodobnie poprawny,
- `feuerung hg01…hg22`: odczyt z **08**, ale zapis do **03** (adres mastera).

Zanim cokolwiek trafi do bridge'a:

1. Zapis do 03 (`feuerung`) trzeba sprawdzić, a zapis do 85 potwierdzić jednym testowym zapisem z odczytem. Przy złym adresie zapis albo nic
   nie zrobi, albo trafi do innego urządzenia. Potrzebne są pliki CSV z
   konfiguracji ebusd na serwerze.
2. Bezpieczna lista na start (z limitami): `bm2 programmwahl` (0–3),
   `bm2 sollwertkorrektur_dhk` (±5 K), krzywa grzewcza w zakresach z panelu.
   Każdy zapis od razu weryfikowany ponownym odczytem.
3. Parametry serwisowe `feuerung hgXX` (histereza, taktowanie, max zasilania)
   wyłącznie do odczytu w bridge'u.

## Co dalej

1. Pełne zbieranie (`-b -d 24h`) z poprawną nazwą kontenera (`-c <nazwa>`)
   i znacznikami przy zmianach na panelu. Pozwoli powiązać 05 07 / 50 22 z nastawami
   i potwierdzić interpretacje oznaczone „prawdopodobnie”.
2. Pliki konfiguracji ebusd z serwera (katalog z `feuerung`, `fha`, `cha`,
   `MM1`, `bm2`), żeby poprawić adresy zapisu i dodać nowe definicje.
3. Potem: definicje CSV dla komunikatów wyżej i encje w bridge'u.

## Archiwum 2: `ebusd_collect_20261218_170959` (24 h, MQTT)

24 h od 18.12 17:10, 96 zrzutów co 15 min, pełne nagranie MQTT (279 tys.
linii, 198 tematów). `ebusd.log` znowu pusty (zła nazwa kontenera; od teraz
skrypt sprawdza nazwę na starcie i podpowiada właściwą). Jedna minuta bez
sygnału z magistrali (17:16–17:17), potem stabilnie.

### `fha FHA_status_a` = standardowe 05 03 blok 1 z kotła (potwierdzone)

Dotąd surowy HEX (`01 00 78 00 51 1f 24 05`). Porównanie 8552 ramek z
czujnikami z MQTT z tej samej chwili daje pełny układ:

| Bajt | Znaczenie | Typ | Potwierdzenie |
|---|---|---|---|
| 1 | blok | `01` | – |
| 2 | kod błędu | UCH | przez 24 h zawsze 0 |
| 3 | bity stanu | bity | `40` pompa, `70` zawory + pompa (zapłon), `78` **płomień** + zawory + pompa, `7c` + bit 2; `78` w 99% przy `ionisation > 0` |
| 4 | stopień modulacji % | UCH | zwykle 0, czasem 4–100 |
| 5 | temp. kotła | D1C (/2) | = `feuerung temp_burner` ±1 °C |
| 6 | temp. powrotu | UCH °C | = `fha PM008 TempReturn` ±1 °C |
| 7 | temp. CWU | UCH °C | = `feuerung warmwasser_ist` |
| 8 | temp. zewnętrzna | SCH °C | = `TempOutdoor` z `BK100...` |

Jedna ramka co ~10 s daje bez odpytywania: płomień, pompę, modulację i
cztery temperatury. To najlepsze źródło stanu kotła dla bridge'a.
Propozycja definicji (do sprawdzenia na serwerze, w miejsce `FHA_status_a`):

```
u,fha,BurnerBlock1,05 03 blok 1 z kotła,03,fe,0503,01,error,,UCH,,,Kod błędu,ldw,,BI0,,,,gdw,,BI1,,,,ws,,BI2,,,,flame,,BI3,,,Płomień,valve1,,BI4,,,,valve2,,BI5,,,,pump,,BI6,,,Pompa,alarm,,BI7,,,,modulation,,UCH,,%,,TempBoiler,,D1C,,°C,,TempReturn,,UCH,,°C,,TempDhw,,UCH,,°C,,TempOutdoor,,SCH,,°C,
```

Ten sam układ mają `mm ODU_bc_status` (f1, ramka `08 01 01 00 ff 6f ff 29 01`)
i `10f10503` z archiwum 1 (dane menedżera 10 dla regulatora f1).

### Inne obserwacje z 24 h

- `bm BM_status` (`50 01 14 00 19 40 04 20 ff ff`) to nie stan, tylko
  identyfikacja 07 04 (Kromschröder, SW 0420), stała przez całą dobę.
- `BM2_target` / `BK100...`: zadana CWU 45 °C do ~20:00, potem 10 °C
  (program czasowy CWU), `T1` = 68 °C stałe.
- `feuerung vorlauf_soll` przełącza się 75 ↔ 60 °C na kilkanaście minut
  (04:13, 16:54). Zbiega się z ładowaniem CWU (`warmwasser_ist` 37 → 46 °C).
- Palnik: `performance_burner` 0 / 28 / 92 %, `ionisation` 0 lub 16–19.
- Mieszacz (`mm FS101...`): pompa stale włączona, podłogówka 26–33 °C.
- Panel nie był ruszany: `programmwahl` = Auto przez całą dobę, nastawy
  `bm2` bez zmian. Dlatego nie da się jeszcze powiązać zapisów z panelem.

## Konfiguracja ebusd z serwera (20.12.2026)

Przejrzane pliki `wolf/*.csv`. Poprawiony `wolf/listener.csv` (nowe definicje
pasywne `u`) leży w plikach projektu (`ebus/listener.csv` + `.diff`). Nie
trafia do repo, bo plik ma licencję GPL innego autora.

Zmiany w `listener.csv`:

- `FHA_status_a` i `ODU_bc_status`: zamiast `HEX:8` pola według 05 03 blok 1
  (płomień, pompa, modulacja, temperatury). **Uwaga:** zmienia się JSON w
  temacie MQTT `ebusd/fha/FHA_status_a` (zamiast `p1` osobne pola).
- Nowy obwód `kaskada`: `Demand_10_03`, `Demand_f1_10`, `Demand_30_10`,
  `Demand_70_10` (05 07), `Burner_10_f1` (05 03), `Target_10_f1` (08 00),
  `ErrorMessage` (FE 01).
- `bm Temps_f1` (03 01 od f1).

Notatki w `15.csv` z 12.04.2026 o `03→fe 0503` są niezgodne z danymi
(bajt 2 to kod błędu, nie „status CWU”). Pomiar z 24 h potwierdza układ
z tabeli wyżej. Ten typ nie działał jako `b`; jako `u` z QQ/ZZ działa
(`listener.csv` już tak dekoduje `FHA_status_a`).

### Zapisy: co jest potwierdzone

Na magistrali w ciągu 2 dni były tylko **rozgłoszeniowe** zapisy `5023`
paneli (`xx fe 5023`), w dwóch postaciach:

- 5 bajtów: `znacznik, numer parametru LE, wartość LE`, np. `30fe5023 05 d8 4e2a 0100`,
- 9 bajtów: to samo + `5d010000`, np. `10fe5023 09 fc e503 0000 5d010000`.

| Definicje | Cel | Format | Ocena |
|---|---|---|---|
| `bm TempDhwSet`, `TempDay`, `TempDayClg`, `SetValCorrection` | 85 | `cc`+parametr + wartość + `0x0000015d` | zgodny z 9-bajtowym formatem paneli, 85 odpowiada na odczyty: **prawdopodobnie OK** |
| `bm DhwMode`, `HtgMode` | 35 | jw. | prawdopodobnie OK |
| `bm2 programmwahl`, krzywa, korekty, antylegionella | 35 | `00`+parametr + wartość | zgodny z 5-bajtowym formatem: **prawdopodobnie OK** |
| `feuerung hgXX` (08.csv, 15.csv) | **03** (master kotła) | `00`+parametr + wartość + `9d010000` | sufiks `9d01` nigdy nie pojawił się na magistrali, cel nietypowy: **niepotwierdzone – nie używać** |

`hg06`, `hg11`, `hg22` kocioł zwraca jako `0x8000` (nieobsługiwane); ich
odczyt w `15.csv` można wyłączyć (mniej ruchu na magistrali).

Do sterowania z bridge'a na start: `bm2 programmwahl`, `bm2 sollwertkorrektur_dhk`,
`bm TempDhwSet`, `bm TempDay` – po jednym próbnym zapisie z odczytem
kontrolnym, potem z limitami min/max.
