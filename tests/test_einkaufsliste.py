"""Tests für die Einkaufsliste (echtes Home Assistant im Testmodus)."""

from datetime import datetime, timedelta
from unittest.mock import patch

import asyncio
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.einkaufsliste.const import DOMAIN, SIGNAL_UPDATED

TZ = "Europe/Berlin"


@pytest.fixture
async def setup(hass: HomeAssistant):
    await hass.config.async_set_time_zone(TZ)
    assert await async_setup_component(hass, "http", {})
    hass.config.components.update({"frontend", "lovelace"})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Einkaufsliste",
        options={"cleanup_weekday": 6, "cleanup_time": "03:00:00", "min_age_days": 7},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.einkaufsliste.frontend.add_extra_js_url") as js:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert js.called
    return entry


def mgr(hass):
    return hass.data[DOMAIN]["manager"]


def tz():
    return dt_util.get_time_zone(TZ)



async def _setup_shopping_list(hass: HomeAssistant) -> None:
    """🛒 Eingebaute HA-Einkaufsliste einrichten. Ihre Web-Adresse (register_view) wird abgeschaltet: Ist der Test-Webserver schon
    gestartet, ist der Router „eingefroren“ und die Einrichtung schlug je nach Zeitpunkt fehl. Die Tests brauchen nur die To-do-Liste."""
    import os
    from unittest.mock import patch
    path = hass.config.path(".shopping_list.json")
    if os.path.exists(path):  # Reste aus früheren Testläufen weg
        os.remove(path)
    sl = MockConfigEntry(domain="shopping_list")
    sl.add_to_hass(hass)
    with patch.object(hass.http, "register_view"):
        ok = await hass.config_entries.async_setup(sl.entry_id)
        await hass.async_block_till_done()
    assert ok, f"HA-Einkaufsliste startet nicht: Zustand={sl.state}, Grund={sl.reason}"

async def test_defaults(hass, setup):
    m = mgr(hass)
    assert [s["name"] for s in m.stores][:3] == ["Netto", "Aldi", "Lidl"]
    assert any(c["name"] == "TK-Ware" for c in m.categories)
    assert hass.states.get("sensor.einkaufsliste_offene_artikel").state == "0"


async def test_websocket_flow_with_user_name(hass, setup, hass_ws_client, hass_admin_user):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.find_store("aldi")

    await client.send_json({"id": 1, "type": "einkaufsliste/subscribe"})
    assert (await client.receive_json())["success"]
    first = await client.receive_json()
    assert first["event"]["items"] == [] and first["event"]["recipes"] == []

    await client.send_json(
        {
            "id": 2,
            "type": "einkaufsliste/item/add",
            "name": "Milch",
            "store_id": aldi,
            "quantity": "2",
            "note": "Bio",
            "for_whom": "Oma",
        }
    )
    res = await client.receive_json()
    while res["type"] == "event":  # ⏱️ Pakete an die Karte werden gebündelt und kommen leicht verzögert
        res = await client.receive_json()
    assert res["success"], res
    item = res["result"]
    assert item["added_by"] == hass_admin_user.name
    assert item["note"] == "Bio" and item["for_whom"] == "Oma"
    await hass.async_block_till_done()
    state = hass.states.get("sensor.einkaufsliste_offene_artikel")
    assert state.state == "1"
    assert state.attributes["pro_geschaeft"]["Aldi"] == 1
    assert state.attributes["artikel"][0]["fuer"] == "Oma"

    await client.send_json({"id": 4, "type": "einkaufsliste/item/toggle", "item_id": item["id"]})
    res = await client.receive_json()
    while res["type"] == "event":
        res = await client.receive_json()
    assert res["result"]["checked"] is True

    await client.send_json({"id": 5, "type": "einkaufsliste/item/add", "name": "  "})
    res = await client.receive_json()
    while res["type"] == "event":
        res = await client.receive_json()
    assert not res["success"] and res["error"]["code"] == "invalid"


async def test_person_name_is_used(hass, setup, hass_admin_user):
    hass.states.async_set(
        "person.anna", "home", {"user_id": hass_admin_user.id, "friendly_name": "Anna"}
    )
    await hass.services.async_call(
        DOMAIN, "add_item", {"name": "Brot"}, blocking=True, context=Context(user_id=hass_admin_user.id)
    )
    assert mgr(hass).items[0]["added_by"] == "Anna"


async def test_duplicates_only_with_different_note_person_or_store(hass, setup):
    m = mgr(hass)
    netto, aldi = m.find_store("Netto"), m.find_store("Aldi")
    a = m.add_item("Käse", store_id=netto, added_by="Anna")
    same = m.add_item("käse", store_id=netto, added_by="Ben")
    assert same is a and len(m.items) == 1
    m.add_item("Käse", store_id=aldi)  # anderes Geschäft -> erlaubt
    m.add_item("Käse", store_id=netto, note="gerieben")
    m.add_item("Käse", store_id=netto, for_whom="Oma")
    assert len(m.items) == 4
    with pytest.raises(ValueError):
        m.update_item(m.items[1]["id"], store_id=netto)  # würde Duplikat ergeben
    m.update_item(m.items[1]["id"], store_id=None)  # "Egal wo" ist wieder ein eigener Ort
    assert len(m.items) == 4


async def test_readd_always_takes_new_name(hass, setup, freezer):
    m = mgr(hass)
    item = m.add_item("Butter", added_by="Anna")
    m.set_checked(item["id"], True, "Ben")
    assert item["checked_by"] == "Ben"
    freezer.tick(timedelta(seconds=10))
    m.set_checked(item["id"], False, "Ben")  # auch kurz danach: neuer Name
    assert item["added_by"] == "Ben" and not item["checked"]
    m.set_checked(item["id"], True, "Ben")
    again = m.add_item("Butter", added_by="Clara")
    assert again is item and item["added_by"] == "Clara" and not item["checked"]


async def test_cleanup_checks_instead_of_deleting(hass, setup, freezer):
    """Di eingetragen -> erster So bleibt offen, zweiter So wird abgehakt."""
    m = mgr(hass)
    freezer.move_to(datetime(2026, 9, 22, 18, 0, tzinfo=tz()))  # Dienstag
    nudeln = m.add_item("Nudeln")
    m.cleanup(reference=datetime(2026, 9, 27, 3, 0, tzinfo=tz()), scheduled=True)
    assert not nudeln["checked"]
    freezer.move_to(datetime(2026, 9, 27, 10, 0, tzinfo=tz()))
    zahnpasta = m.add_item("Zahnpasta")
    m.cleanup(reference=datetime(2026, 10, 4, 3, 0, tzinfo=tz()), scheduled=True)
    assert nudeln["checked"] and zahnpasta["checked"]
    assert nudeln["checked_by"] is None
    assert len(m.items) == 2  # nichts gelöscht


async def test_scheduler_fires_on_sunday(hass, setup, freezer):
    m = mgr(hass)
    freezer.move_to(datetime(2026, 9, 22, 18, 0, tzinfo=tz()))
    # Zeitplan neu starten, damit er von der eingefrorenen Zeit ausgeht (nicht vom echten Datum)
    m.async_stop()
    m.async_start_scheduler()
    item = m.add_item("Nudeln")
    events = []
    hass.bus.async_listen("einkaufsliste_cleanup", lambda e: events.append(e))
    for target, expected in (
        (datetime(2026, 9, 27, 3, 0, tzinfo=tz()), 0),
        (datetime(2026, 10, 4, 3, 0, tzinfo=tz()), 1),
    ):
        freezer.move_to(target)
        async_fire_time_changed(hass, target)
        await hass.async_block_till_done()
        assert events[-1].data["checked"] == expected
    assert item["checked"] and len(m.items) == 1


async def test_recipes(hass, setup, hass_ws_client, hass_admin_user):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    tk = m.find_category("TK-Ware")
    m.add_item("Spinat", store_id=m.find_store("Aldi"), category_id=tk)  # Verlauf merken
    spinat = m.items[0]
    m.set_checked(spinat["id"], True)

    await client.send_json(
        {
            "id": 1,
            "type": "einkaufsliste/recipe/add",
            "name": "Freitags Fisch",
            "icon": "fish",
            "items": [
                {"name": "Fertig-Salat", "for_whom": "Ben"},
                {"name": "Fischstäbchen", "quantity": "2x", "category_id": tk},
                {"name": "Spinat"},
                {"name": " "},
            ],
        }
    )
    res = await client.receive_json()
    assert res["success"], res
    recipe = res["result"]
    assert recipe["icon"] == "mdi:fish" and len(recipe["items"]) == 3

    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/apply", "recipe_id": recipe["id"]})
    res = await client.receive_json()
    assert res["success"], res
    assert res["result"] == {"added": 3, "already": 0}
    # Rezept-Zutaten kommen ZUSÄTZLICH: normaler Spinat bleibt, Rezept-Spinat ist neu
    assert len(m.items) == 4
    assert spinat["checked"] and spinat["recipe_id"] is None
    rezept_spinat = next(i for i in m.items if i["name"] == "Spinat" and i["recipe_id"])
    assert not rezept_spinat["checked"] and rezept_spinat["category_id"] == tk  # aus dem Verlauf
    salat = m.find_item("Fertig-Salat")
    assert salat["for_whom"] == "Ben" and salat["added_by"] == hass_admin_user.name

    # normaler Mozzarella + Rezept-Mozzarella = zwei Einträge
    m.add_item("Mozzarella")
    await client.send_json(
        {"id": 3, "type": "einkaufsliste/recipe/update", "recipe_id": recipe["id"],
         "items": recipe["items"] + [{"name": "Mozzarella"}]}
    )
    r3 = await client.receive_json(); assert r3["success"], r3

    # nochmal anwenden -> keine Duplikate, nur der neue Mozzarella kommt dazu
    await client.send_json({"id": 4, "type": "einkaufsliste/recipe/apply", "recipe_id": recipe["id"]})
    res = await client.receive_json()
    assert res["result"] == {"added": 1, "already": 3}
    mozz = [i for i in m.items if i["name"] == "Mozzarella"]
    assert len(mozz) == 2 and {bool(i["recipe_id"]) for i in mozz} == {True, False}
    assert len(m.items) == 6

    # Rezept-Zutat abhaken -> verschwindet ganz, normaler Mozzarella bleibt
    rm = next(i for i in mozz if i["recipe_id"])
    normal = next(i for i in mozz if not i["recipe_id"])
    m.set_checked(rm["id"], True)
    assert rm not in m.items and len(m.items) == 5
    m.set_checked(normal["id"], True)
    assert normal in m.items and normal["checked"]

    # doppelte Zutat im Rezept -> Fehler
    await client.send_json(
        {"id": 6, "type": "einkaufsliste/recipe/update", "recipe_id": recipe["id"],
         "items": [{"name": "A"}, {"name": "a"}]}
    )
    assert not (await client.receive_json())["success"]

    # per Aktion: alles abhaken -> Rezept-Zutaten weg, normale bleiben abgehakt
    for i in list(m.items):
        m.set_checked(i["id"], True)
    assert all(not i["recipe_id"] for i in m.items)
    assert sorted(i["name"] for i in m.items) == ["Mozzarella", "Spinat"]
    res = await hass.services.async_call(
        DOMAIN, "add_recipe", {"name": "freitags fisch"}, blocking=True, return_response=True
    )
    assert res["added"] == 4 and len(m.items) == 6

    # automatisches Aufräumen: Rezept-Zutaten verschwinden, normale werden abgehakt
    m.add_item("Brot")
    m.cleanup(force=True)
    assert sorted(i["name"] for i in m.items) == ["Brot", "Mozzarella", "Spinat"]
    assert all(i["checked"] for i in m.items)

    m.apply_recipe(recipe["id"])
    # Rezept löschen: offene Rezept-Einträge werden normale Artikel, wenn es sie nicht
    # schon normal gibt (Mozzarella + Spinat gibt es normal -> Rezept-Doppel fliegen raus)
    await client.send_json({"id": 7, "type": "einkaufsliste/recipe/remove", "recipe_id": recipe["id"]})
    assert (await client.receive_json())["success"]
    assert all(i["recipe_id"] is None for i in m.items)
    assert sorted(i["name"] for i in m.items) == ["Brot", "Fertig-Salat", "Fischstäbchen", "Mozzarella", "Spinat"]


async def test_services(hass, setup):
    m = mgr(hass)
    res = await hass.services.async_call(
        DOMAIN,
        "add_item",
        {"name": "Pizza", "store": "netto", "category": "tk-ware", "added_by": "Oma", "for_whom": "Ben"},
        blocking=True,
        return_response=True,
    )
    assert res["item"]["added_by"] == "Oma" and res["item"]["for_whom"] == "Ben"
    pizza = m.items[0]
    m.remove_item(pizza["id"])
    await hass.services.async_call(DOMAIN, "add_item", {"name": "pizza"}, blocking=True)
    assert m.store_by_id(m.items[0]["store_id"])["name"] == "Netto"  # aus dem Verlauf

    await hass.services.async_call(DOMAIN, "check_item", {"name": "Pizza"}, blocking=True)
    assert m.items[0]["checked"]

    m.add_item("X")
    res = await hass.services.async_call(
        DOMAIN, "cleanup", {"force": True}, blocking=True, return_response=True
    )
    assert res["checked"] == 1 and len(m.items) == 2

    await hass.services.async_call(DOMAIN, "remove_item", {"name": "X"}, blocking=True)
    assert len(m.items) == 1

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN, "add_item", {"name": "Y", "store": "Gibtsnicht"}, blocking=True
        )


async def test_groups_and_icons(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    await client.send_json(
        {"id": 1, "type": "einkaufsliste/group/add", "kind": "categories", "name": "Tierbedarf", "icon": "dog"}
    )
    res = await client.receive_json()
    assert res["success"] and res["result"]["icon"] == "mdi:dog"
    await client.send_json(
        {"id": 2, "type": "einkaufsliste/group/add", "kind": "stores", "name": "Kaufland", "color": "#ff0000"}
    )
    new_id = (await client.receive_json())["result"]["id"]
    item = m.add_item("Reis", store_id=new_id)
    ids = [s["id"] for s in m.stores]
    await client.send_json(
        {"id": 3, "type": "einkaufsliste/group/reorder", "kind": "stores", "ids": [new_id] + ids[:-1]}
    )
    assert (await client.receive_json())["success"]
    assert m.stores[0]["name"] == "Kaufland"
    await client.send_json(
        {"id": 4, "type": "einkaufsliste/group/remove", "kind": "stores", "group_id": new_id}
    )
    assert (await client.receive_json())["success"]
    assert item["store_id"] is None


async def test_persistence_and_unload(hass, setup, hass_storage):
    m = mgr(hass)
    m.add_item("Kaffee")
    m.add_recipe("Frühstück", [{"name": "Brötchen"}])
    assert await hass.config_entries.async_unload(setup.entry_id)
    data = hass_storage["einkaufsliste.data"]["data"]
    assert data["items"][0]["name"] == "Kaffee"
    assert data["recipes"][0]["name"] == "Frühstück"


async def test_old_data_is_upgraded(hass, hass_storage):
    await hass.config.async_set_time_zone(TZ)
    hass_storage["einkaufsliste.data"] = {
        "version": 1,
        "key": "einkaufsliste.data",
        "data": {
            "stores": [], "categories": [], "history": {}, "last_cleanup": dt_util.utcnow().isoformat(),
            "items": [{"id": "a", "name": "Alt", "store_id": None, "category_id": None, "quantity": None,
                       "note": None, "checked": False, "added_by": None, "added_at": dt_util.utcnow().isoformat(),
                       "checked_by": None, "checked_at": None}],
        },
    }
    assert await async_setup_component(hass, "http", {})
    hass.config.components.update({"frontend", "lovelace"})
    entry = MockConfigEntry(domain=DOMAIN, options={"cleanup_weekday": 6, "cleanup_time": "03:00:00", "min_age_days": 7, "only_checked": True})
    entry.add_to_hass(hass)
    with patch("custom_components.einkaufsliste.frontend.add_extra_js_url"):
        assert await hass.config_entries.async_setup(entry.entry_id)
    item = mgr(hass).items[0]
    assert item["for_whom"] is None and item["recipe_id"] is None
    assert mgr(hass).as_dict()["recipes"] == []


async def test_config_flow(hass):
    await hass.config.async_set_time_zone(TZ)
    hass.config.components.update({"frontend", "http", "websocket_api", "lovelace"})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "form"
    with patch("custom_components.einkaufsliste.async_setup", return_value=True), patch(
        "custom_components.einkaufsliste.async_setup_entry", return_value=True
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry"
    assert result["options"] == {"sidebar": False}  # 🧹 Aufräumen stellt man jetzt in der Karte ein


async def test_card_is_registered_as_resource(hass, hass_storage):
    """Die Karte trägt sich selbst als Dashboard-Ressource ein (und passt alte an)."""
    await hass.config.async_set_time_zone(TZ)
    hass_storage["lovelace_resources"] = {
        "version": 1,
        "key": "lovelace_resources",
        "data": {"items": [{"id": "handmade", "type": "module", "url": "/einkaufsliste_files/einkaufsliste-card.js"}]},
    }
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "lovelace", {})
    hass.config.components.add("frontend")
    entry = MockConfigEntry(domain=DOMAIN, options={"cleanup_weekday": 6, "cleanup_time": "03:00:00", "min_age_days": 7})
    entry.add_to_hass(hass)
    with patch("custom_components.einkaufsliste.frontend.add_extra_js_url") as js:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert not js.called
    from homeassistant.components.lovelace.const import LOVELACE_DATA
    from custom_components.einkaufsliste.const import VERSION

    items = hass.data[LOVELACE_DATA].resources.async_items()
    urls = [i["url"] for i in items if "einkaufsliste" in i["url"]]
    assert urls == [f"/einkaufsliste_files/einkaufsliste-card.js?v={VERSION}"]  # kein Doppel


async def test_sidebar_panel_is_an_option(hass):
    """📌 Seitenleiste: standardmäßig aus, per Option an, beim Ausschalten wieder weg."""
    from homeassistant.components import frontend

    await hass.config.async_set_time_zone(TZ)
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "lovelace", {})
    hass.config.components.add("frontend")
    entry = MockConfigEntry(domain=DOMAIN, options={"cleanup_weekday": 6, "cleanup_time": "03:00:00", "min_age_days": 7})
    entry.add_to_hass(hass)
    with patch("custom_components.einkaufsliste.frontend.add_extra_js_url"):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        panels = lambda: hass.data.get(frontend.DATA_PANELS, {})  # noqa: E731
        assert "einkaufsliste" not in panels()  # Standard: kein Eintrag

        hass.config_entries.async_update_entry(entry, options={**entry.options, "sidebar": True})
        await hass.async_block_till_done()
        panel = panels()["einkaufsliste"]
        assert panel.sidebar_title == "Einkaufsliste" and panel.sidebar_icon == "mdi:cart"
        assert panel.require_admin is False
        assert panel.config["_panel_custom"]["module_url"].startswith("/einkaufsliste_files/einkaufsliste-panel.js")
        assert panel.config["card_url"].startswith("/einkaufsliste_files/einkaufsliste-card.js")

        hass.config_entries.async_update_entry(entry, options={**entry.options, "sidebar": False})
        await hass.async_block_till_done()
        assert "einkaufsliste" not in panels()


async def test_step_photos_move_with_steps(hass, setup, hass_ws_client):
    """↕️ Schritte verschieben/löschen: die Schritt-Fotos wandern mit, Fotos gelöschter Schritte verschwinden."""
    import base64

    m = mgr(hass)
    r = m.add_recipe("Nudeln", [{"name": "Nudeln"}], steps="Wasser kochen\nNudeln rein\nAbgießen")
    rid = r["id"]
    for n in (0, 2):
        await m.async_set_photo(f"rezept#{rid}#s{n}", base64.b64encode(JPEG).decode())
    id0 = m.photos[f"rezept#{rid}#s0".lower()]["id"]
    id2 = m.photos[f"rezept#{rid}#s2".lower()]["id"]
    client = await hass_ws_client(hass)
    # neue Reihenfolge: Abgießen(alt 2), Wasser kochen(alt 0), neuer Schritt; „Nudeln rein“ (alt 1) fliegt raus
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/update", "recipe_id": rid,
                            "steps": "Abgießen\nWasser kochen\nSoße rühren", "step_map": [2, 0, None]})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert m.photos[f"rezept#{rid}#s0".lower()]["id"] == id2
    assert m.photos[f"rezept#{rid}#s1".lower()]["id"] == id0
    assert f"rezept#{rid}#s2".lower() not in m.photos
    # Schritt gelöscht: sein Foto geht mit
    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/update", "recipe_id": rid,
                            "steps": "Wasser kochen", "step_map": [1]})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert list(k for k in m.photos if k.startswith(f"rezept#{rid}#s".lower())) == [f"rezept#{rid}#s0".lower()]
    assert m.photos[f"rezept#{rid}#s0".lower()]["id"] == id0
    assert not m._photo_path(id2).exists()
    # ohne step_map bleibt alles beim Alten
    await client.send_json({"id": 3, "type": "einkaufsliste/recipe/update", "recipe_id": rid, "steps": "Wasser sieden"})
    assert (await client.receive_json())["success"]
    assert m.photos[f"rezept#{rid}#s0".lower()]["id"] == id0


async def test_favorites_add_all(hass, setup, hass_ws_client):
    """⭐ Favoriten markieren, Knopf setzt alle auf die Liste (nichts doppelt), Umbenennen zieht mit."""
    m = mgr(hass)
    client = await hass_ws_client(hass)
    m.add_item("Milch", quantity="2 L")
    m.add_item("Brot")
    m.add_item("Eier", quantity="10x")
    for n in m.items:  # alles erledigt – die Produkte bleiben im Gedächtnis
        m.set_checked(n["id"], True, None)
    for i, name in enumerate(["Milch", "Brot"], start=1):
        await client.send_json({"id": i, "type": "einkaufsliste/favorite/set", "name": name, "value": True})
        assert (await client.receive_json())["success"]
    await client.send_json({"id": 5, "type": "einkaufsliste/favorite/set", "name": "Gibt es nicht", "value": True})
    assert not (await client.receive_json())["success"]
    assert sorted(m.as_dict()["favorites"]) == ["brot", "milch"]
    m.add_item("Brot")  # steht schon offen drauf
    await client.send_json({"id": 6, "type": "einkaufsliste/favorites/add"})
    res = await client.receive_json()
    assert res["success"] and res["result"]["added"] == ["Milch"] and res["result"]["skipped"] == 1
    open_ = {i["name"]: i for i in m.items if not i["checked"]}
    assert set(open_) == {"Milch", "Brot"} and open_["Milch"]["quantity"] == "2 L"  # Menge wie zuletzt
    # zweimal drücken: nichts doppelt
    await client.send_json({"id": 7, "type": "einkaufsliste/favorites/add"})
    res = await client.receive_json()
    assert res["result"]["added"] == [] and res["result"]["skipped"] == 2
    # Umbenennen im Katalog: der Favorit zieht mit
    m.update_product("milch", name="H-Milch")
    assert "h-milch" in m.as_dict()["favorites"] and "milch" not in m.as_dict()["favorites"]
    # loslassen
    await client.send_json({"id": 8, "type": "einkaufsliste/favorite/set", "name": "H-Milch", "value": False})
    assert (await client.receive_json())["success"]
    assert "h-milch" not in m.as_dict()["favorites"]


async def test_loyalty_cards(hass, setup, hass_ws_client, hass_admin_user):
    """💳 Kundenkarten: Schalter standardmäßig aus; „für alle“ oder nur für mich; Codes nie in der großen Antwort."""
    m = mgr(hass)
    client = await hass_ws_client(hass)
    assert m.as_dict()["settings"]["cards_on"] is False
    await client.send_json({"id": 1, "type": "einkaufsliste/cards/enable", "on": True})
    assert (await client.receive_json())["success"] and m.as_dict()["settings"]["cards_on"] is True
    await client.send_json({"id": 2, "type": "einkaufsliste/card/add", "name": "Payback", "code": "1234567890123", "fmt": "ean13", "shared": True})
    res = await client.receive_json()
    assert res["success"] and res["result"]["shared"] is True
    shared_id = res["result"]["id"]
    await client.send_json({"id": 3, "type": "einkaufsliste/card/add", "name": "dm", "code": "https://x.example/abc", "fmt": "qr", "shared": False, "color": "#ff0000"})
    res = await client.receive_json()
    assert res["success"] and res["result"]["shared"] is False
    mine_id = res["result"]["id"]
    # gleicher Name nochmal: Fehler; leerer Code: Fehler
    await client.send_json({"id": 4, "type": "einkaufsliste/card/add", "name": "payback", "code": "1", "shared": True})
    assert not (await client.receive_json())["success"]
    await client.send_json({"id": 5, "type": "einkaufsliste/card/add", "name": "Rewe", "code": "  ", "shared": True})
    assert not (await client.receive_json())["success"]
    await client.send_json({"id": 6, "type": "einkaufsliste/cards/list"})
    res = await client.receive_json()
    assert [c["name"] for c in res["result"]] == ["dm", "Payback"]  # erst eigene, dann „für alle“
    # die große Daten-Antwort enthält KEINE Codes
    assert "1234567890123" not in str(m.as_dict()) and "x.example" not in str(m.as_dict())
    # ein anderer Benutzer sieht nur die geteilten
    assert [c["name"] for c in m.cards_for("anderer-benutzer")] == ["Payback"]
    with pytest.raises(ValueError):
        m.update_card(mine_id, "anderer-benutzer", name="Hack")
    with pytest.raises(ValueError):
        m.remove_card(mine_id, "anderer-benutzer")
    # ändern + löschen
    await client.send_json({"id": 7, "type": "einkaufsliste/card/update", "card_id": shared_id, "code": "999"})
    assert (await client.receive_json())["result"]["code"] == "999"
    await client.send_json({"id": 8, "type": "einkaufsliste/card/remove", "card_id": mine_id})
    assert (await client.receive_json())["success"]
    assert [c["name"] for c in m.cards_for(hass_admin_user.id)] == ["Payback"]


async def test_loyalty_card_photo(hass, setup, hass_ws_client, hass_admin_user):
    """💳 Kartenfoto: geht auch ohne Code, bleibt privat, nur echtes JPEG, nicht in der großen Antwort, Aztec als Format."""
    import base64

    m = mgr(hass)
    client = await hass_ws_client(hass)
    jpeg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"x" * 200).decode()
    # Foto statt Code geht; Format „aztec“ wird gemerkt
    await client.send_json({"id": 1, "type": "einkaufsliste/card/add", "name": "Penny", "code": "", "photo": jpeg, "shared": False})
    res = await client.receive_json()
    assert res["success"] and res["result"]["has_photo"] is True and "photo" not in res["result"]
    cid = res["result"]["id"]
    await client.send_json({"id": 2, "type": "einkaufsliste/card/add", "name": "Aztec", "code": "ABC123", "fmt": "aztec", "shared": True})
    res = await client.receive_json()
    assert res["success"] and res["result"]["fmt"] == "aztec" and res["result"]["has_photo"] is False
    # weder Code noch Foto: Fehler; kein JPEG: Fehler
    await client.send_json({"id": 3, "type": "einkaufsliste/card/add", "name": "Leer", "code": "", "shared": True})
    assert not (await client.receive_json())["success"]
    await client.send_json({"id": 4, "type": "einkaufsliste/card/add", "name": "Kaputt", "code": "1", "photo": base64.b64encode(b"GIF89a....").decode(), "shared": True})
    assert not (await client.receive_json())["success"]
    # Foto holen: der Besitzer ja, ein anderer Benutzer nicht; in der großen Antwort steht es nicht
    await client.send_json({"id": 5, "type": "einkaufsliste/card/photo", "card_id": cid})
    res = await client.receive_json()
    assert res["success"] and res["result"]["photo"] == jpeg
    with pytest.raises(ValueError):
        m.card_photo(cid, "anderer-benutzer")
    assert jpeg not in str(m.as_dict())
    # Foto wieder löschen: ohne Code ist die Karte dann ungültig, mit Code geht es
    await client.send_json({"id": 6, "type": "einkaufsliste/card/update", "card_id": cid, "photo": ""})
    assert not (await client.receive_json())["success"]
    await client.send_json({"id": 7, "type": "einkaufsliste/card/update", "card_id": cid, "photo": "", "code": "42"})
    res = await client.receive_json()
    assert res["success"] and res["result"]["has_photo"] is False


async def test_persons(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/group/add", "kind": "persons", "name": "Oma"})
    res = await client.receive_json()
    assert res["success"] and res["result"]["name"] == "Oma"
    oma = res["result"]["id"]
    await client.send_json({"id": 2, "type": "einkaufsliste/group/add", "kind": "persons", "name": "oma"})
    assert not (await client.receive_json())["success"]
    item = m.add_item("Kekse", for_whom="Oma")
    m.add_recipe("Kaffeeklatsch", [{"name": "Kuchen", "for_whom": "Oma"}])
    await client.send_json(
        {"id": 3, "type": "einkaufsliste/group/update", "kind": "persons", "group_id": oma, "name": "Omi"}
    )
    assert (await client.receive_json())["success"]
    assert item["for_whom"] == "Omi" and m.recipes[0]["items"][0]["for_whom"] == "Omi"
    await client.send_json({"id": 4, "type": "einkaufsliste/group/remove", "kind": "persons", "group_id": oma})
    assert (await client.receive_json())["success"]
    assert m.persons == [] and item["for_whom"] == "Omi"
    assert m.as_dict()["persons"] == []


async def test_persons_seeded_from_old_data(hass, hass_storage):
    await hass.config.async_set_time_zone(TZ)
    now = dt_util.utcnow().isoformat()
    hass_storage["einkaufsliste.data"] = {
        "version": 1,
        "key": "einkaufsliste.data",
        "data": {
            "stores": [], "categories": [], "history": {}, "last_cleanup": now,
            "recipes": [{"id": "r", "name": "R", "icon": "mdi:x", "items": [{"name": "A", "for_whom": "Ben"}]}],
            "items": [{"id": "a", "name": "Alt", "store_id": None, "category_id": None, "quantity": None,
                       "note": None, "for_whom": "Oma", "recipe_id": None, "checked": False, "added_by": None,
                       "added_at": now, "checked_by": None, "checked_at": None}],
        },
    }
    assert await async_setup_component(hass, "http", {})
    hass.config.components.update({"frontend", "lovelace"})
    entry = MockConfigEntry(domain=DOMAIN, options={"cleanup_weekday": 6, "cleanup_time": "03:00:00", "min_age_days": 7})
    entry.add_to_hass(hass)
    with patch("custom_components.einkaufsliste.frontend.add_extra_js_url"):
        assert await hass.config_entries.async_setup(entry.entry_id)
    assert [p["name"] for p in mgr(hass).persons] == ["Oma", "Ben"]


JPEG = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffd9")


async def test_photos(hass, setup, hass_ws_client):
    import base64

    client = await hass_ws_client(hass)
    m = mgr(hass)
    item = m.add_item("Nudeln")
    data = "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()
    await client.send_json({"id": 1, "type": "einkaufsliste/photo/set", "name": "Nudeln", "data": data})
    res = await client.receive_json()
    assert res["success"], res
    assert "nudeln" in m.as_dict()["photos"]
    await client.send_json({"id": 2, "type": "einkaufsliste/photo/get", "name": "nudeln"})
    res = await client.receive_json()
    assert res["result"]["data"].startswith("data:image/jpeg;base64,")

    # kein Bild -> Fehler
    await client.send_json({"id": 3, "type": "einkaufsliste/photo/set", "name": "Nudeln", "data": base64.b64encode(b"hallo").decode()})
    assert not (await client.receive_json())["success"]

    # Foto bleibt beim Produkt: abhaken + wieder rein
    m.set_checked(item["id"], True)
    m.set_checked(item["id"], False)
    assert "nudeln" in m.photos

    # Umbenennen nimmt das Foto mit
    m.update_item(item["id"], name="Spaghetti")
    assert "spaghetti" in m.photos and "nudeln" not in m.photos
    photo_file = m._photo_path(m.photos["spaghetti"]["id"])
    assert photo_file.exists()

    # Ganz löschen -> Foto weg
    m.remove_item(item["id"])
    await hass.async_block_till_done()
    assert "spaghetti" not in m.photos and not photo_file.exists()


async def test_photo_kept_for_recipe(hass, setup):
    import base64

    m = mgr(hass)
    item = m.add_item("Mozzarella")
    m.add_recipe("Pizza", [{"name": "Mozzarella"}])
    await m.async_set_photo("Mozzarella", base64.b64encode(JPEG).decode())
    m.remove_item(item["id"])
    await hass.async_block_till_done()
    assert "mozzarella" in m.photos  # Rezept braucht es noch


async def test_names_are_tidied(hass, setup):
    m = mgr(hass)
    assert m.add_item("  milch   ")["name"] == "Milch"
    assert m.add_item("h-milch")["name"] == "H-Milch"
    assert m.add_item("iPhone Kabel")["name"] == "iPhone Kabel"
    assert m.add_item("MILCH") is m.items[0]  # gleicher Artikel, keine Dopplung
    r = m.add_recipe("freitags   fisch", [{"name": "fischstäbchen"}])
    assert r["name"] == "Freitags fisch" and r["items"][0]["name"] == "Fischstäbchen"
    assert m.add_group("stores", "kaufland")["name"] == "Kaufland"


async def test_category_guessing(hass, setup):
    from custom_components.einkaufsliste.categories import guess_category

    m = mgr(hass)
    cat = lambda n: (m.category_by_id(guess_category(n, m.categories)) or {}).get("name")
    assert cat("Joghurt") == "Kühlregal & Milch"
    assert cat("Pizza Salami") == "TK-Ware"
    assert cat("Vollmilch") == "Kühlregal & Milch"
    assert cat("Milchschokolade") == "Süßes & Snacks"
    assert cat("Reis") == "Vorrat & Konserven"
    assert cat("Eis") == "TK-Ware"
    assert cat("Eier") == "Kühlregal & Milch"
    assert cat("Weißwein") == "Getränke"
    assert cat("WC-Reiniger") == "Haushalt"
    assert cat("Bananen") == "Obst & Gemüse"
    assert cat("Irgendwas Komisches") is None
    hints = m.as_dict()["category_hints"]
    assert any("joghurt" in h["words"] for h in hints)
    # Aktion ohne Kategorie -> geraten
    await hass.services.async_call(DOMAIN, "add_item", {"name": "Toastbrot"}, blocking=True)
    assert m.category_by_id(m.items[0]["category_id"])["name"] == "Backwaren"


async def test_store_hours(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    week = [["08:00", "20:00"]] * 6 + [None]
    await client.send_json({"id": 1, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "hours": week})
    assert (await client.receive_json())["success"]
    assert m.store_by_id(aldi)["hours"][0] == [["08:00", "20:00"]] and m.store_by_id(aldi)["hours"][6] is None
    split = [[["14:00", "18:00"], ["08:00", "12:00"]]] + [None] * 6  # mehrere Zeitfenster, wird sortiert
    await client.send_json({"id": 2, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "hours": split})
    assert (await client.receive_json())["success"]
    assert m.store_by_id(aldi)["hours"][0] == [["08:00", "12:00"], ["14:00", "18:00"]]
    overlap = [[["08:00", "12:00"], ["11:00", "18:00"]]] + [None] * 6
    await client.send_json({"id": 3, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "hours": overlap})
    assert not (await client.receive_json())["success"]
    bad = [["20:00", "08:00"]] + [None] * 6
    await client.send_json({"id": 4, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "hours": bad})
    assert not (await client.receive_json())["success"]
    await client.send_json({"id": 5, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "hours": [None] * 7})
    r = await client.receive_json()
    assert r["success"] and m.store_by_id(aldi)["hours"] is None, r


async def test_store_flyer(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    n = 0
    async def upd(url):
        nonlocal n
        n += 1
        await client.send_json({"id": n, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "flyer": url})
        return (await client.receive_json())["success"]
    assert await upd("https://www.kaufda.de/Geschaefte/Bofrost")
    assert m.store_by_id(aldi)["flyer"] == "https://www.kaufda.de/Geschaefte/Bofrost"
    assert not await upd("javascript:alert(1)")
    assert not await upd("ftp://x.de/a")
    assert not await upd("https://a.de/ b")
    assert m.store_by_id(aldi)["flyer"] == "https://www.kaufda.de/Geschaefte/Bofrost"
    assert await upd("") and m.store_by_id(aldi)["flyer"] is None


async def test_store_profile(hass, setup, hass_ws_client):
    """ℹ️ Steckbrief: Adresse, Telefon, Webseite, Tipps (Idee 621)."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    n = 0
    async def upd(**f):
        nonlocal n
        n += 1
        await client.send_json({"id": n, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, **f})
        return (await client.receive_json())["success"]
    assert await upd(address="  Hauptstr. 1,\n 48565  Steinfurt ", phone="+49 (2552) 12-34/5", website="https://www.aldi-nord.de", tips="Parkplatz hinten\r\n\n  ist frei ")
    st = m.store_by_id(aldi)
    assert st["address"] == "Hauptstr. 1, 48565 Steinfurt"
    assert st["phone"] == "+49 (2552) 12-34/5"
    assert st["website"] == "https://www.aldi-nord.de"
    assert st["tips"] == "Parkplatz hinten\nist frei"
    assert not await upd(phone="ruf mich an")
    assert not await upd(phone="+++")
    assert not await upd(phone="1" * 41)
    assert not await upd(website="javascript:alert(1)")
    assert m.store_by_id(aldi)["phone"] == "+49 (2552) 12-34/5"
    assert await upd(tips="x" * 400) and len(m.store_by_id(aldi)["tips"]) == 300
    assert await upd(address="", phone="", website="", tips="")
    st = m.store_by_id(aldi)
    assert st["address"] is None and st["phone"] is None and st["website"] is None and st["tips"] is None
    # Filialen behalten Adresse und Telefon
    assert await upd(branches=[{"name": "Borghorst", "hours": None, "address": "Markt 2", "phone": "02552 1"}])
    br = m.store_by_id(aldi)["branches"][0]
    assert br["address"] == "Markt 2" and br["phone"] == "02552 1"
    assert not await upd(branches=[{"name": "B", "hours": None, "phone": "abc"}])
    assert await upd(branches=[{"name": "Borghorst", "hours": None, "tips": "  Parkplatz  hinten \n Pfand links "}])
    assert m.store_by_id(aldi)["branches"][0]["tips"] == "Parkplatz hinten\nPfand links"  # 💡 Tipps pro Filiale


async def test_store_holiday_cal(hass, setup, hass_ws_client):
    """🎌 Feiertage pro Geschäft: leer = automatisch, "none" = keine, sonst ein Kalender."""
    m = mgr(hass)
    client = await hass_ws_client(hass)
    sid = m.find_store("Aldi")
    for n, (val, want, ok) in enumerate([("none", "none", True), ("calendar.deutschland_nw", "calendar.deutschland_nw", True), ("", None, True), ("quatsch", None, False)], start=1):
        await client.send_json({"id": n, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": sid, "holiday_cal": val})
        res = await client.receive_json()
        assert res["success"] is ok
        assert m.store_by_id(sid).get("holiday_cal") == want


async def test_store_holiday_state(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    for n, (val, ok) in enumerate([("nw", True), ("XX", False), ("", True)], 1):
        await client.send_json({"id": n, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "holiday_state": val})
        assert (await client.receive_json())["success"] is ok
        if n == 1:
            assert m.store_by_id(aldi)["holiday_state"] == "NW"
    assert m.store_by_id(aldi)["holiday_state"] is None


async def test_store_branches(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    n = 0
    async def upd(branches):
        nonlocal n
        n += 1
        await client.send_json({"id": n, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "branches": branches})
        return (await client.receive_json())["success"]
    week = [[["08:00", "20:00"]]] * 6 + [None]
    assert await upd([{"name": "Borghorst", "hours": week}, {"name": " Steinfurt ", "hours": None}])
    br = m.store_by_id(aldi)["branches"]
    assert [b["name"] for b in br] == ["Borghorst", "Steinfurt"] and br[0]["id"] != br[1]["id"]
    assert br[0]["hours"][0] == [["08:00", "20:00"]] and br[1]["hours"] is None
    keep = br[0]["id"]
    assert await upd([{"id": keep, "name": "Borghorst", "hours": None}])
    assert m.store_by_id(aldi)["branches"][0]["id"] == keep  # id bleibt stabil
    assert not await upd([{"name": "", "hours": None}])
    assert not await upd([{"name": "X", "hours": [["25:00", "26:00"]] + [None] * 6}])
    assert await upd([]) and m.store_by_id(aldi)["branches"] is None


async def test_store_zone(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    await client.send_json({"id": 1, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "zone": "zone.aldi"})
    assert (await client.receive_json())["success"]
    assert m.store_by_id(aldi)["zone"] == "zone.aldi"
    await client.send_json({"id": 2, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "zone": "sensor.x"})
    assert not (await client.receive_json())["success"]
    await client.send_json({"id": 3, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "zone": None})
    assert (await client.receive_json())["success"] and m.store_by_id(aldi)["zone"] is None


async def test_move_item_to_other_store(hass, setup):
    m = mgr(hass)
    aldi, netto = m.find_store("Aldi"), m.find_store("Netto")
    item = m.add_item("Milch", store_id=aldi)
    m.update_item(item["id"], store_id=netto)
    assert item["store_id"] == netto
    m.add_item("Milch", store_id=aldi)
    with pytest.raises(ValueError):
        m.update_item(item["id"], store_id=aldi)  # gibt's dort schon


async def test_barcode_lookup(hass, setup, hass_ws_client, aioclient_mock):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aioclient_mock.get(
        "https://world.openfoodfacts.org/api/v2/product/4008400402222.json",
        json={"status": 1, "product": {"product_name_de": "Pizza Salami", "brands": "Wagner,Nestlé",
                                        "categories_tags": ["en:frozen-foods", "en:pizzas"]}},
    )
    aioclient_mock.get("https://world.openfoodfacts.org/api/v2/product/4005900000000.json", status=404)
    aioclient_mock.get(
        "https://world.openbeautyfacts.org/api/v2/product/4005900000000.json",
        json={"status": 1, "product": {"product_name": "Duschgel", "brands": "Nivea"}},
    )
    for base in ("openfoodfacts", "openbeautyfacts", "openproductsfacts"):
        aioclient_mock.get(f"https://world.{base}.org/api/v2/product/1111111111116.json", status=404)

    await client.send_json({"id": 1, "type": "einkaufsliste/barcode/lookup", "code": "4008400402222"})
    res = (await client.receive_json())["result"]
    assert res["found"] and res["name"] == "Pizza Salami" and res["note"] == "Wagner" and res["source"] == "Open Food Facts"
    assert res["category_id"] == m.find_category("TK-Ware")

    await client.send_json({"id": 2, "type": "einkaufsliste/barcode/lookup", "code": "4005900000000"})
    res = (await client.receive_json())["result"]
    assert res["name"] == "Duschgel" and res["note"] == "Nivea" and res["category_id"] == m.find_category("Drogerie")

    await client.send_json({"id": 3, "type": "einkaufsliste/barcode/lookup", "code": "1111111111116"})
    res = (await client.receive_json())["result"]
    assert res == {"code": "1111111111116", "found": False}

    # unbekannten Barcode beim Hinzufügen lernen -> nächstes Mal ohne Internet
    aldi = m.find_store("Aldi")
    await client.send_json({"id": 4, "type": "einkaufsliste/item/add", "name": "Hausmarke Kekse",
                            "store_id": aldi, "barcode": "1111111111116"})
    assert (await client.receive_json())["success"]
    calls = aioclient_mock.call_count
    await client.send_json({"id": 5, "type": "einkaufsliste/barcode/lookup", "code": "1111111111116"})
    res = (await client.receive_json())["result"]
    assert res["found"] and res["source"] == "gemerkt" and res["name"] == "Hausmarke Kekse"
    assert res["store_id"] == aldi and aioclient_mock.call_count == calls

    # fresh = die Datenbank selbst fragen, auch wenn der Barcode schon gemerkt ist
    aioclient_mock.get(
        "https://world.openfoodfacts.org/api/v2/product/4008400402222.json",
        json={"status": 1, "product": {"product_name_de": "Pizza Salami", "brands": "Wagner"}},
    )
    for base in ("openbeautyfacts", "openproductsfacts"):
        aioclient_mock.get(f"https://world.{base}.org/api/v2/product/4008400402222.json", status=404)
    await client.send_json({"id": 7, "type": "einkaufsliste/item/add", "name": "Meine Pizza",
                            "store_id": aldi, "barcode": "4008400402222"})
    assert (await client.receive_json())["success"]
    await client.send_json({"id": 8, "type": "einkaufsliste/barcode/lookup", "code": "4008400402222"})
    assert (await client.receive_json())["result"]["source"] == "gemerkt"
    await client.send_json({"id": 9, "type": "einkaufsliste/barcode/lookup", "code": "4008400402222", "fresh": True})
    res = (await client.receive_json())["result"]
    assert res["found"] and res["source"] == "Open Food Facts" and res["name"] == "Pizza Salami"

    await client.send_json({"id": 6, "type": "einkaufsliste/barcode/lookup", "code": "abc"})
    assert not (await client.receive_json())["success"]


async def test_assign_barcode_to_existing_item(hass, setup, hass_ws_client, aioclient_mock):
    for base in ("openfoodfacts", "openbeautyfacts", "openproductsfacts"):
        aioclient_mock.get(f"https://world.{base}.org/api/v2/product/4000417025005.json", status=404)
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    item = m.add_item("Milch", store_id=aldi, category_id=m.find_category("Kühlregal & Milch"))
    await client.send_json({"id": 1, "type": "einkaufsliste/barcode/assign", "item_id": item["id"], "code": "4 000417 025005"})
    res = await client.receive_json()
    assert res["success"] and res["result"] == {"code": "4000417025005", "name": "Milch", "note": None}
    await client.send_json({"id": 2, "type": "einkaufsliste/barcode/lookup", "code": "4000417025005"})
    res = (await client.receive_json())["result"]
    assert res["found"] and res["source"] == "gemerkt" and res["name"] == "Milch" and res["store_id"] == aldi
    await client.send_json({"id": 3, "type": "einkaufsliste/barcode/assign", "item_id": item["id"], "code": "abc"})
    assert not (await client.receive_json())["success"]
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "milch" not in m.photos


async def test_category_colors_and_seen(hass, setup, hass_ws_client, hass_admin_user):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    assert all(c.get("color", "").startswith("#") for c in m.categories)
    tk = m.find_category("TK-Ware")
    await client.send_json({"id": 1, "type": "einkaufsliste/group/update", "kind": "categories", "group_id": tk, "color": "#123456"})
    assert (await client.receive_json())["success"]
    assert m.category_by_id(tk)["color"] == "#123456"
    new = m.add_group("categories", "Tierbedarf", icon="dog")
    assert new["color"].startswith("#")

    aldi = m.find_store("Aldi")
    await client.send_json({"id": 2, "type": "einkaufsliste/seen", "store": aldi})
    assert (await client.receive_json())["success"]
    assert aldi in m.seen[hass_admin_user.id]
    await client.send_json({"id": 3, "type": "einkaufsliste/seen", "store": "all"})
    assert (await client.receive_json())["success"]
    assert {"all", "none", aldi} <= set(m.seen[hass_admin_user.id])
    assert m.as_dict()["seen"][hass_admin_user.id]["all"]
    # „Alle“ anschauen lässt die Blasen stehen, erst der erste Besuch („init“) setzt sie
    assert "b:" + aldi not in m.seen[hass_admin_user.id]
    await client.send_json({"id": 4, "type": "einkaufsliste/seen", "store": "b:" + aldi})
    assert (await client.receive_json())["success"]
    assert "b:" + aldi in m.seen[hass_admin_user.id]
    await client.send_json({"id": 5, "type": "einkaufsliste/seen", "store": "init"})
    assert (await client.receive_json())["success"]
    assert "b:none" in m.seen[hass_admin_user.id]

    await client.send_json({"id": 6, "type": "einkaufsliste/item/add", "name": "Eis"})
    item = (await client.receive_json())["result"]
    assert item["added_by_id"] == hass_admin_user.id


async def test_rename_keeps_barcode(hass, setup):
    m = mgr(hass)
    item = m.add_item("❓ Unbekannt", barcode="4001234567890")
    m.update_item(item["id"], name="Hafermilch")
    assert m.barcodes["4001234567890"]["name"] == "Hafermilch"


async def test_recipe_apply_only_selected(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    recipe = m.add_recipe("Pfannkuchen", items=[{"name": "Mehl"}, {"name": "Eier"}, {"name": "Milch"}])
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/apply", "recipe_id": recipe["id"], "items": [0, 2]})
    res = await client.receive_json()
    assert res["success"] and res["result"]["added"] == 2
    assert sorted(i["name"] for i in m.items if i["recipe_id"]) == ["Mehl", "Milch"]  # 🔀 Reihenfolge wie gespeichert: Mehl, Eier, Milch
    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/apply", "recipe_id": recipe["id"], "items": []})
    assert not (await client.receive_json())["success"]


async def test_auto_photo_from_barcode(hass, setup, hass_ws_client, aioclient_mock):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    img = "https://images.openfoodfacts.org/images/products/400/front_de.400.jpg"
    aioclient_mock.get(
        "https://world.openfoodfacts.org/api/v2/product/4000000000001.json",
        json={"status": 1, "product": {"image_front_url": img}},
    )
    aioclient_mock.get(img, content=JPEG)
    await client.send_json({"id": 1, "type": "einkaufsliste/item/add", "name": "Kakao", "barcode": "4000000000001"})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "kakao" in m.photos

    # eigenes Foto wird nie überschrieben
    own = m.photos["kakao"]["id"]
    item = next(i for i in m.items if i["name"] == "Kakao")
    await client.send_json({"id": 2, "type": "einkaufsliste/barcode/assign", "item_id": item["id"], "code": "4000000000001"})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done(wait_background_tasks=True)
    assert m.photos["kakao"]["id"] == own

    # fremde Bild-Server werden nicht geladen
    aioclient_mock.get(
        "https://world.openfoodfacts.org/api/v2/product/4000000000002.json",
        json={"status": 1, "product": {"image_front_url": "https://evil.example.com/x.jpg"}},
    )
    for base in ("openbeautyfacts", "openproductsfacts"):
        aioclient_mock.get(f"https://world.{base}.org/api/v2/product/4000000000002.json", status=404)
    await client.send_json({"id": 3, "type": "einkaufsliste/item/add", "name": "Tee", "barcode": "4000000000002"})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "tee" not in m.photos


async def test_log(hass, setup, hass_ws_client, hass_admin_user, freezer):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi, netto = m.find_store("Aldi"), m.find_store("Netto")
    await client.send_json({"id": 1, "type": "einkaufsliste/item/add", "name": "Milch", "store_id": aldi, "via": "scan"})
    item = (await client.receive_json())["result"]
    await client.send_json({"id": 2, "type": "einkaufsliste/item/update", "item_id": item["id"], "quantity": "2x"})
    assert (await client.receive_json())["success"]
    await client.send_json({"id": 3, "type": "einkaufsliste/item/update", "item_id": item["id"], "store_id": netto})
    assert (await client.receive_json())["success"]
    await client.send_json({"id": 4, "type": "einkaufsliste/item/toggle", "item_id": item["id"]})
    assert (await client.receive_json())["success"]
    recipe = m.add_recipe("Kuchen", items=[{"name": "Mehl"}])
    await client.send_json({"id": 5, "type": "einkaufsliste/recipe/apply", "recipe_id": recipe["id"]})
    assert (await client.receive_json())["success"]
    m.cleanup(force=True)
    await client.send_json({"id": 6, "type": "einkaufsliste/log/get"})
    res = (await client.receive_json())["result"]
    assert res["days"] == 90
    got = [(e["a"], e["n"], e["v"]) for e in reversed(res["entries"])]
    assert got == [
        ("add", "Milch", "scan"),
        ("edit", "Milch", "card"),
        ("move", "Milch", "card"),
        ("check", "Milch", "card"),
        ("add", "Mehl", "recipe"),
        ("check", "Mehl", "cleanup"),
    ]
    entries = list(reversed(res["entries"]))
    assert entries[1]["d"] == "Menge 1x → 2x" and entries[2]["d"] == "Aldi → Netto"
    assert entries[0]["w"] and entries[0]["s"] == aldi

    # Aufbewahrung: alte Einträge fliegen raus
    await client.send_json({"id": 7, "type": "einkaufsliste/log/settings", "days": 7})
    assert (await client.receive_json())["success"]
    freezer.tick(timedelta(days=8))
    assert m.get_log()["entries"] == []
    await client.send_json({"id": 8, "type": "einkaufsliste/log/settings", "days": 5})
    assert not (await client.receive_json())["success"]

    m.add_item("Brot")
    await client.send_json({"id": 9, "type": "einkaufsliste/log/clear"})
    assert (await client.receive_json())["success"]
    assert m.log == []

    # Barcodes am Produkt sichtbar
    m.assign_barcode(m.items[0]["id"], "4001")
    assert m.as_dict()["barcodes_by_name"][m.items[0]["name"].lower()] == ["4001"]


async def test_move_keeps_both_stores(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi, netto = m.find_store("Aldi"), m.find_store("Netto")
    brot = m.add_item("Brot", store_id=netto, quantity="2x")
    await client.send_json({"id": 1, "type": "einkaufsliste/item/move", "item_id": brot["id"], "store_id": aldi})
    res = await client.receive_json()
    assert res["success"], res
    new = res["result"]
    assert new["store_id"] == aldi and not new["checked"] and new["quantity"] == "2x"
    assert brot["checked"] and brot["store_id"] == netto  # bleibt bei Netto unter „Erledigt“
    assert len([i for i in m.items if i["name"] == "Brot"]) == 2

    # zurück nach Netto: der alte Netto-Eintrag kommt wieder, kein dritter
    await client.send_json({"id": 2, "type": "einkaufsliste/item/move", "item_id": new["id"], "store_id": netto})
    res = (await client.receive_json())["result"]
    assert res["id"] == brot["id"] and not brot["checked"] and m.get_item(new["id"])["checked"]
    assert len([i for i in m.items if i["name"] == "Brot"]) == 2
    assert m.get_log()["entries"][0]["a"] == "move" and m.get_log()["entries"][0]["d"] == "Aldi → Netto"

    # Rezept-Zutat: verschwindet beim alten Laden
    recipe = m.add_recipe("Suppe", items=[{"name": "Lauch", "store_id": aldi}])
    m.apply_recipe(recipe["id"])
    lauch = next(i for i in m.items if i["name"] == "Lauch")
    m.move_item(lauch["id"], netto)
    assert [i["store_id"] for i in m.items if i["name"] == "Lauch"] == [netto]


async def test_photo_and_barcode_per_note(hass, setup, hass_ws_client):
    import base64

    client = await hass_ws_client(hass)
    m = mgr(hass)
    leer = m.add_item("Käse", note="Leerdammer", barcode="111")
    gouda = m.add_item("Käse", note="Gouda")
    data = base64.b64encode(JPEG).decode()
    await client.send_json({"id": 1, "type": "einkaufsliste/photo/set", "name": "Käse|Leerdammer", "data": data})
    assert (await client.receive_json())["success"]
    d = m.as_dict()
    assert "käse|leerdammer" in d["photos"] and "käse|gouda" not in d["photos"]
    assert d["barcodes_by_name"] == {"käse|leerdammer": ["111"]}
    await client.send_json({"id": 2, "type": "einkaufsliste/barcode/lookup", "code": "111"})
    res = (await client.receive_json())["result"]
    assert res["name"] == "Käse" and res["note"] == "Leerdammer"
    # Barcode für Gouda zuordnen -> getrennt
    m.assign_barcode(gouda["id"], "222")
    assert m.as_dict()["barcodes_by_name"]["käse|gouda"] == ["222"]
    # Notiz ändern: Foto + Barcode ziehen mit
    m.update_item(leer["id"], note="Maasdamer")
    d = m.as_dict()
    assert "käse|maasdamer" in d["photos"] and d["barcodes_by_name"]["käse|maasdamer"] == ["111"]
    # Gouda löschen nimmt das Leerdammer-/Maasdamer-Foto nicht mit
    m.remove_item(gouda["id"])
    await hass.async_block_till_done()
    assert "käse|maasdamer" in m.photos
    # Für wen spielt für Foto/Barcode keine Rolle: gleiche Packung
    oma = m.add_item("Käse", note="Maasdamer", for_whom="Oma")
    assert oma["id"] != leer["id"]  # aber eigene Zeile auf der Liste
    assert m.as_dict()["barcodes_by_name"]["käse|maasdamer"] == ["111"]
    m.remove_item(oma["id"])
    await hass.async_block_till_done()
    assert "käse|maasdamer" in m.photos  # der andere Maasdamer braucht das Foto noch


async def test_recipe_unapply(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    fisch = m.add_recipe("Fisch", items=[{"name": "Lachs"}, {"name": "Zitrone"}])
    pasta = m.add_recipe("Pasta", items=[{"name": "Nudeln"}])
    m.add_item("Zitrone")  # normaler Artikel bleibt
    m.apply_recipe(fisch["id"])
    m.apply_recipe(pasta["id"])
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/unapply", "recipe_id": fisch["id"]})
    res = await client.receive_json()
    assert res["success"] and res["result"]["removed"] == 2
    assert sorted((i["name"], bool(i["recipe_id"])) for i in m.items) == [("Nudeln", True), ("Zitrone", False)]
    assert m.get_log()["entries"][0]["a"] == "remove" and m.get_log()["entries"][0]["v"] == "recipe"


async def test_recipe_barcode_and_guess(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/add", "name": "Pizza-Abend",
                            "items": [{"name": "Pizza Salami", "barcode": "4008400402222"}, {"name": "Joghurt"}]})
    res = await client.receive_json()
    assert res["success"], res
    assert "barcode" not in res["result"]["items"][0]
    assert m.barcodes["4008400402222"]["name"] == "Pizza Salami"
    m.apply_recipe(res["result"]["id"])
    cats = {i["name"]: i["category_id"] for i in m.items}
    assert cats["Pizza Salami"] == m.find_category("TK-Ware")
    assert cats["Joghurt"] == m.find_category("Kühlregal & Milch")


def test_parse_ingredient_lines():
    from custom_components.einkaufsliste.recipe_import import parse_html, parse_text

    items = parse_text("""Zutaten für 4 Portionen:
- 200 g Mehl (Type 405)
• 3 Eier
½ l Milch
1 Prise Salz
Zwiebel, fein gehackt
2 EL Zucker
Zubereitung:""")
    assert [(i["name"], i["quantity"], i["note"]) for i in items] == [
        ("Mehl", "200 g", "Type 405"),
        ("Eier", "3x", None),
        ("Milch", "0,5 L", None),
        ("Salz", "1 Prise", None),
        ("Zwiebel", None, "Fein gehackt"),
        ("Zucker", "2 EL", None),
    ]
    assert [i["name"] for i in parse_text("Milch, Eier, 2 Butter")] == ["Milch", "Eier", "Butter"]
    page = """<html><script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"WebPage"},
      {"@type":"Recipe","name":"Pfannkuchen","image":["https://img.example.com/p.jpg"],
       "recipeIngredient":["250 g Mehl","3 Eier","500 ml Milch"]}]}</script></html>"""
    info = parse_html(page)
    assert info["name"] == "Pfannkuchen" and info["image_url"] == "https://img.example.com/p.jpg"
    assert [i["name"] for i in info["items"]] == ["Mehl", "Eier", "Milch"]


def test_recipe_import_minutes():
    """⏱️ Dauer aus dem Rezept-Link: totalTime, sonst prepTime + cookTime (ISO 8601)."""
    from custom_components.einkaufsliste.recipe_import import _iso_minutes, parse_html

    assert _iso_minutes("PT1H30M") == 90 and _iso_minutes("PT45M") == 45 and _iso_minutes("P0DT2H") == 120
    assert _iso_minutes("quatsch") is None and _iso_minutes(None) is None
    page = """<script type="application/ld+json">{"@type":"Recipe","name":"Lasagne","totalTime":"PT1H15M",
      "recipeIngredient":["500 g Hack"]}</script>"""
    assert parse_html(page)["minutes"] == 75
    page = """<script type="application/ld+json">{"@type":"Recipe","name":"Suppe","prepTime":"PT15M","cookTime":"PT30M",
      "recipeIngredient":["1 Lauch"]}</script>"""
    assert parse_html(page)["minutes"] == 45
    page = """<script type="application/ld+json">{"@type":"Recipe","name":"Brot","recipeIngredient":["Mehl"]}</script>"""
    assert parse_html(page)["minutes"] is None


async def test_recipe_minutes(hass, setup, hass_ws_client):
    """⏱️ „Dauer ca.“ im Rezept: speichern, ändern, leeren; Unsinn wird ignoriert."""
    m = mgr(hass)
    r = m.add_recipe("Lasagne", [{"name": "Hack"}], minutes=60)
    assert r["minutes"] == 60
    assert "minutes" not in m.add_recipe("Toast", [{"name": "Brot"}], minutes=0)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/update", "recipe_id": r["id"], "minutes": 45})
    assert (await client.receive_json())["success"]
    assert next(x for x in m.recipes if x["id"] == r["id"])["minutes"] == 45
    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/update", "recipe_id": r["id"], "minutes": None})
    assert (await client.receive_json())["success"]
    assert "minutes" not in next(x for x in m.recipes if x["id"] == r["id"])


async def test_recipe_step_items(hass, setup, hass_ws_client):
    """🥕 Zutaten pro Schritt: speichern, beim Verschieben wandern sie mit, alles automatisch = weg."""
    m = mgr(hass)
    r = m.add_recipe("Soße", [{"name": "Hack"}, {"name": "Tomaten"}], steps="Anbraten\nKöcheln\nServieren",
                     step_items=[["Hack"], None, None, ["zu viel"]])
    assert r["step_items"] == [["hack"]]
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/update", "recipe_id": r["id"],
                            "step_items": [None, ["tomaten"], None]})
    assert (await client.receive_json())["success"]
    get = lambda: next(x for x in m.recipes if x["id"] == r["id"])
    assert get()["step_items"] == [None, ["tomaten"]]
    # ↕️ Schritte getauscht (ohne step_items): Zuordnung wandert mit
    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/update", "recipe_id": r["id"],
                            "steps": "Köcheln\nAnbraten\nServieren", "step_map": [1, 0, 2]})
    assert (await client.receive_json())["success"]
    assert get()["step_items"] == [["tomaten"]]
    await client.send_json({"id": 3, "type": "einkaufsliste/recipe/update", "recipe_id": r["id"], "step_items": None})
    assert (await client.receive_json())["success"]
    assert "step_items" not in get()


async def test_recipe_import_ws(hass, setup, hass_ws_client, aioclient_mock, monkeypatch):
    from custom_components.einkaufsliste import recipe_import
    monkeypatch.setattr(recipe_import, "_resolve", lambda host, port: ["93.184.216.34"])  # echte Internet-IP
    client = await hass_ws_client(hass)
    m = mgr(hass)
    page = """<script type="application/ld+json">{"@type":"Recipe","name":"Pizza","image":"https://img.example.com/pizza.jpg",
      "recipeIngredient":["1 Pizza Salami","200 g Mozzarella"]}</script>"""
    aioclient_mock.get("https://rezepte.example.com/pizza", text=page)
    aioclient_mock.get("https://img.example.com/pizza.jpg", content=JPEG)
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/import", "text": "https://rezepte.example.com/pizza"})
    res = await client.receive_json()
    assert res["success"], res
    r = res["result"]
    assert r["name"] == "Pizza" and r["source"] == "link" and r["image"].startswith("data:image/jpeg;base64,")
    assert r["items"][0]["name"] == "Pizza Salami" and r["items"][0]["category_id"] == m.find_category("TK-Ware")
    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/import", "text": "http://192.168.1.10/x"})
    assert not (await client.receive_json())["success"]
    await client.send_json({"id": 3, "type": "einkaufsliste/recipe/import", "text": "3 Eier\n1 l Milch"})
    res = (await client.receive_json())["result"]
    assert [i["name"] for i in res["items"]] == ["Eier", "Milch"] and res["image"] is None

    # Rezept-Foto verschwindet mit dem Rezept
    import base64
    recipe = m.add_recipe("Pizza", items=[{"name": "Teig"}])
    key = f"rezept#{recipe['id']}".lower()
    await m.async_set_photo(key, base64.b64encode(JPEG).decode())
    assert key in m.photos
    m.remove_recipe(recipe["id"])
    await hass.async_block_till_done()
    assert key not in m.photos


async def test_note_capitalized(hass, setup):
    m = mgr(hass)
    item = m.add_item("Käse", note="gouda")
    assert item["note"] == "Gouda"
    m.update_item(item["id"], note="leerdammer")
    assert item["note"] == "Leerdammer"
    r = m.add_recipe("Toast", items=[{"name": "Käse", "note": "scheiben"}])
    assert r["items"][0]["note"] == "Scheiben"


async def test_person_colors(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    a = m.add_group("persons", "Oma")
    b = m.add_group("persons", "Opa")
    assert a["color"].startswith("#") and a["color"] != b["color"]
    await client.send_json({"id": 1, "type": "einkaufsliste/group/update", "kind": "persons", "group_id": a["id"], "color": "#123456"})
    assert (await client.receive_json())["success"]
    assert m.persons[0]["color"] == "#123456"


async def test_quantity_in_name_and_units(hass, setup):
    m = mgr(hass)
    a = m.add_item("3 milch")
    assert a["name"] == "Milch" and a["quantity"] == "3x"
    b = m.add_item("Mehl 500gr")
    assert b["name"] == "Mehl" and b["quantity"] == "500 g"
    c = m.add_item("Cola", quantity="1,5 liter")
    assert c["quantity"] == "1,5 L"
    d = m.add_item("Xbox 360")
    assert d["name"] == "Xbox 360" and d["quantity"] == "1x"
    m.update_item(a["id"], quantity="2 stk")
    assert a["quantity"] == "2x"
    r = m.add_recipe("Kuchen", items=[{"name": "250g Butter"}, {"name": "Salz", "basic": True}], steps="Teig rühren\n\n Backen  ")
    assert r["items"][0]["name"] == "Butter" and r["items"][0]["quantity"] == "250 g"
    assert "Salz" in m.basics and r["steps"] == "Teig rühren\nBacken"  # 🧂 steht jetzt auf der zentralen Liste
    assert m.as_dict()["version"]


def test_quantity_rules():
    """🔢 Alles gleich geschrieben: Einheiten, Kommazahlen statt Brüche, Bereiche, Einzahl/Mehrzahl."""
    from custom_components.einkaufsliste.quantity import norm_qty, split_qty

    cases = {
        "3el": "3 EL", "3 el": "3 EL", "3 El.": "3 EL", "1": "1x", "3 stk": "3x", "500gr": "500 g",
        "1/2 tl": "0,5 TL", "½ TL": "0,5 TL", "1½ L": "1,5 L", "1 1/2 l": "1,5 L", "¼ l": "0,25 L",
        "1/3 tasse": "0,33 Tassen", "2/3 L": "0,67 L", "1.5 l": "1,5 L", "1.000 g": "1000 g",
        "2-3 el": "2-3 EL", "2 - 3 EL": "2-3 EL", "2 bis 3 el": "2-3 EL", "2–3": "2-3x", "1½-2 l": "1,5-2 L",
        "1 zehen": "1 Zehe", "2 zehe": "2 Zehen", "2 tasse": "2 Tassen", "1 Tassen": "1 Tasse",
        "2 kopf": "2 Köpfe", "2 blätter": "2 Blatt", "2 schluck": "2 Schluck", "1 messerspitze": "1 Msp.",
        "2 dose": "2 Dosen", "1 dosen": "1 Dose", "2 zweig": "2 Zweige", "1 würfel": "1 Würfel",
        "etwas": "etwas", "nach Geschmack": "nach Geschmack",
    }
    assert {q: norm_qty(q) for q in cases} == cases
    assert split_qty("1 kopf salat") == ("salat", "1 Kopf")
    assert split_qty("3 blatt gelatine") == ("gelatine", "3 Blatt")
    assert split_qty("½ tl salz") == ("salz", "0,5 TL")
    assert split_qty("Xbox 360") == ("Xbox 360", None)


async def test_old_quantities_tidied_on_load(hass, hass_storage):
    """Schon gespeicherte Mengen werden beim Start einmal aufgeräumt und dauerhaft gespeichert."""
    await hass.config.async_set_time_zone(TZ)
    now = dt_util.utcnow().isoformat()
    hass_storage["einkaufsliste.data"] = {
        "version": 1,
        "key": "einkaufsliste.data",
        "data": {
            "stores": [], "categories": [], "history": {}, "last_cleanup": now, "persons": [], "recipe_groups": [],
            "items": [{"id": "a", "name": "Milch", "store_id": None, "category_id": None, "quantity": "1",
                       "note": None, "checked": False, "added_by": None, "added_at": now,
                       "checked_by": None, "checked_at": None}],
            "recipes": [{"id": "r", "name": "Kuchen", "icon": None, "items": [
                {"name": "Zucker", "quantity": "3el", "note": None, "for_whom": None, "store_id": None, "category_id": None},
                {"name": "Salz", "quantity": "1/2 tl", "note": None, "for_whom": None, "store_id": None, "category_id": None},
            ]}],
        },
    }
    assert await async_setup_component(hass, "http", {})
    hass.config.components.update({"frontend", "lovelace"})
    entry = MockConfigEntry(domain=DOMAIN, options={"cleanup_weekday": 6, "cleanup_time": "03:00:00", "min_age_days": 7})
    entry.add_to_hass(hass)
    with patch("custom_components.einkaufsliste.frontend.add_extra_js_url"):
        assert await hass.config_entries.async_setup(entry.entry_id)
    m = mgr(hass)
    assert m.items[0]["quantity"] == "1x"
    assert [i["quantity"] for i in m.recipes[0]["items"]] == ["3 EL", "0,5 TL"]  # 🔀 Zucker, Salz – Reihenfolge bleibt
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5))
    await hass.async_block_till_done()
    saved = hass_storage["einkaufsliste.data"]["data"]
    assert saved["items"][0]["quantity"] == "1x"
    assert sorted(i["quantity"] for i in saved["recipes"][0]["items"]) == ["0,5 TL", "3 EL"]


async def test_multiple_photos_and_catalog(hass, setup, hass_ws_client):
    import base64

    client = await hass_ws_client(hass)
    m = mgr(hass)
    item = m.add_item("Käse", note="Gouda", barcode="123")
    data = base64.b64encode(JPEG).decode()
    for n, add in ((1, False), (2, True), (3, True)):
        await client.send_json({"id": n, "type": "einkaufsliste/photo/set", "name": "käse|gouda", "data": data, "add": add})
        assert (await client.receive_json())["success"]
    assert m.as_dict()["photo_counts"]["käse|gouda"] == 3
    await client.send_json({"id": 4, "type": "einkaufsliste/photo/get", "name": "käse|gouda", "index": 2})
    assert (await client.receive_json())["result"]["data"].startswith("data:image/jpeg")
    await client.send_json({"id": 5, "type": "einkaufsliste/photo/remove", "name": "käse|gouda", "index": 0})
    assert (await client.receive_json())["success"]
    assert m.as_dict()["photo_counts"]["käse|gouda"] == 2

    await client.send_json({"id": 6, "type": "einkaufsliste/products"})
    prods = (await client.receive_json())["result"]
    gouda = next(p for p in prods if p["key"] == "käse|gouda")
    assert gouda["barcodes"] == ["123"] and gouda["photos"] == 2 and gouda["open"] == 1
    tk = m.find_category("TK-Ware")
    await client.send_json({"id": 7, "type": "einkaufsliste/product/update", "key": "käse|gouda", "note": "Alter Gouda", "category_id": tk})
    res = await client.receive_json()
    assert res["success"], res
    assert item["note"] == "Alter Gouda" and item["category_id"] == tk
    assert "käse|alter gouda" in m.photos and m.barcodes["123"]["note"] == "Alter Gouda"
    await client.send_json({"id": 8, "type": "einkaufsliste/product/remove", "key": "käse|alter gouda"})
    res = await client.receive_json()
    assert res["success"] and res["result"] == {"removed": 1, "recipes": []}, res
    await hass.async_block_till_done()
    assert "käse|alter gouda" not in m.photos and "123" not in m.barcodes
    assert item not in m.items  # 🗑️ ganz löschen: auch von der Einkaufsliste


def test_steps_from_schema():
    from custom_components.einkaufsliste.recipe_import import parse_html

    page = """<script type="application/ld+json">{"@type":"Recipe","name":"X","recipeIngredient":["1 Ei"],
      "recipeInstructions":[{"@type":"HowToStep","text":"Ei kochen."},{"@type":"HowToSection","itemListElement":[{"@type":"HowToStep","text":"Schälen."}]}]}</script>"""
    assert parse_html(page)["steps"] == "Ei kochen.\nSchälen."


async def test_proposal_change_wish(hass, setup):
    m = mgr(hass)
    rid = m.add_recipe("Lasagne")["id"]
    p = m.add_proposal("Änderung: Lasagne", text="Schritt 2: weniger Salz", by="Marco", recipe_id=rid, step="2")
    assert p["recipe_id"] == rid and p["step"] == 2
    q = m.add_proposal("Änderung: Nix", text="egal", recipe_id="gibtsnicht", step=500)
    assert "recipe_id" not in q and "step" not in q


async def test_recipe_heat(hass, setup, hass_ws_client):
    client = await hass_ws_client(hass)
    m = mgr(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/add", "name": "Pizza",
                            "heat": [{"device": "Backofen", "mode": "Ober-/Unterhitze", "temp": 220, "minutes": "12", "preheat": True},
                                     {"device": "Heißluftfritteuse", "temp": None, "minutes": None}]})
    res = await client.receive_json()
    assert res["success"], res
    heat = res["result"]["heat"]
    assert heat == [{"device": "Backofen", "mode": "Ober-/Unterhitze", "temp": 220, "minutes": 12, "minutes_to": None, "preheat": True, "note": None}]
    r2 = m.add_recipe("Pommes", heat=[{"device": "Heißluftfritteuse", "minutes": 15, "minutes_to": 20}, {"minutes": 10, "minutes_to": 5}])
    assert r2["heat"][0]["minutes_to"] == 20 and r2["heat"][1]["minutes_to"] is None
    r3 = m.add_recipe("Gratin", heat=[{"device": "Backofen", "minutes": 30, "steps": [5, "3", 3, 0, 500]}, {"device": "Herd", "minutes": 5, "steps": []}, {"device": "Grill", "minutes": 2, "steps": [500]}, {"device": "Mikrowelle", "minutes": 1, "steps": 4}])
    assert r3["heat"][0]["steps"] == [3, 5] and "steps" not in r3["heat"][1] and "steps" not in r3["heat"][2] and r3["heat"][3]["steps"] == [4]
    rid = res["result"]["id"]
    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/update", "recipe_id": rid, "heat": []})
    assert (await client.receive_json())["success"]
    assert m.recipe_by_id(rid)["heat"] == []


async def test_recipe_items_keep_order(hass, setup):
    """🔀 Rezept-Zutaten bleiben in der Reihenfolge, in der sie kommen (Import wie im Rezept; A–Z macht die Karte beim Eintippen)."""
    m = mgr(hass)
    r = m.add_recipe("Auflauf", [{"name": "zwiebel"}, {"name": "Äpfel"}, {"name": "Käse", "note": "Gouda"}, {"name": "Käse", "note": "Emmentaler"}, {"name": "Butter"}])
    assert [(i["name"], i["note"]) for i in r["items"]] == [
        ("Zwiebel", None), ("Äpfel", None), ("Käse", "Gouda"), ("Käse", "Emmentaler"), ("Butter", None)]
    m.update_recipe(r["id"], items=[{"name": "Salz"}, {"name": "Mehl"}])
    assert [i["name"] for i in r["items"]] == ["Salz", "Mehl"]


async def test_recipe_order_survives_save(hass, setup):
    """🔀 Rudis Zwetschgendatschi: Reihenfolge bleibt auch nach dem Speichern."""
    m = mgr(hass)
    names = ["Weizenmehl", "Zucker", "Hefe", "Milch", "Zwetschgen", "Vanillezucker", "Ei", "Salz", "Butter", "Zitronenabrieb", "Zimt"]
    r = m.add_recipe("Zwetschgendatschi", [{"name": n} for n in names])
    assert [i["name"] for i in r["items"]] == names
    m.update_recipe(r["id"], name="Zwetschgendatschi vom Blech")  # Speichern ohne Zutaten-Änderung
    assert [i["name"] for i in r["items"]] == names  # (Laden beim Start: test_old_quantities_tidied_on_load)


async def test_recipe_multiple_photos(hass, setup):
    """📷 Rezepte können mehrere Fotos haben – und beim Löschen gehen alle mit."""
    import base64

    m = mgr(hass)
    r = m.add_recipe("Kuchen", [{"name": "Mehl"}])
    key = f"rezept#{r['id']}"
    data = base64.b64encode(JPEG).decode()
    await m.async_set_photo(key, data)
    await m.async_set_photo(key, data, add=True)
    await m.async_set_photo(key, data, add=True)
    assert m.as_dict()["photo_counts"][key] == 3
    await m.async_remove_photo(key, 1)
    assert m.as_dict()["photo_counts"][key] == 2
    m.remove_recipe(r["id"])
    await hass.async_block_till_done()
    assert key not in m.photos


async def test_recipe_servings_and_overrides(hass, setup, hass_ws_client):
    """👥 Rezept für x Personen; beim Draufsetzen angepasste Menge und gewähltes Geschäft."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.add_group("stores", "Testmarkt")
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/add", "name": "Nudeln", "servings": 4,
                            "items": [{"name": "Nudeln", "quantity": "500 g"}, {"name": "Tomaten", "quantity": "2x"}]})
    res = await client.receive_json()
    assert res["success"] and res["result"]["servings"] == 4
    rid = res["result"]["id"]
    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/apply", "recipe_id": rid, "items": [0, 1],
                            "overrides": {"0": {"quantity": "750 g", "store_id": aldi["id"]}, "1": {"quantity": "3x", "store_id": ""}}})
    res = await client.receive_json()
    assert res["success"], res
    got = {i["name"]: i for i in m.items if i["recipe_id"] == rid}
    assert got["Nudeln"]["quantity"] == "750 g" and got["Nudeln"]["store_id"] == aldi["id"]
    assert got["Tomaten"]["quantity"] == "3x" and got["Tomaten"]["store_id"] is None
    await client.send_json({"id": 3, "type": "einkaufsliste/recipe/update", "recipe_id": rid, "servings": None})
    assert (await client.receive_json())["result"]["servings"] is None
    assert m.recipe_by_id(rid)["servings_unit"] == "persons"
    await client.send_json({"id": 4, "type": "einkaufsliste/recipe/update", "recipe_id": rid, "servings": 1, "servings_unit": "trays"})
    res = (await client.receive_json())["result"]
    assert res["servings"] == 1 and res["servings_unit"] == "trays"


async def test_recipe_groups(hass, setup, hass_ws_client):
    """🏷️ Rezept-Gruppen: Start-Liste, eigene Gruppe mit Icon, Löschen nimmt die Gruppe aus den Rezepten."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    names = [g["name"] for g in m.as_dict()["recipe_groups"]]
    assert names[:3] == ["Fisch", "Fleisch", "Geflügel"] and "Gebäck" in names
    fisch = m.recipe_groups[0]
    assert fisch["icon"] == "mdi:fish"
    await client.send_json({"id": 1, "type": "einkaufsliste/group/add", "kind": "recipe_groups", "name": "grillen", "icon": "grill"})
    grill = (await client.receive_json())["result"]
    assert grill["name"] == "Grillen" and grill["icon"] == "mdi:grill"
    r = m.add_recipe("Würstchen", [{"name": "Bratwurst"}], group=grill["id"])
    assert r["group"] == grill["id"]
    m.update_recipe(r["id"], group="gibtsnicht")
    assert r["group"] is None
    m.update_recipe(r["id"], group=grill["id"])
    await client.send_json({"id": 2, "type": "einkaufsliste/group/remove", "kind": "recipe_groups", "group_id": grill["id"]})
    assert (await client.receive_json())["success"]
    assert r["group"] is None and m.recipe_by_id(r["id"]) is not None


async def test_photo_order_and_main(hass, setup, hass_ws_client):
    """↔️ Foto-Reihenfolge ändern, ⭐ Hauptfoto festlegen."""
    import base64

    client = await hass_ws_client(hass)
    m = mgr(hass)
    data = base64.b64encode(JPEG).decode()
    for _ in range(3):
        await m.async_set_photo("Käse|gouda", data, add=True)
    ids = m._photo_ids(m.photos["käse|gouda"])
    await client.send_json({"id": 1, "type": "einkaufsliste/photo/move", "name": "Käse|Gouda", "index": 2, "to": 0})
    assert (await client.receive_json())["success"]
    assert m._photo_ids(m.photos["käse|gouda"]) == [ids[2], ids[0], ids[1]]
    await client.send_json({"id": 2, "type": "einkaufsliste/photo/move", "name": "Käse|Gouda", "index": 0, "to": 1})
    assert (await client.receive_json())["success"]
    assert m._photo_ids(m.photos["käse|gouda"]) == [ids[0], ids[2], ids[1]]


async def test_check_and_repair(hass, setup, hass_ws_client):
    """✅ Alles ok?: jeder Fund einzeln, mit Erklärung; repariert wird nur, was ausgewählt ist – wie gewählt."""
    import base64

    client = await hass_ws_client(hass)
    m = mgr(hass)
    await m.async_check(fix=True)  # Reste anderer Tests im gemeinsamen Foto-Ordner wegräumen
    await client.send_json({"id": 1, "type": "einkaufsliste/check"})
    res = (await client.receive_json())["result"]
    assert res["count"] == 0, res["problems"]
    netto, aldi = m.stores[0]["id"], m.stores[1]["id"]
    milk = m.add_item("Milch", store_id=aldi, category_id=None)  # ausdrücklich ohne Kategorie
    milk["store_id"] = "weg"  # Geschäft gelöscht
    r = m.add_recipe("Kuchen", [{"name": "Mehl"}], group="fisch")
    r["group"] = "weg"
    await m.async_set_photo("Brot", base64.b64encode(JPEG).decode())
    m._photo_path(m.photos["brot"]["id"]).unlink()
    await m.async_set_photo("rezept#gibtsnicht", base64.b64encode(JPEG).decode())
    await client.send_json({"id": 2, "type": "einkaufsliste/check"})
    res = (await client.receive_json())["result"]
    ids = {e["id"]: e for e in res["items"]}
    assert res["fixed"] == 0
    # Jeder Fund sagt genau, was los ist und wie repariert wird
    assert set(ids) >= {"photo_missing:brot", "photo_recipe:rezept#gibtsnicht", f"rgroup:{r['id']}",
                        f"nostore:{milk['id']}", "nocat:mehl", "nocat:milch"}, list(ids)
    assert all(e["text"] and e["how"] for e in res["items"])
    ns = ids[f"nostore:{milk['id']}"]
    assert "Milch" in ns["text"] and ns["default"] == aldi  # Vorschlag: wie zuletzt
    assert {o["value"] for o in ns["options"]} == {s["id"] for s in m.stores} | {"__delete__"}
    assert ids["nocat:mehl"]["default"] == m.find_category("Vorrat & Konserven")

    # Nur zwei Sachen reparieren, und zwar mit eigener Wahl
    await client.send_json({"id": 3, "type": "einkaufsliste/check", "fixes": {
        f"nostore:{milk['id']}": netto,               # nicht der Vorschlag Aldi, sondern Netto
        "nocat:mehl": m.find_category("Backwaren"),     # andere Kategorie als vorgeschlagen
    }})
    res = (await client.receive_json())["result"]
    assert res["fixed"] == 2
    assert milk["store_id"] == netto
    assert r["items"][0]["category_id"] == m.find_category("Backwaren")
    assert r["group"] == "weg" and "brot" in m.photos  # nicht ausgewählt -> unverändert

    # Der Rest mit den Vorschlägen
    await client.send_json({"id": 4, "type": "einkaufsliste/check", "fix": True})
    res = (await client.receive_json())["result"]
    assert res["fixed"] >= 3
    assert "brot" not in m.photos and "rezept#gibtsnicht" not in m.photos
    assert milk["category_id"] == m.find_category("Kühlregal & Milch")
    # Gruppe hat keinen Vorschlag -> bleibt, bis man selbst wählt
    await client.send_json({"id": 5, "type": "einkaufsliste/check"})
    res = (await client.receive_json())["result"]
    assert [e["id"] for e in res["items"]] == [f"rgroup:{r['id']}"], res["problems"]
    await client.send_json({"id": 6, "type": "einkaufsliste/check", "fixes": {f"rgroup:{r['id']}": ""}})
    assert (await client.receive_json())["result"]["fixed"] == 1
    assert r["group"] is None
    await client.send_json({"id": 7, "type": "einkaufsliste/check"})
    assert (await client.receive_json())["result"]["count"] == 0


def _prod(m, name, note=None):
    key = f"{name}|{note}".lower() if note else name.lower()
    return next(p for p in m.products() if p["key"] == key)


async def test_products_fallback_priority(hass, setup):
    """Katalog: Kategorie/Geschäft kommen aus Gedächtnis > Liste > Rezept, in dieser Reihenfolge."""
    m = mgr(hass)
    netto, aldi, lidl = m.stores[0]["id"], m.stores[1]["id"], m.stores[2]["id"]
    backwaren = m.find_category("Backwaren")
    tk = m.find_category("TK-Ware")

    # Nur im Rezept bekannt -> Katalog übernimmt das aus dem Rezept.
    m.add_recipe("Kuchen", [{"name": "Mehl", "store_id": lidl, "category_id": backwaren}])
    p = _prod(m, "Mehl")
    assert p["store_id"] == lidl and p["category_id"] == backwaren

    # Ein Artikel auf der Liste hat Vorrang vor dem Rezept.
    item = m.add_item("Mehl", store_id=aldi, category_id=None)
    item["category_id"] = None  # kein Kategorie am Artikel -> Rezept darf hier noch einspringen
    p = _prod(m, "Mehl")
    assert p["store_id"] == aldi  # vom Artikel, nicht vom Rezept
    assert p["category_id"] == backwaren  # kein Artikel-Wert da -> Rezept als Fallback

    # Das Gedächtnis (Verlauf) hat die höchste Priorität von allen.
    m.history["mehl"] = {"name": "Mehl", "count": 3, "store_id": netto, "category_id": tk, "last_used": "x"}
    p = _prod(m, "Mehl")
    assert p["store_id"] == netto and p["category_id"] == tk


async def test_update_product_store_propagation(hass, setup):
    """Katalog hat Vorrang: Geschäft-Änderung zieht Rezepte und abgehakte Artikel mit, offene bleiben stehen."""
    m = mgr(hass)
    netto, aldi = m.stores[0]["id"], m.stores[1]["id"]
    r = m.add_recipe("Kuchen", [{"name": "Zucker", "store_id": netto}])

    offen = m.add_item("Zucker", store_id=netto)
    abgehakt = m.add_item("Zucker", store_id=netto, for_whom="Max")
    abgehakt["checked"] = True

    m.update_product("zucker", store_id=aldi)

    assert r["items"][0]["store_id"] == aldi  # Rezept zieht immer mit
    assert offen["store_id"] == netto  # offen bleibt stehen, damit nichts "springt"
    assert abgehakt["store_id"] == aldi  # abgehakt zieht mit, ist ja schon gekauft


async def test_update_product_store_propagation_merges_duplicate(hass, setup):
    """Zieht ein abgehakter Artikel beim Geschäftswechsel in einen bereits vorhandenen Zwilling, gibt's kein Duplikat."""
    m = mgr(hass)
    netto, aldi = m.stores[0]["id"], m.stores[1]["id"]

    abgehakt = m.add_item("Zucker", store_id=netto)
    abgehakt["checked"] = True
    zwilling = m.add_item("Zucker", store_id=aldi)

    m.update_product("zucker", store_id=aldi)

    zucker_items = [i for i in m.items if i["name"] == "Zucker"]
    assert len(zucker_items) == 1
    assert zucker_items[0]["id"] == zwilling["id"]


async def test_unit_learned_and_catalog(hass, setup, hass_ws_client):
    """📏 Einheit pro Produkt: wird beim direkten Eintragen gemerkt, im Katalog fest einstellbar."""
    from custom_components.einkaufsliste.quantity import apply_unit, is_bare, split_qty_ex, unit_of

    assert unit_of("2 Dosen") == "Dose" and unit_of("3x") == "x" and unit_of("etwas") is None
    assert is_bare("2") and is_bare("1,5") and not is_bare("2x") and not is_bare("2 L")
    assert apply_unit("2x", "Pck.") == "2 Pck." and apply_unit("1 Dose", "x") == "1x" and apply_unit("2", "Dose") == "2 Dosen"
    assert split_qty_ex("2 backpulver") == ("backpulver", "2x", True)
    assert split_qty_ex("2x backpulver") == ("backpulver", "2x", False)

    client = await hass_ws_client(hass)
    m = mgr(hass)
    netto = m.stores[0]["id"]
    # Einmal mit Pck. eingetragen -> gemerkt; beim nächsten Mal reicht die Zahl
    m.add_item("Backpulver", quantity="1 pck", store_id=netto)
    assert m.history_for("Backpulver")["unit"] == "Pck."
    assert m.add_item("2 backpulver", store_id=netto, for_whom="Oma")["quantity"] == "2 Pck."
    assert m.add_item("Backpulver", quantity="3", store_id=netto, for_whom="Opa")["quantity"] == "3 Pck."
    # „2x“ ausdrücklich getippt bleibt x (und wird als neue Einheit gemerkt)
    assert m.add_item("Backpulver", quantity="2x", store_id=netto, for_whom="Tante")["quantity"] == "2x"
    assert m.history_for("Backpulver")["unit"] == "x"
    # Unbekanntes Produkt: nur Zahl -> x
    assert m.add_item("Wasser", quantity="3")["quantity"] == "3x"

    # Aus dem Rezept wird nichts gelernt (Rezepte haben eigene Einheiten)
    r = m.add_recipe("Pudding", [{"name": "Milch", "quantity": "200 ml"}])
    m.apply_recipe(r["id"])
    assert (m.history_for("Milch") or {}).get("unit") is None
    assert m.add_item("Milch", quantity="2")["quantity"] == "2x"

    # Im Katalog fest einstellen -> wird nicht mehr überschrieben
    await client.send_json({"id": 1, "type": "einkaufsliste/product/update", "key": "wasser", "unit": "Flasche"})
    res = await client.receive_json()
    assert res["success"], res
    assert res["result"]["unit"] == "Flasche" and res["result"]["unit_fixed"] is True
    m.add_item("Wasser", quantity="1 L", for_whom="Oma")
    assert m.history_for("Wasser")["unit"] == "Flasche"
    assert m.add_item("Wasser", quantity="2", for_whom="Opa")["quantity"] == "2 Flaschen"
    # Katalog ohne Einheit speichern lässt die Einheit in Ruhe
    m.update_product("wasser", note="Still")
    assert m.history_for("Wasser")["unit"] == "Flasche"
    # „automatisch“ -> wieder lernen
    await client.send_json({"id": 2, "type": "einkaufsliste/product/update", "key": "wasser|still", "unit": None})
    assert (await client.receive_json())["success"]
    assert "unit" not in m.history_for("Wasser") and "unit_fixed" not in m.history_for("Wasser")
    with pytest.raises(ValueError):
        m.update_product("backpulver", unit="Eimer")


async def test_last_quantity_remembered(hass, setup):
    """🔁 Letzte selbst eingetragene Menge wird gemerkt (nicht die aus Rezepten)."""
    m = mgr(hass)
    m.add_item("Milch", quantity="1 L")
    assert m.history_for("Milch")["qty"] == "1 L"
    r = m.add_recipe("Pudding", [{"name": "Milch", "quantity": "500 ml"}])
    m.apply_recipe(r["id"])
    assert m.history_for("Milch")["qty"] == "1 L" and m.history_for("Milch")["unit"] == "L"



async def test_delete_product_and_barcode(hass, setup, hass_ws_client):
    """🗑️ Produkt ganz löschen (Liste + Fotos + Barcodes, Rezepte bleiben mit Hinweis); ▥ Barcode einzeln löschen."""
    import base64

    client = await hass_ws_client(hass)
    m = mgr(hass)
    a = m.add_item("Gewürze", note="Paprika", barcode="111")
    a["checked"] = True
    m.add_item("Gewürze", note="Paprika", for_whom="Oma")
    other = m.add_item("Gewürze", note="Kümmel")
    r = m.add_recipe("Gulasch", [{"name": "Gewürze", "note": "Paprika"}])
    m.learn_barcode("222", "Gewürze", None, None, "Paprika")
    await m.async_set_photo("gewürze|paprika", base64.b64encode(JPEG).decode())

    # Barcode einzeln löschen – Produkt bleibt
    await client.send_json({"id": 1, "type": "einkaufsliste/barcode/remove", "code": "222"})
    assert (await client.receive_json())["success"]
    assert "222" not in m.barcodes and "111" in m.barcodes and "gewürze|paprika" in m.photos

    # Ganz löschen
    res = await m.async_delete_product("gewürze|paprika")
    assert res == {"removed": 2, "recipes": ["Gulasch"]}
    assert [i["note"] for i in m.items if i["name"] == "Gewürze"] == ["Kümmel"] and other in m.items
    assert "111" not in m.barcodes and "gewürze|paprika" not in m.photos
    assert r["items"][0]["note"] == "Paprika"  # Rezept bleibt unverändert


async def test_check_offers_delete(hass, setup):
    """✅ Alles ok?: Produkt ohne Kategorie / Artikel ohne Geschäft lässt sich auch ganz löschen."""
    m = mgr(hass)
    await m.async_check(fix=True)
    x = m.add_item("Quatschprodukt")
    x["category_id"] = None
    x["store_id"] = "gibtsnicht"
    m.history_for("Quatschprodukt")["category_id"] = None
    res = await m.async_check()
    ids = {e["id"]: e for e in res["items"]}
    assert any(o["value"] == "__delete__" for o in ids["nocat:quatschprodukt"]["options"])
    assert any(o["value"] == "__delete__" for o in ids[f"nostore:{x['id']}"]["options"])
    res = await m.async_check(fixes={"nocat:quatschprodukt": "__delete__"})
    assert res["fixed"] == 1 and x not in m.items and m.history_for("Quatschprodukt") is None


async def test_out_of_stock_restarts_cleanup(hass, setup, hass_ws_client, freezer):
    """⇄ „Nächstes Mal wieder hier“: bleibt offen, „war aus“-Datum, Aufräum-Frist startet neu, Abhaken löscht den Hinweis."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    freezer.move_to(datetime(2026, 9, 15, 18, 0, tzinfo=tz()))  # Dienstag eingetragen
    milch = m.add_item("Milch")
    freezer.move_to(datetime(2026, 9, 26, 11, 0, tzinfo=tz()))  # Samstag: war aus
    await client.send_json({"id": 1, "type": "einkaufsliste/item/out", "item_id": milch["id"]})
    assert (await client.receive_json())["success"]
    assert milch["out_at"] and not milch["checked"]
    assert m.log[-1]["a"] == "out"
    # Ohne „war aus“ wäre sie am So 27.09. dran (12 Tage alt) – jetzt erst 7 Tage ab Samstag
    m.cleanup(reference=datetime(2026, 9, 27, 3, 0, tzinfo=tz()), scheduled=True)
    assert not milch["checked"]
    m.cleanup(reference=datetime(2026, 10, 4, 3, 0, tzinfo=tz()), scheduled=True)
    assert milch["checked"] and milch["out_at"] is None
    with pytest.raises(ValueError):
        m.mark_out(milch["id"])  # abgehakt -> geht nicht


async def test_aliases(hass, setup, hass_ws_client):
    """🏷️ Spitznamen: „Tempos“ findet Taschentücher – beim Speichern bleibt aber der getippte Name; Umbenennen/Löschen ziehen mit."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    m.add_item("Taschentücher")
    await client.send_json({"id": 1, "type": "einkaufsliste/product/update", "key": "taschentücher", "aliases": ["Tempos", " tempo ", "Taschentücher"]})
    res = await client.receive_json()
    assert res["success"], res
    assert res["result"]["aliases"] == ["tempo", "tempos"]  # eigener Name wird nicht Spitzname
    assert m.as_dict()["aliases"][0]["name"] == "Taschentücher"
    item = m.add_item("tempos", for_whom="Oma")
    assert item["name"] == "Tempos"  # 🏷️ nur zum Finden – nichts wird umgeschrieben
    r = m.add_recipe("Schnupfen-Set", [{"name": "2 tempo"}])
    assert r["items"][0]["name"] == "Tempo" and r["items"][0]["quantity"] == "2x"
    # Umbenennen zieht die Spitznamen mit
    m.update_product("taschentücher", name="Papiertaschentücher")
    assert any(a["alias"] == "tempos" and a["name"] == "Papiertaschentücher" for a in m.as_dict()["aliases"])
    # Ganz löschen nimmt sie mit
    await m.async_delete_product("papiertaschentücher")
    assert m.aliases == {}


async def test_alias_never_rewrites_recipe(hass: HomeAssistant, setup) -> None:
    """🏷️ „Gurken“ ist Spitzname von Cornichons (und weiteren): im Rezept und auf der Liste bleibt „Gurken“ stehen."""
    m = mgr(hass)
    m.add_item("Cornichons")
    m.add_item("Salatgurke")
    m.set_aliases("cornichons", ["Gurken"])
    m.set_aliases("salatgurke", ["Gurken"])
    r = m.add_recipe("Rolladen", [{"name": "Cornichons"}, {"name": "Senf"}])
    items = [dict(i) for i in r["items"]]
    items[0]["name"] = "Gurken"
    r = m.update_recipe(r["id"], items=items)
    assert [i["name"] for i in r["items"]] == ["Gurken", "Senf"]
    r = m.update_recipe(r["id"], items=[dict(i) for i in r["items"]])  # nochmal speichern: springt nicht zurück
    assert r["items"][0]["name"] == "Gurken"
    assert m.add_item("gurken")["name"] == "Gurken"
    # 🔎 Finden klappt weiter: der Spitzname hängt an beiden Produkten
    assert sorted(a["name"] for a in m.as_dict()["aliases"] if a["alias"] == "gurken") == ["Cornichons", "Salatgurke"]


def test_convert_foreign_units():
    """⚖️ Umrechnen beim Rezept-Import: cup, oz, lb, tbsp, °F."""
    from custom_components.einkaufsliste.convert import convert_temps
    from custom_components.einkaufsliste.recipe_import import parse_line, parse_text

    got = {line: parse_line(line)["quantity"] for line in (
        "1 cup flour", "2 cups sugar", "1 1/2 cups milk", "8 oz cheddar cheese", "1 lb ground beef",
        "2 tbsp olive oil", "1 tsp salt", "2 sticks butter", "200 g Mehl", "3 Eier")}
    assert got == {
        "1 cup flour": "125 g", "2 cups sugar": "400 g", "1 1/2 cups milk": "360 ml", "8 oz cheddar cheese": "225 g",
        "1 lb ground beef": "455 g", "2 tbsp olive oil": "2 EL", "1 tsp salt": "1 TL", "2 sticks butter": "225 g",
        "200 g Mehl": "200 g", "3 Eier": "3x"}
    assert parse_text("1 cup of chopped nuts")[0] == {"name": "Chopped nuts", "quantity": "140 g", "note": None}
    assert convert_temps("Bake at 350°F, then 425 degrees F.") == "Bake at 175 °C, then 220 °C."


def test_import_x_multiplier():
    """„1x Milch“ / „2 x Eier“: das x gehört zur Menge und bleibt nicht als „X Milch“ im Namen hängen."""
    from custom_components.einkaufsliste.recipe_import import parse_line

    assert parse_line("1x Milch") == {"name": "Milch", "quantity": "1x", "note": None}
    assert parse_line("2 x Eier")["name"] == "Eier"
    assert parse_line("3× Tomaten")["quantity"] == "3x"
    assert parse_line("200 g Mehl")["quantity"] == "200 g"
    assert parse_line("Xylit 100 g")["name"] == "Xylit 100 g"


async def test_recipe_proposals(hass, setup):
    """💡 Rezept-Vorschläge: vorschlagen, ablehnen (bleibt als ✖), sofort löschen, freigeben."""
    m = mgr(hass)
    p = m.add_proposal("Omas Kuchen", None, "Sandra", "1x Milch\n200 g Mehl", "Umluft 180 °C, 25 Min", "Alles verrühren.")
    assert [x["name"] for x in m.proposals] == ["Omas Kuchen"] and p["ingredients"].startswith("1x Milch")
    with pytest.raises(ValueError):
        m.add_proposal("Leer", None, None, "", "", "")  # ohne Zutaten und Zubereitung geht es nicht
    with pytest.raises(ValueError):
        m.delete_proposal(p["id"])  # wartende Vorschläge löscht man nicht einfach weg
    await m.async_reject_proposal(p["id"])
    assert m.proposals[0]["status"] == "rejected" and m.proposals[0]["ingredients"] == ""
    m.delete_proposal(p["id"])
    assert m.proposals == []
    q = m.add_proposal("Pizza", "200 g Mehl\nZubereitung\nBacken.", "Jamila")
    r = m.add_recipe("Pizza", [{"name": "Mehl", "quantity": "200 g"}])
    m.accept_proposal(q["id"], r["id"])
    assert m.proposals == []


async def test_backup_roundtrip(hass, setup, hass_client):
    """💾 Sicherung herunterladen und wieder einspielen – samt Fotos."""
    import base64

    client = await hass_client()
    m = mgr(hass)
    m.add_item("Sicherungs-Milch", note="Bio")
    m.add_recipe("Sicherungs-Kuchen", [{"name": "Mehl", "quantity": "500 g"}])
    await m.async_set_photo("sicherungs-milch|bio", base64.b64encode(JPEG).decode())
    resp = await client.get("/api/einkaufsliste/sicherung")
    assert resp.status == 200 and resp.headers["Content-Type"] == "application/zip"
    backup = await resp.read()
    # alles durcheinanderbringen …
    m.items.clear()
    m.recipes.clear()
    await m.async_remove_photo("sicherungs-milch|bio")
    assert "sicherungs-milch|bio" not in m.photos
    # … und zurückholen
    resp = await client.post("/api/einkaufsliste/sicherung", data=backup)
    res = await resp.json()
    assert resp.status == 200, res
    assert res["photos"] == 1
    assert [i["name"] for i in m.items] == ["Sicherungs-Milch"] and m.recipes[0]["name"] == "Sicherungs-Kuchen"
    assert "sicherungs-milch|bio" in m.photos and m._photo_path(m.photos["sicherungs-milch|bio"]["id"]).exists()
    bad = await client.post("/api/einkaufsliste/sicherung", data=b"kein zip")
    assert bad.status == 400


async def test_recipe_file_import(hass, setup, hass_ws_client):
    """📄 Rezepte aus einer Datei: Text mit „# Name“, CSV und JSON."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    text = """# Pfannkuchen
250 g Mehl
3 Eier
500 ml Milch
Zubereitung:
Alles verrühren.
In der Pfanne backen.

# Pancakes (US)
1 cup flour
2 tbsp sugar
"""
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/import_file", "text": text, "filename": "kochbuch.txt"})
    res = await client.receive_json()
    assert res["success"], res
    assert res["result"]["added"] == 2
    pf = next(r for r in m.recipes if r["name"] == "Pfannkuchen")
    assert [i["name"] for i in pf["items"]] == ["Mehl", "Eier", "Milch"] and pf["steps"] == "Alles verrühren.\nIn der Pfanne backen."
    us = next(r for r in m.recipes if r["name"] == "Pancakes (US)")
    assert {i["name"]: i["quantity"] for i in us["items"]} == {"Flour": "125 g", "Sugar": "2 EL"}
    # CSV – gleicher Name bekommt „(Import)“
    csv_text = "Rezept;Menge;Zutat;Notiz\nPfannkuchen;1 Prise;Salz;\nSalat;1;Gurke;Bio\n"
    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/import_file", "text": csv_text, "filename": "r.csv"})
    res = (await client.receive_json())["result"]
    assert res["added"] == 2 and "Pfannkuchen (Import)" in res["names"]
    salat = next(r for r in m.recipes if r["name"] == "Salat")
    assert salat["items"][0] == {**salat["items"][0], "name": "Gurke", "quantity": "1x", "note": "Bio"}
    # JSON
    import json as _json
    js = _json.dumps([{"name": "Tee", "items": ["1 Beutel Pfefferminztee"], "steps": ["Wasser kochen"]}])
    await client.send_json({"id": 3, "type": "einkaufsliste/recipe/import_file", "text": js, "filename": "r.json"})
    assert (await client.receive_json())["result"]["added"] == 1
    await client.send_json({"id": 4, "type": "einkaufsliste/recipe/import_file", "text": "nix", "filename": "x.txt"})
    assert not (await client.receive_json())["success"]


async def test_import_from_other_apps(hass, setup, hass_ws_client):
    """🔁 Aus anderen Apps: Text (Bring!/Keep teilen) und HA-To-do-Listen."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.stores[1]["id"]
    text = "Einkauf:\n☐ Milch\n☑ Brot\n- [ ] 2 Äpfel\n- [x] Käse\n• Butter\n"
    await client.send_json({"id": 1, "type": "einkaufsliste/import/text", "text": text, "store_id": aldi})
    res = await client.receive_json()
    assert res["success"], res
    assert res["result"] == {"added": 3, "skipped": 2}
    assert {(i["name"], i["quantity"], i["store_id"]) for i in m.items} == {("Milch", "1x", aldi), ("Äpfel", "2x", aldi), ("Butter", "1x", aldi)}

    # HA-To-do-Liste (hier die eingebaute HA-Einkaufsliste)
    await _setup_shopping_list(hass)
    await hass.services.async_call("todo", "add_item", {"entity_id": "todo.einkaufsliste", "item": "Kaffee"}, blocking=True)
    await hass.services.async_call("todo", "add_item", {"entity_id": "todo.einkaufsliste", "item": "3 Joghurt"}, blocking=True)
    await client.send_json({"id": 2, "type": "einkaufsliste/import/todo_lists"})
    lists = (await client.receive_json())["result"]
    assert any(x["entity_id"] == "todo.einkaufsliste" for x in lists)
    await client.send_json({"id": 3, "type": "einkaufsliste/import/todo", "entity_id": "todo.einkaufsliste"})
    res = await client.receive_json()
    assert res["success"], res
    assert res["result"]["added"] == 2
    assert any(i["name"] == "Joghurt" and i["quantity"] == "3x" for i in m.items)


@pytest.mark.english
async def test_english_defaults(hass: HomeAssistant, setup) -> None:
    """🌍 Home Assistant auf Englisch: Start-Geschäfte, Kategorien und Gruppen auf Englisch, Wörterbuch und Einheiten verstehen Englisch."""
    m = mgr(hass)
    assert [c["name"] for c in m.categories][:3] == ["Fruit & vegetables", "Bakery", "Dairy & chilled"]
    assert "Supermarket" in [s["name"] for s in m.stores]
    assert any(g["name"] == "Poultry" for g in m.recipe_groups)
    cat = {c["id"]: c["name"] for c in m.categories}
    assert cat[m.guess_category("Milk")] == "Dairy & chilled"
    assert cat[m.guess_category("Frozen pizza")] == "Frozen"
    assert cat[m.guess_category("Toilet paper")] == "Household"
    item = m.add_item("Tomatoes 2 cans", store_id=m.stores[0]["id"])
    assert (item["name"], item["quantity"]) == ("Tomatoes", "2 Dosen")
    from custom_components.einkaufsliste.quantity import norm_qty
    assert norm_qty("3 tbsp") == "3 EL"


async def test_more_sensors(hass: HomeAssistant, setup) -> None:
    """📊 Sensor pro Geschäft, Ja/Nein „Etwas zu kaufen“ und „Zuletzt eingetragen“."""
    m = mgr(hass)
    aldi = next(s for s in m.stores if s["name"] == "Aldi")
    assert hass.states.get("binary_sensor.einkaufsliste_etwas_zu_kaufen").state == "off"
    assert hass.states.get("sensor.einkaufsliste_aldi").state == "0"
    with m.acting("Anna", None, "card"):
        m.add_item("Milch", store_id=aldi["id"], quantity="2 L", note="Laktosefrei")
    await hass.async_block_till_done()
    st = hass.states.get("sensor.einkaufsliste_aldi")
    assert st.state == "1" and st.attributes["artikel"] == ["2 L Milch · Laktosefrei"]
    assert hass.states.get("binary_sensor.einkaufsliste_etwas_zu_kaufen").state == "on"
    last = hass.states.get("sensor.einkaufsliste_zuletzt_eingetragen")
    assert last.state == "Milch"
    assert last.attributes["von"] == "Anna" and last.attributes["geschaeft"] == "Aldi" and last.attributes["menge"] == "2 L"
    # 🛍️ Abhaken: Ereignis + Sensor „zuletzt gekauft“
    bought: list = []
    hass.bus.async_listen("einkaufsliste_item_bought", lambda ev: bought.append(ev.data))
    assert hass.states.get("sensor.einkaufsliste_zuletzt_gekauft").state == "unknown"
    milch = next(i for i in m.items if i["name"] == "Milch")
    with m.acting("Berta", None, "card"):
        m.set_checked(milch["id"], True, by="Berta")
    await hass.async_block_till_done()
    assert len(bought) == 1 and bought[0]["name"] == "Milch" and bought[0]["bought_by"] == "Berta" and bought[0]["store"] == "Aldi"
    gk = hass.states.get("sensor.einkaufsliste_zuletzt_gekauft")
    assert gk.state == "Milch" and gk.attributes["von"] == "Berta" and gk.attributes["geschaeft"] == "Aldi"
    with m.acting("Berta", None, "card"):
        m.set_checked(milch["id"], False, undo=True)  # Rückgängig löst nichts aus
    await hass.async_block_till_done()
    assert len(bought) == 1
    # neues Geschäft -> neuer Sensor, gelöscht -> weg
    kl = m.add_group("stores", "Kaufland")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.einkaufsliste_kaufland").state == "0"
    m.remove_group("stores", kl["id"])
    await hass.async_block_till_done()
    assert hass.states.get("sensor.einkaufsliste_kaufland") is None


async def test_store_sensor_offers_attribute(hass: HomeAssistant, setup) -> None:
    """🏷️ Geschäfts-Sensor: Attribut „angebote“ mit Preis/ab/bis/Händler, „artikel“ bleibt unverändert."""
    m = mgr(hass)
    aldi = next(s for s in m.stores if s["name"] == "Aldi")
    m.add_item("Milch", store_id=aldi["id"], quantity="2 L")
    m.take_offer({"p": 1.99, "from": "2099-01-05", "to": "2099-01-10", "r": "Aldi", "d": "Dinkelbrötchen"}, name="Gibtsnicht", store_id=aldi["id"])
    await hass.async_block_till_done()
    st = hass.states.get("sensor.einkaufsliste_aldi")
    assert st.state == "2" and "2 L Milch" in st.attributes["artikel"] and any("Dinkelbrötchen" in x for x in st.attributes["artikel"])
    assert st.attributes["angebote"] == [{"artikel": "Dinkelbrötchen", "preis": 1.99, "ab": "2099-01-05", "bis": "2099-01-10", "haendler": "Aldi", "waehrung": "EUR"}]


async def test_pin_typos_and_brackets(hass: HomeAssistant, setup, hass_ws_client) -> None:
    """🔒 PIN, 🧠 Tippfehler lernen, „Milch (2)“ erkennen."""
    m = mgr(hass)
    client = await hass_ws_client(hass)
    # PIN
    assert m.as_dict()["settings"]["pin"] is False
    await client.send_json({"id": 1, "type": "einkaufsliste/pin/set", "pin": "12a4"})
    assert not (await client.receive_json())["success"]
    await client.send_json({"id": 2, "type": "einkaufsliste/pin/set", "pin": "2310"})
    assert (await client.receive_json())["success"]
    assert m.as_dict()["settings"]["pin"] is True and "2310" not in (m.pin_hash or "")
    await client.send_json({"id": 3, "type": "einkaufsliste/pin/check", "pin": "0000"})
    assert (await client.receive_json())["result"] == {"ok": False}
    await client.send_json({"id": 4, "type": "einkaufsliste/pin/check", "pin": "2310"})
    assert (await client.receive_json())["result"] == {"ok": True}
    await client.send_json({"id": 5, "type": "einkaufsliste/pin/set", "pin": "9999", "old": "1111"})
    assert not (await client.receive_json())["success"]
    m.clear_pin()
    assert m.as_dict()["settings"]["pin"] is False
    # Tippfehler: erst beim 2. Mal
    assert m.learn_typo("Mlich", "Milch") == {"learned": False, "count": 1}
    assert m.add_item("Mlich")["name"] == "Mlich"
    assert m.learn_typo("mlich", "Milch")["learned"] is True
    assert m.as_dict()["typos"] == {"mlich": "Milch"}
    item = m.add_item("Mlich", store_id=m.stores[0]["id"])
    assert item["name"] == "Milch"
    m.forget_typo("mlich")
    assert m.as_dict()["typos"] == {}
    # Mengen in Klammern
    it = m.add_item("Joghurt (4)", store_id=m.stores[0]["id"])
    assert (it["name"], it["quantity"]) == ("Joghurt", "4x")
    it = m.add_item("Kinder (Oma)")
    assert it["name"] == "Kinder (Oma)" and it.get("quantity") == "1x"


async def test_offline_app_pages(hass: HomeAssistant, setup, hass_client_no_auth) -> None:
    """📱 Die Offline-App ist ohne Anmeldung erreichbar (enthält keine Daten), mit Offline-Speicher."""
    client = await hass_client_no_auth()
    r = await client.get("/einkaufsliste/app/")
    assert r.status == 200 and "text/html" in r.headers["Content-Type"]
    body = await r.text()
    assert "__EL_VERSION__" not in body and "/auth/authorize" in body
    r = await client.get("/einkaufsliste/app/sw.js")
    assert r.status == 200 and r.headers.get("Service-Worker-Allowed") == "/einkaufsliste/app/"
    assert "el-queue" in await r.text()  # 🔄 im Hintergrund nachschicken
    r = await client.get("/einkaufsliste/app/manifest.webmanifest")
    man = await r.json()
    assert r.status == 200 and man["start_url"] == "/einkaufsliste/app/"
    assert [x["url"].split("=")[-1] for x in man["shortcuts"]] == ["add", "shop", "scan"]  # 📱 Schnellmenü
    r = await client.get("/einkaufsliste/app/../manifest.json")
    assert r.status == 404
    r = await client.get("/einkaufsliste/app", allow_redirects=False)
    assert r.status == 302 and r.headers["Location"] == "/einkaufsliste/app/"
    # 📁 alles unter /einkaufsliste/ (Reverse Proxy: /einkaufsliste/*, /auth/*, /api/* reichen) – der alte Pfad bleibt für Dashboards
    body = await (await client.get("/einkaufsliste/app/")).text()
    assert "/einkaufsliste/files/einkaufsliste-card.js" in body and "/einkaufsliste_files/" not in body
    assert "/auth/login_flow" in body  # 🔑 eigene Anmeldung, ohne die HA-Anmeldeseite
    sw = await (await client.get("/einkaufsliste/app/sw.js")).text()
    assert "/einkaufsliste_files/einkaufsliste" not in sw and "/einkaufsliste/files/einkaufsliste-card.js" in sw
    for path in ("/einkaufsliste/files/einkaufsliste-card.js", "/einkaufsliste_files/einkaufsliste-card.js", "/einkaufsliste/files/einkaufsliste-en.json"):
        r = await client.get(path)
        assert r.status == 200, path
    r = await client.get("/einkaufsliste/app/icons.json")
    assert r.status == 200
    icons = await r.json()
    assert "cart" in icons and icons["cart"].startswith("M")
    assert "einkaufsliste-card.js" in body  # 📱 in der App steckt dieselbe Karte
    r = await client.get("/einkaufsliste/app/zxing.min.js")  # 📷 Barcode-Leser für Handys ohne eingebauten
    assert r.status == 200 and "javascript" in r.headers["Content-Type"]
    assert "MultiFormatReader" in await r.text()
    assert "bar_code/scan" in body and "hasBarCodeScanner" in body  # 📷 Kamera-Scanner in der App


async def test_scanned_stores_private_labels(hass: HomeAssistant, setup) -> None:
    """📷 Neu gescannt im Katalog, 🏪 mehrere Geschäfte pro Produkt, 🏷️ Eigenmarken."""
    from custom_components.einkaufsliste.barcode import private_label_store
    m = mgr(hass)
    aldi = next(s for s in m.stores if s["name"] == "Aldi")
    netto = next(s for s in m.stores if s["name"] == "Netto")
    dm = next(s for s in m.stores if s["name"] == "DM")
    # Eigenmarken
    assert private_label_store(m, "Milsani, Aldi") == (aldi["id"], "Aldi")
    assert private_label_store(m, "Balea") == (dm["id"], "DM")
    assert private_label_store(m, "K-Classic") == (None, None)  # kein Kaufland angelegt
    lidl = next(s for s in m.stores if s["name"] == "Lidl")
    assert private_label_store(m, "Wagner", ["en:lidl"]) == (lidl["id"], "Lidl")  # Datenbank kennt nur Lidl
    assert private_label_store(m, "Wagner", ["en:lidl", "en:rewe"]) == (None, None)  # überall zu haben
    m.update_group("stores", netto["id"], brands="Hausmarke X, Biobio")
    assert private_label_store(m, "hausmarke x") == (netto["id"], "Netto")
    # Neu gescannt
    item = m.add_item("H-Milch", store_id=aldi["id"], note="Weihenstephan", barcode="4008452027008")
    prod = next(p for p in m.products() if p["key"] == "h-milch|weihenstephan")
    assert prod["scanned"] is True and m.as_dict()["scanned_new"] == 1
    m.add_item("H-Milch", store_id=netto["id"], note="Weihenstephan", barcode="4008452027008")  # schon bekannt
    m.confirm_scanned("h-milch|weihenstephan")
    assert m.as_dict()["scanned_new"] == 0
    # Gibt's bei: lernt beim Abhaken, im Katalog setzbar
    m.set_checked(item["id"], True)
    assert aldi["id"] in next(p for p in m.products() if p["name"] == "H-Milch")["stores"]
    m.update_product("h-milch|weihenstephan", stores=[aldi["id"], netto["id"], "gibtsnicht"])
    assert m.history["h-milch"]["stores"] == [aldi["id"], netto["id"]]


async def test_missed_counts(hass: HomeAssistant, setup) -> None:
    """📈 Oft nicht bekommen: zählt „war aus“ und ⇄ weg von einem Geschäft."""
    m = mgr(hass)
    aldi = next(s for s in m.stores if s["name"] == "Aldi")
    netto = next(s for s in m.stores if s["name"] == "Netto")
    for _ in range(2):
        it = m.add_item("Butter", store_id=aldi["id"])
        m.mark_out(it["id"])
    m.move_item(it["id"], netto["id"])
    assert m.as_dict()["missed"] == {f"butter|{aldi['id']}": 3}


async def test_zones_mascot_todo_sync(hass: HomeAssistant, setup, hass_ws_client) -> None:
    """📍 mehrere Zonen pro Geschäft, 🛒😊 Maskottchen für alle, 🔁 To-do-Liste automatisch herüberholen."""
    m = mgr(hass)
    aldi = next(s for s in m.stores if s["name"] == "Aldi")
    # 📍 Zonen
    m.update_group("stores", aldi["id"], zones=["zone.aldi_ort", "zone.aldi_stadt", "zone.aldi_ort"])
    assert aldi["zones"] == ["zone.aldi_ort", "zone.aldi_stadt"] and aldi["zone"] == "zone.aldi_ort"
    with pytest.raises(ValueError):
        m.update_group("stores", aldi["id"], zones=["person.anna"])
    m.update_group("stores", aldi["id"], zone="zone.aldi_neu")  # alter Weg: genau eine Zone
    assert aldi["zones"] == ["zone.aldi_neu"]
    m.update_group("stores", aldi["id"], zones=[])
    assert aldi["zones"] == [] and aldi["zone"] is None
    # alte Daten (nur „zone“) werden beim Laden umgebaut
    aldi["zone"] = "zone.alt"
    del aldi["zones"]
    await m.async_save_now()
    await m.async_load()
    aldi = next(s for s in m.stores if s["name"] == "Aldi")
    assert aldi["zones"] == ["zone.alt"]

    # 🛒😊 Maskottchen
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/mascot/set", "on": True})
    assert (await client.receive_json())["success"]
    assert m.as_dict()["settings"]["mascot"] is True

    # 🔁 To-do-Liste (hier die eingebaute HA-Einkaufsliste)
    await _setup_shopping_list(hass)
    await hass.services.async_call("todo", "add_item", {"entity_id": "todo.einkaufsliste", "item": "Kaffee"}, blocking=True)
    netto = next(s for s in m.stores if s["name"] == "Netto")
    await client.send_json({"id": 2, "type": "einkaufsliste/todo_sync/set", "entity_id": "todo.einkaufsliste", "store_id": netto["id"]})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    kaffee = next(i for i in m.items if i["name"] == "Kaffee")
    assert kaffee["store_id"] == netto["id"] and not kaffee["checked"]
    assert hass.states.get("todo.einkaufsliste").state == "0"  # dort gelöscht
    # später Gesagtes kommt von selbst
    await hass.services.async_call("todo", "add_item", {"entity_id": "todo.einkaufsliste", "item": "2 Milch"}, blocking=True)
    await hass.async_block_till_done()
    milch = next(i for i in m.items if i["name"] == "Milch")
    assert milch["quantity"] == "2x" and milch["store_id"] == netto["id"]
    assert hass.states.get("todo.einkaufsliste").state == "0"
    info = m.as_dict()["settings"]["todo_syncs"][0]
    assert info["entity_id"] == "todo.einkaufsliste" and info["count"] == 2 and info["ok"]
    assert m.log[-1]["v"] == "sync"
    # ausschalten
    await client.send_json({"id": 3, "type": "einkaufsliste/todo_sync/set", "entity_id": None})
    assert (await client.receive_json())["success"]
    await hass.services.async_call("todo", "add_item", {"entity_id": "todo.einkaufsliste", "item": "Tee"}, blocking=True)
    await hass.async_block_till_done()
    assert not any(i["name"] == "Tee" for i in m.items)
    assert m.as_dict()["settings"]["todo_syncs"] == []

    # 🏷️ Beschriftungen unter den Icons (für alle)
    assert m.as_dict()["settings"]["labels"] is False
    await client.send_json({"id": 90, "type": "einkaufsliste/labels/set", "on": True})
    assert (await client.receive_json())["success"]
    assert m.as_dict()["settings"]["labels"] is True

async def test_mail_import_and_store_icon(hass: HomeAssistant, setup, hass_ws_client) -> None:
    """📧 Produkte per E-Mail (IMAP-Ereignis) und 🏪 Geschäfts-Icon leer = automatisch."""
    from custom_components.einkaufsliste.mail_import import mail_text
    m = mgr(hass)
    assert mail_text("Milch\n6 Eier\n\n> alt\n-- \nMax\nSignatur") == "Milch\n6 Eier"
    assert mail_text("<html><body><div>Brot</div><div>Käse &amp; Wurst</div></body></html>") == "Brot\nKäse & Wurst"
    assert mail_text("", "Milch, Butter") == "Milch\nButter"
    imap = MockConfigEntry(domain="imap", title="liste@example.com")
    imap.add_to_hass(hass)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/mail/sources"})
    assert (await client.receive_json())["result"] == [{"entry_id": imap.entry_id, "name": "liste@example.com"}]
    await client.send_json({"id": 2, "type": "einkaufsliste/mail/set", "entry_id": imap.entry_id, "senders": []})
    assert not (await client.receive_json())["success"]  # ohne Absender geht's nicht
    aldi = next(s for s in m.stores if s["name"] == "Aldi")
    await client.send_json({"id": 3, "type": "einkaufsliste/mail/set", "entry_id": imap.entry_id, "store_id": aldi["id"],
                            "senders": ["Papa@Example.com, oma@example.com"]})
    assert (await client.receive_json())["success"]
    assert m.mail_import["senders"] == ["papa@example.com", "oma@example.com"]
    ev = {"entry_id": imap.entry_id, "initial": True, "uid": "1", "date": "x", "subject": "Einkauf",
          "sender": "Papa <papa@example.com>", "text": "Kaffee\n2 Joghurt\n\nGesendet von meinem iPhone"}
    hass.bus.async_fire("imap_content", ev)
    await hass.async_block_till_done()
    kaffee = next(i for i in m.items if i["name"] == "Kaffee")
    assert kaffee["store_id"] == aldi["id"] and kaffee["added_by"] == "📧 Papa"
    assert any(i["name"] == "Joghurt" and i["quantity"] == "2x" for i in m.items)
    assert m.log[-1]["v"] == "mail"
    n = len(m.items)
    hass.bus.async_fire("imap_content", ev)  # dieselbe Mail nochmal
    hass.bus.async_fire("imap_content", {**ev, "uid": "2", "sender": "fremd@spam.com", "text": "Bitcoin"})
    await hass.async_block_till_done()
    assert len(m.items) == n
    assert m.as_dict()["settings"]["mail_import"]["count"] == 2
    await client.send_json({"id": 4, "type": "einkaufsliste/mail/set", "entry_id": None})
    assert (await client.receive_json())["success"] and m.mail_import is None
    # 🏪 Icon leer = automatisch
    m.update_group("stores", aldi["id"], icon="baguette")
    assert aldi["icon"] == "mdi:baguette"
    m.update_group("stores", aldi["id"], icon="")
    assert aldi["icon"] is None


async def test_mail_stores_and_after(hass: HomeAssistant, setup) -> None:
    """📧 Geschäft aus Betreff/Überschrift, danach Mail löschen."""
    m = mgr(hass)
    aldi = next(s for s in m.stores if s["name"] == "Aldi")
    dm = next(s for s in m.stores if s["name"] == "DM")
    netto = next(s for s in m.stores if s["name"] == "Netto")
    imap = MockConfigEntry(domain="imap", title="liste@example.com")
    imap.add_to_hass(hass)
    calls = []

    async def _delete(call):
        calls.append(dict(call.data))

    hass.services.async_register("imap", "delete", _delete)
    m.set_mail_import(imap.entry_id, netto["id"], ["ich@example.com"], "delete")
    fire = lambda uid, subject, text: hass.bus.async_fire("imap_content", {  # noqa: E731
        "entry_id": imap.entry_id, "initial": True, "uid": uid, "date": uid, "subject": subject, "sender": "ich@example.com", "text": text})
    fire("10", "Einkauf bei Aldi", "Milch\n2 Brot")
    await hass.async_block_till_done()
    assert next(i for i in m.items if i["name"] == "Milch")["store_id"] == aldi["id"]
    assert not any(i["name"] == "Einkauf bei Aldi" for i in m.items)
    fire("11", "Einkauf", "Butter\nDM:\nZahnpasta\naldi\n6 Eier")
    await hass.async_block_till_done()
    assert next(i for i in m.items if i["name"] == "Butter")["store_id"] == netto["id"]  # eingestelltes Geschäft
    assert next(i for i in m.items if i["name"] == "Zahnpasta")["store_id"] == dm["id"]
    eier = next(i for i in m.items if i["name"] == "Eier")
    assert eier["store_id"] == aldi["id"] and eier["quantity"] == "6x"
    assert [c["uid"] for c in calls] == ["10", "11"] and calls[0]["entry"] == imap.entry_id
    fire("12", "Hallo", "")  # nichts eingetragen -> nicht löschen
    await hass.async_block_till_done()
    assert len(calls) == 2 or calls[-1]["uid"] != "12" or any(i["name"] == "Hallo" for i in m.items)
    with pytest.raises(ValueError):
        m.set_mail_import(imap.entry_id, None, ["ich@example.com"], "weg")


async def test_todo_sync_keep_and_full(hass: HomeAssistant, setup) -> None:
    """🔗 To-do-Liste abgleichen: bei beiden behalten (keep) und voller Abgleich (sync)."""
    import os
    from datetime import timedelta
    from pytest_homeassistant_custom_component.common import async_fire_time_changed
    from homeassistant.util import dt as dt_util
    m = mgr(hass)
    await _setup_shopping_list(hass)
    ent = "todo.einkaufsliste"

    async def todo():
        r = await hass.services.async_call("todo", "get_items", {"entity_id": ent}, blocking=True, return_response=True)
        return {t["summary"]: t for t in r[ent]["items"]}

    async def settle():
        await hass.async_block_till_done()
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=3))
        await hass.async_block_till_done()

    await hass.services.async_call("todo", "add_item", {"entity_id": ent, "item": "Kaffee"}, blocking=True)
    m.set_todo_sync(ent, None, "keep")
    await settle()
    kaffee = next(i for i in m.items if i["name"] == "Kaffee")
    assert (await todo())["Kaffee"]["status"] == "needs_action"  # bleibt drüben
    m.set_checked(kaffee["id"], True)  # bei uns abgehakt -> drüben abgehakt
    await settle()
    assert (await todo())["Kaffee"]["status"] == "completed"
    await hass.services.async_call("todo", "update_item", {"entity_id": ent, "item": "Kaffee", "status": "needs_action"}, blocking=True)
    await settle()
    assert not next(i for i in m.items if i["name"] == "Kaffee")["checked"]  # drüben wieder offen -> bei uns auch
    await hass.services.async_call("todo", "remove_item", {"entity_id": ent, "item": ["Kaffee"]}, blocking=True)
    await settle()
    assert next(i for i in m.items if i["name"] == "Kaffee")["checked"]  # drüben gestrichen -> abgehakt
    # voller Abgleich: Eigenes kommt auch rüber, ohne doppelt zurückzukommen
    m.set_todo_sync(ent, None, "sync")
    m.add_item("Tee", quantity="2x")
    await settle()
    assert "Tee (2x)" in await todo()
    await settle()
    assert len([i for i in m.items if i["name"].lower().startswith("tee")]) == 1
    sy = m.as_dict()["settings"]["todo_syncs"][0]
    assert sy["mode"] == "sync" and "links" not in sy


async def test_move_from_anywhere_relocates(hass: HomeAssistant, setup) -> None:
    """🤷 Aus „Egal wo“ verschieben = einfach umziehen, kein abgehakter Rest bleibt zurück."""
    m = mgr(hass)
    netto, aldi = m.find_store("Netto"), m.find_store("Aldi")
    milch = m.add_item("Milch", quantity="2x")
    new = m.move_item(milch["id"], netto)
    assert new["id"] == milch["id"] and new["store_id"] == netto and not new["checked"]
    assert len([i for i in m.items if i["name"] == "Milch"]) == 1
    # alter abgehakter Eintrag im Ziel wird ersetzt statt doppelt
    old = m.add_item("Kakao", store_id=aldi)
    m.set_checked(old["id"], True)
    kakao = m.add_item("Kakao")
    new = m.move_item(kakao["id"], aldi)
    assert [i["id"] for i in m.items if i["name"] == "Kakao"] == [kakao["id"]] and new["store_id"] == aldi
    # dort schon offen -> zusammenlegen
    m.add_item("Brot", store_id=netto)
    brot = m.add_item("Brot", quantity="3x")
    new = m.move_item(brot["id"], netto)
    assert len([i for i in m.items if i["name"] == "Brot"]) == 1 and new["quantity"] == "3x"
    # zwischen echten Geschäften bleibt „War aus“: alt abgehakt, neu offen
    m.move_item(new["id"], aldi)
    brote = [i for i in m.items if i["name"] == "Brot"]
    assert len(brote) == 2 and {i["checked"] for i in brote} == {True, False}


async def test_mail_glued_text_and_fetch_part(hass: HomeAssistant, setup) -> None:
    """📧 Mail ohne Zeilenumbrüche (Samsung-Mail): Teil selbst holen, Gruß/Signatur weg, „Netto: Milch, Brot“."""
    import base64
    from custom_components.einkaufsliste.mail_import import mail_groups, mail_text
    m = mgr(hass)
    netto = next(s for s in m.stores if s["name"] == "Netto")
    dm = next(s for s in m.stores if s["name"] == "DM")
    assert mail_text("Netto:MilchMit freundlichen Grüßen / Best regardsMax MusterHinweis: vertraulich …") == "Netto:Milch"
    assert mail_text("Hallo Schatz,\nMilch.\nEinen schönen Tag noch!\nLG Max\nMobil 0123") == "Milch"
    assert mail_groups(m, "Netto: Milch, Brot\nDM: Zahnpasta; Seife\n1,5 % Milch", None, None) == [
        (netto["id"], "Milch\nBrot"), (dm["id"], "Zahnpasta\nSeife\n1,5 % Milch")]
    imap = MockConfigEntry(domain="imap", title="liste@example.com")
    imap.add_to_hass(hass)
    asked = []

    async def _part(call):
        asked.append(call.data["part"])
        if call.data["part"] == "0":
            return {"part_data": base64.b64encode("Netto:\nKakao\nButter\n\nViele Grüße\nMax".encode()).decode(),
                    "content_transfer_encoding": "base64", "content_type": "text/plain", "uid": call.data["uid"], "part": "0"}
        return {"part_data": "", "content_transfer_encoding": "7bit"}

    from homeassistant.core import SupportsResponse
    hass.services.async_register("imap", "fetch_part", _part, supports_response=SupportsResponse.ONLY)
    m.set_mail_import(imap.entry_id, None, ["ich@example.com"], "keep")
    hass.bus.async_fire("imap_content", {
        "entry_id": imap.entry_id, "initial": True, "uid": "2", "date": "d", "subject": "", "sender": '"ich" <ich@example.com>',
        "text": "Netto:KakaoButterViele GrüßeMax", "parts": {"0": {"content_type": "text/plain"}, "1": {"content_type": "text/html"}}})
    await hass.async_block_till_done()
    assert "0" in asked
    assert next(i for i in m.items if i["name"] == "Kakao")["store_id"] == netto["id"]
    assert next(i for i in m.items if i["name"] == "Butter")["store_id"] == netto["id"]
    assert not any("Grüße" in i["name"] or i["name"] == "Max" for i in m.items)


async def test_product_remove_logs_user(hass: HomeAssistant, setup, hass_ws_client, hass_admin_user) -> None:
    """👤 „Ganz löschen“ im Verlauf mit Namen statt „Automatisch“."""
    m = mgr(hass)
    m.add_item("Gurke")
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/product/remove", "key": "gurke"})
    assert (await client.receive_json())["success"]
    entry = next(e for e in reversed(m.log) if e["a"] == "remove" and e["n"] == "Gurke")
    assert entry["w"]  # ein Name, nicht leer
    assert m._actor == {}  # danach wieder niemand


async def test_missed_ignores_anywhere_and_hide(hass: HomeAssistant, setup) -> None:
    """📈 Umzug aus „Egal wo“ zählt nicht; ✖ ausgeblendet zählt ab da neu."""
    m = mgr(hass)
    aldi, netto = m.find_store("Aldi"), m.find_store("Netto")
    for _ in range(2):  # 2× aus „Egal wo“ umgezogen
        it = m.add_item("Kakao")
        m.move_item(it["id"], netto)
        m.set_checked(it["id"], True)
    assert not any(k.startswith("kakao|") for k in m.missed_counts())
    for _ in range(2):  # 2× bei Aldi nicht bekommen
        it = m.add_item("Butter", store_id=aldi)
        m.move_item(it["id"], netto)
        m.set_checked(next(i for i in m.items if i["name"] == "Butter" and not i["checked"])["id"], True)
    assert m.missed_counts().get(f"butter|{aldi}") == 2
    m.hide_missed("Butter", aldi)
    assert f"butter|{aldi}" not in m.missed_counts()
    assert f"butter|{aldi}" in m.as_dict()["missed_hidden"]
    with pytest.raises(ValueError):
        m.hide_missed("Butter", "gibtsnicht")


async def test_data_files_brands_and_dictionary(hass: HomeAssistant, setup, tmp_path) -> None:
    """🏷️📖 Eigenmarken und Kategorie-Wörterbuch kommen aus data/*.json – nach Land, ohne Python ergänzbar."""
    import json
    from custom_components.einkaufsliste import barcode
    from custom_components.einkaufsliste.categories import load_dictionary
    assert "milsani" in barcode.private_labels("DE")["aldi"]
    assert "balea" in barcode.private_labels(None)["dm"]  # unbekanntes Land -> alle zusammen
    f = tmp_path / "eigenmarken.json"
    f.write_text(json.dumps({"_info": ["x"], "AT": {"spar": ["S-Budget"]}, "DE": {"aldi": ["milsani"]}}), encoding="utf-8")
    labels = barcode.load_private_labels(f)
    assert labels == {"AT": {"spar": ("s-budget",)}, "DE": {"aldi": ("milsani",)}}
    assert barcode.load_private_labels(tmp_path / "fehlt.json") == {}
    k = tmp_path / "kategorien.json"
    k.write_text(json.dumps({"categories": [{"id": "x", "match": ["kühl"], "words": {"de": ["Milch"], "nl": ["melk"]}}]}), encoding="utf-8")
    assert load_dictionary(k) == [{"key": "x", "match": ["kühl"], "de": ["milch"], "other": ["melk"]}]
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    assert barcode.private_label_store(m, "Milsani")[0] == aldi


async def test_store_cat_order(hass: HomeAssistant, setup, hass_ws_client) -> None:
    """🗺️ Pro Geschäft eigene Kategorien-Reihenfolge – Standard: wie alle (None)."""
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    ids = [c["id"] for c in m.categories]
    assert m.store_by_id(aldi).get("cat_order") is None
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi,
                            "cat_order": [ids[1], ids[0], "gibtsnicht", ids[1]]})
    assert (await client.receive_json())["success"]
    assert m.store_by_id(aldi)["cat_order"] == [ids[1], ids[0]]
    await client.send_json({"id": 2, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "cat_order": None})
    assert (await client.receive_json())["success"]
    assert m.store_by_id(aldi)["cat_order"] is None



async def test_recipe_import_blocks_home_network(hass, setup, hass_ws_client, aioclient_mock, monkeypatch):
    """🔒 Rezept-Link: kein Heimnetz – weder direkt, noch per Umleitung, Bild oder Namen mit privater IP."""
    from custom_components.einkaufsliste import recipe_import
    ips = {"rezepte.example.com": ["93.184.216.34"], "boese.example.com": ["192.168.1.10"], "img.example.com": ["93.184.216.35"]}
    monkeypatch.setattr(recipe_import, "_resolve", lambda host, port: ips.get(host, ["10.0.0.1"]))
    client = await hass_ws_client(hass)
    for n, url in enumerate(["http://192.168.1.1/x", "http://router/x", "http://[::ffff:127.0.0.1]/x", "https://boese.example.com/x"], 1):
        await client.send_json({"id": n, "type": "einkaufsliste/recipe/import", "text": url})
        assert not (await client.receive_json())["success"], url
    # Umleitung ins Heimnetz wird nicht verfolgt
    aioclient_mock.get("https://rezepte.example.com/weiter", status=302, headers={"Location": "http://192.168.1.1/admin"})
    await client.send_json({"id": 10, "type": "einkaufsliste/recipe/import", "text": "https://rezepte.example.com/weiter"})
    assert not (await client.receive_json())["success"]
    assert not any("192.168" in str(c[1]) for c in aioclient_mock.mock_calls)
    # Rezeptbild aus dem Heimnetz wird nicht geladen, das Rezept selbst schon
    page = """<script type="application/ld+json">{"@type":"Recipe","name":"Suppe","image":"https://boese.example.com/bild.jpg",
      "recipeIngredient":["1 Karotte"]}</script>"""
    aioclient_mock.get("https://rezepte.example.com/suppe", text=page)
    await client.send_json({"id": 11, "type": "einkaufsliste/recipe/import", "text": "https://rezepte.example.com/suppe"})
    res = await client.receive_json()
    assert res["success"] and res["result"]["image"] is None
    assert not any("boese" in str(c[1]) for c in aioclient_mock.mock_calls)


async def test_mail_and_sync_admin_only(hass: HomeAssistant, setup, hass_ws_client, hass_read_only_access_token) -> None:
    """🔒 E-Mail- und To-do-Abgleich einstellen dürfen nur Admins."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    for n, msg in enumerate([{"type": "einkaufsliste/mail/set", "entry_id": None},
                             {"type": "einkaufsliste/mail/sources"},
                             {"type": "einkaufsliste/todo_sync/set", "entity_id": "todo.x"}], 1):
        await client.send_json({"id": n, **msg})
        res = await client.receive_json()
        assert not res["success"] and res["error"]["code"] == "unauthorized", msg


async def test_move_to_anywhere_and_check_at_store(hass: HomeAssistant, setup) -> None:
    """🤷 Nach „Egal wo“ schieben, im Geschäft abhaken -> gehört dorthin; wieder drauf -> dort."""
    m = mgr(hass)
    edeka_like, netto = m.find_store("Aldi"), m.find_store("Netto")
    tee = m.add_item("Tee", store_id=netto)
    moved = m.move_item(tee["id"], None)
    assert moved["id"] == tee["id"] and moved["store_id"] is None and len([i for i in m.items if i["name"] == "Tee"]) == 1
    assert m.log[-1]["d"] == "Netto → Egal wo"
    m.set_checked(tee["id"], True, at_store=edeka_like)
    assert tee["checked"] and tee["store_id"] == edeka_like
    m.set_checked(tee["id"], False)
    assert not tee["checked"] and tee["store_id"] == edeka_like  # wieder drauf: da, wo zuletzt gekauft
    # alter abgehakter Eintrag im Geschäft wird ersetzt, nicht verdoppelt
    alt = m.add_item("Saft", store_id=edeka_like)
    m.set_checked(alt["id"], True)
    saft = m.add_item("Saft")
    m.set_checked(saft["id"], True, at_store=edeka_like)
    assert [i["id"] for i in m.items if i["name"] == "Saft"] == [saft["id"]]


async def test_offers_marktguru(hass: HomeAssistant, setup, aioclient_mock) -> None:
    """🏷️ Angebote: Schlüssel von der Webseite holen (nicht im Code), passende Angebote zu offenen Artikeln."""
    from custom_components.einkaufsliste import offers as mod
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    assert mod.key_candidates('headers:{"x-apikey":"ABCDEFGHIJKLMNOP"}') == ["ABCDEFGHIJKLMNOP"]
    assert mod.matches("Butter", {"product": {"name": "Deutsche Markenbutter"}, "description": ""})
    assert not mod.matches("Milch", {"product": {"name": "Milchschnitte"}, "description": ""})
    assert mod.matches("Tomaten", {"product": {"name": "Rispentomate"}, "description": ""})
    with pytest.raises(ValueError):
        m.set_offers(True, "12")
    m.add_item("Butter", store_id=aldi)
    m.add_item("Zahnpasta")
    aioclient_mock.get("https://www.marktguru.de/", text='<html><script src="/app.js"></script></html>')
    aioclient_mock.get("https://www.marktguru.de/app.js", text='const c={apiKey:"GEHEIMERSCHLUESSEL1"}')
    offer = {"id": 7, "price": 1.79, "oldPrice": 2.49, "product": {"name": "Markenbutter"}, "brand": {"name": "Kerrygold"},
             "advertisers": [{"name": "ALDI SÜD"}], "validityDates": [{"from": "2026-01-01T00:00:00Z", "to": "2099-01-01T00:00:00Z"}],
             "description": "", "unit": {"shortName": "g"}, "volume": 250}
    other = {**offer, "id": 8, "price": 0.99, "advertisers": [{"name": "Lidl"}]}
    aioclient_mock.get("https://api.marktguru.de/api/v1/offers/search", json={"results": [offer, other]})
    with patch("custom_components.einkaufsliste.offers.asyncio.sleep"):
        m.set_offers(True, "48565", [aldi], 6)
        assert m.as_dict()["settings"]["offers"]["enabled"] and "key" not in m.as_dict()["settings"]["offers"]
        res = await m.offers.run()
    assert res["ok"]
    assert m.offers_cfg["key"] == "GEHEIMERSCHLUESSEL1"
    butter = m.as_dict()["offers"]["butter"]
    assert len(butter) == 1 and butter[0]["r"] == "ALDI SÜD" and butter[0]["p"] == 1.79 and butter[0]["op"] == 2.49  # nur Aldi
    m.set_offers(False)
    assert m.as_dict()["offers"] == {} and not m.as_dict()["settings"]["offers"]["enabled"]


async def test_offer_photo_is_taken_along(hass: HomeAssistant, setup, aioclient_mock) -> None:
    """📸 Angebot übernehmen: das Foto des Angebots wird Produktfoto – nur von Marktguru, nie über ein eigenes Foto drüber."""
    from custom_components.einkaufsliste.offers import async_offer_photo
    m = mgr(hass)
    raw = b"RIFF" + (24).to_bytes(4, "little") + b"WEBP" + b"VP8 " + b"\x00" * 16
    url = "https://cdn.marktguru.de/api/v1/offers/7/images/default/0/medium.webp"
    aioclient_mock.get(url, content=raw)
    # fremde Adresse: nichts wird geladen
    assert not await async_offer_photo(hass, m, "https://evil.example/x.webp", "butter")
    assert not m.photos.get("butter")
    # Marktguru-Adresse: Foto wird gespeichert
    assert await async_offer_photo(hass, m, url, "butter")
    assert m.photos["butter"]["id"]
    # eigenes Foto bleibt: zweites Angebotsfoto ersetzt nichts
    first = m.photos["butter"]["id"]
    assert not await async_offer_photo(hass, m, url, "butter")
    assert m.photos["butter"]["id"] == first


async def test_offer_take_and_expire(hass: HomeAssistant, setup) -> None:
    """🛒 Angebot: eigener Artikel mit Angebots-Feld, Original abgehakt; abgelaufen -> Artikel weg, Original zurück."""
    from datetime import timedelta as td
    m = mgr(hass)
    aldi, netto = m.find_store("Aldi"), m.find_store("Netto")
    assert m.store_for_retailer("ALDI SÜD") == aldi and m.store_for_retailer("Kaufland") is None
    now = dt_util.utcnow()
    soon = (now + td(days=2)).isoformat()
    # Datumsregel: Start in der Zukunft -> „ab“, sonst „bis“
    assert " bis " in m.offer_note({"p": 1.19, "to": soon, "from": (now - td(days=1)).isoformat()})
    assert " ab " in m.offer_note({"p": 1.19, "to": soon, "from": (now + td(days=1)).isoformat()})
    # gleicher Name = dein Produkt: Angebot hängt daran, Notiz bleibt, nie gelöscht
    butter = m.add_item("Butter", store_id=netto, note="Irisch")
    same = m.take_offer({"p": 1.19, "to": soon, "r": "ALDI SÜD", "d": "Butter"}, item_id=butter["id"], store_id=aldi)
    assert same["store_id"] == aldi and same["note"] == "Irisch" and same["offer"]["p"] == 1.19 and not same.get("from_offer")
    # anderer Name: neuer Artikel, das ursprüngliche Produkt wird abgehakt
    kaffee = m.add_item("Kaffee", store_id=None)
    first = kaffee["added_at"]
    kaffee["added_at"] = "2026-09-20T10:00:00+00:00"
    jac = m.take_offer({"p": 4.99, "to": soon, "r": "Lidl", "d": "Jacobs Krönung"}, item_id=kaffee["id"], store_id=None)
    assert jac["name"] == "Jacobs Krönung" and jac["note"] is None and jac["from_offer"] and jac["offer"]["p"] == 4.99
    assert kaffee["checked"] and kaffee in m.items
    # „Angebote suchen“: offenes Produkt mit dem Suchnamen wird abgehakt, sonst nur der Angebotsartikel
    tee = m.add_item("Tee", store_id=None)
    m.take_offer({"p": 2.0, "to": soon, "r": "Lidl", "d": "Teekanne"}, name="Tee")
    assert tee["checked"]
    m.take_offer({"p": 3.0, "to": soon, "r": "Lidl", "d": "Eis"}, name="Gibtsnicht")
    # Ablauf: „vorbei“ bleibt 1 Tag
    assert m.expire_offers(now + td(days=3)) == 4
    assert same["offer"].get("expired") and jac["offer"].get("expired") and jac in m.items
    assert m.expire_offers(now + td(days=3, hours=12)) == 0 and jac in m.items
    # danach: Angebots-Artikel weg, dein Produkt zurück (mit altem Datum); dein Butter-Artikel bleibt, nur das Angebot fällt
    m.expire_offers(now + td(days=4, hours=1))
    assert jac not in m.items and "offer" not in same and same in m.items
    assert not kaffee["checked"] and kaffee["added_at"] == "2026-09-20T10:00:00+00:00"
    assert not tee["checked"]
    assert not any(i["name"] in ("Teekanne", "Eis") for i in m.items)
    # Abhaken eines Angebots-Artikels löscht ihn ganz, dein Produkt bleibt unter „Erledigt“
    jac2 = m.take_offer({"p": 4.99, "to": soon, "r": "Lidl", "d": "Jacobs Krönung"}, item_id=kaffee["id"], store_id=None)
    assert m.set_checked(jac2["id"], True).get("removed") and jac2 not in m.items and kaffee["checked"]
    plain = m.add_item("Mehl", store_id=netto)
    m.set_checked(plain["id"], True)
    assert plain in m.items and plain["checked"]
    m.set_checked(same["id"], True)
    assert same in m.items and same["checked"]  # dein Produkt mit Angebot: normal unter „Erledigt“


async def test_add_item_guesses_category_everywhere(hass, setup):
    """Ohne Kategorie (Angebote, Mail, Alexa …) rät Home Assistant selbst; Gewähltes bleibt."""
    m = mgr(hass)
    milch = m.find_category("Kühlregal & Milch")
    assert m.add_item("Joghurt")["category_id"] == milch  # Wörterbuch
    assert m.add_item("Joghurt", category_id=None, note="Bio")["category_id"] is None  # ausdrücklich „Ohne“
    other = next(c["id"] for c in m.categories if c["id"] != milch)
    assert m.add_item("Joghurt", category_id=other, note="x")["category_id"] == other  # selbst gewählt
    # „wie beim letzten Mal“ schlägt das Wörterbuch
    m.history["kekse"] = {"name": "Kekse", "category_id": other, "count": 1}
    assert m.add_item("Kekse")["category_id"] == other


async def test_purchases(hass, setup):
    """🧾 Einkaufs-Protokoll: nur wenn eingeschaltet; wer, wann, wo, wie viel."""
    m = mgr(hass)
    netto = m.stores[0]["id"]
    with pytest.raises(ValueError):
        m.add_purchase(netto, "12,50")  # aus = nichts geht
    m.set_spend(True)
    with m.acting("Marco", "u1", "card"):
        e = m.add_purchase(netto, "23,40")
    assert e["a"] == 23.4 and e["w"] == "Marco" and e["sn"] == m.stores[0]["name"]
    with pytest.raises(ValueError):
        m.add_purchase(netto, "abc")
    with pytest.raises(ValueError):
        m.add_purchase(netto, "0")
    with pytest.raises(ValueError):
        m.add_purchase("gibtsnicht", "5")
    with pytest.raises(ValueError):
        m.add_purchase(netto, "5", day="2999-01-01")
    old = m.add_purchase(netto, 7.5, day="2020-03-05")
    assert old["t"].startswith("2020-03-05")
    assert [x["a"] for x in m.get_purchases()["entries"]] == [23.4, 7.5]  # neueste zuerst
    assert m.log[-1]["a"] == "buy"
    m.remove_purchase(old["id"])
    assert len(m.purchases) == 1
    m.set_spend(False)  # aus: Einträge bleiben, sind aber nicht abrufbar
    assert len(m.purchases) == 1
    with pytest.raises(ValueError):
        m.get_purchases()
    assert m._to_storage()["purchases"] == m.purchases


# ------------------------------------------------------------------ v2.40: neue Funktionen

async def test_offer_without_end_expires_after_14_days(hass: HomeAssistant, setup) -> None:
    """🏷️ Angebot ohne Enddatum läuft nach 14 Tagen ab."""
    m = mgr(hass)
    it = m.add_item("Kaffee", store_id=None)
    jac = m.take_offer({"p": 4.99, "r": "Lidl", "d": "Jacobs"}, item_id=it["id"], store_id=None)
    assert jac["offer"].get("taken") and jac["orig"]["name"] == "Kaffee"
    now = dt_util.utcnow()
    assert m.expire_offers(now + timedelta(days=10)) == 0
    assert m.expire_offers(now + timedelta(days=15)) >= 1


async def test_error_log(hass: HomeAssistant, setup) -> None:
    """🐞 Fehler-Protokoll: gleiche Meldung zählt hoch, Limit, Leeren."""
    m = mgr(hass)
    m.log_error("x", "kaputt")
    m.log_error("x", "kaputt")
    m.log_error("y", "anders")
    got = m.get_errors()["errors"]
    assert got[0]["w"] == "y" and got[1]["n"] == 2
    assert m._to_storage()["errors"] == m.errors
    for i in range(100):
        m.log_error("z", f"e{i}")
    assert len(m.errors) <= 60
    assert m.clear_errors()["errors"] == []


async def test_import_table_csv(hass: HomeAssistant, setup) -> None:
    """🔁 Import aus CSV/TSV-Exporten (Beispieldaten, keine echten Bring!/AnyList-Exporte)."""
    from custom_components.einkaufsliste.transfer import import_text
    m = mgr(hass)
    csv_text = "Name,Menge,Notiz,Erledigt\nMilch,2 l,Bio,\nBrot,,,ja\nÄpfel,1 kg,,nein\n"
    assert import_text(m, csv_text) == {"added": 2, "skipped": 1}
    milch = next(i for i in m.items if i["name"] == "Milch")
    assert milch["quantity"].lower() == "2 l" and milch["note"] == "Bio"
    tsv = "Item\tSpecification\nEier\t10 Stück\n"
    assert import_text(m, tsv)["added"] == 1
    # normaler Text bleibt normaler Text
    assert import_text(m, "- Nudeln\n- Reis")["added"] == 2


async def test_merge_products(hass: HomeAssistant, setup) -> None:
    """🧲 Produkte zusammenführen."""
    m = mgr(hass)
    m.add_item("Tomaten", store_id=None)
    m.add_item("Tomate", store_id=None)
    res = await m.async_merge_products("tomaten", "tomate")
    assert res["into"]
    assert sum(1 for i in m.items if i["name"].lower().startswith("tomat") and not i["checked"]) == 1
    with pytest.raises(ValueError):
        await m.async_merge_products("tomate", "tomate")


async def test_photo_keys(hass: HomeAssistant, setup) -> None:
    from custom_components.einkaufsliste.manager import recipe_step_photo_key, purchase_photo_key
    assert recipe_step_photo_key("abc", 2) == "rezept#abc#s2"
    assert purchase_photo_key("p1") == "bon#p1"


async def test_seen_item_ack_pruned(hass: HomeAssistant, setup) -> None:
    """✨ „n:<Artikel>“ = angetippt; alte Merker (> 2 Tage) werden aufgeräumt."""
    m = mgr(hass)
    m.seen["u1"] = {"n:alt": (dt_util.utcnow() - timedelta(days=3)).isoformat()}
    m.mark_seen("u1", "n:neu")
    assert "n:neu" in m.seen["u1"] and "n:alt" not in m.seen["u1"]


async def test_health_summary(hass: HomeAssistant, setup) -> None:
    """🩺 Gesundheits-Ampel für den Sensor."""
    m = mgr(hass)
    res = await m.async_health()
    assert res["level"] in ("ok", "hinweis", "problem") and res["probleme"] >= 0
    m.log_error("x", "kaputt")
    res = await m.async_health()
    assert res["fehler_24h"] == 1 and res["level"] != "ok"
    state = hass.states.get("sensor.einkaufsliste_gesundheit")
    assert state is not None


async def test_spend_auto_option(hass: HomeAssistant, setup) -> None:
    m = mgr(hass)
    assert m.spend_auto is False
    m.set_spend_auto(True)
    assert m._to_storage()["spend_auto"] is True and m.as_dict()["settings"]["spend_auto"] is True


async def test_import_text_by_store(hass: HomeAssistant, setup) -> None:
    """📸 Zettel mit Geschäfts-Überschriften."""
    from custom_components.einkaufsliste.transfer import import_text_by_store
    m = mgr(hass)
    aldi, netto = m.find_store("Aldi"), m.find_store("Netto")
    res = import_text_by_store(m, "Aldi\nMilch\nBrot\nNetto:\nEier\nDM: Zahnpasta, Seife\nButter", netto)
    assert res["added"] == 6
    by = {i["name"]: i["store_id"] for i in m.items}
    assert by["Milch"] == aldi and by["Brot"] == aldi and by["Eier"] == netto
    assert by["Zahnpasta"] == m.find_store("DM") and by["Seife"] == m.find_store("DM")
    assert by["Butter"] == m.find_store("DM")  # gilt bis zur nächsten Überschrift


async def test_add_product_with_barcode(hass: HomeAssistant, setup) -> None:
    """📦▥ Neues Produkt im Katalog direkt mit Barcode anlegen."""
    m = mgr(hass)
    p = m.add_product("Nudeln", barcode="4001 234-567890")
    assert p["barcodes"] == ["4001234567890"]
    assert m.barcodes["4001234567890"]["name"] == "Nudeln"
    with pytest.raises(ValueError):
        m.add_product("Reis", barcode="4001234567890")  # Barcode gehört schon zu Nudeln
    with pytest.raises(ValueError):
        m.add_product("Mehl", barcode="abc")


async def test_products_last_bought(hass: HomeAssistant, setup) -> None:
    """🗓️ Katalog kennt „zuletzt abgehakt“ und „zuletzt eingetragen“."""
    m = mgr(hass)
    it = m.add_item("Butter", added_by="x")
    assert next(p for p in m.products() if p["name"] == "Butter")["last_bought"] is None
    m.set_checked(it["id"], True, by="x")
    p = next(p for p in m.products() if p["name"] == "Butter")
    assert p["last_bought"] and p["last_added"]


async def test_auto_shop_setting(hass: HomeAssistant, setup) -> None:
    """📍 Laden-Modus automatisch: ein Schalter für alle Geräte."""
    m = mgr(hass)
    assert m.auto_shop is False
    m.set_auto_shop(True)
    assert m._to_storage()["auto_shop"] is True and m.as_dict()["settings"]["auto_shop"] is True


def test_photo_complete_checks() -> None:
    from custom_components.einkaufsliste.netutil import photo_complete

    full = b"\xff\xd8\xff\xe0" + b"x" * 500 + b"\xff\xd9"
    assert photo_complete(full)
    assert not photo_complete(full[:300])  # abgeschnitten
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 100 + b"\x00\x00\x00\x00IEND\xaeB`\x82"
    assert photo_complete(png) and not photo_complete(png[:60])
    webp = b"RIFF" + (100 - 8).to_bytes(4, "little") + b"WEBP" + b"x" * 88
    assert photo_complete(webp) and not photo_complete(webp[:50])
    assert not photo_complete(b"hallo")


async def test_read_limited_reads_all_chunks() -> None:
    from custom_components.einkaufsliste.netutil import read_limited

    class Stream:
        def __init__(self, parts):
            self.parts = parts

        async def iter_chunked(self, n):
            for p in self.parts:
                yield p

    assert await read_limited(Stream([b"ab", b"cd", b"ef"]), 100) == b"abcdef"  # nicht nur das erste Stück
    assert await read_limited(Stream([b"abc", b"def"]), 4) is None  # zu groß


async def test_photo_search_by_name(hass, setup, hass_ws_client, aioclient_mock):
    """🔎 Foto per Name suchen (ohne Barcode): bis zu 4 Treffer mit Vorschaubild, antippen = übernehmen, eigene bleiben."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    base = "https://images.openfoodfacts.org/images/products/"
    products = [
        {"code": "1", "product_name": "Laugenbrezel", "brands": "Bäcker", "image_front_url": base + "1/front.400.jpg", "image_front_small_url": base + "1/front.200.jpg"},
        {"code": "2", "product_name": "Böse", "image_front_url": "https://evil.example.com/x.jpg"},  # fremder Server: fliegt raus
        {"code": "3", "product_name": "Ohne Bild"},
        {"code": "4", "product_name": "Brezel", "image_front_url": base + "4/front.400.jpg"},
        {"code": "5", "product_name": "Doppelt", "image_front_url": base + "1/front.400.jpg"},  # gleiches Bild nur einmal
    ]
    aioclient_mock.get("https://search.openfoodfacts.org/search", json={"hits": products})  # neue Suche zuerst
    aioclient_mock.get("https://world.openfoodfacts.org/api/v2/product/3.json", json={"product": {}})  # ohne Bild: nachschlagen
    for db in ("openbeautyfacts", "openproductsfacts"):
        aioclient_mock.get(f"https://world.{db}.org/cgi/search.pl", json={"products": []})
    aioclient_mock.get(base + "1/front.200.jpg", content=JPEG)
    aioclient_mock.get(base + "4/front.400.jpg", content=JPEG)
    aioclient_mock.get(base + "1/front.400.jpg", content=JPEG)
    await client.send_json({"id": 1, "type": "einkaufsliste/photo/search", "query": "Brezel"})
    res = await client.receive_json()
    assert res["success"], res
    found = res["result"]["results"]
    assert [r["url"] for r in found] == [base + "1/front.400.jpg", base + "4/front.400.jpg"]
    assert found[0]["thumb"].startswith("data:image/jpeg;base64,") and found[0]["name"] == "Laugenbrezel"
    assert res["result"]["reached"] is True

    # zu kurz
    await client.send_json({"id": 2, "type": "einkaufsliste/photo/search", "query": "B"})
    assert not (await client.receive_json())["success"]

    # übernehmen: kommt zum Produkt (ohne Barcode), zweites Foto kommt DAZU
    await client.send_json({"id": 3, "type": "einkaufsliste/photo/take", "name": "Brezel", "url": found[1]["url"]})
    res = await client.receive_json()
    assert res["success"] and res["result"]["count"] == 1
    first = m.photos["brezel"]["id"]
    await client.send_json({"id": 4, "type": "einkaufsliste/photo/take", "name": "Brezel", "url": found[0]["url"]})
    assert (await client.receive_json())["result"]["count"] == 2
    assert m.photos["brezel"]["id"] == first  # das erste bleibt Hauptfoto

    # fremde Adresse wird nicht geladen
    await client.send_json({"id": 5, "type": "einkaufsliste/photo/take", "name": "Brezel", "url": "https://evil.example.com/x.jpg"})
    assert not (await client.receive_json())["success"]

    # 🔒 Datenschutz an: keine Suche, kein Laden
    m.privacy = True
    await client.send_json({"id": 6, "type": "einkaufsliste/photo/search", "query": "Brezel"})
    assert not (await client.receive_json())["success"]
    await client.send_json({"id": 7, "type": "einkaufsliste/photo/take", "name": "Brezel", "url": found[0]["url"]})
    assert not (await client.receive_json())["success"]
    m.privacy = False

    # Datenbank nicht erreichbar: leere Liste, reached False
    aioclient_mock.clear_requests()
    aioclient_mock.get("https://search.openfoodfacts.org/search", status=503)
    for db in ("openfoodfacts", "openbeautyfacts", "openproductsfacts"):
        aioclient_mock.get(f"https://world.{db}.org/cgi/search.pl", status=503)
    await client.send_json({"id": 8, "type": "einkaufsliste/photo/search", "query": "Brezel"})
    res = await client.receive_json()
    assert res["success"] and res["result"] == {"results": [], "reached": False}


async def test_cut_photos_found_and_refreshed(hass: HomeAssistant, setup, monkeypatch) -> None:
    import base64

    m = mgr(hass)
    full = b"\xff\xd8\xff\xe0" + b"x" * 500 + b"\xff\xd9"
    await m.async_set_photo("Wraps", base64.b64encode(full).decode())
    m.learn_barcode("4001234567890", "Wraps", None, None)
    # Foto auf der Festplatte abschneiden
    pid = m.photos["wraps"]["id"]
    path = m._photo_path(pid)
    path.write_bytes(full[:200])
    res = await m.async_check()
    assert any(f["id"] == "photo_cut:wraps" for f in res["items"])
    # Neu holen: Download vortäuschen
    import custom_components.einkaufsliste.barcode as bc

    async def fake(hass_, code):
        return full

    monkeypatch.setattr(bc, "_download_photo", fake)
    out = await bc.async_refresh_photo(hass, m, "wraps")
    assert out["count"] == 1
    assert m.photos["wraps"]["id"] != pid
    assert m._photo_path(m.photos["wraps"]["id"]).read_bytes() == full
    res = await m.async_check()
    assert not any(f["id"].startswith("photo_cut") for f in res["items"])
    # ohne Barcode: freundliche Fehlermeldung
    with pytest.raises(ValueError):
        await bc.async_refresh_photo(hass, m, "gibtsnicht")


async def test_refresh_all_photos_only_missing(hass: HomeAssistant, setup, monkeypatch) -> None:
    """🔄 „Alle Fotos neu holen“: nur fehlende/abgeschnittene Fotos, ganze bleiben, nichts kommt doppelt."""
    import base64

    import custom_components.einkaufsliste.barcode as bc

    m = mgr(hass)
    full = b"\xff\xd8\xff\xe0" + b"y" * 500 + b"\xff\xd9"
    m.learn_barcode("4001", "Milch", None, None)      # kein Foto
    m.learn_barcode("4002", "Butter", None, None)     # ganzes Foto
    m.learn_barcode("4003", "Wraps", None, None)      # abgeschnittenes Foto
    await m.async_set_photo("Butter", base64.b64encode(full).decode())
    await m.async_set_photo("Wraps", base64.b64encode(full).decode())
    m._photo_path(m.photos["wraps"]["id"]).write_bytes(full[:100])
    plan = await m.async_photo_refresh_plan()
    assert plan["total"] == 3
    assert sorted(plan["keys"]) == ["milch", "wraps"]

    async def fake(hass_, code):
        return full

    monkeypatch.setattr(bc, "_download_photo", fake)
    butter_id = m.photos["butter"]["id"]
    out = await bc.async_refresh_photo(hass, m, "butter", only_missing=True)
    assert out["added"] is False and m.photos["butter"]["id"] == butter_id and not m.photos["butter"].get("more")
    out = await bc.async_refresh_photo(hass, m, "milch", only_missing=True)
    assert out["added"] is True and m.photos["milch"]["id"]
    out = await bc.async_refresh_photo(hass, m, "wraps", only_missing=True)
    assert out["added"] is True
    assert (await m.async_photo_refresh_plan())["keys"] == []


async def test_duplicate_photo_finding(hass: HomeAssistant, setup) -> None:
    """🧹 „Alles ok?“ findet zwei Produkte mit genau demselben Foto und löscht auf Wunsch das doppelte."""
    import base64

    m = mgr(hass)
    one = base64.b64encode(b"\xff\xd8\xff\xe0" + b"a" * 300 + b"\xff\xd9").decode()
    two = base64.b64encode(b"\xff\xd8\xff\xe0" + b"b" * 300 + b"\xff\xd9").decode()
    await m.async_set_photo("Apfel", one)
    await m.async_set_photo("Birne", one)   # dasselbe Foto
    await m.async_set_photo("Kiwi", two)
    res = await m.async_check()
    dups = [f for f in res["items"] if f["id"].startswith("photo_dup:")]
    assert len(dups) == 1 and dups[0]["id"].startswith("photo_dup:birne:")
    await m.async_check(fix=True)
    assert "birne" not in m.photos and "apfel" in m.photos and "kiwi" in m.photos
    res = await m.async_check()
    assert not any(f["id"].startswith("photo_dup:") for f in res["items"])


async def test_todo_sync_multiple_lists(hass: HomeAssistant, setup) -> None:
    """🔁 Mehrere To-do-/Alexa-Listen: jede mit eigenem Geschäft und eigener Abgleich-Art."""
    m = mgr(hass)
    netto = next(x for x in m.stores if x["name"] == "Netto")
    aldi = next(x for x in m.stores if x["name"] == "Aldi")
    hass.states.async_set("todo.alexa_netto", "0", {"friendly_name": "Alexa Netto"})
    hass.states.async_set("todo.alexa_aldi", "0", {"friendly_name": "Alexa Aldi"})
    m.set_todo_sync("todo.alexa_netto", netto["id"], "move")
    m.set_todo_sync("todo.alexa_aldi", aldi["id"], "keep")
    infos = m.as_dict()["settings"]["todo_syncs"]
    assert [(i["entity_id"], i["store_id"], i["mode"]) for i in infos] == [
        ("todo.alexa_netto", netto["id"], "move"), ("todo.alexa_aldi", aldi["id"], "keep")]
    assert all("links" not in i for i in infos)
    m.set_todo_sync("todo.alexa_netto", None, "move")  # dieselbe Liste nochmal = ändern, nicht doppelt
    assert len(m.todo_syncs) == 2 and m.todo_syncs[0]["store_id"] is None
    with pytest.raises(ValueError):
        m.set_todo_sync("todo.gibts_nicht", None, "move")
    with pytest.raises(ValueError):
        m.remove_todo_sync("todo.gibts_nicht")
    m.remove_todo_sync("todo.alexa_aldi")
    assert [c["entity_id"] for c in m.todo_syncs] == ["todo.alexa_netto"]
    m.set_todo_sync(None)  # alter Weg: alles aus
    assert m.todo_syncs == []
    m.sync.stop()


async def test_check_findings_have_edit_and_choices(hass: HomeAssistant, setup) -> None:
    """🔧 „Alles ok?“: Funde bringen Sprungziel (✏️) und – wo es mehrere Wege gibt – eine Auswahl mit."""
    import base64

    m = mgr(hass)
    full = b"\xff\xd8\xff\xe0" + b"z" * 300 + b"\xff\xd9"
    await m.async_set_photo("Wraps", base64.b64encode(full).decode())
    m._photo_path(m.photos["wraps"]["id"]).write_bytes(full[:100])
    m.add_item("Seife")
    m.items[-1]["store_id"] = "gibtsnicht"
    res = await m.async_check()
    cut = next(f for f in res["items"] if f["id"] == "photo_cut:wraps")
    assert cut["edit"] == {"kind": "product", "id": "wraps"}
    assert [o["value"] for o in cut["options"]] == ["drop"] and cut["default"] == "drop"
    nostore = next(f for f in res["items"] if f["id"].startswith("nostore:"))
    assert nostore["edit"]["kind"] == "item"
    # gewählte Reparatur: „nur löschen“
    await m.async_check(fixes={"photo_cut:wraps": "drop"})
    assert "wraps" not in m.photos


async def test_check_ignores_egal_wo_items(hass: HomeAssistant, setup) -> None:
    """„Alles ok?“: Artikel ohne Geschäft („Egal wo“) sind kein Fehler – nur ein nicht mehr vorhandenes Geschäft."""
    m = mgr(hass)
    m.add_item("Kakao")
    m.add_item("Seife")
    m.items[-1]["store_id"] = "gibtsnicht"
    res = await m.async_check()
    ids = [f["id"] for f in res["items"] if f["id"].startswith("nostore:")]
    kakao = next(i for i in m.items if i["name"] == "Kakao")
    seife = next(i for i in m.items if i["name"] == "Seife")
    assert f"nostore:{kakao['id']}" not in ids
    assert f"nostore:{seife['id']}" in ids


async def test_undo_keeps_original_date(hass: HomeAssistant, setup, freezer) -> None:
    """↩️ Rückgängig behält Datum + Eintrager; normales Wieder-Draufsetzen bekommt das neue Datum."""
    m = mgr(hass)
    item = m.add_item("Milch", added_by="Marco")
    old = item["added_at"]
    m.set_checked(item["id"], True, "Sandra")
    freezer.tick(86400 * 2)
    m.set_checked(item["id"], False, "Sandra", None, None, True)
    got = m.get_item(item["id"])
    assert got["checked"] is False and got["added_at"] == old and got["added_by"] == "Marco"
    m.set_checked(item["id"], True, "Sandra")
    m.set_checked(item["id"], False, "Sandra")
    assert m.get_item(item["id"])["added_at"] != old


async def test_refresh_all_replaces_db_photo_keeps_own(hass: HomeAssistant, setup, monkeypatch) -> None:
    """🔄 „Alle Fotos neu holen“ (replace): Datenbank-Foto wird ersetzt, eigene Fotos bleiben, gleiches Foto = unverändert."""
    import base64

    import custom_components.einkaufsliste.barcode as bc

    m = mgr(hass)
    old = b"\xff\xd8\xff\xe0" + b"o" * 400 + b"\xff\xd9"
    new = b"\xff\xd8\xff\xe0" + b"n" * 400 + b"\xff\xd9"
    own = b"\xff\xd8\xff\xe0" + b"e" * 400 + b"\xff\xd9"
    m.learn_barcode("5001", "Milch", None, None)
    m.learn_barcode("5002", "Butter", None, None)
    # Milch: Datenbank-Foto (markiert) + eigenes Foto
    await m.async_set_photo("Milch", base64.b64encode(old).decode(), db=True)
    await m.async_set_photo("Milch", base64.b64encode(own).decode(), add=True)
    box = {"raw": new}

    async def fake(hass_, code):
        return box["raw"]

    monkeypatch.setattr(bc, "_download_photo", fake)
    out = await bc.async_refresh_photo(hass, m, "milch", replace=True)
    assert out["status"] == "replaced"
    ids = m._photo_ids(m.photos["milch"])
    assert len(ids) == 2
    assert m._photo_path(ids[0]).read_bytes() == new      # an derselben Stelle (Hauptfoto)
    assert m._photo_path(ids[1]).read_bytes() == own      # eigenes Foto bleibt
    out = await bc.async_refresh_photo(hass, m, "milch", replace=True)
    assert out["status"] == "same" and len(m._photo_ids(m.photos["milch"])) == 2
    # Butter: noch gar kein Foto -> neu dazu, danach „unverändert“
    out = await bc.async_refresh_photo(hass, m, "butter", replace=True)
    assert out["status"] == "added"
    assert (await bc.async_refresh_photo(hass, m, "butter", replace=True))["status"] == "same"
    plan = await m.async_photo_refresh_plan()
    assert sorted(plan["all"]) == ["butter", "milch"] and plan["names"]["milch"] == "Milch"


async def test_mail_initial_false_is_imported_once(hass: HomeAssistant, setup) -> None:
    """📧 HA schickt manche neue Mails mit „initial: false“ – die werden trotzdem eingetragen, aber nur einmal."""
    from datetime import datetime, timedelta, timezone

    m = mgr(hass)
    imap = MockConfigEntry(domain="imap", title="liste@example.com")
    imap.add_to_hass(hass)
    m.set_mail_import(imap.entry_id, None, ["ich@example.com"], "keep")
    now = datetime.now(timezone.utc)

    def fire(uid, text, initial, date):
        hass.bus.async_fire("imap_content", {
            "entry_id": imap.entry_id, "initial": initial, "uid": uid, "date": date, "subject": "",
            "sender": '"ich" <ich@example.com>', "text": text, "parts": {}})

    fire("10", "Kakao\nButter", False, now)
    await hass.async_block_till_done()
    assert {i["name"] for i in m.items} >= {"Kakao", "Butter"}
    assert "10|" + str(now) in m.mail_seen
    count = len(m.items)
    fire("10", "Kakao\nButter", False, now)       # HA schickt dieselbe Mail nochmal
    await hass.async_block_till_done()
    assert len(m.items) == count and m.mail_import["count"] == 2  # zählt Artikel, nicht Mails
    fire("9", "Honig", False, now - timedelta(days=5))  # alte, nur aufgewärmte Mail
    await hass.async_block_till_done()
    assert not any(i["name"] == "Honig" for i in m.items)
    fire("11", "Honig", True, now - timedelta(days=5))  # echte neue Mail (initial: true) geht immer
    await hass.async_block_till_done()
    assert any(i["name"] == "Honig" for i in m.items)


# ---------------------------------------------------------------- Regressionen (sichere Bugfixes)
async def test_offer_dates_without_timezone_do_not_crash(hass, setup):
    m = mgr(hass)
    assert isinstance(m.offer_note({"p": 1.19, "to": "2026-10-05"}), str)
    assert "bis" in m.offer_note({"p": 1.19, "to": "2026-10-05", "from": "2026-09-01T00:00:00"})
    a = m.add_item("Kaffee")
    b = m.add_item("Tee")
    a["offer"] = {"to": "2000-01-01", "p": 1}
    b["offer"] = {"to": "kaputt", "taken": 5, "p": 1}
    assert m.expire_offers() >= 1  # kein TypeError, der kaputte Eintrag blockiert nichts
    assert "expired" in a["offer"]


async def test_take_offer_without_store_keeps_store(hass, setup):
    m = mgr(hass)
    sid = m.stores[0]["id"]
    item = m.add_item("Butter", store_id=sid)
    m.take_offer({"d": "Butter", "r": "X", "p": 1.0, "to": None}, item_id=item["id"])
    assert m.get_item(item["id"])["store_id"] == sid


async def test_remove_recipe_keeps_open_item_with_checked_twin(hass, setup):
    m = mgr(hass)
    r = m.add_recipe("Kuchen", items=[{"name": "Mehl"}])
    m.apply_recipe(r["id"])
    twin = m.add_item("Mehl")
    m.set_checked(twin["id"], True)
    m.remove_recipe(r["id"])
    open_mehl = [i for i in m.items if i["name"] == "Mehl" and not i["checked"]]
    assert len(open_mehl) == 1
    assert len([i for i in m.items if i["name"] == "Mehl"]) == 1


async def test_update_product_collision_and_case_rename(hass, setup):
    m = mgr(hass)
    m.add_item("milch")
    m.add_item("Sahne")
    with pytest.raises(ValueError, match="Zusammenführen"):
        m.update_product("milch", name="Sahne")
    m.update_product("milch", name="Milch")
    assert m.history["milch"]["name"] == "Milch"


async def test_manual_add_clears_offer_flags(hass, setup):
    m = mgr(hass)
    item = m.take_offer({"d": "Pesto", "r": "Rewe", "p": 1.0, "to": "2026-12-01"})
    assert item.get("from_offer")
    again = m.add_item("Pesto")
    assert again["id"] == item["id"]
    assert not again.get("from_offer") and not again.get("offer") and not again.get("orig")


async def test_store_for_retailer_prefers_exact_and_longest(hass, setup):
    m = mgr(hass)
    m.stores = [{"id": "a", "name": "Aldi"}, {"id": "b", "name": "Aldi Süd"}]
    assert m.store_for_retailer("ALDI SÜD") == "b"
    assert m.store_for_retailer("Aldi") == "a"


async def test_update_recipe_invalid_leaves_recipe_unchanged(hass, setup):
    m = mgr(hass)
    r = m.add_recipe("Suppe", items=[{"name": "Wasser"}])
    with pytest.raises(ValueError):
        m.update_recipe(r["id"], name="Brühe", items=[{"name": "Salz"}, {"name": "salz"}])
    assert m.recipe_by_id(r["id"])["name"] == "Suppe"


async def test_replace_main_photo_keeps_db_marker(hass, setup):
    import base64
    m = mgr(hass)
    jpg = base64.b64encode(b"\xff\xd8\xff" + b"0" * 20).decode()
    await m.async_set_photo("Käse", jpg)
    await m.async_set_photo("Käse", jpg, add=True, db=True)
    entry = m.photos["käse"]
    extra = entry["more"][0]
    assert entry["db"] == [extra]
    await m.async_set_photo("Käse", jpg)  # Hauptfoto ersetzen
    assert m.photos["käse"].get("db") == [extra]
    await m.async_remove_photo("Käse", 1)
    assert not m.photos["käse"].get("db")


async def test_todo_sync_long_text_truncated_and_failed_not_deleted(hass, setup):
    m = mgr(hass)
    long = "x" * 120
    sync = m.sync
    entity = "todo.alexa"
    hass.states.async_set(entity, "1", {"friendly_name": "Alexa"})
    calls = []

    async def get_items(call):
        return {entity: {"items": [{"uid": "1", "summary": long}, {"uid": "2", "summary": "  "}]}}

    async def remove_item(call):
        calls.append(call.data["item"])

    from homeassistant.core import SupportsResponse
    hass.services.async_register("todo", "get_items", get_items, supports_response=SupportsResponse.ONLY)
    hass.services.async_register("todo", "remove_item", remove_item)
    await sync._once({"entity_id": entity, "mode": "move"})
    assert any(i["name"].startswith("X") and len(i["name"]) <= 80 for i in m.items)
    assert calls and set(calls[0]) == {"1", "2"}


def test_mail_text_is_capped():
    from custom_components.einkaufsliste.mail_import import MAX_MAIL_CHARS, mail_text
    text = "Milch\n" + "x\n" * MAX_MAIL_CHARS
    assert len(mail_text(text).split("\n")) <= 60


async def test_own_note(hass, setup):
    """✏️ Eigene Notiz: bleibt beim Produkt, ist nicht Teil des Namens, wird vorgeschlagen und im Katalog änderbar."""
    m = mgr(hass)
    a = m.add_item("Kaffee", note="Bohnen", own_note="nur die große Packung")
    assert a["own_note"] == "Nur die große Packung" and a["note"] == "Bohnen"
    assert m.own_notes["kaffee|bohnen"] == "Nur die große Packung"
    # nochmal ohne eigene Notiz: die vom letzten Mal kommt wieder mit
    m.set_checked(a["id"], True)
    b = m.add_item("Kaffee", note="Bohnen")
    assert b["id"] == a["id"] and b["own_note"] == "Nur die große Packung"
    # eigene Notiz trennt keine Artikel: kein zweiter Eintrag
    assert len([i for i in m.items if i["name"] == "Kaffee"]) == 1
    # am Artikel ändern / leeren
    m.update_item(a["id"], own_note="Fair gehandelt")
    assert m.get_item(a["id"])["own_note"] == "Fair gehandelt"
    assert m.own_notes["kaffee|bohnen"] == "Fair gehandelt"
    m.update_item(a["id"], own_note="")
    assert not m.get_item(a["id"]).get("own_note") and "kaffee|bohnen" not in m.own_notes
    # im Katalog setzen: Produkt + Artikel
    p = m.update_product("kaffee|bohnen", own_note="Nur Arabica")
    assert p["own_note"] == "Nur Arabica"
    assert m.get_item(a["id"])["own_note"] == "Nur Arabica"
    m.update_product("kaffee|bohnen", own_note="")
    assert not m.get_item(a["id"]).get("own_note")


async def test_note_move_to_own(hass, setup):
    """„Notiz → ✏️“: alte Notiz wandert in die Eigene Notiz, das Produkt verliert die 📝 Notiz."""
    m = mgr(hass)
    a = m.add_item("Kaffee", note="Bohnen")
    m.update_product("kaffee|bohnen", note="", own_note="Arabica · Bohnen")
    it = m.get_item(a["id"])
    assert not it.get("note") and it["own_note"] == "Arabica · Bohnen"
    assert m.own_notes["kaffee"] == "Arabica · Bohnen"


async def test_refresh_replace_removes_identical_duplicates(hass: HomeAssistant, setup, monkeypatch) -> None:
    """Gleiches Datenbank-Foto mehrfach (alter Fehler) -> beim Neuholen bleibt nur eines, eigenes Foto bleibt."""
    import base64

    import custom_components.einkaufsliste.barcode as bc

    m = mgr(hass)
    db = b"\xff\xd8\xff\xe0" + b"d" * 400 + b"\xff\xd9"
    own = b"\xff\xd8\xff\xe0" + b"e" * 400 + b"\xff\xd9"
    m.learn_barcode("6001", "Quark", None, None)
    await m.async_set_photo("Quark", base64.b64encode(db).decode(), db=True)
    await m.async_set_photo("Quark", base64.b64encode(db).decode(), add=True)   # Doppelte (wie früher)
    await m.async_set_photo("Quark", base64.b64encode(db).decode(), add=True)
    await m.async_set_photo("Quark", base64.b64encode(own).decode(), add=True)
    assert len(m._photo_ids(m.photos["quark"])) == 4

    async def fake(hass_, code):
        return db

    monkeypatch.setattr(bc, "_download_photo", fake)
    out = await bc.async_refresh_photo(hass, m, "quark", replace=True)
    assert out["status"] == "same"
    ids = m._photo_ids(m.photos["quark"])
    assert len(ids) == 2
    assert sorted(m._photo_path(i).read_bytes() for i in ids) == sorted([db, own])
    # nochmal: nichts ändert sich
    assert (await bc.async_refresh_photo(hass, m, "quark", replace=True))["status"] == "same"
    assert len(m._photo_ids(m.photos["quark"])) == 2


async def test_add_product_barcode(hass: HomeAssistant, setup) -> None:
    """📦 Barcode nachträglich im Katalog: speichert, erkennt Doppelte, lehnt Unsinn ab."""
    m = mgr(hass)
    m.add_item("Kaffee", note="Bohnen")
    res = m.add_product_barcode("kaffee|bohnen", "4006-3813 33931")
    assert res["code"] == "4006381333931"
    bc = m.barcodes["4006381333931"]
    assert bc["name"] == "Kaffee" and bc["note"] == "Bohnen"
    assert "4006381333931" in next(p for p in m.products() if p["key"] == "kaffee|bohnen")["barcodes"]
    m.add_product_barcode("kaffee|bohnen", "4006381333931")  # gleicher Barcode beim gleichen Produkt: kein Fehler
    m.add_item("Tee")
    with pytest.raises(ValueError):
        m.add_product_barcode("tee", "4006381333931")  # gehört schon zu Kaffee
    with pytest.raises(ValueError):
        m.add_product_barcode("tee", "12")
    with pytest.raises(ValueError):
        m.add_product_barcode("gibtsnicht", "4006381333900")


async def test_alias_old_name_after_rename(hass: HomeAssistant, setup) -> None:
    """🏷️ „Daten neu laden“: aus „Pflaster“ wird „Wundpflaster Classic“, der alte Name bleibt als Spitzname."""
    m = mgr(hass)
    m.add_item("Pflaster")
    m.set_aliases("pflaster", ["Pflaster"])  # heißt schon so – kein Spitzname nötig
    assert m.aliases == {}
    prod = m.update_product("pflaster", name="Wundpflaster Classic", note="Mivolis")
    m.set_aliases(prod["key"], ["Pflaster"])
    assert next(p for p in m.products() if p["key"] == prod["key"])["aliases"] == ["pflaster"]


async def test_alias_for_several_products(hass: HomeAssistant, setup) -> None:
    """🏷️ Ein Spitzname darf zu mehreren Produkten gehören."""
    m = mgr(hass)
    m.add_item("Batterien", note="AA")
    m.add_item("Batterien", note="AAA")
    m.set_aliases("batterien|aa", ["Akku"])
    m.set_aliases("batterien|aaa", ["Akku"])
    rows = [r for r in m.as_dict()["aliases"] if r["alias"] == "akku"]
    assert sorted(r["note"] for r in rows) == ["AA", "AAA"]
    assert "akku" in next(p for p in m.products() if p["key"] == "batterien|aa")["aliases"]
    assert "akku" in next(p for p in m.products() if p["key"] == "batterien|aaa")["aliases"]
    m.update_product("batterien|aa", note="AA 1,5V")  # Umbenennen zieht den Spitznamen mit
    assert "akku" in next(p for p in m.products() if p["key"] == "batterien|aa 1,5v")["aliases"]
    m.set_aliases("batterien|aaa", [])  # nur dieses Produkt verliert ihn
    rows = [r for r in m.as_dict()["aliases"] if r["alias"] == "akku"]
    assert [r["note"] for r in rows] == ["AA 1,5V"]


async def test_item_edit_sets_aliases(hass: HomeAssistant, setup) -> None:
    """🏷️ Beim Bearbeiten eines Artikels lassen sich Spitznamen setzen; Umbenennen zieht sie mit."""
    m = mgr(hass)
    it = m.add_item("Taschentücher")
    m.update_item(it["id"], aliases=["Tempos", "Tempo"])
    prod = next(p for p in m.products() if p["key"] == "taschentücher")
    assert sorted(prod["aliases"]) == ["tempo", "tempos"]
    m.update_item(it["id"], name="Papiertücher")  # ohne aliases: Spitznamen bleiben beim alten Namen unangetastet
    m.update_item(it["id"], name="Taschentücher", aliases=["Tempos"])
    prod = next(p for p in m.products() if p["key"] == "taschentücher")
    assert prod["aliases"] == ["tempos"]
    m.update_item(it["id"], name="Tücher", aliases=["Tempos"])  # umbenannt + Spitznamen mitgeschickt
    assert "tempos" in next(p for p in m.products() if p["key"] == "tücher")["aliases"]
    m.update_item(it["id"], aliases=[])
    assert next(p for p in m.products() if p["key"] == "tücher")["aliases"] == []


async def test_own_note_per_variant(hass: HomeAssistant, setup) -> None:
    """✏️ Eigene Notiz hängt pro Variante (Name + Notiz): Batterien AA und AAA getrennt; alte Namens-Notiz wird verteilt."""
    m = mgr(hass)
    m.learn_barcode("111", "Batterien", None, None, "AA")
    m.learn_barcode("222", "Batterien", None, None, "AAA")
    m.update_product("batterien|aa", own_note="für die Fernbedienung")
    m.update_product("batterien|aaa", own_note="Schublade im Flur")
    prods = {p["key"]: p for p in m.products()}
    assert prods["batterien|aa"]["own_note"] == "Für die Fernbedienung"
    assert prods["batterien|aaa"]["own_note"] == "Schublade im Flur"
    a = m.add_item("Batterien", note="AAA")
    assert a["own_note"] == "Schublade im Flur"
    m.update_product("batterien|aa", own_note="")  # löscht nur bei AA
    assert m.own_notes["batterien|aaa"] == "Schublade im Flur"
    # alte Daten: Notiz hing am Namen -> beide Varianten bekommen sie
    m.history["batterien"]["own_note"] = "Alter Zettel"
    m.own_notes.clear()
    m._migrate_own_notes()
    assert m.own_notes["batterien|aa"] == "Alter Zettel" and m.own_notes["batterien|aaa"] == "Alter Zettel"
    assert "own_note" not in m.history["batterien"]


async def test_auto_photo_follows_rename(hass: HomeAssistant, setup, monkeypatch) -> None:
    """📸 Wird das Produkt während des Foto-Downloads umbenannt, landet das Foto beim neuen – kein Geister-Produkt."""
    import custom_components.einkaufsliste.barcode as bc

    m = mgr(hass)
    m.add_item("Cornflakes", note="Nougat Bitu")
    m.add_product_barcode("cornflakes|nougat bitu", "4006381333931")
    jpg = b"\xff\xd8\xff\xe0" + b"x" * 400 + b"\xff\xd9"

    async def fake(hass_, code):
        m.update_product("cornflakes|nougat bitu", note="Nougat Bits")  # „Daten übernehmen“ während des Downloads
        return jpg

    monkeypatch.setattr(bc, "_download_photo", fake)
    assert await bc.async_auto_photo(hass, m, "4006381333931", "cornflakes|nougat bitu")
    keys = [p["key"] for p in m.products()]
    assert keys == ["cornflakes|nougat bits"]
    assert m.products()[0]["photos"] == 1


async def test_add_product_same_name_with_note(hass: HomeAssistant, setup) -> None:
    """📦 Katalog ➕: „Batterien“ gibt es schon -> mit Eigener Notiz zum Unterscheiden anlegen, so oft man will."""
    m = mgr(hass)
    m.add_product("Batterien")
    with pytest.raises(ValueError):
        m.add_product("Batterien")  # ohne Notiz: gibt es schon
    p = m.add_product("Batterien", note="AAA")
    assert p["key"] == "batterien|aaa"
    m.add_product("Batterien", note="AA")
    with pytest.raises(ValueError):
        m.add_product("batterien", note="aa")
    keys = [x["key"] for x in m.products() if x["name"] == "Batterien"]
    assert sorted(keys) == ["batterien|aa", "batterien|aaa"]  # der nackte Name steckt hinter den Varianten
    m.update_product("batterien|aaa", note="AAA 4er")  # Umbenennen zieht die Variante mit
    assert "batterien|aaa 4er" in [x["key"] for x in m.products()] and "batterien|aaa" not in [x["key"] for x in m.products()]
    m.add_product("Batterien", note="9V", barcode="4006381333931")
    assert m.barcodes["4006381333931"]["note"] == "9V"
    await m.async_forget_product("batterien|aa")
    assert "batterien|aa" not in [x["key"] for x in m.products()]


async def test_own_note_is_identity_without_barcode(hass: HomeAssistant, setup) -> None:
    """✏️ Eigene Notiz = Erkennungsmerkmal bei Produkten ohne Barcode; mit Barcode bleibt sie getrennt."""
    m = mgr(hass)
    a = m.add_item("Batterien", own_note="AA")
    b = m.add_item("Batterien", own_note="AAA")
    assert a["id"] != b["id"] and a["note"] == "AA" and b["note"] == "AAA"
    assert not a.get("own_note")
    again = m.add_item("Batterien", own_note="AA")
    assert again["id"] == a["id"]  # gleiche Notiz = dasselbe Produkt
    # Bearbeiten: neue Eigene Notiz bei Artikel ohne Notiz wird Erkennungsmerkmal
    c = m.add_item("Kerzen")
    m.update_item(c["id"], own_note="Weiß")
    assert m.get_item(c["id"])["note"] == "Weiß"
    # mit Barcode: bleibt Eigene Notiz, kein neues Produkt
    m.learn_barcode("4006381333931", "Cola", None, None)
    d = m.add_item("Cola", own_note="Für Marco")
    assert not d.get("note") and d["own_note"] == "Für Marco"


async def test_own_note_known_stays_on_product(hass: HomeAssistant, setup) -> None:
    """Hat das Produkt die Eigene Notiz schon (alte Daten), macht erneutes Eintragen kein zweites Produkt daraus."""
    m = mgr(hass)
    a = m.add_item("Kaffee")
    m.update_product("kaffee", own_note="Fair gehandelt")
    b = m.add_item("Kaffee", own_note="Fair gehandelt")
    assert b["id"] == a["id"] and not b.get("note")


async def test_own_notes_in_state(hass: HomeAssistant, setup) -> None:
    """✏️ Eigene Notizen stehen im Zustand, damit alle Suchen in der Karte danach suchen können."""
    m = mgr(hass)
    m.learn_barcode("333", "Batterie", None, None, "9V Block")
    m.update_product("batterie|9v block", own_note="Rauchmelder")
    assert m.as_dict()["own_notes"]["batterie|9v block"] == "Rauchmelder"


async def test_catalog_in_state_and_clash_message(hass: HomeAssistant, setup) -> None:
    """Ganzer Katalog steht im Zustand (für Vorschläge); „gibt es schon“ nennt die Notiz."""
    m = mgr(hass)
    m.add_product("Batterien", note="9V Block")
    m.add_product("Batterien", note="AA")
    cat = m.as_dict()["catalog"]
    assert {"Batterien|9V Block", "Batterien|AA"} <= {f"{c['name']}|{c['note']}" for c in cat}
    with pytest.raises(ValueError, match="Batterien – AA"):
        m.update_product("batterien|9v block", note="AA")


async def test_old_notes_to_own_notes_no_clash(hass: HomeAssistant, setup) -> None:
    """Zwei Produkte gleichen Namens: alte Notiz löschen + als Eigene Notiz eintragen führt nicht zu „gibt es schon“."""
    m = mgr(hass)
    m.add_item("Batterien", note="AA")
    m.add_item("Batterien", note="AAA")
    # 1. Produkt: alte Notiz löschen, speichern – dann Eigene Notiz eintragen
    m.update_product("batterien|aa", note="")
    m.update_product("batterien", own_note="AA")
    keys = {p["key"] for p in m.products()}
    assert "batterien|aa" in keys and "batterien" not in keys
    # 2. Produkt: dasselbe – kein Zusammenstoß mit dem ersten
    m.update_product("batterien|aaa", note="")
    m.update_product("batterien", own_note="AAA")
    keys = {p["key"] for p in m.products()}
    assert {"batterien|aa", "batterien|aaa"} <= keys
    # Name nur einmal: Eigene Notiz bleibt Eigene Notiz (keine Variante)
    m.add_item("Kaffee")
    m.update_product("kaffee", own_note="Fair")
    assert "kaffee" in {p["key"] for p in m.products()}


async def test_offers_alt_type(hass: HomeAssistant, setup) -> None:
    """🔀 Barcode-Artikel ohne eigenes Angebot: Angebote für den Typ („Proteinriegel“), höchstens 4, als „Andere Marke“."""
    from custom_components.einkaufsliste import barcode as bc
    from custom_components.einkaufsliste import offers as mod
    assert bc.product_type({"generic_name_de": "Proteinriegel"}, "Erdbeer Max Balance") == "Proteinriegel"
    assert bc.product_type({"categories_tags": ["en:snacks", "de:protein-riegel"]}) == "protein riegel"
    assert bc.product_type({"generic_name_de": "Erdbeer Max Balance"}, "Erdbeer Max Balance") is None
    m = mgr(hass)
    m.learn_barcode("4001234567890", "Erdbeer Max Balance", None, None, "Eat Me!")
    m.add_item("Erdbeer Max Balance", note="Eat Me!")
    base = {"price": 1.0, "advertisers": [{"name": "Lidl"}], "description": "",
            "validityDates": [{"from": "2026-01-01T00:00:00Z", "to": "2099-01-01T00:00:00Z"}]}
    riegel = [{**base, "id": n, "price": 1.0 + n / 10, "product": {"name": "Proteinriegel Schoko"}} for n in range(6)]

    async def fake_search(session, dom, key, query, zip_code, limit=20):
        return riegel if query == "Proteinriegel" else []

    async def fake_type(hass_, code, name=None):
        return "Proteinriegel"
    with patch("custom_components.einkaufsliste.offers.asyncio.sleep"), \
         patch.object(mod.Offers, "_search", side_effect=fake_search), \
         patch("custom_components.einkaufsliste.barcode.async_product_type", side_effect=fake_type):
        m.offers_cfg = {"enabled": True, "zip": "48565", "key": "K", "stores": [], "hours": 6}
        res = await m.offers._run(m.offers_cfg)
    assert res["ok"]
    got = m.offers_data["erdbeer max balance"]
    assert len(got) == 4 and all("Proteinriegel" in o["alt"] for o in got) and got[0]["p"] == 1.0
    assert m.barcodes["4001234567890"]["type"] == "Proteinriegel"


async def test_offers_words_and_category(hass: HomeAssistant, setup) -> None:
    """🔤 „H-Milch“: Namen in Wörter zerlegen, einzeln suchen („Milch“), nach Treffern + Kategorie bewerten, höchstens 4."""
    from custom_components.einkaufsliste import offers as mod
    assert mod.name_words("H-Milch 3,5% Weihenstephan 1L") == ["milch", "weihenstephan"]
    assert mod.name_words("Eat Me! Erdbeer Max Balance") == ["erdbeer", "balance"]
    m = mgr(hass)
    cat = next(c for c in m.categories if c["name"] != "")
    m.add_item("H-Milch", category_id=cat["id"])
    base = {"advertisers": [{"name": "Lidl"}], "description": "",
            "validityDates": [{"from": "2026-01-01T00:00:00Z", "to": "2099-01-01T00:00:00Z"}]}
    milch = [{**base, "id": n, "price": 2.0 - n / 10, "product": {"name": "Frische Vollmilch"}} for n in range(6)]
    queries: list[str] = []

    async def fake_search(session, dom, key, query, zip_code, limit=20):
        queries.append(query)
        return milch if query == "milch" else []
    with patch("custom_components.einkaufsliste.offers.asyncio.sleep"), \
         patch.object(mod.Offers, "_search", side_effect=fake_search):
        m.offers_cfg = {"enabled": True, "zip": "48565", "key": "K", "stores": [], "hours": 6}
        res = await m.offers._run(m.offers_cfg)
    assert res["ok"]
    got = m.offers_data["h-milch"]
    assert "H-Milch" in queries and queries.index("H-Milch") < len(queries) - 1
    assert len(got) == 4 and all(o["alt"] == "Milch" for o in got) and got[0]["p"] == 1.5


def test_nice_hyphen_words():
    from custom_components.einkaufsliste.manager import _nice

    assert _nice("h-milch") == "H-Milch"
    assert _nice("coca-cola") == "Coca-Cola"
    assert _nice("ben-und-jerry") == "Ben-und-Jerry"
    assert _nice("iPhone-case") == "iPhone-case"  # groß/gemischt getippt bleibt
    assert _nice("  t-shirt ") == "T-Shirt"


async def test_offer_take_extra_keeps_my_product(hass: HomeAssistant, setup) -> None:
    """🔀 Ähnliches Angebot „zusätzlich“: dein Produkt bleibt offen, Angebots-Artikel kommt dazu und geht mit dem Angebot wieder."""
    from datetime import timedelta as td
    m = mgr(hass)
    now = dt_util.utcnow()
    soon = (now + td(days=2)).isoformat()
    milch = m.add_item("H-Milch", store_id=None)
    off = m.take_offer({"p": 0.99, "to": soon, "r": "Lidl", "d": "Frische Vollmilch"}, item_id=milch["id"], store_id=None, extra=True)
    assert off["name"] == "Frische Vollmilch" and off["from_offer"] and "orig" not in off
    assert not milch["checked"] and milch in m.items  # dein Produkt bleibt offen
    m.expire_offers(now + td(days=3))
    m.expire_offers(now + td(days=4, hours=1))
    assert off not in m.items  # Angebots-Artikel ist weg
    assert milch in m.items and not milch["checked"]  # dein Produkt unverändert
    # zum Vergleich „ersetzen“: Original wird abgehakt
    kaffee = m.add_item("Kaffee", store_id=None)
    jac = m.take_offer({"p": 4.99, "to": soon, "r": "Lidl", "d": "Jacobs"}, item_id=kaffee["id"], store_id=None)
    assert kaffee["checked"] and jac["orig"]["name"] == "Kaffee"


async def test_privacy_switch(hass: HomeAssistant, setup) -> None:
    """🔒 Datenschutz-Schalter: gilt für alle, steht im Zustand und bleibt nach dem Neustart."""
    m = mgr(hass)
    assert m.as_dict()["settings"]["privacy"] is False
    m.set_privacy(True)
    assert m.as_dict()["settings"]["privacy"] is True
    assert m._to_storage()["privacy"] is True
    m.set_privacy(False)
    assert m.as_dict()["settings"]["privacy"] is False


async def test_grocy_import(hass, setup, hass_ws_client, hass_read_only_access_token, aioclient_mock):
    """🥫 Grocy-Import: Vorschau (Schlüssel im Header, nicht gespeichert), Auswahl, Katalog, Barcodes, Kategorien."""
    from custom_components.einkaufsliste.grocy_import import clean_base
    assert clean_base("192.168.1.5:9283/api/") == "http://192.168.1.5:9283"
    assert clean_base("https://grocy.example.org/") == "https://grocy.example.org"
    assert clean_base("http://grocy.local/grocy/api") == "http://grocy.local/grocy"
    for bad in ("", "ftp://x", "http://user:pw@host/"):
        with pytest.raises(ValueError):
            clean_base(bad)
    m = mgr(hass)
    m.add_item("Milch")  # gibt es schon
    base = "http://grocy.local:9283/api/objects"
    aioclient_mock.get(f"{base}/products", json=[
        {"id": "1", "name": "Cookies", "product_group_id": "1"},
        {"id": "2", "name": "Milch", "product_group_id": "2"},
        {"id": "3", "name": "  Nudeln   Spaghetti ", "product_group_id": None, "active": "1"},
        {"id": "4", "name": "Altlast", "active": "0"},
        {"id": "5", "name": ""},
    ])
    aioclient_mock.get(f"{base}/product_barcodes", json=[
        {"product_id": "1", "barcode": "4006381333931"},
        {"product_id": "1", "barcode": "4006381333931"},
        {"product_id": "1", "barcode": "MDETEST24"},
        {"product_id": "3", "barcode": "22111968"},
        {"product_id": "3", "barcode": "123"},
    ])
    aioclient_mock.get(f"{base}/product_groups", json=[{"id": "1", "name": "Süßes"}, {"id": "2", "name": "Milchprodukte"}])
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/grocy/preview", "url": "grocy.local:9283", "api_key": "GEHEIM"})
    res = await client.receive_json()
    assert res["success"], res
    rows = {r["name"]: r for r in res["result"]["rows"]}
    assert set(rows) == {"Cookies", "Milch", "Nudeln Spaghetti"}  # inaktiv und namenlos fehlen
    assert rows["Cookies"]["barcodes"] == ["4006381333931"] and rows["Cookies"]["group"] == "Süßes"
    assert rows["Nudeln Spaghetti"]["barcodes"] == ["22111968"] and rows["Nudeln Spaghetti"]["group"] is None
    assert rows["Milch"]["exists"] is True and rows["Cookies"]["exists"] is False
    assert res["result"]["inactive"] == 1 and res["result"]["bad_codes"] == 2
    assert aioclient_mock.mock_calls[0][3]["GROCY-API-KEY"] == "GEHEIM"
    assert "GEHEIM" not in str(m.as_dict()) and "GEHEIM" not in str(m._to_storage())  # Schlüssel wird nicht gespeichert
    # übernehmen: Cookies + Nudeln (Milch gibt es schon -> übersprungen)
    await client.send_json({"id": 2, "type": "einkaufsliste/grocy/import", "make_categories": True, "rows": [
        {"name": "Cookies", "group": "Süßes", "barcodes": ["4006381333931"]},
        {"name": "Milch", "group": "Milchprodukte", "barcodes": []},
        {"name": "Nudeln Spaghetti", "group": None, "barcodes": ["22111968", "4006381333931"]},
    ]})
    res = await client.receive_json()
    assert res["success"] and res["result"] == {"added": 2, "exists": 1, "failed": 0, "codes_added": 2,
                                                "codes_skipped": 1, "categories_made": 1}, res
    keys = {p["key"]: p for p in m.products()}
    assert "cookies" in keys and keys["cookies"]["barcodes"] == ["4006381333931"]
    assert m.category_by_id(keys["cookies"]["category_id"])["name"] == "Süßes"
    assert not any(c["name"] == "Milchprodukte" for c in m.categories)  # Milch wurde übersprungen -> keine Kategorie
    # nur Admins
    ro = await hass_ws_client(hass, hass_read_only_access_token)
    await ro.send_json({"id": 1, "type": "einkaufsliste/grocy/preview", "url": "x", "api_key": "y"})
    assert (await ro.receive_json())["error"]["code"] == "unauthorized"


async def test_grocy_errors(hass, setup, hass_ws_client, aioclient_mock):
    """🥫 Grocy-Fehler kommen als verständliche Meldung (falscher Schlüssel, falsche Adresse, nicht erreichbar)."""
    import aiohttp
    client = await hass_ws_client(hass)
    aioclient_mock.get("http://g1/api/objects/products", status=401)
    aioclient_mock.get("http://g2/api/objects/products", status=404)
    aioclient_mock.get("http://g3/api/objects/products", exc=aiohttp.ClientError())
    aioclient_mock.get("http://g4/api/objects/products", text="<html>kein json</html>")
    for n, (host, text) in enumerate([("g1", "Schlüssel"), ("g2", "kein Grocy"), ("g3", "nicht erreichbar"), ("g4", "lesbare")], 1):
        await client.send_json({"id": n, "type": "einkaufsliste/grocy/preview", "url": host, "api_key": "k"})
        res = await client.receive_json()
        assert not res["success"] and text in res["error"]["message"], res
    await client.send_json({"id": 9, "type": "einkaufsliste/grocy/preview", "url": "g1", "api_key": " "})
    assert "Schlüssel" in (await client.receive_json())["error"]["message"]


async def _grocy_set(client, n, **kw):
    await client.send_json({"id": n, "type": "einkaufsliste/grocy/set", **kw})
    return await client.receive_json()


async def test_grocy_sync_products_and_secret(hass, setup, hass_ws_client, hass_read_only_access_token, aioclient_mock):
    """📦 Dauer-Sync B: neue Produkte kommen von selbst, nichts wird überschrieben; Schlüssel bleibt geheim."""
    import io, json, zipfile
    from custom_components.einkaufsliste.transfer import async_export
    m = mgr(hass)
    m.add_item("Milch")
    base = "http://grocy.local:9283/api/objects"
    aioclient_mock.get(f"{base}/products", json=[{"id": "1", "name": "Cookies"}, {"id": "2", "name": "Milch"}])
    aioclient_mock.get(f"{base}/product_barcodes", json=[{"product_id": "1", "barcode": "4006381333931"}])
    aioclient_mock.get(f"{base}/product_groups", json=[])
    client = await hass_ws_client(hass)
    res = await _grocy_set(client, 1, url="grocy.local:9283", api_key="GEHEIM", b_on=True, b_hours=3)
    assert res["success"], res
    await hass.async_block_till_done()
    assert "Cookies" in [h for h in m.history.values() for h in [h.get("name", "")]] or "cookies" in m.history
    info = m.as_dict()["settings"]["grocy"]
    assert info["has_key"] and info["b_on"] and not info["a_on"] and info["count_b"] == 1 and info["status"]["ok"]
    assert "GEHEIM" not in str(m.as_dict())
    # Sicherung enthält den Schlüssel nicht
    raw = await async_export(m)
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        assert "GEHEIM" not in zf.read("data.json").decode()
    # nur Admin
    ro = await hass_ws_client(hass, hass_read_only_access_token)
    await ro.send_json({"id": 5, "type": "einkaufsliste/grocy/set", "url": "x", "api_key": "y"})
    assert not (await ro.receive_json())["success"]
    # Schlüssel leer lassen = alten behalten; ohne Schlüssel anschalten = Fehler
    res = await _grocy_set(client, 2, url="grocy.local:9283", api_key="", b_on=True)
    assert res["success"] and m.grocy["api_key"] == "GEHEIM"
    res = await _grocy_set(client, 3, url="andere:1", api_key="", b_on=True)
    assert not res["success"] and "Schlüssel" in res["error"]["message"]
    res = await _grocy_set(client, 4, url="grocy.local:9283", a_mode="quatsch", a_on=True)
    assert not res["success"]
    # Entfernen
    await client.send_json({"id": 6, "type": "einkaufsliste/grocy/clear"})
    assert (await client.receive_json())["success"] and not m.grocy and m.as_dict()["settings"]["grocy"] is None


async def test_grocy_sync_lists(hass, setup, hass_ws_client, aioclient_mock):
    """🛒 Dauer-Sync A: Holen & löschen, behalten + abhaken, voller Abgleich."""
    m = mgr(hass)
    base = "http://g:9283/api/objects"
    rows = [{"id": "10", "shopping_list_id": "1", "product_id": "1", "amount": "3", "note": None},
            {"id": "11", "shopping_list_id": "1", "product_id": None, "amount": "1", "note": "Grillkohle"},
            {"id": "12", "shopping_list_id": "2", "product_id": None, "note": "andere Liste"}]
    aioclient_mock.get(f"{base}/shopping_list", json=rows)
    aioclient_mock.get(f"{base}/products", json=[{"id": "1", "name": "Bananen"}, {"id": "2", "name": "Brot"}])
    aioclient_mock.delete(f"{base}/shopping_list/10", status=204)
    aioclient_mock.delete(f"{base}/shopping_list/11", status=204)
    client = await hass_ws_client(hass)
    # --- move
    res = await _grocy_set(client, 1, url="g:9283", api_key="GEHEIMKEY9", a_on=True, a_mode="move")
    assert res["success"], res
    await hass.async_block_till_done()
    names = {i["name"]: i for i in m.items}
    assert set(names) == {"Bananen", "Grillkohle"} and names["Bananen"]["quantity"] == "3x"
    deleted = [c[1].path for c in aioclient_mock.mock_calls if c[0] == "DELETE"]
    assert sorted(deleted) == ["/api/objects/shopping_list/10", "/api/objects/shopping_list/11"]
    assert not m.grocy["links"]
    # --- keep: verknüpft, Abhaken löscht die Grocy-Zeile (Grocy-Attrappe, die gelöschte Zeilen wirklich vergisst)
    for i in list(m.items):
        m.remove_item(i["id"])
    from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse as _R  # noqa: PLC0415
    gone: set[str] = set()
    aioclient_mock.clear_requests()
    async def _list(method, url, data):
        return _R("GET", url, json=[r for r in rows[:2] if r["id"] not in gone])

    async def _del(method, url, data):
        gone.add("10")
        return _R("DELETE", url, status=204)

    aioclient_mock.get(f"{base}/shopping_list", side_effect=_list)
    aioclient_mock.get(f"{base}/products", json=[{"id": "1", "name": "Bananen"}])
    aioclient_mock.delete(f"{base}/shopping_list/10", side_effect=_del)
    await _grocy_set(client, 2, url="g:9283", a_on=True, a_mode="keep")
    await hass.async_block_till_done()
    banana = next(i for i in m.items if i["name"] == "Bananen" and not i["checked"])
    assert "10" in m.grocy["links"] and not [c for c in aioclient_mock.mock_calls if c[0] == "DELETE"]
    m.set_checked(banana["id"], True, by="Test")
    await client.send_json({"id": 3, "type": "einkaufsliste/grocy/run"})
    res = await client.receive_json()
    assert res["success"] and res["result"]["status"]["ok"]
    assert [c[1].path for c in aioclient_mock.mock_calls if c[0] == "DELETE"] == ["/api/objects/shopping_list/10"]
    assert "10" not in m.grocy["links"]
    assert "GEHEIMKEY9" not in str(m.as_dict())


async def test_grocy_sync_full(hass, setup, hass_ws_client, aioclient_mock):
    """🛒 Voller Abgleich: Offenes von uns wandert nach Grocy (Produkt oder Notiz), Zeile weg -> bei uns abgehakt."""
    m = mgr(hass)
    base = "http://g:9283/api/objects"
    aioclient_mock.get(f"{base}/shopping_list", json=[])
    aioclient_mock.get(f"{base}/products", json=[{"id": "2", "name": "Brot"}])
    aioclient_mock.post(f"{base}/shopping_list", json={"created_object_id": 77})
    m.add_item("Brot", quantity="2x")
    m.add_item("Kerzen")
    client = await hass_ws_client(hass)
    res = await _grocy_set(client, 1, url="g:9283", api_key="K", a_on=True, a_mode="sync")
    assert res["success"], res
    await hass.async_block_till_done()
    posts = [c[2] for c in aioclient_mock.mock_calls if c[0] == "POST"]
    assert {"shopping_list_id": 1, "amount": 2.0, "product_id": 2} in posts
    assert {"shopping_list_id": 1, "amount": 1, "note": "Kerzen"} in posts
    assert set(m.grocy["links"]) == {"77"}


async def test_catalog_csv_import(hass, setup, hass_ws_client, hass_read_only_access_token):
    """📄 CSV/Text in den Katalog: Kopfzeile oder feste Reihenfolge, Kategorie, Barcode, Notiz; nur Admin."""
    m = mgr(hass)
    m.add_item("Milch")
    client = await hass_ws_client(hass)
    csv_text = "Name;Kategorie;EAN;Notiz\nMilch;Milchprodukte;4006381333931;Bio\nKekse;Süßes;4001234567894;Schoko\n;leer\nBrot;;;\n"
    await client.send_json({"id": 1, "type": "einkaufsliste/import/catalog", "text": csv_text, "preview": True})
    res = await client.receive_json()
    assert res["success"] and res["result"] == {"rows": 3, "exists": 1, "sample": ["Milch", "Kekse", "Brot"]}
    assert "kekse" not in m.history  # Vorschau legt nichts an
    await client.send_json({"id": 2, "type": "einkaufsliste/import/catalog", "text": csv_text})
    res = await client.receive_json()
    assert res["success"] and res["result"]["added"] == 2 and res["result"]["exists"] == 1, res
    assert "kekse" in m.history and "brot" in m.history
    assert m.barcodes["4001234567894"]["name"] == "Kekse" and m.barcodes["4001234567894"]["note"] == "Schoko"
    assert any(c["name"] == "Süßes" for c in m.categories)
    # einfache Liste ohne Spalten
    await client.send_json({"id": 3, "type": "einkaufsliste/import/catalog", "text": "Butter\nQuark\n"})
    assert (await client.receive_json())["result"]["added"] == 2
    ro = await hass_ws_client(hass, hass_read_only_access_token)
    await ro.send_json({"id": 4, "type": "einkaufsliste/import/catalog", "text": "Nutella"})
    assert not (await ro.receive_json())["success"]


async def test_barcode_twins(hass, setup):
    """▥ Derselbe Barcode mit anderen Nullen: wird beim Zuordnen abgelehnt und in „Alles ok?“ gemeldet."""
    m = mgr(hass)
    a = m.add_product("Cola")
    b = m.add_product("Fanta")
    m.add_product_barcode(a["key"], "0012345678905")
    with pytest.raises(ValueError, match="anderen Nullen"):
        m.add_product_barcode(b["key"], "12345678905")
    # über alte Daten (z. B. Sicherung) trotzdem vorhanden -> Fund
    m.learn_barcode("12345678905", "Fanta", None, None)
    res = await m.async_check()
    ids = [f["id"] for f in res["items"]]
    assert any(i.startswith("bc_dup:") for i in ids), res
    # dasselbe Produkt, zwei Schreibweisen -> Vorschlag löscht den kürzeren
    m.barcodes.pop("12345678905")
    m.learn_barcode("12345678905", "Cola", None, None)
    res = await m.async_check(fix=True)
    assert "12345678905" not in m.barcodes and "0012345678905" in m.barcodes


async def test_note_templates(hass, setup, hass_ws_client):
    """📝 Notiz-Vorlagen: Standard, eigene Liste, zurücksetzen."""
    m = mgr(hass)
    assert "Bio" in m.as_dict()["settings"]["note_templates"] and not m.as_dict()["settings"]["note_templates_custom"]
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/note_templates/set", "items": ["bio", "BIO", " mit Zwiebeln ", ""]})
    res = await client.receive_json()
    assert res["success"] and res["result"] == ["Bio", "Mit Zwiebeln"]
    assert m.as_dict()["settings"]["note_templates_custom"]
    await client.send_json({"id": 2, "type": "einkaufsliste/note_templates/set", "items": None})
    assert "ohne Laktose" in (await client.receive_json())["result"]


async def test_ai_cook(hass, setup, hass_ws_client, hass_read_only_access_token):
    """🤖 KI-Kochen: aus ohne Assistent, Antwort mit ```json``` wird gelesen, Datenschutz sperrt, Fehler verständlich."""
    from homeassistant.core import SupportsResponse
    m = mgr(hass)
    client = await hass_ws_client(hass)
    seen = {}
    reply = {"text": '```json\n{"ideas":[{"name":"Tomatennudeln","time":"20 Min.","servings":2,"have":["Nudeln","2 Tomaten"],'
                     '"missing":["Basilikum"],"steps":["Wasser kochen","Nudeln rein"]},{"name":""},"quatsch"]}\n```', "type": "final_answer"}

    async def process(call):
        seen.update(call.data)
        return {"response": {"response_type": reply["type"], "speech": {"plain": {"speech": reply["text"]}}}}

    hass.services.async_register("conversation", "process", process, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("conversation.test_ki", "unknown")
    await client.send_json({"id": 1, "type": "einkaufsliste/ai/cook", "ingredients": ["Nudeln"]})
    assert "aus" in (await client.receive_json())["error"]["message"]
    await client.send_json({"id": 2, "type": "einkaufsliste/ai/agent", "entity_id": "conversation.nix"})
    assert not (await client.receive_json())["success"]
    await client.send_json({"id": 3, "type": "einkaufsliste/ai/agent", "entity_id": "conversation.test_ki"})
    assert (await client.receive_json())["success"] and m.ai_agent == "conversation.test_ki" and m.ai_on
    ro = await hass_ws_client(hass, hass_read_only_access_token)
    await ro.send_json({"id": 4, "type": "einkaufsliste/ai/agent", "entity_id": None})
    assert not (await ro.receive_json())["success"]
    m.add_item("Zwiebeln")
    await client.send_json({"id": 5, "type": "einkaufsliste/ai/cook", "ingredients": ["Nudeln", "Fisch?"], "use_list": True, "wishes": "vegetarisch"})
    res = await client.receive_json()
    assert res["success"], res
    idea = res["result"]["ideas"][0]
    assert len(res["result"]["ideas"]) == 1 and idea["name"] == "Tomatennudeln" and idea["missing"] == ["Basilikum"]
    assert idea["steps"] == ["Wasser kochen", "Nudeln rein"] and idea["servings"] == 2
    assert seen["agent_id"] == "conversation.test_ki" and "Zwiebeln" in seen["text"] and "vegetarisch" in seen["text"]
    # ausschalten: Assistent bleibt gemerkt, geht aber nichts mehr raus; wieder an ohne neu zu wählen
    await client.send_json({"id": 61, "type": "einkaufsliste/ai/agent", "entity_id": None, "on": False})
    assert (await client.receive_json())["success"] and not m.ai_on and m.ai_agent == "conversation.test_ki"
    assert m.as_dict()["settings"]["ai_on"] is False
    await client.send_json({"id": 62, "type": "einkaufsliste/ai/cook", "ingredients": ["Reis"]})
    assert "aus" in (await client.receive_json())["error"]["message"]
    await client.send_json({"id": 63, "type": "einkaufsliste/ai/agent", "entity_id": None, "on": True})
    assert (await client.receive_json())["success"] and m.ai_on
    # nichts eingetragen
    await client.send_json({"id": 64, "type": "einkaufsliste/ai/cook", "ingredients": []})
    assert "Zutaten" in (await client.receive_json())["error"]["message"]
    # Müll-Antwort
    reply["text"] = "Ich koche gern, aber kein JSON."
    await client.send_json({"id": 65, "type": "einkaufsliste/ai/cook", "ingredients": ["Reis"]})
    assert "lesbare" in (await client.receive_json())["error"]["message"]
    # Fehler des Assistenten
    reply.update(text="Sorry, ich bin nicht erreichbar", type="error")
    await client.send_json({"id": 66, "type": "einkaufsliste/ai/cook", "ingredients": ["Reis"]})
    assert "Fehler" in (await client.receive_json())["error"]["message"]
    # Datenschutz an -> nichts geht raus
    m.set_privacy(True)
    seen.clear()
    await client.send_json({"id": 67, "type": "einkaufsliste/ai/cook", "ingredients": ["Reis"]})
    assert "Datenschutz" in (await client.receive_json())["error"]["message"] and not seen


async def test_ai_photo(hass, setup, hass_ws_client, tmp_path):
    """📷🤖 Rezeptfoto per ai_task lesen: Bild geht als Medien-Datei raus und wird danach gelöscht, Antwort wird geprüft."""
    import base64
    from pathlib import Path
    from homeassistant.core import SupportsResponse
    m = mgr(hass)
    client = await hass_ws_client(hass)
    hass.config.media_dirs = {"local": str(tmp_path)}
    seen = {}
    reply = {"data": {"name": "  Brokkoli-Nudeln ", "servings": "4", "minutes": 25,
                      "ingredients": ["400 g Nudeln", "500 g Brokkoli", ""], "steps": ["Kochen", "Mischen"]}}

    async def gen(call):
        seen.update(call.data)
        seen["existed"] = [Path(tmp_path, ".einkaufsliste_tmp", a["media_content_id"].rsplit("/", 1)[-1]).exists() for a in call.data["attachments"]]
        return reply

    hass.services.async_register("ai_task", "generate_data", gen, supports_response=SupportsResponse.ONLY)
    jpg = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0fake").decode()
    await client.send_json({"id": 1, "type": "einkaufsliste/ai/photo", "images": [jpg]})
    assert "aus" in (await client.receive_json())["error"]["message"]
    hass.states.async_set("conversation.test_ki", "unknown")
    await client.send_json({"id": 2, "type": "einkaufsliste/ai/agent", "entity_id": "conversation.test_ki"})
    assert (await client.receive_json())["success"] and m.ai_on
    await client.send_json({"id": 3, "type": "einkaufsliste/ai/photo", "images": [jpg]})
    assert "ai_task" in (await client.receive_json())["error"]["message"]
    hass.states.async_set("ai_task.test", "unknown")
    await client.send_json({"id": 4, "type": "einkaufsliste/ai/photo", "images": ["data:image/png;base64,AAAA"]})
    assert "JPEG" in (await client.receive_json())["error"]["message"]
    await client.send_json({"id": 5, "type": "einkaufsliste/ai/photo", "images": [jpg]})
    res = await client.receive_json()
    assert res["success"], res
    r = res["result"]["recipe"]
    assert r["name"] == "Brokkoli-Nudeln" and r["ingredients"] == ["400 g Nudeln", "500 g Brokkoli"]
    assert r["servings"] == 4 and r["minutes"] == 25 and r["steps"] == ["Kochen", "Mischen"]
    assert seen["entity_id"] == "ai_task.test" and seen["existed"] == [True] and "structure" in seen
    assert not list(Path(tmp_path).rglob("*.jpg")) and not Path(tmp_path, ".einkaufsliste_tmp").exists()
    reply["data"] = {"name": "x"}
    await client.send_json({"id": 6, "type": "einkaufsliste/ai/photo", "images": [jpg]})
    assert "kein Rezept" in (await client.receive_json())["error"]["message"]
    m.set_privacy(True)
    seen.clear()
    await client.send_json({"id": 7, "type": "einkaufsliste/ai/photo", "images": [jpg]})
    assert "Datenschutz" in (await client.receive_json())["error"]["message"] and not seen


async def test_recipe_ai_flag(hass, setup, hass_ws_client):
    """🤖 Rezepte von der KI tragen ein Kennzeichen, das auch nach dem Bearbeiten bleibt."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/add", "name": "KI-Nudeln", "items": [], "steps": "Kochen", "ai": True})
    res = await client.receive_json()
    assert res["success"] and res["result"]["ai"] is True
    rid = res["result"]["id"]
    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/update", "recipe_id": rid, "name": "Meine Nudeln", "steps": "Kochen\nEssen"})
    assert (await client.receive_json())["success"]
    await client.send_json({"id": 3, "type": "einkaufsliste/recipe/add", "name": "Selbstgemacht", "items": []})
    res = await client.receive_json()
    assert res["success"] and "ai" not in res["result"]
    assert m.recipe_by_id(rid)["ai"] is True and m.recipe_by_id(rid)["name"] == "Meine Nudeln"


async def test_ai_cook_servings(hass, setup, hass_ws_client):
    """👥 Personenzahl landet im Auftrag an die KI."""
    from homeassistant.core import SupportsResponse
    m = mgr(hass)
    client = await hass_ws_client(hass)
    seen = {}

    async def process(call):
        seen["text"] = call.data["text"]
        return {"response": {"response_type": "action_done", "speech": {"plain": {"speech": '{"ideas":[{"name":"Reis","steps":["Kochen"]}]}'}}}}

    hass.services.async_register("conversation", "process", process, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("conversation.test_ki", "unknown")
    await client.send_json({"id": 1, "type": "einkaufsliste/ai/agent", "entity_id": "conversation.test_ki"})
    assert (await client.receive_json())["success"]
    await client.send_json({"id": 2, "type": "einkaufsliste/ai/cook", "ingredients": ["Reis"], "servings": 4})
    assert (await client.receive_json())["success"] and "für 4 Personen" in seen["text"]
    seen.clear()
    await client.send_json({"id": 3, "type": "einkaufsliste/ai/cook", "ingredients": ["Reis"]})
    assert (await client.receive_json())["success"] and "Personen" not in seen["text"]
    await client.send_json({"id": 4, "type": "einkaufsliste/ai/cook", "ingredients": ["Reis"], "servings": 99})
    assert not (await client.receive_json())["success"]


async def test_ai_prefs(hass, setup, hass_ws_client, hass_read_only_access_token):
    """🧂 „Immer im Haus“ und 🚫 „Das nie vorschlagen“ gehen in den Auftrag an die KI (nur Admin darf ändern)."""
    from homeassistant.core import SupportsResponse
    m = mgr(hass)
    client = await hass_ws_client(hass)
    seen = {}

    async def process(call):
        seen["text"] = call.data["text"]
        return {"response": {"response_type": "action_done", "speech": {"plain": {"speech": '{"ideas":[{"name":"Reis","steps":["Kochen"]}]}'}}}}

    hass.services.async_register("conversation", "process", process, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("conversation.test_ki", "unknown")
    await client.send_json({"id": 1, "type": "einkaufsliste/ai/agent", "entity_id": "conversation.test_ki"})
    assert (await client.receive_json())["success"]
    await client.send_json({"id": 2, "type": "einkaufsliste/ai/prefs", "pantry": "Salz, Öl\nMehl; salz", "avoid": "Nüsse, Fisch"})
    assert (await client.receive_json())["success"]
    assert m.ai_pantry == ["Salz", "Öl", "Mehl"] and m.ai_avoid == ["Nüsse", "Fisch"]
    st = m.as_dict()["settings"]
    assert st["ai_pantry"] == ["Salz", "Öl", "Mehl"] and st["ai_avoid"] == ["Nüsse", "Fisch"]
    await client.send_json({"id": 3, "type": "einkaufsliste/ai/cook", "ingredients": ["Reis", "Öl"]})
    assert (await client.receive_json())["success"]
    assert "Immer im Haus" in seen["text"] and "Salz, Mehl" in seen["text"] and "Nüsse, Fisch" in seen["text"]
    # nur eine Liste ändern lässt die andere stehen
    await client.send_json({"id": 4, "type": "einkaufsliste/ai/prefs", "avoid": ""})
    assert (await client.receive_json())["success"] and m.ai_avoid == [] and m.ai_pantry == ["Salz", "Öl", "Mehl"]
    ro = await hass_ws_client(hass, hass_read_only_access_token)
    await ro.send_json({"id": 5, "type": "einkaufsliste/ai/prefs", "pantry": "x"})
    assert not (await ro.receive_json())["success"]
    # übersteht Speichern und Laden
    assert m._to_storage()["ai_pantry"] == ["Salz", "Öl", "Mehl"]


def test_startliste_und_kategorie_schluessel():
    """🛒 Startliste: gültiges JSON, Schlüssel = Wörterbuch-Kategorien, keine Doppelten; hints tragen den Schlüssel."""
    import json
    from pathlib import Path

    from custom_components.einkaufsliste.categories import DICTIONARY, category_hints

    base = Path(__file__).parent.parent / "custom_components" / "einkaufsliste"
    start = json.loads((base / "www" / "einkaufsliste-start.json").read_text(encoding="utf-8"))
    keys = {e["key"] for e in DICTIONARY}
    assert set(start) <= keys
    names = [n for v in start.values() for n in v]
    assert len(names) >= 1000
    assert all(isinstance(n, str) and len(n.strip()) >= 3 for n in names)
    low = [n.lower() for n in names]
    assert len(low) == len(set(low))
    hints = category_hints([{"id": "c1", "name": "Obst & Gemüse"}])
    assert hints and hints[0]["key"] == "obst_gemuese" and hints[0]["id"] == "c1"


async def test_katalog_komplett_loeschen(hass, setup):
    """🧹 Alles löschen: Liste + Katalog weg, Geschäfte/Kategorien bleiben."""
    m = mgr(hass)
    m.add_item("Milch")
    m.add_item("Brot")
    m.set_favorite("Milch", None, True)
    m._set_own_note("Brot", None, "Vollkorn")
    assert m.items and m.favorites and m.own_notes
    stores, cats = len(m.stores), len(m.categories)
    res = await m.async_delete_all_products()
    assert res["items"] == 2
    assert m.items == [] and m.history == {} and m.barcodes == {} and m.photos == {}
    assert m.aliases == {} and m.favorites == {} and m.own_notes == {} and m.catalog_extra == {} and m.typos == {}
    assert len(m.stores) == stores and len(m.categories) == cats


async def test_eigene_kategorien_pro_geschaeft(hass, setup):
    """🗂️ Geschäft mit eigenen Kategorien: Auswahl wird geprüft, None = wie überall."""
    m = mgr(hass)
    store = m.stores[0]["id"]
    c1, c2 = m.categories[0]["id"], m.categories[1]["id"]
    e = m.update_group("stores", store, cats=[c1, "gibtsnicht", c1])
    assert e["cats"] == [c1]
    assert m.as_dict()["stores"][0]["cats"] == [c1]
    e = m.update_group("stores", store, cats=[c2, c1])
    assert e["cats"] == [c2, c1]
    e = m.update_group("stores", store, cats=None)
    assert e["cats"] is None


async def test_werkseinstellungen(hass, setup):
    """💣 Werkseinstellungen: alles weg, Standard-Geschäfte/-Kategorien kommen zurück, nur die PIN bleibt."""
    m = mgr(hass)
    m.add_item("Milch")
    m.add_recipe("Suppe", [{"name": "Zwiebel"}])
    m.add_store("Hofladen") if hasattr(m, "add_store") else m.stores.append({"id": "x1", "name": "Hofladen", "color": "#000", "icon": "store"})
    m.grocy = {"url": "http://g", "api_key": "k"}
    m.spend = True
    m.pin_hash = "abc"
    m.photo_dir.mkdir(parents=True, exist_ok=True)
    (m.photo_dir / "rest.jpg").write_bytes(b"x")
    res = await m.async_factory_reset()
    assert res["items"] == 1 and res["recipes"] == 1 and res["files"] == 1
    assert m.items == [] and m.recipes == [] and m.grocy == {} and m.spend is False and m.history == {}
    assert not any(s["name"] == "Hofladen" for s in m.stores) and m.stores and m.categories and m.recipe_groups
    assert m.pin_hash == "abc"
    assert not list(m.photo_dir.iterdir())
    m.add_item("Brot")  # läuft danach normal weiter
    assert [i["name"] for i in m.items] == ["Brot"]


async def test_liste_loeschen_pro_geschaeft(hass, setup):
    """🧽 Erledigte / alle Artikel pro Geschäft löschen – der Katalog (Verlauf, Notizen) bleibt."""
    m = mgr(hass)
    netto, aldi = m.find_store("netto"), m.find_store("aldi")
    a = m.add_item("Milch", store_id=aldi)
    m.add_item("Brot", store_id=aldi)
    m.add_item("Käse", store_id=netto)
    m.set_checked(a["id"], True, None, None)
    m._set_own_note("Brot", None, "1,29 €")
    assert m.purge_items("done", aldi)["removed"] == 1  # nur das Erledigte bei Aldi
    assert sorted(i["name"] for i in m.items) == ["Brot", "Käse"]
    assert m.purge_items("all", aldi)["removed"] == 1  # Rest von Aldi
    assert [i["name"] for i in m.items] == ["Käse"]  # Netto unberührt
    assert "milch" in m.history and m.own_notes  # Katalog bleibt
    assert m.purge_items("all")["removed"] == 1 and m.items == []


def test_pdf_leser_dateien_vorhanden():
    """📄 PDF einlesen: pdf.js liegt mit Lizenz im Paket und die Karte kennt den Knopf."""
    from pathlib import Path
    www = Path(__file__).parent.parent / "custom_components" / "einkaufsliste" / "www"
    for name in ("pdf.min.js", "pdf.worker.min.js", "LICENSE-pdf.js.txt"):
        assert (www / "pdf" / name).stat().st_size > 1000, name
    card = (www / "einkaufsliste-card.js").read_text(encoding="utf-8")
    assert 'data-sp="pdf"' in card and "elPdfRead" in card and "/pdf/pdf.min.js" in card


async def test_pakete_werden_gebuendelt(hass, hass_ws_client, setup):
    """⏱️ Viele schnelle Änderungen = wenige Pakete an die Karte; die Diagnose-Zähler laufen mit."""
    import asyncio
    m = mgr(hass)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/subscribe"})
    assert (await client.receive_json())["success"]
    await client.receive_json()  # erster Stand
    base_changes, base_pushes = m.stat_changes, m.stat_pushes
    for i in range(20):
        m.add_item("Artikel" + "abcdefghijklmnopqrst"[i])
    await asyncio.sleep(0.8)
    await hass.async_block_till_done()
    assert m.stat_changes - base_changes >= 20
    assert m.stat_pushes - base_pushes == 1
    last = None
    while True:
        try:
            last = await asyncio.wait_for(client.receive_json(), 0.3)
        except asyncio.TimeoutError:
            break
    assert last and len(last["event"]["items"]) == 20


async def test_last_anzeige(hass, setup):
    """📊 load_info liefert Zähler und Paketgröße."""
    m = mgr(hass)
    m.add_item("Milch")
    info = m.load_info()
    assert info["changes"] >= 1 and info["items"] == 1 and info["packet_kb"] >= 1 and info["per_minute"] > 0


async def test_cleanup_settings_in_card(hass: HomeAssistant, setup, freezer) -> None:
    """🧹 Aufräumen in der Karte: Tag/Uhrzeit/Mindestalter ändern, ganz ausschalten – Wecker wird neu gestellt."""
    m = mgr(hass)
    freezer.move_to(datetime(2026, 9, 22, 18, 0, tzinfo=tz()))  # Dienstag
    m.async_stop()
    m.async_start_scheduler()
    # Startwerte kommen noch aus den alten Integrations-Optionen (So 3 Uhr, 7 Tage)
    st = m.as_dict()["settings"]
    assert (st["cleanup_weekday"], st["cleanup_time"], st["min_age_days"], st["cleanup_on"]) == (6, "03:00", 7, True)
    res = m.set_cleanup(weekday=2, time="04:30", min_age_days=0)  # Mittwoch 4:30, alles Offene
    assert res["on"] and res["next_cleanup"].startswith("2026-09-23T04:30")
    st = m.as_dict()["settings"]
    assert (st["cleanup_weekday"], st["cleanup_time"], st["min_age_days"]) == (2, "04:30", 0)
    item = m.add_item("Nudeln")
    events = []
    hass.bus.async_listen("einkaufsliste_cleanup", lambda e: events.append(e))
    target = datetime(2026, 9, 23, 4, 30, tzinfo=tz())
    freezer.move_to(target)
    async_fire_time_changed(hass, target)
    await hass.async_block_till_done()
    assert events and item["checked"]  # neuer Wecker hat geklingelt
    # Ausschalten: am nächsten Mittwoch passiert nichts mehr
    m.set_cleanup(on=False)
    assert m.as_dict()["settings"]["cleanup_on"] is False
    await hass.async_block_till_done()
    assert hass.states.get("sensor.einkaufsliste_offene_artikel").attributes.get("naechstes_aufraeumen") is None
    item2 = m.add_item("Reis")
    events.clear()
    target = datetime(2026, 9, 30, 4, 30, tzinfo=tz())
    freezer.move_to(target)
    async_fire_time_changed(hass, target)
    await hass.async_block_till_done()
    assert not events and not item2["checked"]
    # Bleibt nach dem Speichern erhalten
    assert m._to_storage()["cleanup"]["on"] is False
    # Von Hand geht weiterhin
    assert m.cleanup(force=True)
    with pytest.raises(ValueError):
        m.set_cleanup(time="25:00")
    with pytest.raises(ValueError):
        m.set_cleanup(weekday=7)


async def test_cleanup_skip_stores(hass: HomeAssistant, setup) -> None:
    """🏬 Beim Aufräumen lassen sich Geschäfte ausnehmen: dort bleibt alles offen (nur „Alles abhaken“ nimmt sie mit)."""
    m = mgr(hass)
    m.set_cleanup(min_age_days=0)
    stores = m.as_dict()["stores"]
    assert len(stores) >= 2
    a, b = stores[0]["id"], stores[1]["id"]
    ia = m.add_item("Milch", store_id=a)
    ib = m.add_item("Brot", store_id=b)
    res = m.set_cleanup(skip_stores=[b, b, "gibt-es-nicht"])
    assert res["on"] and m.as_dict()["settings"]["cleanup_skip_stores"] == [b]  # doppelt/unbekannt fliegt raus
    assert m._to_storage()["cleanup"]["skip_stores"] == [b]
    m.cleanup()
    assert ia["checked"] and not ib["checked"]
    m.set_cleanup(on=False)  # andere Einstellungen ändern die Auswahl nicht
    assert m.as_dict()["settings"]["cleanup_skip_stores"] == [b]
    m.cleanup(force=True)  # „Alles abhaken“ nimmt auch ausgenommene mit
    assert ib["checked"]
    m.set_cleanup(skip_stores=[])
    assert m.as_dict()["settings"]["cleanup_skip_stores"] == []


async def test_cleanup_pin(hass: HomeAssistant, setup) -> None:
    """📌 Anpinnen: nur mit Schalter, angepinnte Artikel bleiben beim Aufräumen offen; Schalter aus = Pins zählen nicht."""
    m = mgr(hass)
    m.set_cleanup(min_age_days=0)
    assert m.as_dict()["settings"]["pin_on"] is False  # Standard aus
    a = m.add_item("Klopapier")
    b = m.add_item("Brot")
    with pytest.raises(ValueError):
        m.pin_item(a["id"], True)  # Schalter aus → kein Anpinnen
    res = m.set_cleanup(pin_on=True)
    assert res["on"] and m.as_dict()["settings"]["pin_on"] is True
    assert m._to_storage()["cleanup"]["pin_on"] is True
    m.pin_item(a["id"], True)
    assert a["pinned"] is True and m.log[-1]["a"] == "pin"
    m.cleanup()
    assert not a["checked"] and b["checked"]
    m.set_cleanup(min_age_days=3)  # andere Einstellungen lassen den Schalter stehen
    assert m.pin_on
    m.set_cleanup(pin_on=False, min_age_days=0)
    assert a.get("pinned")  # Pin bleibt gemerkt …
    m.cleanup()
    assert a["checked"]  # … zählt aber nicht, solange der Schalter aus ist
    m.set_cleanup(pin_on=True)
    c = m.add_item("Salz")
    m.pin_item(c["id"], True)
    m.cleanup(force=True)  # „Alles abhaken“ nimmt auch Angepinntes mit
    assert c["checked"]
    m.pin_item(c["id"], False)
    assert "pinned" not in c and m.log[-1]["a"] == "unpin"


async def test_cleanup_settings_ws(hass, setup, hass_ws_client) -> None:
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/cleanup/settings", "on": False})
    res = await client.receive_json()
    assert res["success"], res
    assert res["result"] == {"on": False, "next_cleanup": None}
    await client.send_json({"id": 2, "type": "einkaufsliste/cleanup/settings", "on": True, "weekday": 5, "time": "06:15", "min_age_days": 3})
    res = await client.receive_json()
    assert res["success"] and res["result"]["on"]
    st = mgr(hass).as_dict()["settings"]
    assert (st["cleanup_weekday"], st["cleanup_time"], st["min_age_days"], st["cleanup_on"]) == (5, "06:15", 3, True)


async def test_view_prefs_all_and_per_user(hass, setup, hass_ws_client, hass_admin_user) -> None:
    """👁️ Listenansicht: Standard für alle + eigene Einstellung pro Benutzer."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/view/set", "scope": "all", "prefs": {"photo": False, "quatsch": True}})
    res = await client.receive_json()
    assert res["success"] and res["result"] == {"photo": False}  # Unbekanntes fliegt raus
    await client.send_json({"id": 2, "type": "einkaufsliste/view/set", "scope": "me", "prefs": {"photo": True, "qty": False}})
    res = await client.receive_json()
    assert res["success"], res
    prefs = m.as_dict()["settings"]["view_prefs"]
    assert prefs["_all"] == {"photo": False}
    assert prefs[hass_admin_user.id] == {"photo": True, "qty": False}
    assert m._to_storage()["view_prefs"] == prefs
    await client.send_json({"id": 3, "type": "einkaufsliste/view/set", "scope": "me", "prefs": None})
    res = await client.receive_json()
    assert res["success"]
    assert hass_admin_user.id not in m.as_dict()["settings"]["view_prefs"]


async def test_view_prefs_ausblenden_und_schrift(hass, setup, hass_ws_client) -> None:
    """👁️ Ansicht: Eingabefelder ausblenden + Schriftgröße (nur s/m/l gültig)."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/view/set", "scope": "all",
                            "prefs": {"in_name": False, "tabs": False, "font": "l", "in_icons": False}})
    res = await client.receive_json()
    assert res["success"], res
    assert res["result"] == {"in_name": False, "tabs": False, "font": "l", "in_icons": False}
    await client.send_json({"id": 2, "type": "einkaufsliste/view/set", "scope": "all", "prefs": {"font": "xxl"}})
    res = await client.receive_json()
    assert res["success"] and "font" not in res["result"]
    assert m._to_storage()["view_prefs"]["_all"] == {}


async def test_view_prefs_labels_pro_benutzer(hass, setup, hass_ws_client) -> None:
    """🏷️ Beschriftungen: eigene Wahl (an UND aus) wird gespeichert."""
    client = await hass_ws_client(hass)
    for i, val in enumerate((True, False), start=1):
        await client.send_json({"id": i, "type": "einkaufsliste/view/set", "scope": "me", "prefs": {"labels": val}})
        res = await client.receive_json()
        assert res["success"], res
        assert res["result"] == {"labels": val}


async def test_catalog_add_is_logged(hass, setup) -> None:
    """📜 Neues Produkt im Katalog steht im Verlauf (Grocy-Import nicht – sonst hunderte Zeilen)."""
    m = mgr(hass)
    m.add_product("Kichererbsen", note="Dose", barcode="4001234567890")
    e = m.get_log()["entries"][0]
    assert e["a"] == "catalog" and e["n"] == "Kichererbsen" and "Dose" in e["d"] and "4001234567890" in e["d"]
    n = len(m.log)
    m.add_product("Linsen", log=False)
    assert len(m.log) == n


async def test_more_than_ten_todo_lists(hass, setup) -> None:
    """🔁 Mehr als 10 To-do-Listen gehen jetzt."""
    m = mgr(hass)
    for i in range(12):
        hass.states.async_set(f"todo.liste_{i}", "0", {"friendly_name": f"Liste {i}"})
        m.set_todo_sync(f"todo.liste_{i}", None, "keep")
    assert len(m.todo_syncs) == 12


async def test_full_sync_only_sends_items_of_the_lists_store(hass, setup) -> None:
    """🏪 Voller Abgleich mit mehreren Bring!-Listen: Lidl-Artikel nur auf die Lidl-Liste, nicht auf alle."""
    from custom_components.einkaufsliste.todo_sync import TodoSync

    m = mgr(hass)
    lidl, aldi = m.find_store("lidl"), m.find_store("aldi")
    lists: dict[str, list[dict]] = {"todo.bring_lidl": [], "todo.bring_aldi": [], "todo.bring_alles": []}
    for ent in lists:
        hass.states.async_set(ent, "0", {"friendly_name": ent})
    m.todo_syncs = [
        {"entity_id": "todo.bring_lidl", "store_id": lidl, "mode": "sync", "count": 0},
        {"entity_id": "todo.bring_aldi", "store_id": aldi, "mode": "sync", "count": 0},
        {"entity_id": "todo.bring_alles", "store_id": None, "mode": "sync", "count": 0},
    ]
    sync = TodoSync(hass, m)
    n = 0

    async def items(ent):
        return [dict(t) for t in lists[ent]]

    async def call(service, data):
        nonlocal n
        ent = data["entity_id"]
        if service == "add_item":
            n += 1
            lists[ent].append({"uid": f"u{n}", "summary": data["item"], "status": "needs_action"})
        elif service == "remove_item":
            lists[ent] = [t for t in lists[ent] if t["uid"] not in data["item"]]
        return True

    sync._items, sync._call = items, call
    m.add_item("Tomaten", store_id=lidl)
    m.add_item("Milch", store_id=aldi)
    m.add_item("Brot")  # Egal wo
    m.add_item("Shampoo", store_id=m.find_store("dm"))  # DM hat keine eigene Liste
    for cfg in m.todo_syncs:
        await sync._reconcile(cfg)
    names = lambda ent: sorted(t["summary"] for t in lists[ent])  # noqa: E731
    assert names("todo.bring_lidl") == ["Tomaten"]
    assert names("todo.bring_aldi") == ["Milch"]
    assert names("todo.bring_alles") == ["Brot", "Shampoo"]  # Egal wo + Geschäfte ohne eigene Liste
    # Verschieben: Tomaten zu Aldi -> von der Lidl-Liste weg, auf die Aldi-Liste
    tom = next(i for i in m.items if i["name"] == "Tomaten")
    tom["store_id"] = aldi
    for cfg in m.todo_syncs:
        await sync._reconcile(cfg)
    assert names("todo.bring_lidl") == []
    assert names("todo.bring_aldi") == ["Milch", "Tomaten"]
    assert not tom["checked"]  # bei uns bleibt es offen
    # Früher fälschlich überall gelandet? Wird beim nächsten Abgleich aufgeräumt
    lists["todo.bring_lidl"].append({"uid": "alt1", "summary": "Milch", "status": "needs_action"})
    m.todo_syncs[0].setdefault("links", {})["alt1"] = {"item": next(i for i in m.items if i["name"] == "Milch")["id"], "done": False}
    await sync._reconcile(m.todo_syncs[0])
    assert names("todo.bring_lidl") == []
    assert not next(i for i in m.items if i["name"] == "Milch")["checked"]


async def test_menge_standard_ist_1x(hass, setup):
    """🔢 Ohne Menge wird es 1x; eine vorhandene Menge bleibt beim nochmaligen Eintragen ohne Menge."""
    m = mgr(hass)
    a = m.add_item("Milch")
    assert a["quantity"] == "1x"
    m.update_item(a["id"], quantity="6x")
    b = m.add_item("Milch")
    assert b["id"] == a["id"] and b["quantity"] == "6x"


async def test_komma_im_namen_bleibt_ein_produkt(hass, setup):
    """Ein Name mit Komma ist genau ein Produkt (das Aufteilen gibt es nicht mehr)."""
    m = mgr(hass)
    it = m.add_item("Sandwichscheiben, Weizen")
    assert len(m.items) == 1 and "Weizen" in it["name"]


# ---------------------------------------------------------------- Review-Fixes (Python-Seite)
async def test_grocy_links_cleared_on_list_or_mode_change(hass, setup, aioclient_mock):
    """🔗 Wechselt Liste oder Abgleich-Art, werden die Verknüpfungen verworfen (sonst: „in Grocy gelöscht“ -> abgehakt)."""
    m = mgr(hass)
    base = "http://g:9283/api/objects"
    aioclient_mock.get(f"{base}/shopping_list", json=[])
    aioclient_mock.get(f"{base}/products", json=[])
    item = m.add_item("Bananen")
    with patch("custom_components.einkaufsliste.grocy_sync.GrocySync.start"):
        m.set_grocy(url="g:9283", api_key="K", list_id=1, a_on=True, a_mode="keep")
        m.grocy["links"] = {"10": {"item": item["id"], "done": False}}
        m.set_grocy(url="g:9283", api_key="", list_id=1, a_on=True, a_mode="keep")  # nichts geändert
        assert "10" in m.grocy["links"]
        m.set_grocy(url="g:9283", api_key="", list_id=2, a_on=True, a_mode="keep")  # andere Liste
        assert not m.grocy.get("links")
        m.grocy["links"] = {"10": {"item": item["id"], "done": False}}
        m.set_grocy(url="g:9283", api_key="", list_id=2, a_on=True, a_mode="sync")  # andere Art
        assert not m.grocy.get("links")
    # Sicherheitsnetz im Abgleich selbst: Markierung passt nicht -> Verknüpfungen weg, Artikel bleibt offen
    m.grocy.update(links={"10": {"item": item["id"], "done": False}}, links_for="9|keep", a_mode="keep", list_id=2)
    await m.grocy_sync.run()
    assert m.grocy["links"] == {} and not next(i for i in m.items if i["id"] == item["id"])["checked"]


async def test_pin_bruteforce_lock(hass, setup, hass_ws_client) -> None:
    """🛡️ 5 falsche PINs -> 60 s Sperre (pin/check und alte PIN bei pin/set), danach geht es wieder."""
    m = mgr(hass)
    client = await hass_ws_client(hass)
    m.set_pin("2310")
    now = [1000.0]
    with patch("custom_components.einkaufsliste.manager._monotonic", lambda: now[0]):
        for n in range(5):
            await client.send_json({"id": n + 1, "type": "einkaufsliste/pin/check", "pin": "0000"})
            assert (await client.receive_json())["result"] == {"ok": False}
        await client.send_json({"id": 10, "type": "einkaufsliste/pin/check", "pin": "2310"})  # richtig, aber gesperrt
        res = await client.receive_json()
        assert not res["success"] and "Zu viele" in res["error"]["message"]
        await client.send_json({"id": 11, "type": "einkaufsliste/pin/set", "pin": "9999", "old": "2310"})
        assert not (await client.receive_json())["success"]
        now[0] += 61
        await client.send_json({"id": 12, "type": "einkaufsliste/pin/check", "pin": "2310"})
        assert (await client.receive_json())["result"] == {"ok": True}
        # richtige PIN setzt den Zähler zurück
        for n in range(4):
            assert m.check_pin("0000") is False
        assert m.check_pin("2310") is True
        for n in range(4):
            assert m.check_pin("0000") is False
        assert m.check_pin("2310") is True


def _zip_backup(data_json: bytes | str, extra: dict[str, bytes] | None = None) -> bytes:
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("data.json", data_json)
        for name, blob in (extra or {}).items():
            zf.writestr(name, blob)
    return buf.getvalue()


async def test_backup_restore_validation(hass, setup, hass_client, hass_read_only_access_token) -> None:
    """🛡️ Kaputte/manipulierte Sicherung: klare Fehlermeldung, alte Daten bleiben unverändert; Nicht-Admin darf nicht."""
    import json as _json
    from custom_components.einkaufsliste import transfer
    m = mgr(hass)
    m.add_item("Bleibt")
    client = await hass_client()

    def wrap(data):
        return _json.dumps({"format": transfer.BACKUP_FORMAT, "version": "x", "data": data})

    for data in ({"items": [1]}, {"recipes": ["x"]}, {"stores": {"a": 1}}, {"photos": {"milch": {"id": "../../x"}}},
                 {"photos": {"milch": {"id": "abcdef", "more": ["../../x"]}}}, {"photos": {"milch": {"id": "abcdef", "db": [5]}}},
                 {"photos": {"milch": "kein dict"}}):
        resp = await client.post("/api/einkaufsliste/sicherung", data=_zip_backup(wrap(data)))
        body = await resp.json()
        assert resp.status == 400 and body["error"], data
        assert [i["name"] for i in m.items] == ["Bleibt"], data
    # kein JSON-Objekt / kaputtes JSON
    for raw in ("[1,2]", "{kaputt"):
        resp = await client.post("/api/einkaufsliste/sicherung", data=_zip_backup(raw))
        assert resp.status == 400
    assert [i["name"] for i in m.items] == ["Bleibt"]
    # nichts Verdächtiges auf die Platte geschrieben
    assert not list(m.photo_dir.parent.glob("x*"))
    # Nicht-Admin
    ro = await hass_client(hass_read_only_access_token)
    good = _zip_backup(wrap({"items": []}))
    assert (await ro.post("/api/einkaufsliste/sicherung", data=good)).status == 403
    assert [i["name"] for i in m.items] == ["Bleibt"]


async def test_backup_restore_size_cap_and_rollback(hass, setup) -> None:
    """🛡️ Zu große Sicherung (ausgepackt) wird abgelehnt; scheitert das Laden, werden die alten Daten zurückgeholt."""
    import json as _json
    from custom_components.einkaufsliste import transfer
    m = mgr(hass)
    m.add_item("Alt")
    good = _zip_backup(_json.dumps({"format": transfer.BACKUP_FORMAT, "data": {"items": []}}))
    with patch.object(transfer, "MAX_UNPACKED", 10), pytest.raises(ValueError, match="zu groß"):
        await transfer.async_restore(m, good)
    assert [i["name"] for i in m.items] == ["Alt"]
    # Laden der neuen Daten geht schief -> Rollback
    real = type(m).async_load
    calls = {"n": 0}

    async def flaky(self):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("kaputt")
        await real(self)

    with patch.object(type(m), "async_load", flaky), pytest.raises(ValueError, match="unverändert"):
        await transfer.async_restore(m, good)
    assert calls["n"] == 2 and [i["name"] for i in m.items] == ["Alt"]


async def test_stop_cancels_background_tasks(hass, setup) -> None:
    """🧹 stop() bricht laufende Hintergrund-Aufgaben ab (Grocy, To-do, Mail, Angebote)."""
    import asyncio
    from custom_components.einkaufsliste.grocy_sync import GrocySync
    from custom_components.einkaufsliste.mail_import import MailImport
    from custom_components.einkaufsliste.offers import Offers
    from custom_components.einkaufsliste.todo_sync import TodoSync
    from custom_components.einkaufsliste.netutil import track_task
    m = mgr(hass)

    async def hang(*_a, **_k):
        await asyncio.Event().wait()

    # Grocy: start() startet run() als gemerkte Aufgabe
    m.grocy = {"url": "http://g", "api_key": "K", "a_on": True, "a_mode": "keep"}
    with patch.object(GrocySync, "run", hang):
        m.grocy_sync.start()
        await asyncio.sleep(0)
        (task,) = list(m.grocy_sync._tasks)
        assert not task.done()
        m.grocy_sync.stop()
        await asyncio.sleep(0)
        assert task.cancelled() and not m.grocy_sync._tasks and m.grocy_sync._stopped
    m.grocy = {}
    for obj in (m.sync, m.mail, m.offers):
        t = track_task(hass, obj._tasks, hang())
        await asyncio.sleep(0)
        obj.stop()
        await asyncio.sleep(0)
        assert t.cancelled() and obj._stopped, type(obj).__name__
    assert isinstance(m.sync, TodoSync) and isinstance(m.mail, MailImport) and isinstance(m.offers, Offers)


async def test_offers_small_fixes(hass, setup, aioclient_mock) -> None:
    """🏷️ Kaputtes „last“-Datum bricht nichts, Skript-Adressen werden über den Rechnernamen geprüft, Datenschutz sperrt."""
    from custom_components.einkaufsliste.offers import trusted_url
    assert trusted_url("https://www.marktguru.de/app.js", "de")
    assert trusted_url("https://cdn.marktguru.de/x.js", "de") and trusted_url("https://marktguru.de/x", "de")
    for bad in ("http://www.marktguru.de/x.js", "https://marktguru.de.evil.com/x.js", "https://evil.com/?https://www.marktguru.de/",
                "https://www.marktguru.de@evil.com/x.js", "https://evilmarktguru.de/x.js", "https://www.marktguru.at/x.js", "//evil.com", ""):
        assert not trusted_url(bad, "de"), bad
    m = mgr(hass)
    m.offers_cfg = {"enabled": True, "zip": "48565", "key": "K", "stores": [], "hours": 6, "last": "kein datum"}
    with patch.object(type(m.offers), "run") as run:
        m.offers._tick()
        await hass.async_block_till_done()
    assert run.called
    # Datenschutz an: nichts ins Internet
    m.set_privacy(True)
    with pytest.raises(ValueError, match="Datenschutz"):
        await m.offers.search("Butter")
    assert await m.offers.run() == {"ok": False}
    assert aioclient_mock.call_count == 0


async def test_privacy_blocks_internet_lookups(hass, setup, hass_ws_client, aioclient_mock) -> None:
    """🔒 Datenschutz an: Barcode-Suche (Internet), Foto-Neuholen, Produkt-Infos und Auto-Foto sind serverseitig gesperrt."""
    from custom_components.einkaufsliste.barcode import async_auto_photo
    m = mgr(hass)
    client = await hass_ws_client(hass)
    m.barcodes["4008400402222"] = {"name": "Bekannt", "note": None}
    m.set_privacy(True)
    # Gemerkte Barcodes gehen weiter (kein Internet nötig) – so bricht die Karte nicht
    await client.send_json({"id": 1, "type": "einkaufsliste/barcode/lookup", "code": "4008400402222"})
    res = await client.receive_json()
    assert res["success"] and res["result"]["found"] and res["result"]["source"] == "gemerkt"
    for n, msg in enumerate([{"type": "einkaufsliste/barcode/lookup", "code": "4008400402222", "fresh": True},
                             {"type": "einkaufsliste/barcode/lookup", "code": "4005900000000"},
                             {"type": "einkaufsliste/barcode/info", "code": "4005900000000"},
                             {"type": "einkaufsliste/product/refresh", "key": "bekannt"},
                             {"type": "einkaufsliste/offers/search", "q": "Butter"}], start=2):
        await client.send_json({"id": n, **msg})
        res = await client.receive_json()
        assert not res["success"] and "Datenschutz" in res["error"]["message"], msg
    assert await async_auto_photo(hass, m, "4005900000000", "Etwas") is False
    assert aioclient_mock.call_count == 0
    # wieder aus -> geht
    m.set_privacy(False)
    for base in ("openfoodfacts", "openbeautyfacts", "openproductsfacts"):
        aioclient_mock.get(f"https://world.{base}.org/api/v2/product/4005900000000.json", status=404)
    await client.send_json({"id": 20, "type": "einkaufsliste/barcode/lookup", "code": "4005900000000"})
    assert (await client.receive_json())["result"]["found"] is False


async def test_barcode_weird_product_types(hass, setup, hass_ws_client, aioclient_mock) -> None:
    """🧱 Die Datenbank liefert Unsinn („product“ ist eine Liste, „brands“ eine Zahl) -> kein Absturz."""
    m = mgr(hass)
    client = await hass_ws_client(hass)
    aioclient_mock.get("https://world.openfoodfacts.org/api/v2/product/4008400402222.json", json={"status": 1, "product": ["x"]})
    aioclient_mock.get("https://world.openbeautyfacts.org/api/v2/product/4008400402222.json",
                       json={"status": 1, "product": {"product_name": "Pizza", "brands": 5, "stores_tags": "x"}})
    aioclient_mock.get("https://world.openproductsfacts.org/api/v2/product/4008400402222.json", status=404)
    await client.send_json({"id": 1, "type": "einkaufsliste/barcode/lookup", "code": "4008400402222"})
    res = await client.receive_json()
    assert res["success"] and res["result"]["found"] and res["result"]["name"] == "Pizza" and res["result"]["note"] is None
    aioclient_mock.clear_requests()
    aioclient_mock.get("https://world.openfoodfacts.org/api/v2/product/4005900000000.json", json={"status": 1, "product": "x"})
    for base in ("openbeautyfacts", "openproductsfacts"):
        aioclient_mock.get(f"https://world.{base}.org/api/v2/product/4005900000000.json", status=404)
    await client.send_json({"id": 2, "type": "einkaufsliste/barcode/info", "code": "4005900000000"})
    res = await client.receive_json()
    assert res["success"] and not res["result"].get("found")
    assert m is not None


async def test_liste_loeschen_behaelt_notizen(hass, setup):
    """🧽 Nach „Listen löschen“ bleiben im Katalog auch die Notizen (Notiz am Artikel + Eigene Notiz)."""
    m = mgr(hass)
    m.add_item("Bohnen", note="Dose", own_note="Marke Bonduelle")
    m.add_item("Tee")
    assert m.purge_items("all")["removed"] == 2 and m.items == []
    prods = {p["key"]: p for p in m.products()}
    from custom_components.einkaufsliste.manager import product_key
    k = product_key("Bohnen", "Dose")
    assert k in prods, sorted(prods)
    assert prods[k]["note"] == "Dose" and prods[k]["own_note"] == "Marke Bonduelle"


async def test_view_prefs_anim_pro_benutzer(hass, setup, hass_ws_client) -> None:
    """✔️ Abhak-Animation: eigene Wahl (an UND aus) wird gespeichert."""
    client = await hass_ws_client(hass)
    for i, val in enumerate((False, True), start=1):
        await client.send_json({"id": i, "type": "einkaufsliste/view/set", "scope": "me", "prefs": {"anim": val}})
        res = await client.receive_json()
        assert res["success"], res
        assert res["result"] == {"anim": val}


async def test_view_prefs_gruss_pro_benutzer(hass, setup, hass_ws_client) -> None:
    """👋 Gruß in der Leiste: eigene Wahl (an UND aus) wird gespeichert."""
    client = await hass_ws_client(hass)
    for i, val in enumerate((False, True), start=1):
        await client.send_json({"id": i, "type": "einkaufsliste/view/set", "scope": "me", "prefs": {"greet": val}})
        res = await client.receive_json()
        assert res["success"], res
        assert res["result"] == {"greet": val}


async def test_wochenplan_rezepte(hass, setup) -> None:
    """📅 Rezepte: Wunsch / Diese Woche; Zurücksetzen am Wochentag lässt Wünsche stehen."""
    m = mgr(hass)
    a = m.add_recipe("Lasagne", [{"name": "Nudelplatten"}])
    b = m.add_recipe("Pizza", [{"name": "Mehl"}])
    c = m.add_recipe("Suppe", [{"name": "Möhren"}])
    assert a["plan"] == ""
    m.update_recipe(a["id"], plan="week")
    m.update_recipe(b["id"], plan="wish")
    m.update_recipe(c["id"], plan="quatsch")  # ungültig -> nichts
    assert [r["plan"] for r in m.recipes] == ["week", "wish", ""]
    assert m.reset_plan() == 1
    assert [r["plan"] for r in m.recipes] == ["", "wish", ""]
    # Einstellung: Wochentag und an/aus
    m.set_plan_reset(on=False, day=3)
    assert (m.plan_reset_on, m.plan_reset_day) == (False, 3)
    with pytest.raises(ValueError):
        m.set_plan_reset(day=9)
    # Zeitpunkt: letzter Donnerstag 03:30
    now = datetime(2026, 10, 15, 12, 0, tzinfo=tz())  # Donnerstag
    assert m._last_planned_plan_reset(now) == datetime(2026, 10, 15, 3, 30, tzinfo=tz())
    now = datetime(2026, 10, 15, 2, 0, tzinfo=tz())  # vor 03:30 -> Woche davor
    assert m._last_planned_plan_reset(now) == datetime(2026, 10, 8, 3, 30, tzinfo=tz())
    # Werte kommen in den Daten an
    st = m.as_dict()["settings"]
    assert (st["plan_reset_on"], st["plan_reset_day"]) == (False, 3)


async def test_eigene_notiz_rezept_zutaten(hass, setup) -> None:
    """✏️ Eigene Notiz im Rezept: gehört zum Produkt, steht auf der Liste und bei Änderung im Katalog."""
    from custom_components.einkaufsliste.manager import product_key
    m = mgr(hass)
    r = m.add_recipe("Obstsalat", [{"name": "Pfirsich", "own_note": "Dose"}, {"name": "Banane"}])
    assert m.own_notes.get(product_key("Pfirsich", None)) == "Dose"
    assert m.own_notes.get(product_key("Banane", None)) is None
    m.apply_recipe(r["id"])
    onlist = {i["name"]: i for i in m.items if i.get("recipe_id") == r["id"]}
    assert onlist["Pfirsich"].get("own_note") == "Dose"
    assert not onlist["Banane"].get("own_note")
    # Änderung im Katalog/Rezept wirkt auch auf den Rezept-Artikel auf der Liste
    m.update_recipe(r["id"], items=[{"name": "Pfirsich", "own_note": "Glas"}, {"name": "Banane"}])
    assert onlist["Pfirsich"].get("own_note") == "Glas"
    # Beim Bearbeiten des Rezept-Artikels auf der Liste
    m.update_item(onlist["Banane"]["id"], own_note="Reif")
    assert m.own_notes.get(product_key("Banane", None)) == "Reif"
    assert onlist["Banane"].get("own_note") == "Reif"
    assert onlist["Banane"].get("note") is None  # wird NICHT zur Variante
    # Notiz löschen
    m.update_recipe(r["id"], items=[{"name": "Pfirsich", "own_note": ""}, {"name": "Banane"}])
    assert m.own_notes.get(product_key("Pfirsich", None)) is None
    assert not onlist["Pfirsich"].get("own_note")
    # Nochmal aufs Rezept setzen: Zutat bekommt die Notiz des Produkts
    m.update_recipe(r["id"], items=[{"name": "Pfirsich", "own_note": "Dose"}, {"name": "Banane"}])
    m.unapply_recipe(r["id"])
    m.apply_recipe(r["id"])
    assert any(i["name"] == "Pfirsich" and i.get("own_note") == "Dose" for i in m.items)


async def test_kochtimer(hass, setup, freezer) -> None:
    """⏲️ Kochtimer läuft in HA: Ereignis am Ende, bleibt als „fertig“ stehen, ✕ löscht, Sensor, Neustart."""
    from pytest_homeassistant_custom_component.common import async_capture_events
    m = mgr(hass)
    r = m.add_recipe("Lasagne", [{"name": "Mehl"}], steps="Anbraten\nBacken 30 Minuten")
    events = async_capture_events(hass, "einkaufsliste_timer_fertig")
    t = m.start_timer(90, "Backen", r["id"], 2, "Marco", "user123")
    assert t["by_id"] == "user123"  # 🔔 nur dieses Konto soll piepen
    assert t["done"] is False and t["step"] == 2 and t["recipe_id"] == r["id"]
    assert m.as_dict()["timers"][0]["id"] == t["id"] and m.as_dict()["server_now"] > 0
    await hass.async_block_till_done()
    st = hass.states.get("sensor.einkaufsliste_kochtimer")
    assert st is not None and st.attributes["laufend"] == 1 and st.state != "unknown"
    assert st.attributes["naechster"] == "Lasagne – Backen"
    assert st.attributes["timer"][0]["name"] == "Lasagne – Backen" and st.attributes["timer"][0]["rezept"] == "Lasagne"
    assert st.attributes["timer"][0]["id"]  # 🏃 das Laufband braucht die ID zum Wegdrücken
    # 🖼️ Die Markdown-Karte aus der Anleitung muss mit diesen Attributen wirklich funktionieren
    from homeassistant.helpers.template import Template
    card = (
        "{% for x in state_attr('sensor.einkaufsliste_kochtimer','timer') or [] %}"
        "- {{ '⏰ **' ~ x.name ~ '** – fertig!' if x.fertig else '⏲️ **' ~ x.name ~ '** – noch ' ~ (((as_datetime(x.ende) - now()).total_seconds() // 60) | int) ~ ' Min' }}\n"
        "{% else %}Kein Timer läuft 😴{% endfor %}"
    )
    assert Template(card, hass).async_render().strip() == "- ⏲️ **Lasagne – Backen** – noch 1 Min"
    with pytest.raises(ValueError):
        m.start_timer(0)
    with pytest.raises(ValueError):
        m.start_timer(24 * 3600 + 1)
    # Zeit um -> Ereignis, Timer bleibt als „fertig“
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=95))
    await hass.async_block_till_done()
    assert len(events) == 1 and events[0].data["label"] == "Backen" and events[0].data["recipe"] == "Lasagne" and events[0].data["step"] == 2
    assert m.timers[0]["done"] is True
    st = hass.states.get("sensor.einkaufsliste_kochtimer")
    assert st.attributes["fertig"] == 1 and st.attributes["laufend"] == 0
    assert st.state not in ("unknown", "unavailable")  # 🔔 fertig, aber nicht weggedrückt: Anzeige im Dashboard bleibt
    m.cancel_timer(t["id"])
    assert m.timers == []
    await hass.async_block_till_done()
    assert hass.states.get("sensor.einkaufsliste_kochtimer").state == "unknown"  # weggedrückt: leer
    assert Template(card, hass).async_render().strip() == "Kein Timer läuft 😴"
    # Nicht weggedrückt: nach einer Stunde räumt sich der fertige Timer selbst weg, der Sensor wird leer
    m.start_timer(60, "Ei")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=65))
    await hass.async_block_till_done()
    assert [x["done"] for x in m.timers] == [True]
    freezer.tick(timedelta(hours=1, minutes=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert m.timers == [] and hass.states.get("sensor.einkaufsliste_kochtimer").state == "unknown"
    # Neustart: laufender Timer wird neu gestellt, kurz verpasster klingelt sofort, lange verpasster still
    t2 = m.start_timer(600, "Nudeln")
    m._unsub_timers.pop(t2["id"])()
    m.timers.append({**t2, "id": "kurz", "label": "Kurz", "end": (dt_util.utcnow() - timedelta(seconds=30)).isoformat()})
    m.timers.append({**t2, "id": "lang", "label": "Lang", "end": (dt_util.utcnow() - timedelta(minutes=30)).isoformat()})
    events.clear()
    m._restore_timers()
    await hass.async_block_till_done()
    assert t2["id"] in m._unsub_timers
    assert [e.data["label"] for e in events] == ["Kurz"]
    assert {x["id"]: x["done"] for x in m.timers} == {t2["id"]: False, "kurz": True, "lang": True}


async def test_view_prefs_essensplan_pro_benutzer(hass, setup, hass_ws_client) -> None:
    """📅 Essensplan anzeigen: eigene Wahl (an UND aus) wird gespeichert."""
    client = await hass_ws_client(hass)
    for i, val in enumerate((False, True), start=1):
        await client.send_json({"id": i, "type": "einkaufsliste/view/set", "scope": "me", "prefs": {"plan": val}})
        res = await client.receive_json()
        assert res["success"], res
        assert res["result"] == {"plan": val}



async def test_jahresrueckblick_zaehler(hass, setup, hass_ws_client) -> None:
    """🎁 Euer Jahr in Einkäufen: zählt Eintragen und Abhaken, Schalter und Löschen gehen."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    nid = 0

    async def ws(**msg):
        nonlocal nid
        nid += 1
        await client.send_json({"id": nid, **msg})
        res = await client.receive_json()
        assert res["success"], res
        return res["result"]

    milch = await ws(type="einkaufsliste/item/add", name="Milch", store_id=aldi)
    brot = await ws(type="einkaufsliste/item/add", name="Brot", store_id=aldi)
    for item_id, checked in ((milch["id"], True), (milch["id"], False), (milch["id"], True), (brot["id"], True)):
        await ws(type="einkaufsliste/item/toggle", item_id=item_id, checked=checked)
    res = await ws(type="einkaufsliste/year/get")
    assert res["on"] is True
    assert res["added"] >= 2
    assert res["bought"] == 3
    assert res["items"][0] == ["Milch", 2]
    assert sum(res["months"]) == 3
    assert res["best_month"] is not None
    # Ausschalten: es wird nichts mehr gezählt
    await ws(type="einkaufsliste/year/set", on=False)
    kaese = await ws(type="einkaufsliste/item/add", name="Käse")
    await ws(type="einkaufsliste/item/toggle", item_id=kaese["id"], checked=True)
    assert m.year_summary()["bought"] == 3
    # Zähler löschen
    await ws(type="einkaufsliste/year/reset")
    assert m.year_summary()["bought"] == 0


async def test_rezept_quelle_und_karte_am_geschaeft(hass, setup, hass_ws_client) -> None:
    """🔗 Rezept-Quelle (nur http/https) und 💳 Kundenkarte am Geschäft."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/add", "name": "Pfannkuchen", "items": [], "source": "https://example.com/pfannkuchen"})
    rec = (await client.receive_json())["result"]
    assert rec["source"] == "https://example.com/pfannkuchen"
    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/update", "recipe_id": rec["id"], "source": "javascript:alert(1)"})
    assert (await client.receive_json())["result"].get("source") is None
    aldi = m.find_store("Aldi")
    await client.send_json({"id": 3, "type": "einkaufsliste/card/add", "name": "Aldi Card", "code": "12345", "store_id": aldi})
    card = (await client.receive_json())["result"]
    assert card["store_id"] == aldi
    await client.send_json({"id": 4, "type": "einkaufsliste/card/update", "card_id": card["id"], "store_id": ""})
    assert (await client.receive_json())["result"]["store_id"] is None
    await client.send_json({"id": 5, "type": "einkaufsliste/card/update", "card_id": card["id"], "store_id": "gibtsnicht"})
    assert (await client.receive_json())["success"] is False


async def test_geschaeft_egal_wo_abschalten(hass, setup, hass_ws_client) -> None:
    """🤷 Pro Geschäft lassen sich „Egal wo“-Artikel abschalten (Schalter no_any)."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    await client.send_json({"id": 1, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "no_any": True})
    res = await client.receive_json()
    assert res["success"], res
    assert m.store_by_id(aldi).get("no_any") is True
    assert any(s["id"] == aldi and s.get("no_any") for s in m.as_dict()["stores"])
    await client.send_json({"id": 2, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "no_any": False})
    assert (await client.receive_json())["success"]
    assert "no_any" not in m.store_by_id(aldi)


async def test_nicht_bei_pro_artikel(hass, setup, hass_ws_client) -> None:
    """🚫 „Nicht bei …“: ein „Egal wo“-Artikel fehlt nur in den abgehakten Geschäften (Issue #45)."""
    from custom_components.einkaufsliste.guest import visible_items  # noqa: PLC0415

    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi, netto = m.find_store("Aldi"), m.find_store("Netto")
    # Aktion: Geschäftsnamen -> IDs
    res = await hass.services.async_call(
        DOMAIN, "add_item", {"name": "Cola", "not_in": ["Aldi"]}, blocking=True, return_response=True
    )
    cola = m.get_item(res["item"]["id"])
    assert cola["store_id"] is None and cola["not_in"] == [aldi]
    assert not m.shows_in_store(cola, m.store_by_id(aldi))
    assert m.shows_in_store(cola, m.store_by_id(netto))
    milch = m.add_item("Milch")
    assert "not_in" not in milch and m.shows_in_store(milch, m.store_by_id(aldi))
    # 🎫 Gast-Link für Aldi sieht Milch, aber keine Cola
    names = [i["name"] for i in visible_items(m, {"store_id": aldi, "created": ""})]
    assert "Milch" in names and "Cola" not in names
    # ✏️ Bearbeiten per WebSocket: Netto dazu, Unsinn fliegt raus
    await client.send_json({"id": 1, "type": "einkaufsliste/item/update", "item_id": cola["id"], "not_in": [netto, "gibtsnicht", aldi]})
    assert (await client.receive_json())["success"]
    assert cola["not_in"] == [netto, aldi]  # Reihenfolge wie die Geschäfte
    # leer = Feld ganz weg
    await client.send_json({"id": 2, "type": "einkaufsliste/item/update", "item_id": cola["id"], "not_in": []})
    assert (await client.receive_json())["success"]
    assert "not_in" not in cola
    # festes Geschäft: „Nicht bei …“ verschwindet
    m.update_item(cola["id"], not_in=[aldi])
    m.update_item(cola["id"], store_id=netto)
    assert "not_in" not in cola
    # Geschäft gelöscht: wird aus „Nicht bei …“ gestrichen
    m.update_item(cola["id"], store_id=None, not_in=[aldi, netto])
    m.remove_group("stores", aldi)
    assert cola["not_in"] == [netto]
    # Tippfehler im Geschäftsnamen = Fehler
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "add_item", {"name": "Wasser", "not_in": ["Gibtsnicht"]}, blocking=True)


async def test_nicht_bei_beim_anlegen(hass, setup, hass_ws_client) -> None:
    """🚫 „Nicht bei …“ gleich beim Eintragen (WebSocket item/add, Nachfrage in Issue #45)."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi, netto = m.find_store("Aldi"), m.find_store("Netto")
    await client.send_json({"id": 1, "type": "einkaufsliste/item/add", "name": "Cola", "store_id": None, "not_in": [aldi]})
    res = await client.receive_json()
    assert res["success"], res
    cola = m.get_item(res["result"]["id"])
    assert cola["store_id"] is None and cola["not_in"] == [aldi]
    assert not m.shows_in_store(cola, m.store_by_id(aldi)) and m.shows_in_store(cola, m.store_by_id(netto))
    # gelöscht und neu eingetragen ohne Haken-Angabe: gemerkte Haken kommen wieder
    m.remove_item(cola["id"])
    await client.send_json({"id": 2, "type": "einkaufsliste/item/add", "name": "Cola", "store_id": None})
    res = await client.receive_json()
    assert m.get_item(res["result"]["id"])["not_in"] == [aldi]
    # selbst alle Haken weggenommen (leere Liste): dann wirklich überall
    m.remove_item(res["result"]["id"])
    await client.send_json({"id": 3, "type": "einkaufsliste/item/add", "name": "Cola", "store_id": None, "not_in": []})
    res = await client.receive_json()
    assert "not_in" not in m.get_item(res["result"]["id"])


async def test_nicht_bei_bleibt_gemerkt(hass, setup) -> None:
    """🚫 „Nicht bei …“ hängt am Produkt (auch nach Aufräumen/Löschen); im Geschäft abgehakt bleibt er „Egal wo“."""
    m = mgr(hass)
    aldi, netto = m.find_store("Aldi"), m.find_store("Netto")
    cola = m.add_item("Cola", not_in=[aldi])
    # ganz weg und neu eingetragen: Haken kommen aus dem Gedächtnis
    m.remove_item(cola["id"])
    neu = m.add_item("cola")
    assert neu["store_id"] is None and neu["not_in"] == [aldi]
    # Haken raus beim Bearbeiten = auch vergessen
    m.update_item(neu["id"], not_in=[])
    m.remove_item(neu["id"])
    assert "not_in" not in m.add_item("Cola")
    # im Netto-Reiter abgehakt: bleibt „Egal wo, nicht bei Aldi“, Kauf zählt für „Gibt's bei“ (ohne Vorschlag)
    saft = m.add_item("Saft", not_in=[aldi])
    m.set_checked(saft["id"], True, at_store=netto)
    assert saft["store_id"] is None and saft["not_in"] == [aldi]
    hist = m.history_for("Saft")
    assert netto in hist.get("stores", []) and "usual" not in hist
    # ohne Haken zieht ein „Egal wo“-Artikel wie gewohnt ins Geschäft um
    wasser = m.add_item("Wasser")
    m.set_checked(wasser["id"], True, at_store=netto)
    assert wasser["store_id"] == netto
    # Geschäft gelöscht: auch aus dem Gedächtnis gestrichen
    tee = m.add_item("Tee", not_in=[aldi, netto])
    m.remove_group("stores", aldi)
    assert m.history_for("Tee")["not_in"] == [netto]
    m.remove_item(tee["id"])
    assert m.add_item("Tee")["not_in"] == [netto]


async def test_remove_item_alle_treffer(hass, setup) -> None:
    """🧹 remove_item mit all: true löscht jeden Artikel mit dem Namen, ohne all nur den ersten."""
    m = mgr(hass)
    m.add_item("Cola", store_id=m.find_store("Aldi"))
    m.add_item("Cola")
    m.add_item("Cola", store_id=m.find_store("Netto"))
    await hass.services.async_call(DOMAIN, "remove_item", {"name": "Cola"}, blocking=True)
    assert sum(i["name"] == "Cola" for i in m.items) == 2
    await hass.services.async_call(DOMAIN, "remove_item", {"name": "cola", "all": True}, blocking=True)
    assert not any(i["name"] == "Cola" for i in m.items)


async def test_geschaeft_nicht_unter_alle(hass, setup, hass_ws_client) -> None:
    """🔨 Pro Geschäft: nicht unter „Alle“ zeigen (z. B. Baumarkt, Issue #23)."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    await client.send_json({"id": 1, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "not_in_all": True})
    assert (await client.receive_json())["success"]
    assert any(s["id"] == aldi and s.get("not_in_all") is True for s in m.as_dict()["stores"])
    await client.send_json({"id": 2, "type": "einkaufsliste/group/update", "kind": "stores", "group_id": aldi, "not_in_all": False})
    assert (await client.receive_json())["success"]
    assert "not_in_all" not in m.store_by_id(aldi)


async def test_recipe_cook_note_over_websocket(hass, setup, hass_ws_client):
    """📝 Notiz nach dem Kochen: wird gespeichert, gekürzt, und leer löscht sie wieder."""
    m = mgr(hass)
    r = m.add_recipe("Gulasch", [{"name": "Rindfleisch"}], steps="Anbraten\nSchmoren")
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/recipe/update", "recipe_id": r["id"],
                            "cook_note": "  weniger   Salz,\n mehr Paprika  "})
    assert (await client.receive_json())["success"]
    assert m.recipe_by_id(r["id"])["cook_note"] == "weniger Salz, mehr Paprika"
    m.update_recipe(r["id"], cook_note="x" * 500)
    assert len(m.recipe_by_id(r["id"])["cook_note"]) == 300
    await client.send_json({"id": 2, "type": "einkaufsliste/recipe/update", "recipe_id": r["id"], "cook_note": ""})
    assert (await client.receive_json())["success"]
    assert "cook_note" not in m.recipe_by_id(r["id"])
    assert m.recipe_by_id(r["id"])["steps"] == "Anbraten\nSchmoren"


async def test_rename_everywhere(hass: HomeAssistant, setup, hass_ws_client) -> None:
    """🔁 Idee 810: beim Umbenennen „Überall“ – Katalog, Rezepte, Favoriten ziehen mit; „Nur hier“ lässt sie stehen."""
    m = mgr(hass)
    aldi = m.find_store("aldi")
    it = m.add_item("Joghurt", store_id=aldi)
    m.add_recipe("Müsli", [{"name": "Joghurt"}])
    m.set_favorite("Joghurt", None, True)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/item/update", "item_id": it["id"], "name": "Naturjoghurt", "everywhere": True})
    assert (await client.receive_json())["success"]
    assert m.get_item(it["id"])["name"] == "Naturjoghurt"
    assert [ri["name"] for r in m.recipes for ri in r["items"] if r["name"] == "Müsli"] == ["Naturjoghurt"]
    keys = {p["key"] for p in m.products()}
    assert "naturjoghurt" in keys and "joghurt" not in keys
    assert "naturjoghurt" in m.as_dict()["favorites"]
    # „Nur hier“: das Rezept behält den alten Namen
    await client.send_json({"id": 2, "type": "einkaufsliste/item/update", "item_id": it["id"], "name": "Griechischer Joghurt"})
    assert (await client.receive_json())["success"]
    assert [ri["name"] for r in m.recipes for ri in r["items"] if r["name"] == "Müsli"] == ["Naturjoghurt"]


async def test_category_learns_words(hass: HomeAssistant, setup) -> None:
    """🧠 Idee 811: zweimal „…tofu“ nach Kühlregal verschoben -> „Räuchertofu“ landet von allein dort."""
    m = mgr(hass)
    cats = {c["name"]: c["id"] for c in m.categories}
    guessed = {m.guess_category(n) for n in ("Tofu natur", "Tofu Basilikum", "Räuchertofu")}
    target = next(cid for cid in cats.values() if cid not in guessed)
    for name in ("Tofu natur", "Tofu Basilikum"):
        it = m.add_item(name)
        m.update_item(it["id"], category_id=target)
        assert m.get_item(it["id"])["category_id"] == target, (name, m.cat_words)
    assert "tofu" in m.as_dict()["category_learned"], (m.cat_words, target)
    assert m.add_item("Räuchertofu")["category_id"] == target
    # nur einmal verschoben = noch nicht gelernt
    m2 = next(cid for cid in cats.values() if cid != target)
    it = m.add_item("Zauberbohne")
    m.update_item(it["id"], category_id=m2)
    assert "zauberbohne" not in m.as_dict()["category_learned"]


def test_opening_logic() -> None:
    """🕒 Idee 859: offen/zu, Mittagspause, Feiertag, Filialen."""
    from custom_components.einkaufsliste.opening import holiday_name, open_now, store_open, easter
    from datetime import date as _d
    assert easter(2026) == _d(2026, 4, 5)
    hol = {"2026-12-25": "1. Weihnachtstag", "2026-08-01": "Bundesfeier"}  # 🎌 kommt jetzt aus dem HA-Feiertagskalender
    assert holiday_name(_d(2026, 8, 1), hol) == "Bundesfeier" and holiday_name(_d(2026, 8, 2), hol) is None and holiday_name(_d(2026, 8, 1), None) is None
    week = [[["08:00", "12:00"], ["14:00", "20:00"]]] * 6 + [None]
    wed = datetime(2026, 10, 28, 10, 0)  # Mittwoch
    assert open_now(week, wed) == {"open": True, "until": "12:00"}
    assert open_now(week, wed.replace(hour=13)) == {"open": False, "next": "14:00", "today": True}
    sat = datetime(2026, 10, 31, 21, 0)
    assert open_now(week, sat)["next"] == "08:00" and open_now(week, sat)["day"] == 0
    assert open_now(week, datetime(2026, 12, 25, 10, 0), hol)["holiday"] == "1. Weihnachtstag"
    assert open_now(None, datetime(2026, 12, 25, 10, 0), hol) is None  # ohne Zeiten bleibt es unbekannt
    assert store_open({"hours": week}, datetime(2026, 8, 1, 10, 0), hol)["state"] is False
    assert open_now(None, wed) is None
    st = {"branches": [{"name": "A", "hours": [None] * 7}, {"name": "B", "hours": week}]}
    assert store_open(st, wed)["state"] is True
    assert store_open(st, wed.replace(hour=22))["state"] is False
    assert store_open({"branches": [{"name": "A", "hours": None}, {"name": "B", "hours": [None] * 7}]}, wed)["state"] is None


async def test_store_open_sensor(hass: HomeAssistant, setup) -> None:
    """🕒 binary_sensor.einkaufsliste_aldi_offen: unbekannt ohne Zeiten, an/aus mit Zeiten, neue Geschäfte bekommen einen."""
    m = mgr(hass)
    aldi = m.find_store("aldi")
    assert hass.states.get("binary_sensor.einkaufsliste_aldi_offen").state == "unknown"
    m.update_group("stores", aldi, hours=[[["00:00", "23:59"]]] * 7)
    await hass.async_block_till_done()
    st = hass.states.get("binary_sensor.einkaufsliste_aldi_offen")
    assert st.state == "on" and st.attributes["offen_bis"] == "23:59"
    m.update_group("stores", aldi, hours=[None] * 6 + [[["00:00", "00:01"]]])
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.einkaufsliste_aldi_offen").state in ("off", "unknown")
    kl = m.add_group("stores", "Kaufland")
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.einkaufsliste_kaufland_offen") is not None
    m.remove_group("stores", kl["id"])
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.einkaufsliste_kaufland_offen") is None


async def test_view_calm(hass: HomeAssistant, setup) -> None:
    """🧘 Idee 969: „calm“ ist eine erlaubte Ansicht-Einstellung."""
    from custom_components.einkaufsliste.manager import _clean_view
    assert _clean_view({"calm": True, "quatsch": True}) == {"calm": True}


async def test_pdf_share(hass: HomeAssistant, setup, hass_ws_client, hass_client_no_auth) -> None:
    """📄 Karte schickt eine PDF, Home Assistant hält sie per Zufalls-Link 10 Minuten bereit (für die HA-App)."""
    import base64

    from custom_components.einkaufsliste.pdf_share import PDF_KEEP, PDF_TTL, get_pdf, store_pdf

    client = await hass_ws_client(hass)
    pdf = b"%PDF-1.4\n% Test\n%%EOF\n"
    await client.send_json({"id": 1, "type": "einkaufsliste/pdf/store", "data": base64.b64encode(pdf).decode(), "name": "Einkaufsliste-Käse & Co.pdf"})
    res = await client.receive_json()
    assert res["success"], res
    url = res["result"]["url"]
    assert url.startswith("/api/einkaufsliste/pdf/") and "/Einkaufsliste-Kaese-Co.pdf?authSig=" in url
    web = await hass_client_no_auth()
    resp = await web.get(url)
    assert resp.status == 200
    # 🔐 ohne Unterschrift kein Zugriff (auch mit richtigem Zufalls-Teil)
    assert (await web.get(url.split("?")[0])).status == 401
    assert resp.headers["Content-Type"].startswith("application/pdf")
    assert await resp.read() == pdf
    # falscher Schlüssel → nichts
    resp = await web.get("/api/einkaufsliste/pdf/AAAAAAAAAAAAAAAAAAAAAAAAAAAA/x.pdf")
    assert resp.status == 401
    # keine PDF / kaputt → Fehler
    await client.send_json({"id": 2, "type": "einkaufsliste/pdf/store", "data": base64.b64encode(b"<html>").decode()})
    assert not (await client.receive_json())["success"]
    await client.send_json({"id": 3, "type": "einkaufsliste/pdf/store", "data": "%%%kein base64"})
    assert not (await client.receive_json())["success"]
    # abgelaufen und höchstens PDF_KEEP gleichzeitig
    token = url.split("?")[0].split("/")[4]
    assert get_pdf(hass, token) is not None
    import time

    assert get_pdf(hass, token, now=time.time() + PDF_TTL + 1) is None
    for _ in range(PDF_KEEP + 3):
        store_pdf(hass, base64.b64encode(pdf).decode())
    assert len(hass.data[DOMAIN]["pdf_files"]) == PDF_KEEP


async def test_war_nicht_da(hass, setup, hass_ws_client) -> None:
    """❌ „War nicht da“: bleibt 2 Tage stehen, dann ohne Kauf abgehakt (kein Kauf-Ereignis, keine Statistik)."""
    from pytest_homeassistant_custom_component.common import async_capture_events

    m = mgr(hass)
    aldi = m.find_store("Aldi")
    bought = async_capture_events(hass, "einkaufsliste_item_bought")
    it = m.add_item("Kokosmilch", store_id=aldi)
    m.mark_out(it["id"])
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/item/gone", "item_id": it["id"]})
    assert (await client.receive_json())["success"]
    assert it["gone_at"] and it["out_at"] is None and not it["checked"]  # „war aus“ wird ersetzt
    stats_before = m.year_stats.get(str(dt_util.now().year), {}).get("bought", 0)
    assert m.expire_gone() == []  # noch keine 2 Tage
    done = m.expire_gone(dt_util.utcnow() + timedelta(days=2, minutes=1))
    assert done == [it] and it["checked"] and it["checked_by"] is None and it["gone_at"]
    await hass.async_block_till_done()
    assert bought == []
    assert m.year_stats.get(str(dt_util.now().year), {}).get("bought", 0) == stats_before
    assert m.log[-1]["a"] == "gone_done"
    # wieder drauf = ganz normal offen, ❌ weg
    m.set_checked(it["id"], False)
    assert "gone_at" not in it
    # doch gekauft = ganz normal abgehakt
    m.mark_gone(it["id"])
    m.set_checked(it["id"], True, by="Marco")
    assert "gone_at" not in it
    await hass.async_block_till_done()
    assert len(bought) == 1
    with pytest.raises(ValueError):
        m.mark_gone(it["id"])  # schon abgehakt
    # zählt bei „oft nicht bekommen“ mit
    it2 = m.add_item("Kokosmilch", store_id=aldi)
    m.mark_gone(it2["id"])
    assert m.as_dict()["missed"].get(f"kokosmilch|{aldi}", 0) >= 2


async def test_angebote_melden(hass, setup) -> None:
    """📬 Dienst „angebote_melden“: eigene Automation meldet Angebote (z. B. Denner, CHF) – die Karte zeigt sie am Artikel."""
    m = mgr(hass)
    apfel = m.add_item("Äpfel")
    m.add_item("Milch")
    future = (dt_util.now() + timedelta(days=3)).date().isoformat()
    past = (dt_util.now() - timedelta(days=2)).date().isoformat()
    res = await hass.services.async_call(
        DOMAIN, "angebote_melden",
        {"source": "denner", "offers": [
            {"name": "1 Sack Äpfel · Aber nur Pink Lady", "store": "Denner", "title": "Pink Lady 1 kg",
             "price": "2,95", "regular_price": "3.95", "valid_until": future, "currency": "CHF"},
            {"name": "Milchschokolade", "store": "Denner", "price": 1.5, "valid_until": future},  # passt nicht zu „Milch“
            {"name": "Butter", "store": "Denner", "price": 2, "valid_until": past},  # schon vorbei
            {"name": "None", "price": "None"},  # leere Vorlage
        ]},
        blocking=True, return_response=True,
    )
    assert res["count"] == 2 and res["skipped"] == 2 and res["matched"] == ["äpfel"]
    offers = m.as_dict()["offers"]  # Marktguru ist aus – gemeldete Angebote kommen trotzdem
    assert list(offers) == ["äpfel"]
    o = offers["äpfel"][0]
    assert o["r"] == "Denner" and o["p"] == 2.95 and o["op"] == 3.95 and o["cur"] == "CHF" and o["src"] == "denner"
    assert o["d"] == "Pink Lady 1 kg" and o["id"].startswith("ext-") and "n" not in o
    # 🛒 übernehmen: Währung bleibt dran
    item = m.take_offer(o, apfel["id"], store_id=m.find_store("Aldi"))
    assert item["offer"]["cur"] == "CHF" and "CHF" in m.offer_note(item["offer"])
    # Ersetzen: neue Meldung ersetzt die alte dieser Quelle, andere Quellen bleiben
    m.add_item("Birnen")
    await hass.services.async_call(DOMAIN, "angebote_melden",
                                   {"source": "coop", "offers": [{"name": "Birnen", "price": 3}]}, blocking=True)
    await hass.services.async_call(DOMAIN, "angebote_melden",
                                   {"source": "denner", "offers": []}, blocking=True)
    assert set(m.offers_ext) == {"coop"} and list(m.as_dict()["offers"]) == ["birnen"]
    # Dazulegen statt ersetzen
    await hass.services.async_call(DOMAIN, "angebote_melden",
                                   {"source": "coop", "replace": False,
                                    "offers": [{"name": "Birnen", "store": "Coop City", "price": 2.5}]}, blocking=True)
    assert len(m.offers_ext["coop"]) == 2
    # ⌛ abgelaufen fällt weg
    m.offers_ext["coop"][0]["to"] = past
    assert m.prune_offers_ext() == 1 and len(m.offers_ext["coop"]) == 1
    # Datenschutz an: gemeldete Angebote bleiben sichtbar (kommen aus dem eigenen Haus)
    m.set_privacy(True)
    assert "birnen" in m.as_dict()["offers"]
    # Werte überleben einen Neustart (gespeichert)
    assert m._to_storage()["offers_ext"]["coop"]


async def test_angebote_melden_link(hass, setup) -> None:
    """🔗 Gemeldete Angebote dürfen einen https-Link zur Produktseite mitbringen – andere Links fallen weg."""
    m = mgr(hass)
    wein = m.add_item("Wein")
    m.add_item("Bananen")
    m.add_item("Kiwi")
    await hass.services.async_call(DOMAIN, "angebote_melden", {"source": "coop", "offers": [
        {"name": "Wein", "store": "Coop", "price": 31.5, "regular_price": 53.7, "currency": "CHF",
         "valid_until": "2099-11-01T22:00:00.000Z", "url": "https://www.coop.ch/de/weine/p/4922122"},
        {"name": "Bananen", "price": 2.2, "url": "javascript:alert(1)"},
        {"name": "Kiwi", "price": 1, "url": "None"},
    ]}, blocking=True)
    offers = m.as_dict()["offers"]
    assert offers["wein"][0]["url"] == "https://www.coop.ch/de/weine/p/4922122"
    assert offers["wein"][0]["to"] == "2099-11-01T22:00:00.000Z"
    assert "url" not in offers["bananen"][0] and "url" not in offers["kiwi"][0]
    item = m.take_offer(offers["wein"][0], wein["id"], store_id=m.find_store("Aldi"))
    assert item["offer"]["url"] == "https://www.coop.ch/de/weine/p/4922122"
    bad = m.take_offer({"p": 1, "r": "X", "url": "http://unsicher.example"}, name="Kiwi")
    assert "url" not in bad["offer"]


def test_view_prefs_erledigt() -> None:
    """✔️ „Erledigt“ ausblenden / eingeklappt starten wird gespeichert (für alle und pro Benutzer)."""
    from custom_components.einkaufsliste.manager import _clean_view

    assert _clean_view({"done": False, "done_open": 0, "quatsch": True}) == {"done": False, "done_open": False}


async def test_international_currency_location_details(hass: HomeAssistant, setup) -> None:
    """🌍 Beträge in jeder Schreibweise, 📍 Standort + Land am Sensor, 🤖 details je Artikel, 🏷️ CH-Eigenmarken."""
    from custom_components.einkaufsliste.manager import _money_value, split_address
    from custom_components.einkaufsliste import barcode
    assert [_money_value(x) for x in ("23,40", "23.40", "1.234,50", "1'234.50", "CHF 12.50", "£12.50", "12,5 €")] == [23.4, 23.4, 1234.5, 1234.5, 12.5, 12.5, 12.5]
    assert split_address("Bahnhofstr. 1, 8001 Zürich") == ("8001", "Zürich")
    assert split_address("Musterweg 2") == (None, None)
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    m.update_group("stores", aldi, address="Hauptstraße 5, 48565 Steinfurt", country="it")
    assert m.store_by_id(aldi)["country"] == "IT"
    with pytest.raises(ValueError):
        m.update_group("stores", aldi, country="Italien")
    m.update_group("stores", aldi, country="")
    assert m.store_by_id(aldi)["country"] is None
    m.update_group("stores", aldi, branches=[{"name": "Lugano", "address": "Via Roma 3, 6900 Lugano", "country": "CH", "hours": None}])
    cat = m.categories[0]
    m.add_item("Äpfel", store_id=aldi, quantity="1 Sack", note="Pink Lady", category_id=cat["id"])
    await hass.async_block_till_done()
    st = next(s for s in hass.states.async_all("sensor") if s.attributes.get("geschaeft") == m.store_by_id(aldi)["name"] and "details" in s.attributes)
    det = st.attributes["details"]
    assert det[0]["name"] == "Äpfel" and det[0]["menge"] == "1 Sack" and det[0]["notiz"] == "Pink Lady" and det[0]["kategorie_id"] == cat["id"] and det[0]["kategorie"] == cat["name"]
    assert st.attributes["plz"] == "48565" and st.attributes["ort"] == "Steinfurt" and st.attributes["land"] == hass.config.country
    assert st.attributes["filialen"][0] == {"name": "Lugano", "adresse": "Via Roma 3, 6900 Lugano", "plz": "6900", "ort": "Lugano", "land": "CH"}
    # 🏷️ erst eigenes Land, dann alle anderen
    lists = barcode.private_label_lists("CH")
    assert "m-budget" in lists[0]["migros"] and any("milsani" in c.get("aldi", ()) for c in lists[1:])
    assert barcode.private_label_lists("DE")[0] is barcode.PRIVATE_LABELS_BY_COUNTRY["DE"]


async def test_holidays_from_ha_calendar(hass: HomeAssistant, setup) -> None:
    """🎌 Feiertage kommen aus allen Kalendern der HA-Integration „Feiertage“ (hier nachgebaut)."""
    from homeassistant.helpers import entity_registry as er
    from homeassistant.core import SupportsResponse
    m = mgr(hass)
    await m.async_refresh_holidays()
    assert m.holidays == {} and m.holiday_cals == []
    er.async_get(hass).async_get_or_create("calendar", "holiday", "ch_ti", suggested_object_id="schweiz_tessin")
    day = dt_util.now().date().isoformat()
    # ⏳ Kalender da, aber noch nicht geladen (kurz nach dem Start): kein Fehler, später nochmal
    errs = len(m.errors)
    await m.async_refresh_holidays()
    assert m.holidays == {} and len(m.errors) == errs
    assert m._holiday_tries == 1
    hass.states.async_set("calendar.schweiz_tessin", "off")

    async def get_events(call):
        return {"calendar.schweiz_tessin": {"events": [{"start": day, "end": day, "summary": "Bundesfeier"}]}}
    hass.services.async_register("calendar", "get_events", get_events, supports_response=SupportsResponse.ONLY)
    await m.async_refresh_holidays()
    assert m.holiday_cals == ["calendar.schweiz_tessin"] and m.holidays == {day: "Bundesfeier"}
    assert m.as_dict()["holidays"] == {day: "Bundesfeier"}
    # 🎌 pro Geschäft: Automatisch / bestimmter Kalender / Keine
    st = {"holiday_cal": None}
    assert m.holidays_for(st) == {day: "Bundesfeier"}
    assert m.holidays_for({"holiday_cal": "none"}) == {}
    assert m.holidays_for({"holiday_cal": "calendar.schweiz_tessin"}) == {day: "Bundesfeier"}
    assert m.holidays_for({"holiday_cal": "calendar.weg"}) == {day: "Bundesfeier"}  # Kalender weg = automatisch
    assert m.as_dict()["holidays_by_cal"] == {"calendar.schweiz_tessin": {day: "Bundesfeier"}}


async def test_geo_stores_without_zone(hass: HomeAssistant, setup, monkeypatch) -> None:
    """📍 Adresse -> Punkt (einmal nachschlagen, merken), Filialen einzeln, Datenschutz = nichts fragen."""
    from custom_components.einkaufsliste import manager as manager_mod
    m = mgr(hass)
    asked: list[tuple[str, str | None]] = []

    async def fake_geocode(_hass, address, country):
        asked.append((address, country))
        return None if "Nirgendwo" in address else [52.1, 7.3]
    monkeypatch.setattr(manager_mod, "async_geocode", fake_geocode)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(manager_mod.asyncio, "sleep", lambda *_: real_sleep(0))
    sid = m.stores[0]["id"]
    m.update_group("stores", sid, address="Hauptstr. 1, 48565 Steinfurt")
    await m._geo_task
    info = m.as_dict()["geo"][sid]
    assert info["points"] == [{"b": None, "lat": 52.1, "lon": 7.3}] and not info["missing"] and not info["waiting"]
    # gleiche Adresse nochmal speichern = nicht nochmal fragen
    m.update_group("stores", sid, address="Hauptstr. 1, 48565 Steinfurt")
    await m._geo_task
    assert len(asked) == 1
    # Filialen: jede für sich, die Adresse des Geschäfts zählt dann nicht mehr
    m.update_group("stores", sid, branches=[{"name": "Lugano", "address": "Via Roma 3, 6900 Lugano", "country": "CH", "hours": None},
                                            {"name": "Weg", "address": "Nirgendwo 99", "hours": None}])
    await m._geo_task
    info = m.geo_info()[sid]
    assert len(info["points"]) == 1 and len(info["missing"]) == 1
    assert ("Via Roma 3, 6900 Lugano", "CH") in asked
    assert not any(k.endswith("hauptstr. 1, 48565 steinfurt") for k in m.geo)  # 🧹 alte Adresse aufgeräumt
    # 🔒 Datenschutz an: nichts nachschlagen
    m.privacy = True
    m.update_group("stores", m.stores[1]["id"], address="Markt 2, 48565 Steinfurt")
    await m._geo_task
    assert not any(a == "Markt 2, 48565 Steinfurt" for a, _ in asked) and m.geo_info()[m.stores[1]["id"]]["waiting"] == [None]
    # 📏 Umkreis 20–500, sonst 50
    m.set_geo_radius(10)
    assert m.geo_radius == 20 and m.as_dict()["settings"]["geo_radius"] == 20
    m.set_geo_radius("quatsch")
    assert m.geo_radius == 50
    # OpenStreetMap-Treffer werden gleich gemerkt
    m.geo_remember("Bahnhofstr. 9, 48565 Steinfurt", "52.2", "7.4")
    assert m.geo[manager_mod.geo_key("Bahnhofstr. 9, 48565 Steinfurt", hass.config.country)] == [52.2, 7.4]


async def test_offer_currency_is_cleaned(hass: HomeAssistant, setup) -> None:
    """💱 Währung: nur kurze, harmlose Zeichen kommen an (kein HTML in der Karte)."""
    m = mgr(hass)
    it = m.add_item("Milch", store_id=None)
    got = m.take_offer({"p": 1.0, "r": "Lidl", "d": "Milch", "cur": '<img src=x onerror="alert(1)">'}, item_id=it["id"], store_id=None)
    cur = got["offer"].get("cur") or ""
    assert len(cur) <= 5 and not any(c in cur for c in "<>\"'&")
    ok = m.take_offer({"p": 1.0, "r": "Lidl", "d": "Käse", "cur": "chf"}, name="Käse")
    assert ok["offer"]["cur"] == "CHF"


async def test_geo_point_for_store(hass: HomeAssistant, setup) -> None:
    """📍 Die OSM-Suche nimmt den Punkt aus der eingetragenen Adresse des Geschäfts."""
    m = mgr(hass)
    aldi = m.find_store("Aldi")
    assert m.geo_point(aldi) is None
    st = next(s for s in m.stores if s["id"] == aldi)
    st["address"] = "Via Nassa 22, 6900 Lugano"
    from custom_components.einkaufsliste.geocode import geo_key
    m.geo[geo_key(st["address"], m._geo_country(st, None))] = [46.0051, 8.9511]
    assert m.geo_point(aldi) == [46.0051, 8.9511]


async def test_kochmodus_anzeige(hass, setup, hass_ws_client, freezer) -> None:
    """📺 Kochmodus meldet Rezept + Schritt: sensor.einkaufsliste_kochmodus für die Anzeige-Karte (Fire TV), ohne Paket an die Karten."""
    client = await hass_ws_client(hass)
    m = mgr(hass)
    nid = 0

    async def ws(ok=True, **msg):
        nonlocal nid
        nid += 1
        await client.send_json({"id": nid, **msg})
        res = await client.receive_json()
        assert res["success"] is ok, res
        return res.get("result")

    await hass.async_block_till_done()
    st = hass.states.get("sensor.einkaufsliste_kochmodus")
    assert st is not None and st.state == "aus" and st.attributes["aktiv"] is False
    pushes = m.stat_changes
    await ws(type="einkaufsliste/cook/set", sid="a1", recipe_id="r1", name="Lasagne", step=2, total=5,
             text="Hackfleisch anbraten", next="Soße kochen", persons=4, unit="Personen",
             items=["500 g Hack", "1 Zwiebel"], done=[1], heat=["🔥 Backofen 180 °C Umluft, 30 Min"], note="weniger Salz")
    await hass.async_block_till_done()
    st = hass.states.get("sensor.einkaufsliste_kochmodus")
    assert st.state == "Lasagne"
    a = st.attributes
    assert a["aktiv"] is True and a["schritt"] == 2 and a["schritte"] == 5 and a["personen"] == 4
    assert a["text"] == "Hackfleisch anbraten" and a["naechster"] == "Soße kochen"
    assert a["zutaten"] == ["500 g Hack", "1 Zwiebel"] and a["geraete"][0].startswith("🔥") and a["notiz"] == "weniger Salz"
    assert a["erledigt"] == [1] and a["rezept_id"] == "r1"  # ✔️ durchgestrichen + 🟢 welches Rezept
    assert a["foto_schluessel"] is None
    assert m.stat_changes == pushes  # ⚡ kein Speichern, kein Paket an alle Karten
    seit = a["seit"]
    await ws(type="einkaufsliste/cook/set", sid="a1", recipe_id="r1", name="Lasagne", step=3, total=5, text="Soße kochen", photo_key="Rezept#r1#S2")
    await hass.async_block_till_done()
    a = hass.states.get("sensor.einkaufsliste_kochmodus").attributes
    assert a["schritt"] == 3 and a["seit"] == seit and a["zutaten"] == []
    assert a["foto_schluessel"] == "rezept#r1#s2"  # 📷 klein geschrieben wie bei den Fotos
    # Ein anderes Koch-Fenster schließt: Anzeige bleibt (gemeldet ist ja „a1“)
    await ws(type="einkaufsliste/cook/clear", sid="zz")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.einkaufsliste_kochmodus").state == "Lasagne"
    await ws(type="einkaufsliste/cook/clear", sid="a1")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.einkaufsliste_kochmodus").state == "aus"
    # Ohne Namen geht es nicht, zu große Schritte werden gekappt
    await ws(ok=False, type="einkaufsliste/cook/set", name="")
    await ws(type="einkaufsliste/cook/set", sid="b", name="Ei", step=9, total=3)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.einkaufsliste_kochmodus").attributes["schritt"] == 3
    # Tab einfach zu, ohne Schließen: nach 6 Stunden geht die Anzeige von selbst aus
    freezer.tick(timedelta(hours=6, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.einkaufsliste_kochmodus").state == "aus" and m.cooking is None


# ---------------------------------------------------------------- 🆕 Beta 2.76.28
async def test_offers_get_country(hass, setup):
    """🌍 Angebote merken sich ihr Land: am Angebot, am Aufruf oder aus der Währung (CHF = Schweiz)."""
    m = mgr(hass)
    m.report_offers([
        {"name": "Milch", "price": 1.2, "store": "Aldi", "country": "ch"},
        {"name": "Käse", "price": 3.5, "store": "Aldi", "currency": "CHF"},
        {"name": "Brot", "price": 2.0, "store": "Aldi"},
    ], source="test")
    by = {o["n"]: o for o in m.offers_ext["test"]}
    assert by["Milch"]["ctry"] == "CH"
    assert by["Käse"]["ctry"] == "CH"
    assert "ctry" not in by["Brot"]  # ohne Land gilt es überall
    m.report_offers([{"name": "Brot", "price": 2.0, "store": "Aldi"}], source="de", country="DE")
    assert m.offers_ext["de"][0]["ctry"] == "DE"


async def test_basics_list(hass, setup):
    """🧂 Grundvorrat-Liste wird gespeichert und als Einstellung geliefert."""
    m = mgr(hass)
    m.set_basics(True, ["Salz", "Pfeffer", "Salz", ""])
    assert m.basics_on is True
    assert m.basics == ["Salz", "Pfeffer"]
    m.set_basics(False)
    assert m.basics_on is False and m.basics == ["Salz", "Pfeffer"]


def test_mealie_zip_and_schema_json():
    """🍲 Mealie-Export (.zip mit Bild) und schema.org-JSON werden gelesen."""
    import io, json, zipfile
    from custom_components.einkaufsliste.recipe_import import OwnFormat, parse_recipe_file

    mealie = {
        "name": "Ofenkartoffeln", "recipeServings": 4, "totalTime": "PT45M",
        "recipeIngredient": [
            {"title": "Für die Kartoffeln"},
            {"quantity": 1, "unit": {"name": "kg"}, "food": {"name": "Kartoffeln"}, "note": ""},
            {"note": "Salz"},
        ],
        "recipeInstructions": [
            {"text": "Backofen auf 200 °C Umluft vorheizen."},
            {"text": "Kartoffeln 35 Minuten backen."},
        ],
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ofenkartoffeln/ofenkartoffeln.json", json.dumps(mealie))
        zf.writestr("ofenkartoffeln/images/original.webp", b"RIFF0000WEBP")
    recs = parse_recipe_file(buf.getvalue(), "mealie.zip")
    assert len(recs) == 1
    r = recs[0]
    assert r["name"] == "Ofenkartoffeln" and r["minutes"] == 45 and r["servings"] == 4
    names = [i["name"] for i in r["items"]]
    assert "Kartoffeln" in names and "Salz" in names and len(names) == 2
    assert len(r["steps"].split("\n")) == 2
    assert r["image"].startswith("data:image/webp;base64,")

    schema = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebPage"},
        {"@type": "Recipe", "name": "Pfannkuchen", "recipeIngredient": ["200 g Mehl", "2 Eier"],
         "recipeInstructions": [{"@type": "HowToStep", "text": "Alles verrühren."}]},
    ]}
    recs = parse_recipe_file(json.dumps(schema).encode(), "rezept.json")
    assert recs[0]["name"] == "Pfannkuchen" and len(recs[0]["items"]) == 2

    with pytest.raises(OwnFormat):
        parse_recipe_file(json.dumps({"einkaufsliste_rezepte": 1, "recipes": []}).encode(), "x.json")
    with pytest.raises(ValueError):
        parse_recipe_file(b"", "x.json")


def test_heat_from_steps():
    """🔥 Backofen & Airfryer aus den Schritten herauslesen."""
    from custom_components.einkaufsliste.recipe_heat import guess_heat

    rows = guess_heat([
        "Backofen auf 180 °C Umluft vorheizen.",
        "Teig schichten.",
        "30-35 Minuten backen.",
        "Pommes in der Heißluftfritteuse bei 200 Grad 15 Min garen.",
        "Fritteuse sauber machen.",
    ])
    assert len(rows) == 2
    oven, fryer = rows
    assert oven["device"] == "Backofen" and oven["mode"] == "Umluft" and oven["temp"] == 180
    assert oven["preheat"] is True and oven["minutes"] == 30 and oven["minutes_to"] == 35
    assert oven["steps"] == [1, 3]
    assert fryer["device"] == "Heißluftfritteuse" and fryer["temp"] == 200 and fryer["minutes"] == 15
    assert fryer["steps"] == [4]
    assert guess_heat("") == []


async def test_basics_one_list_moves_old_marks(hass, hass_storage):
    """🧂 Nur noch EIN Grundvorrat: alte 🧂-Haken in Rezepten wandern einmal auf die zentrale Liste, „abgewählt“ fällt weg."""
    await hass.config.async_set_time_zone(TZ)
    rec = {"id": "r1", "name": "Suppe", "items": [{"name": "Pfeffer", "no_basic": True}, {"name": "Lauch", "basic": True}], "steps": None}
    hass_storage["einkaufsliste.data"] = {
        "version": 1, "key": "einkaufsliste.data",
        "data": {"stores": [], "categories": [], "history": {}, "items": [], "recipes": [rec],
                 "last_cleanup": dt_util.utcnow().isoformat(), "basics": ["Salz"], "basics_on": False},
    }
    assert await async_setup_component(hass, "http", {})
    hass.config.components.update({"frontend", "lovelace"})
    entry = MockConfigEntry(domain=DOMAIN, options={"cleanup_weekday": 6, "cleanup_time": "03:00:00", "min_age_days": 7})
    entry.add_to_hass(hass)
    with patch("custom_components.einkaufsliste.frontend.add_extra_js_url"):
        assert await hass.config_entries.async_setup(entry.entry_id)
    m = mgr(hass)
    items = {i["name"]: i for i in m.recipes[0]["items"]}
    assert "no_basic" not in items["Pfeffer"] and items["Lauch"]["basic"] is False
    assert m.basics == ["Salz", "Lauch"] and m.basics_on is True and m.basics_one is True


async def test_recipe_basic_mark_goes_to_central_list(hass, setup):
    """🧂 Zutat im Rezept als Grundvorrat markiert = steht auf der zentralen Liste (gilt in allen Rezepten)."""
    m = mgr(hass)
    m.set_basics(False, [])
    m.add_recipe("Nudeln", [{"name": "Nudeln"}, {"name": "Olivenöl", "basic": True}])
    assert m.basics == ["Olivenöl"] and m.basics_on is True
    assert all(i["basic"] is False for i in m.recipes[-1]["items"])


def test_mealie_export_with_underscores():
    """🍲 Echter Mealie-Export (Felder mit Unterstrich, z. B. „recipe_ingredient“) – Rudis Lasagne aus Issue #24."""
    import json
    from custom_components.einkaufsliste.recipe_import import parse_recipe_file

    unit = lambda name, abbr="": {"name": name, "abbreviation": abbr}  # noqa: E731
    ing = lambda q, u, food, note="": {"quantity": q, "unit": u, "food": {"name": food}, "note": note, "display": "", "title": None, "original_text": None}  # noqa: E731
    mealie = {
        "name": "Lasagne Bolognese", "recipe_servings": 4.0, "recipe_yield_quantity": 0.0, "recipe_yield": "",
        "total_time": None, "total_time_seconds": 7200, "prep_time_seconds": 3600, "perform_time_seconds": 3600,
        "org_url": "https://www.chefkoch.de/rezepte/1112181217260303/Lasagne-Bolognese.html",
        "recipe_ingredient": [
            ing(8.0, unit("Stück"), "Lasagne-Platte", "(vorgegarte)"),
            ing(600.0, unit("Gramm", "g"), "gemischtes Hackfleisch"),
            ing(2.0, unit("Esslöffel", "EL"), "Butter"),
            ing(500.0, unit("Milliliter", "ml"), "Milch"),
        ],
        "recipe_instructions": [{"title": "Zubereitung", "text": "Gemüse würfeln und anbraten."},
                                {"title": "", "text": "Im vorgeheizten Backofen bei 180 °C Ober-/Unterhitze ca. 20 Minuten überbacken."}],
        "nutrition": {"calories": "898", "carbohydrate_content": "46.7", "fat_content": "55.2", "protein_content": "44.8",
                      "fiber_content": None, "sodium_content": None, "sugar_content": None},
    }
    r = parse_recipe_file(json.dumps(mealie).encode(), "lasagne-bolognese.json")[0]
    assert [i["name"] for i in r["items"]] == ["Lasagne-Platte", "Gemischtes Hackfleisch", "Butter", "Milch"]  # 🔀 Reihenfolge bleibt
    assert len(r["steps"].split("\n")) == 2
    assert r["servings"] == 4 and r["minutes"] == 120
    assert r["source"].startswith("https://www.chefkoch.de/")
    assert r["nutrition"] == {"kcal": 898, "protein": 44.8, "fat": 55.2, "carbs": 46.7}


def test_link_import_servings_and_nutrition():
    """🍽️ Chefkoch & Co.: Portionen und 🧮 Nährwerte aus dem schema.org-Rezept der Seite."""
    from custom_components.einkaufsliste.recipe_import import parse_html

    page = """<script type="application/ld+json">{"@type":"Recipe","name":"Lasagne Bolognese","recipeYield":"4 Portionen",
      "recipeIngredient":["8 Lasagneplatte(n)","600 g Hackfleisch, gemischtes","2 EL Butter"],
      "nutrition":{"@type":"NutritionInformation","calories":"898 kcal","proteinContent":"44,8g","fatContent":"55,2g",
                   "carbohydrateContent":"46,7g","sodiumContent":"400 mg"}}</script>"""
    info = parse_html(page)
    assert info["servings"] == 4
    assert [i["name"] for i in info["items"]][0].startswith("Lasagneplatte")  # 🔀 nicht ABC
    assert info["nutrition"] == {"kcal": 898, "protein": 44.8, "fat": 55.2, "carbs": 46.7, "salt": 1.0}


def test_clean_nutrition():
    """🧮 Nährwerte: nur bekannte Felder, Zahlen im sinnvollen Bereich, kJ werden zu kcal."""
    from custom_components.einkaufsliste.nutrition import clean_nutrition, nutrition_from_schema

    assert clean_nutrition({"kcal": "898,4", "fat": 55.25, "foo": 3, "protein": -1, "salt": "abc"}) == {"kcal": 898, "fat": 55.2}
    assert clean_nutrition({}) is None and clean_nutrition("x") is None
    assert nutrition_from_schema({"calories": "3757 kJ"}) == {"kcal": 898}


async def test_recipe_nutrition_saved(hass: HomeAssistant, setup) -> None:
    """🧮 Nährwerte am Rezept speichern, ändern und wieder leeren."""
    m = mgr(hass)
    r = m.add_recipe("Lasagne", [{"name": "Nudeln"}], nutrition={"kcal": 898, "protein": "44.8", "bla": 1})
    assert r["nutrition"] == {"kcal": 898, "protein": 44.8}
    m.update_recipe(r["id"], nutrition={"fat": 55.2})
    assert m.recipe_by_id(r["id"])["nutrition"] == {"fat": 55.2}
    m.update_recipe(r["id"], nutrition=None)
    assert "nutrition" not in m.recipe_by_id(r["id"])


async def test_ai_nutrition(hass, setup, hass_ws_client):
    """🤖🧮 Rezept-Editor: Nährwerte von der KI schätzen – Antwort aufgeräumt, aus/Datenschutz/Müll verständlich."""
    from homeassistant.core import SupportsResponse
    m = mgr(hass)
    client = await hass_ws_client(hass)
    seen = {}
    reply = {"text": '```json\n{"kcal": 412.6, "protein": "18,4", "fat": 15, "carbs": 52.25, "sugar": 0, "salt": 1.234, "quatsch": 9}\n```'}

    async def process(call):
        seen.update(call.data)
        return {"response": {"response_type": "action_done", "speech": {"plain": {"speech": reply["text"]}}}}

    hass.services.async_register("conversation", "process", process, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("conversation.test_ki", "unknown")
    msg = {"type": "einkaufsliste/ai/nutrition", "items": ["250 g Mehl", "3 Eier", "500 ml Milch"], "servings": 4}
    await client.send_json({"id": 1, **msg})
    assert "aus" in (await client.receive_json())["error"]["message"]
    await client.send_json({"id": 2, "type": "einkaufsliste/ai/agent", "entity_id": "conversation.test_ki"})
    assert (await client.receive_json())["success"]
    await client.send_json({"id": 3, **msg})
    res = await client.receive_json()
    assert res["success"], res
    assert res["result"]["nutrition"] == {"kcal": 413, "protein": 18.4, "fat": 15.0, "carbs": 52.2, "salt": 1.23}
    assert "250 g Mehl" in seen["text"] and "4 Portionen" in seen["text"]
    await client.send_json({"id": 4, **msg, "items": []})
    assert "Zutaten" in (await client.receive_json())["error"]["message"]
    reply["text"] = "Keine Ahnung"
    await client.send_json({"id": 5, **msg})
    assert "lesbaren" in (await client.receive_json())["error"]["message"]
    m.set_privacy(True)
    seen.clear()
    await client.send_json({"id": 6, **msg})
    assert "Datenschutz" in (await client.receive_json())["error"]["message"] and not seen


async def test_service_get_update_and_groups(hass, setup):
    """📋 get_items, ✏️ update_item, 🏪 add_store/add_category und create_missing (Issues #37–#39)."""
    m = mgr(hass)
    await hass.services.async_call(DOMAIN, "add_item", {"name": "Milch", "store": "Aldi", "quantity": "2"}, blocking=True)
    await hass.services.async_call(DOMAIN, "add_item", {"name": "Brot"}, blocking=True)
    first = [i["id"] for i in m.items]

    res = await hass.services.async_call(DOMAIN, "get_items", {}, blocking=True, return_response=True)
    assert res["status"] == "open" and res["count"] == 2
    milch = next(i for i in res["items"] if i["name"] == "Milch")
    assert milch["store"] == "Aldi" and milch["quantity"]

    res = await hass.services.async_call(DOMAIN, "get_items", {"store": "aldi"}, blocking=True, return_response=True)
    assert [i["name"] for i in res["items"]] == ["Milch"]

    # ✏️ nur die Menge und das Geschäft ändern – Notiz bleibt, Platz in der Liste bleibt
    res = await hass.services.async_call(
        DOMAIN, "update_item", {"name": "milch", "quantity": "3 Liter", "new_store": "Lidl", "note": "Bio"},
        blocking=True, return_response=True,
    )
    assert res["item"]["quantity"].startswith("3") and m.store_by_id(res["item"]["store_id"])["name"] == "Lidl"
    assert [i["id"] for i in m.items] == first
    await hass.services.async_call(DOMAIN, "update_item", {"name": "Milch", "store": "Lidl", "quantity": "1"}, blocking=True)
    assert m.find_item("Milch")["note"] == "Bio"
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "update_item", {"name": "Gibtsnicht", "quantity": "1"}, blocking=True)

    await hass.services.async_call(DOMAIN, "check_item", {"name": "Brot"}, blocking=True)
    res = await hass.services.async_call(DOMAIN, "get_items", {"status": "checked"}, blocking=True, return_response=True)
    assert [i["name"] for i in res["items"]] == ["Brot"] and res["items"][0]["checked_at"]
    res = await hass.services.async_call(DOMAIN, "get_items", {"status": "history"}, blocking=True, return_response=True)
    assert {"Milch", "Brot"} <= {i["name"] for i in res["items"]}
    assert all("count" in i for i in res["items"])

    # 🏪 Geschäft/Kategorie anlegen – doppelt = nichts passiert
    n = len(m.stores)
    res = await hass.services.async_call(DOMAIN, "add_store", {"name": "Edeka", "icon": "mdi:cart"}, blocking=True, return_response=True)
    assert res["created"] and len(m.stores) == n + 1
    res = await hass.services.async_call(DOMAIN, "add_store", {"name": "edeka"}, blocking=True, return_response=True)
    assert not res["created"] and len(m.stores) == n + 1
    res = await hass.services.async_call(DOMAIN, "add_category", {"name": "Tierbedarf", "icon": "dog"}, blocking=True, return_response=True)
    assert res["created"] and m.category_by_id(res["id"])["icon"] == "mdi:dog"

    # 🆕 create_missing: nur auf Wunsch wird Unbekanntes angelegt
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "add_item", {"name": "Futter", "store": "Fressnapf"}, blocking=True)
    res = await hass.services.async_call(
        DOMAIN, "add_item", {"name": "Futter", "store": "Fressnapf", "category": "Haustier", "create_missing": True},
        blocking=True, return_response=True,
    )
    assert m.store_by_id(res["item"]["store_id"])["name"] == "Fressnapf"
    assert m.category_by_id(res["item"]["category_id"])["name"] == "Haustier"


# ---------------------------------------------------------------- 🆕 Beta 2.76.29
async def test_offers_foreign_store(hass, setup, aioclient_mock) -> None:
    """🌍 #43: Geschäft im Nachbarland (Land + PLZ aus der Adresse) wird zusätzlich auf marktguru.<land> gesucht."""
    from custom_components.einkaufsliste import offers as mod
    m = mgr(hass)
    hass.config.country = "AT"
    kauf = m.store_by_id(m.ensure_group("stores", "Kaufland")["id"])
    spar = m.store_by_id(m.ensure_group("stores", "Spar")["id"])
    kauf.update(country="DE", address="Kemptener Str. 1, 88131 Lindau")
    # ohne Adresse oder mit Land = HA-Land: keine zweite Suche
    assert mod.foreign_spots(m, "at") == {("de", "88131"): ["kaufland"]}
    spar["country"] = "AT"
    spar["address"] = "Hauptstr. 1, 6900 Bregenz"
    assert mod.foreign_spots(m, "at") == {("de", "88131"): ["kaufland"]}
    assert mod.foreign_spots(m, "at", [spar["id"]]) == {}  # „Nur diese Geschäfte“ ohne Kaufland
    m.add_item("Butter")
    def off(i, who, price):
        return {"id": i, "price": price, "product": {"name": "Butter"}, "advertisers": [{"name": who}],
                "validityDates": [{"from": "2026-01-01T00:00:00Z", "to": "2099-01-01T00:00:00Z"}], "description": ""}
    aioclient_mock.get("https://api.marktguru.at/api/v1/offers/search", json={"results": [off(1, "Spar", 2.29)]})
    aioclient_mock.get("https://api.marktguru.de/api/v1/offers/search",
                       json={"results": [off(2, "Kaufland", 1.49), off(3, "Lidl", 1.39)]})
    m.offers_cfg = {"enabled": True, "zip": "6900", "stores": [], "hours": 6, "key": "KEYAT", "keys": {"de": "KEYDE"}}
    with patch("custom_components.einkaufsliste.offers.asyncio.sleep"):
        res = await m.offers.run()
    assert res["ok"]
    butter = m.offers_data["butter"]
    assert [(o["r"], o.get("ctry")) for o in butter] == [("Kaufland", "DE"), ("Spar", None)]  # Lidl DE gehört zu keinem Geschäft
    assert butter[0]["img"].startswith("https://cdn.marktguru.de/")
    assert m.as_dict()["settings"]["offers"]["foreign"] == ["Kaufland (DE 88131)"]
    de_calls = [c for c in aioclient_mock.mock_calls if "api.marktguru.de" in str(c[1]) and "q=Butter" in str(c[1])]
    assert de_calls and all("88131" in str(c[1]) for c in de_calls)
    # Foto übernehmen geht auch von marktguru.de, obwohl HA auf AT steht
    assert mod.trusted_url("https://cdn.marktguru.de/x.webp", "de")


async def test_timer_notify(hass, setup) -> None:
    """⏰ Kochtimer fertig → Handy-Meldung ohne eigene Automation; „nur an den Starter“ über Person + App-Gerät."""
    from pytest_homeassistant_custom_component.common import async_mock_service
    m = mgr(hass)
    calls_a = async_mock_service(hass, "notify", "mobile_app_marco")
    calls_b = async_mock_service(hass, "notify", "mobile_app_jana")
    hass.states.async_set("person.marco", "home", {"user_id": "u1", "device_trackers": ["device_tracker.marco"]})
    assert m.set_timer_notify(["notify.mobile_app_marco", "mobile_app_jana", "bös artig!"]) == {
        "services": ["mobile_app_marco", "mobile_app_jana"], "starter": False}
    t = m.start_timer(60, "Ei", by_id="u1")
    m._timer_due(t["id"])
    await hass.async_block_till_done()
    assert len(calls_a) == 1 and len(calls_b) == 1
    assert calls_a[0].data["title"] == "⏲️ Timer fertig" and calls_a[0].data["message"] == "Ei"
    # nur an den Starter
    m.set_timer_notify(["mobile_app_marco", "mobile_app_jana"], starter=True)
    t = m.start_timer(60, "Nudeln", by_id="u1")
    m._timer_due(t["id"])
    await hass.async_block_till_done()
    assert len(calls_a) == 2 and len(calls_b) == 1
    # Starter ohne Handy (z. B. Fire TV): keine Meldung (2.76.30-beta.6, Marcos Wunsch)
    t = m.start_timer(60, "Reis", by_id="u9")
    m._timer_due(t["id"])
    await hass.async_block_till_done()
    assert len(calls_a) == 2 and len(calls_b) == 1
    # „nur Starter“ braucht keine Auswahl: leere Liste bleibt an, Handy des Starters bekommt es
    assert m.set_timer_notify([], starter=True) == {"services": [], "starter": True}
    assert m.as_dict()["settings"]["timer_notify"] == {"services": [], "starter": True}
    t = m.start_timer(60, "Pizza", by_id="u1")
    m._timer_due(t["id"])
    await hass.async_block_till_done()
    assert len(calls_a) == 3 and len(calls_b) == 1
    # leer = aus, gespeichert
    assert m.set_timer_notify([]) is None and m.as_dict()["settings"]["timer_notify"] is None
    t = m.start_timer(60, "Tee")
    m._timer_due(t["id"])
    await hass.async_block_till_done()
    assert len(calls_a) == 3


async def test_photo_search_new_then_old(hass, setup, aioclient_mock):
    """🔎 Neue OFF-Suche ohne Bild-Adresse → Foto über den Barcode; neue Suche kaputt → alte als Ersatz; Name + Notiz zusätzlich."""
    from custom_components.einkaufsliste.barcode import async_search_photos
    m = mgr(hass)
    base = "https://images.openfoodfacts.org/images/products/"
    aioclient_mock.get("https://search.openfoodfacts.org/search", json={"hits": [{"code": "42", "product_name": "Brezel"}]})
    aioclient_mock.get("https://world.openfoodfacts.org/api/v2/product/42.json",
                       json={"product": {"image_front_url": base + "42/front.400.jpg"}})
    aioclient_mock.get(base + "42/front.400.jpg", content=JPEG)
    for db in ("openbeautyfacts", "openproductsfacts"):
        aioclient_mock.get(f"https://world.{db}.org/cgi/search.pl", json={"products": []})
    res = await async_search_photos(hass, m, "Brezel", "Bäcker Max")
    assert [r["url"] for r in res["results"]] == [base + "42/front.400.jpg"] and res["reached"]
    queries = [c[1].query.get("q") for c in aioclient_mock.mock_calls if "search.openfoodfacts.org" in str(c[1])]
    assert queries == ["Brezel", "Brezel Bäcker Max"]  # erst der Name allein, dann mit Notiz
    # neue Suche kaputt: alte cgi/search.pl springt ein
    aioclient_mock.clear_requests()
    aioclient_mock.get("https://search.openfoodfacts.org/search", status=500)
    aioclient_mock.get("https://world.openfoodfacts.org/cgi/search.pl",
                       json={"products": [{"code": "7", "product_name": "Brezel", "image_front_url": base + "7/f.jpg"}]})
    for db in ("openbeautyfacts", "openproductsfacts"):
        aioclient_mock.get(f"https://world.{db}.org/cgi/search.pl", json={"products": []})
    aioclient_mock.get(base + "7/f.jpg", content=JPEG)
    res = await async_search_photos(hass, m, "Brezel")
    assert [r["url"] for r in res["results"]] == [base + "7/f.jpg"]
    old = [c for c in aioclient_mock.mock_calls if "cgi/search.pl" in str(c[1]) and "openfoodfacts" in str(c[1])]
    assert old and old[0][1].query.get("page_size") == "24"


async def test_rezepte_sensor(hass, setup, hass_ws_client) -> None:
    """👨‍🍳 sensor.einkaufsliste_rezepte: Anzahl + Namen (A–Z) + 📅 diese Woche – für eine input_select-Automation."""
    client = await hass_ws_client(hass)
    nid = 0

    async def ws(**msg):
        nonlocal nid
        nid += 1
        await client.send_json({"id": nid, **msg})
        res = await client.receive_json()
        assert res["success"] is True, res
        return res.get("result")

    await hass.async_block_till_done()
    st = hass.states.get("sensor.einkaufsliste_rezepte")
    assert st is not None and st.state == "0" and st.attributes["rezepte"] == []
    await ws(type="einkaufsliste/recipe/add", name="Lasagne")
    r2 = await ws(type="einkaufsliste/recipe/add", name="Apfelkuchen")
    await hass.async_block_till_done()
    st = hass.states.get("sensor.einkaufsliste_rezepte")
    assert st.state == "2" and st.attributes["rezepte"] == ["Apfelkuchen", "Lasagne"]
    assert st.attributes["diese_woche"] == []
    rid = (r2.get("recipe") or r2)["id"]
    await ws(type="einkaufsliste/recipe/update", recipe_id=rid, name="Zwiebelkuchen", plan="week")
    await hass.async_block_till_done()
    st = hass.states.get("sensor.einkaufsliste_rezepte")
    assert st.attributes["rezepte"] == ["Lasagne", "Zwiebelkuchen"] and st.attributes["diese_woche"] == ["Zwiebelkuchen"]
    # ⚡ Ein Artikel ändert nichts an den Rezepten → Sensor wird nicht neu geschrieben
    before = st.last_updated
    await ws(type="einkaufsliste/item/add", name="Milch")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.einkaufsliste_rezepte").last_updated == before
    await ws(type="einkaufsliste/recipe/remove", recipe_id=rid)
    await hass.async_block_till_done()
    st = hass.states.get("sensor.einkaufsliste_rezepte")
    assert st.state == "1" and st.attributes["rezepte"] == ["Lasagne"] and st.attributes["diese_woche"] == []


async def test_rezepte_sensor_gruppen(hass, setup, hass_ws_client) -> None:
    """🏷️ 2.76.33-beta.1: sensor.einkaufsliste_rezepte schickt die Rezept-Gruppe mit – Attribut „gruppen“ = {Name: Gruppen-id},
    nur Rezepte mit Gruppe; nicht im Verlauf. Gruppe ändern schreibt den Sensor neu."""
    client = await hass_ws_client(hass)
    nid = 0

    async def ws(**msg):
        nonlocal nid
        nid += 1
        await client.send_json({"id": nid, **msg})
        res = await client.receive_json()
        assert res["success"] is True, res
        return res.get("result")

    await hass.async_block_till_done()
    st = hass.states.get("sensor.einkaufsliste_rezepte")
    assert st.attributes["gruppen"] == {}
    from custom_components.einkaufsliste.sensor import RezepteSensor
    assert "gruppen" in RezepteSensor._unrecorded_attributes
    r1 = await ws(type="einkaufsliste/recipe/add", name="Fanta Kuchen", group="kuchen")
    await ws(type="einkaufsliste/recipe/add", name="Lasagne")
    await hass.async_block_till_done()
    st = hass.states.get("sensor.einkaufsliste_rezepte")
    assert st.attributes["gruppen"] == {"Fanta Kuchen": "kuchen"}
    rid = (r1.get("recipe") or r1)["id"]
    await ws(type="einkaufsliste/recipe/update", recipe_id=rid, group="gebaeck")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.einkaufsliste_rezepte").attributes["gruppen"] == {"Fanta Kuchen": "gebaeck"}
    await ws(type="einkaufsliste/recipe/update", recipe_id=rid, group=None)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.einkaufsliste_rezepte").attributes["gruppen"] == {}


# ---------------------------------------------------------------- 🆕 Beta 2.76.30-beta.10
async def test_kochmodus_letzter_schritt_selbst_aus(hass, setup, freezer) -> None:
    """💤 Auf dem letzten Schritt geht die Kochmodus-Anzeige nach 30 Min von selbst aus – läuft ein Timer, erst 30 Min nach dessen Ende."""
    m = mgr(hass)

    async def tick(**kw):
        freezer.tick(timedelta(**kw))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    # Mitten im Rezept: 31 Min reichen nicht, die Anzeige bleibt (6 Stunden)
    m.set_cooking({"sid": "a", "name": "Suppe", "step": 2, "total": 3})
    await tick(minutes=31)
    assert m.cooking is not None
    # Letzter Schritt ohne Timer: nach 30 Min aus
    m.set_cooking({"sid": "a", "name": "Suppe", "step": 3, "total": 3})
    await tick(minutes=29)
    assert m.cooking is not None
    await tick(minutes=2)
    assert m.cooking is None
    # Letzter Schritt MIT Timer (45 Min): bleibt an, bis 30 Min nach Timer-Ende
    m.start_timer(45 * 60, "Ofen")
    m.set_cooking({"sid": "a", "name": "Suppe", "step": 3, "total": 3})
    await tick(minutes=31)
    assert m.cooking is not None  # Timer läuft noch
    await tick(minutes=30)  # jetzt 61 Min: Timer seit 16 Min fertig
    assert m.cooking is not None
    await tick(minutes=15)  # 76 Min: 31 Min nach Timer-Ende
    assert m.cooking is None


# ---------------------------------------------------------------- 🆕 Beta 2.76.33-beta.2
async def test_umbenennen_auf_bekanntes_produkt(hass: HomeAssistant, setup, hass_ws_client) -> None:
    """🔀 #55: „Milch?“ -> „Milch“ (gibt es schon im Katalog) wechselt einfach – kein „bitte Zusammenführen“ mehr,
    das Wegwerf-Produkt „Milch?“ verschwindet. Steckt „Butter?“ noch in einem Rezept, bleibt der Hinweis."""
    m = mgr(hass)
    milch = m.add_item("Milch")
    m.set_checked(milch["id"], True)
    it = m.add_item("Milch?")
    assert "milch?" in {p["key"] for p in m.products()}
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/item/update", "item_id": it["id"], "name": "Milch", "everywhere": True})
    res = await client.receive_json()
    assert res["success"], res
    assert m.get_item(it["id"])["name"] == "Milch"
    assert [i["id"] for i in m.items if i["name"] == "Milch"] == [it["id"]]  # die erledigte „Milch“ ist ersetzt
    keys = {p["key"] for p in m.products()}
    assert "milch" in keys and "milch?" not in keys
    # noch im Rezept gebraucht: dann wie bisher „Zusammenführen“
    butter = m.add_item("Butter")
    m.set_checked(butter["id"], True)
    b2 = m.add_item("Butter?")
    m.add_recipe("Kuchen", [{"name": "Butter?"}])
    await client.send_json({"id": 2, "type": "einkaufsliste/item/update", "item_id": b2["id"], "name": "Butter", "everywhere": True})
    res = await client.receive_json()
    assert not res["success"] and "Zusammenführen" in res["error"]["message"]
    assert m.get_item(butter["id"])["checked"] is True  # abgebrochen = nichts weggeräumt
    # eine OFFENE „Milch“ ist ein echter Doppelter: da bleibt der Hinweis
    m.set_checked(it["id"], False)
    m3 = m.add_item("Milch??")
    await client.send_json({"id": 3, "type": "einkaufsliste/item/update", "item_id": m3["id"], "name": "Milch", "everywhere": True})
    res = await client.receive_json()
    assert not res["success"] and "gibt es schon" in res["error"]["message"]


async def test_menge_merken_aus(hass: HomeAssistant, setup, hass_ws_client) -> None:
    """🔢 #56: Schalter „Menge merken“ (Standard an). Aus = ein erledigter Artikel kommt ohne Mengenangabe mit 1 wieder drauf,
    Favoriten auch; eine selbst getippte Menge gilt immer."""
    m = mgr(hass)
    assert m.qty_memory is True and m.as_dict()["settings"]["qty_memory"] is True
    it = m.add_item("Joghurt", quantity="3x")
    m.set_checked(it["id"], True)
    assert m.add_item("Joghurt")["quantity"] == "3x"  # an: wie bisher
    m.set_checked(it["id"], True)
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "einkaufsliste/qty_memory/set", "on": False})
    assert (await client.receive_json())["success"]
    assert m.qty_memory is False and m.as_dict()["settings"]["qty_memory"] is False
    assert m.add_item("Joghurt")["quantity"] == "1x"
    m.set_checked(it["id"], True)
    assert m.add_item("Joghurt", quantity="4x")["quantity"] == "4x"
    m.set_favorite("Joghurt", None, True)
    m.set_checked(it["id"], True)
    m.add_favorites()
    assert m.get_item(it["id"])["quantity"] == "1x"


# ---------------------------------------------------------------- 🐛 Beta 2.76.34-beta.1
async def test_stuendliches_aufraeumen_im_event_loop(hass: HomeAssistant, setup, freezer) -> None:
    """🐛 #62: Der stündliche Job (abgelaufene Angebote, „war nicht da“, gemeldete Angebote) läuft im Event-Loop.
    In einem Thread bricht HA bei async_dispatcher_send ab – dann fehlt der Rest des Aufräumens und die Karten erfahren nichts."""
    m = mgr(hass)
    start = datetime(2026, 9, 22, 18, 0, tzinfo=tz())
    freezer.move_to(start)
    m.async_stop()
    m.async_start_scheduler()
    angebot = m.add_item("Joghurt")
    angebot["offer"] = {"to": "2026-09-20"}
    weg = m.add_item("Hefe")
    weg["gone_at"] = (start - timedelta(days=m.GONE_DAYS + 1)).isoformat()
    m.offers_ext["test"] = [{"name": "Butter", "to": "2026-09-20"}]
    meldungen = []
    unsub = async_dispatcher_connect(hass, SIGNAL_UPDATED, callback(lambda: meldungen.append(1)))
    ziel = start + timedelta(hours=1, seconds=1)
    freezer.move_to(ziel)
    async_fire_time_changed(hass, ziel)
    await hass.async_block_till_done()
    unsub()
    assert angebot["offer"].get("expired")
    assert m.get_item(weg["id"])["checked"] is True
    assert "test" not in m.offers_ext
    assert len(meldungen) >= 3  # jede der drei Änderungen kommt bei den Karten an
