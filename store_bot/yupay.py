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


# ---------- importing every other game ----------

_LABELS = {
    "player_id": "O'yinchi ID", "uid": "O'yinchi ID", "user_id": "O'yinchi ID", "id": "ID",
    "game_id": "O'yinchi ID", "account_id": "Akkaunt ID", "character_id": "Personaj ID",
    "zone_id": "Server (Zone) ID", "server_id": "Server ID", "server": "Server",
    "zone": "Zone ID", "region": "Region", "login": "Login", "username": "Login",
    "steam_login": "Steam login", "email": "Email", "nickname": "Nik",
}


def field_label(f: dict) -> str:
    """Uzbek label for a required field (our own words for the usual keys)."""
    key = str(f.get("key", ""))
    if key in _LABELS:
        return _LABELS[key]
    for k in ("label", "title", "name", "description"):
        v = f.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:40]
    return key.replace("_", " ").capitalize()


def game_fields(product: dict) -> list[list[str]]:
    """[[key, label], ...] for the fields a customer must fill in, primary id first."""
    fields = [f for f in (product.get("required_fields") or [])
              if f.get("required") and f.get("key")]
    primary = player_field(product)
    fields.sort(key=lambda f: f["key"] != primary)
    return [[f["key"], field_label(f)] for f in fields]


VOUCHER_FIELD = "voucher"  # packs.yupay_field for promo-code SKUs: nothing to fill in


def is_voucher_product(product: dict) -> bool:
    """A product whose order takes no input: YuPay hands back a code instead."""
    return not any(f.get("required") for f in (product.get("required_fields") or []))


def voucher_wanted(brand: dict, words: list[str]) -> bool:
    """Promo-code brands are imported only when listed in YUPAY_VOUCHERS ("all" = every one)."""
    if "all" in words:
        return True
    name = f"{brand.get('name', '')} {brand.get('slug', '')}".lower()
    return any(w in name for w in words)


def other_game_skus(catalog: dict, skip_slug: str, voucher_words: list[str] | None = None):
    """(brand, product, sku) for every fixed SKU outside the brand we already sell:
    games topped up by id, plus promo codes of the brands in voucher_words."""
    for b in catalog.get("brands", []):
        if b.get("slug") == skip_slug:
            continue
        for p, s in fixed_skus(b):
            if game_fields(p) or (is_voucher_product(p) and voucher_wanted(b, voucher_words or [])):
                yield b, p, s


def voucher_codes(order_status: dict) -> list[str]:
    """The codes of a delivered voucher order (GET /merchant/v1/orders/{id}:
    delivery.artifact_kind == "voucher_code", artifact.code or artifact.codes)."""
    d = order_status.get("delivery") or {}
    if d.get("artifact_kind") != "voucher_code":
        return []
    a = d.get("artifact") or {}
    raw = a.get("codes") if a.get("codes") else [a.get("code")]
    if not isinstance(raw, list):
        raw = [raw]
    return [str(c).strip() for c in raw if isinstance(c, (str, int)) and str(c).strip()]


_IMG_WORDS = ("image", "img", "icon", "logo", "cover", "banner", "picture", "thumb", "avatar",
              "photo", "poster", "art")
_IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".avif")


def _find_image(obj, depth: int = 0, key: str = "") -> str:
    """First https picture URL anywhere in obj (field names differ between catalogs)."""
    if depth > 4:
        return ""
    if isinstance(obj, str):
        low = obj.lower().split("?")[0]
        if obj.startswith("https://") and (low.endswith(_IMG_EXT)
                                           or any(w in key.lower() for w in _IMG_WORDS)):
            return obj[:300]
        return ""
    if isinstance(obj, dict):
        # picture-looking keys first, then everything else except the SKU list
        items = sorted(obj.items(), key=lambda kv: not any(w in str(kv[0]).lower() for w in _IMG_WORDS))
        for k, v in items:
            if k in ("skus", "required_fields"):
                continue
            hit = _find_image(v, depth + 1, str(k))
            if hit:
                return hit
    if isinstance(obj, list):
        for v in obj[:5]:
            hit = _find_image(v, depth + 1, key)
            if hit:
                return hit
    return ""


def brand_hero(brand: dict) -> str:
    v = brand.get("hero_image_url") or brand.get("banner_url") or ""
    return v[:300] if isinstance(v, str) and v.startswith("https://") else ""


def sku_image(sku: dict) -> str:
    v = sku.get("image_url") or sku.get("image") or ""
    return v[:300] if isinstance(v, str) and v.startswith("https://") else ""


def brand_image(brand: dict) -> str:
    """The brand's picture URL if the catalog has one, else ''."""
    if isinstance(brand.get("logo_url"), str) and brand["logo_url"].startswith("https://"):
        return brand["logo_url"][:300]
    top = {k: v for k, v in brand.items() if k not in ("products", "hero_image_url")}
    return _find_image(top) or _find_image(brand.get("products") or [])
