import os
from datetime import datetime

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


def wyslij(metoda, url, dane=None):
    try:
        return requests.request(metoda, url, json=dane, timeout=5)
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


widok = st.sidebar.radio("Widok", ["Obsługa", "Kuchnia"], horizontal=True)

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
