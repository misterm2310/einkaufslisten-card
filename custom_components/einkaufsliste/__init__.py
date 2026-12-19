"""Einkaufsliste – die Familien-Einkaufsliste für Home Assistant."""

from __future__ import annotations

import logging
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.typing import ConfigType

from . import errors as error_log
from . import websocket as ws
from .const import CONF_SIDEBAR, DOMAIN
from .frontend import async_set_sidebar, async_setup_frontend
from .transfer import async_register_views
from .manager import EinkaufslisteManager, person_name_for_user
from .todo_sync import TodoSync
from .grocy_sync import GrocySync
from .mail_import import MailImport
from .offers import Offers
from .recalls import Recalls
from .recipe_import import async_create_recipe

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]

SCHEMA_ADD = vol.Schema(
    {
        vol.Required("name"): cv.string,
        vol.Optional("store"): cv.string,
        vol.Optional("category"): cv.string,
        vol.Optional("quantity"): cv.string,
        vol.Optional("note"): cv.string,
        vol.Optional("for_whom"): cv.string,
        vol.Optional("added_by"): cv.string,
        vol.Optional("not_in"): vol.All(cv.ensure_list, [cv.string]),  # 🚫 „Nicht bei …“ (Geschäftsnamen, nur bei „Egal wo“)
        # 🆕 Fehlendes Geschäft / fehlende Kategorie gleich mit anlegen (nur auf Wunsch – sonst bleibt der Tippfehler-Schutz)
        vol.Optional("create_missing", default=False): cv.boolean,
    }
)
SCHEMA_GET = vol.Schema(
    {
        vol.Optional("status", default="open"): vol.In(["open", "checked", "history"]),
        vol.Optional("store"): cv.string,
    }
)
SCHEMA_UPDATE = vol.Schema(
    {
        vol.Required("name"): cv.string,
        vol.Optional("store"): cv.string,
        vol.Optional("new_name"): cv.string,
        vol.Optional("new_store"): vol.Any(None, cv.string),
        vol.Optional("category"): vol.Any(None, cv.string),
        vol.Optional("quantity"): vol.Any(None, cv.string),
        vol.Optional("note"): vol.Any(None, cv.string),
        vol.Optional("for_whom"): vol.Any(None, cv.string),
    }
)
SCHEMA_GROUP = vol.Schema(
    {
        vol.Required("name"): cv.string,
        vol.Optional("icon"): cv.string,
        vol.Optional("color"): cv.string,
    }
)
SCHEMA_BY_NAME = vol.Schema(
    {vol.Required("name"): cv.string, vol.Optional("store"): cv.string}
)
SCHEMA_REMOVE = vol.Schema(
    {
        vol.Required("name"): cv.string,
        vol.Optional("store"): cv.string,
        vol.Optional("all", default=False): cv.boolean,  # 🧹 alle Treffer löschen statt nur den ersten
    }
)
SCHEMA_RECIPE = vol.Schema(
    {vol.Required("name"): cv.string, vol.Optional("added_by"): cv.string}
)
# 🍳 Neues Rezept anlegen: Name ODER Link ist Pflicht (beim Link kommt der Name von der Seite)
SCHEMA_CREATE_RECIPE = vol.All(
    vol.Schema(
        {
            vol.Optional("name"): cv.string,
            vol.Optional("ingredients"): vol.Any(cv.string, [cv.string]),
            vol.Optional("steps"): cv.string,
            vol.Optional("servings"): vol.All(vol.Coerce(int), vol.Range(min=1, max=99)),
            vol.Optional("group"): cv.string,
            vol.Optional("image"): cv.string,
            vol.Optional("url"): cv.string,
        }
    ),
    cv.has_at_least_one_key("name", "url"),
)
# 📖 Rezepte auslesen: alle, nach Name (oder Teil davon) oder nur „Diese Woche“
SCHEMA_GET_RECIPES = vol.Schema(
    {
        vol.Optional("name"): cv.string,
        vol.Optional("week", default=False): cv.boolean,
    }
)
_EMPTY = ("", "none", "null", "unknown", "unavailable")  # leere Vorlagen-Werte wie {{ none }}


def _num(value):
    """„1,95“, "1.95" oder 1.95 -> 1.95 (leer = None)."""
    if value is None or (isinstance(value, str) and value.strip().lower() in _EMPTY):
        return None
    if isinstance(value, str):
        value = value.strip().replace("CHF", "").replace("€", "").replace(",", ".").strip()
    return float(value)


def _txt(value):
    return None if value is None or str(value).strip().lower() in _EMPTY else str(value)


SCHEMA_OFFER = vol.Schema(
    {
        vol.Required("name"): vol.Any(None, _txt),
        vol.Required("price"): _num,
        vol.Optional("store"): vol.Any(None, _txt),
        vol.Optional("title"): vol.Any(None, _txt),
        vol.Optional("regular_price"): vol.Any(None, _num),
        vol.Optional("valid_from"): vol.Any(None, _txt),
        vol.Optional("valid_until"): vol.Any(None, _txt),
        vol.Optional("description"): vol.Any(None, _txt),
        vol.Optional("currency"): vol.Any(None, _txt),
        vol.Optional("url"): vol.Any(None, _txt),
        vol.Optional("country"): vol.Any(None, _txt),  # 🌍 Land des Angebots (z. B. CH)
    },
    extra=vol.REMOVE_EXTRA,
)
SCHEMA_REPORT_OFFERS = vol.Schema(
    {
        vol.Required("offers"): vol.All(cv.ensure_list, [SCHEMA_OFFER]),
        vol.Optional("source", default="extern"): cv.string,
        vol.Optional("replace", default=True): cv.boolean,
        vol.Optional("country"): vol.Any(None, _txt),  # 🌍 Land für alle Angebote dieses Aufrufs
    }
)
SCHEMA_CLEANUP = vol.Schema(
    {
        vol.Optional("force", default=False): cv.boolean,
        vol.Optional("min_age_days"): vol.All(vol.Coerce(int), vol.Range(min=0, max=365)),
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Einmalig: Karte bereitstellen, Websocket + Aktionen anmelden."""
    hass.data.setdefault(DOMAIN, {})

    # Die Dashboard-Karte wird direkt von der Integration ausgeliefert und
    # automatisch als Ressource eingetragen – nichts von Hand nötig.
    await async_setup_frontend(hass)

    ws.async_register(hass)
    _register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    manager = EinkaufslisteManager(hass, entry)
    await manager.async_load()
    async_register_views(hass)  # 💾 Sicherung herunterladen / einspielen
    hass.data[DOMAIN]["manager"] = manager
    manager.async_start_scheduler()
    manager.sync = TodoSync(hass, manager)  # 🔁 To-do-Liste (z. B. von Alexa) automatisch herüberholen
    manager.sync.start()
    manager.mail = MailImport(hass, manager)  # 📧 Produkte per E-Mail (über die IMAP-Integration)
    manager.mail.start()
    manager.offers = Offers(hass, manager)  # 🏷️ Angebote aus Prospekten (inoffiziell, standardmäßig aus)
    manager.offers.start()
    manager.recalls = Recalls(hass, manager)  # ⚠️ Rückruf-Warnung von lebensmittelwarnung.de (standardmäßig aus)
    manager.recalls.start()
    manager.grocy_sync = GrocySync(hass, manager)  # 🛒 Dauerabgleich mit Grocy (standardmäßig aus)
    manager.grocy_sync.start()
    handler = error_log.attach(manager)  # 🐞 Fehler-Protokoll
    entry.async_on_unload(lambda: error_log.detach(handler))
    entry.async_on_unload(manager.async_stop)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await async_set_sidebar(hass, bool(entry.options.get(CONF_SIDEBAR, False)))  # 📌 nur wenn eingeschaltet
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await async_set_sidebar(hass, False)
        manager: EinkaufslisteManager | None = hass.data[DOMAIN].pop("manager", None)
        if manager is not None:
            await manager.async_save_now()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Integration ganz entfernt: 🩺 Reparatur-Hinweise mit wegräumen."""
    from .repairs import clear_issues  # noqa: PLC0415

    clear_issues(hass)


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _get_manager(hass: HomeAssistant) -> EinkaufslisteManager:
    manager = hass.data.get(DOMAIN, {}).get("manager")
    if manager is None:
        raise HomeAssistantError("Die Einkaufsliste ist noch nicht eingerichtet.")
    return manager


async def _caller_name(hass: HomeAssistant, call: ServiceCall) -> str | None:
    user_id = call.context.user_id
    if not user_id:
        return None
    name = person_name_for_user(hass, user_id)
    if name:
        return name
    user = await hass.auth.async_get_user(user_id)
    return user.name if user else None


def _register_services(hass: HomeAssistant) -> None:
    async def add_item(call: ServiceCall) -> ServiceResponse:
        m = _get_manager(hass)
        try:
            name = call.data["name"]
            hist = m.history_for(name) or {}
            if call.data["create_missing"]:  # 🆕 fehlende Geschäfte/Kategorien anlegen
                if "store" in call.data:
                    m.ensure_group("stores", call.data["store"])
                if "category" in call.data:
                    m.ensure_group("categories", call.data["category"])
                for nm in call.data.get("not_in") or []:
                    m.ensure_group("stores", nm)
            store_id = (
                m.find_store(call.data["store"]) if "store" in call.data else hist.get("store_id")
            )
            cat_id = (
                m.find_category(call.data["category"])
                if "category" in call.data
                else hist.get("category_id")
            )
            if m.store_by_id(store_id) is None:
                store_id = None
            if m.category_by_id(cat_id) is None:
                cat_id = m.guess_category(name) if "category" not in call.data else None
            who = call.data.get("added_by") or await _caller_name(hass, call)
            # 🚫 „Nicht bei …“: Geschäftsnamen -> IDs (Tippfehler = Fehlermeldung, wie beim Geschäft)
            not_in = [m.find_store(nm) for nm in call.data["not_in"]] if "not_in" in call.data else None
            item = m.add_item(
                name,
                store_id=store_id,
                category_id=cat_id,
                quantity=call.data.get("quantity"),
                note=call.data.get("note"),
                for_whom=call.data.get("for_whom"),
                added_by=who,
                not_in=not_in,
            )
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        return {"item": item}

    async def get_items(call: ServiceCall) -> ServiceResponse:
        """📋 Liste auslesen (nur lesen): offen, abgehakt oder alles je gekaufte (Verlauf)."""
        m = _get_manager(hass)
        try:
            store_id = m.find_store(call.data.get("store"))
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        items = m.service_items(call.data["status"], store_id)
        return {"status": call.data["status"], "count": len(items), "items": items}

    async def update_item(call: ServiceCall) -> ServiceResponse:
        """✏️ Artikel per Name (+ Geschäft) finden und nur die mitgegebenen Felder ändern – Platz bleibt."""
        m = _get_manager(hass)
        try:
            item = m.find_item(call.data["name"], m.find_store(call.data.get("store")))
            fields: dict = {}
            if "new_name" in call.data:
                fields["name"] = call.data["new_name"]
            if "new_store" in call.data:
                fields["store_id"] = m.find_store(call.data["new_store"])
            if "category" in call.data:
                fields["category_id"] = m.find_category(call.data["category"])
            for key in ("quantity", "note", "for_whom"):
                if key in call.data:
                    fields[key] = call.data[key] or ""
            return {"item": m.update_item(item["id"], **fields)}
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def add_store(call: ServiceCall) -> ServiceResponse:
        """🏪 Geschäft anlegen (gibt es den Namen schon, passiert nichts)."""
        try:
            return _get_manager(hass).ensure_group(
                "stores", call.data["name"], call.data.get("color"), call.data.get("icon")
            )
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def add_category(call: ServiceCall) -> ServiceResponse:
        """🗂️ Kategorie anlegen (gibt es den Namen schon, passiert nichts)."""
        try:
            return _get_manager(hass).ensure_group(
                "categories", call.data["name"], call.data.get("color"), call.data.get("icon")
            )
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def check_item(call: ServiceCall) -> None:
        m = _get_manager(hass)
        try:
            store_id = m.find_store(call.data.get("store"))
            item = m.find_item(call.data["name"], store_id)
            m.set_checked(item["id"], True, await _caller_name(hass, call))
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def remove_item(call: ServiceCall) -> None:
        m = _get_manager(hass)
        try:
            store_id = m.find_store(call.data.get("store"))
            if call.data.get("all"):  # 🧹 alle Treffer (z. B. Cola bei Aldi UND Cola „Egal wo“)
                for item in m.find_items(call.data["name"], store_id):
                    m.remove_item(item["id"])
            else:
                item = m.find_item(call.data["name"], store_id)
                m.remove_item(item["id"])
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def add_recipe(call: ServiceCall) -> ServiceResponse:
        m = _get_manager(hass)
        try:
            recipe = m.find_recipe(call.data["name"])
            who = call.data.get("added_by") or await _caller_name(hass, call)
            return m.apply_recipe(recipe["id"], who)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def create_recipe(call: ServiceCall) -> ServiceResponse:
        """🍳 Neues Rezept anlegen (Automation, Sprachassistent) – gibt die neue Rezept-ID zurück."""
        try:
            return await async_create_recipe(hass, _get_manager(hass), dict(call.data))
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

    async def get_recipes(call: ServiceCall) -> ServiceResponse:
        """📖 Rezepte auslesen (nur lesen) – mit Zutaten, Zubereitung und Bild-Link (gilt eine Stunde)."""
        from .recipe_share import recipe_photo_link  # noqa: PLC0415

        recipes = _get_manager(hass).service_recipes(call.data.get("name"), call.data["week"])
        try:
            base = get_url(hass)
        except NoURLAvailableError:
            base = None
        for r in recipes:
            r["image"] = recipe_photo_link(hass, r["id"]) if r["photo"] else None
            r["image_url"] = f"{base}{r['image']}" if r["image"] and base else None
        return {"count": len(recipes), "recipes": recipes}

    async def cleanup(call: ServiceCall) -> ServiceResponse:
        removed = _get_manager(hass).cleanup(
            force=call.data["force"], min_age_days=call.data.get("min_age_days")
        )
        return {"checked": len(removed), "names": [i["name"] for i in removed]}

    hass.services.async_register(
        DOMAIN, "add_item", add_item, SCHEMA_ADD, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, "get_items", get_items, SCHEMA_GET, supports_response=SupportsResponse.ONLY
    )
    hass.services.async_register(
        DOMAIN, "update_item", update_item, SCHEMA_UPDATE, supports_response=SupportsResponse.OPTIONAL
    )
    for svc, func in (("add_store", add_store), ("add_category", add_category)):
        hass.services.async_register(
            DOMAIN, svc, func, SCHEMA_GROUP, supports_response=SupportsResponse.OPTIONAL
        )
    hass.services.async_register(DOMAIN, "check_item", check_item, SCHEMA_BY_NAME)
    hass.services.async_register(DOMAIN, "remove_item", remove_item, SCHEMA_REMOVE)
    hass.services.async_register(
        DOMAIN,
        "add_recipe",
        add_recipe,
        SCHEMA_RECIPE,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "create_recipe",
        create_recipe,
        SCHEMA_CREATE_RECIPE,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "get_recipes", get_recipes, SCHEMA_GET_RECIPES, supports_response=SupportsResponse.ONLY
    )

    async def report_offers(call: ServiceCall) -> ServiceResponse:
        """📬 Angebote aus einer eigenen Automation annehmen (nichts geht ins Internet)."""
        try:
            return _get_manager(hass).report_offers(
                call.data["offers"], call.data.get("source"), call.data["replace"],
                country=call.data.get("country"),
            )
        except (ValueError, TypeError) as err:
            raise HomeAssistantError(str(err)) from err

    hass.services.async_register(
        DOMAIN,
        "angebote_melden",
        report_offers,
        SCHEMA_REPORT_OFFERS,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "cleanup", cleanup, SCHEMA_CLEANUP, supports_response=SupportsResponse.OPTIONAL
    )
