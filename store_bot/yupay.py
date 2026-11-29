"""Minimal client for the YuPay Merchant API (https://api.yupay.uz, /merchant/v1).

Auth is a single header: `Authorization: Bearer ypk_...`. Money is a decimal
string ("16.54"). See the OpenAPI document at /merchant/openapi.json.
"""

import re
from urllib.parse import quote

import aiohttp

BASE_URL = "https://api.yupay.uz"


class YupayError(Exception):
    """A non-2xx answer. `code` is the API's machine code when it sent one."""

    def __init__(self, status: int, code: str | None, body: dict | str):
        self.status = status
        self.code = code
        self.body = body
        super().__init__(f"HTTP {status} {code or ''}".strip())


class Yupay:
    def __init__(self, api_key: str, base_url: str = BASE_URL, timeout: float = 30):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = aiohttp.ClientTimeout(total=timeout)

    async def _request(self, method: str, path: str, json: dict | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        async with aiohttp.ClientSession(timeout=self.timeout) as s:
            async with s.request(method, self.base_url + path, json=json, headers=headers) as r:
                try:
                    body = await r.json(content_type=None)
                except Exception:
                    body = await r.text()
                if r.status >= 400:
                    code = body.get("code") if isinstance(body, dict) else None
                    raise YupayError(r.status, code, body)
                return body

    async def me(self) -> dict:
        return await self._request("GET", "/merchant/v1/me")

    async def catalog(self) -> dict:
        return await self._request("GET", "/merchant/v1/catalog")

    async def validate_player(self, brand: str, player_id: str) -> dict:
        return await self._request(
            "POST", "/merchant/v1/validate/player", {"brand": brand, "player_id": player_id}
        )

    async def place_order(self, merchant_order_id: str, sku_id: str,
                          expected_price: str, fulfillment_data: dict) -> dict:
        return await self._request("POST", "/merchant/v1/orders", {
            "merchant_order_id": merchant_order_id,
            "sku_id": sku_id,
            "expected_price": expected_price,
            "fulfillment_data": fulfillment_data,
        })

    async def get_order(self, merchant_order_id: str) -> dict:
        return await self._request(
            "GET", "/merchant/v1/orders/" + quote(merchant_order_id, safe="")
        )


# ---------- matching our packs to YuPay SKUs ----------

def match_key(text: str) -> str | None:
    """Reduce a pack title or a SKU name to a comparable key.

    "572 💎 🔥 Ommabop" and "572 Diamonds" -> "dia572";
    "Level Up Pass 6 LVL" / "Level Up Package 6" -> "lvl6";
    "Evo Access 3 kun" / "Evo Access 3d" -> "evo3"; and the memberships.
    """
    t = text.lower()
    n = re.search(r"\d+", t)
    num = n.group() if n else ""
    if "evo" in t and num:
        return f"evo{num}"
    if "level up" in t and num:
        return f"lvl{num}"
    if "weekly lite" in t:
        return "weekly_lite"
    if "weekly membership" in t:
        return "weekly"
    if "monthly membership" in t:
        return "monthly"
    if num and (t.lstrip().startswith(num)) and ("diamond" in t or "💎" in t):
        return f"dia{num}"
    return None


def pick_brand(catalog: dict, preferred: str = "") -> dict | None:
    """The Free Fire brand to sell from: the configured slug, else a CIS one."""
    brands = catalog.get("brands", [])
    if preferred:
        return next((b for b in brands if b["slug"] == preferred), None)
    ff = [b for b in brands if "free" in b["slug"] and "fire" in b["slug"]]
    cis = [b for b in ff if "cis" in b["slug"] or "cis" in b["name"].lower()]
    return (cis or ff or [None])[0]


def fixed_skus(brand: dict) -> list[tuple[dict, dict]]:
    """(product, sku) for every fixed-price SKU of a brand."""
    out = []
    for p in brand.get("products", []):
        for s in p.get("skus", []):
            if s.get("kind") == "fixed" and s.get("price_usd"):
                out.append((p, s))
    return out


def player_field(product: dict) -> str | None:
    """The fulfillment_data key that carries the player id."""
    fields = product.get("required_fields") or []
    req = [f["key"] for f in fields if f.get("required")]
    if len(req) == 1:
        return req[0]
    for f in fields:
        if "player" in f["key"] or f["key"] in ("uid", "user_id", "id"):
            return f["key"]
    return None
