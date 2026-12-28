"""Tests für „🛍️ Eingekauft“: Beim Abhaken verschwinden Rezept-Zutaten von der Liste – das Rezept merkt sich den Einkauf."""

from homeassistant.core import HomeAssistant

from .test_einkaufsliste import mgr, setup  # noqa: F401 – Fixture


def _recipe_on_list(m):
    recipe = m.add_recipe("Testsuppe", items=[{"name": "Karotten"}, {"name": "Lauch"}])
    m.apply_recipe(recipe["id"])
    return recipe, [i for i in m.items if i.get("recipe_id") == recipe["id"]]


async def test_bought_recipe_is_remembered(hass: HomeAssistant, setup) -> None:  # noqa: F811
    m = mgr(hass)
    recipe, items = _recipe_on_list(m)
    assert "bought_at" not in recipe
    for item in items:
        m.set_checked(item["id"], True)
    assert not [i for i in m.items if i.get("recipe_id") == recipe["id"]]
    assert recipe["bought_at"]

    m.update_recipe(recipe["id"], name="Suppe")  # Bearbeiten ändert daran nichts
    assert recipe["bought_at"]
    m.update_recipe(recipe["id"], bought=False)  # gekocht
    assert "bought_at" not in recipe


async def test_not_bought(hass: HomeAssistant, setup) -> None:  # noqa: F811
    """Von der Liste genommen oder automatisch aufgeräumt ist nicht eingekauft."""
    m = mgr(hass)
    recipe, _ = _recipe_on_list(m)
    m.unapply_recipe(recipe["id"])
    assert "bought_at" not in recipe
    m.apply_recipe(recipe["id"])
    m.cleanup(force=True)
    assert not [i for i in m.items if i.get("recipe_id") == recipe["id"]]
    assert "bought_at" not in recipe


async def test_cooked_over_websocket(hass: HomeAssistant, setup, hass_ws_client) -> None:  # noqa: F811
    m = mgr(hass)
    recipe, items = _recipe_on_list(m)
    for item in items:
        m.set_checked(item["id"], True)
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id({"type": "einkaufsliste/recipe/update", "recipe_id": recipe["id"], "bought": False})
    assert (await ws.receive_json())["success"]
    assert "bought_at" not in recipe
