import os
from datetime import datetime, timezone
from urllib.parse import quote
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
AKCJE = {"dodano": "🟢 dodano", "zmieniono": "🟡 zmieniono", "usunięto": "🔴 usunięto"}
ALARM_MIN = 15  # po tylu minutach od zlozenia czas w Kuchni robi sie czerwony


def kto():
    # podpis zmian w historii: wpisane imie albo nazwa widoku (Obsługa / Kuchnia)
    return st.session_state.get("kto", "").strip() or st.session_state.get("widok", "")


def wyslij(metoda, url, dane=None, params=None):
    # X-User zakodowany jak w URL - naglowki HTTP nie przyjmuja polskich znakow
    naglowki = {"X-User": quote(kto())}
    try:
        return requests.request(metoda, url, json=dane, params=params, headers=naglowki, timeout=5)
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


def czas_trwania(sekundy):
    # 75 -> "1 min 15 s", 3900 -> "1 h 05 min"
    sekundy = max(0, int(sekundy))
    godziny, reszta = divmod(sekundy, 3600)
    minuty, sek = divmod(reszta, 60)
    if godziny:
        return f"{godziny} h {minuty:02d} min"
    if minuty:
        return f"{minuty} min {sek:02d} s"
    return f"{sek} s"


def sekundy_od(tekst):
    return (datetime.now(timezone.utc) - datetime.fromisoformat(tekst)).total_seconds()


def bez_markdown(tekst):
    # tekst od uzytkownika (np. kto) nie moze psuc formatowania listy
    for znak in "\\`*_[]#<>|~":
        tekst = tekst.replace(znak, "\\" + znak)
    return tekst


def opis_zmiany(wpis):
    if wpis["action"] == "dodano":
        return f"pozycje: {wpis['new_value']}"
    if wpis["action"] == "usunięto":
        return "przeniesiono do archiwum"
    return f"{wpis['field']}: {wpis['old_value']} → {wpis['new_value']}"


def drzewo_historii(zam, historia):
    # hierarchia: zamowienie -> wpisy historii (od najstarszego) -> szczegoly zmiany
    stan = "w archiwum" if zam["deleted_at"] else f"status: {zam['status']}"
    zlozone = f"{data(zam['created_at']):%d.%m.%Y %H:%M}"
    linie = [f"- **Zamówienie nr {zam['id']}** ({stan}, złożone {zlozone})"]
    for wpis in historia:
        kiedy = f"{data(wpis['changed_at']):%d.%m.%Y %H:%M:%S}"
        akcja = AKCJE.get(wpis["action"], wpis["action"])
        linie.append(f"  - {kiedy} · {akcja} · kto: **{bez_markdown(wpis['changed_by'])}**")
        linie.append(f"    - {opis_zmiany(wpis)}")
    return "\n".join(linie)


def otworz_historie(numer):
    # callback przycisku "Historia": przelacza widok i wybiera zamowienie
    st.session_state.widok = "Historia"
    st.session_state.hist_zam = numer


widok = st.sidebar.radio("Widok", ["Obsługa", "Kuchnia", "Archiwum", "Historia"], horizontal=True, key="widok")
st.sidebar.text_input("Kto obsługuje", key="kto", placeholder=widok, help="Zapisywane w historii zmian. Puste = nazwa widoku.")

if widok == "Historia":
    st.title("Historia zmian")
    aktywne = wyslij("GET", API_ORDERS).json()
    archiwum = wyslij("GET", API_ORDERS, params={"archived": "true"}).json()
    zamowienia = {z["id"]: z for z in aktywne + archiwum}
    if not zamowienia:
        st.info("Brak zamówień.")
        st.stop()

    numery = sorted(zamowienia, reverse=True)  # najnowsze na gorze listy
    if st.session_state.get("hist_zam") not in numery:
        st.session_state.pop("hist_zam", None)
    numer = st.selectbox(
        "Zamówienie",
        numery,
        key="hist_zam",
        format_func=lambda n: f"nr {n}" + (" (archiwum)" if zamowienia[n]["deleted_at"] else ""),
    )
    historia = wyslij("GET", f"{API_ORDERS}/{numer}/history").json()
    st.markdown(drzewo_historii(zamowienia[numer], historia))
    st.stop()

if widok == "Archiwum":
    st.title("Archiwum")
    st.caption("Zamówienia usunięte w widoku Kuchnia. DELETE nie kasuje ich z bazy, tylko przenosi tutaj.")

    lista = wyslij("GET", API_ORDERS, params={"archived": "true"}).json()
    if not lista:
        st.info("Archiwum jest puste.")
    for zam in reversed(lista):  # najnowsze na gorze
        with st.container(border=True):
            st.subheader(f"Zamówienie nr {zam['id']}")
            realizacja = (data(zam["deleted_at"]) - data(zam["created_at"])).total_seconds()
            st.caption(
                f"Złożone: {data(zam['created_at']):%d.%m.%Y %H:%M:%S} · "
                f"usunięte: {data(zam['deleted_at']):%H:%M:%S} (po {czas_trwania(realizacja)}) · "
                f"status przy usunięciu: {STATUS_LABELS.get(zam['status'], zam['status'])}"
            )
            for pozycja in zam["items"]:
                st.write(f"{pozycja['qty']}× {pozycja['name']}")
            st.button("Historia", key=f"hist-{zam['id']}", on_click=otworz_historie, args=(zam["id"],))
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
                        # czas od zlozenia - odswieza sie razem z lista co 3 s;
                        # czerwony, gdy niezakonczone zamowienie czeka dluzej niz ALARM_MIN
                        czeka = sekundy_od(zam["created_at"])
                        alarm = status != "zakończone" and czeka >= ALARM_MIN * 60
                        kolor = "red" if alarm else "gray"
                        st.markdown(
                            f":{kolor}[⏱ **{czas_trwania(czeka)}** od złożenia "
                            f"(o {data(zam['created_at']):%H:%M})]"
                        )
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
                        usun, historia = st.columns(2)
                        if usun.button(
                            "Usuń",
                            key=f"usun-{zam['id']}",
                            help="Przenosi zamówienie do archiwum",
                            use_container_width=True,
                        ):
                            wyslij("DELETE", f"{API_ORDERS}/{zam['id']}")
                            st.rerun()
                        if historia.button(
                            "Historia",
                            key=f"hist-{zam['id']}",
                            on_click=otworz_historie,
                            args=(zam["id"],),
                            use_container_width=True,
                        ):
                            st.rerun()  # caly skrypt, nie tylko fragment - zeby przelaczyc widok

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
