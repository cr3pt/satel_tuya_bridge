# Bridge Satel Integra ↔ Tuya ↔ eBUS

Szkielet działającej integracji między centralą Satel Integra 128 (moduł
ETHM-1 Plus), urządzeniami Tuya (lokalnie) oraz danymi z kotła Wolf (eBUS).

## Status tego kodu

To jest **działający szkielet**, nie gotowe "pod klucz" rozwiązanie -
kilka miejsc wymaga uzupełnienia danymi specyficznymi dla Twojej instalacji
(adresy IP, klucze, numery wejść) oraz jednej rzeczy do zweryfikowania:

- **Tryb "http" wirtualnych wejść IP** (`satel.virtual_inputs.mode: http`,
  patrz "Wyjście reguły ruchu: aktywacja wirtualnego wejścia IP Satela"
  niżej) - opcjonalna alternatywa dla domyślnego trybu "library". Jeśli z
  niej korzystasz: dokładny format URL (`satel.virtual_inputs.url_template`
  w `config.example.yaml`) skopiuj z zakładki "Wejścia IP" w DLOADX po
  skonfigurowaniu konkretnego wejścia - firmware może różnić się formatem
  zapytania między wersjami.
- **Wersja biblioteki `satel_integra`** (`bridge/satel_client.py`) - kod jest
  napisany pod NOWE, publiczne API pakietu (linia 1.x, obecnie przypięta
  `>=1.4.0,<2.0.0` w `requirements.txt`): konstruktor `AsyncSatel(host,
  port, integration_key=...)` (bez `loop`, gdzie `integration_key` to
  opcjonalny KLUCZ SZYFROWANIA transmisji - patrz `satel.encryption_key`
  niżej, coś innego niż kod użytkownika w `satel.integration_key`),
  `register_callbacks()` + `await start(enable_monitoring=True)` zamiast
  blokującego `monitor_status()`, wbudowany keepalive/reconnect i
  wykrywanie "centrala zajęta" (`SatelPanelBusyError`). Wymaga Python
  **3.12+** (patrz `Dockerfile` - obraz bazowy to `python:3.14-slim`).
  **To jest ta sama linia API, której obecnie używa integracja Satel w
  Home Assistant** (patrz `homeassistant/components/satel_integra/client.py`)
  - jej źródła są dobrym odniesieniem architektonicznym (patrz niżej).
  Szczegóły migracji i różnice względem starego (0.3.x) API opisuje
  obszerny docstring na górze `bridge/satel_client.py`.
- **Format wiadomości Pulsar dla kamer Tuya** (`bridge/tuya_cloud_events.py`) -
  różni się między modelami kamer, zweryfikuj w zakładce "Cloud Debugging"
  na developer.tuya.com dla swoich urządzeń.

## Testy automatyczne

```bash
pip install -r requirements-dev.txt
./tests/run_offline.sh
# z raportem pokrycia
./tests/run_offline.sh --cov=bridge --cov=dashboard --cov-report=term-missing
```

Instalację zależności wykonaj przed testami. Skrypt uruchamia pytest
z dodatkową izolacją systemową obejmującą procesy potomne i kod natywny.
Na macOS wymaga `sandbox-exec`, na Linuksie `unshare`, `ip` oraz dostępnych
przestrzeni nazw użytkownika i sieci. Jeśli izolacja systemowa jest
niedostępna, skrypt kończy się błędem. Interpreter można wybrać zmienną
`PYTHON`, np. `PYTHON=.venv/bin/python ./tests/run_offline.sh`.

Również przy zwykłym `python -m pytest` plik `tests/conftest.py` przed
importem kodu aplikacji blokuje zewnętrzne adresy i rozwiązywanie nazw
przez standardowe funkcje modułu `socket`. Dotyczy to także sieci LAN,
UDP i wątków roboczych. Pozostają dostępne adresy pętli zwrotnej,
`localhost` i gniazda uniksowe. Próba niedozwolonego połączenia powoduje
niezerowy kod wyjścia całej sesji, nawet gdy biblioteka przechwyci wyjątek.
W raporcie szukaj sekcji `Blocked external network operations`.
Przy dodawaniu testu po przeładowaniu konfiguracji ponownie podepnij
atrapy urządzeń, zanim wywołasz akcje.

O brakującym pokryciu: moduły będące cienkimi wrapperami na biblioteki
zewnętrzne (`satel_client.py` - satel_integra, `ebus_client.py` -
callbacki paho-mqtt, `tuya_cloud_events.py`/`unifi_protect_events.py` -
odpowiednio tuya-connector-python i uiprotect, `boiler_output.py` -
TuyaOpenAPI) mają niższe pokrycie, bo sensowne przetestowanie ich
wymagałoby rozbudowanego mockowania wnętrza tych bibliotek - realną
weryfikację tych fragmentów daje dopiero test z prawdziwym sprzętem
(patrz sekcja "Status tego kodu" wyżej). Za to logika, która faktycznie
podejmuje decyzje - routing danych, okna czasowe, eskalacja, cooldown,
alarmy progowe, autoryzacja, reconnect/backoff - ma pokrycie 95-100%.

Testy używają lokalnych baz SQLite i atrap urządzeń. Testy integracyjne
TCP i UDP korzystają z lokalnych gniazd. Atrapy
`TuyaLocalController`/`SatelIntegraClient`/`SceneRunner` w
`tests/conftest.py` pozwalają testować logikę silnika reguł bez
prawdziwych urządzeń.

CI (`.github/workflows/tests.yml`) uruchamia cały zestaw na Pythonie
3.12/3.13/3.14 przy każdym push/PR - dolna granica to teraz 3.12, twardy wymóg
`satel-integra>=1.4.0` (patrz "Status tego kodu" wyżej).

## Instalacja

**Docker to JEDYNY oficjalnie wspierany sposób uruchomienia** (działa tak
samo na RPi jak i na zwykłym Linuksie/amd64 - jeden obraz budowany
**lokalnie**, z `docker-compose.yml` w tym repo, nic nigdzie nie jest
publikowane):

```bash
mkdir -p data
sudo chown 1000:1000 data
docker compose up -d --build
```

Otwórz `http://<adres-hosta>:8090/setup` w przeglądarce i przejdź kreator.
Pełny opis (rebuild po `git pull`, logi, profile, sieć LAN, bezpieczeństwo
obrazu) - patrz sekcja "Uruchomienie w Dockerze" niżej. Docker Compose sam
dba o autostart po restarcie hosta (`restart: unless-stopped`) - nie trzeba
osobno konfigurować usługi systemd.

### Instalacja bezpośrednio na hoście (bez Dockera) - PRZESTARZAŁE

Ta ścieżka (venv + ręczna usługa systemd, patrz "Uruchomienie jako usługa
systemd" niżej) **nie jest już oficjalnie wspierana** - projekt zakłada
Docker jako jedyne testowane środowisko uruchomieniowe. Zostaje udokumentowana
niżej wyłącznie dla zaawansowanych użytkowników, którzy świadomie wolą
zarządzać zależnościami Pythona ręcznie (np. brak Dockera na hoście z innych
powodów) - bez gwarancji, że wszystkie funkcje (w tym automatyczny restart
przez panel, patrz "🔄 Zrestartuj bridge i panel teraz") będą działać tak
samo jak pod Dockerem:

```bash
sudo apt update && sudo apt install -y python3-venv python3-pip
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Konfiguracja

Dwie drogi - wybierz wygodniejszą:

### A) Kreator w przeglądarce (zalecane na start)

Jeśli konfiguracja jeszcze nie istnieje, panel **automatycznie
przekierowuje** na `/setup` przy pierwszym wejściu - kreator **podzielony
na etapy** (przyciski Wstecz/Dalej, jeden logicznie spójny temat na
stronę), z przyciskami otwierającymi w nowej karcie strony, których
potrzebujesz (developer.tuya.com, ntfy.sh). Wystarczy:

```bash
python -m dashboard.app --config config.db
```

(patrz sekcja "Konfiguracja w bazie danych" niżej - `config.db` to
plik SQLite, nie YAML do ręcznej edycji, ale ma swoją furtkę
eksportu/importu).

i otworzyć `http://<adres-rpi>:8090/` w przeglądarce - trafisz prosto do
kreatora. Po zapisaniu ("Zapisz i uruchom") strona **sama przenosi Cię do
panelu** (`/`) po krótkiej chwili, **już zalogowany** - kreator loguje Cię
od razu tym samym hasłem, ciasteczkiem sesji ustawionym przez serwer
(patrz sekcja "Bezpieczeństwo panelu" niżej), bez ponownego wpisywania.
`/setup` przestaje być dostępne od tego momentu (przekierowuje na `/`).
Panel jest **od razu gotowy** (bez restartu dashboardu) - zostaje tylko
uruchomić główny proces bridge'a (dokładna komenda pojawi się na ekranie
po zapisie, razem z informacją, jak skonfigurować automatyczne
uruchamianie po restarcie RPi - systemd albo Docker).

**Przycisk "🐛 Pokaż debug"** (górny pasek kreatora) pokazuje na bieżąco
dziennik komunikacji sieciowej (żądanie/odpowiedź) dla akcji w bieżącym
kroku - test połączenia, wykrywanie stref/czujników, import z Tuya Cloud,
skan sieci, zapis. Przydatne przy diagnozowaniu problemów bez zaglądania
do logów serwera - hasła/klucze/sekrety są w nim zawsze ukryte.

**Krok 1 (Satel)** ma dwa przyciski:
- **"🔌 Testuj połączenie"** - sprawdza, czy pod podanym adresem/portem w
  ogóle coś odpowiada (TCP), zanim przejdziesz dalej. Uczciwie: to test
  osiągalności, NIE samego kodu użytkownika - protokół integracji Satela
  wysyła go dopiero przy konkretnym poleceniu (uzbrojenie/wyjście), a
  test świadomie niczego takiego nie wykonuje, żeby nic nie zmienić w
  systemie alarmowym. Błędny kod użytkownika ujawni się dopiero przy
  pierwszym uzbrojeniu/rozbrojeniu.
- **"🔍 Wykryj aktywne strefy/wyjścia"** - protokół integracji Satela NIE
  udostępnia pełnej listy skonfigurowanych stref/wyjść wraz z nazwami
  (ograniczenie samego protokołu, nie da się tego obejść) - ten przycisk
  nasłuchuje przez 30 sekund i notuje numery, które w tym czasie
  ZMIENIĄ STAN. Podczas nasłuchu przejdź fizycznie przez pilnowane
  pomieszczenia (otwórz/zamknij drzwi i okna, wywołaj czujki ruchu) -
  wykryte numery trafią jako nowe wiersze niżej (dodaj im nazwy). Strefy,
  które nie zmienią stanu w tym oknie, trzeba dodać ręcznie (numer z
  DLOADX) - to świadome ograniczenie, nie błąd.

**Postęp zapisuje się automatycznie po każdym kliknięciu "Dalej"** (w
pliku roboczym `.setup_draft.json` obok `config.db`) - kreator da się
bezpiecznie przerwać w dowolnym momencie i wrócić do niego później,
nawet z innej karty/przeglądarki w tej samej sieci. Plik roboczy znika
automatycznie po ostatecznym zapisie (albo ręcznie, przyciskiem "Zacznij
od nowa").

Kreator pokrywa zarówno podstawy (Satel, Tuya lokalnie, eBUS/MQTT, hasło
panelu, powiadomienia, opcjonalnie Home Assistant/UniFi Protect/Tuya
Cloud), jak i bardziej zaawansowane rzeczy zbudowane na scenach
(`bridge/scenes.py`, patrz sekcja "Automatyzacje" niżej):

- **Sceny** - nazwane grupy akcji na wielu urządzeniach naraz.
- **Harmonogramy** (`time_window`) - reguła ruchu aktywna tylko w
  wybranych godzinach albo względem wschodu/zachodu słońca.
- **Eskalacja** - kilka naruszeń wejścia Satela w krótkim czasie wywołuje
  mocniejszą scenę zamiast zwykłej akcji.

Te trzy rzeczy trafiają do osobnego dokumentu `automations` w bazie
(patrz sekcja "Konfiguracja w bazie danych" niżej), nie do dokumentu
`config` - i **zostają w pełni edytowalne PO zapisie**, z powrotem w
przeglądarce, w zabezpieczonej hasłem zakładce **🎬 Automatyzacje**
(`/automations`) - nie trzeba wracać do kreatora ani ręcznie do YAML-a,
żeby dodać kolejną scenę czy regułę później. Symulacja obecności (patrz
niżej) jest tam edytowalna od razu, mimo że kreator jej jeszcze nie zbiera.
Szczegóły - sekcja "Automatyzacje" niżej.

**Krok 2 (urządzenia Tuya)** ma trzy sposoby dodawania - ręcznie, skan
sieci LAN (`🔍 Skanuj sieć` - podpowiada ID+IP, bez `local_key`) i
**import z Tuya Cloud** (`☁ Import z Tuya Cloud` - podaj region + Access
ID + Access Secret, pobiera WSZYSTKIE podpięte urządzenia razem z nazwą i
`local_key` jednym kliknięciem; dokładnie to, co robi `tinytuya wizard`,
tylko bez konsoli). **Polecane przy wielu urządzeniach** - ręczne
wpisywanie `local_key` jednego po drugim szybko się nie opłaca. Gdzie
znaleźć Access ID/Secret i jak założyć projekt w Tuya IoT Platform, jeśli
go nie masz - patrz krok 7 (ta sama sekcja, co dla integracji kamer Tuya
Cloud) i sekcja "Konto Tuya Cloud" niżej.

**Krok 3 (eBUS)** ma przełącznik **"Uruchom lokalny broker MQTT dla
mnie"** - po zaznaczeniu adres/port wypełniają się same
(`127.0.0.1:1883`) i przestają być polem do ręcznego ustawienia; kreator
NIE uruchamia sam żadnej usługi systemowej (wymagałoby to uprawnień roota
z poziomu przeglądarki), tylko pokazuje gotowe komendy do wklejenia
(`apt install mosquitto` + `systemctl enable --now`, albo
`docker compose --profile broker up -d mosquitto` dla wdrożeń w Dockerze)
- patrz sekcja "Lokalny broker MQTT" niżej.

Rzeczy, których panel WCIĄŻ nie obsługuje (reguły kamer, reguły
"światło Tuya → Satel", automatyka kotła, alarmy progowe) dostają puste
wartości domyślne w dokumencie `config` - dopisujesz je później przez
eksport/import YAML (patrz "Konfiguracja w bazie danych" niżej) - kreator
nie uruchomi się drugi raz, dopóki konfiguracja istnieje, więc żadne
Twoje ręczne zmiany nie zostaną nadpisane.

### B) Ręczna edycja plików (przed pierwszym uruchomieniem)

Konfiguracja finalnie żyje w bazie `config.db`, ale PRZED pierwszym
uruchomieniem można ją przygotować tak samo jak dawniej - ręcznie
edytowanymi plikami YAML. Przy pierwszym starcie (jeśli `config.db`
jeszcze nie istnieje, a `config.yaml` tak) bridge/panel **migrują je
automatycznie do bazy jednorazowo** i zmieniają nazwy starych plików na
`*.migrated` (żeby było jasne, że przestały być czytane - patrz sekcja
"Konfiguracja w bazie danych"). PO pierwszym uruchomieniu ręczna edycja
tych plików już nic nie robi - dalsze zmiany rób z panelu albo przez
import archiwum .zip (`/api/config/import-zip`, patrz niżej).

1. `cp config.example.yaml config.yaml`
2. `cp sensors.example.yaml sensors.yaml` (lista czujników eBUS - można
   też edytować później z panelu webowego, patrz sekcja "eBUS / ebusd"
   niżej)
3. Uzupełnij sekcje `satel`, `tuya`, reguły itd. w `config.yaml`
   (komentarze w pliku tłumaczą każde pole). Sceny/reguły ruchu/symulację
   obecności, strefy/wyjścia/wejścia IP/partycje Satela i urządzenia Tuya
   możesz zostawić wpisane wprost w `config.yaml` tak jak w przykładzie -
   działa bez zmian - albo od razu przenieść do osobnych plików
   (`automations.yaml`/`satel_fields.yaml`/`tuya_devices.yaml`, patrz
   sekcje "Automatyzacje" i "Panel webowy" niżej), jeśli wolisz mieć te
   rzeczy oddzielone już przed pierwszą migracją.
4. Local key urządzeń Tuya wyciągnij narzędziem:
   ```bash
   python -m tinytuya wizard
   ```
5. Uruchom `python main.py --config config.db` (albo panel) - migracja
   nastąpi automatycznie przy tym pierwszym starcie.

## Konfiguracja w bazie danych

Cała konfiguracja (połączenia, strefy/wyjścia Satela, urządzenia Tuya -
razem z `local_key` - sceny/reguły/harmonogramy, hasło administratora)
żyje w jednym pliku SQLite: **`config.db`** (w tym samym katalogu, co
wcześniej `config.yaml`, wskazywanym przez `--config`). To NIE jest plik
do ręcznej edycji tekstowej - patrz "Kopia zapasowa (eksport/import .zip)"
niżej po sposób na wgląd/edycję/backup poza panelem.

**Dlaczego baza, a nie pliki `.yaml`:** `local_key` urządzeń Tuya (i inne
sekrety - hasła MQTT, Tuya Cloud Access Secret, kod integracji Satela) to
dowolne ciągi znaków. Zapis/odczyt przez `yaml.safe_dump`/`safe_load`
(tak jak robił to panel) jest w pełni bezpieczny dla dowolnych znaków -
ale przy RĘCZNEJ edycji pliku (bez cudzysłowów wokół wartości, która
akurat wygląda jak liczba/`yes`/`no`/`null`) łatwo coś przypadkiem
popsuć. SQLite (kolumna `TEXT`, wartości serializowane jako JSON) nie ma
tego rodzaju niejawnego typowania - nie ma czym tego zepsuć.

**Migracja ze starszej instalacji** jest automatyczna i jednorazowa: jeśli
`config.db` jeszcze nie istnieje, ale `config.yaml` (+ siostrzane pliki
`satel_fields.yaml`/`tuya_devices.yaml`/`automations.yaml`/
`sensors.yaml`) tak, pierwsze uruchomienie (`main.py` albo
`dashboard.app`) importuje je do nowej bazy i zmienia nazwy starych
plików na `*.migrated` (zostają na dysku do wglądu, ale przestają być
czytane - dalsza ręczna edycja `config.yaml` po tym momencie nic już nie
robi).

**Kopia zapasowa (eksport/import .zip)** - furtka bezpieczeństwa, żeby
baza nikogo nie zamykała bez wyjścia, w zakładce ⚙ Ustawienia ->
Połączenia:
- **Eksport**: przycisk "⬇ Eksportuj konfigurację (.zip)" (albo
  `GET /api/config/export-zip`, wymaga zalogowania) - pobiera prawdziwe
  archiwum `.zip` z rekonstrukcją wszystkich dokumentów jako osobne pliki
  `.yaml` w środku (`config.yaml`, `satel_fields.yaml`, `tuya_devices.yaml`,
  `automations.yaml`, `sensors.yaml`) - do backupu, wglądu dowolnym
  programem, migracji na inny serwer.
- **Import**: przycisk "⬆ Importuj konfigurację (.zip)" (albo
  `POST /api/config/import-zip`, plik jako `multipart/form-data`, pole
  `file`) - nadpisuje wskazane dokumenty w bazie, ale dopiero **po
  podwójnym sprawdzeniu**, że archiwum się zgadza i bridge z nim
  wystartuje:
  1. **Składnia** - każdy rozpoznany plik w archiwum musi być poprawnym
     YAML-em reprezentującym słownik.
  2. **"Czy zadziała"** - wynikowa konfiguracja (aktualna zawartość bazy +
     nadpisania z importu) jest budowana na TYMCZASOWEJ kopii bazy i
     przepuszczana przez `BridgeConfig.load()` - dokładnie tę samą ścieżkę
     kodu, którą bridge/panel uruchamiają przy prawdziwym starcie procesu -
     plus jawne sprawdzenie `satel.host`/`satel.port` (pól, bez których
     proces i tak zaraz wywaliłby się `KeyError`-em, a których sama obecność
     sekcji `satel` jeszcze nie gwarantuje). `satel.integration_key` jest
     celowo POMINIĘTY tutaj - jest opcjonalny, patrz niżej.

  Jeśli którekolwiek z tych dwóch sprawdzeń się nie powiedzie, **nic nie
  jest zapisywane** - import jest odrzucany w całości z czytelnym opisem
  błędu, zamiast zapisać część dokumentów, a resztę pominąć (patrz
  `bridge/config_store.py: import_yaml_bundle_validated`). Zmiany połączeń
  (host/port/klucze) po udanym imporcie wciąż wymagają pełnego restartu
  (przycisk "🔄 Zrestartuj bridge i panel teraz", ta sama zakładka).

## Konto Tuya Cloud (Access ID / Access Secret)

Te same dwa poświadczenia (**Access ID** i **Access Secret**) są potrzebne
w trzech niezależnych miejscach tego projektu - import urządzeń w
kreatorze (krok 2, `☁ Import z Tuya Cloud`), integracja kamer Tuya Cloud
(krok 7 kreatora / `tuya.cloud` w `config.yaml`) i wirtualne urządzenie
dla danych z kotła (patrz sekcja niżej) - **jeden projekt w Tuya IoT
Platform obsługuje wszystkie trzy**, nie trzeba zakładać osobnych.
**Kreator wpisuje je tylko raz** - pola w kroku 2 i kroku 7 są
zsynchronizowane na bieżąco (wpisanie w którymkolwiek miejscu wypełnia
drugie), więc nie trzeba przepisywać ich dwa razy. Region wybrany w
kroku 2 jest też używany do wyprowadzenia adresów API/Message Service
zapisywanych do `config.yaml` (patrz "Częsty problem: 0 urządzeń..."
niżej) - nie trzeba go osobno wybierać w kroku 7.

**Gdzie znaleźć, jeśli już masz projekt:** [developer.tuya.com](https://developer.tuya.com)
→ zaloguj się → **Cloud** (menu boczne) → wybierz projekt z listy →
zakładka **Overview** pokazuje `Access ID/Client ID` oraz
`Access Secret/Client Secret` (kliknij "Show" przy Secret).

**Jeśli nie masz jeszcze projektu:**
1. Załóż konto na developer.tuya.com (darmowe, osobne od konta w
   aplikacji Tuya Smart/Smart Life, którego już używasz do włączników).
2. **Cloud → Create Cloud Project** - dowolna nazwa, region jak najbliższy
   Tobie (np. Europa Centralna - musi być spójny z regionem wybieranym
   później przy imporcie/integracji), typ *Smart Home PaaS* albo
   *Smart Home Basic Edition*.
3. Po utworzeniu: zakładka **Devices → Link Tuya App Account** - zeskanuj
   kod QR aplikacją Tuya Smart/Smart Life - to podpina Twoje realne
   urządzenia pod projekt chmurowy (bez tego import zwróci pustą listę).
4. Zakładka **Service API** - upewnij się, że włączone są co najmniej
   *IoT Core* i *Authorization* (zwykle domyślnie tak).
5. Wróć do zakładki **Overview** po Access ID/Secret.

Poświadczenia wpisywane przy imporcie w kreatorze **nie są nigdzie
zapisywane** - używane jednorazowo do pobrania listy urządzeń, potem
zapominane (w przeciwieństwie do `tuya.cloud` w `config.yaml`, gdzie
zostają trwale, jeśli włączysz integrację kamer).

### Import urządzeń i sterowanie lokalnie/przez chmurę (po pierwszej konfiguracji)

Po skonfigurowaniu bridge'a import i zarządzanie urządzeniami Tuya odbywa
się na jednej stronie **🧩 Wtyczki → Tuya** (`/plugins/tuya`) - jedna
wspólna tabela **Urządzenia**, bez podziału na osobne zakładki/tabele dla
LAN i chmury. Zapisz tam poświadczenia Tuya Cloud (Access ID/Secret/region)
RAZ, potem przycisk **☁ Importuj z Tuya Cloud** pobiera listę urządzeń
jednym kliknięciem, bez wpisywania ich ponownie.

**Wiele kont Tuya Cloud.** Sekcja **"☁ Konta Tuya Cloud"** to lista - można
dodać (i usunąć) dowolną liczbę niezależnych kont, każde z własną nazwą,
Access ID/Secret i regionem. Każde urządzenie chmurowe w tabeli
"Urządzenia" ma pole **"konto Tuya Cloud"** (widoczne w trybie "Przez
chmurę") wybierające, z którego konta korzysta - urządzenie bez wybranego
konta używa pierwszego skonfigurowanego (kompatybilność z konfiguracją
sprzed tej funkcji: pojedyncze, wcześniej zapisane poświadczenia stają się
automatycznie kontem "domyślne"). Import z Tuya Cloud też pyta o konto
(lista rozwijana obok przycisku importu) i oznacza zaimportowane
urządzenia tym kontem. Najczęstszy powód, żeby użyć więcej niż jednego
konta: limit **"Controllable Device Pool"** w Tuya IoT Platform (błąd
"Your controllable device pool quota is insufficient" - patrz niżej) jest
liczony per projekt/konto, niezależnie od tego, ile urządzeń bridge akurat
w danej chwili kontroluje - jego przekroczenie da się obejść, rozkładając
urządzenia na kilka projektów zamiast czekać na rozszerzenie limitu jednego
z nich.

Wyniki skanowania/importu są kolorowane: **🟠 pomarańczowy** - urządzenie
już znane (istnieje w tabeli Urządzenia), **🟢 zielony** - nowe, jeszcze
nieskonfigurowane. Dotyczy to zarówno skanu LAN, jak i importu z Tuya
Cloud.

Każde nowo dodane urządzenie trafia do tabeli **Urządzenia** z polem
**"Tryb sterowania"** (Lokalnie WiFi / Lokalnie Zigbee / Przez chmurę),
które decyduje, jakie kolumny są widoczne/wymagane w tym wierszu.
**Import z Tuya Cloud dodaje KAŻDE urządzenie (poza samą bramką Zigbee)
domyślnie w trybie "Przez chmurę"** - niezależnie od tego, czy wykrył dla
niego komplet danych do sterowania lokalnego (adres IP + `local_key`) albo
bramkę Zigbee, do której się podpina. Import tylko **informuje** o
wykrytych możliwościach (np. "ma komplet danych w LAN", "wygląda na
urządzenie Zigbee przez bramkę X") - nie decyduje za Ciebie, którym
kanałem dane urządzenie ma być sterowane. `local_key`/adres IP i tak
zostają zapisane przy urządzeniu (nawet w trybie chmurowym), więc kiedy
sam zdecydujesz się na sterowanie lokalne, wystarczy kliknąć **"🔄/🌉
Rescan"** w tabeli "Urządzenia" (patrz niżej) - bez ponownego importu.
Jedyny wyjątek to sama bramka Zigbee (nie jest "urządzeniem" z trybem
sterowania) - jej dodanie do sekcji "🐝 Bramki Zigbee" zawsze wymaga
osobnego, świadomego kliknięcia przycisku "🌉 Ustaw jako bramkę Zigbee"
przy wyniku importu.

Żadna z tych operacji (import, skan LAN) nie zapisuje niczego od razu -
dopiero jeden przycisk **"💾 Zapisz urządzenia"** na dole strony zapisuje
całą tabelę naraz, niezależnie od trybu poszczególnych wierszy.

Sterowanie chmurowe jest na start ograniczone do prostych przełączników
on/off (bez ściemniania). **"Kod przełącznika" jest wykrywany automatycznie**,
jeśli pole "Switch code" zostawisz puste - przy pierwszym sterowaniu danym
urządzeniem bridge pobiera z Tuya Cloud listę **funkcji urządzenia**
(`devices/{id}/specifications`, dokładnie te DP, które Tuya gwarantuje jako
zapisywalne) i sam odnajduje wśród nich wszystkie kody pasujące do wzorca
przełącznika (`switch`, `switch_1`, `switch_2`, ..., `switch_led`), po czym
steruje nimi **wszystkimi naraz** w jednej komendzie - dotyczy to zwłaszcza
przełączników wielobwodowych (np. włącznik 2-gniazdowy sterujący dwiema
żarówkami pod jednym ID urządzenia), gdzie ręcznie podany, pojedynczy kod
(`switch_1`) sterowałby tylko jednym obwodem. Celowo NIE korzystamy do tego
z samego bieżącego stanu urządzenia (`getstatus`) - potrafi on raportować
też kody tylko-do-odczytu, które wyglądają jak przełącznik, ale nie są
zapisywalne; wysłanie takiego kodu razem z prawdziwym przełącznikiem w
jednej komendzie odrzucałoby całą paczkę błędem Tuya Cloud "command or
value not support" (dotyczyło to np. ściemniaczy z dodatkowym,
niezapisywalnym statusem przełącznika). Jeśli z jakiegoś powodu lista
funkcji nie jest dostępna, bridge spada do starszej heurystyki opartej na
`getstatus`, a gdy i to zawiedzie - do domyślnego `switch_1`. Wynik
wykrywania jest zapamiętywany (nie odpytuje ponownie przy każdym
sterowaniu). Pole "Switch code" nadal można ustawić ręcznie, żeby
wymusić dokładnie jeden konkretny kod (np. gdy zależy Ci na sterowaniu
tylko JEDNYM z kilku obwodów) - sprawdź faktyczne kody w zakładce
**Cloud Debugging** na developer.tuya.com, wybierając swoje urządzenie.

Skan sieci LAN dopasowuje też odwrotnie - jeśli skanowane urządzenie ma ID
znane z wcześniejszego importu Tuya Cloud, jego nazwa pojawia się
automatycznie zamiast gołego ID.

Urządzenie sterowane przez chmurę może z czasem stać się dostępne
lokalnie (zmiana routera/WiFi, przeniesienie bridge'a do tej samej sieci
co urządzenie, albo dopisanie jego bramki Zigbee do configu) - zamiast
robić import od nowa, na tej samej stronie są dwa przyciski **"🔄 Rescan"**
(WiFi i Zigbee, patrz niżej), z których każdy trzeba kliknąć osobno i
świadomie - żaden zwykły skan LAN sam z siebie nie zmienia trybu
sterowania już skonfigurowanego urządzenia. Rescan ponownie odpytuje Tuya
Cloud i skanuje LAN wyłącznie dla wierszy w trybie "Przez chmurę" i dla
każdego, dla którego udało się teraz znaleźć komplet danych (adres IP +
`local_key` dla wariantu WiFi, albo już skonfigurowaną bramkę dla wariantu
Zigbee), przełącza tryb sterowania tego wiersza i wypełnia odpowiednie
pola (opis pól DP, jeśli był już pobrany, zostaje przy urządzeniu) -
wystarczy potem kliknąć **"💾 Zapisz urządzenia"**.

**Skan trwa ok. 18 sekund - to normalne, nie oznacza zawieszenia.**
Tuya rozgłasza się w sieci LAN cyklicznie, nie w sposób ciągły, więc
skan musi nasłuchiwać broadcastu UDP przez pewien czas, żeby złapać
wszystkie urządzenia (dokładnie tak samo działa ręczne uruchomienie
`python -m tinytuya scan` - jego domyślny czas nasłuchu to też 18s).
Każdy z czterech przycisków skanujących sieć (🔍 Skanuj sieć, ☁
Importuj z Tuya Cloud, 🔄 Rescan WiFi, 🌉 Rescan Zigbee) rzeczywiście tyle
czeka - jeśli
wcześniej u Ciebie kończyły się od razu z pustym wynikiem mimo
działających urządzeń widocznych w samym `tinytuya`, to był błąd w
bridge'u (czas nasłuchu skrócony do 1s zamiast 18s), naprawiony.

**Skan LAN (broadcast UDP) nie zawsze dociera do bridge'a** - typowo, gdy
bridge działa w kontenerze Docker bez trybu `network: host`, albo gdy
urządzenia Tuya są w innej podsieci/VLAN-ie niż bridge. W takiej sytuacji
"🔍 Skanuj sieć" i "🔄 Rescan" nic nie znajdą, mimo że urządzenia
normalnie działają. Sekcja **"Zakresy/adresy IP do skanowania"** (jedno
wspólne ustawienie na tej samej stronie) pozwala podać ręcznie adresy IP
i/albo zakresy CIDR (np.
`192.168.1.0/24`, albo pojedynczy adres `192.168.1.50`) - z takim
zakresem oba przyciski skanowania (LAN i Rescan) dodatkowo aktywnie
łączą się (TCP) z każdym adresem w zakresie zamiast polegać wyłącznie na
broadcaście (`tinytuya` `forcescan`). Dotyczy to WYŁĄCZNIE urządzeń,
których ID+`local_key` już znamy (skonfigurowanych ręcznie albo
zaimportowanych z Tuya Cloud) - to metoda na odnalezienie adresu IP
znanego urządzenia, nie na wykrycie zupełnie nowych, nieznanych urządzeń
(do tego nadal służy zwykły skan broadcastu). Skan aktywnego zakresu jest
wolniejszy niż sam broadcast (łączy się po kolei z każdym adresem w
zakresie), więc warto podawać możliwie wąski zakres (konkretny adres albo
mała podsieć) zamiast całego `/16` - a nawet zamiast całego `/24` (256
adresów): tak szeroki, aktywny skan potrafi na chwilę zakłócić komunikację
z już połączonymi urządzeniami Tuya (błędy typu "Check device key or
version" na innych urządzeniach w trakcie skanowania). Zapis zakresu
szerszego niż 64 adresy (mniej niż `/26`) pokazuje o tym ostrzeżenie, ale
nadal pozwala go zapisać.

Jeśli skan aktywnego zakresu kończy się w logu wpisem "Skan LAN podczas
importu z Tuya Cloud nie powiódł się" z `KeyError: 'name'` w środku
tracebacku (biblioteka `tinytuya`, `scanner.py: found_key()`) - to nasz
błąd, nie ograniczenie samej biblioteki: `tinytuya` odczytuje pole `name`
z listy znanych urządzeń bez zabezpieczenia `.get()`, a bridge do niedawna
budował tę listę bez tego pola. Naprawione - import od razu przekazuje
komplet danych (`id`, `key`, `name`) każdego znanego urządzenia.

### Częsty problem: import zwraca 0 urządzeń (albo błąd 401 na kamery) mimo poprawnych danych

Najczęstsza przyczyna to **niedopasowanie regionu** - Tuya Cloud wymaga,
żeby wybrany region odpowiadał *Data Center* faktycznie przypisanemu do
Twojego konta w aplikacji Tuya Smart/Smart Life (widoczne w apce:
**Ustawienia konta → Merge Account/Account and Security** - tam pokazany
jest region konta). Wybranie innego regionu w kreatorze niż faktyczny
region konta skutkuje albo pustą listą urządzeń, albo błędem
uwierzytelniania na kanale powiadomień (Pulsar/Message Service) dla
integracji kamer, mimo że Access ID/Secret same w sobie są poprawne.

Sprawdź też:
1. Czy w projekcie wykonano **Devices → Link Tuya App Account** (zeskanowanie
   kodu QR) - bez tego projekt nie "widzi" żadnych urządzeń.
2. Czy w zakładce **Cloud → Twój projekt → Message Service** widoczna jest
   aktywna subskrypcja (potrzebna dla integracji kamer/Pulsar w kroku 7) -
   tam też znajdziesz FAKTYCZNY adres serwera Pulsar dla Twojego projektu,
   przydatny, jeśli region nie jest jednym z podstawowych czterech
   (Europa Centralna/USA Zachodnie/Chiny/Indie - dla pozostałych kreator
   celowo NIE zgaduje adresu, patrz komentarz w `setup.html`).
3. **Kliknij "🐛 Pokaż debug"** w kreatorze przed próbą importu - panel na
   dole pokaże dokładną odpowiedź serwera (kod błędu Tuya, treść komunikatu)
   zamiast tylko "0 urządzeń", co zwykle od razu wskazuje przyczynę.

### Częsty problem: "Check device key or version" mimo poprawnego local_key

Dwie niezależne przyczyny dają dokładnie ten sam, mylący komunikat z
biblioteki `tinytuya` (`Check device key or version` - biblioteka nie
odróżnia złego klucza od złej wersji protokołu):

1. **Wyścig na współdzielonym połączeniu bramki Zigbee** - jeśli błąd
   pojawia się MASOWO, na wszystkich urządzeniach jednej bramki naraz, w
   KAŻDYM cyklu odpytywania - to był realny bug w tym projekcie (naprawiony):
   podurządzenia jednej bramki dzielą jedno gniazdo TCP, a bez serializacji
   dwa równoległe odpytania psuły sobie nawzajem połączenie. Upewnij się, że
   masz wersję z tą poprawką (`TuyaLocalController` blokuje ruch per bramka).
2. **Niewidoczna spacja/nowa linia w `id`/`local_key`/adresie IP** -
   szczególnie łatwe do złapania przy kopiowaniu z konsoli Tuya IoT, wyniku
   `python -m tinytuya wizard`, albo przy edycji/imporcie paczki YAML z
   kopii zapasowej (import YAML **nie przechodzi** przez te same pola
   formularza co panel, więc automatyczne przycinanie białych znaków w
   przeglądarce go nie obejmuje). Bridge sam przycina (`.strip()`) `id`,
   `local_key` i adres IP tuż przed przekazaniem ich do `tinytuya` - dla
   urządzeń lokalnych, bramek Zigbee i danych logowania do Tuya Cloud - więc
   to konkretne źródło błędu jest wyeliminowane niezależnie od tego, skąd
   pochodzi config. To samo dotyczy kodu integracji/klucza szyfrowania
   Satela (`SatelIntegraClient`).

### Częsty problem: "Network Error: Unable to Connect" (urządzenie/bramka Zigbee)

W odróżnieniu od "Check device key or version" (klucz/wersja protokołu
złe, ale urządzenie ODPOWIADA), `Network Error: Unable to Connect` to
błąd na poziomie samego gniazda TCP - `tinytuya` w ogóle nie zdołał się
połączyć z adresem IP. **Bridge sam diagnozuje to po wyczerpaniu 3 prób** -
w logu, obok standardowego `wyczerpano próby (3)`, pojawia się dodatkowa
linia `diagnostyka: ...` z wynikiem szybkiego, niezależnego testu TCP na
porcie `6668`:

- **Dla urządzenia łączącego się przez bramkę Zigbee diagnostyka sonduje
  adres IP BRAMKI, nie samego urządzenia** - podurządzenie Zigbee nie ma
  własnego adresu IP w sieci, cały jego ruch i tak idzie przez `parent`
  (obiekt bramki) i jego jedno gniazdo TCP (patrz sekcja o serializacji
  odpytywania niżej). Jeśli diagnostyka pokazuje `timeout`/`nieosiągalny`
  dla adresu bramki - **sprawdź samą bramkę**, nie urządzenie: czy jest
  zasilona i online, czy jej adres IP się nie zmienił (typowe po
  restarcie routera bez rezerwacji DHCP). Jeśli TYLKO jedno urządzenie
  pod bramką ma ten błąd, a inne pod tą samą bramką działają - błąd
  najpewniej nie jest sieciowy (sprawdź `cid` urządzenia).
- **`odpowiada (TCP OK)`** w diagnostyce, mimo błędu połączenia z
  perspektywy `tinytuya` - port jest osiągalny, ale problem leży gdzie
  indziej (zła wersja protokołu, urządzenie właśnie się restartuje w
  trakcie próby). Nie jest to problem sieciowy - sprawdź wersję protokołu
  (`version`) w wierszu urządzenia/bramki.
- **`aktywnie ODRZUCA połączenie`** - coś odpowiada na tym adresie IP, ale
  nic nie nasłuchuje na porcie `6668` w tej chwili - zwykle urządzenie w
  trakcie restartu/aktualizacji firmware, spróbuj ponownie za chwilę.
- **Adres IP bramki/urządzenia się zmienił** - najszybsza naprawa to
  zakładka 🧩 Wtyczki → Tuya, przycisk **"🔍 Skanuj sieć LAN"** (znajdzie
  nowy adres po ID) albo **"🔄 Rescan"** dla urządzeń chmurowych - żaden z
  tych przycisków nie zmienia trybu sterowania automatycznie (patrz sekcja
  o imporcie wyżej), ale zawsze można ręcznie wpisać znaleziony adres IP w
  polu "adres IP" wiersza bramki i zapisać.

## Lokalny broker MQTT

Zarówno eBUS (`ebusd`), jak i opcjonalnie Home Assistant potrzebują
brokera MQTT. Jeśli nie masz jeszcze żadnego działającego (np. już
używanego przez inne urządzenia w domu), kreator (krok 3, przełącznik
"Uruchom lokalny broker MQTT dla mnie") skonfiguruje adres na
`127.0.0.1:1883` za Ciebie - **ale sam broker trzeba uruchomić ręcznie**,
jedną z dwóch metod (kreator celowo nie wykonuje poleceń systemowych z
poziomu przeglądarki):

**A) Bezpośrednio na RPi:**
```bash
sudo apt update && sudo apt install -y mosquitto
sudo systemctl enable --now mosquitto
```

**B) W Dockerze** (jeśli tak wdrażasz bridge - patrz sekcja "Uruchomienie
w Dockerze" niżej), profil `broker` w `docker-compose.yml`:
```bash
docker compose --profile broker up -d mosquitto
```

W obu przypadkach broker nasłuchuje na porcie `1883` bez hasła/TLS.
Wariant Docker słucha w całej sieci lokalnej, bo urządzenia z LAN
(ebusd, wmbusmeters, ESP itd.) wysyłają do niego dane. Przez tematy
`.../set` (discovery Home Assistanta) da się sterować wyjściami Satel i
urządzeniami Tuya, dlatego portu `1883` nie wolno przekierowywać na
routerze do internetu. Broker z `apt` (Debian/Ubuntu, Mosquitto 2.x) bez
dodatkowej konfiguracji słucha tylko na `localhost` - żeby przyjmował
dane z LAN, dodaj w `/etc/mosquitto/conf.d/lan.conf` linie
`listener 1883` i `allow_anonymous true`. Sam `ebusd` (fizyczne
podłączenie do magistrali eBUS kotła) konfigurujesz niezależnie od tego
wyboru - patrz sekcja "eBUS / ebusd" niżej.

## eBUS / ebusd (dane z kotła Wolf)

**Profil Wolf FGB-28 w Satuy.** W zakładce Wtyczki → eBUS kliknij
„Dodaj profil Wolf FGB-28”. Satuy uzupełni formularz o maksymalnie 15
czujników z [profilu](plugins/ebus/wolf_fgb28.yaml). Używa zapisanego
prefiksu odczytu ebusd i pomija zajęte nazwy oraz tematy, także w ukrytych
wierszach. Sprawdź podsumowanie i wybierz „Zapisz czujniki”. Nowe wpisy
mają włączoną historię, a publikację MQTT i przekazywanie do Tuya wyłączone.
Profil zakłada JSON ebusd i nazwy tematów z konfiguracji Wolf. Nie wysyła
poleceń do kotła. Jeśli temat mieszacza obsługuje już TempFloor, Satuy
zachowa ten wybór i pominie MixerStatus.

> Do zebrania pełnych danych z działającego kotła (nieznane komunikaty,
> surowy ruch z magistrali, znaczniki zmian z panelu) służy skrypt
> `tools/ebusd_collect.sh` - instrukcja w [tools/EBUSD_COLLECT.md](tools/EBUSD_COLLECT.md).

Zainstaluj i skonfiguruj `ebusd` (https://github.com/john30/ebusd) osobno,
z wyjściem po MQTT:

```bash
ebusd --mqtthost=127.0.0.1 --mqttport=1883 --mqtttopic=ebusd \
      -d /dev/ttyUSB0 --scanconfig
```

### Jak znaleźć listę dostępnych pól Twojego kotła

Zanim uzupełnisz `ebus.sensors` w `config.yaml`, sprawdź, jakie pola
faktycznie wykrył ebusd dla Twojego kotła Wolf:

```bash
ebusctl find -d
```

Zwraca listę WSZYSTKICH dostępnych pól razem z ich bieżącymi wartościami,
np.:
```
! bai FlowTemp = 38.38;ok
! bai FlowTempDesired = 38.50
! bai HwcDemand = no
! bai PumpHours = 296
```
Format to `circuit pole = wartość`. Żeby dowiedzieć się, na jakim temacie
MQTT dane pole jest publikowane, sprawdź konfigurację MQTT ebusd (domyślnie
`<mqtttopic>/<circuit>/<pole>`, np. `ebusd/bai/FlowTemp`) albo podsłuchaj
ruch bezpośrednio: `mosquitto_sub -h 127.0.0.1 -t 'ebusd/#' -v`.

Dokładnie to ostatnie (podsłuchanie ruchu MQTT) robi automatycznie
przycisk **"🔍 Rozpocznij nasłuch"** na stronie `/plugins/ebus` -
wygodna podpowiedź w przeglądarce zamiast SSH + `mosquitto_sub`. Nasłuch
działa **w tle do 5 minut** (żądanie wraca od razu, wykryte tematy
dopisują się na bieżąco jako nowe wiersze w miarę wykrywania - nie trzeba
czekać na koniec) - dłuższe okno łapie też pola publikowane rzadziej niż
co kilka sekund; zamknięcie/odświeżenie strony nie przerywa nasłuchu w
tle, można wrócić później albo zatrzymać go od razu przyciskiem
"Zatrzymaj teraz". Wciąż tylko podpowiedź, nie pełna lista - `ebusctl
find -d` daje pełniejszy, ale ręczny obraz.

### Jak wybrać, co dokąd trafia

Dwie równoważne drogi - wybierz wygodniejszą:

**A) Panel webowy** (`/plugins/ebus` - link "⚙ Konfiguruj" na karcie eBUS
w zakładce 🧩 Wtyczki): tabela z listą czujników, gdzie każdy ma
trzy niezależne przełączniki (Historia / MQTT / Tuya) i pole na kod DP.
Można dodawać/usuwać czujniki bez dotykania pliku ręcznie. **Zmiany
działają automatycznie w ciągu ok. 1-2s, bez restartu bridge'a** (patrz
"Zmiany działają od razu - bez restartu Dockera" niżej).

**B) Ręczna edycja `sensors.yaml`** (skopiuj z `sensors.example.yaml`):

```yaml
sensors:
  - name: kociol_temp_zasilania
    label: "Temperatura zasilania"
    mqtt_topic: "ebusd/bai/FlowTemp"
    targets:
      history: true              # widoczny w panelu (wykres + status)
      mqtt_publish: true          # publikowany dalej po MQTT (home/boiler/...)
      tuya_virtual_device: true   # wysyłany też do wirtualnego urządzenia Tuya
      tuya_dp: "101"               # kod DP na tym urządzeniu (patrz sekcja niżej)
```

Obie drogi operują na TYM SAMYM pliku (`sensors.yaml`) - można zacząć od
ręcznej edycji, a potem donastrajać z panelu, albo odwrotnie. Ten plik
jest celowo OSOBNY od `config.yaml` (który zawiera dane połączenia i
poświadczenia) - dzięki temu edytor webowy nigdy nie dotyka i nie
nadpisuje komentarzy ani ustawień w głównym configu.

Nie ma już globalnego przełącznika "tryb mqtt czy tuya" - to, co trafia do
Tuya, MQTT, a co zostaje tylko w lokalnym panelu, ustawiasz **osobno dla
każdego pola z osobna**. Pola tekstowe (np. status palnika: `"heating"` /
`"idle"`) też działają - trafiają do statusu w panelu i mogą iść dalej po
MQTT, ale NIE do wykresu historycznego (wymaga liczby) ani do Tuya, jeśli
DP po stronie Tuya oczekuje typu liczbowego.

### Sterowanie nastawami (bezpieczna lista)

Na stronie wtyczki eBUS jest sekcja **Sterowanie**. Można tam zapisać tylko
parametry, których zapis podpatrzono na magistrali i przetestowano z odczytem
zwrotnym (lista `SAFE_CONTROLS` w `bridge/ebus_control.py`). Na razie jest to:

| id | parametr | zakres | zapis | potwierdzenie |
|---|---|---|---|---|
| `room_setpoint` | zadana temperatura pokojowa podłogówki, RM-2 / BM-2 (param 0x0117) | 15-26 °C co 0,5 | `ebusd/rm2/TempRoomSet/set` (85, 5023) | `ebusd/bm/Temp_ECO_ABS` (85, 5022) |
| `radiator_setpoint` | zadana temperatura pokojowa grzejników, BM-2 obwód bezpośredni (param 0x277d) | 15-26 °C co 0,5 | `ebusd/bm/RadiatorRoomSet/set` (35, 5023) | `ebusd/bm/RadiatorRoomSet` (35, 5022) |
| `dhw_setpoint` | zadana temperatura CWU, BM-2 (param 0x0013) | 40-60 °C co 1 | `ebusd/bm/DhwSet/set` (35, 5023) | `ebusd/bm/DhwSet` (35, 5022) |

Wymaga definicji `w,rm2,TempRoomSet` w `75.csv` oraz `RadiatorRoomSet` i `DhwSet` w `config_bm2.csv` ebusd. ebusd przy tym zapisie
zgłasza `read timeout` (BM-2 tylko potwierdza telegram) - to normalne, o
powodzeniu decyduje odczyt zwrotny, ponawiany do 4 razy. Między zapisami tego
samego parametru musi minąć 10 s. Panel RM-2 przejmuje nową wartość z BM-2 po
kilku-kilkunastu minutach. API: `GET /api/plugins/ebus/controls`,
`POST /api/plugins/ebus/controls/<id>` z `{"value": 21.5}` (wymaga logowania).

### Tryb `--mqttjson` ebusd (kilka pól na jeden temat)

Domyślnie ebusd publikuje **jedno pole na jeden temat MQTT**, czystym
tekstem (np. temat `ebusd/bai/FlowTemp`, treść `"22.5"`) - dokładnie to,
czego oczekuje przykład wyżej. Jeśli jednak uruchomiłeś `ebusd` z opcją
`--mqttjson`, część tematów (zwłaszcza na poziomie CAŁEGO OBWODU, np.
`ebusd/hc1`) publikuje zamiast tego **obiekt JSON z kilkoma polami naraz**,
np.:

```json
{"MixerStatus": {"value": "on"}, "TempFloor": {"value": 21.3}}
```

Bridge rozpoznaje ten format automatycznie i wyciąga liczbę/tekst z
`"value"` zamiast pokazywać surowy JSON jako "wartość" czujnika:
- **temat z JEDNYM polem** (`{"FlowTemp": {"value": 22.5}}`) - działa bez
  żadnej dodatkowej konfiguracji, pole wybiera się samo.
- **temat z KILKOMA polami** (jak `ebusd/hc1` wyżej) - trzeba wskazać,
  które pole wziąć, przez opcjonalne pole **`mqtt_field`** (nazwa panelu:
  "pole JSON") przy czujniku - w kreatorze/panelu to drugie, mniejsze pole
  pod tematem MQTT, w `sensors.yaml`:
  ```yaml
  - name: kociol_temp_podlogowa
    label: "Temperatura podłogowa (obwód 1)"
    mqtt_topic: "ebusd/hc1"
    mqtt_field: "TempFloor"
    targets: { history: true, mqtt_publish: true, tuya_virtual_device: false, tuya_dp: "" }
  ```
  Bez `mqtt_field` na temacie z kilkoma polami czujnik po prostu nie
  dostaje nowych wartości (w logach bridge'a pojawi się czytelne
  ostrzeżenie z listą dostępnych pól w tej wiadomości) - to świadomy wybór
  zamiast zgadywania, które pole miałeś na myśli. Implementacja:
  `EbusMqttListener._parse_payload()` w `bridge/ebus_client.py`.
- **temat z kilkoma polami, gdzie KAŻDE pole ma zarówno `"name"`, jak i
  `"value"`** (typowe dla ebusd przy odczycie CAŁEJ wiadomości/definicji
  na raz, np. `{"0": {"name": "N_A", "value": 5.0}, "1": {"name":
  "TempOutdoor", "value": 17.699}, ...}`) - bez `mqtt_field` bridge NIE
  odrzuca takiej wiadomości jak zwykłego przypadku "kilka pól", tylko
  łączy wszystkie nazwane pola w jeden czytelny tekst, np.
  `"TempOutdoor: 17.699 | TempDhwSet: 10.0"` (pola nazwane `"N_A"` -
  placeholder ebusd dla nieużywanych/nienazwanych slotów - są pomijane).
  Wygodne do podglądu całej wiadomości na raz bez konfigurowania osobnego
  czujnika na każde pole; jeśli zależy Ci na historii/alarmach progowych/
  publikacji do Tuya dla KONKRETNEGO pola z takiej wiadomości, nadal
  ustaw `mqtt_field` na numer tego pola (np. `"1"`) - wtedy zadziała jak
  zwykłe wyciąganie jednej wartości opisane wyżej.

## Rotacja i backup bazy

`bridge_history.db` rosłaby w nieskończoność bez czyszczenia (odczyty z
kotła co kilkadziesiąt sekund, zdarzenia ruchu, itd.). Domyślnie bridge
**sam, automatycznie** czyści dane starsze niż 180 dni raz na dobę
(konfigurowalne, sekcja `maintenance` w `config.yaml`) - zero dodatkowej
konfiguracji potrzebnej "z pudełka".

**Ważne rozróżnienie**: aktywne alerty i oczekujące komendy (jeszcze nie
wykonane przez bridge) NIGDY nie są usuwane niezależnie od wieku -
reprezentują bieżący stan systemu, nie historię. Usuwane są tylko
zakończone/rozwiązane wpisy starsze niż próg.

Po czyszczeniu bridge robi `VACUUM`, żeby faktycznie zwolnić miejsce na
dysku - samo `DELETE` w SQLite nie zmniejsza pliku, tylko oznacza miejsce
jako wolne do ponownego użycia wewnątrz tego samego pliku.

### Backup (domyślnie wyłączony)

```yaml
maintenance:
  backup_enabled: true
  backup_dir: "backups"       # NAJLEPIEJ punkt montowania sieciowego dysku/NAS
  backup_keep_count: 7
```

Backup korzysta z wbudowanego API SQLite (`Connection.backup()`) - bezpieczny
nawet gdy bridge jednocześnie zapisuje do bazy, w przeciwieństwie do zwykłego
`cp`, które mogłoby złapać niespójny stan w trakcie zapisu. **Ważne**: backup
na TĘ SAMĄ kartę SD co baza źródłowa nie chroni przed awarią samej karty -
ustaw `backup_dir` na zamontowany dysk sieciowy/NAS, jeśli backup ma być
realną ochroną, a nie tylko wygodą przy przypadkowym błędzie w danych.

### Alternatywa: cron zamiast wbudowanego mechanizmu

Jeśli wolisz pełną kontrolę nad porą uruchomienia (np. dokładnie w nocy,
niezależnie od tego kiedy wystartował proces bridge'a) albo chcesz to
rozdzielić od głównego procesu:

```yaml
maintenance:
  run_in_process: false   # wyłącz wbudowany mechanizm
```

```bash
# crontab -e
0 3 * * * /home/pi/satel_tuya_bridge/venv/bin/python /home/pi/satel_tuya_bridge/maintenance.py --config /home/pi/satel_tuya_bridge/config.db >> /home/pi/satel_tuya_bridge/maintenance.log 2>&1
```

## Wirtualne urządzenie Tuya dla danych z kotła — czy warto?

Krótko: **jeśli nie musisz koniecznie widzieć temperatury kotła w aplikacji
Tuya, wybierz tryb `mqtt`** w `boiler_output.mode`. Jest prostszy, stabilny,
lokalny i łatwo się integruje z Home Assistant/Node-RED/dashboardem.

Tryb `tuya_virtual_device` działa, ale ma realne ograniczenia:
- wymaga konta deweloperskiego Tuya i ręcznego utworzenia "Virtual Device"
  w Tuya IoT Platform (funkcja pomyślana do testowania integracji, nie
  jako trwałe rozwiązanie smart-home),
- może przestać działać przy zmianach zasad Tuya dla kont deweloperskich,
- kod w `bridge/boiler_output.py` tylko AKTUALIZUJE istniejące urządzenie -
  samo utworzenie robisz ręcznie w panelu Tuya.

Możesz też ustawić `mode: "both"` i mieć oba na raz.

### Jak utworzyć wirtualne urządzenie Tuya (krok po kroku)

1. **Załóż konto na [developer.tuya.com](https://developer.tuya.com)** -
   osobne od konta w aplikacji Tuya Smart/Smart Life, którego już używasz
   do włączników.
2. **Utwórz projekt Cloud Development**: `Cloud > Development > Create
   Cloud Project`. Wybierz typ *Smart Home* i region zgodny z Twoim
   kontem aplikacji (np. Europa Zachodnia). Zapisz **Access ID** i
   **Access Secret** - trafiają do `config.yaml` (`tuya.cloud`).
3. **Powiąż projekt ze swoim kontem w aplikacji**: `Devices > Link Tuya
   App Account`, zeskanuj QR kod aplikacją Tuya Smart/Smart Life. Dzięki
   temu wirtualne urządzenie będzie widoczne w Twojej normalnej aplikacji,
   nie tylko w panelu deweloperskim.
4. **Dodaj wirtualne urządzenie**: `Devices > All Devices > Add Device >
   Add Virtual Device`. Z katalogu *Products on TuyaGo* wybierz najbliższy
   typ czujnika, np. kategorię *Temperature & Humidity Sensor*.
5. **Odczytaj `device_id` i kody DP**: w widoku *Debug Device* znajdziesz
   ID urządzenia oraz listę Data Points (np. `va_temperature`) - to
   wpisujesz przy odpowiednim czujniku w `ebus.sensors[].targets.tuya_dp` w
   `config.yaml`.
6. **Subskrybuj i autoryzuj API "IoT Core"**: `Service API` -> subskrybuj
   *IoT Core* (darmowy tier wystarczy), potem *Authorize* w Project
   Overview - inaczej wywołania z bridge'a zwrócą błąd autoryzacji.
7. **Ustaw `boiler_output.mode: "tuya_virtual_device"` (lub `"both"`)** -
   `TuyaVirtualDevicePublisher` w `bridge/boiler_output.py` zacznie
   wysyłać aktualizacje bez zmian w kodzie.

**Zastrzeżenie**: to oficjalnie funkcja deweloperska/debugowa Tuya, nie w
pełni "produkcyjna". Jeśli po wdrożeniu okaże się niestabilna, tryb `mqtt`
daje ten sam efekt praktyczny (widoczność danych, możliwość automatyzacji)
bez tego ryzyka.

## Panel webowy (historia, filtrowanie, alarmy)

Dane historyczne (odczyty z kotła, log zdarzeń ruchu/światła/kamer, alarmy
progowe) trafiają do lokalnej bazy **SQLite** (`bridge_history.db`,
współdzielonej przez główny proces bridge'a i panel).

Świadomie **nie** użyto InfluxDB/Grafany - te napisane są w Go i nie mają
oficjalnych binarek dla architektury ARMv6 (RPi Zero W/oryginalne Zero).
Panel poniżej daje praktycznie te same możliwości (wykresy historyczne,
filtrowanie po czujniku/typie zdarzenia/zakresie czasu, baner aktywnych
alarmów) - cały render wykresów robi przeglądarka (Chart.js), RPi tylko
serwuje dane z SQLite przez lekki Quart + Hypercorn (ASGI).

Uruchomienie (osobny proces od głównego bridge'a):

```bash
python -m dashboard.app --config config.db --port 8090
```

Panel dostępny pod `http://<adres-rpi>:8090/` - **wymaga zalogowania od
razu, przed zobaczeniem czegokolwiek** (patrz sekcja "Bezpieczeństwo
panelu" niżej). Górny pasek ma pięć zakładek:

- **🗺 Mapa** (`/`, też `/map`) - interaktywny plan domu na żywo: ikony
  czujek i włączników ze stanem (zielona = aktywna), wartości liczbowe
  czujników nad ikonami, temperatura pomieszczeń przypisanych do obwodu
  grzewczego i ustawianie jej z panelu bocznego, tryb 🎛 Sterowanie
  (klik przełącza włącznik Tuya), karty włączników/urządzeń AGD, wykres
  historii wybranych czujników i własne wykresy. Plan można obracać
  (⟲ ⟳, co 15°) i przełączyć w **🧊 3D** (perspektywa ze ścianami,
  przeciąganie tła obraca i pochyla widok) - bez dodatkowych bibliotek
  (CSS 3D), ustawienie pamięta przeglądarka. Plan rysuje się w
  Ustawienia -> Mapa albo wczytuje z pliku JSON (**📥 Importuj plan**;
  **📤 Eksportuj** = kopia zapasowa mapy). Drzwi, okna i brama
  (🅿️) leżą w ścianie: w 3D rysują się jako otwory (okno = przeszklenie
  od parapetu, drzwi/brama od podłogi). W pliku JSON element może mieć
  `"wall": [x1, y1, x2, y2]` - dokładny odcinek ściany z otworem.
  Pomieszczenie przypisane do obwodu grzewczego pokazuje stan ogrzewania:
  🔥 grzeje (temperatura niższa od zadanej o więcej niż 0,3°C - obrys
  pulsuje), ✓ temperatura osiągnięta albo ⏸ dane nieaktualne (odczyt
  starszy niż 30 min).
- **🔒 Alarm** (`/alarm`) - uzbrajanie/rozbrajanie stref, czujki i wyjścia
  Satel, wirtualne wejścia, naruszenia, wykres aktywności alarmowej,
  dziennik zdarzeń i historia alarmów.
- **⚡ Energia** (`/energy`) - zużycie i koszty prądu: wynik dla okresu,
  okresy rozliczeniowe, cykle dni/tygodni/miesięcy, wykresy dzienne
  i własne wykresy.
- **🔥 Ogrzewanie** (`/heating`) - obwody grzewcze (wybierasz obwód i
  ustawiasz jego temperaturę), ciepła woda (CWU), wszystkie czujniki
  temperatury i wykresy. Obwód = nazwa + czujnik temperatury + czujnik
  odczytu zadanej + dodatkowe czujniki + sterowanie z zamkniętej listy
  bezpiecznych zapisów eBUS (patrz "Sterowanie nastawami"); konfiguracja
  w dolnej sekcji strony (`/api/config/heating`, dokument `heating`
  w config_store). Zmiana temperatury CWU i jednorazowe ładowanie CWU
  pojawią się, gdy odpowiedni zapis zostanie podpatrzony i dodany do
  bezpiecznej listy.
- **⚙ Ustawienia** - podzakładki **🧩 Wtyczki** (`/plugins`),
  **🎬 Automatyzacje** (`/automations`), **🔀 Flow** (`/flows`),
  **🏠 Mapa** (`/settings/map` - rysowanie planu, ikony, meble,
  przypisanie obwodu grzewczego do pomieszczenia), **⚙ Ogólne**
  (`/system` - zdrowie połączeń, konta, logi, restart, kopia zapasowa)
  i **💰 Koszty** (`/plugins/energy_cost` - liczniki, taryfy, ceny,
  START LICZNIKA; widoczne, gdy skonfigurowano licznik).

### Wykres historii czujników

Na zakładce 🗺 Mapa, pod planem: lista wielokrotnego wyboru wszystkich
czujników z historią (zaznacz kilka z Ctrl/Cmd, żeby nałożyć je na jeden
wykres) i zakres 6 h - 30 dni. Wybór zapamiętuje przeglądarka.

### Zakładka 🧩 Wtyczki - eBUS, Satel, Tuya bez edycji YAML-a

Każda integracja ma **własną stronę** pod `/plugins/<id>` (link
"⚙ Konfiguruj" z przeglądu `/plugins`, patrz sekcja "Zakładka 🧩 Wtyczki -
jeden przegląd wszystkich integracji" niżej) - host/port/klucze POŁĄCZENIA
i lista czujników/stref/urządzeń tej integracji żyją teraz na TEJ SAMEJ
stronie (osobne sekcje, osobne przyciski zapisu - dawna wspólna zakładka
"⚙ Ustawienia"/"🔌 Połączenia" została rozdzielona, żeby konfiguracja
każdej integracji była w jednym, oczywistym miejscu):

- **`/plugins/ebus`** - sekcja "🔌 Połączenie" (adres/port brokera MQTT
  `ebusd`, temat publikacji stanu kotła) i sekcja "Czujniki" (`sensors.yaml`)
  z przyciskiem **"🔍 Rozpocznij nasłuch"**: nasłuchuje w tle do 5 minut na
  skonfigurowanym brokerze MQTT i dopisuje wiersz dla każdego tematu, na
  który `ebusd` w tym czasie coś opublikował - **to podpowiedź, nie pełna
  lista pól** (rzadziej publikowane pola mogą się nie pojawić za pierwszym
  razem - kliknij ponownie albo dodaj ręcznie, patrz "Jak znaleźć listę
  dostępnych pól" niżej).
- **`/plugins/satel`** - sekcja "🔌 Połączenie" (host/port centrali, klucz
  integracji - opcjonalny, patrz "Panel tylko do odczytu bez klucza
  integracji" niżej - klucz/tryb szyfrowania, tryb wirtualnych wejść IP) i
  sekcja "Strefy, wyjścia, wejścia IP, partycje" (`satel_fields.yaml`) z
  przyciskiem **"🔍 Wykryj aktywne strefy/wyjścia"** (jak w kreatorze):
  protokół integracji Satela nie udostępnia listy WSZYSTKICH skonfigurowanych
  stref/wyjść wraz z nazwami (ograniczenie protokołu, nie da się tego
  obejść), więc przycisk nasłuchuje 30 sekund i notuje numery, które w tym
  czasie FIZYCZNIE zmienią stan (otwórz/zamknij drzwi i okna, wywołaj
  czujki ruchu, załącz wyjście) - dodaje je jako nowe wiersze niżej, nadaj
  im nazwę i zapisz. Strefy, które nie zmienią stanu w tym oknie, trzeba
  dodać ręcznie (numer z DLOADX) - host/port centrali brane są automatycznie
  z zapisanego już `config.yaml` (nie trzeba ich przepisywać z sekcji
  "Połączenie" wyżej). Każda strefa/wyjście ma dodatkowo **opcjonalny
  "rodzaj"** (np. drzwi/okno/ruch/dym/zalanie/wibracja/sabotaż dla wejść,
  syrena/przekaźnik/oświetlenie/brama/ogrzewanie dla wyjść) - czysto
  opisowy, dokłada tylko ikonę i etykietę rodzaju na panelu głównym
  (zielone OK/czerwone naruszone zostaje bez zmian niezależnie od
  wybranego rodzaju).
- **`/plugins/tuya`** - jedna wspólna strona dla wszystkiego, co związane z
  Tuya: urządzenia lokalne (`tuya_devices.yaml`), bramki i podurządzenia
  Zigbee, oraz poświadczenia/import/sterowanie przez Tuya Cloud (dawniej
  osobna wtyczka `/plugins/tuya_cloud`, teraz przekierowuje tutaj). Przycisk
  **"🔍 Skanuj sieć"** wywołuje broadcast UDP w LAN (`tinytuya.deviceScan`,
  ok. 18 sekund) i podpowiada ID + adres IP znalezionych urządzeń. **Nie
  podpowiada `local_key`** - Tuya świadomie go nie rozgłasza, trzeba go
  wyciągnąć osobno (`python -m tinytuya wizard`) albo zaimportować razem z
  poświadczeniami przyciskiem **"☁ Importuj z Tuya Cloud"** na tej samej
  stronie - import automatycznie rozpoznaje, czy dane urządzenie to bramka
  Zigbee, podurządzenie Zigbee, zwykłe urządzenie WiFi, czy zostaje
  sterowane wyłącznie przez chmurę, i pokazuje właściwy przycisk "dodaj" dla
  każdej z tych czterech grup. Sekcja **"Bramki Zigbee"** w tym samym
  panelu pozwala dodać czujniki/przełączniki Zigbee podpięte pod bramkę
  Tuya (np. Tuya Zigbee Gateway/Hub) - patrz "Urządzenia Zigbee przez
  bramkę Tuya" niżej. Każde skonfigurowane urządzenie od razu dostaje kartę
  na stronie
  głównej (nie dopiero po pierwszym udanym odpytaniu) - jeśli akurat nie
  odpowiada (zły `local_key`/IP/wersja protokołu, urządzenie offline),
  karta zostaje widoczna z wartością "poza siecią" zamiast całkiem
  zniknąć, więc od razu widać, że urządzenie JEST skonfigurowane, tylko
  coś jest z nim nie tak. (Urządzenia sterowane przez Tuya Cloud, przy
  błędzie komunikacji z chmurą Tuya, nadal dostają wartość "niedostępne" -
  "poza siecią" dotyczy tylko urządzeń lokalnych LAN.)

Każde pole zaczyna jako **nieaktywne** (nie ma go w konfiguracji), dopóki
nie uzupełnisz wiersza (po odkryciu albo ręcznie) i nie klikniesz "Zapisz"
dla danej sekcji - odkrycie samo w sobie niczego nie włącza ani nie
zapisuje.

**Usunięcie/zmiana numeru wejścia, wyjścia, urządzenia Tuya czy
sceny/reguły automatyzacji od razu znika ze strony głównej** - przy każdym
starcie bridge'a i po każdym zapisaniu ustawień (bez restartu procesu),
stare wpisy statusu, które nie odpowiadają już żadnemu aktualnie
skonfigurowanemu wejściu/wyjściu/urządzeniu/scenie/regule, są automatycznie
sprzątane z bazy (`HistoryStore.prune_status`). Wcześniej taki "osierocony"
wpis zostawał w bazie na zawsze i strona główna pokazywała więcej
wejść/wyjść/urządzeń, niż faktycznie jest w konfiguracji.

Zakładka **⚙ Ogólne** (`/system`) ma sekcję **"🛠 Restart i kopia
zapasowa"** z przyciskiem **"🔄 Zrestartuj bridge i panel teraz"** - w
odróżnieniu od reszty pól opisanych wyżej (zmiany wchodzą w życie
automatycznie bez restartu), zmiany host/port/kluczy/brokerów MQTT w
sekcjach "🔌 Połączenie" poszczególnych wtyczek wymagają pełnego restartu
procesu (żywe połączenia TCP nie są odtwarzane w locie). Przycisk
restartuje OBA kontenery Dockera (`docker-compose.yml` ma dla obu
`restart: unless-stopped` - proces po prostu kończy się, Docker sam go
podnosi ponownie) - bez potrzeby dostępu do konsoli/SSH. Uruchomienie bez
Dockera (`python main.py` w tle/systemd) NIE ma tego automatycznego
podniesienia - proces po prostu się zakończy, trzeba go wystartować
ręcznie/przez systemd.

Czujniki eBUS są dodatkowo **pogrupowane w tabeli wg drugiego segmentu
tematu MQTT** (np. `ebusd/bm/FlowTemp` i `ebusd/fha/FlowTemp` trafiają do
osobnych grup "bm"/"fha" - dokładny podział zależy od tego, jak `ebusd`
nazywa Twoje obwody, np. `bai`/`bm`/`fha`/`hc1` itd. - mechanizm jest
ogólny, nie hardkodowany na konkretne nazwy). Przycisk "🔍 Wykryj
czujniki" nadaje też od razu czytelną etykietę wyprowadzoną z tematu (np.
`FlowTemp` -> "Flow Temp") zamiast zostawiać ją pustą - stąd każdy nowo
wykryty wiersz ma inną etykietę widoczną od razu, nie tylko ten sam szary
placeholder.

### Urządzenia Zigbee przez bramkę Tuya

Czujniki/przełączniki Zigbee (np. czujki drzwi/okna, PIR, gniazdka Zigbee)
**nie łączą się bezpośrednio z WiFi** - komunikują się przez bramkę (np.
Tuya Zigbee Gateway/Hub, także niektóre routery Wi-Fi z wbudowaną bramką
Zigbee sprzedawane pod marką Tuya/Smart Life). Bridge obsługuje je lokalnie
(bez chmury) tak samo jak zwykłe urządzenia WiFi Tuya, przez tę samą bramkę
- ruch idzie przez jej połączenie TCP (biblioteka `tinytuya`, ten sam
mechanizm co Home Assistant).

**Jak dodać (zakładka 🧩 Wtyczki → 🔌 Urządzenia Tuya, `/plugins/tuya`):**

1. W sekcji **"🐝 Bramki Zigbee"** dodaj samą bramkę - potrzebuje własnego
   `id`/adresu IP/`local_key`, dokładnie tak jak zwykłe urządzenie WiFi
   wyżej (wyciągnij je tym samym `python -m tinytuya wizard` albo skanem
   sieci - bramka JEST urządzeniem WiFi, w odróżnieniu od podpiętych pod
   nią czujników).
2. Dodaj urządzenie w zwykłej sekcji **"Urządzenia Tuya"**, ale zamiast
   adresu IP/`local_key` wpisz w polu **"bramka Zigbee"** nazwę bramki z
   kroku 1 - pola IP/local_key znikają (nie są potrzebne, ruch idzie przez
   bramkę) i pojawia się pole **cid/node_id** (opcjonalne - domyślnie takie
   samo jak ID urządzenia).
3. ID podurządzenia i `node_id` (jeśli różni się od ID) znajdziesz tym
   samym `python -m tinytuya wizard` - dla podurządzeń Zigbee wypisuje je
   jako osobne wpisy z polem `node_id`, oraz `gateway_id` wskazującym na
   bramkę - albo w projekcie na developer.tuya.com (Tuya Cloud, ta sama
   ścieżka co import zwykłych urządzeń, patrz krok 2 kreatora wyżej).

**Jak zweryfikować `cid` już skonfigurowanego podurządzenia** (np. gdy nie
odpowiada, mimo że diagnostyka pokazuje bramkę jako osiągalną) - panel nie
ma osobnego przycisku "sprawdź cid", ale robi to przy okazji przycisku
**"🌉 Rescan - sprawdź, które można przełączyć na bramkę"** w sekcji
"Urządzenia": oprócz migracji urządzeń chmurowych, ten sam klik odpytuje
Tuya Cloud i porównuje `node_id` KAŻDEGO już skonfigurowanego podurządzenia
Zigbee z zapisanym `cid` - jeśli się różnią, pole `cid` w wierszu zostaje
od razu poprawione (jak zawsze: wymaga potem kliknięcia "💾 Zapisz
urządzenia", żadna zmiana nie dzieje się bez tego kliknięcia).

Zapisane podurządzenie działa dalej jak każde inne urządzenie Tuya w tym
projekcie - reguły ruchu, sceny, harmonogramy, symulacja obecności,
publikacja stanu do MQTT/Home Assistant (patrz sekcje wyżej) - nie trzeba
niczego konfigurować inaczej tylko dlatego, że urządzenie jest po Zigbee, a
nie po WiFi.

**Bramkę można dodać, zanim jej adres IP jest znany.** Import z Tuya Cloud
rozpoznaje bramkę po tym, że inne zaimportowane urządzenia wskazują na nią
jako `gateway_id` - jeśli bramka akurat nie odpowiedziała na skan LAN (bo
jest offline, w innej podsieci, albo po prostu jeszcze się uruchamia),
przycisk pod nią to teraz **"🌉 Dodaj bramkę bez adresu IP"** zamiast
głuchego komunikatu "spróbuj ponownie za chwilę" - `id`/`local_key` z Tuya
Cloud wystarczą, żeby zapisać bramkę i WSZYSTKIE podpięte pod nią
podurządzenia Zigbee od razu (bez tego reszta importu też była
zablokowana, bo podurządzenie bez istniejącej bramki nie miało jak się
zapisać). Bramka bez adresu IP po prostu nie działa, dopóki się go nie
uzupełni - ręcznie w polu "adres IP" w sekcji "🐝 Bramki Zigbee", albo
przyciskiem **"🔍 Skanuj sieć"** (sekcja LAN wyżej), który rozpoznaje już
zapisaną bramkę po ID i sam wpisuje znaleziony adres IP zamiast dodawać
duplikat jako zwykłe urządzenie.

To samo działa w drugą stronę: jeśli **"🔍 Skanuj sieć"** znajdzie
urządzenie, które jeszcze nie jest nigdzie skonfigurowane, a wiesz że to
akurat bramka Zigbee (a nie zwykłe gniazdko/przełącznik) - przycisk
**"🌉 To raczej bramka Zigbee"** przy takim wyniku przenosi je z listy
"Urządzenia" do sekcji "🐝 Bramki Zigbee" (z odnalezionym adresem IP;
`local_key` i nazwę uzupełnij ręcznie, tak jak dla zwykłego urządzenia
znalezionego samym skanem LAN).

**Żaden skan sam z siebie nie przełącza trybu sterowania urządzenia -
wymaga to świadomego kliknięcia dedykowanego przycisku.** Wcześniej zwykły
**"🔍 Skanuj sieć"** (uruchamiany też odruchowo, żeby po prostu sprawdzić,
co odpowiada w LAN) sam przełączał wiersze z trybu "Przez chmurę" na
"Lokalnie (WiFi)", gdy tylko trafił na pasujące ID - w praktyce potrafiło
to po cichu cofnąć świadomie wybrane sterowanie chmurowe na sterowanie
lokalne z nieaktualnym/niepewnym adresem IP, co wyglądało jak "urządzenia
przestały działać" mimo wcześniejszego przełączenia wszystkiego na chmurę.
Teraz "🔍 Skanuj sieć" tylko **informuje** w wynikach ("urządzenie
sterowane przez chmurę odpowiedziało też w LAN"), nic nie zmienia w
tabeli - migracja trybu dzieje się WYŁĄCZNIE po kliknięciu jednego z dwóch
przycisków w sekcji "Urządzenia":
- **"🔄 Rescan - sprawdź, które można przełączyć na lokalne (WiFi)"** -
  dla wierszy "Przez chmurę", którym Tuya Cloud + skan LAN dają teraz
  komplet danych (adres IP + `local_key`), przełącza tryb na "Lokalnie
  (WiFi)" i wypełnia adres IP/`local_key`/wersję protokołu.
- **"🌉 Rescan - sprawdź, które można przełączyć na bramkę (Zigbee)"** -
  dla wierszy "Przez chmurę", które Tuya Cloud zgłasza jako podurządzenie
  Zigbee (`gateway_id`) WSKAZUJĄCE NA JUŻ SKONFIGUROWANĄ bramkę, przełącza
  tryb na "Lokalnie (Zigbee)" i wypełnia bramkę oraz `cid`.

W obu przypadkach **dane z Tuya Cloud (nazwa, `local_key`, kategoria) mają
pierwszeństwo i zostają nietknięte** - przycisk dokłada wyłącznie to, czego
chmura nie ma (adres IP/bramkę), nigdy nie nadpisuje tego, co już
wypełniła. Żadna z tych dwóch operacji nie zapisuje niczego do configu -
jak zawsze wymaga to na końcu kliknięcia **"💾 Zapisz urządzenia"**.

**Wszystkie podurządzenia jednej bramki dzielą jedno połączenie TCP - ich
odpytywanie jest teraz zserializowane.** Biblioteka `tinytuya` reprezentuje
podurządzenie Zigbee jako osobny obiekt, ale komunikacja i tak zawsze
przechodzi przez `parent` (obiekt bramki) i jego JEDNO gniazdo sieciowe -
`tinytuya` nie jest bezpieczne wątkowo. `get_all_statuses()` (odpytywanie
co `status_poll_interval_seconds`) odpytuje wszystkie urządzenia RAZEM,
każde na osobnym wątku (`asyncio.gather` + executor) - bez dodatkowej
synchronizacji dwa podurządzenia tej samej bramki odpytane w tej samej
chwili psuły sobie nawzajem współdzielone gniazdo, co objawiało się jako
masowa, pozornie przypadkowa fala błędów **"Check device key or
version"/"Network Error: Unable to Connect"** na WSZYSTKICH urządzeniach
danej bramki naraz, w każdym cyklu odpytywania - mimo poprawnych kluczy i
działającej sieci. `TuyaLocalController` trzyma teraz jeden `asyncio.Lock`
na bramkę i przepuszcza przez niego (w `_call_with_retry`) każde
polecenie/odpytanie kierowane do jej podurządzeń jedno po drugim -
urządzenia różnych bramek i zwykłe urządzenia WiFi nadal działają w pełni
równolegle, bez żadnego spowolnienia.

**Przycisk "🧪 Testuj" przy każdym urządzeniu w trybie lokalnym (WiFi/Zigbee).**
Jednorazowo odpytuje urządzenie o status DP, używając BIEŻĄCYCH wartości pól
w wierszu (adres IP/`local_key`/wersja, albo bramka+`cid` dla Zigbee) -
DZIAŁA NAWET BEZ WCZEŚNIEJSZEGO ZAPISU formularza, dokładnie jak "Testuj
połączenie" dla Satela. Przydatne od razu po przełączeniu urządzenia z
"Przez chmurę" na "Lokalnie" (WiFi/Zigbee), żeby sprawdzić nowe dane
POD RZĄD, przed kliknięciem "💾 Zapisz urządzenia" - błąd (zły `local_key`,
nieosiągalny adres IP) widać natychmiast obok wiersza, zamiast dopiero po
zapisaniu i restarcie automatyzacji. Niedostępne dla urządzeń w trybie
"Przez chmurę" (te idą przez Tuya Cloud, nie bezpośrednie połączenie TCP).

**Poprawka: błędy komend do Tuya Cloud "gubiły się" w logach.** Suwak
poziomu logowania na stronie Tuya (i przycisk "📜 Logi" na jej karcie w
Wtyczkach) sterował dotąd WYŁĄCZNIE loggerem `bridge.tuya_local` - logger
`bridge.tuya_cloud` (używany m.in. przy wysyłaniu komend do urządzeń w
trybie "Przez chmurę") został przeoczony przy scalaniu dawnych osobnych
wtyczek Tuya LAN/Zigbee/Cloud w jedną stronę `/plugins/tuya`. W efekcie
błędy typu **"Your controllable device pool quota is insufficient"**
(przekroczony limit urządzeń w projekcie Tuya IoT Platform - zwykle po
wygaśnięciu darmowego okresu próbnego "Cloud Development") były widoczne
tylko pośrednio, w loggerze wywołującego (np. `bridge.flow_engine` przy
nieudanej akcji Flow), a nie wprost pod filtrem "Tuya" w Historii
logów - Naprawione: suwak i przycisk "📜 Logi" obejmują teraz oba loggery.
Ten konkretny błąd (przekroczony limit puli) nie znika przez ograniczenie
częstotliwości komend - to stały limit liczby urządzeń przypisanych do
konta/projektu, nie limit współbieżności - patrz wyżej "Wiele kont Tuya
Cloud" jako sposób na obejście go bez czekania na odnowienie subskrypcji.

### Zmiany działają od razu - bez restartu Dockera

Zapis czujników eBUS, pól Satela, urządzeń Tuya (sekcje na stronach
poszczególnych wtyczek, `/plugins/<id>`) albo scen/reguł ruchu/symulacji
obecności (`/automations`) **nie wymaga restartu** bridge'a ani całego
kontenera Docker - panel prosi bridge o przeładowanie konfiguracji w tle
(przez tę samą kolejkę komend co uzbrojenie/rozbrojenie, patrz "Jak działa
uzbrajanie/rozbrajanie technicznie" niżej), a bridge podłapuje zmianę w
ciągu ok. 1-2s. Widać to w komunikacie po zapisie oraz jako zdarzenie
"Konfiguracja przeładowana" w dzienniku zdarzeń panelu głównego.

**Wyjątek: sekcje "🔌 Połączenie"** na stronach `/plugins/satel` i
`/plugins/ebus` (host/port centrali Satel, adres brokera MQTT), oraz
poświadczenia Tuya Cloud/Home Assistant na ich własnych stronach - te
ustawienia dotyczą ŻYWYCH połączeń sieciowych (gniazdo TCP do centrali,
klienci MQTT, Tuya Cloud Pulsar), więc bezpieczne zamknięcie i odtworzenie
ich w locie byłoby dużo bardziej ryzykowne niż warte tego dla ustawień,
które i tak zmienia się rzadko. Zmiana czegokolwiek w tych sekcjach
**wciąż wymaga pełnego restartu** procesu bridge'a - przycisk restartu w
zakładce ⚙ Ogólne (patrz wyżej), albo "Build i rebuild - krok po kroku"
(Docker), albo `sudo systemctl restart satel-tuya-bridge` (systemd).

### Sekcje "🔌 Połączenie" - host/port/klucze po pierwszej konfiguracji

Kreator (`/setup`) jest **celowo zablokowany** po pierwszym zapisie (żeby
przypadkowe ponowne wejście na `/setup` nigdy nie nadpisało ręcznych zmian
w `config.yaml`) - więc host/port centrali Satel, kod użytkownika, adres
brokera MQTT, poświadczenia Tuya Cloud, Home Assistant i tematy MQTT
zmienia się **z panelu**, w sekcji **"🔌 Połączenie"** na stronie
odpowiedniej wtyczki (`/plugins/satel`, `/plugins/ebus`, `/plugins/tuya`,
`/plugins/home_assistant`). Na stronie Satela - w odróżnieniu od reszty
tej strony - **odczyt też wymaga hasła administratora** (kliknij
"🔒 Wczytaj bieżące ustawienia"), bo dane obejmują kod użytkownika;
formularz nigdy nie pokazuje prawdziwej wartości sekretu z powrotem -
tylko informację, czy jest już ustawiony. Zostaw pole hasła/klucza puste,
żeby go NIE zmieniać.

Zmiany z tych sekcji dotykają **tylko** swoich pól połączenia w
`config.yaml` - reszta pliku (reguły kamer/alarmów, automatyka kotła,
ustawienia konserwacji) zostaje nietknięta.

### Zakładka 🧩 Wtyczki - jeden przegląd wszystkich integracji

`/plugins` zbiera WSZYSTKIE integracje (Satel, Tuya lokalnie/Zigbee/Cloud,
eBUS, Home Assistant, publikację stanu do MQTT, UniFi Protect, symulację
obecności, powiadomienia push) w jednym czytelnym miejscu - każda jako
karta z ikoną, opisem, stanem (Włączona/Wyłączona/Nieskonfigurowana) i
liczbą skonfigurowanych elementów (np. "3 urządzenia").

To **przegląd i szybki przełącznik** - **WSZYSTKIE dziewięć integracji ma
już własną, dedykowaną stronę konfiguracji** pod `/plugins/<id>/` (Satel,
Tuya lokalnie/Zigbee współdzielą jedną stronę `/plugins/tuya`, eBUS, Tuya
Cloud, Home Assistant, publikacja MQTT, UniFi Protect, powiadomienia,
symulacja obecności) - link "⚙ Konfiguruj" w każdej karcie prowadzi tam;
patrz "Struktura projektu" niżej i docstring `plugins/__init__.py`.
**Osiem z dziewięciu integracji** (wszystkie oprócz Tuya Zigbee, które
dzieli połączenie/runtime z Tuya lokalnie i nie ma niezależnego cyklu
życia) ma osobną, zapisaną flagę `enabled`, którą da się przełączyć
bezpośrednio z tego ekranu (bez przechodzenia do innej zakładki) ALBO z
własnej strony wtyczki, w sekcji "⚙ Ustawienia wtyczki" (razem z poziomem
logowania - patrz niżej) - WŁĄCZENIE integracji, która nigdy wcześniej
nie miała podanych wymaganych danych (np. Tuya Cloud bez zapisanego
Access ID, UniFi Protect bez hosta kontrolera), nadal wymaga najpierw
uzupełnienia ich we właściwej zakładce (przełącznik odrzuci taką próbę z
czytelnym błędem).

Sześć przełączalnych integracji (Satel, Tuya lokalnie, eBUS, Tuya Cloud,
Home Assistant, publikacja MQTT, UniFi Protect, powiadomienia - żyją w
dokumencie `config`) **wymaga pełnego restartu** procesu bridge'a, żeby
włączenie/wyłączenie faktycznie zadziałało (widać to jako odznakę "wymaga
restartu" na karcie) - żywe połączenie sieciowe (TCP do centrali, klient
MQTT, Tuya Cloud Pulsar) startuje tylko raz, przy starcie procesu (patrz
`bridge/rules_engine.py: start()`). Symulacja obecności jest wyjątkiem -
żyje w dokumencie `automations` i włącza/wyłącza się na żywo w ciągu ok.
1-2s, bez restartu (patrz "Zmiany działają od razu" wyżej).

### Podział listy: włączone / wtyczki do włączenia

Strona `/plugins` dzieli karty na dwie listy zamiast jednej długiej: **włączone
wtyczki** na górze (widoczne od razu) i zwijana lista **"Wtyczki do
włączenia"** poniżej (domyślnie zwinięta, z licznikiem w nagłówku), do której
trafia każda wtyczka niewłączona - niezależnie od tego, czy jest w pełni
skonfigurowana ("Wyłączona") czy nie ("Nieskonfigurowana"). Podział opiera się
o to samo pole `enabled`, które już wcześniej sterowało obramowaniem karty i
plakietką statusu, więc po włączeniu wtyczki i zapisaniu zmian karta
automatycznie przenosi się na listę włączonych - bez odświeżania strony
ręcznie (panel i tak sam odświeża listę po udanym zapisie), a po ewentualnym
pełnym restarcie procesu (`wymaga restartu`) pozostaje tam trwale, bo o
przynależności decyduje zapisany stan w `config.db`, a nie chwilowy stan
procesu.

### Grupowanie tematyczne wtyczek

Zarówno lista włączonych, jak i zwijana lista "Wtyczki do włączenia" dzielą
karty na tematyczne grupy z nagłówkiem: 🛡️ **Ochrona** (Satel, UniFi
Protect), 🧩 **Tuya** (Tuya lokalnie/Zigbee, Tuya Cloud), 🏠 **Dom**
(pozostałe integracje domowe - eBUS, Home Assistant, publikacja MQTT,
symulacja obecności, powiadomienia, HomeKit, MCP Server, HomeWhiz) i 📦
**Inne** jako domyślna kategoria dla wtyczek bez przypisanej grupy.
Przynależność do grupy ustala pole `category` na `PluginMeta` każdej
wtyczki (`plugins/<id>/routes.py`) - nowa integracja bez podanego
`category` trafia automatycznie do grupy "Inne".

### Szybkie akcje na karcie wtyczki

Po lewej stronie każdej karty (obok nazwy) są trzy małe ikony pozwalające
na akcję bez rozwijania karty: **⏻** włącza/wyłącza wtyczkę (to samo pole
co przełącznik w rozwiniętej karcie - zmiana nadal wymaga kliknięcia
"Zapisz zmiany" u dołu strony), **⚙️** prowadzi od razu do strony
konfiguracji wtyczki (to samo co link "⚙ Konfiguruj"), **📜** prowadzi do
zakładki ⚙ Ustawienia ogólne → sekcja Logi z góry ustawionym filtrem na
logger tej wtyczki (`/system?logger=bridge.<nazwa>#logsSection`) - działa
nawet, zanim dana wtyczka cokolwiek zaloguje (filtr się nie resetuje).
Ikona ⏻ pojawia się tylko dla przełączalnych wtyczek, ⚙️/📜 tylko gdy
wtyczka ma odpowiednio własną stronę konfiguracji/dedykowany logger.

### Jak wtyczki są wykrywane (auto-discovery)

Lista wtyczek na `/plugins` **nie jest hardkodowana** - każdy podkatalog
`plugins/<id>/` z plikiem `routes.py` eksportującym `META` (obiekt
`PluginMeta`: nazwa, ikona, opis, link do konfiguracji, czy przełączalna,
czy wymaga restartu, funkcja `describe_state(config_raw)` zwracająca
stan włączenia/skonfigurowania) oraz funkcję `register(app, **deps)` jest
automatycznie traktowany jako wtyczka (`plugins/__init__.py:
discover_plugin_metas()`/`register_all()`) - dodanie nowej integracji w
przyszłości nie wymaga już dopisywania jej do osobnej listy w
`dashboard/setup.py` czy `dashboard/app.py`, wystarczy sam katalog z
poprawną strukturą.

**Zabezpieczenie: katalog o niepoprawnej strukturze NIE staje się
wtyczką.** Jeśli import `routes.py` się wywali, brakuje w nim `register`
albo `META` nie jest obiektem `PluginMeta` - taki katalog jest pomijany
(nie jest rejestrowany, nie pojawia się na liście, na pewno się sam nie
włączy), a na stronie `/plugins` pojawia się żółty baner z nazwą katalogu
i treścią błędu (endpoint `GET /api/plugins/load-errors`) - widoczny
sygnał, że coś "podszywa się" pod wtyczkę, zamiast cichego pominięcia.
Katalogi zaczynające się od `_` (np. `__pycache__`) są ignorowane bez
ostrzeżenia - to konwencja "wyłącz z automatycznego wykrywania".

### Poziom logowania per wtyczka

Każda wtyczka (na swojej dedykowanej stronie, sekcja "⚙ Ustawienia
wtyczki") ma pole **"Poziom logowania zdarzeń"** (DEBUG/INFO/WARNING/
ERROR/CRITICAL albo "domyślny globalny") - nadpisuje globalny domyślny
poziom (ustawiany w zakładce ⚙ Ustawienia ogólne, patrz niżej) TYLKO dla
loggera tej konkretnej integracji. Przydatne przy diagnozowaniu problemu z
jedną integracją (np. `DEBUG` dla Tuya lokalnie) bez zalewania logów
szczegółami reszty systemu. Działa na żywo, bez restartu procesu (patrz
`bridge/logging_config.py: apply_log_levels`, wywoływane przy starcie i
przy każdym przeładowaniu konfiguracji).

**Poziom logowania dla Flow.** Flow nie jest wtyczką (nie ma włącznika ani
własnej strony w `/plugins`), ale ma dokładnie ten sam mechanizm poziomu
logowania - na stronie `/flows`, w sekcji "Poziom logowania Flow" (nad
listą flow). Ustawienie `DEBUG` włącza szczegółowe wpisy w logerze
`bridge.flow_engine` (widoczny na liście loggerów w "Przegląd logów"
niżej): każde uruchomienie flow przez czujnik ruchu lub zmianę stanu
urządzenia, każdy wykonany węzeł wraz z jego wyjściami, oraz informację o
niepodłączonych wyjściach węzła (flow kończy się w tym miejscu, bo nic
dalej nie jest podłączone) - przydatne przy diagnozowaniu, dlaczego flow
"nic nie robi" albo robi coś innego niż oczekiwano, bez konieczności
grzebania w kodzie.

**Logi komend Tuya pokazują, co je wywołało.** Wpisy w logu przy
włączeniu/wyłączeniu/zmianie stanu urządzenia Tuya (lokalnie i przez
chmurę) kończą się dopiskiem `- <przyczyna>`, np. `Wyłączono 'Garaż góra'
przez Tuya Cloud (switch_1) - reguła ruchu 'wylacz_noca'` - dotyczy reguł
ruchu (z nazwą reguły, jeśli ją nadano), węzłów Flow (`flow '<nazwa>'`),
scen (`scena '<nazwa>'`), symulacji obecności, sterowania ręcznego z
panelu (`panel (ręcznie)`), Home Assistant (MQTT) i HomeKit. Reguły/flow
bez nadanej nazwy nie dodają dopisku - warto nazwać regułę/flow, jeśli
zależy Ci na czytelnym śledzeniu w logach, która automatyzacja coś
zrobiła.

**Powtarzające się identyczne komendy mimo warunku stanu.** Węzeł "Warunek
stanu" (Flow) i pole "dodatkowy warunek" reguły ruchu porównują z
zapamiętanym stanem urządzenia Tuya - ten stan aktualizuje się dopiero, gdy
przyjdzie potwierdzenie z kolejnego odpytania/Pulsara (dla Tuya Cloud to
może potrwać kilka-kilkanaście sekund). Żeby strefa ruchu zgłaszająca
"naruszona" wielokrotnie pod rząd (typowe dla PIR, dopóki trwa ruch) nie
wysyłała tej samej komendy do Tuya za każdym razem, bridge aktualizuje
zapamiętany stan OD RAZU po udanym wysłaniu turn_on/turn_off (zanim jeszcze
przyjdzie realne potwierdzenie) - kolejne odpalenie tej samej reguły/flow w
międzyczasie widzi już właściwy stan i nic nie wysyła.

**Interwał odpytywania (Satel i Tuya lokalnie).** Te dwie karty mają
dodatkowo pole "Interwał odpytywania" - jak często bridge SAM dopytuje o
bieżący stan wejść/wyjść (Satel: `satel.status_poll_interval_seconds`,
domyślnie 3s, minimum 2s - zalecany zakres 2-5s) i urządzeń Tuya
(`tuya.status_poll_interval_seconds`, domyślnie 15s, obejmuje też
podurządzenia Zigbee - ta sama pętla). To
osobny mechanizm od broadcastów samej centrali/urządzeń o zmianie stanu -
zaobserwowano na realnej instalacji, że zmiana stanu WYJŚCIA nie zawsze
dociera jako broadcast (w odróżnieniu od wejść), więc samo poleganie na
"centrala/urządzenie samo powie" nie wystarcza do rzetelnie ciągłej
synchronizacji panelu/MQTT. W odróżnieniu od włączania/wyłączania
integracji - **to zawsze działa na żywo, bez restartu** (minimum 3s, żeby
nie zalewać centrali/urządzeń zapytaniami przy pomyłce we wpisanej
wartości).

### Zakładka ⚙ Ustawienia ogólne - konta, logowanie, logi

`/system` zbiera wszystko, co konfiguruje się raz i nie jest przypisane
do żadnej konkretnej wtyczki - konta administratorskie, tryb logowania i
przegląd logów całego systemu. Wymaga zalogowania (jak reszta panelu poza
odczytem stanu).

**Konta użytkowników.** Panel obsługuje **wiele niezależnych kont**
(tabela `users` w `config.db`, patrz `bridge/config_store.py`) - płaski
model uprawnień: każde zalogowane konto ma pełny dostęp do zapisu, nie ma
ról ani ograniczeń per-konto. Z tej sekcji dodasz nowe konto (login +
hasło, minimum 8 znaków), zmienisz hasło dowolnego istniejącego konta
albo usuniesz konto - poza **ostatnim** (panel zawsze musi mieć co
najmniej jedno konto, inaczej nikt nie mógłby się zalogować). Pierwsze
konto powstaje w kreatorze `/setup` przy pierwszym uruchomieniu; starsze
instalacje z pojedynczym hasłem `dashboard.auth.password_hash` migrują
się na tę tabelę automatycznie i jednorazowo przy starcie (patrz
`ConfigStore.migrate_single_admin_to_users`).

**Tryby logowania.** Dwa niezależne ustawienia:
- **Limit nieudanych prób logowania** (`max_failed_attempts`, domyślnie
  5) i **czas blokady** (`lockout_seconds`, domyślnie 300s) - ochrona
  przed próbami odgadnięcia hasła siłowo, per adres IP.
- **Zezwól na Basic Auth** (`allow_basic_auth`, domyślnie włączone) -
  poza logowaniem sesyjnym (formularz `/login`, ciasteczko) panel
  akceptuje też nagłówek `Authorization: Basic` na każdym zapisującym
  endpoincie (przydatne do skryptów/curl) - wyłącz, jeśli chcesz wymusić
  logowanie WYŁĄCZNIE przez `/login`.

**Tokeny API.** Trwały mechanizm dostępu dla integracji skryptowych
(Home Assistant, curl, serwer MCP - patrz "Serwer MCP" niżej), niezależny
od sesji przeglądarki i od Basic Auth - wysyłany jako nagłówek
`Authorization: Bearer <token>` na każdym zapisującym/odczytującym
endpoincie panelu. Token generowany jest jako 32 losowe bajty
(`secrets.token_hex(32)`), a w bazie (tabela `api_tokens`) zapisywany jest
wyłącznie jego hash SHA-256 - **surowy token pokazywany jest tylko raz**,
zaraz po utworzeniu w sekcji "Tokeny API"; jeśli go nie skopiujesz, jedyne
wyjście to usunięcie tokenu i utworzenie nowego. Usunięcie tokenu
unieważnia go natychmiast dla wszystkiego, co go używało. Tokeny nie mają
osobnych ról - działają jak zalogowane konto (pełny dostęp do zapisu),
tak samo jak sesja czy Basic Auth.

Czas trwania sesji (`session_ttl_seconds`) i bieżący czas serwera/strefa
czasowa (`TZ`) są tu pokazane **wyłącznie informacyjnie** - synchronizacja
zegara dzieje się na hoście, nie w kontenerze (patrz "Synchronizacja
czasu" niżej), a długość sesji nie jest jeszcze konfigurowalna z panelu.

**Domyślny poziom logowania** (`logging.default_level`, domyślnie
`INFO`) - poziom loggera-rodzica `bridge` (patrz
`bridge/logging_config.py`), obejmuje rdzeń (silnik reguł, odporność na
awarie) i każdą wtyczkę BEZ własnego, jawnie ustawionego poziomu (patrz
"Poziom logowania per wtyczka" wyżej).

**Przegląd logów.** Wszystkie logi przechwycone z obu procesów (`bridge`
i `dashboard` - osobne komponenty na filtrze) trafiają do tabeli `logs` w
`bridge_history.db` (patrz `bridge/log_capture.py: HistoryLogHandler`,
podłączony do loggera `bridge` przy starcie każdego procesu) - w
odróżnieniu od dziennika zdarzeń na stronie głównej (tylko zdarzenia
domenowe: alarmy, zmiany stanu), to SUROWE logi Pythona ze wszystkich
modułów, przydatne przy diagnozowaniu awarii/wyjątków. Filtry: komponent
(bridge/dashboard), logger (pełna nazwa, np. `bridge.satel`), minimalny
poziom (pokazuje też poważniejsze) i liczba ostatnich godzin - z opcją
auto-odświeżania co 10s. Tabela jest **automatycznie przycinana** do
ostatnich 10 000 wpisów (patrz `KEEP_LOGS` w `bridge/log_capture.py`), co
200 zapisów - nie rośnie bez ograniczeń.

### Publikacja stanu do MQTT (niezależnie od Home Assistant)

Stan wejść/wyjść/stref Satela, urządzeń Tuya i urządzeń HomeWhiz (zmywarki,
pralki itp.) jest publikowany na skonfigurowany broker MQTT pod osobnym
tematem per integracja - **niezależnie od tego, czy Home Assistant jest
włączony** (dotychczas publikacja bez HA działała tylko dla danych z kotła
eBUS, przez `boiler_output.mqtt.topic_prefix`). Domyślne tematy: `satel/...`,
`tuya/...` i `homewhiz/...`, konfigurowalne na stronie
`/plugins/mqtt_publish` albo wprost w `config.yaml`:

```yaml
mqtt_publish:
  enabled: true      # domyślnie true, jeśli ebus.mqtt_host jest ustawiony
  topics:
    satel: satel      # -> satel/input/<numer>/state, satel/output/<numer>/state, satel/partition/<numer>/state
    tuya: tuya         # -> tuya/<nazwa_urządzenia>/state
    homewhiz: homewhiz # -> homewhiz/<nazwa_urządzenia>/state
```

Każde urządzenie HomeWhiz z `homewhiz.appliances` jest też automatycznie
udostępniane jako encja `sensor` w Home Assistant Discovery (zakładka
`/plugins/home_assistant`), analogicznie do czujników kotła.

Temat MQTT dla danych z kotła eBUS (dotychczasowy `boiler_output.mqtt.
topic_prefix`, domyślnie `home/boiler`) jest teraz też edytowalny z tej
samej zakładki, jako "Temat MQTT dla stanu eBUS".

#### Explorer - podgląd i ręczna publikacja własnych tematów

Ta sama zakładka `/plugins/mqtt_publish` ma sekcję "🔍 Explorer" -
odświeżaną co 3s tabelę ostatniej znanej wartości każdego tematu, na
którym bridge coś opublikował albo odebrał: Home Assistant Discovery,
tematy `mqtt_publish` (satel/tuya/homewhiz), temat komend HA dla
sterowalnych encji, oraz dane z kotła eBUS. **To celowo NIE jest podgląd
całego brokera** (jak samodzielny MQTT Explorer) - żeby nie trzymać w
pamięci stanu setek tematów niezwiązanych z tym projektem, zwłaszcza na
Raspberry Pi Zero. Dane trafiają do tabeli `status` (`bridge_history.db`,
kategoria `mqtt_topic`) w momencie publikacji/odbioru - bez dodatkowego
połączenia z brokerem.

Przycisk "🗑 Wyczyść listę" czyści tabelę Explorera (usuwa wszystkie
zapamiętane wpisy kategorii `mqtt_topic`) - to tylko czyszczenie widoku,
tematy i tak wrócą same, gdy bridge znów coś opublikuje/odbierze.

Sekcja "Ręczna publikacja" pozwala opublikować dowolny payload, ale
**wyłącznie w obrębie własnych prefixów** bridge'a (te same, które widać w
Explorerze - `home_assistant.discovery_prefix`/`state_topic_prefix`,
`mqtt_publish.topics.*`, `boiler_output.mqtt.topic_prefix`) - próba
publikacji poza nimi kończy się błędem 400 zamiast wysłania czegokolwiek.
Przydatne do testowania automatyzacji/integracji bez czekania na
prawdziwą zmianę stanu (np. ręcznie ustaw `tuya/gniazdko/state` na `ON`,
żeby sprawdzić regułę reagującą na ten temat). Publikacja - jak każda
zmiana stanu - przechodzi przez tę samą kolejkę komend co reszta panelu
(`history.enqueue_command("mqtt_publish", ...)`, wykonywana przez proces
`bridge`), więc wymaga zalogowania.

### Alarmy progowe

Reguły w `config.yaml` -> `alarm_rules` pozwalają zdefiniować progi (np.
temperatura zasilania kotła powyżej 85°C) oraz wykrywanie braku danych
(np. moduł eBUS przestał odpowiadać przez 10 minut). Aktywny alarm pojawia
się jako czerwony baner w panelu i - jeśli skonfigurujesz
`notifications.ntfy_topic_url` - jako powiadomienie push przez
[ntfy.sh](https://ntfy.sh) (darmowe, można też self-hostować).

### Bezpieczeństwo panelu - logowanie wymagane dla wszystkiego

**Przed zalogowaniem nic nie jest widoczne** - żaden status, żadna
historia, żadne ustawienia, żadne sterowanie. Jedyne, co działa bez
zalogowania, to sama mechanika logowania (`/login`), kreator pierwszej
konfiguracji (`/setup` - nie ma jeszcze żadnego konta, więc nie da się go
zgate'ować logowaniem), statyka (CSS/JS/logo/favicon - potrzebne, żeby w
ogóle wyrenderować stronę logowania) i healthcheck (`/healthz` -
zewnętrzny monitoring typu uptime-kuma/systemd nie wysyła poświadczeń
panelu). Dotyczy to WSZYSTKIEGO innego, łącznie z samym **podglądem**
strony głównej (status na żywo, historia, dziennik zdarzeń, alarmy
progowe) - wcześniej ta strona była celowo publiczna (tylko podgląd, bez
ustawień/sterowania), na wyraźną prośbę zniesione na rzecz zasady "nic
przed zalogowaniem".

Implementacja: `dashboard/app.py:
_require_login_for_settings_and_control` - jeden globalny hook
(`before_request`) z jawną listą tego, co WOLNO zobaczyć bez logowania
(wymienioną wyżej) - wszystko inne domyślnie chronione, także przyszłe
endpointy dodane w nowych wtyczkach, bez pamiętania o dopisaniu ich do
jakiejkolwiek listy. Próba wejścia na chronioną STRONĘ bez sesji
przekierowuje na `/login?next=...`; chronione API zwraca `401`.

#### Dodatkowe zabezpieczenia panelu

- **Ochrona przed CSRF** (`_reject_cross_site_writes`): żądania
  zmieniające stan (POST/PUT/PATCH/DELETE) wysłane przez przeglądarkę z
  innej strony albo z innego portu/hosta (`Sec-Fetch-Site: cross-site` /
  `same-site`) dostają `403`. Bez tego złośliwa strona otwarta w tej samej
  przeglądarce mogłaby, korzystając z zapamiętanego Basic Auth, np.
  rozbroić alarm. Klienci spoza przeglądarki (curl, MCP z tokenem
  `Bearer`) działają bez zmian.
- **Ciasteczko sesji**: `HttpOnly`, `SameSite=Lax`, a przy HTTPS (np. za
  reverse proxy) także `Secure`.
- **Logowanie**: czas odpowiedzi jest taki sam dla nieistniejącego konta
  i złego hasła (nie da się zgadywać nazw kont), a lista adresów IP z
  nieudanymi próbami ma limit, więc nie rozrasta się w nieskończoność.
- **Import kopii .zip**: limit 50 plików i 20 MB po rozpakowaniu
  (ochrona przed "bombą zip").
- **Escapowanie HTML** w interfejsie obejmuje też cudzysłowy - nazwy z
  urządzeń w sieci (ESPHome, Tuya, SmartThings itd.) nie mogą wstrzyknąć
  skryptu do panelu.

#### Konfiguracja konta administratora (nazwa użytkownika + hasło)

Ustawiane normalnie RAZ w kreatorze (`/setup`, krok "Hasło administratora
panelu") - nazwa użytkownika (domyślnie `admin`, dowolna) i hasło (min. 8
znaków). Ręcznie (bez kreatora, przez import YAML - patrz "Konfiguracja w
bazie danych" wyżej):

```bash
python3 -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('TWOJE_HASLO'))"
```

Wynik wklej jako `dashboard.auth.password_hash`, nazwę użytkownika jako
`dashboard.auth.username` (jawnym tekstem - to NIE jest sekret, tylko
identyfikator, jak login, nie hasło) w wyeksportowanym `config.yaml` i
zaimportuj z powrotem (`⬇ Eksportuj konfigurację` -> edytuj plik ->
`⬆ Importuj konfigurację`, zakładka ⚙ Ogólne, sekcja "🛠 Restart i kopia
zapasowa"). Dopóki
`password_hash` jest puste, akcje zmieniające stan są **zablokowane** (nie
ma trybu "otwartego na wszystko" przez pomyłkę - brak hasła = brak
zapisu). `username` bez ustawionej wartości domyślnie to `admin` (dotyczy
też configów sprzed dodania tego pola - aktualizacja pakietu nikogo nie
wylogowuje/blokuje).

**Uczciwie o obecnym braku**: zmiana nazwy użytkownika/hasła PO pierwszej
konfiguracji wymaga eksportu/importu YAML (jak wyżej) i restartu panelu -
w przeciwieństwie do reszty ustawień (Satel/
Tuya/eBUS) - żadna z sekcji "🔌 Połączenie" świadomie NIE oferuje do tego
formularza (zmiana własnego hasła administratora bez potwierdzenia
bieżącego hasła to
osobna, większa funkcja bezpieczeństwa - do zrobienia w kolejnej rundzie,
jeśli będzie potrzebna).

Ochrona przed brute-force: po `max_failed_attempts` (domyślnie 5)
nieudanych próbach z tego samego adresu IP, dalsze próby są odrzucane
przez `lockout_seconds` (domyślnie 300s) - **nawet z poprawnym hasłem**,
dopóki blokada nie wygaśnie. Sprawdzone testem.

#### Nagłówki bezpieczeństwa HTTP

Każda odpowiedź panelu (`dashboard/app.py: _set_security_headers`, hook
`after_request`) niesie `X-Content-Type-Options: nosniff`,
`Referrer-Policy: same-origin`, `Permissions-Policy` (blokujące
geolokalizację/mikrofon/kamerę - panel z nich nie korzysta) oraz `Content-
Security-Policy` ograniczające źródła skryptów/styli/obrazów do samego
panelu plus jedynego używanego CDN (`cdnjs.cloudflare.com` - Chart.js na
stronie głównej, Leaflet w wyborze lokalizacji na zakładce
Automatyzacje) i kafelków mapy OpenStreetMap. Brak `Strict-Transport-
Security` jest celowy - panel jest zwykle wystawiony bez TLS w sieci LAN;
jeśli wystawiasz go za odwrotnym proxy z HTTPS, dodaj HSTS na tym proxy,
nie w samej aplikacji.

#### Uprawnienia plików bazy danych

`data/config.db` (hash hasła, sekret podpisujący sesje, hashe tokenów API
oraz - z natury protokołów Tuya-local/Satel - jawne klucze `local_key`/
`integration_key`/`encryption_key`) i `data/bridge_history.db` dostają
uprawnienia `600` (tylko właściciel) automatycznie przy każdym otwarciu
połączenia (`ConfigStore`/`HistoryStore.__post_init__`) - samonaprawiająco,
niezależnie od tego, z jakim umaskiem/przez co plik został utworzony
(np. dockerd tworzący brakujący bind-mount jako `root:root`).

#### Jak to działa w przeglądarce - logowanie sesyjne (`/login`)

Prawdziwe logowanie, nie okienko `prompt()`: strona `/login` ma pole nazwy
użytkownika (podpowiedziane automatycznie - nie jest sekretem) i
zamaskowane pole hasła (`<input type=password>`, jak wszędzie indziej w
sieci) - wpisujesz dane logowania RAZ, serwer wystawia w ciasteczku
**`HttpOnly`** (niedostępnym dla JavaScriptu na stronie - ochrona przed
odczytaniem go przez ewentualny złośliwy skrypt/XSS) PODPISANY token sesji.
Dalsze żądania z panelu **nie wysyłają już hasła w ogóle** - tylko ten
token, aż do wylogowania (link "🔓 Wyloguj" w nawigacji każdej strony,
wywołuje `POST /api/logout`) albo wygaśnięcia sesji (12h). Token przetrwa
**restart procesu panelu/bridge'a** (np. po zmianie ustawień połączenia,
która wymaga restartu) - nie trzeba logować się ponownie po każdym takim
restarcie, bo cała informacja o sesji siedzi w samym (podpisanym) tokenie,
a klucz podpisujący jest trwale zapisany w tej samej bazie co reszta
configu. Zmiana hasła konta od razu unieważnia wszystkie jego sesje.

Próba akcji wymagającej logowania bez ważnej sesji (np. wejście prosto na
`/plugins/satel` i kliknięcie "Zapisz") przekierowuje na `/login?next=...` -
po zalogowaniu wracasz dokładnie tam, gdzie byłeś. HTTP Basic Auth
(nagłówek `Authorization: Basic ...`) wciąż działa jako alternatywa **dla
skryptów/automatyzacji poza przeglądarką** (np. `curl` z crona) - panel
webowy go już nie używa.

#### Jak działa uzbrajanie/rozbrajanie technicznie

Panel webowy to **osobny proces** od głównego bridge'a (bez dostępu do
żywego połączenia z Satelem) - polecenie "Uzbrój"/"Rozbrój" trafia do
kolejki komend we wspólnej bazie SQLite (tabela `commands`), a bridge
odpytuje ją co ~1.5s i wykonuje. Panel pokazuje status na żywo
("⏳ zlecono" -> "✅ wykonano"/"❌ błąd"), odpytując wynik komendy.

#### Ważne ograniczenie: to nie jest szyfrowanie transmisji

Ciasteczko sesji (i HTTP Basic Auth, patrz wyżej) przez zwykłe (nie-HTTPS)
połączenie **nie jest szyfrowane w transmisji** - ktoś podsłuchujący ruch
w tej samej sieci mógłby je przechwycić. Sesja jest jednak **wyraźnie
lepsza** niż wysyłanie samego hasła (albo jego zakodowanej postaci) przy
każdym żądaniu: to losowy token bez matematycznego związku z hasłem,
ograniczony czasowo i odwoływalny przez wylogowanie - jego przechwycenie
NIE ujawnia hasła administratora. W zaufanej sieci domowej to akceptowalne
ryzyko; jeśli wystawiasz panel poza LAN (np. przez przekierowanie portów
na routerze), postaw przed nim reverse proxy z HTTPS (Caddy/nginx) albo
używaj VPN (WireGuard/Tailscale) zamiast wystawiać port bezpośrednio.

#### A komunikacja z centralą Satel - czy jest szyfrowana kluczem?

**Opcjonalnie tak**, od migracji na `satel-integra>=1.4.0`. Są tu DWA
zupełnie różne klucze, celowo osobne pola w konfiguracji - nie mylić ich:

- **`satel.integration_key`** (ten sam, który wpisujesz w kreatorze w
  kroku 1) - **hasło protokołu integracji** (kod użytkownika DLOADX/GUARDX).
  Autoryzuje polecenia (uzbrojenie/rozbrojenie, sterowanie wyjściem),
  wysyłane przy KAŻDEJ komendzie. To NIE jest klucz szyfrowania transmisji.
  **Opcjonalne** - odczyt stref/wyjść/partycji nie wymaga uwierzytelnienia
  w protokole integracji, więc bez tego pola kreator i tak da się ukończyć,
  a panel działa w trybie **tylko do odczytu** (`bridge/satel_client.py`:
  `set_output()`/`arm()`/`disarm()` odrzucają wtedy komendę z czytelnym
  komunikatem zamiast wysłać do centrali okaleczoną ramkę - `SatelWriteMessage`
  po prostu POMIJA pusty kod zamiast go dopełnić). Dopisz klucz później w
  sekcji "🔌 Połączenie" na stronie `/plugins/satel`, żeby odblokować
  sterowanie.
- **`satel.encryption_key`** (nowe pole, sekcja "🔌 Połączenie" na stronie
  `/plugins/satel` oraz krok 1 kreatora) - opcjonalny **klucz szyfrowania
  AES** transmisji
  TCP, jeśli centrala/moduł ETHM ma włączoną funkcję "Encrypted connections"
  (ustawianą osobno w DLOADX, jako całkiem inne pole niż hasło integracji).
- **`satel.encryption_enabled`** - JAWNY przełącznik włącz/wyłącz, CELOWO
  osobny od samego faktu zapisania klucza wyżej. Sam zapisany klucz NIE
  wystarczy, żeby szyfrowanie było używane - dopiero gdy ten przełącznik
  jest włączony (checkbox "Centrala ma włączone szyfrowanie transmisji"),
  `bridge/satel_client.py` łączy się przez `SatelEncryptedTransport`
  biblioteki `satel_integra` zamiast domyślnego `SatelPlainTransport`,
  przekazując jej `satel.encryption_key`. Dzięki temu można zachować klucz
  w konfiguracji (np. na wypadek późniejszego włączenia szyfrowania na
  centrali) bez ryzyka, że sam jego zapis przypadkiem przełączy transmisję
  na szyfrowaną. Domyślnie wyłączone - komunikacja z centralą (port 7094)
  i wywołania wirtualnych wejść IP (port z sekcji `virtual_inputs`) idą
  wtedy czystym tekstem po sieci LAN, jak dotychczas.

Jeśli Twoja centrala nie ma włączonego szyfrowania w DLOADX, zostaw
`satel.encryption_enabled` wyłączone - włączenie go z błędnym/
niepasującym kluczem uniemożliwi połączenie. W praktyce, nawet bez
szyfrowania, w zaufanej, odizolowanej sieci domowej czyste połączenie to
zwykle akceptowalne ryzyko (dokładnie ta sama klasa kompromisu co Basic
Auth panelu wyżej). Jeśli jednak centrala/RPi są w sieci współdzielonej z
niezaufanymi urządzeniami, albo zależy Ci na dodatkowej warstwie ochrony:
- włącz szyfrowanie w DLOADX, wpisz ten sam klucz w `satel.encryption_key`
  i zaznacz `satel.encryption_enabled`,
- odizoluj VLAN-em urządzenia automatyki domowej od reszty sieci,
- **nie** wystawiaj portu centrali (7094) ani portu wejść IP na świat -
  jeśli potrzebujesz zdalnego dostępu, użyj VPN (WireGuard/Tailscale) do
  całej podsieci, a nie przekierowania portu.

#### A uzbrajam/rozbrajam z panelu, nic się nie dzieje na centrali (ale stan wyświetla się poprawnie)

Biblioteka `satel_integra` (zarówno stare 0.3.x, jak i obecne 1.x) sama z
siebie NIE czeka na potwierdzenie z centrali (ramka 0xEF "command result")
przy `arm()`/`disarm()`/`set_output()` - uznaje samo WYSŁANIE bajtów po
sieci za sukces. Błędny `satel.integration_key` albo odrzucenie komendy
przez centralę kończyłoby się więc CISZĄ porażką: w logach/panelu komenda
wyglądałaby na wykonaną, a fizycznie nic by się nie działo - podczas gdy
ODCZYT stanu (broadcast/cykliczny poll) działa poprawnie, bo w ogóle nie
przechodzi przez to potwierdzenie. Dlatego `bridge/satel_client.py`
buduje potwierdzane komendy samodzielnie (`_wait_for_command_result()`,
patrz docstring modułu) i czeka na odpowiedź centrali, rzucając czytelny
błąd (widoczny w statusie komendy w panelu), jeśli centrala odrzuci
polecenie albo nie odpowie w 5s - jeśli dalej nic się nie dzieje, sprawdź
w logach dokładny komunikat błędu.

#### A w logach widzę "Got exception: N bytes read... Most likely the other side has disconnected!" zaraz po "Starting monitor_status loop"

Centrala Satel Integra **obsługuje tylko JEDNEGO klienta integracji
naraz** (port 7094). Ten dokładny wzorzec w logach (udane połączenie TCP,
a zaraz potem zerwanie przy pierwszej wysłanej komendzie) oznacza
najczęściej, że coś INNEGO już zajmuje ten slot:
- DLOADX/GUARDX ma otwarte połączenie do tej samej centrali z innego
  komputera,
- działa więcej niż jedna instancja tego bridge'a jednocześnie (np.
  uruchomiony bare-metal I w Dockerze naraz, albo dwa kontenery po
  nieudanym restarcie),
- inna integracja (np. równolegle testowany Home Assistant) łączy się do
  tej samej centrali.

`bridge/satel_client.py` ma od tej rundy poprawek watchdog wykrywający
dokładnie ten scenariusz (biblioteka inaczej ponawiałaby połączenie w
nieskończoność WEWNĄTRZ siebie, a `system_health` w panelu dalej
pokazywałby "połączono") - w logach zobaczysz wtedy dodatkowo ostrzeżenie
`Satel: centrala zerwała połączenie zaraz po nawiązaniu...` z tą samą
podpowiedzią. Zamknij DLOADX/GUARDX i upewnij się, że działa dokładnie
jedna instancja bridge'a, zanim spróbujesz ponownie.

## Odporność na awarie (reconnect, backoff, health-check)

RPi Zero W zwykle łączy się przez WiFi - chwilowe zerwania sieci, restart
`ebusd`, czasowa niedostępność urządzenia Tuya czy przeciążenie centrali
Satel to codzienność, nie wyjątek. Dlatego każdy komponent, który łączy się
z czymś zewnętrznym, sam się podnosi po awarii:

- **Satel** - `bridge/satel_client.py` (`run_forever()`) automatycznie
  łączy się ponownie z exponential backoff (5s -> 300s max) po każdej
  utracie połączenia. Callbacki (reakcja na wejścia/wyjścia) są zapamiętane
  na obiekcie klienta i podpinane na nowo przy każdym połączeniu.
- **MQTT** (ebusd + publikacja danych kotła) - wykorzystuje wbudowany w
  `paho-mqtt` automatyczny reconnect (`connect_async` + `loop_start` +
  `reconnect_delay_set`), więc bridge nie wywali się, jeśli ebusd jeszcze
  nie wystartował przy uruchomieniu RPi.
- **Tuya lokalnie** - każde wywołanie (włącz/wyłącz/status) ma 2 automatyczne
  ponowienia z krótkim opóźnieniem (`bridge/tuya_local.py`), bo tinytuya
  często nie rzuca wyjątku przy chwilowej niedostępności, tylko zwraca
  słownik z kluczem `Error` - to też jest wykrywane.
- **Kamery Tuya (Pulsar) i UniFi Protect** - opakowane w ten sam mechanizm
  nadzorujący (`bridge/resilience.py: Supervisor`) co Satel.

Wszystkie te komponenty raportują swój status do panelu webowego - sekcja
**"Zdrowie połączeń"** pokazuje na bieżąco, co jest połączone, a co nie
(z czasem ostatniej zmiany). Zdarzenia zmiany stanu (utrata/przywrócenie
połączenia) trafiają też do dziennika zdarzeń jako typ `system`.

### Podgląd na żywo z kamer UniFi Protect

Zakładka `/plugins/unifi_protect` ma sekcję "📷 Podgląd na żywo" - wybór
kamery (lista pobierana z kontrolera przez `uiprotect`) i odświeżany co
ok. 1,5s zrzut (`ProtectApiClient.get_camera_snapshot`). To **celowo NIE
jest pełny strumień wideo** (RTSP/WebRTC) - seria zdjęć JPEG wystarcza do
szybkiego podglądu "co się dzieje teraz", bez FFmpeg, dodatkowych portów
czy zależności do transkodowania wideo w przeglądarce. Odświeżanie
pauzuje się automatycznie, gdy karta przeglądarki jest w tle
(`document.visibilityState`), żeby nie obciążać kontrolera niepotrzebnie,
kiedy nikt nie patrzy.

Połączenie z kontrolerem UniFi Protect na potrzeby podglądu jest osobne od
połączenia procesu `bridge` (używanego do wykrywania ruchu,
`bridge/unifi_protect_events.py`) - dashboard łączy się bezpośrednio,
tymi samymi poświadczeniami z zakładki wyżej, z własnym, leniwie
tworzonym i buforowanym klientem (jedna próba ponowienia ze świeżym
klientem przy błędzie, np. wygasłej sesji).

### Powiadomienia o alarmie (iPhone/Mac: e-mail, Pushover, Bark, Pushcut, ntfy)

Gdy strefa Satel przejdzie w stan **alarmu** (naruszenie przy uzbrojonej strefie), bridge:

- zapisuje zdarzenie typu `alarm` w historii (strefy + lista naruszonych wejść),
- wysyła powiadomienie **krytyczne** na wszystkie skonfigurowane kanały, a po ustaniu alarmu zwykłe „Alarm ustał".

Kanały ustawiasz w panelu: `/plugins/notifications` (przycisk „Wyślij test"), albo w `config.yaml`:

```yaml
notifications:
  ntfy_topic_url: "https://ntfy.sh/TWOJ_TEMAT"
  satel_alarm: true
  email: {enabled: true, host: smtp.gmail.com, port: 587, security: starttls, username: ja@gmail.com, password: "haslo-aplikacji", from: ja@gmail.com, to: [ja@icloud.com]}
  pushover: {enabled: true, user_key: "...30 znaków...", app_token: "...30 znaków..."}
  bark: {enabled: true, server: "https://api.day.app", device_key: "..."}
  pushcut: {enabled: true, api_key: "...", notification_name: "Alarm"}
```

| Kanał | Apple | Priorytet „alarm" |
|---|---|---|
| ntfy | aplikacja ntfy (iOS) | `urgent` |
| e-mail (SMTP) | Poczta na iPhonie/Macu (np. do `@icloud.com`) | `X-Priority: 1` |
| Pushover | aplikacja Pushover (iOS/Mac) | priorytet 2 - powtarza do potwierdzenia |
| Bark | aplikacja Bark (iOS) | `level=critical` - omija Nie przeszkadzać |
| Pushcut | aplikacja Pushcut (iOS/Mac), może uruchomić Skrót | time-sensitive |

Bezpośredni APNs wymaga konta Apple Developer i własnej aplikacji, dlatego używamy wymienionych usług.
Sekrety (hasło SMTP, klucze) nigdy nie wracają do przeglądarki - puste pole przy zapisie zachowuje wartość.
Każdy kanał działa niezależnie: awaria jednego (np. SMTP) nie blokuje pozostałych.
`satel_alarm: false` wyłącza wysyłkę (zdarzenie w historii zostaje). Te same kanały obsługują też
alarmy progowe, utratę połączeń i węzeł `notify` we flow.

### Powiadomienia push o utracie/przywróceniu połączenia

Oprócz samego panelu, bridge wysyła **powiadomienie push (ntfy)**, gdy
którekolwiek źródło (Satel, MQTT/eBUS, Tuya lokalnie, kamery) faktycznie
przestaje odpowiadać - ale dopiero po okresie **karencji**
(`notifications.grace_seconds` w `config.yaml`, domyślnie 120s)
nieprzerwanego rozłączenia. To celowe: chwilowe zerwanie WiFi na kilka
sekund jest normalne i nie powinno budzić Cię w nocy powiadomieniem -
dopiero rzeczywista, dłużej trwająca awaria to robi. Gdy połączenie
wraca, dostajesz osobne powiadomienie "online" (natychmiast, bez
czekania na żaden okres karencji).

Przetestowałem to na symulowanych scenariuszach: krótkie zerwanie
(poniżej `grace_seconds`) - zero powiadomień; długa awaria - dokładnie
jedno powiadomienie "offline" i jedno "online" po powrocie, bez spamu
mimo wielu prób ponawiania połączenia w międzyczasie.

Dla urządzeń Tuya sterowanych lokalnie: pojedyncze niedostępne
urządzenie (np. wyjęte z gniazdka) NIE generuje powiadomienia o awarii
całego kanału - dopiero gdy WSZYSTKIE skonfigurowane urządzenia Tuya
przestają odpowiadać jednocześnie, co zwykle oznacza awarię sieci/WiFi,
a nie pojedynczego urządzenia.

Powiadomienia o alarmach progowych (`alarm_rules`, np. zbyt wysoka
temperatura kotła) działają niezależnie od tego mechanizmu i wysyłane są
natychmiast po przekroczeniu progu - patrz sekcja "Alarmy progowe" niżej.

### Health-check dla zewnętrznego monitoringu

```
GET /healthz
```

Zwraca `200` jeśli wszystkie monitorowane komponenty są połączone, `503`
jeśli którykolwiek zgłasza rozłączenie - wygodne do podpięcia pod
zewnętrzny monitoring (np. [Uptime Kuma](https://github.com/louislam/uptime-kuma),
`healthcheck.io`, albo prosty `curl` w skrypcie systemd/cron).

Powyższe dotyczy **panelu** (`dashboard`). Proces **bridge** nie wystawia
żadnego portu HTTP (patrz `network_mode: host` wyżej), więc nie ma czego
podpiąć pod `curl` z zewnątrz - zamiast tego zapisuje co ok. 20s znacznik
czasu do pliku `.bridge_heartbeat` obok `config.db`
(`RulesEngine._heartbeat_loop`, `bridge/rules_engine.py`).
`docker-compose.yml` definiuje dla kontenera `bridge` `HEALTHCHECK`
sprawdzający świeżość tego pliku (widoczne w `docker ps`/`docker inspect`
jako `Health.Status`, tak samo jak dla panelu).

## Home Assistant (MQTT Discovery)

Opcjonalna integracja - włącz `home_assistant.enabled: true` w
`config.yaml`, żeby wszystkie encje **same** pojawiły się w Home
Assistant, bez ręcznego pisania configuration.yaml po stronie HA.

**Co się pojawia:**
- Czujniki kotła (`sensor`) - tylko te, które mają `targets.mqtt_publish:
  true` w `sensors.yaml` (bo tylko takie faktycznie trafiają na MQTT).
  Czujniki z "temp" w nazwie/etykiecie dostają automatycznie
  `device_class: temperature` i jednostkę °C.
- Urządzenia Tuya (`switch`) - **sterowalne** z poziomu HA (i przez to
  Google Home/Alexa podpięte pod HA).
- Wejścia Satela (`binary_sensor`, `device_class: motion`) - tylko odczyt.
- Wyjścia Satela (`switch`) - sterowalne (to przekaźnik, podobny poziom
  ryzyka co włącznik Tuya).
- Strefy alarmowe (`binary_sensor`, `device_class: safety`) - **CELOWO
  tylko odczyt** ("uzbrojona: tak/nie"), nie `alarm_control_panel`.

### Dlaczego nie da się uzbroić/rozbroić z Home Assistant przez MQTT

To świadoma decyzja bezpieczeństwa, nie przeoczenie. HA MQTT nie ma
wbudowanego mechanizmu autoryzacji per-żądanie jak nasz panel webowy
(`/api/satel/arm`, chronione hasłem - patrz sekcja "Bezpieczeństwo panelu"
wyżej) - gdyby strefa była sterowalną encją MQTT, KAŻDY z dostępem do
brokera MQTT mógłby uzbroić/rozbroić alarm, całkowicie omijając hasło.

Jeśli chcesz sterować alarmem z poziomu Home Assistant (np. przez
automatyzację albo Google Home "uzbrój dom"), zrób to przez **HA
`rest_command`**, który wywoła nasz uwierzytelniony endpoint:

```yaml
# configuration.yaml w Home Assistant
rest_command:
  uzbroj_dom:
    url: "http://<adres-rpi>:8090/api/satel/arm"
    method: POST
    headers:
      Authorization: "Basic {{ 'twoje_haslo' | base64_encode }}"  # a raczej: użyj HA Secret, nie wpisuj hasła wprost w YAML
    payload: '{"partitions": [1]}'
    content_type: "application/json"
```

Panel i MCP zapisują polecenia uzbrojenia i rozbrojenia w kolejce.
Bridge odrzuca polecenia starsze niż **30 sekund** ze statusem `error`.
W obiekcie JSON pominięcie pola `partitions` oznacza wszystkie skonfigurowane
strefy. Jawna lista musi zawierać co najmniej jeden numer i wszystkie numery
muszą być skonfigurowane. Panel zwraca HTTP 400 dla niepoprawnego wyboru.

Dzięki temu autoryzacja zostaje jedna, spójna, i w jednym miejscu -
zamiast dwóch równoległych ścieżek sterowania o różnym poziomie
zabezpieczeń.

## Liczniki wM-Bus (wmbusmeters, AES, 3 fazy)

Odbiór radiowy i deszyfrowanie robi [`wmbusmeters`](https://github.com/wmbusmeters/wmbusmeters), a bridge czyta
jego telegramy z MQTT: `licznik → dongle USB → wmbusmeters (AES) → mosquitto_pub → MQTT → bridge → historia / alarmy / Home Assistant`.

**Włączenie:** wtyczka **⚡ Liczniki wM-Bus** (`/plugins/wmbus`): dodaj liczniki, zapisz, włącz w 🧩 Wtyczki i zrestartuj bridge'a.

### Co potrzebujesz
- **Dongle USB** (zalecane: iM871A albo AMB8465). Odbiornik rtl-sdr mocno obciąża procesor.
- **Klucz AES-128** licznika (32 znaki hex) - zwykle od dostawcy wody/ciepła/prądu.
- `wmbusmeters` + `mosquitto-clients` (`mosquitto_pub`) na maszynie z donglem. Na ARMv6 (RPi Zero W) zwykle trzeba skompilować wmbusmeters ze źródeł.

### Konfiguracja
1. Na `/plugins/wmbus` dodaj licznik: nazwa, numer seryjny (ID), sterownik (`auto` albo z `wmbusmeters --listmeters`), klucz AES, liczba faz.
2. Po zapisie panel generuje pliki dla wmbusmeters w `data/wmbusmeters_conf/etc/` (obok `config.db`, prawa 0600):
   `wmbusmeters.conf` i `wmbusmeters.d/<nazwa>`. Skopiuj je do `/etc` na maszynie z donglem i zrestartuj wmbusmeters:
   ```bash
   sudo cp data/wmbusmeters_conf/etc/wmbusmeters.conf /etc/
   sudo cp data/wmbusmeters_conf/etc/wmbusmeters.d/* /etc/wmbusmeters.d/
   sudo systemctl restart wmbusmeters
   ```
   `driver=` obsługują nowsze wmbusmeters; starsze (przed 1.12) używały `type=`.
3. Sprawdź telegramy: `mosquitto_sub -t 'wmbusmeters/#' -v`. Broker domyślnie jak w sekcji eBUS (`wmbus.mqtt_host` nadpisuje).

### Liczniki 3-fazowe (L1/L2/L3)
- Ustaw **Fazy: 3**. Każde pole liczbowe jest osobnym czujnikiem `wmbus_<licznik>_<pole>`, np. `wmbus_prad_dom_voltage_at_phase_2_v`.
  Fazy są rozpoznawane po nazwie pola (`phase_1`, `phase1`, `ph2`, `l3`...) - lista pól: `wmbusmeters --listfields=<sterownik>`.
- Status `fazy` pokazuje, które fazy licznik faktycznie raportuje (np. `L1 (brak: L2, L3)`); zmiana trafia do dziennika zdarzeń.
- **Progi napięcia osobno dla każdej fazy** (`voltage_min`/`voltage_max`, np. 207/253 V) - zanik jednej fazy zgłosi tylko ją.
- Dowolne inne progi: zwykłe `alarm_rules` na `wmbus_prad_dom_current_at_phase_1_a`.

### Alarmy, historia, HA, koszty
- **Brak telegramów** dłużej niż `max_silence_minutes` (domyślnie 60) = alarm + push (jeśli skonfigurowany).
- Historia jest ograniczona czasowo (`min_history_interval_seconds`, domyślnie 60 s), żeby nie zużywać karty SD; statusy "na żywo" i alarmy widzą każdy telegram.
- **Home Assistant:** encje powstają po pierwszym telegramie (jednostki i `device_class` z nazwy pola, fazy oznaczone `[L1]`).
- **Koszty energii:** pole `*_kwh` (np. `wmbus_prad_dom_total_energy_consumption_kwh`) jest narastającym licznikiem, którego potrzebuje wtyczka 💰 Koszty energii.

### Bezpieczeństwo kluczy AES
Klucze leżą w `config.db` (prawa 0600, jak klucze Tuya) i w wygenerowanych plikach wmbusmeters (0600). Panel **nigdy nie odsyła klucza do przeglądarki**
(tylko ostatnie 4 znaki); puste pole klucza przy zapisie = zostaw dotychczasowy. Usunięcie licznika kasuje jego plik z kluczem.

**Wykresy:** strona `/plugins/wmbus` rysuje szeregi czasowe z historii (napięcie, prąd, moc itd.), osobno wykres na każdą wielkość, z liniami L1/L2/L3 w stałych kolorach, legendą (klik = ukryj/pokaż), celownikiem z dymkiem i widokiem tabeli. Dane: `GET /api/plugins/wmbus/series?meter=<nazwa>&hours=24&points=300` (uśrednianie do `points` punktów).

## Koszty energii wg taryfy (G11 / G12 / G12w / G13)

Wtyczka **💰 Koszty energii** (`/plugins/energy_cost`) liczy koszt prądu z historii **narastającego
licznika kWh** - dowolnego czujnika zapisywanego w historii (tabela `readings`). Nic nie działa w
pętli bridge'a: koszt liczony jest na żądanie, więc nie obciąża procesora ani karty SD.

**Wbudowane taryfy:** `G11` (jedna strefa), `G12` (dzienna/nocna), `G12w` (jak G12 + weekendy i
święta tanio przez całą dobę), `G13` (Tauron: szczyt przedpołudniowy/popołudniowy/pozostałe, szczyty
tylko w dni robocze, inne godziny latem i zimą). Można też zdefiniować **własną taryfę** (JSON w panelu).

**Godziny stref różnią się między operatorami** - dlatego `G12`/`G12w` mają warianty godzin
(`default` = 13-15 i 22-6, `pge_sezonowa` = latem 15-17, `enea` = 21-6). Warianty G12 przyjmują te same
godziny co G12w w dni robocze. **Zawsze porównaj z taryfą swojego operatora** w sekcji "Podgląd stref";
w razie różnic zdefiniuj własną taryfę. Święta ustawowe (w tym ruchome i Wigilia od 2025) są wyliczane automatycznie.

### Jak to liczy
- Zużycie między kolejnymi odczytami jest dzielone co 15 min na strefy wg czasu lokalnego
  (Europe/Warsaw, z czasem letnim), zakładając stały pobór między odczytami.
- Odcinki dłuższe niż "maks. przerwa" (domyślnie 6 h, np. licznik offline) **nie są rozkładane na
  strefy** - panel pokazuje je jako "nieprzypisane" i nie wlicza do kosztu. Spadek licznika (reset/wymiana) pomija odcinek.
- Cena strefy = energia + dystrybucja zmienna (+ pozostałe zmienne), podawane **netto**; opłaty stałe
  (zł/mies.) naliczane proporcjonalnie do dni okresu; VAT na końcu (domyślnie 23%, można nadpisać per taryfa).
- Strefa bez ceny jest oznaczana ostrzeżeniem (koszt liczony jako 0), a nie zgadywana.
- **Porównanie taryf:** wynik pokazuje też, ile kosztowałoby to samo zużycie w pozostałych
  skonfigurowanych taryfach ("czy G12w by się opłacało?").

### Konfiguracja
1. W panelu dodaj taryfy z cenami (netto) oraz licznik: nazwa, czujnik z historii, taryfa, mnożnik
   (np. `0.001`, jeśli czujnik podaje Wh).
2. Wybierz okres (dziś, wczoraj, 7/30 dni, ten/poprzedni miesiąc) i kliknij **Policz**.

API (wymaga zalogowania): `GET /api/plugins/energy_cost/report?meter=NAZWA&period=this_month`
(albo `from=`/`to=` jako unix timestamp, maks. 366 dni), `.../schedule?tariff=G12w`, `.../sensors`, `.../config`.
Konfiguracja leży w dokumencie `config`, klucz `energy`.

**Źródło odczytów:** wtyczka potrzebuje czujnika z narastającym licznikiem kWh w historii. Obecnie
do historii trafiają odczyty czujników eBUS (`ebus.sensors` z `history: true`) oraz pola liczników
wM-Bus (wtyczka ⚡ wM-Bus, np. `wmbus_prad_dom_total_energy_consumption_kwh`). Zapis liczników
energii Tuya nie jest jeszcze częścią tego repozytorium.

**Wykresy:** po kliknięciu „Policz” strona pokazuje dobowe zużycie wg stref (słupki skumulowane) i dobowy koszt brutto; dane w polu `daily` odpowiedzi `/api/plugins/energy_cost/report` (doby wg czasu Europe/Warsaw, pierwsza/ostatnia mogą być niepełne).

## Serwer MCP (Model Context Protocol)

Opcjonalna wtyczka (zakładka 🧩 Wtyczki -> "🤖 Serwer MCP"), która
udostępnia sterowanie systemem jako zestaw narzędzi
[MCP](https://modelcontextprotocol.io/) dla asystentów AI (Claude
Desktop, Claude Code, inne klienty MCP obsługujące zdalny serwer przez
HTTP) - jeden endpoint, `POST /api/mcp`, protokół JSON-RPC 2.0
("Streamable HTTP", bez zależności od pakietu `mcp` - obsługa napisana
ręcznie w `plugins/mcp_server/routes.py`, żeby nie ciągnąć do projektu
Starlette/uvicorn/anyio obok już używanego Quarta/Hypercorna).

**Domyślnie wyłączony** - to pełnoprawny kanał sterowania (uzbrajanie,
urządzenia Tuya, sceny), więc świadomie włącz go w ustawieniach wtyczki,
gdy chcesz podłączyć klienta MCP.

**Autoryzacja - tylko token API.** Endpoint jest chroniony tak samo jak
reszta panelu (sesja/Basic Auth/token - patrz "Zakładka ⚙ Ustawienia
ogólne" wyżej), ale w praktyce klient MCP nie ma przeglądarki ani hasła
pod ręką - użyj **tokenu API** (`Authorization: Bearer <token>`,
wygenerowanego w sekcji "Tokeny API"). Strona ustawień wtyczki pokazuje
gotowy adres endpointu oraz przykładową konfigurację klienta.

**Dostępne narzędzia** - każde wywołanie trafia do tej samej kolejki
komend co REST API (`history.enqueue_command`, wykonywane przez proces
`bridge`, patrz sekcja "Bezpieczeństwo panelu" o architekturze
komend) - MCP nie omija żadnej walidacji ani logiki, jakiej nie miałyby
istniejące endpointy:
- `get_status(category?)` - aktualny stan czujników/wejść/wyjść/urządzeń.
- `list_scenes()` - lista zdefiniowanych scen (nazwa, czy włączona, liczba akcji).
- `run_scene(name)` - uruchamia scenę o podanej nazwie.
- `satel_arm(partitions?, mode?)` / `satel_disarm(partitions?)` -
  uzbraja/rozbraja strefy (domyślnie wszystkie skonfigurowane).
- `trigger_virtual_input(name)` - aktywuje wirtualne wejście Satela.
- `tuya_on(name)` / `tuya_off(name)` - włącza/wyłącza urządzenie Tuya.

Wywołanie narzędzia czeka do 5 sekund na wykonanie komendy przez proces
`bridge` (odpytując `commands.status` co 0,2s) - jeśli bridge nie zdąży w
tym czasie (np. jest właśnie przeładowywany), narzędzie zwraca
`status: "pending"` z `command_id`, zamiast wisieć w nieskończoność.
Nieznana nazwa sceny/urządzenia/wejścia albo błąd wykonania komendy
wraca jako `isError: true` z czytelnym komunikatem - LLM po drugiej
stronie dostaje treść błędu zamiast pustej odpowiedzi.

## Most HomeKit (Apple Home)

Opcjonalna wtyczka (zakładka 🧩 Wtyczki -> "🏡 Most HomeKit") - natywny
most [HomeKit](https://developer.apple.com/homekit/) uruchamiany
wewnątrz procesu `bridge` (biblioteka `pyhap`/`HAP-python`,
`bridge/homekit_bridge.py`), bez pośrednictwa Home Assistant. Po
sparowaniu widoczny bezpośrednio w aplikacji Dom (i przez to sterowalny
przez Siri) - **domyślnie wyłączony**, bo to pełnoprawny kanał
sterowania systemem alarmowym.

### Jak skonfigurować krok po kroku

1. **Sieć hosta w Dockerze - domyślnie już włączona (Linux).**
   `docker-compose.yml` ma `network_mode: host` przy usłudze `bridge`
   ustawione od razu (wymagane przez parowanie HomeKit - ogłoszenia
   mDNS/Bonjour nie przechodzą przez domyślną sieć mostkowaną Dockera).
   Nic nie trzeba zmieniać - chyba że uruchamiasz na Mac/Windows (Docker
   Desktop nie obsługuje `network_mode: host`), wtedy zakomentuj tę linię
   w pliku i pamiętaj, że sparowanie mostu HomeKit nie będzie możliwe.
2. **Włącz wtyczkę.** Zakładka 🧩 Wtyczki -> "🏡 Most HomeKit" ->
   zaznacz "Wtyczka włączona" -> Zapisz. Zmiana wymaga pełnego restartu
   procesu bridge'a (przycisk "Zrestartuj bridge i panel teraz" w
   zakładce ⚙ Ustawienia ogólne -> Połączenia, albo
   `docker compose restart bridge`).
3. **Opcjonalnie dostosuj nazwę/port mostu.** Ta sama strona wtyczki -
   sekcja "Konfiguracja mostu": nazwa widoczna w aplikacji Dom (domyślnie
   "Satel-Tuya-eBUS") i port TCP (domyślnie `51826`, zmień tylko jeśli
   coś innego w sieci już go zajmuje). Też wymaga restartu bridge'a po
   zapisaniu.
4. **Wybierz, co ma być widoczne w HomeKit.** Sekcja "Udostępnione
   urządzenia" na stronie wtyczki:
   - **Pomieszczenia** - lista wpisywana ręcznie (jedno na linię albo po
     przecinku), np. `Salon, Kuchnia, Sypialnia`. To tylko nazwy do
     prefiksowania nazw akcesoriów (np. "Salon lampka") - HAP-python nie
     ma natywnej koncepcji przypisania akcesorium do pomieszczenia po
     stronie mostu, więc docelowy podział na pomieszczenia w aplikacji
     Dom i tak trzeba poukładać tam (przeciągnięcie akcesorium do
     pokoju), ale nazwa z prefiksem od razu podpowiada, gdzie co
     przypisać.
   - **Partycje Satela** - checkbox włącz/wyłącz przy każdej partycji,
     **domyślnie zaznaczone** (uzbrajanie/rozbrajanie to sztandarowa
     funkcja mostu).
   - **Urządzenia Tuya** - przy każdym urządzeniu lista rozwijana
     "Rodzaj urządzenia" (patrz niżej pełna lista 13 rodzajów) oraz lista
     rozwijana "Pomieszczenie" (z listy wpisanej wyżej). **Domyślnie
     żadne urządzenie nie jest udostępnione** ("-- nie eksportuj --") -
     trzeba świadomie wybrać rodzaj dla każdego urządzenia, które ma się
     pojawić w Home App - **z jednym wyjątkiem: czujniki (temperatura,
     wilgotność, zalanie, kontaktron) wykrywane są automatycznie** na
     podstawie tego, co faktycznie zgłasza urządzenie Tuya (opis pól DP
     dla urządzeń lokalnych - przycisk "🔍 Pobierz opisy pól" na stronie
     🧩 Wtyczki -> Tuya; kategoria urządzenia dla urządzeń Tuya Cloud) - taki wykryty rodzaj jest od razu preselekcjonowany w liście
     (widać podpowiedź "🔍 wykryto: ..." pod polem) i urządzenie jest od
     razu udostępnione, bez klikania czegokolwiek. Można to w każdej
     chwili ręcznie nadpisać (inny rodzaj, albo "-- nie eksportuj --",
     żeby jawnie ukryć wykryty czujnik).
   - **Sceny** - checkbox włącz/wyłącz przy każdej scenie, **domyślnie
     odznaczone**.
   Przycisk "Zapisz" na dole tej sekcji - wymaga pełnego restartu
   bridge'a, tak jak reszta ustawień mostu.
5. **Odczytaj kod parowania.** Sekcja "Parowanie" na tej samej stronie
   pokazuje kod w formacie `XXX-XX-XXX`, wygenerowany automatycznie przy
   pierwszym zapisaniu ustawień.
6. **Dodaj most w aplikacji Dom (iPhone/iPad, ta sama sieć Wi-Fi co
   bridge).** Aplikacja Dom -> "+" -> "Dodaj akcesorium" -> "Nie masz
   kodu ani nie możesz zeskanować?" -> wybierz most z listy (nazwa z
   kroku 3) -> wpisz kod z kroku 5 ręcznie. Po chwili pojawią się
   wszystkie włączone partycje Satela, udostępnione urządzenia Tuya i
   włączone sceny jako osobne akcesoria w jednym pomieszczeniu/moście.
7. **Gdyby trzeba było sparować od nowa** (np. po zmianie sieci albo
   usunięciu mostu z aplikacji Dom przez pomyłkę) - przycisk "Resetuj
   parowanie" na stronie wtyczki, potem restart bridge'a i parowanie od
   kroku 6.

**Co się pojawia:**
- Każda **włączona** partycja Satela - jako akcesorium "System
  alarmowy" (uzbrojenie/rozbrojenie + stan "alarm wyzwolony", patrz niżej).
- Każde **udostępnione** urządzenie Tuya - jako jeden z 13 rodzajów
  akcesoriów HomeKit, wybrany osobno dla każdego urządzenia w sekcji
  "Udostępnione urządzenia". Sterowalne (dwukierunkowe, `turn_on`/
  `turn_off`/`dimmer_level_percent`):
  - Włącznik (`Switch`), Gniazdko (`Outlet`)
  - Światło (`Lightbulb`, z jasnością gdy urządzenie ma `type: dimmer`)
  - Wentylator (`Fan`, z prędkością obrotów gdy `type: dimmer`)
  - Brama garażowa (`GarageDoorOpener`)
  - Roleta / markiza (`WindowCovering`, pozycja 0-100% przy `type: dimmer`)
  - Zawór/nawadnianie (`Valve`)
  - Zamek (`LockMechanism`)

  Wszystkie powyższe sterują tym samym urządzeniem Tuya przez
  `turn_on`/`turn_off` (i `dimmer_level_percent` dla wariantów z
  poziomem) - wybór rodzaju to tylko to, jak akcesorium wygląda i jak
  się nim steruje w aplikacji Dom/Siri, nie zmienia sterownika.

  Czujniki (jednokierunkowe, tylko odczyt - **wykrywane automatycznie**,
  patrz krok 4 wyżej):
  - Czujnik temperatury (`TemperatureSensor`)
  - Czujnik wilgotności (`HumiditySensor`)
  - Czujnik temperatury i wilgotności (jedno akcesorium, dwie usługi
    HAP naraz - `TemperatureSensor` + `HumiditySensor`, jak np. Eve Degree)
  - Czujnik zalania (`LeakSensor`)
  - Kontaktron drzwi/okna (`ContactSensor`)

  Każdy z tych pięciu, jeśli urządzenie zgłasza też poziom baterii
  (`battery_percentage`), dostaje dodatkowo ikonę "słaba bateria" w
  aplikacji Dom poniżej 20%.
- Każda **włączona** scena - jako Przełącznik, który po włączeniu
  uruchamia scenę i sam wraca do stanu "wyłączony" po ok. 1 sekundzie
  (typowy wzorzec "scena jako przycisk" w mostach HomeKit, bo HAP nie ma
  natywnej koncepcji jednorazowego wyzwalacza).

**Jak działa auto-detekcja czujników.** `bridge/tuya_local.py:
detect_tuya_sensor_type()` sprawdza, jakie kody DP (data point) zgłasza
urządzenie: dla urządzeń lokalnych - z zapisanego opisu pól (`dp_schema`,
patrz "🔍 Pobierz opisy pól" na stronie Tuya); dla urządzeń Tuya
Cloud - z kategorii urządzenia (np. `wsdcg` = czujnik temperatury i
wilgotności, `sj` = czujnik zalania, `mcs` = kontaktron), bez potrzeby
żadnego dodatkowego kroku. Rozpoznawane kody: `va_temperature`/
`temp_current` (temperatura), `va_humidity`/`humidity_value`
(wilgotność), `watersensor_state` (zalanie - wartość `"alarm"` albo
`true` = wykryto), `doorcontact_state` (kontaktron - `true` = otwarte,
zgodnie ze standardową konwencją Tuya), `battery_percentage` (bateria).
Wartość temperatury bez opisu pól zakłada domyślnie skalę "w dziesiątych
stopnia" (najczęstsza konwencja Tuya dla tego DP) i honoruje
`temp_unit_convert` (konwersja z Fahrenheita, jeśli urządzenie tak
zgłasza) - HomeKit zawsze dostaje wartość w stopniach Celsjusza,
niezależnie od jednostki wyświetlanej w aplikacji producenta. **Ten sam
fallback "w dziesiątych stopnia" obowiązuje też dla ogólnej listy pól
urządzenia widocznej w statusie na panelu głównym** (`tuya:<urządzenie>`)
- wcześniej dotyczyło to tylko odczytów przekazywanych do HomeKit, więc
urządzenia bez pełnego opisu pól (`dp_schema` bez meta `scale`) pokazywały
na panelu surową wartość DP (np. `256` zamiast `25.6°C`) - naprawione.

**Kombinowane czujniki zewnętrzne z dwiema wartościami wilgotności**
(np. gleba + powietrze) zgłaszają obie na osobnych DP jednocześnie
(`va_humidity` i `humidity_value`). Pierwsza znaleziona (w tej kolejności)
trafia do głównego statusu `tuya:<urządzenie>` jak dotychczas (dla
zwykłych czujników z JEDNĄ wartością wilgotności to jedyny odczyt); jeśli
na tym samym urządzeniu obecna jest też DRUGA wartość, dostaje własny,
osobny klucz statusu `tuya:<urządzenie>:soil_humidity` (etykieta
"(wilgotność gleby)") - widoczny osobno na panelu głównym i w historii,
tak jak `tuya:<urządzenie>:brightness` dla ściemniaczy. Wcześniej druga
wartość była całkowicie tracona (branych pod uwagę było tylko pierwsze
dopasowanie).

**Osobne klucze statusu dla kontaktronu, czujnika zalania, baterii,
wilgotności i temperatury** (`tuya:<urządzenie>:contact`, `:leak`,
`:battery`, `:humidity`, `:temperature`) - dla czujników bez przełącznika
(np. czujnik otwarcia drzwi) główny status `tuya:<urządzenie>` był
dotychczas JEDNYM złożonym tekstem łączącym wszystkie pola naraz (np.
`"kontaktron: nie | bateria: 100"`), co nie nadawało się do niezawodnego
dopasowania w warunkach automatyzacji - zmieniał się przy każdej zmianie
KTÓREGOKOLWIEK ze składowych pól. Teraz każde rozpoznane pole publikowane
jest dodatkowo pod własnym, dedykowanym kluczem (kontaktron/zalanie jako
`"tak"`/`"nie"`, bateria/wilgotność jako wartość procentowa, temperatura ze
znakiem `°C`) - dokładnie ten sam wzorzec co istniejący wcześniej
`tuya:<urządzenie>:soil_humidity`/`:brightness`. Złożony status
`tuya:<urządzenie>` nadal istnieje bez zmian (jako ogólny podgląd na
panelu głównym), ale do warunków w Kreatorze Flow i "dodatkowego warunku
reguły" w Automatyzacjach należy wybierać te nowe, dedykowane klucze.

**Wybór wartości warunku dopasowany do wybranego klucza statusu.**
Wcześniej lista wartości do wyboru w Warunku stanu/Warunku złożonym była
zależna WYŁĄCZNIE od kategorii systemu (`tuya`), więc dla KAŻDEGO klucza
Tuya (przełącznik, kontaktron, bateria, wilgotność...) proponowała ten
sam, stały zestaw `włączone`/`wyłączone`/`niedostępne`/`poza siecią` -
uniemożliwiając np. wybranie naruszenia kontaktronu (`kontaktron: tak`),
bo taka wartość nie występowała na liście. Teraz wybór pola wartości
rozpoznaje KONKRETNY wybrany klucz statusu: dla `:contact`/`:leak` pokazuje
listę `tak`/`nie` (zgodnie z tym, co faktycznie wyświetla panel główny),
dla `:battery`/`:humidity`/`:soil_humidity`/`:temperature`/`:brightness`
pokazuje pole tekstowe do wpisania wartości liczbowej (do użycia z
operatorami `>`/`>=`/`<`/`<=`), a dla pozostałych kluczy (przełączniki,
Satel itd.) działa jak dotychczas.

**Poprawka: nowe klucze czujników znikały po każdym zapisie w panelu.**
`_seed_tuya_status_labels()` (uruchamiane przy starcie i przy każdym
przeładowaniu konfiguracji - czyli po KAŻDYM zapisie flow, reguły ruchu
czy dowolnego ustawienia w panelu) czyści status kategorii `tuya` do
"znanej" listy kluczy, żeby usuwać śmieci po usuniętych urządzeniach. Ta
"znana" lista znała tylko `tuya:<urządzenie>` i `tuya:<urządzenie>:brightness`
- więc zaraz po dodaniu nowych kluczy `:contact`/`:leak`/`:battery`/
`:humidity`/`:temperature` (i już wcześniej istniejącego `:soil_humidity`)
były one natychmiast kasowane przy pierwszym zapisie w panelu, przez co
warunek oparty o taki klucz (np. "kontaktron: tak") przestawał móc się
kiedykolwiek spełnić. Naprawione - lista "znanych" sufiksów obejmuje teraz
wszystkie dedykowane klucze czujników.
Satel itd.) działa jak dotychczas.

**Uzbrajanie z aplikacji Dom - dlaczego bezpieczne (w przeciwieństwie do
MQTT).** HomeKit ma wbudowane, obowiązkowe parowanie i szyfrowanie
end-to-end na poziomie protokołu (Apple Authentication Coprocessor /
SRP) - stąd, w odróżnieniu od integracji MQTT (patrz wyżej "Dlaczego nie
da się uzbroić/rozbroić z Home Assistant przez MQTT"), świadomie
udostępniamy tu PEŁNE sterowanie alarmem, nie tylko odczyt.

**Mapowanie trybów uzbrojenia - uproszczone celowo.** HomeKit rozróżnia
"W domu"/"Poza domem"/"Nocny" tryb uzbrojenia (typowe dla amerykańskich
central z wieloma strefami czuwania), ale centrale Satel nie mają
natywnego odpowiednika tego rozróżnienia - każda partycja to po prostu
zestaw stref, uzbrajany/rozbrajany jako całość. Dlatego wszystkie trzy
tryby uzbrojenia w Home App wywołują to samo: pełne uzbrojenie partycji
(`mode: 0`) - rozróżnienie trybów służy tu tylko wygodzie UI Apple, nie
ma żadnego efektu w centrali. Stan "alarm wyzwolony" (czerwona ikona w
Home App) odzwierciedla realny stan `triggered_partition_numbers`
centrali (naruszenie podczas uzbrojenia), nie jest tylko kosmetyczny.

**Parowanie.** Strona ustawień wtyczki pokazuje kod parowania (format
`XXX-XX-XXX`) do ręcznego wpisania w aplikacji Dom ("Dodaj akcesorium" ->
"Nie masz kodu ani nie możesz zeskanować?") - kod jest generowany raz i
zapisany w konfiguracji (nie regenerowany losowo przy każdym restarcie
bridge'a, żeby nie wygasał niespodziewanie), z przyciskiem "Wygeneruj
nowy kod" gdy trzeba. Stan parowania (klucze, lista sparowanych klientów)
jest trwały - plik `homekit_state.json` obok `config.db` w katalogu
danych - i przyciskiem "Resetuj parowanie" na tej samej stronie, gdyby
trzeba było sparować most od nowa.

**Stabilność identyfikatorów (AID).** Każde akcesorium dostaje
deterministyczny numer AID wyliczony z haszu jego klucza (np.
`tuya:gniazdko_salon`), a nie kolejny wolny numer - dzięki temu dodanie
albo usunięcie jednego urządzenia NIE przesuwa numerów pozostałych i nie
wymusza ponownego parowania całego mostu w aplikacji Dom.

**Wymaga Docker `network_mode: host` (Linux) - domyślnie już włączone.**
Parowanie i wykrywanie mostu w aplikacji Dom opiera się na ogłoszeniach
mDNS/Bonjour w sieci LAN, które nie przechodzą przez domyślną sieć
mostkowaną Dockera - dlatego usługa `bridge` w `docker-compose.yml` ma
`network_mode: host` ustawione od razu, bez potrzeby ręcznej edycji. Na
Mac/Windows (Docker Desktop nie obsługuje tego trybu) trzeba tę linię
zakomentować - wtedy reszta integracji działa normalnie, ale most
HomeKit nie da się sparować.

**Zmiany w konfiguracji HomeKit (dodanie/usunięcie urządzenia Tuya,
strefy, sceny, zmiana portu/nazwy mostu, włączenie/wyłączenie wtyczki)
działają bez restartu procesu bridge'a.** Akcesoria HAP-python są
budowane raz przy starcie i nie da się ich dodawać/usuwać na żywo w
ramach jednej instancji mostu - dlatego każde przeładowanie konfiguracji
(np. po zapisaniu urządzeń na stronie 🧩 Wtyczki → Tuya) buduje nową
instancję mostu HomeKit i podmienia starą, zamiast zostawiać stary,
nieaktualny zestaw akcesoriów. Parowanie przechodzi przez tę podmianę
bez problemu (stan parowania w `homekit_state.json` jest niezależny od
tego, które konkretnie akcesoria most aktualnie wystawia), ale aplikacja
Dom może na chwilę pokazać most jako rozłączony w trakcie przeładowania.

## Automatyzacje: sceny, harmonogramy, eskalacja, warunki, łańcuchy, symulacja obecności

Oprócz prostych reguł "ruch -> włącz urządzenie", bridge wspiera bardziej
złożoną automatykę - wszystko zbudowane na jednym wspólnym fundamencie:
**scenach** (`bridge/scenes.py`).

**W pełni konfigurowalne z przeglądarki, bez dotykania YAML-a** - zakładka
**🎬 Automatyzacje** (`/automations`, link z górnego paska panelu) pozwala
dodawać/edytować/usuwać sceny, reguły ruchu (harmonogram + eskalacja +
dodatkowy warunek and/or/not + wyzwalanie łańcuchowe kolejnej reguły, patrz
niżej) i symulację obecności. **Wymaga zalogowania administratora
panelu** (tego samego hasła z kroku "Hasło administratora panelu"
w kreatorze - patrz sekcja "Bezpieczeństwo panelu" niżej) - dotyczy
zarówno przeglądania, jak i zapisu. Alternatywnie:
te same trzy rzeczy da się skonfigurować już **w kreatorze** przy
pierwszym uruchomieniu (kroki "Sceny" i "Reguły ruchu"), albo przez
import YAML (patrz "Konfiguracja w bazie danych" wyżej) - wszystkie trzy
drogi prowadzą do tego samego dokumentu w bazie.

### Gdzie to jest zapisane: dokument `automations`, nie `config`

Sceny/reguły ruchu/symulacja obecności trafiają do **osobnego dokumentu**
`automations` w `config.db` (patrz "Konfiguracja w bazie danych" wyżej) -
z dokładnie tego samego powodu, dla którego czujniki eBUS mają swój
dokument `sensors`: to jedyne dokumenty, które UI (kreator i panel
`/automations`) wolno mu bezpiecznie **nadpisać w całości** przy każdym
zapisie, bez ryzyka skasowania reszty konfiguracji. Kształt danych -
patrz `config.example.yaml` (sekcje `scenes`/`reguły_ruchu`/
`presence_simulation`, wciąż aktualny jako dokumentacja pól, mimo że sam
plik nie jest już bezpośrednio wczytywany) i przykłady niżej.

Ten sam wzorzec (osobny dokument, panel może go bezpiecznie nadpisać w
całości) obowiązuje też dla pól edytowanych w zakładce ⚙ Ustawienia
(patrz sekcja "Panel webowy" wyżej): dokument `satel_fields` dla
stref/wyjść/wejść IP/partycji, dokument `tuya_devices` dla urządzeń Tuya.

Configi sprzed migracji na bazę (gdzie te sekcje były wpisane bezpośrednio
w `config.yaml`) migrują się automatycznie przy pierwszym uruchomieniu -
patrz "Konfiguracja w bazie danych" wyżej.

**Zmiany z panelu/kreatora wchodzą w życie po restarcie procesu bridge'a**
(samego panelu nie trzeba restartować - patrz "Jak działa uzbrajanie/
rozbrajanie technicznie" niżej, ten sam mechanizm dwóch procesów).

### Sceny

Nazwana grupa akcji na wielu urządzeniach naraz, wywoływana jednym
zdarzeniem. Definiujesz w panelu (`/automations`) albo ręcznie w
`automations.yaml`:

```yaml
scenes:
  - name: "wykryto_intruza"
    actions:
      - {type: tuya_on, device: gniazdko_salon}
      - {type: tuya_on, device: swiatlo_korytarz}
      - {type: satel_output, output_number: 1, state: true}
      - {type: delay, seconds: 2}
      - {type: satel_virtual_input, virtual_input: motion_hall_camera}
```

Dostępne typy akcji: `tuya_on`, `tuya_off`, `tuya_on_for_duration`,
`satel_output`, `satel_virtual_input`, `satel_arm`, `satel_disarm`, `delay`.
Reguły ruchu (`reguły_ruchu`) i reguły kamer (`reguły_kamera_alarm`) mogą
wywoływać scenę zamiast pojedynczej akcji - wystarczy dodać pole `scene:
"nazwa"`. Błąd jednej akcji w scenie (np. martwe urządzenie) nie przerywa
pozostałych - sprawdzone testem.

Pole "Jasność %" (`dimmer_level_percent`) w edytorze pojawia się TYLKO po
wybraniu urządzenia skonfigurowanego jako ściemniacz (`tuya.devices[].type:
dimmer`, patrz zakładka 🔌 Tuya) - dla zwykłego gniazdka/przekaźnika nie ma
sensu i tylko myliłoby. Dotyczy zarówno akcji scen (`tuya_on`/
`tuya_on_for_duration`), jak i akcji "Włącz urządzenie na czas" w regule
ruchu niżej.

### Reguła ruchu - edytor podzielony na sekcje: Wejście, Wyjście, Warunek, Harmonogram, Eskalacja

Karta reguły ruchu w `/automations` jest podzielona logicznie na 5 sekcji,
każda w osobnej, podpisanej ramce - **1. Wejście** (co wyzwala regułę:
system + urządzenie źródłowe + wyzwalacz + rodzaj akcji), **2. Wyjście**
(system + urządzenie docelowe + czas), **3. Dodatkowy warunek**,
**4. Harmonogram**, **5. Eskalacja** - patrz sekcje niżej po szczegóły
każdej z nich.

### Wejście reguły ruchu: Satel, albo stan urządzenia Tuya/HomeWhiz/LG ThinQ/iQua/SmartThings/ESPHome (`source`)

Reguła ruchu wyzwala się nie tylko naruszeniem wejścia Satela - może też
reagować na **stan dowolnego urządzenia Tuya albo urządzenia AGD
HomeWhiz/LG ThinQ, zmiękczacza wody iQua, dowolnego urządzenia
SmartThings, albo encji urządzenia ESPHome** (patrz sekcje "Zmywarki/AGD
HomeWhiz", "Pralki/AGD LG ThinQ", "Zmiękczacze wody iQua", "SmartThings" i
"ESPHome" niżej). Pole "System" w sekcji "1. Wejście" wybiera źródło:

- **Satel (wejście)** (`source: satel_zone`, domyślne) - jak dotąd:
  `zone_number` + `trigger_on` (naruszenie/ustanie).
- **Tuya (stan urządzenia)** (`source: tuya_state`) - `source_device`
  (nazwa urządzenia Tuya) + `trigger_value` (wartość statusu, przy której
  reguła ma zadziałać - lista wyboru:
  `włączone`/`wyłączone`/`niedostępne`/`poza siecią`).
- **HomeWhiz (stan urządzenia AGD)** (`source: homewhiz_state`) -
  `source_device` (nazwa urządzenia HomeWhiz) + `trigger_value` (wartość
  statusu, przy której reguła ma zadziałać). Nazwy stanów są specyficzne dla
  modelu urządzenia (np. `finished`/`running`), więc panel `/automations`
  po wybraniu urządzenia źródłowego pobiera na żywo z chmury HomeWhiz listę
  WSZYSTKICH możliwych stanów TEGO KONKRETNEGO modelu (endpoint
  `/api/plugins/homewhiz/appliances/<nazwa>/states`, patrz
  `bridge/homewhiz_client.py: list_possible_states`) i pokazuje ją jako
  listę wyboru - zamiast wolnego tekstu na pamięć. Gdyby pobranie listy się
  nie udało (np. chwilowy brak połączenia z chmurą), pole spada z powrotem
  na wolny tekst.
- **LG ThinQ (stan urządzenia AGD)** (`source: lg_thinq_state`) - analogicznie
  do HomeWhiz: `source_device` (nazwa urządzenia LG ThinQ) + `trigger_value`
  pobierane na żywo z deskryptora profilu TEGO KONKRETNEGO modelu (endpoint
  `/api/plugins/lg_thinq/devices/<nazwa>/states`, patrz sekcja "Pralki/AGD
  LG ThinQ" niżej).
- **iQua (zmiękczacz wody)** (`source: iqua_state`) - `source_device` (nazwa
  urządzenia iQua) + `trigger_value` (`online`/`offline` - stała lista, w
  odróżnieniu od HomeWhiz/LG ThinQ nie ma tu per-modelowej listy stanów,
  patrz sekcja "Zmiękczacze wody iQua" niżej).
- **SmartThings** (`source: smartthings_state`) - `source_device` (nazwa
  urządzenia SmartThings) + `trigger_value` (zwykłe pole tekstowe - wartości
  zależą od wybranej capability/attribute urządzenia, np. `on`/`off` dla
  przełącznika, `open`/`closed` dla czujnika kontaktronowego - w
  odróżnieniu od pozostałych integracji AGD nie ma tu ani stałej, ani
  pobieranej na żywo listy, bo capability SmartThings są zbyt różnorodne,
  żeby sensownie zredukować je do jednej listy wyboru), patrz sekcja
  "SmartThings" niżej.
- **ESPHome** (`source: esphome_state`) - `source_device` w formacie
  `<urządzenie>:<object_id>` (lista wyboru pochodzi z już ZAOBSERWOWANYCH
  encji, nie z samej konfiguracji - w odróżnieniu od pozostałych integracji
  encje ESPHome są odkrywane dynamicznie, więc urządzenie musi się
  najpierw przynajmniej raz połączyć z bridgem, zanim jego encje pojawią
  się na liście) + `trigger_value` (zwykłe pole tekstowe - `włączone`/
  `wyłączone` dla przełączników/czujników binarnych, liczba dla czujników),
  patrz sekcja "ESPHome" niżej.

```yaml
reguły_ruchu:
  # Gdy zmywarka skończy zmywanie - wyślij powiadomienie (przez scenę)
  - source: homewhiz_state
    source_device: "Zmywarka"
    trigger_value: "finished"
    scene: "zmywarka_skonczyla"

  # Gdy czujnik drzwi (Tuya) się otworzy - włącz światło na 2 minuty
  - source: tuya_state
    source_device: "czujnik_drzwi_wejsciowych"
    trigger_value: "włączone"
    target_device: "swiatlo_przedpokoj"
    duration_seconds: 120
```

Reguła wyzwala się DOKŁADNIE wtedy, gdy status urządzenia **zmienia się
NA** `trigger_value` (nie przy każdym odczycie o tej samej wartości -
`RulesEngine.handle_device_state` pamięta ostatnią wartość per urządzenie,
żeby np. pętla odpytywania Tuya co kilkanaście sekund nie odpalała reguły
ponownie, dopóki stan faktycznie się nie zmieni). Tryb "aż do ustania
naruszenia" (puste/zerowe `duration_seconds`, patrz niżej) działa też dla
tych źródeł - urządzenie docelowe włącza się, gdy status STAJE SIĘ
`trigger_value`, i gaśnie, gdy status zmienia się na jakąkolwiek inną
wartość.

Gdy urządzenie Tuya zmienia stan **z poziomu samego bridge'a** (akcja innej
reguły ruchu, scena albo węzeł "Urządzenie" we Flow - w tym wariant "włącz
na X sekund", czyli `duration_seconds`/akcja `tuya_on_for_duration`), ta
zmiana trafia do wszystkich triggerów `tuya_state` NATYCHMIAST, a nie dopiero przy
najbliższym cyklu odpytywania Tuya (`tuya.status_poll_interval_seconds`,
domyślnie 30s, minimum 3s na stronie wtyczki Tuya) - dzięki temu reguły i
sceny reagujące na siebie nawzajem (np. scena włącza gniazdko, a osobna
reguła/Flow ma trigger "Tuya = włączone" na tym samym urządzeniu) odpalają
się od razu. Jeśli mimo to trigger nie odpala - np. urządzenie zmienia stan
z zewnątrz (aplikacja Tuya, pilot, inny system) - można skrócić
`status_poll_interval_seconds` do 3s na stronie wtyczki Tuya, żeby bridge
zauważał taką zmianę szybciej.

### Harmonogramy czasowe (`time_window`)

Dowolna reguła ruchu lub kamery może mieć opcjonalne pole `time_window`,
żeby była aktywna tylko w określonych godzinach:

```yaml
time_window:
  start: "sunset-15"   # 15 minut przed zachodem słońca
  end: "23:30"          # albo stały czas "HH:MM"
```

Obliczenia wschodu/zachodu robi biblioteka `astral` w pełni lokalnie (bez
zewnętrznego API pogodowego) - wymaga sekcji `location` (szerokość/
długość geograficzna) w `config.yaml`. Bez niej `sunset`/`sunrise` po
cichu NIE DZIAŁA - reguła jest wtedy traktowana jako zawsze aktywna
(patrz `bridge/scheduling.py: is_within_window`, komunikat trafia do logu,
nie przerywa działania reszty automatyki). Okna przechodzące przez północ
(np. `22:00`-`06:00`) działają poprawnie - sprawdzone testem na kilku
przypadkach brzegowych.

**Skąd bridge ma znać lokalizację?** Zakładka 🎬 Automatyzacje
(`/automations`), sekcja "🌍 Lokalizacja (wschód/zachód słońca)" - trzy
sposoby wyboru (jak w kreatorze onboardingu Home Assistant): kliknięcie na
interaktywnej mapie (Leaflet + OpenStreetMap, przeciągalny znacznik),
przycisk "📍 Wykryj lokalizację przeglądarki" (`navigator.geolocation` -
przeglądarka najpierw zapyta o pozwolenie), albo ręczne wpisanie
współrzędnych. W ODRÓŻNIENIU od sekcji "🔌 Połączenie" na stronach Satela/
eBUS (host/port/klucze) **zapisuje się na żywo, bez restartu procesu** - lokalizacja to czyste dane, nie żywe połączenie sieciowe do
zerwania (`dashboard/app.py`: `/api/config/location`, `RulesEngine.
reload_config` odświeża `self._location_cfg` i `presence_simulation.
location_cfg` od razu przy każdym przeładowaniu). Wymaga zalogowania jak
reszta ustawień; mapa i tile'e OpenStreetMap wymagają internetu tylko w
momencie wyboru punktu na mapie w przeglądarce - sama praca bridge'a
(obliczanie wschodu/zachodu z już zapisanych współrzędnych) zostaje w
pełni lokalna.

**W panelu (`/automations`) harmonogram jest "wyklikiwany"**, nie wpisywany
ręcznie - wybierasz z listy "Stały czas" / "Zachód słońca" / "Wschód
słońca" i odpowiednio zwykły zegar (`<input type="time">`) albo
przesunięcie w minutach (może być ujemne - "przed"). Panel serializuje to
z powrotem do tego samego formatu tekstowego co wyżej (`"22:00"`/
`"sunset-15"`) - identycznie dla harmonogramu reguły, warunku `time_window`
w edytorze warunków (patrz niżej) i okna symulacji obecności.

### System urządzenia docelowego: Tuya albo wyjście Satela (`target_system`)

"Urządzenie docelowe" akcji reguły ruchu ("Włącz urządzenie na czas"/
"Wyłącz urządzenie") domyślnie odnosi się do urządzenia Tuya
(`target_system: tuya`, też domyślne gdy pole w ogóle nie występuje - stare
configi działają bez zmian). Opcjonalne `target_system: satel_output`
przełącza cel na **wyjście Satela** - wtedy `target_device` jest NAZWĄ
wyjścia (klucz w `satel.monitored_outputs`, zakładka ⚙ Ustawienia -> Satel,
np. brama, syrena, przekaźnik oświetlenia podłączony do centrali), nie
urządzeniem Tuya:

```yaml
reguły_ruchu:
  - source: satel_zone
    zone_number: 7
    target_system: satel_output
    target_device: "Brama garażowa"
    duration_seconds: 15
```

Działa identycznie z każdym trybem akcji opisanym wyżej - stały czas
włączenia, "Wyłącz urządzenie" (`action: turn_off`) i "aż do ustania
naruszenia" (puste `duration_seconds`) - tyle że zamiast
`tuya.turn_on/turn_off/turn_on_for_duration` wywołuje
`satel.set_output(numer, stan)` pod spodem
(`RulesEngine._set_target_state`/`_run_on_for_duration`). Pole "Jasność %"
nie ma zastosowania dla wyjścia Satela (zwykły przekaźnik on/off, bez
ściemniania) - w edytorze znika po wybraniu tego systemu. Nazwa wyjścia,
która zniknęła z configu (np. usunięta/przemianowana w ⚙ Ustawienia),
skutkuje ostrzeżeniem w logu zamiast wywalenia procesu.

W edytorze (`/automations`) wybór jest dwuetapowy - pole **"System"**
(Tuya / Satel - wyjście) obok "Urządzenia docelowego", które podpowiada
listę zależną od wybranego systemu (urządzenia Tuya albo nazwane wyjścia
Satela). Pole "Wejście w Satelu" (numer strefy wyzwalającej regułę) jest z
tego samego powodu listą wyboru zamiast gołego numeru do wpisania na
pamięć - podpowiada nazwane wejścia z `satel.monitored_zones` (zakładka
⚙ Ustawienia -> Satel), dokładnie tak jak wybór urządzenia docelowego wyżej.

### Wirtualne wejścia IP Satela - dwa tryby wyzwalania

"Wirtualne wejście IP" (nazwa w panelu) to sposób wywołania naruszenia w
centrali Satel spoza samej centrali - np. żeby naruszenie czujki Tuya albo
zmiana stanu urządzenia HomeWhiz zgłosiła się jako naruszenie WEJŚCIA w
Satelu (integracja z systemami trzecimi, które rozumieją tylko wejścia
Satela, np. stary panel/centralka monitoringu). Konfigurowane w zakładce
🧩 Wtyczki -> Satel (`satel.virtual_inputs.inputs`), po jednej nazwie na
wejście - patrz `satel.virtual_inputs.mode` w `config.example.yaml` dla
wyboru trybu poniżej.

**Tryb "library" (domyślny, zalecany)** - to NIE jest osobna funkcja
sprzętowa ETHM-1 Plus. To zwykłe WYJŚCIE (numer 1-256, ten sam zakres co
`satel.monitored_outputs`), które instalator zaprogramował w DLOADX tak,
żeby jego załączenie symulowało wewnątrz centrali naruszenie wejścia/czujki.
Wyzwala się je DOKŁADNIE tym samym poleceniem co zwykłe wyjście
(`SatelIntegraClient.set_output`, biblioteka `satel_integra`) - przez TO
SAMO połączenie integracji (port 7094) co reszta poleceń (uzbrojenie,
sterowanie innymi wyjściami), uwierzytelnione wspólnym
`satel.integration_key` - **bez** osobnego portu/klucza per wejście.
Konfiguracja wejścia to więc tylko nazwa + numer wyjścia. Ponieważ centrala
Satel Integra obsługuje TYLKO JEDNEGO klienta integracji naraz i serializuje
na nim wszystkie polecenia zapisu, wyzwolenie wirtualnego wejścia w tym
trybie CZEKA w tej samej kolejce co inne polecenia.

**Tryb "http"** - funkcja "Wejścia IP" modułu ETHM-1: osobne, ZWYKŁE,
NIEUWIERZYTELNIONE żądanie HTTP GET na skonfigurowany port
(`satel.virtual_inputs.port`), `http://{host}:{port}/{nazwa}` -
`{nazwa}` to WPROST nazwa wejścia (fragment ścieżki URL, NIE parametr
zapytania), **BEZ ŻADNEGO klucza/hasła/kodu DLOADX** - dwie wcześniejsze
wersje tego projektu błędnie zakładały najpierw klucz per wejście, potem
błędnie wspólny klucz całego modułu; obie wersje były niepoprawne
(potwierdzone przez użytkownika na prawdziwym sprzęcie) i zostały
usunięte - patrz `SatelVirtualInputTrigger` w `bridge/satel_client.py`.
Idzie przez OSOBNE połączenie, NIEZALEŻNE od kolejki poleceń protokołu
integracji - użyj tego trybu, jeśli wyzwalanie wirtualnych wejść ma
działać bez czekania za innymi poleceniami (np. w trakcie intensywnej
automatyki). Koszt: dodatkowa konfiguracja (osobny port) i zależność od
wersji firmware ETHM-1 (moduł NIE zwraca standardowego kodu HTTP 200 dla
tych zapytań - klient celowo ignoruje kod odpowiedzi i traktuje sam brak
wyjątku sieciowego jako sukces). W tym trybie aktywacja jest z definicji
JEDNORAZOWYM impulsem - protokół nie ma odpowiednika "przywróć".

Tryb i port HTTP wybiera się na stronie `/plugins/satel`, sekcja
"🔌 Połączenie" ("Wirtualne wejścia IP - tryb wyzwalania"), oddzielnie od
samej listy nazwanych wejść (nazwa + numer, TEN SAM kształt niezależnie od
trybu - numer jest po prostu nieużywany w trybie "http") w sekcji "Strefy,
wyjścia, wejścia IP, partycje" tej samej strony.

**Przycisk "TEST"** w sekcji "🧪 Test wyjścia / wejścia wirtualnego IP" (pod
sekcją "🔌 Połączenie" na stronie `/plugins/satel`) pozwala jednorazowo
sprawdzić działanie na żywo: w trybie "library" podaje się numer wyjścia
(używa już zapisanego klucza integracji, bez duplikowania go), w trybie
"http" wybiera się z listy już skonfigurowanych wejść (nazwa) i wysyła
zwykłe żądanie GET - działa od razu po zapisaniu połączenia, bez restartu
procesu bridge'a.

### Wyjście reguły ruchu: aktywacja wirtualnego wejścia IP Satela

Akcja "Wyjście - co się dzieje" reguły ruchu może, zamiast włączać/wyłączać
urządzenie docelowe albo uruchamiać scenę, **aktywować wirtualne wejście
IP** Satela (ten sam mechanizm, którego używa akcja sceny
`satel_virtual_input` oraz przycisk "Aktywuj" na stronie głównej - patrz
"Ręczna aktywacja..." niżej):

```yaml
reguły_ruchu:
  - source: tuya_state
    source_device: "czujnik_drzwi_garazowych"
    trigger_value: "włączone"
    virtual_input: motion_hall_camera
    duration_seconds: 30       # opcjonalne - patrz "Czas włączenia" niżej
```

Pole `virtual_input` (nazwa - klucz w `satel.virtual_inputs.inputs`,
zakładka 🧩 Wtyczki -> Satel) zastępuje `target_device`/`target_system`/
`dimmer_level_percent` - jasność % nie ma tu zastosowania (wejście IP nie
jest ściemniaczem). W edytorze (`/automations`) wybiera się z listy
wyboru "Aktywuj wejście IP Satela" w polu "Akcja".

**Czas włączenia (`duration_seconds`)** działa analogicznie do włączenia
urządzenia (patrz "System urządzenia docelowego" wyżej) - w trybie
"library" to REALNE włączenie/wyłączenie wyjścia (`set_output`), dokładnie
jak dla wyjścia Satela:

- **Puste albo `0`** - "do ustania naruszenia/wyłączenia wyzwalacza":
  reguła włącza wyjście przy "violated" i wyłącza je przy "restored" -
  jedna reguła sama obsługuje obie strony (jak dla urządzenia/wyjścia),
  niezależnie od `trigger_on`.
- **Dodatnia liczba sekund** - włącza wyjście teraz (na wyzwolenie
  wskazane przez `trigger_on`, domyślnie "violated"), potem samo wyłącza
  je po upływie czasu - DOKŁADNIE jedno wyzwolenie źródła uruchamia całą
  sekwencję, tryb "do ustania" jest wtedy wyłączony.

W trybie "http" `duration_seconds` działa analogicznie, ale ponieważ
aktywacja jest jednorazowym impulsem (brak odpowiednika "przywróć" w tym
protokole), "włączenie" i "wyłączenie" to DWA wywołania tego samego żądania
HTTP - jak dwukrotne naciśnięcie tego samego przycisku.

### Ręczna aktywacja wirtualnego wejścia z panelu głównego

Strona główna (`/`) ma osobną kartę "Wirtualne wejścia IP (Satel)" z
przyciskiem "▶ Aktywuj" przy każdym skonfigurowanym wirtualnym wejściu
(`satel.virtual_inputs.inputs`, zakładka 🧩 Wtyczki -> Satel) - do
jednorazowego, ręcznego wywołania niezależnie od automatyzacji (bez stanu
do odczytania - stąd sam przycisk, bez statusu jak przy wejściach/
wyjściach wyżej na tej samej stronie).

Wymaga zalogowania (jak reszta sterowania - uzbrojenie/rozbrojenie). Panel
webowy to osobny proces bez żywego połączenia z Satelem, więc kliknięcie
idzie przez tę samą kolejkę komend w bazie SQLite, którą już wykorzystuje
uzbrojenie/rozbrojenie (`POST /api/satel/virtual-inputs/<nazwa>/trigger` ->
`history.enqueue_command("satel_virtual_input", ...)` -> bridge odbiera i
wykonuje w `RulesEngine._execute_command` w ciągu ok. 1.5s) - przycisk
pokazuje "⏳..." w trakcie oczekiwania i wynik (✅/❌) po wykonaniu.

### Włączanie/wyłączanie urządzeń Tuya z panelu głównego

Karta "Urządzenia Tuya" na stronie głównej pokazuje, obok statusu, przycisk
"⏻ Włącz"/"⏻ Wyłącz" dla każdego urządzenia, którego stan jest znany
(włączone/wyłączone) - urządzenia z nieznanym/niedostępnym stanem (jeszcze
nieodczytane, albo np. czujniki bez faktycznego przekaźnika) przycisku nie
dostają. Działa dla urządzeń lokalnych i chmurowych (Tuya Cloud) - dokładnie
tak samo jak wirtualne wejścia wyżej: przycisk idzie przez kolejkę komend w
bazie (`POST /api/tuya/<nazwa>/on` albo `/off` ->
`history.enqueue_command("tuya_on"/"tuya_off", ...)` -> bridge wykonuje w
`RulesEngine._execute_command`), wymaga zalogowania, pokazuje "⏳..." w
trakcie oczekiwania. Po wykonaniu komendy bridge sam dopytuje o świeży stan
tego jednego urządzenia (`RulesEngine._schedule_tuya_status_refresh`, ok.
1,5s później) zamiast czekać na kolejny pełny cykl odpytywania (domyślnie co
15s) - karta pokazuje więc poprawny przycisk "Wyłącz"/"Włącz" praktycznie od
razu po kliknięciu, a nie dopiero po przeładowaniu statusu.

### Przełączniki wielobwodowe i ściemniacze z nietypowym DP (urządzenia lokalne)

Dla urządzeń **lokalnych** (`tuya.devices`, sterowanych bez chmury) domyślne
sterowanie zakłada, że włącznik/wyłącznik to DP `"1"` - to działa dla
zdecydowanej większości gniazdek i pojedynczych przełączników, ale zawodzi
dla: (1) przełączników **wielobwodowych** (np. włącznik 2-gniazdowy
sterujący dwiema żarówkami pod jednym `id`/`ip`), gdzie sterowanie tylko
DP `"1"` rusza jeden obwód, a drugi zostaje bez zmian; (2) niektórych
modułów **ściemniaczy**, których włącznik/wyłącznik wcale nie siedzi pod
DP `"1"` (częste dla kategorii "Dimmer switch" - realny kod to np.
`switch_led`), więc próba wysłania `{"1": true}` trafia w nieistniejący
DP i jest po cichu ignorowana - urządzenie "nie włącza się" mimo braku
błędu w logach.

**Rozwiązanie: pobierz opis pól (`dp_schema`)** dla takiego urządzenia -
jeden przycisk **"🔍 Pobierz opisy pól"** na stronie 🧩 Wtyczki → Tuya,
działający dla wszystkich urządzeń naraz (lokalnych i chmurowych, wymaga
zapisanych poświadczeń Tuya Cloud, patrz wyżej "Konto Tuya Cloud") -
odtąd bridge zna realne kody DP tego urządzenia i **sam
odnajduje wszystkie DP pasujące do wzorca przełącznika** (`switch_N`,
`switch_led`), sterując nimi **wszystkimi naraz** w jednej komendzie
(`set_multiple_values`) zamiast zgadywać DP `"1"`. Bez pobranego opisu
pól zachowanie zostaje bez zmian (DP `"1"`, tak jak dotychczas) - to
czysto opcjonalne doprecyzowanie, nie wymaga żadnej ręcznej konfiguracji
poza jednym kliknięciem tego przycisku.

### Czytelne statusy urządzeń Tuya innych niż włącznik (czujniki, liczniki...)

Urządzenia Tuya, które nie są zwykłym gniazdkiem/przełącznikiem (czujniki
CO2/zalania/wilgotności, kamery, liczniki, sterowniki nawodnienia...) nie
mają jednego pola "włączone/wyłączone" - `RulesEngine._apply_tuya_device_status`
pokazuje wtedy wszystkie pola raportowane przez urządzenie jako czytelny
tekst (`etykieta: wartość | etykieta: wartość`) zamiast samego "?".

- Urządzenia sterowane przez **Tuya Cloud** dostają to za darmo - chmura
  sama zwraca pola z nazwą (`code`, np. `va_temperature`, `co2_value`).
- Urządzenia **lokalne** (LAN/Zigbee) znają tylko surowe numery pól (DP) bez
  nazw - dopóki nie pobierzesz ich opisu, karta pokaże surowe
  `numer_pola: wartość`. Przycisk **"🔍 Pobierz opisy pól"** na stronie
  🧩 Wtyczki → Tuya pobiera dla wszystkich skonfigurowanych urządzeń
  (lokalnych i chmurowych naraz) ich opis pól z Tuya Cloud
  (`devices/{id}/specifications`, wymaga zapisanych poświadczeń Tuya Cloud)
  i zapisuje go trwale przy urządzeniu (`dp_schema`) - odtąd karta pokazuje
  nazwane, przeskalowane wartości (np. `temperatura: 23.5C`) zamiast
  numerów.
- To samo dotyczy urządzeń sterowanych przez **Tuya Cloud** bez pól o
  znanej nazwie (np. sterowniki nawodnienia z niestandardowymi kodami) -
  ten sam przycisk działa analogicznie dla urządzeń chmurowych.

### Eskalacja przy powtarzających się naruszeniach

Reguła ruchu z sekcją `escalation` liczy naruszenia w ruchomym oknie
czasowym; po przekroczeniu progu wywołuje MOCNIEJSZĄ scenę zamiast
zwykłej akcji:

```yaml
escalation:
  threshold_count: 3       # 3 naruszenia...
  window_seconds: 120       # ...w ciągu 120 sekund...
  escalated_scene: "wykryto_intruza"   # ...wywołują tę scenę
```

Naruszenia rozłożone w czasie (poza oknem) nie kumulują się - sprawdzone
testem, że pojedyncze sporadyczne ruchy nie wywołują fałszywej eskalacji.

### Dodatkowy warunek reguły (`condition`: and/or/not/state/time_window)

Każda reguła ruchu może mieć opcjonalne pole `condition` - dowolnie
zagnieżdżony warunek logiczny (AND/OR/NOT), analogiczny do `condition:` w
Home Assistant, który MUSI być spełniony, żeby reguła zadziałała (poza
zwykłym dopasowaniem strefy i `time_window` wyżej - te działają zawsze
razem). Dwa typy liścia:

- `state` - porównanie aktualnej wartości DOWOLNEGO statusu widocznego na
  panelu głównym (wejście/wyjście Satela, urządzenie Tuya, czujnik kotła -
  ten sam klucz, co w kolumnie "key" pod `/api/status`, np.
  `satel_input:3`, `tuya:gniazdko_salon`) z zadaną wartością - `equals`,
  `not_equals`, albo dla wartości liczbowych (temperatura, wilgotność, CO2...)
  `gt`/`gte`/`lt`/`lte` (większe/większe-równe/mniejsze/mniejsze-równe -
  np. "temperatura kotła powyżej 25°C"). Wartość nie do porównania liczbowo
  (np. status tekstowy przy operatorze liczbowym) traktowana jest jako
  NIESPEŁNIONY warunek, a nie błąd. Ten sam mechanizm obsługuje też
  **"inna automatyzacja jest uruchomiona"** - patrz osobny akapit niżej.
- `time_window` - dokładnie ten sam format co pole `time_window` reguły
  wyżej (w tym `sunset`/`sunrise`), ale jako warunek podrzędny (przydatne
  wewnątrz `not`, żeby wyrazić "poza tym oknem").

```yaml
reguły_ruchu:
  - source: satel_zone
    zone_number: 12
    target_device: gniazdko_salon
    duration_seconds: 60
    condition:
      type: and
      conditions:
        - {type: state, key: "satel_input:9", equals: "naruszone"}   # ktoś jest w przedpokoju
        - type: not
          conditions:
            - {type: time_window, start: "22:00", end: "06:00"}       # ...ale NIE w nocy
```

Edytor w panelu (`/automations`, sekcja "Reguły ruchu") ma do tego
graficzny konstruktor grup AND/OR/NOT z dowolnym zagnieżdżaniem - klucze
statusu wybiera się z listy (to, co panel akurat odczytał), zamiast wpisywać
je ręcznie. **Wybór klucza jest dwustopniowy**: najpierw "System" (Satel
wejście/wyjście/partycja, Tuya, HomeWhiz, kocioł/eBUS, zdrowie systemu,
automatyzacja, MQTT), potem dopiero "Status" - lista drugiego kroku jest
przefiltrowana do wybranego systemu, więc przy wielu skonfigurowanych
urządzeniach nie trzeba przewijać jednej długiej, płaskiej listy wszystkich
kluczy naraz. **Pole wartości też jest listą wyboru zależną od wybranego
statusu** - dla wejścia/wyjścia Satela, urządzenia Tuya czy strefy panel
sam podpowiada właściwe słowa (`naruszone`/`OK`, `włączone`/`wyłączone`,
`uzbrojona`/`rozbrojona`...), więc nie da się przekręcić literówką wartości,
która i tak nigdy by się nie dopasowała. Dla statusów bez skończonego
zbioru wartości (np. odczyt liczbowy z kotła) zostaje zwykłe pole tekstowe.
Warunek z błędem (np. nieznany typ) jest odrzucany przy zapisie; warunek,
który w trakcie działania nie da się obliczyć (np. odwołuje się do klucza,
który zniknął z configu), traktowany jest jako NIESPEŁNIONY (reguła
bezpiecznie się nie uruchamia, zamiast wywalić cały proces bridge'a) -
sprawdzone testem.

### Warunek "inna automatyzacja jest uruchomiona"

Zwykły warunek `state`, tyle że pod kluczem `automation:<nazwa>` (kategoria
`automation`, wartości `uruchomiona`/`bezczynna`) - bez żadnego osobnego
typu warunku, bo mechanizm statusu (ten sam co dla wejść Satela/urządzeń
Tuya) już wystarcza. Każda **nazwana** scena i **nazwana** reguła ruchu z
akcją "Włącz urządzenie na czas" zapisuje ten status: `uruchomiona` na
czas wykonywania (sceny - cała lista akcji po kolei, włącznie z `delay`;
reguły - cały czas trwania `duration_seconds`), `bezczynna` poza tym.
Akcje natychmiastowe ("Wyłącz urządzenie", wyzwalacz "ustanie naruszenia")
i reguły bez nazwy nie mają czego zaznaczać - nie dają się w ten sposób
odpytać.

```yaml
scenes:
  - name: "podlewanie_trawnika"
    actions:
      - {type: tuya_on_for_duration, device: zawor_ogrod, duration_seconds: 600}

reguły_ruchu:
  - source: satel_zone
    zone_number: 5
    name: "swiatlo_na_taras"
    target_device: lampa_taras
    duration_seconds: 120
    condition:
      type: not
      conditions:
        - {type: state, key: "automation:podlewanie_trawnika", equals: "uruchomiona"}
```

(powyżej: NIE zapalaj światła na tarasie, jeśli akurat leci podlewanie -
np. żeby nie kusić czujki ruchu spryskiwaczem). W edytorze (`/automations`)
klucz `automation:<nazwa>` pojawia się na liście warunku "state" tak samo
jak każdy inny status - dopiero PO PIERWSZYM uruchomieniu bridge'a z tą
sceną/regułą w configu (albo po `reload_config`), z wartością zasianą od
razu jako `bezczynna`, żeby dało się warunek ułożyć zanim cokolwiek
faktycznie się uruchomi. Nazwa sceny i nazwa reguły ruchu muszą być
unikalne WZGLĘDEM SIEBIE (nie tylko w obrębie własnej listy) - obie dzielą
jedną wspólną przestrzeń kluczy `automation:<nazwa>`, więc kolizja
nadpisywałaby sobie nawzajem status; odrzucane przy zapisie.


bezpiecznie się nie uruchamia, zamiast wywalić cały proces bridge'a) -
sprawdzone testem.

### Wyzwalacz reguły: naruszenie czy jego ustanie (`trigger_on`)

Domyślnie reguła ruchu wyzwala się w momencie **naruszenia** czujki
(`trigger_on: violated` - też domyślne, gdy pole w ogóle nie występuje,
więc stare configi działają bez zmian). Opcjonalne `trigger_on: restored`
odwraca to - reguła wyzwala się dopiero, gdy czujka **wraca do stanu OK**
(np. czujnik ruchu przestaje wykrywać ruch, kontraktron drzwi/okna się
zamyka). Przydatne do zgaszenia światła dokładnie wtedy, gdy naruszenie
faktycznie ustało, zamiast zgadywać stały czas w `duration_seconds`:

```yaml
reguły_ruchu:
  - zone_number: 12
    trigger_on: restored
    target_device: swiatlo_korytarz
    action: turn_off
```

`action: turn_off` (dostępne tylko dla akcji na pojedynczym urządzeniu,
nie dla scen) wyłącza `target_device` natychmiast, bez `duration_seconds`/
`dimmer_level_percent` - w przeciwieństwie do domyślnej akcji (włączenie
na czas), która i tak już samodzielnie gasi urządzenie po upływie
`duration_seconds`. W edytorze (`/automations`) odpowiada temu pole
"Wyzwalacz" (Naruszenie czujki / Ustanie naruszenia) obok pola "Akcja",
gdzie doszła nowa opcja "Wyłącz urządzenie".

### Odliczanie po restarcie i diagnostyka reguł ruchu

Po udanym włączeniu na określony czas bridge zapisuje termin wyłączenia
w bazie historii. Przy ponownym uruchomieniu wczytuje termin i sprawdza
przypisanie urządzenia. Dotyczy to wyjść Satela, wejść wirtualnych w trybie
biblioteki oraz urządzeń Tuya z identyfikatorem. Bridge wznawia wyłącznie
odliczanie do wyłączenia. Nie ponawia włączenia ani impulsów HTTP.
Opóźnienia w scenach i Flow oraz reguły bez czasu trwania są poza tym mechanizmem.

Jeśli termin minął w czasie przerwy, bridge może wysłać wyłączenie jeszcze
przez **5 minut po terminie**. W tym czasie czeka na połączenie z centralą
i ponawia nieudane próby. Po przekroczeniu limitu trzeba sprawdzić stan
ręcznie. Zmiana przypisania, wyłączenie integracji lub wykrycie, że urządzenie
jest już wyłączone, zatrzymują wznowione odliczanie. Bridge nie widzi zmian
ręcznych wykonanych w czasie przerwy, jeśli urządzenie wróciło do stanu
włączonego przed kolejnym odczytem.

W panelu **Automatyzacje → Diagnostyka reguł ruchu** po zalogowaniu zobaczysz
zaplanowane wyłączenia i 300 ostatnich wpisów. Filtry pozwalają wyszukać
regułę, urządzenie lub powód pominięcia. Dla prostego warunku liczbowego
widać również odczyt i próg. Widok pobiera dane co 5 sekund, gdy jest otwarty
i karta jest widoczna. Wynik polecenia opisuje działanie bridge'a i nie
zastępuje potwierdzenia stanu fizycznego urządzenia.

### Włączenie "aż do ustania naruszenia" (puste albo zerowe `duration_seconds`)

Każdy cel reguły ma osobne odliczanie. Ponowne wyzwolenie jednego celu
nie przerywa odliczania pozostałych. Po zmianie mapowania Satela odliczanie
kończy się na tym samym numerze wyjścia, na którym się rozpoczęło.

Jeśli reguła włączyła urządzenie do ustania naruszenia, zdarzenie
`restored` kończy tę aktywację również po zamknięciu okna czasowego.
Bridge pamięta aktywację w ramach bieżącego procesu.

Domyślna akcja "Włącz urządzenie na czas" wymaga stałego czasu
(`duration_seconds`) - urządzenie gaśnie po jego upływie, NIEZALEŻNIE od
tego, czy naruszenie nadal trwa. Jeśli pole "Czas włączenia (s)" w
edytorze zostanie puste ALBO wpisane jawnie jako **0** (albo
`duration_seconds` w ogóle nie występuje w YAML-u - obie wartości znaczą
dokładnie to samo, 0 jest tylko wygodniejszym sposobem wpisania tego w
polu liczbowym), reguła przełącza się w tryb **"aż do ustania
naruszenia"**: urządzenie włącza się przy naruszeniu i gaśnie dokładnie
wtedy, gdy naruszenie ustaje - bez zgadywania czasu, bez osobnej drugiej
reguły z `trigger_on: restored`/`action: turn_off`. Jedna reguła sama
obsługuje obie strony (`RulesEngine._is_until_restored`/
`_rule_matches_trigger` sprawiają, że taka reguła widzi zarówno
"violated", jak i "restored" tego samego wejścia, ignorując pole
`trigger_on` - ono nie ma tu zastosowania, bo reguła i tak reaguje na obie
strony):

```yaml
reguły_ruchu:
  - zone_number: 5
    target_device: swiatlo_korytarz
    # brak duration_seconds (albo duration_seconds: 0) = włącz na
    # naruszenie, wyłącz na jego ustanie
```

Ten tryb działa TAK SAMO dla wejścia "stan urządzenia" (patrz niżej) -
urządzenie włącza się, gdy status STAJE SIĘ wartością wyzwalającą, i gaśnie,
gdy status zmienia się na inną.

`dimmer_level_percent` nadal działa normalnie (ustawia jasność przy
włączeniu). Ten tryb NIE tworzy zadania w tle (`turn_on_for_duration`) -
to zwykłe włączenie/wyłączenie, więc nie pojawia się w statusie
`automation:<nazwa>` (patrz "Warunek 'inna automatyzacja jest
uruchomiona'" wyżej - to zasięganie dotyczy tylko reguł ze STAŁYM czasem
włączenia).

### Wyzwalanie łańcuchowe (`then_trigger_rule`)

Reguła ruchu może mieć nazwę (`name`) i opcjonalne pole
`then_trigger_rule` wskazujące na nazwę INNEJ reguły - po zadziałaniu
(włącznie z eskalacją) ta pierwsza reguła od razu uruchamia drugą,
dokładnie tak, jakby druga zareagowała na własny trigger. Druga reguła
nadal respektuje WŁASNY `time_window`/`condition` - łańcuch tylko ją
wywołuje, nie omija jej warunków.

```yaml
reguły_ruchu:
  - name: wejscie_do_domu
    source: satel_zone
    zone_number: 3
    target_device: swiatlo_przedpokoj
    duration_seconds: 120
    then_trigger_rule: powiadom_o_wejsciu

  - name: powiadom_o_wejsciu
    source: satel_zone
    zone_number: 3            # nieużywane przy wyzwoleniu łańcuchowym -
                               # reguła i tak potrzebuje pasować do jakiegoś
                               # source/zone_number, żeby przejść walidację
    scene: powiadomienie_wejscie
```

Limit głębokości łańcucha (5 poziomów) chroni przed nieskończoną pętlą,
gdyby dwie reguły wskazywały wzajemnie na siebie (`A -> B -> A -> ...`) -
sprawdzone testem, że taki cykl kończy się (z ostrzeżeniem w logu), zamiast
zawiesić proces. Panel (`/automations`) waliduje przy zapisie, że nazwa
docelowa istnieje i że reguła nie wskazuje sama na siebie.

**Zwijane karty reguł w panelu** - przy wielu regułach edytor w
`/automations` łatwo zaśmiecić długimi, rozwiniętymi formularzami. Pole
nazwy reguły siedzi teraz w nagłówku karty (po lewej stronie przycisku
"▼ Zwiń"/"▶ Rozwiń"), więc widać je nawet po zwinięciu. Reguły wczytane z
serwera (już zapisane) startują zwinięte; nowo dodana reguła ("+ Dodaj
regułę") zostaje rozwinięta do edycji, a po kliknięciu "Zapisz
automatyzacje" wszystkie karty zwijają się razem.

### Wiele źródeł (AND/OR) i wiele akcji w jednej regule (`sources`/`actions`)

Domyślnie reguła ruchu ma dokładnie JEDNO źródło (`source`/`zone_number`
albo `source_device`/`trigger_value`) i JEDEN cel (`target_device` albo
`virtual_input`) - to nadal działa bez zmian i to właśnie budują starsze
configi. Opcjonalne pola `sources` (lista) i `actions` (lista) rozszerzają
to na wiele źródeł łączonych logiką AND/OR i/albo wiele urządzeń
uruchamianych naraz, bez potrzeby duplikowania całej reguły albo
zakładania osobnej sceny jako pośrednika:

```yaml
reguły_ruchu:
  - name: "podwojne_wejscie"
    sources:
      - {source: satel_zone, zone_number: 3}
      - {source: satel_zone, zone_number: 5}
    source_combinator: and   # domyślnie "or", gdy pole pominięte
    actions:
      - {target_device: lampa_salon}
      - {target_device: wiatrak, dimmer_level_percent: 60}
    duration_seconds: 300
```

- **`source_combinator: or`** (domyślne) - reguła reaguje, gdy KTÓREKOLWIEK
  z wymienionych źródeł się wyzwoli, dokładnie tak samo jak dziś działałoby
  N osobnych reguł z tym samym celem - różnica jest wyłącznie w tym, że
  nie trzeba ich duplikować ani synchronizować przy zmianie akcji/warunku/
  harmonogramu.
- **`source_combinator: and`** - reguła wyzwala się dopiero, gdy WSZYSTKIE
  wymienione źródła są jednocześnie aktywne (np. dwie strefy naruszone
  naraz) - i to jest coś, czego pojedyncze `condition` (patrz wyżej) nie
  dawało zrobić jako część samego wyzwalacza, tylko jako dodatkowy warunek
  gdy inne źródło JUŻ się wyzwoliło. Ewaluacja jest krawędziowa (fire tylko
  na przejściu stanu): powtórna aktualizacja już-aktywnego źródła nie
  odpala reguły ponownie, a "ustanie" (powrót do stanu, w którym nie
  wszystkie źródła są już aktywne) wyzwala regułę z `trigger="restored"` -
  respektuje to samo `trigger_on`/tryb "aż do ustania naruszenia" co
  pojedyncze źródło.
- Źródła w liście mogą być RÓŻNYCH typów (np. jedna strefa Satela + jeden
  stan urządzenia Tuya w tej samej regule).
- **`actions`** - lista wielu celów; każdy wpis ma te same pola co
  pojedynczy cel (`target_device`+opcjonalnie `target_system`/
  `dimmer_level_percent`, albo `virtual_input`). Wszystkie cele w liście
  współdzielą resztę zachowania reguły (`duration_seconds`, `action:
  turn_off`, tryb "aż do ustania naruszenia") - różnią się tylko samym
  urządzeniem/jasnością. Przy stałym czasie włączenia (`duration_seconds`)
  wszystkie cele startują i kończą jako JEDNA grupa (`asyncio.gather`), więc
  status `automation:<nazwa>` poprawnie obejmuje cały czas trwania grupy,
  a nie tylko pierwszego/najkrócej trwającego celu.
- W edytorze (`/automations`) odpowiadają temu przyciski "+ Dodaj kolejne
  źródło" (sekcja "1. Wejście", z selektorem OR/AND, gdy dodano więcej niż
  jedno) i "+ Dodaj kolejne urządzenie" (sekcja "2. Wyjście", widoczny
  tylko dla akcji "Włącz urządzenie na czas"/"Wyłącz urządzenie" - scena i
  wirtualne wejście Satela pozostają jednokrotne). Reguła z dokładnie
  jednym źródłem/celem jest zapisywana w starym, pojedynczym formacie
  (`source`/`target_device`...) - `sources`/`actions` pojawiają się w
  configu tylko wtedy, gdy faktycznie jest ich więcej niż jeden.

### Włączanie/wyłączanie i usuwanie sceny/reguły (`enabled`)

Każda karta sceny i reguły ruchu w edytorze (`/automations`) ma
przełącznik **"Włączona"** w nagłówku (obok przycisku "usuń"). Odznaczenie
go zapisuje `enabled: false` - wyłączona automatyzacja zostaje w configu
(nie trzeba jej usuwać i odtwarzać, żeby tymczasowo ją wstrzymać), ale nie
uruchamia się z ŻADNEGO miejsca, które przez nią przechodzi:

- wyłączona **reguła ruchu** - w ogóle nie jest brana pod uwagę w
  `RulesEngine.handle_motion()` (naruszenie/ustanie naruszenia jej
  przypisanej strefy jest po prostu ignorowane), ani jako cel
  wyzwolenia łańcuchowego (`then_trigger_rule`) - łańcuch zatrzymuje się
  bez błędu, z wpisem w logu.
- wyłączona **scena** - `SceneRunner.run()` (jedyny punkt faktycznego
  wykonania sceny w całym bridge'u) pomija ją bez względu na to, kto ją
  wywołuje: reguła ruchu (`scene:`), eskalacja (`escalated_scene`), reguła
  kamery, automatyka kotła.

Domyślne `enabled: true` (przełącznik zaznaczony) NIE jest zapisywane
jawnie w YAML-u - żeby nie zaśmiecać configu istniejących (starszych)
scen/reguł bez tego pola, bez zmiany zachowania. Karty wyłączonych
automatyzacji są w edytorze wizualnie przyciemnione.

**Usuwanie wymaga potwierdzenia** - przyciski "✕ usuń scenę"/"✕ usuń
regułę" pytają (`confirm()` z nazwą sceny/reguły) przed usunięciem karty z
formularza, żeby przypadkowe kliknięcie nie skasowało całej
skonfigurowanej automatyzacji bez ostrzeżenia (usunięcie z formularza
staje się trwałe dopiero po kliknięciu "Zapisz automatyzacje").

### Symulacja obecności

Losowe włączanie/wyłączanie wybranych urządzeń Tuya w oknie czasowym -
włączasz ręcznie na czas wyjazdu (`presence_simulation.enabled: true`,
przełącznik w panelu `/automations` albo wprost w `automations.yaml`).
Celowo NIEZALEŻNA od stanu uzbrojenia centrali - prostsze i bardziej
przewidywalne niż automatyczne wiązanie z trybem alarmu.

```yaml
presence_simulation:
  enabled: true
  devices: [swiatlo_korytarz, gniazdko_salon]
  window: {start: "sunset", end: "23:30"}   # opcjonalnie - bez okna aktywna cały czas
  min_interval_minutes: 10
  max_interval_minutes: 40
```

### Automatyka wyzwalana danymi z kotła

`boiler_rules` działa jak alarmy progowe, ale zamiast tworzyć alert w
panelu, wywołuje scenę - np. ochrona przed mrozem (bardzo niska
temperatura zewnętrzna -> włącz grzałkę). Ma własny `cooldown_seconds`,
żeby wahania wartości blisko progu nie odpalały sceny co odczyt -
sprawdzone testem.

## Edytor Flow (beta) - graf węzłów w stylu Node-RED

Zakładka **🔀 Flow** to alternatywny sposób budowania automatyzacji obok
"reguł ruchu" opisanych wyżej - zamiast jednego formularza z sekcjami
(Wejście/Wyjście/Warunek/Harmonogram/Eskalacja), rysuje się graf węzłów
połączonych przewodami, wzorem Node-RED. **Status: beta** - działa
równolegle do reguł ruchu (`reguły_ruchu` w dokumencie `automations`),
niczego z nich nie zastępuje ani nie usuwa. Docelowo ma stać się głównym
sposobem budowania automatyzacji krok-po-kroku, ale to długoterminowy
kierunek, nie coś co dzieje się automatycznie przy aktualizacji - istniejące
reguły ruchu i sceny działają bez zmian i nie wymagają migracji.

Edytor działa też na telefonie - poniżej szerokości ok. 820px układ
przechodzi z trzech kolumn (paleta/płótno/panel boczny) na jedną, pełną
szerokość, a przeciąganie węzłów po płótnie obsługuje dotyk (Pointer
Events), nie tylko mysz. Płótno ma stały rozmiar 2200x1400px niezależnie od
ekranu, więc nad nim jest pasek powiększenia (➖/➕/procent, "🔍 Dopasuj
widok", "100%") - na telefonie przy otwarciu flow powiększenie dobiera się
automatycznie tak, żeby zmieścić wszystkie węzły na raz, bez przewijania w
obu osiach. Płótno obsługuje też szczypanie dwoma palcami (pinch-to-zoom) -
to samo powiększenie, co przyciski/pasek, tylko sterowane gestem.

### 14 typów węzłów

| Węzeł | Rola | Konfiguracja |
|---|---|---|
| ⚡ Trigger | wejście grafu | źródło (Satel/Tuya/HomeWhiz/LG ThinQ/iQua/SmartThings), wyzwalacz |
| 📥 MQTT in | wejście grafu | temat MQTT (drugie możliwe wejście obok Trigger) |
| ❓ Warunek | rozgałęzienie | operator (`>`,`<`,`>=`,`<=`,`==`,`!=`) i wartość porównania (payload wiadomości) - dwa wyjścia: "spełniony"/"inaczej" |
| 🔍 Warunek stanu | rozgałęzienie | DOWOLNY klucz statusu widoczny na panelu głównym (np. `satel_input:9`, `tuya:gniazdko_salon`, wybierany dwustopniowo: System -> Status) + operator (równa się/różna od/większe/większe-równe/mniejsze/mniejsze-równe) - dwa wyjścia, jak Warunek, ale niezależnie od payloadu wiadomości |
| 🧩 Warunek złożony | rozgałęzienie **albo wejście grafu** | zagnieżdżone drzewo AND/OR/NOT z liśćmi Warunek stanu / Okno czasowe - dwa wyjścia: "spełniony"/"inaczej" (patrz niżej); zostawiony bez podłączonego wejścia działa jak trzecie możliwe wejście grafu, obok Trigger/MQTT in (patrz niżej) |
| 🔌 Urządzenie | akcja | system (Tuya / Satel wyjście / Satel wirtualne wejście), urządzenie docelowe, wartość (włącz/wyłącz/zmiana stanu, jasność dla ściemniaczy Tuya) |
| 🔧 Ustaw pole Tuya | akcja | urządzenie Tuya, kod pola (DP) wybierany z listy odkrytej przez "🔍 Pobierz opisy pól" (albo wpisany ręcznie), wartość - generyczny odpowiednik przycisków w apce Tuya, których nie ma jako osobnej akcji (patrz niżej) |
| 🎬 Scena | akcja | uruchamia istniejącą scenę po nazwie |
| ⏱ Opóźnienie | akcja | pauza przed kontynuacją grafu - liczba + jednostka (`s`/`m`/`g` = sekundy/minuty/godziny, np. `30s`, `5m`, `2g`; brak litery = sekundy) |
| 🔔 Powiadomienie | akcja | poziom (info/ostrzeżenie/krytyczne) i treść (`{value}`/`{key}` podstawiane z wiadomości) |
| 📤 MQTT out | akcja | publikuje na temat MQTT (treść puste = wartość z wyzwalacza) |
| 🌐 HTTP | akcja | wywołanie dowolnego URL-a (GET/POST/PUT/PATCH/DELETE) |
| 📅 Harmonogram | rozgałęzienie | okno czasowe (`start`/`end`, w tym `sunset`/`sunrise+-N` jak w harmonogramie reguły ruchu - wymaga ustawienia współrzędnych w zakładce 🎬 Automatyzacje -> 🌍 Lokalizacja, inaczej okno z takim punktem odniesienia nie zadziała) - jedno wyjście "w oknie", poza oknem wiadomość jest wygaszana |
| 📈 Eskalacja | rozgałęzienie | próg (liczba naruszeń) i okno czasowe (sekundy) - dwa wyjścia: "normalnie" (poniżej progu) / "eskalacja" (próg przekroczony, licznik się zeruje) |
| 🛑 Zakończ | terminalny | brak konfiguracji i brak wyjścia - jawnie kończy przetwarzanie danej gałęzi grafu (funkcjonalnie równoważne pozostawieniu wyjścia niepodłączonego, ale czytelniejsze na canvasie niż "urwany" przewód) |

Węzeł **Trigger** z wyzwalaczem "Konkretna wartość" ma pole "Wartość
wyzwalająca" wybierane z listy zamiast wolnego tekstu - dla źródła Tuya
(stan urządzenia) lista to `włączone`/`wyłączone`/`niedostępne`/`poza siecią`
(dokładnie te wartości, jakie faktycznie publikuje
`RulesEngine._apply_tuya_device_status`);
dla HomeWhiz, po wybraniu urządzenia źródłowego, edytor pobiera na żywo z
chmury HomeWhiz listę WSZYSTKICH możliwych stanów tego konkretnego modelu
(ten sam endpoint i mechanizm co w źródle reguły ruchu, patrz wyżej
"Wejście reguły ruchu: Satel, albo stan urządzenia Tuya/HomeWhiz") -
zamiast wpisywać nazwę stanu (np. `finished`) na pamięć. Gdyby pobranie
listy się nie udało, pole spada z powrotem na wolny tekst.

**Zapis Flow pilnuje, żeby "Konkretna wartość" miała wybraną wartość.**
Trigger źródła Tuya/HomeWhiz z wyzwalaczem "Konkretna wartość" bez
wypełnionego pola "Wartość wyzwalająca" jest odrzucany przy zapisie
(`dashboard/setup.py: _validate_flow_node`) - bez tego walidator przepuszczał
taki trigger po cichu, a on nigdy się nie odpalał (pusty string nigdy nie
pasuje do rzeczywistej wartości urządzenia) - typowy efekt: przełączenie
źródła z Satela na Tuya/HomeWhiz i zapomnienie o rozwijanej liście wartości.
Jeśli zależy Ci na KAŻDEJ zmianie stanu (a nie jednej konkretnej wartości),
ustaw wyzwalacz na "Każda zmiana" - wtedy pole wartości w ogóle nie jest
wymagane.

Węzeł **Urządzenie** z systemem "Satel (wirtualne wejście)" wywołuje
DOKŁADNIE ten sam kod co akcja `virtual_input` reguły ruchu
(`RulesEngine._set_target_state` obsługuje `target_system:
satel_virtual_input` tak samo jak `satel_output`/Tuya) - wybiera się z
listy nazwanych wejść (zakładka 🧩 Wtyczki -> Satel), bez osobnego typu
węzła. Jasność % nie ma tu zastosowania (znika z formularza, tak jak dla
wyjścia Satela).

**Wartość "Zmiana stanu" (toggle)** odwraca AKTUALNY stan celu zamiast
wymuszać konkretny - dla Tuya i wyjścia Satela czyta na żywo bieżący stan
i wysyła przeciwny. **WAŻNE dla "Satel (wirtualne wejście)" w trybie
`http`** (`satel.virtual_inputs.mode: http`, wejścia IP ETHM-1 Plus):
protokół HTTP zna TYLKO wyzwolenie (impuls naruszenia) wejścia - nie ma
odpowiednika "wyłącz" na poziomie protokołu. Dlatego w tym trybie:
"Włącz" i "Zmiana stanu" wysyłają dokładnie ten sam impuls (to jedyna
dostępna akcja), a **"Wyłącz" jest bezpiecznym no-opem** (nic nie
wysyła, tylko loguje info). Wcześniej "Wyłącz" błędnie wysyłało TEN SAM
impuls co "Włącz", co przy typowym flow włącz->opóźnienie->wyłącz
(albo imporcie reguły "włącz na czas") powodowało samopodtrzymujące się,
powtarzające się przełączanie ("flapowanie") oświetlenia - naprawione.
W trybie `library` (wirtualne wejście zmapowane na prawdziwe wyjście)
"Wyłącz"/"Włącz"/"Zmiana stanu" działają jak zwykłe wyjście Satela -
bez tego ograniczenia.

**Ponowne wyzwolenie i ręczna zmiana a opóźnienie.** Węzeł „Kończący” (Stop) kończy
tylko bieżącą gałąź bieżącego przebiegu - nie anuluje innych przebiegów, które wciąż
czekają na opóźnieniu. Dlatego:

- **Ponowne wyzwolenie** (przełącznik „Ponowne wyzwolenie” w edytorze flow, pole `retrigger`):
  domyślnie `restart` - kolejne wyzwolenie tego samego wejścia unieważnia trwające opóźnienia
  poprzednich przebiegów, więc odliczanie (np. 3 minuty) liczy się od nowa i jest tylko jedno
  wyłączenie. `parallel` - przebiegi działają niezależnie (jak dawniej).
- **Ręczna zmiana urządzenia** (z przełącznika/aplikacji, wykryta z odpytywania Tuya, tylko
  przejścia włączone/wyłączone, nie liczą się odpowiedzi w ciągu 10 s od komendy bridge'a):
  anuluje trwające opóźnienia flow, które to urządzenie sterują, oraz oczekujące wyłączenie
  reguł ruchu/scen „włącz na czas”. Jeśli trigger flow to „urządzenie włączone”, ręczne włączenie
  uruchamia go od nowa (czyli pełne odliczanie od początku); reguła ruchu z czasem po ręcznym
  włączeniu nie wyłączy światła, dopóki czujka nie uruchomi jej ponownie.
- Każda komenda bridge'a (włącz/wyłącz/przełącz) dla urządzenia także zastępuje oczekujące
  wyłączenie „na czas”, a nowe „włącz na czas” restartuje poprzednie.
- Anulowane opóźnienie zapisuje zdarzenie `flow` z `cancelled: true` w Historii zdarzeń.
- **To dotyczy każdego rodzaju akcji, nie tylko oświetlenia.** Restart przy ponownym wyzwoleniu
  działa na węźle „Opóźnienie” niezależnie od tego, co jest za nim (Tuya, wyjście/wirtualne wejście
  Satela, scena, powiadomienie, MQTT, HTTP). Ręczna zmiana anuluje oczekujące akcje także dla celów
  Satela (wyjście zmienione z klawiatury/innej automatyzacji spoza bridge'a; echo własnej komendy
  przez 10 s jest ignorowane), a **sceny** z akcją „Opóźnienie” restartują się przy ponownym
  uruchomieniu i są anulowane, gdy ręcznie zmieniono urządzenie/wyjście, którym sterują. Reguły
  ruchu „na czas” dla wyjść Satela mają to samo co Tuya (restart, anulowanie przy ręcznej zmianie i
  przy jawnej komendzie dla tego samego wyjścia). Nie dotyczy to akcji, które nie mają „urządzenia”
  do ręcznej zmiany (powiadomienia, MQTT, HTTP) - tam działa tylko restart przy ponownym wyzwoleniu.

Każdy flow musi mieć co najmniej jeden węzeł wejściowy (Trigger albo
MQTT in) - bez tego graf nigdy się nie uruchomi, co jest sprawdzane przy
zapisie.

### Rysowanie połączeń

Żeby połączyć dwa węzły: kliknij kropkę wyjścia (prawa krawędź) węzła
źródłowego, potem kropkę wejścia (lewa krawędź) węzła docelowego -
przewód narysuje się jako krzywa SVG. Drugie kliknięcie tej samej pary
kropek usuwa połączenie. Węzeł Warunek ma dwie kropki wyjścia (spełniony
/ inaczej), więc z niego wychodzą dwie osobne gałęzie grafu. Węzły
przeciąga się metodą przeciągnij-i-upuść po canvasie.

**Usuwanie samego połączenia** (bez kasowania żadnego z węzłów) jest
możliwe na trzy sposoby: kliknij bezpośrednio na przewód na canvasie
(pod kursorem podświetla się na czerwono, pod spodem widocznej 2px linii
jest niewidoczna szersza ścieżka - łatwiej trafić kliknięciem), drugie
kliknięcie tej samej pary kropek wyjście/wejście, albo przycisk ✕ przy
liście "Połączenia wyjścia..." w panelu bocznym wybranego węzła
źródłowego. Usunięcie samego połączenia (a nie całego węzła) pozwala
wstawić między dwa już połączone węzły kolejny węzeł, bez przebudowy
reszty grafu.

### Wykonanie: message passing, fire-and-forget

Silnik (`bridge/flow_engine.py`, `FlowEngine`) działa dokładnie jak
Node-RED: wiadomość (`{payload, key, source}`) propaguje się węzeł-po-
węźle wzdłuż `wires`, każdy krok uruchamia się jako osobne zadanie
asynchroniczne (nie czeka na poprzednie węzły w tej samej gałęzi), z
limitem głębokości 50 kroków, żeby pętla w grafie nie zawiesiła bridge'a.

### Zapis i test

"💾 Zapisz wszystkie flows" zapisuje WSZYSTKIE flow z listy na raz do
dokumentu `automations` (klucz `flows`) - bridge sam przeładowuje
konfigurację w ciągu 1-2s, bez restartu procesu. Przycisk "▶ Testuj"
przy danym flow zleca jego ręczne uruchomienie (od wszystkich węzłów
wejściowych na raz) przez tę samą kolejkę poleceń SQLite, której używają
inne przyciski "uruchom teraz" w panelu (bridge i panel działają jako
osobne procesy).

### Harmonogram i eskalacja - odpowiedniki mechanizmów reguł ruchu

Węzły **📅 Harmonogram** i **📈 Eskalacja** to graf-owe odpowiedniki
"harmonogramu" (`time_window`) i "eskalacji" (`escalation`) reguł ruchu
(patrz sekcje wyżej) - ten sam kod obliczający okno czasowe
(`bridge/scheduling.py: is_within_window`, w tym `sunset`/`sunrise`
z lokalizacji ustawionej w sekcji "🌍 Lokalizacja" tej strony) i tę samą
logikę liczenia naruszeń w ruchomym oknie (`FlowEngine._escalation_history`,
per węzeł per flow - nie per reguła). Harmonogram to bramka jednowyjściowa
(przepuszcza dalej TYLKO w oknie, poza nim wiadomość znika bez propagacji
dalej) - żeby "poza oknem" też coś zrobić, dołącz drugą gałąź od tego
samego triggera. Eskalacja ma dwa wyjścia jak węzeł Warunek - "normalnie"
dla każdego wywołania poniżej progu, "eskalacja" (i reset licznika)
dokładnie w momencie przekroczenia progu w oknie.

### Warunek stanu - porównanie DOWOLNEGO statusu, nie payloadu wiadomości

Zwykły węzeł **Warunek** porównuje payload WIADOMOŚCI (wartość, która akurat
płynie przez graf). Węzeł **🔍 Warunek stanu** to inny mechanizm - dokładny
odpowiednik warunku `state` reguły ruchu (patrz sekcja "Dodatkowy warunek
reguły" wyżej): porównuje klucz statusu z `bridge/history_store.py:
HistoryStore.get_status_value` (ten sam klucz co kolumna "key" pod
`/api/status`, np. `satel_input:3`, `automation:<nazwa>`) NIEZALEŻNIE od
tego, co akurat niesie wiadomość w grafie. Pole statusu wybiera się z listy
(to, co panel akurat odczytał), a pole wartości jest zależną listą wyboru
(`naruszone`/`OK`, `włączone`/`wyłączone`...) dokładnie jak w edytorze
warunków reguł ruchu - ten sam zestaw opcji (`STATE_VALUE_OPTIONS`)
skopiowany do `flows.html`. **Operator** to nie tylko "równa się"/"różna
od" - dla urządzeń zwracających wartości liczbowe (temperatura, wilgotność,
CO2, moc...) dostępne są też **większe/większe-równe/mniejsze/
mniejsze-równe** (`gt`/`gte`/`lt`/`lte`), np. "temperatura zewnętrzna
poniżej 5°C" -> zablokuj podlewanie. Dla statusów bez skończonego zbioru
wartości pole wartości jest zwykłym polem tekstowym (wpisuje się liczbę).

### Warunek złożony - zagnieżdżone AND/OR/NOT (kilka poziomów naraz)

Węzeł **🔍 Warunek stanu** wyraża tylko JEDNO porównanie - żeby złożyć kilka
takich węzłów w jeden warunek "A i (B lub C)", trzeba by je łańcuchowo
łączyć po kolei (co daje tylko AND, bez OR/NOT i bez grupowania). Węzeł
**🧩 Warunek złożony** (`condition_group`) rozwiązuje to jednym węzłem:
dokładnie ten sam kształt drzewa i ten sam silnik ewaluacji
(`bridge/conditions.py: evaluate_condition`), co "Dodatkowy warunek reguły"
opisany wyżej - liście `state` (jak Warunek stanu, z tym samym dwustopniowym
wyborem System -> Status -> Wartość) i `time_window` (jak Harmonogram),
złożone dowolnie głęboko przez `and`/`or`/`not`. Przykład z opisu wyżej
("światło w garażu włączone I (drzwi zamknięte I brama zamknięta)" ->
zgaś światło) to jeden węzeł Warunek złożony z gałęzią AND zawierającą stan
światła i zagnieżdżoną grupę AND dla drzwi+bramy, zamiast trzech osobnych
węzłów Warunek stanu. Dwa wyjścia jak Warunek/Warunek stanu: "spełniony"/
"inaczej". Edytor w panelu (`/flows`) ma ten sam graficzny konstruktor grup
AND/OR/NOT co "Dodatkowy warunek reguły" na `/automations` (dodawanie/
usuwanie liści i podgrup, wybór statusu z listy) - żeby edycja jednego
skomplikowanego warunku nie gubiła zaznaczenia przy każdej zmianie, zmiany
w drzewie aktualizują tylko podgląd węzła na canvasie, bez przerysowania
całego panelu bocznego.

**Warunek złożony może też być wejściem grafu (trigerem), nie tylko
rozgałęzieniem w środku.** Jeśli zostawisz jego port wejścia (lewa
krawędź) niepodłączony do niczego, FlowEngine sam go odpytuje przy
każdej zmianie stanu (dokładnie te same zdarzenia, co Trigger/Warunek
stanu) i odpala flow wyjściem "spełniony" w momencie, gdy cały złożony
warunek przechodzi z niespełnionego na spełniony - **na zboczu, nie
ponownie przy każdym zdarzeniu, dopóki warunek trwa** (tak samo jak
Trigger z wyzwalaczem innym niż "Każda zmiana"). Dzięki temu warunek
typu "A i (B lub C)" da się złożyć jako sam trigger, bez osobnego węzła
Trigger przed nim - przydatne, gdy żadne pojedyncze zdarzenie źródłowe
nie pasuje jeden-do-jednego (np. "gdy garaż jest zamknięty ORAZ ruch w
ogrodzie", gdzie żadne z tych dwóch osobno nie powinno odpalać flow).
Jeśli natomiast podłączysz coś do jego wejścia (np. Trigger), węzeł
wraca do roli zwykłej bramki warunkowej w środku grafu - żadna
"podwójna" logika się nie uruchamia, bo FlowEngine odpytuje samodzielnie
WYŁĄCZNIE węzły bez podłączonego wejścia. Przycisk **"▶ Testuj"** w
edytorze też to uwzględnia - dla niepodłączonego Warunku złożonego
pokazuje PRAWDZIWY, bieżący wynik ewaluacji (spełniony/inaczej), a nie
sztucznie wymuszone "spełniony".

### Prognoza pogody i blokowanie podlewania (np. deszcz)

Sekcja **"🌍 Lokalizacja"** na stronie `/automations` (ta sama, co dla
wschodu/zachodu słońca w Harmonogramie) uruchamia też - po ustawieniu
szerokości/długości geograficznej - cykliczne pobieranie prognozy opadów
z [Open-Meteo](https://open-meteo.com) (darmowe API, bez klucza,
`bridge/weather_client.py: fetch_forecast`). Prognoza (raz na ok. 3 godziny)
publikowana jest jako statusy widoczne na panelu głównym i do użycia w
Warunku stanu / Warunku złożonym, kategoria "Pogoda":

- `weather:precipitation_probability_percent` - prawdopodobieństwo opadów
  dzisiaj (%)
- `weather:precipitation_sum_mm` - suma opadów przewidywana na dziś (mm)

Obie wartości są liczbowe - użyj nowych operatorów większe/mniejsze
(patrz "Dodatkowy warunek reguły" wyżej), np. warunek `state`
`weather:precipitation_probability_percent gte 60` w Warunku stanu (Flow)
albo Warunku złożonym. **Lokalizacja musi być ustawiona PRZED startem
procesu bridge'a** - pętla prognozy startuje raz w `RulesEngine.start()`,
podobnie jak inne pętle odpytywania w tym projekcie (ustawienie lokalizacji
po raz pierwszy w już działającym procesie wymaga jego restartu, żeby
zaczęła działać).

**Blokowanie podlewania** (albo dowolna inna akcja specyficzna dla
konkretnego modelu urządzenia, której nie ma jako gotowej opcji w edytorze)
łączy się z tym przez nowy węzeł Flow **🔧 Ustaw pole Tuya** (`tuya_dp`) -
generyczny odpowiednik przycisku w apce Tuya: ustawia DOWOLNE pole (DP)
wskazanego urządzenia po kodzie, niezależnie od tego, czy jest to zwykły
przełącznik czy nie. Np. sterowniki nawadniania mają zwykle funkcję "rain
delay" (w polskiej apce Tuya: **"Opóźnienie ręczne"**, kod DP zwykle
`manual_delay` - liczba dni, o którą przesuwa się kolejne zaplanowane
podlewanie): flow **Harmonogram (rano) -> Warunek stanu
(`weather:precipitation_probability_percent gte 60`) -> Ustaw pole Tuya
(urządzenie: sterownik nawadniania, pole: "Opóźnienie ręczne", wartość: 1)**
odkłada podlewanie o dzień, gdy prognoza zapowiada deszcz. Kod pola wybiera
się z listy odkrytej przez **"🔍 Pobierz opisy pól"** na stronie Tuya
- bez tego (albo dla urządzeń Cloud bez zapisanego opisu) trzeba wpisać kod
ręcznie (widoczny w apce producenta albo w dokumentacji API Tuya dla danej
kategorii urządzenia). Wartość wpisywana jako tekst jest automatycznie
konwertowana na `bool`/`int`/`float`, jeśli się da (np. `"1"` -> `1`,
`"true"` -> `True`), w przeciwnym razie wysyłana jako string - działa
zarówno dla urządzeń lokalnych (Tuya LAN), jak i Tuya Cloud.

### Import z reguł ruchu i eksport do reguł ruchu (zaznaczone, oba kierunki)

Przycisk **"⬇ Importuj z reguł ruchu"** (`POST /api/flows/import-from-
motion-rules` -> `dashboard/setup.py: motion_rule_to_flow`) konwertuje
KAŻDĄ regułę z `reguły_ruchu` (albo tylko ZAZNACZONE reguły - endpoint
przyjmuje opcjonalne `rule_indices`, panel `/automations` ma do tego
checkbox "do eksportu" przy każdej karcie reguły i przycisk "➡ Eksportuj
zaznaczone do Flow") na osobny flow i dokleja je do listy
**NIEZAPISANEJ** (dopiero "💾 Zapisz wszystkie flows" utrwala je) - myślą
przewodnią jest przegląd przed zapisem, nie ślepa jednorazowa migracja.
Obsługiwane: pojedyncze źródło (Satel/Tuya/HomeWhiz), pojedyncze
urządzenie docelowe (w tym ściemniacz i wirtualne wejście Satela), scena,
tryb "do ustania naruszenia" (tworzy DWA triggery - violated->on i
restored->off), `action: turn_off`, `time_window` (-> węzeł Harmonogram),
`escalation` (-> węzeł Eskalacja z gałęzią do sceny eskalowanej). Reguła
"włącz na czas" (`duration_seconds` ustawione, bez `action: turn_off` i
bez trybu "do ustania naruszenia") importuje się jako **włącz -> opóźnienie
(`duration_seconds`) -> wyłącz** - dokładnie odwzorowując, co faktycznie
robi `RulesEngine._run_on_for_duration` w regułach ruchu. Bez tego
zaimportowany flow zostawiałby urządzenie włączone na zawsze.
NIEOBSŁUGIWANE (Flow jeszcze tego nie ma): wiele źródeł/akcji
(`sources`/`actions`) - takie reguły są w całości POMIJANE z ostrzeżeniem
zamiast tworzyć okrojony/mylący flow. Dodatkowy warunek (`condition`) i
wyzwalanie łańcuchowe (`then_trigger_rule`) NIE są przenoszone (konwerter
nie tworzy jeszcze węzła Warunek stanu automatycznie z `condition`), ale
reguła i tak się konwertuje - z ostrzeżeniem, że trzeba je dodać ręcznie.
Wszystkie ostrzeżenia trafiają razem do komunikatu w panelu po imporcie.

Po kliknięciu **"💾 Zapisz wszystkie flows"** (gdy w kolejce są flows
pochodzące z importu) panel automatycznie woła `POST /api/flows/mark-
motion-rules-imported`, który w oryginalnych `reguły_ruchu` ustawia
`enabled: false` oraz `imported_to_flows: true`. Na stronie
`/automations` taka reguła robi się szara (jak każda wyłączona) i dostaje
odznakę **"ZAIMPORTOWANO DO FLOWS"** przy nazwie - żeby było jasno widać,
że logika działa już w Flow, a nie w starym silniku reguł ruchu. Reguła
oznaczona jako zaimportowana jest pomijana przy kolejnych kliknięciach
"Importuj z reguł ruchu" (żeby nie tworzyć duplikatów flow) - z
ostrzeżeniem "już zaimportowano wcześniej do Flow". Admin może ją ręcznie
z powrotem włączyć na `/automations` (checkbox "Włączona") - odznaka
zostaje jako informacja o pochodzeniu, ale nie blokuje ponownego użycia.

**Kierunek odwrotny** - przycisk **"➡ Eksportuj zaznaczone do
Automatyzacje"** na `/flows` (checkbox przy nazwie każdego flow na liście,
`POST /api/automations/export-flows-to-motion-rules` ->
`dashboard/setup.py: flow_to_motion_rule`) konwertuje ZAZNACZONE, JUŻ
ZAPISANE flow z powrotem na reguły ruchu i ląduje na `/automations` jako
karty **NIEZAPISANE** (tak samo trzeba je przejrzeć i kliknąć "Zapisz
automatyzacje"). To konwerter zachowawczy - rozpoznaje TYLKO liniowe grafy
w kształcie, jaki sam tworzy `motion_rule_to_flow`: jeden węzeł Trigger (bez
MQTT in, bez wyzwalacza "każda zmiana"), opcjonalnie Harmonogram, opcjonalnie
Eskalacja (z gałęzią "eskalacja" prowadzącą do dokładnie jednej Sceny),
opcjonalnie JEDEN węzeł Warunek stanu albo Warunek złożony (mapowany 1:1 na
`condition` reguły, w tym cały zagnieżdżony drzewo AND/OR/NOT), a na końcu
Scena ALBO Urządzenie - opcjonalnie Urządzenie(włącz) -> Opóźnienie ->
Urządzenie(wyłącz, TO SAMO urządzenie) jako odpowiednik `duration_seconds`.
**NIEOBSŁUGIWANE** (flow jest w całości pomijane z konkretnym ostrzeżeniem
zamiast tworzyć okrojoną/mylącą regułę): rozgałęzienia (kilka połączeń z
jednego wyjścia węzła), węzły MQTT/HTTP/Powiadomienie, zwykły węzeł Warunek
(porównanie payloadu - w odróżnieniu od Warunku stanu), akcja "Zmiana
stanu" (toggle), Urządzenie(włącz) bez Opóźnienia+Urządzenie(wyłącz) po
nim, więcej niż jeden węzeł Trigger/Harmonogram/Eskalacja/warunku. Oba
przyciski eksportu (do Flow i do Automatyzacji) używają tego samego
mechanizmu "NIEZAPISANE, przejrzyj przed zapisem" - `sessionStorage` z
danymi z odpowiedzi API, odczytywany raz po przeładowaniu docelowej strony -
żadna z operacji nie zapisuje niczego bez jawnego kliknięcia przycisku
"Zapisz" na stronie docelowej.

### Historia zdarzeń dla Flow

Odpalenie i wykonanie akcji przez Flow trafia teraz do tej samej **Historii
zdarzeń** na stronie głównej, co reguły ruchu i sceny (filtr "Typ zdarzeń"
-> **flow**) - wcześniej `FlowEngine` nie zapisywał NIC do historii (w
odróżnieniu od reguł ruchu/scen, które od zawsze to robiły), więc nie dało
się w panelu sprawdzić, czy i kiedy dany flow się w ogóle uruchomił. Logowane
jest osobno: odpalenie węzła wejściowego (Trigger/MQTT in/Warunek złożony
jako trigger, w tym ręczne "Testuj"), każda wykonana akcja (Urządzenie,
Scena, Ustaw pole Tuya, MQTT out, HTTP, Powiadomienie) - z jej parametrami
w kolumnie ze szczegółami - oraz błąd węzła (to samo zdarzenie, które
wcześniej trafiało WYŁĄCZNIE do logu Pythona/powiadomienia push, teraz
widoczne też w Historii zdarzeń). Źródło zdarzenia to zawsze `flow:<nazwa
flow>`, więc łatwo przefiltrować historię jednego konkretnego flow.

## Mapa domu (beta) - interaktywny plan pomieszczeń

Zakładka **🏠 Mapa** (`/map`) to wizualny plan domu: rysuje się na nim
pomieszczenia (prostokąty i dowolne wieloboki), rozmieszcza na nich
**dedykowane ikony SVG** urządzeń/czujek (ZAMKNIĘTA lista 18 ręcznie
zrobionych ikon liniowych - nie dowolne emoji jak wcześniej), mapując
każdą na istniejący status widoczny na panelu głównym (`/api/status`) -
dokładnie te same wpisy, z których korzystają "Warunek stanu" we Flow i
reguły ruchu - oraz **meble/elementy architektoniczne** (drzwi, okno,
stół, szafa, biurko - czysto dekoracyjne symbole planu, bez statusu).
Ikona aktywnego urządzenia (włączone/naruszone/otwarte/uzbrojona) jest
**zielona**, nieaktywnego (w tym "niedostępne"/"poza siecią") -
wyszarzona (kolor `--muted`, nie tylko odbarwienie filtrem jak wcześniej -
zmiana koloru jest teraz wyraźniejsza) - stan odświeża się co 2s, bez
przeładowania strony. Stare zapisane mapy z emoji nadal działają
(`icon.emoji` tłumaczone na najbliższy klucz SVG przy odczycie) - zapis
zawsze nadpisuje na nowe pole `icon.icon_key`.

**Status: beta**, jak Flow - to czysto wizualny stan panelu (zapisywany
jako osobny dokument `home_map` w bazie panelu, dokument
`rooms`+`icons`+`furniture` - to ostatnie pole jest opcjonalne, starsze
zapisane mapy bez niego nadal działają), niepowiązany z
`BridgeConfig`/silnikiem reguł - usunięcie/przebudowanie mapy nie wpływa
na żadną automatyzację.

### Trzy tryby pracy

- **👁 Podgląd** (domyślny) - klik w ikonę pokazuje w panelu bocznym jej
  aktualny stan (urządzenie, kategoria, wartość) - bez możliwości
  przypadkowego sterowania.
- **🎛 Sterowanie** - klik w ikonę zamapowaną na urządzenie Tuya OD RAZU
  je przełącza (włącz/wyłącz) - dokładnie tak samo, jak przycisk "⏻
  Włącz/Wyłącz" na panelu głównym (`/api/tuya/<nazwa>/on|off` +
  odpytywanie `/api/commands/<id>`). Inne kategorie (Satel, HomeWhiz, LG
  ThinQ, kocioł) na razie tylko pokazują stan w tym trybie - nie mają
  jeszcze odpowiednika generycznego przełącznika w panelu.
- **✏️ Edycja** - rysowanie pomieszczeń (▭ Prostokąt - dwa kliknięcia na
  przeciwległych rogach; ⬠ Wielobok - dowolna liczba kliknięć + "✓
  Zakończ", min. 3 punkty), dodawanie ikon urządzeń (📍) i mebli/elementów
  architektonicznych (🚪 Drzwi/🪟 Okno/🍽️ Stół/🗄️ Szafa/🖥️ Biurko - osobne
  przyciski w palecie), przeciąganie ich w nowe miejsce, oraz panel boczny
  do ustawienia ikony (grid 18 dedykowanych SVG do wyboru)/etykiety/
  mapowania na urządzenie (dla ikon), obrotu co 90° (dla mebli) i usuwania.
  Zaznaczone pomieszczenie pokazuje na płótnie białe uchwyty na każdym
  narożniku - przeciągnięcie dowolnego z nich zmienia kształt (dotyczy też
  prostokątów - przeciągnięcie rogu prostokąta po prostu zamienia go w
  dowolny czworokąt, bez utraty pozostałych narożników). Klik (BEZ
  przeciągnięcia) w istniejący uchwyt usuwa ten wierzchołek (nie schodzi
  poniżej trójkąta - 3 punkty), a klik na samej krawędzi między dwoma
  narożnikami dodaje tam nowy wierzchołek, dokładnie w klikniętym miejscu.

**Pamiętaj o przycisku "💾 Zapisz mapę"** - podobnie jak we Flow, zmiany
w edytorze nie zapisują się same (dopiero `POST /api/config/home_map`).

### Zmiana rozmiaru ikon i mebli

Zaznaczona ikona urządzenia albo mebel (w trybie ✏️ Edycja) pokazuje 8
uchwytów zmiany rozmiaru na krawędzi swojego pola (4 narożniki + 4 boki) -
dokładnie ten sam mechanizm dla obu typów obiektów:

- **Przeciągnięcie NAROŻNIKA** skaluje obiekt z **zachowaniem proporcji**
  (skala liczona ze stosunku nowej do starej długości przekątnej),
  zakotwiczone w PRZECIWLEGŁYM rogu (ten się nie rusza).
- **Przeciągnięcie BOKU** (lewy/prawy/góra/dół) zmienia **tylko jeden
  wymiar** (szerokość albo wysokość) - drugi wymiar i przeciwległa krawędź
  zostają bez zmian.

Rozmiar (pola `width`/`height`, opcjonalne - starsze zapisane ikony/meble
bez nich renderują się z takim samym domyślnym rozmiarem jak wcześniej)
dotyczy SAMEJ ikony/mebla, bez etykiety pod spodem - etykieta ma stały
rozmiar czcionki niezależnie od tego, jak bardzo powiększysz/zmniejszysz
sam symbol. Meble o niekwadratowym kształcie (np. "Okno" - domyślnie
szeroki, cienki pasek) można rozciągnąć bokiem, żeby dopasować je do
długości ściany - grafika SVG rozciąga się nierównomiernie razem z polem
(`preserveAspectRatio="none"`), zamiast się przycinać czy dodawać puste pasy.

### Przyciąganie krawędzi (snapping) - spójny plan mimo osobnego rysowania

To, że każde pomieszczenie rysuje się osobno, nie znaczy, że mają wyglądać
jak osobne wyspy - przy rysowaniu NOWEGO pomieszczenia (▭/⬠) oraz przy
przeciąganiu istniejącego narożnika (białe uchwyty, patrz wyżej) każdy
klikany/przeciągany punkt jest sprawdzany pod kątem bliskości (14px w
lokalnych współrzędnych płótna, niezależnie od poziomu powiększenia) do
wierzchołków ALBO krawędzi INNYCH już narysowanych pomieszczeń
(`snapPoint()` w `map.html` - rzut prostopadły na odcinek krawędzi, nie
tylko przyciąganie do samych rogów) - w promieniu trafienia punkt jest
"przyklejany" do dokładnie tej samej współrzędnej. Dzięki temu dwa osobno
narysowane pomieszczenia stykają się dokładnie tą samą ścianą zamiast
zostawiać szpary albo zachodzić na siebie z niedokładnego klikania.
Przeciąganie narożnika WYKLUCZA własne pomieszczenie (nie przyciąga do
swoich sąsiednich krawędzi we własnym kształcie) - przyciąga tylko do
INNYCH pomieszczeń.

### Powiększanie i przewijanie płótna

Płótno (1800x1100px) ma dokładnie ten sam mechanizm powiększania co
edytor Flow (patrz wyżej): pasek ➖/➕/procent/"Dopasuj widok"/"100%",
CSS `zoom` (nie `transform`) i szczypanie dwoma palcami na telefonie.
Sam kontener płótna (`.canvas-wrap`) ma wysokość liczoną z wysokości okna
(`calc(100vh - 300px)`, nie sztywną liczbę pikseli) i CSS `resize: vertical`
- można ręcznie przeciągnąć jego dolną krawędź, gdyby wyliczona wysokość
komuś nie pasowała.

### Powiązane reguły ruchu i flow

Klik w pomieszczenie (w KAŻDYM z trzech trybów, nie tylko w Edycji)
pokazuje w panelu bocznym listę urządzeń zamapowanych na ikony w tym
pomieszczeniu, a dla każdego z nich - nazwy reguł ruchu i flow, które go
używają (jako źródło ALBO cel akcji, w tym warunki zagnieżdżone w
"Warunek złożony"). Dodatkowo pod nazwą pomieszczenia na samym płótnie
od razu widać liczbę powiązań (np. "🎬2 · 🔀1"), bez klikania - dzięki
temu widać na pierwszy rzut oka, które pomieszczenia mają jakąś
automatyzację. Dopasowanie urządzenia do reguły/flow działa po nazwie
urządzenia (Tuya/HomeWhiz/LG ThinQ/iQua/SmartThings) albo numerze strefy (Satel) -
nie wymaga żadnej dodatkowej konfiguracji poza samym zamapowaniem ikony
na urządzenie w trybie Edycji.

## Zmywarki/AGD HomeWhiz (BEQ/Arcelik)

Bridge łączy się BEZPOŚREDNIO z chmurą HomeWhiz (Arcelik IoT/AWS) tymi
samymi danymi logowania, co aplikacja HomeWhiz na telefonie - nie ma tu
żadnego pośredniczącego lokalnego brokera (w odróżnieniu od eBUS). Kształt
API rozpoznany na podstawie integracji Home Assistant
([home-assistant-HomeWhiz/home-assistant-HomeWhiz](https://github.com/home-assistant-HomeWhiz/home-assistant-HomeWhiz),
licencja MIT) - to repo NIE jest zależnością tego projektu, tylko źródłem
wiedzy o kształcie żądań/odpowiedzi (`bridge/homewhiz_client.py`).

**Celowo bez `awsiotsdk`/`awscrt`** (skompilowana biblioteka C/Rust, której
używa integracja HA) - zamiast tego zwykłe `paho-mqtt` (transport
WebSocket) + `aiohttp`, już obecne w tym projekcie jako zależności innych
integracji. Podpisywanie żądań (AWS Signature Version 4, wymagane przez
chmurę Arcelik/AWS IoT Core) jest zweryfikowane względem
[oficjalnego zestawu testowego AWS](https://docs.aws.amazon.com/general/latest/gr/signature-v4-test-suite.html)
- patrz `tests/test_homewhiz_client.py`.

### Konfiguracja (zakładka 🧩 Wtyczki -> "🍽 Zmywarki/AGD HomeWhiz")

1. Wpisz login (e-mail) i hasło do konta HomeWhiz i zapisz.
2. Kliknij "🔍 Odkryj urządzenia" - bridge loguje się do chmury i pokazuje
   listę urządzeń przypisanych do konta (zmywarki oznaczone tagiem
   "zmywarka", ale lista pokazuje WSZYSTKIE typy AGD z konta - działa dla
   dowolnego z nich, nie tylko zmywarek). Urządzenia sparowane WYŁĄCZNIE
   przez Bluetooth (bez łączności WiFi) nie są tu widoczne - nie da się ich
   odpytać zdalnie z serwera działającego w Dockerze.
3. Kliknij "+ Dodaj" przy urządzeniu, nadaj mu nazwę (dowolną, unikalną) i
   zapisz listę monitorowanych urządzeń.
4. Włącz wtyczkę (przełącznik u góry strony) - wymaga pełnego restartu
   procesu bridge'a, tak jak inne integracje chmurowe (UniFi Protect, Tuya
   Cloud).

### Stan urządzenia jako warunek ALBO wejście automatyzacji

Zdekodowany stan (np. `running`/`finished`/`idle` - dokładne nazwy zależą
od modelu urządzenia, HomeWhiz sam je definiuje) trafia na stronę główną
jako zwykły status pod kluczem `homewhiz:<nazwa>` - DOKŁADNIE tak samo jak
stan kotła (kategoria `boiler`). Da się go użyć na dwa sposoby:

- **Jako dodatkowy warunek** innej reguły - warunek typu `state`, klucz
  `homewhiz:Zmywarka`, wartość `finished` (patrz "Dodatkowy warunek
  reguły" wyżej) - NIE wymaga żadnego nowego typu warunku, tylko
  istniejący mechanizm statusu.
- **Jako bezpośrednie wejście (wyzwalacz)** reguły ruchu - system
  "HomeWhiz (stan urządzenia AGD)" w sekcji "1. Wejście" edytora
  `/automations` (`source: homewhiz_state`, patrz "Wejście reguły ruchu"
  wyżej) - reguła wyzwala się DOKŁADNIE w momencie, gdy stan zmieni się na
  wybraną wartość, bez potrzeby osobnej reguły źródłowej do podpięcia
  warunku.

W obu przypadkach akcja (np. powiadomienie albo włączenie gniazdka)
uruchomi się dopiero, gdy zmywarka faktycznie skończy zmywanie.

## Pralki/AGD LG ThinQ

Bridge łączy się z **oficjalnym REST API LG ThinQ Connect**
(`api-<region>.lgthinq.com`) przez oficjalny pakiet PyPI `thinqconnect`
(`bridge/lg_thinq_client.py`) - autoryzacja tokenem PAT (Personal Access
Token) generowanym na
[LG ThinQ Developer Site](https://smartsolution.lgthinq.com) (sekcja
"Cloud Developer" -> dokumentacja ThinQ Connect -> zakładka PAT), NIE
loginem/hasłem do konta LG jak w starszych, nieoficjalnych integracjach
(`wideq` i pochodne). W odróżnieniu od HomeWhiz (push w czasie rzeczywistym
przez AWS IoT/MQTT), bridge **odpytuje** stan urządzeń okresowo
(`status_poll_interval_seconds`, domyślnie 60s, minimum 20s) - oficjalne
SDK udostępnia też kanał push przez AWS IoT, ale wymaga dodatkowo
wystawienia certyfikatu klienta (`async_post_client_certificate`) i
utrzymywania osobnego połączenia MQTT, czego ta wersja celowo nie
implementuje (prostsze, wystarczające do wyzwalania Flow/reguł ruchu przy
zmianie stanu).

**Kształt odpowiedzi zweryfikowany wprost w kodzie pakietu
`thinqconnect`** (nie zgadywany) - stan urządzenia to
`{"runState": {"currentState": "..."}}` (ta sama ścieżka co
`devices/washer.py`, `devices/dryer.py`, `devices/dish_washer.py` itd. w
tym pakiecie), a lista możliwych wartości dla KONKRETNEGO modelu to
`profile["property"]["runState"]["currentState"]["value"]["r"]` (deskryptor
profilu urządzenia, `ThinQApi.async_get_device_profile()`) - stąd lista
stanów w edytorze Flow/automatyzacji pobierana jest per urządzenie,
dokładnie jak dla HomeWhiz, zamiast być jednym uniwersalnym, zgadywanym
zestawem.

### Konfiguracja (zakładka 🧩 Wtyczki -> "🧺 Pralki/AGD LG ThinQ")

1. Wygeneruj token PAT na LG ThinQ Developer Site, wpisz go razem z kodem
   kraju (ISO, np. `PL`) i zapisz - Client ID generowany jest automatycznie
   (UUID4) i musi pozostać stały dla danego tokenu (zmiana tokenu PAT bez
   zmiany Client ID jest OK, ale zmiana samego Client ID każe LG traktować
   bridge jako inne urządzenie kliencie).
2. Kliknij "🔍 Odkryj urządzenia" - lista WSZYSTKICH urządzeń przypisanych
   do konta (27 wspieranych typów AGD wg dokumentacji `thinqconnect`, nie
   tylko pralki - działa dla każdego z nich, o ile ma zasób `runState`).
3. Kliknij "+ Dodaj" przy urządzeniu, nadaj mu nazwę (dowolną, unikalną) i
   zapisz listę monitorowanych urządzeń.
4. Włącz wtyczkę - wymaga pełnego restartu procesu bridge'a, tak jak inne
   integracje chmurowe (UniFi Protect, Tuya Cloud, HomeWhiz).

Stan trafia na stronę główną i jest dostępny jako warunek "stan" oraz jako
trigger Flow/reguł ruchu (`source: lg_thinq_state`) - DOKŁADNIE tym samym
mechanizmem co HomeWhiz (klucz statusu `lg_thinq:<nazwa>`, patrz sekcja
"Stan urządzenia jako warunek ALBO wejście automatyzacji" wyżej).

## Zmiękczacze wody iQua

Bridge łączy się z chmurą **Ecowater/Viessmann Aquahome** (aplikacja
mobilna "iQua", `https://apioem.ecowater.com`) przez pakiet PyPI
`iqua-softener` (`bridge/iqua_client.py`) - autoryzacja zwykłym
loginem/hasłem do konta iQua (jak w samej aplikacji), NIE tokenem PAT jak
LG ThinQ. Biblioteka jest **synchroniczna** (`requests`), więc każde
odpytanie wykonywane jest w osobnym wątku (`run_in_executor`), tak samo jak
lokalny/chmurowy klient Tuya (`tuya_local.py`/`tuya_cloud.py`) robi to dla
`tinytuya` - nie blokuje to event loopa bridge'a.

**Brak API do sterowania.** W odróżnieniu od Tuya/HomeWhiz/LG ThinQ ta
integracja jest **wyłącznie do odczytu** - zweryfikowane wprost w kodzie
pakietu `iqua-softener`: `IquaSoftener` udostępnia tylko `get_data()`, bez
żadnej metody zapisu (nie ma np. zdalnego zamykania zaworu wody). Dostępne
odczyty (`IquaSoftenerData`): stan połączenia (online/offline), poziom soli
(%), przewidywana liczba dni do wyczerpania soli, dzisiejsze zużycie wody i
inne - odpytywane rzadko (domyślnie co 15 min, `status_poll_interval_seconds`,
minimum 60s), bo poziom soli/zużycie wody zmieniają się w skali dni, nie
sekund.

**Brak listy urządzeń konta.** W odróżnieniu od LG ThinQ (przycisk "🔍
Odkryj urządzenia") to API nie udostępnia listy urządzeń przypisanych do
konta - numer seryjny (DSN#) trzeba przepisać ręcznie z etykiety na
urządzeniu albo z samej aplikacji iQua. Przycisk "🔌 Testuj" przy każdym
wierszu wykonuje realne pobranie danych, żeby zweryfikować poprawność
numeru seryjnego PRZED zapisaniem.

### Konfiguracja (zakładka 🧩 Wtyczki -> "💧 Zmiękczacze wody iQua")

1. Wpisz login (e-mail) i hasło do konta iQua i zapisz.
2. Dodaj urządzenie: nadaj mu nazwę (dowolną, unikalną) i numer seryjny
   (DSN#), opcjonalnie kliknij "🔌 Testuj" żeby sprawdzić poprawność przed
   zapisaniem listy urządzeń.
3. Włącz wtyczkę - wymaga pełnego restartu procesu bridge'a, tak jak inne
   integracje chmurowe (UniFi Protect, Tuya Cloud, HomeWhiz, LG ThinQ).

Stan trafia na stronę główną i jest dostępny jako warunek "stan" oraz jako
trigger Flow/reguł ruchu (`source: iqua_state`) - klucz statusu
`iqua:<nazwa>` dla stanu połączenia, plus dodatkowe klucze
`iqua:<nazwa>:salt_level_percent`, `iqua:<nazwa>:out_of_salt_estimated_days`
i `iqua:<nazwa>:today_use` (widoczne automatycznie w generycznym pikerze
"Warunek stanu", bez osobnego wyboru źródła) - patrz sekcja "Stan urządzenia
jako warunek ALBO wejście automatyzacji" wyżej. W odróżnieniu od
HomeWhiz/LG ThinQ lista wartości wyzwalających (`online`/`offline`) jest
stała dla wszystkich urządzeń (jedno uniwersalne pole połączenia), więc nie
jest pobierana dynamicznie per urządzenie.

## SmartThings

Bridge łączy się z oficjalnym **REST API SmartThings** (Samsung) przez
pakiet PyPI `pysmartthings` (`bridge/smartthings_client.py`) - autoryzacja
osobistym tokenem dostępu (Personal Access Token, generowanym na
[stronie tokenów SmartThings](https://account.smartthings.com/tokens)),
bez pełnego przepływu OAuth2/instalowanej SmartApp. W odróżnieniu od
WSZYSTKICH pozostałych integracji chmurowych w tym projekcie (Tuya, iQua -
`requests`, LG ThinQ - wymaga sesji `aiohttp` + client_id/country_code) ta
biblioteka jest **w pełni asynchroniczna** (aiohttp) - bez żadnego
`run_in_executor`, wystarczy sam token.

**Dowolna capability/attribute, nie tylko przełączniki.** SmartThings
obejmuje bardzo różne typy urządzeń (przełączniki, czujniki kontaktronowe,
ruchu, temperatury, itd.) - każde monitorowane urządzenie ma skonfigurowaną
parę capability/attribute do odczytu (domyślnie `switch`/`switch` -
gniazdka i przełączniki), pobieraną z surowej odpowiedzi
`GET /v1/devices/<id>/status` (kształt zweryfikowany wprost w kodzie
pakietu `pysmartthings`: `{"components": {"main": {"<capability>":
{"<attribute>": {"value": ...}}}}}`). Wartość `switch` jest tłumaczona na
polski (`on`/`off` -> `włączone`/`wyłączone`) - reszta capability
przechodzi jako zwykły tekst (ten sam kompromis co `friendly_run_state` dla
LG ThinQ).

**Brak sterowania.** Tak jak pozostałe integracje AGD/IoT w tym projekcie,
bridge tylko ODPYTUJE stan - wysyłanie komend do urządzeń SmartThings
(`execute_device_command` w bibliotece) nie jest wspierane w tej wersji.

### Konfiguracja (zakładka 🧩 Wtyczki -> "🔷 SmartThings")

1. Wygeneruj token dostępu na stronie tokenów SmartThings (zakres
   `r:devices:*` wystarczy do samego odczytu stanu) i zapisz go.
2. Kliknij "🔍 Odkryj urządzenia" - lista WSZYSTKICH urządzeń przypisanych
   do konta - albo dodaj urządzenie ręcznie (ID urządzenia z panelu
   SmartThings/aplikacji).
3. Nadaj urządzeniu nazwę (dowolną, unikalną) i opcjonalnie dostosuj
   capability/attribute (puste pola = domyślne `switch`/`switch`), zapisz
   listę monitorowanych urządzeń.
4. Włącz wtyczkę - wymaga pełnego restartu procesu bridge'a, tak jak inne
   integracje chmurowe (UniFi Protect, Tuya Cloud, HomeWhiz, LG ThinQ, iQua).

Stan trafia na stronę główną i jest dostępny jako warunek "stan" oraz jako
trigger Flow/reguł ruchu (`source: smartthings_state`) - klucz statusu
`smartthings:<nazwa>` - DOKŁADNIE tym samym mechanizmem co pozostałe
integracje AGD/IoT (patrz sekcja "Stan urządzenia jako warunek ALBO
wejście automatyzacji" wyżej). W odróżnieniu od nich pole wartości
wyzwalającej jest zwykłym tekstem (bez stałej ani pobieranej listy) - zbyt
wiele różnych capability, żeby sensownie zredukować je do jednej listy
wyboru.

## ESPHome

Natywne połączenie z urządzeniami [ESPHome](https://esphome.io/) (ESP32/ESP8266) przez biblioteką
`aioesphomeapi` (`bridge/esphome_client.py`) - binarny protokół API na porcie **6053**, BEZ
pośrednictwa MQTT czy Home Assistant. W odróżnieniu od pozostałych integracji AGD/IoT w tym
projekcie (cloud-polling: Tuya, iQua, HomeWhiz, LG ThinQ, SmartThings) to jest **lokalne,
push-based** połączenie: bridge łączy się bezpośrednio z urządzeniem w sieci lokalnej i dostaje
zmiany stanu natychmiast, z automatycznym ponawianiem połączenia (`aioesphomeapi.ReconnectLogic` -
narastające odstępy między próbami + nasłuch mDNS, żeby wykryć urządzenie, gdy znów jest w sieci).

**Dowolna encja, nie tylko czujniki.** Każde urządzenie ESPHome wystawia własny, dynamicznie
odkrywany zestaw encji (czujniki, czujniki binarne, przełączniki, światła, przyciski...) - bridge
odkrywa je automatycznie po połączeniu (`list_entities_services()`), bez żadnej konfiguracji
encji w panelu. Każda staje się osobnym statusem pod kluczem `esphome:<urządzenie>:<object_id>` i
osobnym wejściem automatyzacji (`source: esphome_state`, `source_device: <urządzenie>:<object_id>`)
- dokładnie tym samym mechanizmem co pozostałe integracje (patrz sekcja "Stan urządzenia jako
warunek ALBO wejście automatyzacji" wyżej). Wartości logiczne (przełączniki/czujniki binarne)
tłumaczone są na polski (`włączone`/`wyłączone`), liczbowe (czujniki) trafiają też do historii
narastających odczytów (`esphome_<urządzenie>_<object_id>`) - przydatne np. dla wtyczki 💰 Koszty
energii, jeśli urządzenie ESPHome ma własny licznik energii.

**Sterowanie z panelu.** W odróżnieniu od HomeWhiz/LG ThinQ/iQua/SmartThings (tylko odczyt), ESPHome
wspiera też WYSYŁANIE komend: przełączniki (wł/wył), światła (wł/wył/jasność) i przyciski
(naciśnięcie) - z zakładki wtyczki, w sekcji "Stan na żywo i sterowanie". Komendy, jak w całym
panelu, przechodzą przez kolejkę komend bazy danych (ten sam mechanizm co uzbrajanie Satela czy
włączanie gniazdek Tuya) - panel i proces bridge'a to dwa niezależne procesy, które NIE dzielą
pamięci, więc sterowanie nigdy nie jest bezpośrednim wywołaniem w procesie panelu.

### Konfiguracja (zakładka 🧩 Wtyczki -> "🔌 ESPHome")

1. W urządzeniu ESPHome musi być włączony komponent `api:` (domyślny w każdym nowym projekcie
   ESPHome). Jeśli używasz `encryption:`/`api.encryption.key` (zalecane - szyfrowanie Noise), skopiuj
   tę wartość do pola "Klucz Noise" w panelu; bez szyfrowania zostaw pole puste.
2. Na `/plugins/esphome` dodaj urządzenie: nazwa (dowolna, unikalna - to ona trafia do klucza
   statusu), host/IP, port (domyślnie **6053**), opcjonalnie etykieta.
3. Kliknij "🔍 Testuj połączenie", żeby zweryfikować dane PRZED zapisem (pokazuje nazwę, model,
   wersję ESPHome i liczbę encji urządzenia) - ten test łączy się z urządzeniem z procesu panelu,
   niezależnie od procesu bridge'a.
4. Zapisz urządzenia, włącz wtyczkę w 🧩 Wtyczki i **zrestartuj proces bridge'a w całości** -
   połączenia ESPHome (tak jak UniFi Protect) są nawiązywane tylko przy starcie procesu, nie
   przeładowują się samym "Zapisz" jak większość ustawień.

Puste pole "Klucz Noise"/"Hasło" przy zapisie = zostaw bez zmian (ten sam wzorzec co klucze AES
liczników wM-Bus) - hasło/klucz nigdy nie wracają do przeglądarki po zapisie.

### Przykład: ESP32-S3 + CC1101 jako odbiornik wM-Bus

ESPHome z komponentem [`esphome-components`](https://github.com/SzczepanLeon/esphome-components)
(`wmbus_radio`/`wmbus_meter`) może pełnić funkcję odbiornika wM-Bus dla liczników wody/ciepła/prądu
(np. Apator/ELGAMA Gama 350, sterownik `amiplus` w `wmbusmeters`) na module CC1101 podłączonym do
ESP32 - bez osobnego dongla USB i `wmbusmeters` na odrębnej maszynie. Dwie drogi integracji z tym
projektem:
- **Pełne wsparcie ESPHome (ta sekcja)** - akcja `wmbus_meter.send_telegram_with_mqtt` w YAML
  urządzenia publikuje zdekodowany telegram na MQTT w formacie zgodnym z `wmbusmeters`, ALBO -
  prościej - same odczyty (moc, energia, napięcie na fazę...) trafiają jako zwykłe encje `sensor:`
  ESPHome, odkrywane i odczytywane tak jak każde inne urządzenie opisane wyżej, bez żadnej
  dodatkowej konfiguracji MQTT.
- **Wtyczka ⚡ Liczniki wM-Bus** - jeśli wolisz trzymać się formatu `wmbusmeters` (np. masz już inne
  liczniki na prawdziwym `wmbusmeters`), skonfiguruj `wmbus_meter.send_telegram_with_mqtt` na temat
  `wmbusmeters/<nazwa>` i dodaj licznik na `/plugins/wmbus` jak każdy inny - bridge nie rozróżnia,
  skąd pochodzi telegram.

## Odbiornik SIA DC-09 (SIA Alarm Systems)

Wtyczka **📡 SIA Alarm Systems** (`/plugins/sia`, kod: `bridge/sia_receiver.py`)
zamienia bridge w stację monitorującą protokołu **ANSI/SIA DC-09** ("SIA-IP"):
centrala (np. Satel Integra z ETHM-1 Plus - monitorowanie w formacie SIA)
wysyła zdarzenia po TCP i/lub UDP, a odbiornik odpowiada `ACK` (przyjęte),
`NAK` (odrzucone) albo `DUH` (ramka poprawna, treść niezrozumiała).

Konfiguracja w panelu (sekcja `sia` w bazie):

| Pole | Opis |
|---|---|
| `port` | port nasłuchu, domyślnie **3910** |
| `protocol` | `both` (TCP+UDP, domyślnie), `tcp` albo `udp` |
| `account` | numer konta (identyfikator obiektu), 3-16 znaków HEX, np. `1234` |
| `key` | klucz AES: format `hex` - 32/48/64 znaki (16/24/32 bajty, AES-128/192/256); format `ascii` - 16/24/32 znaki brane dosłownie (konwencja Home Assistant) |
| `timestamp_mode` / `max_time_drift_seconds` | sprawdzanie znacznika czasu ramki (`utc` wg normy, `local`, `off`) i dopuszczalna różnica, domyślnie 60 s |
| `allowed_hosts` | opcjonalna lista adresów/sieci, z których przyjmowane są połączenia |
| `notify_alarms` | powiadomienia o alarmach (BA, FA, PA, TA...) i ich końcu |

Bezpieczeństwo: wtyczka jest **domyślnie wyłączona** (otwiera port). Gdy konto
ma klucz, niezaszyfrowane ramki są odrzucane (`NAK`), a klucz nigdy nie trafia
do odpowiedzi ani do przeglądarki. Zrezygnowano z pakietu `pysiaalarm`, bo w
wersji 3.2.2 dokleja klucz konta do odpowiedzi przy ramkach z danymi
rozszerzonymi i przyjmuje jawne ramki dla konta z kluczem. Szyfrowanie
realizuje pakiet `cryptography`. Zmiany konfiguracji działają bez restartu
procesu (odbiornik przeładowuje się w 1-2 s). Kontener `bridge` działa w trybie
`network_mode: host`, więc port jest dostępny bez dodatkowego mapowania -
pamiętaj tylko o regule zapory.

Przyjęte zdarzenia trafiają do historii (typ zdarzenia `sia`), ostatnie
zdarzenie do statusu `sia:<konto>:last`, a stan odbiornika do
`health:sia` (widoczny w `/healthz`).

## Synchronizacja czasu

Trzy niezależne miejsca, gdzie "czas" ma znaczenie - żaden nie wymaga
osobnej konfiguracji w kodzie bridge'a, ale warto wiedzieć, gdzie czego
szukać, jeśli coś się "rozjeżdża":

**1. Zegar hosta/kontenera Docker.** Kontenery Dockera na Linuksie **NIE
mają własnego, oddzielonego zegara** - dzielą zegar jądra z hostem
(w odróżnieniu od maszyn wirtualnych), więc poprawny czas w bridge'u
(znaczniki czasu zdarzeń/statusów, harmonogramy, wykresy w panelu) to
wyłącznie kwestia poprawnego zegara **na samym hoście** (RPi/serwerze), nie
czegoś do ustawienia w `docker-compose.yml`. Sprawdź i w razie potrzeby
włącz synchronizację NTP na hoście:
```bash
timedatectl status                          # "System clock synchronized: yes"?
sudo timedatectl set-ntp true                # włącza systemd-timesyncd, jeśli wyłączone
```
Zmienna `TZ=Europe/Warsaw` w `docker-compose.yml` (oba kontenery) to coś
INNEGO - nie synchronizuje zegara, tylko mówi kontenerowi, jak
interpretować "czas lokalny" (harmonogramy `time_window` w automatyzacjach,
strefa czasowa do wyznaczania sunset/sunrise) - zmień ją, jeśli mieszkasz
w innej strefie czasowej.

**2. Zegar samej centrali Satel Integra (RTC).** Bridge **celowo NIE
ustawia** zegara centrali przez protokół integracji - biblioteka
`satel_integra` (i jej odpowiedniki w innych projektach, np. integracja
Home Assistant czy wtyczka openHAB) udostępniają go tylko do ODCZYTU, bez
weryfikowalnej, publicznie udokumentowanej komendy zapisu; wysyłanie
zgadywanych bajtów do żywej centrali alarmowej to zbyt duże ryzyko, żeby to
robić bez pewności. Jeśli zegar centrali się rozjeżdża, ustaw go
bezpośrednio z poziomu klawiatury centrali (menu serwisowe) albo programu
DLOADX/GUARDX - to jedyna sprawdzona droga.

**3. Spójność znaczników czasu MIĘDZY integracjami (Satel/Tuya/eBUS).** Już
teraz spójna - cały bridge to JEDEN proces Pythona, wszystkie zdarzenia i
statusy (baza SQLite, publikacja MQTT) zapisują znacznik czasu tym samym
mechanizmem (`time.time()`, uniksowy epoch w UTC), więc nie ma ryzyka, że
np. zdarzenie z Satela i odczyt z Tuyi w tej samej chwili dostaną różne
"widoki" na czas - różnią się dopiero na etapie WYŚWIETLANIA w przeglądarce
(`toLocaleString`, strefa czasowa/lokalizacja przeglądarki), co jest
zamierzone i normalne.

## Uruchomienie jako usługa systemd (PRZESTARZAŁE)

Dotyczy TYLKO przestarzałej instalacji **bez Dockera** (patrz "Instalacja
bezpośrednio na hoście (bez Dockera) - PRZESTARZAŁE" w sekcji "Instalacja"
wyżej) - przy Dockerze (jedynej oficjalnie wspieranej ścieżce) auto-restart
po awarii/restarcie hosta załatwia `restart: unless-stopped` w
`docker-compose.yml`, ten krok jest zbędny.

```ini
# /etc/systemd/system/satel-tuya-bridge.service
[Unit]
Description=Satel-Tuya-eBUS bridge
After=network-online.target

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/satel_tuya_bridge
ExecStart=/home/pi/satel_tuya_bridge/venv/bin/python main.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now satel-tuya-bridge
journalctl -u satel-tuya-bridge -f
```

Analogicznie dla panelu webowego (drugi plik `.service`, np.
`satel-tuya-dashboard.service`, `ExecStart=... python -m dashboard.app --config config.db --port 8090`).

## Uruchomienie w Dockerze

**To jest JEDYNY oficjalnie wspierany sposób uruchomienia** (patrz też
skrócony szybki start w sekcji "Instalacja" wyżej; instalacja bezpośrednio
na hoście istnieje wyłącznie jako przestarzała, nietestowana alternatywa -
patrz "Instalacja bezpośrednio na hoście (bez Dockera) - PRZESTARZAŁE") -
jeden obraz (`Dockerfile`),
budowany **w całości lokalnie** poleceniem `docker compose build`/`up
--build` z plików w tym repo (nic nie jest publikowane ani pobierane z
żadnego prywatnego rejestru - obraz bazowy `python:3.14-slim` pochodzi z
oficjalnego, publicznego Docker Hub, tak jak w praktycznie każdym
Dockerfile). Dwa kontenery z `docker-compose.yml` (bridge + panel
webowy), dzielące wspólny wolumen na dane (`config.db` - cała
konfiguracja, patrz "Konfiguracja w bazie danych" wyżej - plus
`bridge_history.db` i backupy). Działa tak samo na RPi (arm64/armv7) jak
na amd64 - `python:3.14-slim` ma gotowe obrazy dla obu architektur.
Instalacja bezpośrednio na hoście (`venv`/systemd, patrz "Instalacja"
wyżej) zostaje jako alternatywa dla tych, którzy wolą nie używać Dockera.

### Pierwsze uruchomienie

```bash
mkdir -p data
sudo chown 1000:1000 data   # kontener działa jako UID 1000 (nie root)

docker compose up -d --build
```

Otwórz `http://<adres-hosta>:8090/setup` w przeglądarce i przejdź kreator
dokładnie tak samo, jak przy uruchomieniu bez Dockera - `config.db` i
`bridge_history.db` wylądują w `./data/` na hoście (a nie w kontenerze),
więc przetrwają przebudowę/aktualizację obrazu (do backupu/wglądu poza
panelem - patrz "Kopia zapasowa (eksport/import .zip)" wyżej). Po
zapisaniu w kreatorze kontener `bridge` trzeba zrestartować, żeby wczytał
świeżo zapisaną konfigurację:

```bash
docker compose restart bridge
```

### Build i rebuild - krok po kroku

Wszystkie polecenia niżej uruchamiasz z katalogu repo (tam, gdzie jest
`docker-compose.yml`). Rozróżnienie, które ma znaczenie: **zmiana
konfiguracji w `config.db` (przez panel) wymaga tylko restartu** (dane są
w zamontowanym `./data/`, nie w obrazie) - **zmiana w kodzie (`bridge/`,
`dashboard/`, `plugins/`, `requirements.txt`, `Dockerfile`) wymaga
przebudowy obrazu (`--build`)**, inaczej kontener dalej uruchamia STARY kod.

**1. Pierwszy build (raz, przy pierwszej instalacji):**
```bash
mkdir -p data
sudo chown 1000:1000 data
docker compose up -d --build
```
Buduje obraz od zera i uruchamia kontenery w tle (`-d`). Sprawdź, że oba
kontenery żyją:
```bash
docker compose ps
```

**2. Rebuild po aktualizacji kodu (np. `git pull`, zmiana w `bridge/`,
`dashboard/` albo `requirements.txt`):**
```bash
git pull
docker compose up -d --build
```
`--build` przebudowuje obraz TYLKO jeśli coś się zmieniło od ostatniego
builda (Docker cache'uje warstwy) - bezpiecznie odpalać za każdym razem,
nawet jeśli nic się nie zmieniło (wtedy po prostu nic nie robi). `-d`
sprawia, że stare kontenery są podmieniane na nowe automatycznie, bez
osobnego `stop`/`start`.

**3. Restart BEZ rebuildu (wystarczy po zmianie samej konfiguracji w
`config.db`, np. przez panel `/plugins/<id>` albo `/automations` - baza
żyje w `./data/`, nie w obrazie, więc rebuild niczego by tu nie zmienił):**
```bash
docker compose restart bridge
```
Sam panel webowy (`dashboard`) wczytuje zmiany od razu (bez restartu) po
zapisie z UI - restartu wymaga tylko proces `bridge` (osobny proces, patrz
"Co jest w środku" niżej).

**4. Podgląd logów (sprawdzenie, czy wszystko wstało poprawnie po
build/rebuild/restarcie):**
```bash
docker compose logs -f bridge      # logi głównego procesu (Satel, Tuya, eBUS...)
docker compose logs -f dashboard   # logi panelu webowego
docker compose logs -f             # oba naraz
```
(`Ctrl+C`, żeby przestać śledzić - to nie zatrzymuje kontenerów).

**5. Pełny "czysty" rebuild (gdy coś jest wyraźnie nie tak i podejrzewasz
uszkodzony/nieaktualny cache warstw Dockera - rzadko potrzebne):**
```bash
docker compose down
docker compose build --no-cache
docker compose up -d
```
`--no-cache` ignoruje WSZYSTKIE cache'owane warstwy i buduje obraz od
zera (wolniejsze, ale gwarantuje świeżość) - `./data/` (config, baza,
backupy) przetrwa, bo to osobny wolumen, nie część obrazu.

**6. Zatrzymanie (bez usuwania obrazu/wolumenu - dane w `./data/`
zostają):**
```bash
docker compose down
```
(`docker compose down -v` USUNĄŁBY też nazwane wolumeny Dockera - `./data/`
to zwykły bind mount na hosta, więc `-v` go nie kasuje, ale i tak lepiej
tego flagi nie używać bez upewnienia się, co dokładnie robi w Twojej
konfiguracji).

### Co jest w środku

- **`bridge`** - główny proces (`main.py`), bez portów - łączy się
  wychodząco z centralą Satel, urządzeniami Tuya, brokerem MQTT itd.
- **`dashboard`** - panel webowy (`dashboard/app.py`), port `8090`
  wystawiony na hosta, z `healthcheck` opartym o `/healthz`.
- **`mosquitto`** *(opcjonalny, profil `broker`)* - lokalny broker MQTT
  **tylko** jeśli nie masz już takiego, na którym publikuje `ebusd`.
  `ebusd` sam wymaga fizycznego dostępu do adaptera eBUS (USB/szeregowy)
  i **nie jest** tu kontenerowany - zwykle działa bezpośrednio na hoście
  (RPi) albo osobnym urządzeniu; w zakładce ⚙ Ustawienia -> Połączenia
  (`mqtt_host`, eBUS) wskaż adres LAN tego, co faktycznie działa. Włączenie:
  ```bash
  docker compose --profile broker up -d
  ```

### Sieć LAN (Satel, Tuya, HomeKit)

Usługa `bridge` w `docker-compose.yml` domyślnie działa w sieci hosta
(`network_mode: host`, tylko Linux) - wymagane przez wtyczkę "Most
HomeKit" (parowanie z aplikacją Dom opiera się na ogłoszeniach
mDNS/Bonjour, które nie przechodzą przez zwykłą sieć mostkowaną
Dockera), a przy okazji upraszcza discovery po multicaście dla innych
integracji. Połączenia WYCHODZĄCE do centrali Satel i urządzeń Tuya
(skonfigurowanych po adresie IP w panelu) działają tak samo w obu
trybach sieci. Na Mac/Windows (Docker Desktop nie obsługuje
`network_mode: host`) zakomentuj tę linię - reszta integracji nadal
zadziała, tylko mostu HomeKit nie da się sparować.

### Bezpieczeństwo obrazu

Kontener działa jako **użytkownik bez uprawnień roota** (UID 1000) -
stąd wymóg `chown` katalogu `data/` przed pierwszym uruchomieniem
(inaczej Docker utworzy go jako root i kontener nie będzie mógł zapisać
`config.db`). Sekrety (kod użytkownika centrali Satela, local_key urządzeń
Tuya, hasła) trafiają wyłącznie do zamontowanego `./data/config.db` -
nigdy do obrazu ani do warstw builda. Same pliki bazy dostają uprawnienia
`600` na hoście, samonaprawiająco przy każdym starcie (patrz
"Uprawnienia plików bazy danych" w sekcji "Bezpieczeństwo panelu" wyżej).

`docker-compose.yml` dodatkowo ogranicza oba kontenery (`bridge`,
`dashboard`): `mem_limit`/`pids_limit` (twardy limit RAM-u i liczby
procesów - żaden z modułów tego repo nie odpala procesów potomnych, więc
niski limit PID-ów nikomu nie przeszkadza) i `security_opt:
[no-new-privileges:true]` (proces w kontenerze nie może zdobyć więcej
uprawnień niż ma na starcie, nawet przez binarkę z bitem setuid).

`Dockerfile` to **build wieloetapowy** (`AS builder` / `AS base`) -
`gcc`/`libffi-dev` (potrzebne tylko do zbudowania kilku zależności, np.
`bcrypt`, na architekturach bez gotowych wheeli, jak RPi armv7/arm64) są
zainstalowane wyłącznie w etapie budowania; finalny obraz uruchomieniowy
dostaje tylko zainstalowane pakiety Pythona (`COPY --from=builder
/install /usr/local`), bez samego kompilatora - mniejszy obraz i mniejsza
powierzchnia ataku.

### Ruch sieciowy PODCZAS BUILDA (pobieranie pakietów Python)

Sam **build** obrazu (`docker compose build`/`up -d --build`) łączy się
WYCHODZĄCO z PyPI (`pypi.org`/`files.pythonhosted.org`, serwowane przez
CDN Fastly - stąd adres IP bywa różny w zależności od tego, który węzeł
brzegowy CDN jest najbliżej Twojego łącza) - to `RUN pip install -r
requirements.txt` w `Dockerfile`, zwyczajne i wymagane pobieranie
zależności (PyYAML, aiohttp, tinytuya, satel-integra, paho-mqtt,
uiprotect, tuya-connector-python, Quart, hypercorn, astral). **Sam bridge
w trakcie DZIAŁANIA nie kontaktuje żadnego z tych adresów** - łączy się
tylko z tym, co wpiszesz w panelu (centrala Satel, urządzenia Tuya,
broker MQTT), a opcjonalnie z Tuya Cloud (`openapi.tuya*.com`, tylko
jeśli włączysz integrację Tuya Cloud w zakładce 🧩 Wtyczki) i z serwerem
ntfy (tylko jeśli skonfigurujesz powiadomienia). Jeśli widzisz ruch do
nieznanego adresu IP z kontenera/hosta w trakcie zwykłej pracy (nie
builda) - to NIE jest żaden z modułów tego repo; sprawdź inne procesy na
tej samej maszynie.

`requirements.txt` celowo używa `>=` (nie dokładnie przypiętych wersji,
poza górnym ograniczeniem `satel-integra<2.0.0` i `paho-mqtt<3.0` - patrz
komentarze w pliku, dlaczego), więc **każdy build bez cache'u Dockera i tak pobiera najnowsze
zgodne wersje** z PyPI. Warstwa `RUN pip install` jest jednak
cache'owana przez Docker dopóki `requirements.txt` się nie zmieni - żeby
wymusić świeże pobranie pakietów Python mimo niezmienionego
`requirements.txt` (np. żeby dociągnąć łatkę bezpieczeństwa wydaną od
ostatniego builda), użyj pełnego rebuildu bez cache'u (patrz punkt 5
wyżej):
```bash
docker compose build --no-cache
docker compose up -d
```

## Struktura projektu

```
satel_tuya_bridge/
  config.example.yaml       # dokumentacja pól głównej konfiguracji (połączenia, poświadczenia) -
                             # NIE jest już bezpośrednio wczytywany, patrz "Konfiguracja w bazie danych"
  sensors.example.yaml      # wzór listy czujników eBUS (edytowalny z panelu, patrz /plugins/ebus)
  # config.db - cała faktyczna konfiguracja (dokumenty config/sensors/
  # automations/satel_fields/tuya_devices) - baza SQLite tworzona przez
  # kreator (albo migrowana automatycznie ze starych plików .yaml przy
  # pierwszym uruchomieniu), patrz bridge/config_store.py i sekcja
  # "Konfiguracja w bazie danych"
  requirements.txt
  Dockerfile                # jeden obraz dla bridge'a i panelu, patrz "Uruchomienie w Dockerze"
  docker-compose.yml         # usługi bridge/dashboard/(opcjonalnie) mosquitto
  .dockerignore
  docker/mosquitto.conf      # minimalny config opcjonalnego brokera MQTT (profil "broker")
  main.py                   # punkt wejścia głównego bridge'a
  bridge/
    config.py               # BridgeConfig.load() - czyta z ConfigStore, migruje stare pliki YAML
    config_store.py         # baza SQLite z dokumentami konfiguracji + eksport/import YAML
    satel_client.py         # protokół integracji + wirtualne wejścia IP + test_connection() ("Testuj połączenie")
    tuya_local.py            # sterowanie lokalne (tinytuya) + scan_network()/fetch_cloud_devices() (import w /plugins/tuya)
    tuya_cloud_events.py     # ruch z kamer Tuya (Pulsar, wymaga chmury)
    unifi_protect_events.py  # ruch z kamer UniFi Protect
    homewhiz_client.py        # stan zmywarek/AGD HomeWhiz (SigV4 + MQTT-over-WebSocket do AWS IoT Core)
    ebus_client.py           # odczyt danych z ebusd (MQTT) + discover_topics() (podpowiedź do /plugins/ebus)
    boiler_output.py         # publikacja danych kotła (MQTT / Tuya virtual device)
    wmbus.py                 # wM-Bus: klucze AES, generator konfiguracji wmbusmeters, fazy L1/L2/L3, nasłuch MQTT
    tariffs.py               # taryfy G11/G12/G12w/G13 + własne, święta PL, podział kWh na strefy, koszt
    history_store.py         # baza SQLite (odczyty + zdarzenia + alarmy + statusy)
    alarms.py                # silnik alarmów progowych + powiadomienia ntfy
    resilience.py            # reconnect z exponential backoff + zdrowie połączeń
    notifier.py               # wspólna wysyłka powiadomień (ntfy, e-mail, Pushover, Bark, Pushcut)
    scheduling.py             # okna czasowe (stałe godziny / wschód-zachód słońca)
    scenes.py                 # sceny - grupy akcji na wielu urządzeniach naraz
    presence_simulation.py    # losowe przełączanie urządzeń w oknie czasowym
    boiler_automation.py      # automatyka wyzwalana danymi z kotła (np. ochrona przed mrozem)
    maintenance.py            # rotacja starych danych + backup bazy
    ha_discovery.py            # budowanie encji Home Assistant (MQTT Discovery)
    ha_mqtt.py                 # klient MQTT integracji Home Assistant
    rules_engine.py          # spina wszystko razem wg BridgeConfig.raw
  dashboard/
    app.py                   # backend panelu (Quart + Hypercorn)
    auth.py                   # autoryzacja - tylko akcje zmieniające stan
    setup.py                   # logika kreatora + budowanie dokumentów configu
    templates/index.html     # frontend panelu (Chart.js, filtrowanie, sterowanie alarmem)
    templates/automations.html # edytor scen/reguł ruchu/harmonogramu/eskalacji/symulacji obecności + lokalizacja
    templates/setup.html      # kreator pierwszej konfiguracji (krok po kroku, autozapis postępu)
    templates/plugins.html    # przegląd wszystkich integracji (włącz/wyłącz, interwały)
    templates/system.html     # ⚙ Ustawienia ogólne - konta, logowanie/blokady, poziom logów, przegląd logów, restart + kopia zapasowa
  plugins/                   # wtyczki z WŁASNĄ stroną konfiguracji, jeden podkatalog na integrację -
                              # każda ma sekcję "⚙ Ustawienia wtyczki" (włącznik + poziom logowania,
                              # patrz plugins/__init__.py: register_settings_route) plus własne pola
    satel/routes.py           # /plugins/satel - host/port/klucze (🔌 Połączenie) + strefy/wyjścia/partycje + skanowanie
    tuya_local/routes.py      # /plugins/tuya - JEDNA wtyczka dla wszystkiego: urządzenia lokalne +
                              # bramki/podurządzenia Zigbee + poświadczenia/import/sterowanie Tuya Cloud
                              # (/plugins/tuya_cloud przekierowuje tutaj - dawniej osobna wtyczka)
    wmbus/routes.py           # /plugins/wmbus - liczniki wM-Bus (klucze AES nie wracają do przeglądarki)
    energy_cost/routes.py     # /plugins/energy_cost - koszty energii wg taryfy (raport + porównanie taryf)
    ebus/routes.py            # /plugins/ebus - broker MQTT (🔌 Połączenie) + czujniki kotła + wykrywanie tematów MQTT (w tle)
    home_assistant/routes.py  # /plugins/home_assistant - broker MQTT + prefiksy discovery/stanu
    mqtt_publish/routes.py    # /plugins/mqtt_publish - tematy MQTT (Satel/Tuya)
    unifi_protect/routes.py   # /plugins/unifi_protect - host/login/hasło kontrolera UniFi OS
    homewhiz/routes.py        # /plugins/homewhiz - konto HomeWhiz + odkrywanie/wybór monitorowanych urządzeń
    notifications/routes.py   # /plugins/notifications - kanały (ntfy, e-mail, Pushover, Bark, Pushcut), test, okres ciszy
    presence_simulation/routes.py  # /plugins/presence_simulation - włącznik/log_level (lista urządzeń w /automations)
  tests/                     # testy pytest (patrz sekcja "Testy automatyczne")
  .github/workflows/tests.yml  # CI - uruchamia testy na Python 3.12/3.13/3.14
  maintenance.py              # CLI do rotacji/backupu bazy (do crona, patrz sekcja "Rotacja i backup bazy")
```

## Licencja

Copyright (c) 2026 cr3pt. Licencja: **BSD-3-Clause + Commons Clause** (pełny tekst w pliku [LICENSE](LICENSE)).

- Wolno używać, modyfikować i dystrybuować za darmo, pod warunkiem zachowania noty copyright i treści licencji (razem z warunkiem Commons Clause).
- Nie wolno sprzedawać oprogramowania ani pobierać opłat za jego wdrożenie, instalację, hosting lub wsparcie, jeśli wartość usługi wynika w całości lub w istotnej części z funkcji tego oprogramowania.
- To licencja „source-available", a nie open source w rozumieniu OSI (przez ograniczenie sprzedaży).
- Każdy plik źródłowy ma w nagłówku odnośnik do licencji (`SPDX-License-Identifier: BSD-3-Clause AND LicenseRef-Commons-Clause`).
