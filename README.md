# System zamówień restauracji

Projekt z przedmiotu Metody Wirtualizacji. Temat: zamówienia w restauracji (kuchnia), działające podobnie jak kiosk w McDonaldzie. Obsługa składa zamówienia z menu, a kuchnia śledzi ich realizację.

## Spis treści

1. [Quick setup](#quick-setup)
2. [Architektura](#architektura)
3. [Konfiguracja i sekrety](#konfiguracja-i-sekrety)
4. [Baza danych](#baza-danych)
5. [Widoki frontendu](#widoki-frontendu)
6. [API](#api)
7. [Monitoring](#monitoring)
8. [Przykładowe wywołania API](#przykładowe-wywołania-api)
9. [Użycie AI](#użycie-ai)

## Quick setup

### Wymagania

- Python 3.12+
- Docker i Docker Compose v2
- OpenSSL albo Python do wygenerowania sekretów

Pobierz projekt i przejdź do katalogu repozytorium:

```bash
git clone https://github.com/dawidkro/MW-Projekt-Restauracja.git
cd MW-Projekt-Restauracja
```

### Środowisko Python

Utwórz virtualenv i zainstaluj zależności obu aplikacji:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r backend/requirements.txt -r frontend/requirements.txt
```

W Windows PowerShell aktywuj środowisko poleceniem `.venv\Scripts\Activate.ps1`.
Kontenery Docker instalują zależności osobno z plików `backend/requirements.txt` i `frontend/requirements.txt`.

### Testy backendu

Testy endpointów używają testowej bazy SQLite i nie wymagają uruchamiania Docker Compose. Po instalacji zależności uruchom z katalogu repozytorium:

```bash
python -m pytest backend/tests -v
```

### Konfiguracja i uruchomienie

Do lokalnego uruchomienia można użyć haseł domyślnych z `docker-compose.yml`. Do własnej konfiguracji skopiuj plik przykładowy:

```bash
cp .env.example .env
```

Zalecane jest zastąpienie przykładowych haseł **trzema różnymi** wartościami. Wygeneruj je poleceniem `openssl rand -hex 32` (uruchom je osobno dla każdego hasła) albo `python -c "import secrets; print(secrets.token_hex(32))"` i wpisz do `.env`:

- `DB_ROOT_PASSWORD` — hasło administratora MariaDB,
- `DB_PASSWORD` — hasło użytkownika aplikacji w MariaDB,
- `GRAFANA_ADMIN_PASSWORD` — hasło administratora Grafany.

Zabezpiecz plik i uruchom aplikację:

```bash
[ ! -f .env ] || chmod 600 .env
docker compose up --build
```

Adresy usług:

| Usługa | Adres |
|---|---|
| Frontend | <http://localhost:8501> |
| Backend API | <http://localhost:8000> |
| Dokumentacja API | <http://localhost:8000/api/docs> |
| Prometheus | <http://localhost:9090> |
| Grafana | <http://localhost:3000> |

W Grafanie użytkownik to `admin`; hasło jest wartością `GRAFANA_ADMIN_PASSWORD` z `.env` albo domyślnie `adminpass`.

## Architektura

| Kontener | Technologia | Port | Rola |
|---|---|---:|---|
| `frontend` | Streamlit | 8501 | Widoki obsługi i kuchni; komunikuje się z backendem przez `BACKEND_URL`. |
| `backend` | FastAPI, Uvicorn | 8000 | REST API, walidacja, połączenie z bazą i endpoint metryk `/metrics`. |
| `db` | Oficjalny obraz MariaDB `mariadb:lts` | Brak publikowanego portu | Trwałe dane w nazwanym wolumenie `dbdata`; backend łączy się z bazą w sieci Compose pod nazwą `db`. |
| `prometheus` | Prometheus | 9090 | Scrapuje metryki backendu co 15 sekund. |
| `grafana` | Grafana | 3000 | Dashboard aplikacji zasilany danymi z Prometheusa. |

Healthcheck serwisu `db` używa `healthcheck.sh` dostarczanego przez obraz MariaDB. Backend ma `depends_on: condition: service_healthy` dla `db`, a frontend i Prometheus — `condition: service_healthy` dla backendu. Endpoint `/health` backendu sprawdza połączenie z bazą; jest dostępny do diagnostyki pod `http://localhost:8000/health`. Grafana zależy od uruchomienia Prometheusa.

Compose rozdziela ruch między sieci `app-net` i `db-net`: frontend, backend i monitoring są w `app-net`, a baza jest dostępna tylko backendowi przez wewnętrzną `db-net`. Przy starcie backend wykonuje migracje zgodności dla starszego schematu bazy, m.in. dodaje brakujące kolumny oraz tabelę historii.

## Konfiguracja i sekrety

Zmienne konfiguracyjne są opisane w `.env.example`. Plik `.env` jest opcjonalny; bez niego Compose używa poniższych wartości domyślnych:

| Zmienna | Znaczenie |
|---|---|
| `DB_ROOT_PASSWORD` | Hasło administratora MariaDB; domyślnie `rootpass`. |
| `DB_NAME` | Nazwa bazy danych; domyślnie `restaurant`. |
| `DB_USER` | Użytkownik aplikacji w MariaDB; domyślnie `app`. |
| `DB_PASSWORD` | Hasło użytkownika aplikacji w MariaDB; domyślnie `apppass`. |
| `GRAFANA_ADMIN_PASSWORD` | Hasło użytkownika `admin` w Grafanie; domyślnie `adminpass`. |

Domyślne hasła są przeznaczone wyłącznie do lokalnego środowiska demonstracyjnego; przed udostępnieniem usług zmień je w `.env`.

Zobacz: [Quick setup](#quick-setup)

Compose ustawia dodatkowo wewnątrz kontenerów: `DB_HOST=db` i `DB_PORT=3306` dla backendu oraz `BACKEND_URL=http://backend:8000` dla frontendu.

Hasła `DB_ROOT_PASSWORD` i `DB_PASSWORD` są używane przez obraz MariaDB przy inicjalizacji pustego wolumenu. Sama późniejsza zmiana `.env` nie zmieni haseł kont w istniejącej bazie — trzeba zmienić je również w MariaDB (`ALTER USER`) i zrestartować backend. Usunięcie wolumenu przez `docker compose down -v` resetuje bazę **i** dane Prometheusa/Grafany.

## Baza danych

Schemat i dane startowe są zdefiniowane w `backend/init.sql`. Plik inicjalizacyjny wykonuje się tylko przy pierwszym uruchomieniu bazy z pustym wolumenem.

| Tabela | Najważniejsze kolumny | Relacje |
|---|---|---|
| `orders` | `id`, `status`, `created_at`, `deleted_at` | Jedno zamówienie; `deleted_at` oznacza przeniesienie do archiwum. Status początkowy: `nieprzypisane`. |
| `order_items` | `id`, `order_id`, `name`, `qty` | `order_id` wskazuje na `orders.id`; trwałe usunięcie zamówienia usuwa pozycje kaskadowo. |
| `menu` | `id`, `category`, `name` | Pozycje menu pogrupowane w kategorie. |
| `order_history` | `order_id`, `action`, `field`, `old_value`, `new_value`, `changed_by`, `changed_at` | Historia utworzenia, zmian statusu i przeniesienia zamówienia do archiwum. |

Statusy zamówień: `nieprzypisane`, `w toku`, `zakończone`. `created_at` jest nadawany przez bazę przy utworzeniu zamówienia. Usuwanie z API jest miękkie: zamówienie i historia pozostają w bazie, a wpisanie daty `deleted_at` przenosi je do archiwum.

## Widoki frontendu

- **Obsługa** — przegląda menu, buduje koszyk i składa zamówienie.
- **Kuchnia** — tablica z kolumnami Nieprzypisane, W toku i Zakończone. Strzałki przesuwają zamówienie o jedną kolumnę; karta pokazuje czas od złożenia i sygnalizuje na czerwono nieukończone zamówienia czekające co najmniej 15 minut. Lista odświeża się co 3 sekundy.
- **Archiwum** — pokazuje zamówienia przeniesione z kuchni, czas realizacji i status w chwili archiwizacji.
- **Historia** — pozwala przeglądać wpisy dla wybranego zamówienia lub wszystkich zamówień; zmiany są podpisywane nazwą użytkownika/pola widoku.

## API

Wymiana danych odbywa się w formacie JSON, z wyjątkiem `/metrics`, który zwraca format Prometheusa.

| Metoda | Endpoint | Opis | Wejście | Odpowiedzi |
|---|---|---|---|---|
| `GET` | `/health` | Stan backendu i połączenia z bazą. | — | `200`, `503` |
| `GET` | `/metrics` | Metryki HTTP dla Prometheusa. | — | `200` |
| `GET` | `/api/menu` | Menu pogrupowane według kategorii. | — | `200` |
| `GET` | `/api/orders` | Aktywne zamówienia posortowane po ID; `?archived=true` zwraca archiwum. | — | `200`, `422` |
| `GET` | `/api/orders/{id}` | Szczegóły zamówienia. | — | `200`, `404`, `422` |
| `POST` | `/api/orders` | Tworzy zamówienie. | `{"items":[{"name":"Pizza","qty":2}]}` | `201`, `400`, `422` |
| `PATCH` | `/api/orders/{id}/status` | Zmienia status aktywnego zamówienia. | `{"status":"w toku"}` | `200`, `404`, `409`, `422` |
| `DELETE` | `/api/orders/{id}` | Przenosi zamówienie do archiwum (miękkie usunięcie). | — | `204`, `404`, `422` |
| `GET` | `/api/orders/{id}/history` | Historia wskazanego zamówienia, od najstarszego wpisu. | — | `200`, `404`, `422` |
| `GET` | `/api/history` | Historia wszystkich zamówień, od najnowszego wpisu. | — | `200` |

`POST /api/orders` przyjmuje co najmniej jedną pozycję; `qty` musi być większe od zera, a danie musi istnieć w menu. Dla statusu dozwolone są tylko wartości wymienione w sekcji [Baza danych](#baza-danych). Nieistniejące zamówienie zwraca `404`, zmiana statusu zamówienia w archiwum `409`, a niepoprawne dane `422`. Opcjonalny nagłówek `X-User` wskazuje osobę zapisującą zmianę; jego brak oznacza `anonim`.

## Monitoring

Backend udostępnia liczniki zakończonych żądań HTTP (`restaurant_http_requests_total`) oraz histogram czasu odpowiedzi (`restaurant_http_request_duration_seconds`). Prometheus pobiera je z `http://backend:8000/metrics`.

Dashboard **Restaurant API** jest provisionowany z `monitoring/grafana/provisioning/dashboards/restaurant-api.json` i zawiera:

1. liczbę żądań HTTP na sekundę,
2. 95. percentyl czasu odpowiedzi.

Konfiguracja scrape'u, źródła danych i provisioning dashboardu znajdują się w katalogu `monitoring/`.

## Przykładowe wywołania API

Gotowe komendy curl do demonstracji znajdują się w `curle.txt`.

### `GET /health`

Zwraca `200 OK`, gdy backend może połączyć się z bazą:

```json
{
  "status": "ok"
}
```

Gdy baza jest niedostępna, odpowiedź ma kod `503`.

### `GET /api/menu`

Zwraca obiekt, w którym nazwy kategorii są kluczami, a przypisane do nich dania — tablicami:

```json
{
  "Przystawki": ["Talerz wędlin", "Talerz serów", "Zupka"],
  "Napoje": ["Cola", "Woda", "Sok pomarańczowy", "Kawa"],
  "Dania główne": ["Frytki", "Nuggetsy", "Pizza", "Burger", "Sushi"],
  "Deser": ["Sernik", "Murzynek"]
}
```

### `POST /api/orders`

Ciało żądania zawiera co najmniej jedną pozycję. Każda pozycja ma nazwę dania oraz dodatnią liczbę sztuk:

```json
{
  "items": [
    {"name": "Pizza", "qty": 2},
    {"name": "Cola", "qty": 1}
  ]
}
```

Przykładowa odpowiedź `201 Created` zawiera identyfikator zamówienia, pozycje, początkowy status i czas utworzenia:

```json
{
  "id": 1,
  "items": [
    {"name": "Pizza", "qty": 2},
    {"name": "Cola", "qty": 1}
  ],
  "status": "nieprzypisane",
  "created_at": "2026-12-07T14:30:00"
}
```

### `GET /api/orders`

Zwraca tablicę zamówień w tym samym formacie co odpowiedź z `POST`:

```json
[
  {
    "id": 1,
    "items": [
      {"name": "Pizza", "qty": 2},
      {"name": "Cola", "qty": 1}
    ],
    "status": "nieprzypisane",
    "created_at": "2026-12-07T14:30:00"
  }
]
```

### `GET /api/orders/{id}`

Zwraca pojedyncze zamówienie w tym samym formacie co obiekt w odpowiedzi z `GET /api/orders`. Jeśli zamówienie nie istnieje, zwraca `404`.

### `PATCH /api/orders/{id}/status`

Dozwolone statusy to `nieprzypisane`, `w toku` i `zakończone`. Przykładowe żądanie:

```json
{
  "status": "w toku"
}
```

Przykładowa odpowiedź:

```json
{
  "id": 1,
  "status": "w toku"
}
```

### Błędy walidacji

- `400 Bad Request` — danie nie istnieje w menu, np. `{"detail":"Nie ma w menu: Hot dog"}`.
- `404 Not Found` — zamówienie o podanym ID nie istnieje.
- `422 Unprocessable Entity` — niepoprawne dane, np. puste `items`, brak pola lub `qty` mniejsze bądź równe zero.

Przykładowe wywołanie tworzące zamówienie:

```bash
curl -i -X POST http://localhost:8000/api/orders \
  -H "Content-Type: application/json" \
  -d '{"items":[{"name":"Pizza","qty":2},{"name":"Cola","qty":1}]}'
```

Zmiana statusu:

```bash
curl -i -X PATCH http://localhost:8000/api/orders/1/status \
  -H "Content-Type: application/json" \
  -d '{"status":"w toku"}'
```

## Użycie AI

### Claude Opus, Sonnet 5.5

- Przygotowanie szkieletu i dopracowanie frontendu w Streamlit (`frontend/app.py`).
- Stworzenie konfiguracji `docker-compose.yml`.
- Przegląd i sugestie do plików, m.in. obu Dockerfile oraz backendu (`backend/main.py`); implementacja plików `requirements.txt`.

### Claude Opus 5.5 — przygotowanie do KM3

- Przegląd repozytorium pod kątem wymagań KM3.
- Wskazanie błędu po commicie `420a681`: odwołanie do zakomentowanej funkcji `lifespan`, przez które backend nie startował.
- Przygotowanie planu prac i przeredagowanie README.

### GPT-6 Luna, Claude Opus 5.5

- Weryfikacja zgodności z wymaganiami przed próbą generalną.
- Formatowanie README.
- Konfiguracja Grafany (źródło danych z Prometheusa + dashboard).
- Użycie monkeypatch i sztucznej sieci w testach.