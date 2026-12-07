import os
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
import streamlit as st

BACKEND = os.getenv("BACKEND_URL", "http://localhost:8000")  
API_MENU = BACKEND + "/api/menu"
API_ORDERS = BACKEND + "/api/orders"
ORDER_STATUSES = ("nieprzypisane", "w toku", "zakończone")
STATUS_LABELS = {
    "nieprzypisane": "Nieprzypisane",
    "w toku": "W toku",
    "zakończone": "Zakończone",
}
STREFA = ZoneInfo("Europe/Warsaw")  # backend zwraca daty w UTC


def wyslij(metoda, url, dane=None, params=None):
    try:
        return requests.request(metoda, url, json=dane, params=params, timeout=5)
    except requests.RequestException:
        st.error(f"Brak połączenia z backendem ({url})")
        st.stop()


def zmien_status(order_id, status):
    odpowiedz = wyslij(
        "PATCH",
        f"{API_ORDERS}/{order_id}/status",
        {"status": status},
    )
    if odpowiedz.status_code == 200:
        st.rerun()
    st.error(f"Nie udało się zmienić statusu zamówienia ({odpowiedz.status_code}).")


def data(tekst):
    # "2026-12-07T13:26:00Z" z backendu -> datetime w polskiej strefie
    return datetime.fromisoformat(tekst).astimezone(STREFA)


widok = st.sidebar.radio("Widok", ["Obsługa", "Kuchnia", "Archiwum"], horizontal=True)

if widok == "Archiwum":
    st.title("Archiwum")
    st.caption("Zamówienia usunięte w widoku Kuchnia. DELETE nie kasuje ich z bazy, tylko przenosi tutaj.")

    lista = wyslij("GET", API_ORDERS, params={"archived": "true"}).json()
    if not lista:
        st.info("Archiwum jest puste.")
    for zam in reversed(lista):  # najnowsze na gorze
        with st.container(border=True):
            st.subheader(f"Zamówienie nr {zam['id']}")
            st.caption(
                f"Usunięte: {data(zam['deleted_at']):%d.%m.%Y %H:%M:%S} · "
                f"status przy usunięciu: {STATUS_LABELS.get(zam['status'], zam['status'])}"
            )
            for pozycja in zam["items"]:
                st.write(f"{pozycja['qty']}× {pozycja['name']}")
    st.stop()

if widok == "Kuchnia":
    st.title("Kuchnia")

    @st.fragment(run_every="3s")
    def zamowienia():
        odpowiedz = wyslij("GET", API_ORDERS)
        if not odpowiedz.ok:
            st.error(f"Nie udało się pobrać zamówień ({odpowiedz.status_code}).")
            return

        lista = odpowiedz.json()
        kolumny = st.columns(len(ORDER_STATUSES))
        for indeks, (kolumna, status) in enumerate(zip(kolumny, ORDER_STATUSES)):
            with kolumna:
                st.subheader(STATUS_LABELS[status])
                zamowienia_statusu = [zam for zam in lista if zam["status"] == status]
                if not zamowienia_statusu:
                    st.caption("Brak zamówień")

                for zam in zamowienia_statusu:
                    with st.container(border=True):
                        st.markdown(f"**Zamówienie nr {zam['id']}**")
                        zlozono = datetime.fromisoformat(zam["created_at"])
                        st.caption(f"Złożono: {zlozono:%d.%m.%Y %H:%M}")
                        for pozycja in zam["items"]:
                            st.write(f"{pozycja['qty']}× {pozycja['name']}")

                        lewo, prawo = st.columns(2)
                        if lewo.button(
                            "←",
                            key=f"w-lewo-{zam['id']}",
                            disabled=indeks == 0,
                            use_container_width=True,
                        ):
                            zmien_status(zam["id"], ORDER_STATUSES[indeks - 1])
                        if prawo.button(
                            "→",
                            key=f"w-prawo-{zam['id']}",
                            disabled=indeks == len(ORDER_STATUSES) - 1,
                            use_container_width=True,
                        ):
                            zmien_status(zam["id"], ORDER_STATUSES[indeks + 1])
                        if st.button(
                            "Usuń",
                            key=f"usun-{zam['id']}",
                            help="Przenosi zamówienie do archiwum",
                            use_container_width=True,
                        ):
                            wyslij("DELETE", f"{API_ORDERS}/{zam['id']}")
                            st.rerun()

    zamowienia()
    st.stop()  

menu = wyslij("GET", API_MENU).json()

if "koszyk" not in st.session_state:
    st.session_state.koszyk = {}
koszyk = st.session_state.koszyk


zakladki = st.tabs(list(menu.keys()))

for zakladka, dania in zip(zakladki, menu.values()):
    with zakladka:
        kolumny = st.columns(3)

        for i, danie in enumerate(dania):
            if kolumny[i % 3].button(danie, key=danie, width="stretch"):
                koszyk[danie] = koszyk.get(danie, 0) + 1
                st.toast(f"Dodano: {danie}")


with st.sidebar:
    if "komunikat" in st.session_state:
        st.success(st.session_state.pop("komunikat"))

    st.header("Zamówienie")
    if not koszyk:
        st.write("Zamówienie jest puste. Wybierz coś z menu.")

    for danie, ilosc in list(koszyk.items()):
        opis, minus = st.columns([4, 1])
        opis.write(f"{ilosc}× {danie}")
        if minus.button("−", key=f"minus-{danie}"):
            koszyk[danie] -= 1
            if koszyk[danie] == 0:
                del koszyk[danie]
            st.rerun()

    if st.button("Zamów", type="primary", width="stretch", disabled=not koszyk):
        zamowienie = {"items": [{"name": d, "qty": q} for d, q in koszyk.items()]}
        odp = wyslij("POST", API_ORDERS, zamowienie)
        if odp.status_code == 201:
            numer = odp.json()["id"]
            st.session_state.komunikat = f"Zamówienie nr {numer} wysłane do kuchni!"
            koszyk.clear()
            st.rerun()
        else:
            st.error(f"Backend odrzucił zamówienie ({odp.status_code})")
