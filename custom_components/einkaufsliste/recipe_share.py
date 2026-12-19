"""🖼️ Rezept-Foto als Link (für die Aktion get_recipes, #60).

Rezept-Fotos kommen sonst nur über den Websocket in die Karte. Damit eine Automation sie z. B. in einem
Tablet-Pop-up zeigen kann, gibt get_recipes einen kurzen, von Home Assistant unterschriebenen Link mit
(async_sign_path, wie beim PDF). Der Link gilt eine Stunde und zeigt nur das Haupt-Foto dieses einen Rezepts –
ohne Unterschrift kommt niemand an das Bild.
"""

from __future__ import annotations

import re
from datetime import timedelta
from http import HTTPStatus

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant

from .const import DOMAIN

PHOTO_TTL = 3600  # Sekunden, so lange gilt ein Bild-Link
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def recipe_photo_link(hass: HomeAssistant, recipe_id: str, refresh_token_id: str | None = None) -> str:
    """Unterschriebener Link (ohne Server-Adresse) auf das Foto eines Rezepts – gilt PHOTO_TTL Sekunden."""
    path = f"/api/einkaufsliste/rezept_foto/{recipe_id}"
    return async_sign_path(hass, path, timedelta(seconds=PHOTO_TTL), refresh_token_id=refresh_token_id)


def _manager(hass: HomeAssistant):
    return hass.data.get(DOMAIN, {}).get("manager")


class RecipePhotoView(HomeAssistantView):
    """GET = das Foto zum Rezept. Home Assistant prüft die Unterschrift im Link (Pop-up/Browser hat keine Anmeldung nötig)."""

    url = "/api/einkaufsliste/rezept_foto/{recipe_id}"
    name = "api:einkaufsliste:rezept_foto"
    requires_auth = True

    async def get(self, request: web.Request, recipe_id: str) -> web.Response:
        from .manager import recipe_photo_key  # noqa: PLC0415

        hass = request.app["hass"]
        m = _manager(hass)
        entry = m.photos.get(recipe_photo_key(recipe_id)) if m and _ID.fullmatch(recipe_id or "") else None
        if entry is None:
            return web.Response(status=HTTPStatus.NOT_FOUND, text="Zu diesem Rezept gibt es kein Foto (mehr).")
        path = m._photo_path(entry["id"])  # noqa: SLF001 – Fotos liegen beim Manager

        def _read() -> bytes | None:
            return path.read_bytes() if path.exists() else None

        raw = await hass.async_add_executor_job(_read)
        if raw is None:
            return web.Response(status=HTTPStatus.NOT_FOUND, text="Das Foto ist nicht mehr da.")
        mime = "image/png" if raw[:4] == b"\x89PNG" else "image/webp" if raw[8:12] == b"WEBP" else "image/jpeg"
        return web.Response(body=raw, content_type=mime, headers={
            "Cache-Control": "private, max-age=600",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        })
