# MW-Projekt-Restauracja

Projekt w ramach Metod Wirtualizacji. Temat: zamówienia w restauracji (kuchnia), działające podobnie jak kiosk w McDonaldzie. Obsługa składa zamówienie z menu, a kuchnia przesuwa zamówienia między kolumnami Nieprzypisane → W toku → Zakończone i usuwa je (trafiają do archiwum). Każda zmiana zamówienia jest zapisywana w historii: kto i kiedy je dodał, zmienił albo usunął.

## Jak uruchomić

```bash
git clone https://github.com/dawidkro/MW-Projekt-Restauracja.git
cd MW-Projekt-Restauracja
cp .env.example .env        # opcjonalnie: własne hasła (bez .env compose użyje wartości domyślnych)
docker compose up --build
```

- frontend: http://localhost:8501
- backend (API): http://localhost:8000, dokumentacja Swagger: http://localhost:8000/api/docs

Baza tworzy tabele i dane startowe z `backend/init.sql` tylko przy pierwszym starcie (pusty wolumen). Brakujące kolumny i tabelę historii w starszej bazie dodaje backend przy starcie (`migrate_orders()` w `backend/main.py`). Żeby zacząć od czystych danych startowych, trzeba usunąć wolumen:

```bash
docker compose down -v
docker compose up --build
```

## Architektura

```
przeglądarka ──► frontend (Streamlit, :8501) ──HTTP/JSON──► backend (FastAPI, :8000) ──► db (MariaDB, bez portu)
```

| Kontener | Obraz | Port na hoście | Rola |
|---|---|---|---|
| `frontend` | własny `frontend/Dockerfile` (python:3.12-slim + Streamlit) | 8501 | cztery widoki: Obsługa, Kuchnia, Archiwum, Historia; łączy się tylko z backendem (`BACKEND_URL`) |
| `backend` | własny `backend/Dockerfile` (python:3.12-slim + FastAPI) | 8000 | REST API i walidacja; jedyny kontener, który łączy się z bazą |
| `db` | oficjalny `mariadb:lts` | brak | dane na nazwanym wolumenie `dbdata`; dostępna dla backendu po nazwie `db` w sieci compose |

Kolejność startu pilnują healthchecki: backend czeka, aż `db` będzie zdrowa (`healthcheck.sh`), a frontend czeka na zdrowy backend (`GET /health`).

Konfiguracja przez zmienne środowiskowe (plik `.env`, wzór w `.env.example`): `DB_ROOT_PASSWORD`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`. Backend dostaje dodatkowo `DB_HOST` i `DB_PORT`, a frontend `BACKEND_URL`.

## Baza danych

Schemat i dane startowe: `backend/init.sql`.

```
orders 1 ──< N order_items
orders 1 ──< N order_history
menu   (słownik dań, bez kluczy obcych)
```

| Tabela | Kolumny | Powiązania |
|---|---|---|
| `orders` | `id`, `status` (domyślnie `nieprzypisane`), `created_at` (czas utworzenia), `deleted_at` (`NULL` = aktywne) | jedno zamówienie |
| `order_items` | `id`, `order_id`, `name`, `qty` | `order_id` → `orders.id` (`ON DELETE CASCADE`) |
| `menu` | `id`, `category`, `name` | brak; para kategoria + nazwa jest unikalna |
| `order_history` | `id`, `order_id`, `action`, `field`, `old_value`, `new_value`, `changed_by`, `changed_at` | `order_id` → `orders.id` (`ON DELETE CASCADE`) |

- Jedno zamówienie ma wiele pozycji i wiele wpisów historii (relacje 1:N przez klucz obcy `order_id`).
- Miękkie usuwanie: `DELETE` nie kasuje wiersza, tylko ustawia `orders.deleted_at`. Zamówienie, jego pozycje i historia zostają w bazie, a zamówienie trafia do archiwum. `ON DELETE CASCADE` zadziała tylko przy ręcznym skasowaniu wiersza z bazy.
- Daty (`created_at`, `deleted_at`, `changed_at`) są zapisywane i zwracane przez API w UTC; frontend pokazuje je w strefie Europe/Warsaw.
- Dane startowe: jedno przykładowe zamówienie (2× Pizza, 1× Cola) z wpisem „dodano” w historii oraz menu.
- Menu (kategorie i dania) jest w tabeli `menu`, dane startowe w `backend/init.sql`.

## Historia zmian

Wymaganie klienta: „Klient chce wiedzieć kto i kiedy zmienił, dodał lub usunął każdy rekord”.

| Żądanie | Wpis w `order_history` |
|---|---|
| `POST /api/orders` | `dodano`, w `new_value` pozycje zamówienia (np. `2× Pizza, 1× Cola`) |
| `PATCH /api/orders/{id}/status` | `zmieniono`, `field` = `status`, stara i nowa wartość (np. `nieprzypisane` → `w toku`) |
| `DELETE /api/orders/{id}` | `usunięto` (przeniesienie do archiwum) |

- Wpis powstaje w tej samej transakcji co zmiana zamówienia, więc nie ma zmiany bez wpisu.
- **Kto**: nagłówek `X-User`. Frontend wysyła w nim pole „Kto obsługuje” z panelu bocznego, a gdy jest puste, nazwę widoku (np. `Kuchnia`). Wartość jest zakodowana jak w URL (`Pawe%C5%82`), bo nagłówki HTTP nie przyjmują polskich znaków. Bez nagłówka zapisywane jest `anonim`.
- **Kiedy**: `changed_at`, czas nadawany przez bazę.
- Historię jednego zamówienia zwraca `GET /api/orders/{id}/history` (także dla zamówień z archiwum), a historię wszystkich zamówień `GET /api/history`.

## Widoki frontendu

- **Obsługa**: menu pobierane z `GET /api/menu`, zakładki z kategoriami, koszyk w panelu bocznym (dodawanie i „−”), przycisk „Zamów” wysyła `POST /api/orders`.
- **Kuchnia**: trzy kolumny — Nieprzypisane, W toku i Zakończone; zamówienia są odświeżane co 3 s. Na karcie zamówienia:
  - czas od złożenia (np. „⏱ 6 min 12 s od złożenia (o 14:31)”), czerwony, gdy niezakończone zamówienie czeka 15 minut lub dłużej,
  - strzałki „←” / „→” przesuwają zamówienie między kolumnami (`PATCH /api/orders/{id}/status`),
  - „Usuń” przenosi zamówienie do archiwum (`DELETE /api/orders/{id}`),
  - „Historia” otwiera historię zmian tego zamówienia.
- **Archiwum**: zamówienia usunięte w Kuchni (`GET /api/orders?archived=true`) z godziną złożenia, usunięcia i czasem od złożenia do usunięcia.
- **Historia**: tabela zmian posortowana po czasie (najnowsze na górze; kliknięcie nagłówka kolumny zmienia sortowanie) z kolumnami Kiedy, Zamówienie, Akcja (dodano / zmieniono / usunięto), Kto i Szczegóły (pozycje albo `status: nieprzypisane → w toku`). Domyślnie pokazuje wszystkie zamówienia (`GET /api/history`); po wybraniu jednego zamówienia (także z archiwum) tylko jego historię (`GET /api/orders/{id}/history`).

## API

Format wymiany danych: JSON.

| Metoda | Ścieżka | Opis | Kody |
|---|---|---|---|
| GET | `/health` | stan backendu i połączenia z bazą | 200, 503 |
| GET | `/api/menu` | menu pogrupowane po kategoriach | 200 |
| GET | `/api/orders` | lista aktywnych zamówień (`?archived=true`: archiwum) | 200, 422 |
| GET | `/api/orders/{id}` | jedno zamówienie (także z archiwum) | 200, 404, 422 |
| GET | `/api/orders/{id}/history` | historia zmian zamówienia | 200, 404, 422 |
| GET | `/api/history` | historia zmian wszystkich zamówień | 200 |
| POST | `/api/orders` | nowe zamówienie | 201, 400, 422 |
| PATCH | `/api/orders/{id}/status` | zmiana statusu zamówienia | 200, 404, 409, 422 |
| DELETE | `/api/orders/{id}` | przeniesienie zamówienia do archiwum (miękkie usuwanie) | 204, 404, 422 |

`POST`, `PATCH` i `DELETE` przyjmują opcjonalny nagłówek `X-User` (kto wprowadza zmianę, patrz [Historia zmian](#historia-zmian)).

Kody błędów:

- 400: danie spoza menu (`{"detail": "Nie ma w menu: Hot dog"}`).
- 404: zamówienie o podanym `id` nie istnieje (przy `DELETE` także: jest już w archiwum).
- 409: zmiana statusu zamówienia, które jest w archiwum.
- 422: automatyczna walidacja FastAPI/pydantic, czyli `qty` ≤ 0, puste `items`, brakujące pole, status spoza listy, niepoprawny JSON albo `id` niebędące liczbą.

Gotowe komendy curl do pokazu: `curle.txt`.

### GET /api/menu

Zwraca obiekt, w którym kluczem jest kategoria, a wartością lista dań:

```json
{
  "Przystawki": ["Talerz wędlin", "Talerz serów", "Zupka"],
  "Napoje": ["Cola", "Woda", "Sok pomarańczowy", "Kawa"],
  "Dania główne": ["Frytki", "Nuggetsy", "Pizza", "Burger", "Sushi"],
  "Deser": ["Sernik", "Murzynek"]
}
```

### POST /api/orders

Złożenie zamówienia. Ciało żądania:

```json
{
  "items": [
    { "name": "Pizza", "qty": 2 },
    { "name": "Cola",  "qty": 1 }
  ]
}
```

Walidacja: `items` musi mieć co najmniej 1 pozycję, `qty` musi być > 0 (inaczej 422), a `name` musi być daniem z menu (inaczej 400). Odpowiedź 201, czyli zamówienie z nadanym numerem:

```json
{ "id": 1, "items": [{ "name": "Pizza", "qty": 2 }, { "name": "Cola", "qty": 1 }], "status": "nieprzypisane", "created_at": "2026-12-07T13:30:00Z", "deleted_at": null }
```

Statusy zamówienia to `nieprzypisane`, `w toku` i `zakończone`. `created_at` jest nadawany automatycznie przez bazę (UTC, stąd `Z` na końcu). W historii powstaje wpis `dodano`.

### GET /api/orders

Zwraca listę aktywnych zamówień (`deleted_at` = `null`) posortowaną po `id`, każde w tym samym formacie co odpowiedź z POST. `GET /api/orders?archived=true` zwraca zamówienia z archiwum (z datą w `deleted_at`).

### GET /api/orders/{id}

Zwraca jedno zamówienie w tym samym formacie co odpowiedź z POST, także jeśli jest w archiwum. Jeśli zamówienia o takim `id` nie ma, zwraca 404. Frontend z tego endpointu nie korzysta, można go sprawdzić w `/api/docs` lub curlem.

### DELETE /api/orders/{id}

Miękkie usuwanie (przycisk „Usuń” w widoku Kuchnia): zamówienie nie znika z bazy, tylko dostaje datę w `deleted_at` i trafia do archiwum, a w historii powstaje wpis `usunięto`. Odpowiedź 204 bez treści. Jeśli zamówienia o takim `id` nie ma albo jest już w archiwum, zwraca 404.

### PATCH /api/orders/{id}/status

Zmienia status zamówienia. Ciało żądania, np. `{"status":"w toku"}`; dozwolone wartości to `nieprzypisane`, `w toku` i `zakończone`. Zmiana zapisuje w historii wpis `zmieniono` (status: stara → nowa wartość); ustawienie tego samego statusu nie tworzy wpisu. 404, gdy zamówienia nie ma, 409, gdy jest w archiwum.

### GET /api/orders/{id}/history

Historia zmian zamówienia od najstarszego wpisu (działa też dla zamówień z archiwum). 404, gdy zamówienia nie ma.

```json
[
  { "id": 4, "order_id": 2, "action": "dodano", "field": null, "old_value": null, "new_value": "1× Burger, 2× Kawa",
    "changed_by": "Paweł (Obsługa)", "changed_at": "2026-12-07T13:26:00Z" },
  { "id": 5, "order_id": 2, "action": "zmieniono", "field": "status", "old_value": "nieprzypisane", "new_value": "w toku",
    "changed_by": "Kuchnia", "changed_at": "2026-12-07T13:28:10Z" },
  { "id": 6, "order_id": 2, "action": "usunięto", "field": null, "old_value": null, "new_value": null,
    "changed_by": "Kuchnia", "changed_at": "2026-12-07T13:41:52Z" }
]
```

### GET /api/history

Historia zmian wszystkich zamówień (także z archiwum) od najnowszego wpisu, w tym samym formacie co `GET /api/orders/{id}/history`. Z tego endpointu korzysta tabela w widoku Historia.

### GET /health

Healthcheck backendu (używany w `docker-compose.yml`). Zwraca 200 i `{ "status": "ok" }`, gdy backend działa i ma połączenie z bazą. Jeśli baza nie odpowiada, zwraca 503.

## Użycie AI

Claude (Opus, Sonnet 5.5):

- szkielet i dopracowywanie frontendu z biblioteką Streamlit (`./frontend/app.py`)
- stworzenie `docker-compose.yml`
- ocena oraz sugestie do plików, m.in. obu Dockerfile oraz backendu (`./backend/main.py`); konkretnie implementacja `requirements.txt`

Claude Opus 5.5 (przygotowanie do KM3): przegląd repo pod wymagania KM3, wskazanie błędu po commicie `420a681` (odwołanie do zakomentowanej funkcji `lifespan`, przez które backend nie startował), plan prac, przeredagowanie README

Claude Opus 5.5 (zmiany od klienta, grudzień 2026): tabela `order_history` i zapis historii w backendzie, endpoint `GET /api/orders/{id}/history`, miękkie usuwanie (archiwum), licznik czasu od złożenia zamówienia, widoki Historia i Archiwum, przyciski „Usuń” i „Historia” na kartach w Kuchni, formatowanie i aktualizacja README oraz `curle.txt`
