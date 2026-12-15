"""Tests für die Aktion einkaufsliste.create_recipe (#59): neues Rezept per Automation / Sprachassistent."""

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.einkaufsliste.const import DOMAIN
from custom_components.einkaufsliste.manager import recipe_photo_key

from .test_einkaufsliste import JPEG, mgr, setup  # noqa: F401 – Fixture


async def _create(hass: HomeAssistant, **data):
    return await hass.services.async_call(DOMAIN, "create_recipe", data, blocking=True, return_response=True)


async def test_create_recipe_by_hand(hass: HomeAssistant, setup) -> None:  # noqa: F811
    m = mgr(hass)
    fisch = next(g for g in m.recipe_groups if g["id"] == "fisch")
    res = await _create(
        hass,
        name="Ofen-Lachs",
        ingredients="400 g Lachs\n500 g Kartoffeln\n1 Zitrone",
        steps="Ofen auf 200 °C vorheizen.\nAlles 20 Minuten backen.",
        servings=2,
        group=fisch["name"].upper(),  # Gruppe per Name, Groß/Klein egal
    )
    r = m.recipe_by_id(res["recipe_id"])
    assert res == {"recipe_id": r["id"], "name": "Ofen-Lachs", "ingredients": 3, "photo": False}
    assert [i["name"] for i in r["items"]] == ["Lachs", "Kartoffeln", "Zitrone"]
    assert r["items"][0]["quantity"] == "400 g"
    assert r["steps"].startswith("Ofen auf 200") and r["servings"] == 2 and r["group"] == "fisch"
    assert r["heat"]  # 🔥 Backofen aus der Zubereitung erkannt

    # Zutaten als YAML-Liste oder mit Komma in einer Zeile (Sprachassistent)
    res = await _create(hass, name="Rührei", ingredients=["3 Eier", "Salz"])
    assert res["ingredients"] == 2
    res = await _create(hass, name="Toast", ingredients="2 Scheiben Toast, 1 Scheibe Käse")
    assert [i["name"] for i in m.recipe_by_id(res["recipe_id"])["items"]] == ["Toast", "Käse"]
    # nur ein Name reicht auch
    res = await _create(hass, name="Überraschung")
    assert res["ingredients"] == 0

    # Fehler: doppelter Name, unbekannte Gruppe, weder Name noch Link
    with pytest.raises(HomeAssistantError, match="gibt es schon"):
        await _create(hass, name="ofen-lachs")
    with pytest.raises(HomeAssistantError, match="Gruppe"):
        await _create(hass, name="Neu", group="Gibtsnicht")
    with pytest.raises(Exception):
        await _create(hass, steps="nur Schritte")
    assert sum(1 for x in m.recipes if x["name"] == "Neu") == 0


async def test_create_recipe_from_link(hass: HomeAssistant, setup, aioclient_mock, monkeypatch) -> None:  # noqa: F811
    from custom_components.einkaufsliste import recipe_import
    monkeypatch.setattr(recipe_import, "_resolve", lambda host, port: ["93.184.216.34"])  # echte Internet-IP
    m = mgr(hass)
    page = """<script type="application/ld+json">{"@type":"Recipe","name":"Pizza","image":"https://img.example.com/pizza.jpg",
      "recipeIngredient":["1 Pizza Salami","200 g Mozzarella"],"recipeInstructions":"Im Ofen backen."}</script>"""
    aioclient_mock.get("https://rezepte.example.com/pizza", text=page)
    aioclient_mock.get("https://img.example.com/pizza.jpg", content=JPEG)
    aioclient_mock.get("https://img.example.com/kein-bild.txt", text="hallo")

    res = await _create(hass, url="https://rezepte.example.com/pizza")
    r = m.recipe_by_id(res["recipe_id"])
    assert res["name"] == "Pizza" and res["ingredients"] == 2 and res["photo"] is True
    assert r["source"] == "https://rezepte.example.com/pizza"
    assert recipe_photo_key(r["id"]) in m.photos

    # eigene Felder gewinnen gegen die Seite; kaputter Bild-Link = Rezept ohne Foto
    res = await _create(hass, url="https://rezepte.example.com/pizza", name="Meine Pizza",
                        ingredients="1 Teig", image="https://img.example.com/kein-bild.txt")
    r = m.recipe_by_id(res["recipe_id"])
    assert r["name"] == "Meine Pizza" and [i["name"] for i in r["items"]] == ["Teig"] and res["photo"] is False
    assert recipe_photo_key(r["id"]) not in m.photos

    # eigener Bild-Link ohne Rezept-Link
    res = await _create(hass, name="Bild-Rezept", image="https://img.example.com/pizza.jpg")
    assert res["photo"] is True

    # Heimnetz-Links werden nie geöffnet
    with pytest.raises(HomeAssistantError):
        await _create(hass, url="http://192.168.1.10/x")
    with pytest.raises(HomeAssistantError, match="http"):
        await _create(hass, url="ftp://rezepte.example.com/pizza")
