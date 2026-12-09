"""Tests für die Ideen vom 9.12.: 💶 Preis-Verlauf (abschaltbares Extra) und 📂 Kategorien beim Start."""

import pytest

from homeassistant.core import HomeAssistant

from .test_einkaufsliste import mgr, setup  # noqa: F401 – Fixture


async def test_price_history(hass: HomeAssistant, setup) -> None:  # noqa: F811
    m = mgr(hass)
    aldi = m.find_store("aldi")
    with pytest.raises(ValueError):  # aus = nichts geht, nichts sichtbar
        m.add_price("Butter", None, aldi, "1,99")
    assert m.as_dict()["prices"] == {} and m.as_dict()["settings"]["prices_on"] is False
    m.set_prices_on(True)
    e = m.add_price("Butter", None, aldi, "1,99")
    assert e["key"] == "butter" and e["a"] == 1.99 and e["s"] == aldi
    m.add_price("butter ", None, None, 2.29)  # gleicher Artikel (Groß/Klein egal), ohne Geschäft
    m.add_price("Käse", "Gouda", aldi, "3,49")
    d = m.as_dict()
    assert [p["a"] for p in d["prices"]["butter"]] == [1.99, 2.29]
    assert d["prices"]["käse|gouda"][0]["a"] == 3.49
    # nachgeschickt aus der Offline-App: Zeitpunkt bleibt, Liste nach Datum sortiert
    old = m.add_price("Butter", None, aldi, "1,79", at="2026-01-01T10:00:00+00:00")
    if old["t"].startswith("2026-01-01"):
        assert m.as_dict()["prices"]["butter"][0]["a"] == 1.79
    for bad in ("abc", "0", "-3", "99999"):
        with pytest.raises(ValueError):
            m.add_price("Butter", None, aldi, bad)
    m.remove_price("butter", e["id"])
    assert e["id"] not in [p["id"] for p in m.as_dict()["prices"]["butter"]]
    with pytest.raises(ValueError):
        m.remove_price("butter", e["id"])
    # höchstens 30 pro Produkt
    for i in range(40):
        m.add_price("Milch", None, aldi, 1 + i / 100)
    assert len(m.as_dict()["prices"]["milch"]) == 30
    # ausschalten versteckt nur – Daten bleiben gespeichert
    m.set_prices_on(False)
    assert m.as_dict()["prices"] == {} and "milch" in m._to_storage()["prices"]


async def test_price_via_websocket(hass: HomeAssistant, setup, hass_ws_client) -> None:  # noqa: F811
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/prices/enable", "on": True})
    assert (await client.receive_json())["success"]
    await client.send_json({"id": 2, "type": "einkaufsliste/price/add", "name": "Brot", "note": None, "store_id": None, "amount": "2,50", "at": "2026-12-09T10:00:00Z"})
    msg = await client.receive_json()
    assert msg["success"] and msg["result"]["key"] == "brot"
    await client.send_json({"id": 3, "type": "einkaufsliste/price/remove", "key": "brot", "price_id": msg["result"]["id"]})
    assert (await client.receive_json())["success"]


async def test_view_cats(hass: HomeAssistant, setup) -> None:  # noqa: F811
    m = mgr(hass)
    m.set_view("all", {"cats": "closed", "done": True})
    assert m.view_prefs["_all"]["cats"] == "closed"
    m.set_view("all", {"cats": "last"})
    assert m.view_prefs["_all"]["cats"] == "last"
    m.set_view("all", {"cats": "quatsch"})
    assert "cats" not in m.view_prefs["_all"]


async def test_view_font_standard_bleibt(hass: HomeAssistant, setup) -> None:  # noqa: F811
    """🔠 #53: „Standard“ (m) wird gemerkt – „Meine Ansicht: Standard“ überstimmt „Für alle: größer“."""
    from custom_components.einkaufsliste.manager import _clean_view
    assert _clean_view({"font": "m"}) == {"font": "m"}
    assert _clean_view({"font": "xxl"}) == {}
    m = mgr(hass)
    m.set_view("all", {"font": "l"})
    m._actor = {"who_id": "joachim"}
    m.set_view("me", {"font": "s"})
    assert m.set_view("me", {"font": "m"}) == {"font": "m"}
    prefs = m.as_dict()["settings"]["view_prefs"]
    assert prefs["_all"]["font"] == "l" and prefs["joachim"]["font"] == "m"
