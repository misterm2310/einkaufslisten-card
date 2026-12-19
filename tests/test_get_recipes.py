"""Tests für die Aktion einkaufsliste.get_recipes (#60): Rezepte auslesen für Sprachassistent / Tablet-Pop-up."""

import pytest

from homeassistant.core import HomeAssistant

from custom_components.einkaufsliste.const import DOMAIN

from .test_einkaufsliste import JPEG, mgr, setup  # noqa: F401 – Fixture


async def _get(hass: HomeAssistant, **data):
    return await hass.services.async_call(DOMAIN, "get_recipes", data, blocking=True, return_response=True)


async def _create(hass: HomeAssistant, **data):
    return await hass.services.async_call(DOMAIN, "create_recipe", data, blocking=True, return_response=True)


async def test_get_recipes(hass: HomeAssistant, setup, hass_client_no_auth) -> None:  # noqa: F811
    import base64

    m = mgr(hass)
    for r in list(m.recipes):  # Start-Rezepte weg, damit die Zahlen klar sind
        m.recipes.remove(r)
    fisch = next(g for g in m.recipe_groups if g["id"] == "fisch")
    lachs = await _create(
        hass, name="Ofen-Lachs", ingredients="400 g Lachs\n500 g Kartoffeln\nSalz",
        steps="Ofen auf 200 °C vorheizen.\n\nAlles 20 Minuten backen.", servings=2, group=fisch["name"],
    )
    await _create(hass, name="Lachs-Nudeln", ingredients="250 g Nudeln")
    await _create(hass, name="Rührei", ingredients=["3 Eier"])
    await m.async_set_photo(f"rezept#{lachs['recipe_id']}", base64.b64encode(JPEG).decode())
    m.update_recipe(lachs["recipe_id"], plan="week")

    # alle
    res = await _get(hass)
    assert res["count"] == 3 and [r["name"] for r in res["recipes"]] == ["Ofen-Lachs", "Lachs-Nudeln", "Rührei"]

    # genauer Name (Groß/Klein egal) = nur dieses Rezept
    res = await _get(hass, name="ofen-lachs")
    assert res["count"] == 1
    r = res["recipes"][0]
    assert r["name"] == "Ofen-Lachs" and r["servings"] == 2 and r["group"] == fisch["name"] and r["plan"] == "week"
    assert [i["text"] for i in r["ingredients"]] == ["400 g Lachs", "500 g Kartoffeln", "Salz"]
    assert r["ingredients"][0] == {"name": "Lachs", "quantity": "400 g", "note": None, "text": "400 g Lachs"}
    assert r["ingredients_text"] == "400 g Lachs\n500 g Kartoffeln\nSalz"
    assert r["step_list"] == ["Ofen auf 200 °C vorheizen.", "Alles 20 Minuten backen."]
    assert r["steps"].startswith("Ofen auf 200")
    assert r["photo"] is True and r["image"].startswith("/api/einkaufsliste/rezept_foto/") and "authSig=" in r["image"]

    # Teil vom Namen = alle Treffer; „Diese Woche“ = nur geplante
    assert [x["name"] for x in (await _get(hass, name="lachs"))["recipes"]] == ["Ofen-Lachs", "Lachs-Nudeln"]
    assert [x["name"] for x in (await _get(hass, week=True))["recipes"]] == ["Ofen-Lachs"]
    assert (await _get(hass, name="Pizza"))["count"] == 0
    # ohne Foto: kein Link
    ei = (await _get(hass, name="Rührei"))["recipes"][0]
    assert ei["photo"] is False and ei["image"] is None and ei["image_url"] is None

    # 🖼️ Bild-Link: mit Unterschrift kommt das Foto, ohne nicht
    web = await hass_client_no_auth()
    resp = await web.get(r["image"])
    assert resp.status == 200 and resp.headers["Content-Type"] == "image/jpeg"
    assert await resp.read() == JPEG
    assert (await web.get(r["image"].split("?")[0])).status == 401
    # Foto gelöscht -> Link findet nichts mehr
    await m.async_remove_photo(f"rezept#{lachs['recipe_id']}")
    assert (await web.get(r["image"])).status == 404

    # nichts wurde geändert
    assert len(m.recipes) == 3


async def test_get_recipes_in_services_yaml() -> None:
    """Die Aktion steht in services.yaml und in allen Übersetzungen."""
    import json
    from pathlib import Path

    base = Path(__file__).parent.parent / "custom_components" / "einkaufsliste"
    assert "\nget_recipes:" in (base / "services.yaml").read_text(encoding="utf-8")
    for f in ("strings.json", "translations/de.json", "translations/en.json"):
        svc = json.loads((base / f).read_text(encoding="utf-8"))["services"]["get_recipes"]
        assert set(svc["fields"]) == {"name", "week"}, f


@pytest.mark.parametrize("bad", ["../x", "a" * 70])
async def test_recipe_photo_bad_id(hass: HomeAssistant, setup, hass_client, bad) -> None:  # noqa: F811
    client = await hass_client()
    assert (await client.get(f"/api/einkaufsliste/rezept_foto/{bad}")).status == 404
