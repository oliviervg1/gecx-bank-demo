import math
from typing import Any

# BEGIN SYNCED_REWARDS_MERCHANTS
_REWARDS_CATALOG_MODE: str = "sample_demo"
_REWARDS_CITIES: dict[str, dict[str, Any]] = {
    "manchester": {
        "display_name": "Manchester",
        "area_label": "Northern Quarter, Manchester",
        "center_lat": 53.4824,
        "center_lng": -2.2356,
        "default_for_personas": ["chloe"],
    },
    "leeds": {
        "display_name": "Leeds",
        "area_label": "City Centre, Leeds",
        "center_lat": 53.7968,
        "center_lng": -1.5442,
        "default_for_personas": ["david"],
    },
    "bristol": {
        "display_name": "Bristol",
        "area_label": "Clifton & Harbourside, Bristol",
        "center_lat": 51.4545,
        "center_lng": -2.6095,
        "default_for_personas": ["sarah"],
    },
    "london": {
        "display_name": "London",
        "area_label": "Soho, London",
        "center_lat": 51.5128,
        "center_lng": -0.1322,
        "default_for_personas": ["tom"],
    },
}
_REWARDS_MERCHANTS: tuple[dict[str, Any], ...] = (
    {
        "id": "manchester-siop-shop",
        "name": "Siop Shop",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "53 Tib Street, Manchester",
        "postcode": "M4 1LS",
        "lat": 53.4845,
        "lng": -2.234,
        "category": "food_and_drink",
        "offer_title": "coffee and freshly made doughnuts",
        "discount_pct": 10,
        "typical_spend_pence": 1200,
        "fallback_hours_by_day": {
            "weekday": "08:30-16:00",
            "saturday": "10:00-16:00",
            "sunday": "10:00-16:00",
        },
        "indoor": True,
        "short_blurb": "Independent Northern Quarter coffee bar and handmade doughnut shop on Tib Street.",
        "itinerary_slot": "morning",
    },
    {
        "id": "manchester-frog-flowers",
        "name": "Frog Flowers",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "51 Turner Street, Manchester",
        "postcode": "M4 1DN",
        "lat": 53.4834,
        "lng": -2.2367,
        "category": "florists",
        "offer_title": "seasonal bouquets and plants",
        "discount_pct": 10,
        "typical_spend_pence": 2800,
        "fallback_hours_by_day": {
            "weekday": "09:30-17:30",
            "saturday": "10:00-17:00",
            "sunday": "closed",
        },
        "indoor": True,
        "short_blurb": "Independent Northern Quarter florist specialising in seasonal cut stems and houseplants.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "manchester-unitom",
        "name": "UNITOM",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "1a Stevenson Square, Manchester",
        "postcode": "M1 1DN",
        "lat": 53.482,
        "lng": -2.2347,
        "category": "shops",
        "offer_title": "design books and prints",
        "discount_pct": 10,
        "typical_spend_pence": 2400,
        "fallback_hours_by_day": {
            "weekday": "10:00-18:00",
            "saturday": "10:00-18:00",
            "sunday": "11:00-17:00",
        },
        "indoor": True,
        "short_blurb": "Independent art, magazine, and design shop on Stevenson Square.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "manchester-evelyns-cafe-bar",
        "name": "Evelyn's Cafe Bar",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "44 Tib Street, Manchester",
        "postcode": "M4 1LA",
        "lat": 53.4831,
        "lng": -2.2356,
        "category": "food_and_drink",
        "offer_title": "brunch and lunch dishes",
        "discount_pct": 10,
        "typical_spend_pence": 2600,
        "fallback_hours_by_day": {
            "weekday": "09:00-22:00",
            "saturday": "09:00-22:30",
            "sunday": "09:00-21:00",
        },
        "indoor": True,
        "short_blurb": "Independent Tib Street kitchen serving seasonal brunch, bowls, and small plates.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "manchester-home",
        "name": "HOME Manchester",
        "city": "manchester",
        "neighbourhood": "First Street",
        "address": "2 Tony Wilson Place, Manchester",
        "postcode": "M15 4FN",
        "lat": 53.4737,
        "lng": -2.2464,
        "category": "activities",
        "offer_title": "cinema tickets and gallery shop",
        "discount_pct": 10,
        "typical_spend_pence": 1800,
        "fallback_hours_by_day": {
            "weekday": "11:00-22:00",
            "saturday": "11:00-22:00",
            "sunday": "11:00-21:00",
        },
        "indoor": True,
        "short_blurb": "Independent arts centre with cinema screens, contemporary galleries, and theatre.",
        "itinerary_slot": "afternoon",
    },
    {
        "id": "leeds-laynes-espresso",
        "name": "Laynes",
        "city": "leeds",
        "neighbourhood": "City Centre",
        "address": "16 New Station Street, Leeds",
        "postcode": "LS1 5DL",
        "lat": 53.7959,
        "lng": -1.5468,
        "category": "food_and_drink",
        "offer_title": "speciality coffee and pastries",
        "discount_pct": 10,
        "typical_spend_pence": 1100,
        "fallback_hours_by_day": {
            "weekday": "07:30-16:00",
            "saturday": "08:30-16:00",
            "sunday": "09:00-15:30",
        },
        "indoor": True,
        "short_blurb": "Independent coffee roaster and bakery kitchen beside Leeds Station.",
        "itinerary_slot": "morning",
    },
    {
        "id": "leeds-the-plant-point",
        "name": "The Plant Point",
        "city": "leeds",
        "neighbourhood": "Corn Exchange",
        "address": "Leeds Corn Exchange, Call Lane, Leeds",
        "postcode": "LS1 7BR",
        "lat": 53.7966,
        "lng": -1.5403,
        "category": "florists",
        "offer_title": "indoor plants and dried stems",
        "discount_pct": 10,
        "typical_spend_pence": 2500,
        "fallback_hours_by_day": {
            "weekday": "10:00-17:30",
            "saturday": "10:00-17:30",
            "sunday": "10:30-16:30",
        },
        "indoor": True,
        "short_blurb": "Independent botanical studio and florist inside Leeds Corn Exchange.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "leeds-friends-of-ham",
        "name": "Friends of Ham",
        "city": "leeds",
        "neighbourhood": "City Centre",
        "address": "4-8 New Station Street, Leeds",
        "postcode": "LS1 5DL",
        "lat": 53.796,
        "lng": -1.5466,
        "category": "food_and_drink",
        "offer_title": "sharing boards and lunch",
        "discount_pct": 10,
        "typical_spend_pence": 2800,
        "fallback_hours_by_day": {
            "weekday": "12:00-22:00",
            "saturday": "12:00-22:30",
            "sunday": "12:00-20:00",
        },
        "indoor": True,
        "short_blurb": "Independent charcuterie, cheese, and craft drinks kitchen in central Leeds.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "leeds-village-books",
        "name": "Village",
        "city": "leeds",
        "neighbourhood": "Thornton's Arcade",
        "address": "10-12 Thornton's Arcade, Leeds",
        "postcode": "LS1 6LQ",
        "lat": 53.7989,
        "lng": -1.5425,
        "category": "shops",
        "offer_title": "books, zines, and prints",
        "discount_pct": 10,
        "typical_spend_pence": 2000,
        "fallback_hours_by_day": {
            "weekday": "10:30-17:30",
            "saturday": "10:00-17:30",
            "sunday": "11:00-16:30",
        },
        "indoor": True,
        "short_blurb": "Independent art bookshop and gallery inside historic Thornton's Arcade.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "leeds-corn-exchange-makers",
        "name": "Leeds Corn Exchange",
        "city": "leeds",
        "neighbourhood": "Call Lane",
        "address": "Call Lane, Leeds",
        "postcode": "LS1 7BR",
        "lat": 53.7967,
        "lng": -1.5404,
        "category": "activities",
        "offer_title": "weekend maker workshops",
        "discount_pct": 10,
        "typical_spend_pence": 2200,
        "fallback_hours_by_day": {
            "weekday": "10:00-18:00",
            "saturday": "10:00-18:00",
            "sunday": "10:30-16:30",
        },
        "indoor": True,
        "short_blurb": "Victorian domed landmark hosting independent makers, boutiques, and weekend workshops.",
        "itinerary_slot": "afternoon",
    },
    {
        "id": "bristol-primrose-cafe",
        "name": "Primrose Cafe",
        "city": "bristol",
        "neighbourhood": "Clifton Village",
        "address": "1 Boyce's Avenue, Clifton, Bristol",
        "postcode": "BS8 4AA",
        "lat": 51.4557,
        "lng": -2.6164,
        "category": "food_and_drink",
        "offer_title": "morning coffee and bakes",
        "discount_pct": 10,
        "typical_spend_pence": 1300,
        "fallback_hours_by_day": {
            "weekday": "08:30-17:00",
            "saturday": "08:30-17:30",
            "sunday": "09:00-17:00",
        },
        "indoor": True,
        "short_blurb": "Neighbourhood Clifton Village cafe known for homemade cakes and morning coffee.",
        "itinerary_slot": "morning",
    },
    {
        "id": "bristol-floral-design",
        "name": "Bristol Floral Design",
        "city": "bristol",
        "neighbourhood": "Clifton Village",
        "address": "1 Waterloo Street, Clifton, Bristol",
        "postcode": "BS8 4BT",
        "lat": 51.4552,
        "lng": -2.6177,
        "category": "florists",
        "offer_title": "hand-tied bouquets",
        "discount_pct": 10,
        "typical_spend_pence": 3000,
        "fallback_hours_by_day": {
            "weekday": "09:00-17:30",
            "saturday": "09:30-17:00",
            "sunday": "closed",
        },
        "indoor": True,
        "short_blurb": "Independent Clifton florist crafting seasonal bouquets from British growers.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "bristol-heron-books",
        "name": "Heron Books",
        "city": "bristol",
        "neighbourhood": "Clifton Village",
        "address": "7a Regent Street, Clifton, Bristol",
        "postcode": "BS8 4HW",
        "lat": 51.4537,
        "lng": -2.618,
        "category": "shops",
        "offer_title": "fiction and local guides",
        "discount_pct": 10,
        "typical_spend_pence": 1900,
        "fallback_hours_by_day": {
            "weekday": "09:30-17:30",
            "saturday": "09:30-17:30",
            "sunday": "11:00-16:00",
        },
        "indoor": True,
        "short_blurb": "Independent Clifton bookshop with curated fiction, non-fiction, and cards.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "bristol-no1-harbourside",
        "name": "No. 1 Harbourside",
        "city": "bristol",
        "neighbourhood": "Harbourside",
        "address": "1 Canons Road, Harbourside, Bristol",
        "postcode": "BS1 5UH",
        "lat": 51.4513,
        "lng": -2.5988,
        "category": "food_and_drink",
        "offer_title": "seasonal harbourside lunch",
        "discount_pct": 10,
        "typical_spend_pence": 2600,
        "fallback_hours_by_day": {
            "weekday": "11:00-23:00",
            "saturday": "11:00-23:00",
            "sunday": "11:00-22:00",
        },
        "indoor": True,
        "short_blurb": "Independent waterfront kitchen focused on local West Country produce.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "bristol-watershed",
        "name": "Watershed",
        "city": "bristol",
        "neighbourhood": "Harbourside",
        "address": "1 Canons Road, Harbourside, Bristol",
        "postcode": "BS1 5TX",
        "lat": 51.4514,
        "lng": -2.5986,
        "category": "activities",
        "offer_title": "independent film screenings",
        "discount_pct": 10,
        "typical_spend_pence": 1600,
        "fallback_hours_by_day": {
            "weekday": "09:30-22:30",
            "saturday": "10:00-22:30",
            "sunday": "10:00-22:00",
        },
        "indoor": True,
        "short_blurb": "Harbourside independent cinema and cultural venue overlooking the docks.",
        "itinerary_slot": "afternoon",
    },
    {
        "id": "london-algerian-coffee-stores",
        "name": "Algerian Coffee Stores",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "52 Old Compton Street, London",
        "postcode": "W1D 4QE",
        "lat": 51.5129,
        "lng": -0.1319,
        "category": "food_and_drink",
        "offer_title": "coffee beans and espresso",
        "discount_pct": 10,
        "typical_spend_pence": 1400,
        "fallback_hours_by_day": {
            "weekday": "09:00-19:00",
            "saturday": "09:00-19:00",
            "sunday": "10:00-18:00",
        },
        "indoor": True,
        "short_blurb": "Historic independent Soho coffee and tea merchant established in 1887.",
        "itinerary_slot": "morning",
    },
    {
        "id": "london-goode-flowers",
        "name": "Goode Flowers",
        "city": "london",
        "neighbourhood": "Fitzrovia",
        "address": "28 Charlotte Street, London",
        "postcode": "W1T 2NF",
        "lat": 51.5189,
        "lng": -0.135,
        "category": "florists",
        "offer_title": "fresh bouquets",
        "discount_pct": 10,
        "typical_spend_pence": 3200,
        "fallback_hours_by_day": {
            "weekday": "09:30-17:00",
            "saturday": "10:00-17:00",
            "sunday": "closed",
        },
        "indoor": True,
        "short_blurb": "Independent Charlotte Street florist offering seasonal stems and bespoke bouquets.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "london-koya-soho",
        "name": "Koya Soho",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "50 Frith Street, London",
        "postcode": "W1D 4SQ",
        "lat": 51.5136,
        "lng": -0.1318,
        "category": "food_and_drink",
        "offer_title": "handmade udon and small plates",
        "discount_pct": 10,
        "typical_spend_pence": 2400,
        "fallback_hours_by_day": {
            "weekday": "12:00-22:30",
            "saturday": "12:00-22:30",
            "sunday": "12:00-21:30",
        },
        "indoor": True,
        "short_blurb": "Independent Soho noodle bar serving handmade udon and seasonal dashi.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "london-the-common-press",
        "name": "The Common Press",
        "city": "london",
        "neighbourhood": "Shoreditch",
        "address": "118 Bethnal Green Road, London",
        "postcode": "E2 6DG",
        "lat": 51.5245,
        "lng": -0.0725,
        "category": "shops",
        "offer_title": "independent books and gifts",
        "discount_pct": 10,
        "typical_spend_pence": 2000,
        "fallback_hours_by_day": {
            "weekday": "10:00-18:00",
            "saturday": "10:00-18:00",
            "sunday": "11:00-17:00",
        },
        "indoor": True,
        "short_blurb": "Independent East London community bookshop, cafe, and cultural space.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "london-prince-charles-cinema",
        "name": "Prince Charles Cinema",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "7 Leicester Place, London",
        "postcode": "WC2H 7BY",
        "lat": 51.5114,
        "lng": -0.1302,
        "category": "activities",
        "offer_title": "repertory film screenings",
        "discount_pct": 10,
        "typical_spend_pence": 1800,
        "fallback_hours_by_day": {
            "weekday": "12:00-23:00",
            "saturday": "11:30-23:00",
            "sunday": "11:30-22:30",
        },
        "indoor": True,
        "short_blurb": "Independent West End repertory cinema screening classics and new releases.",
        "itinerary_slot": "afternoon",
    },
)
# END SYNCED_REWARDS_MERCHANTS

# Synthetic UK postcode, neighbourhood, and out-of-area geocoding anchors for deterministic tests.
_SYNTHETIC_UK_ANCHORS: tuple[dict[str, Any], ...] = (
    {
        "keys": ("m3 3je", "spinningfields", "spinningfields, manchester"),
        "title": "Spinningfields, Manchester M3 3JE",
        "lat": 53.4801,
        "lng": -2.2512,
        "place_id": "ChIJSynAnchorM33JE",
    },
    {
        "keys": ("m1 1ae", "piccadilly", "piccadilly gardens"),
        "title": "Piccadilly Gardens, Manchester M1 1AE",
        "lat": 53.4809,
        "lng": -2.2374,
        "place_id": "ChIJSynAnchorM11AE",
    },
    {
        "keys": ("northern quarter", "m1 1by", "m4 1dn"),
        "title": "Northern Quarter, Manchester",
        "lat": 53.4824,
        "lng": -2.2356,
        "place_id": "ChIJSynAnchorNQ",
    },
    {
        "keys": ("ec2v 7hn", "guildhall", "bank, london", "city of london"),
        "title": "Guildhall, London EC2V 7HN",
        "lat": 51.5155,
        "lng": -0.0919,
        "place_id": "ChIJSynAnchorEC2V",
    },
    {
        "keys": ("w1d 4ub", "soho", "soho, london"),
        "title": "Soho, London W1D 4UB",
        "lat": 51.5128,
        "lng": -0.1322,
        "place_id": "ChIJSynAnchorW1D",
    },
    {
        "keys": ("shoreditch", "e2 6dg"),
        "title": "Shoreditch, London E2 6DG",
        "lat": 51.5245,
        "lng": -0.0725,
        "place_id": "ChIJSynAnchorE2",
    },
    {
        "keys": ("bs8 4aa", "clifton", "clifton village", "clifton, bristol"),
        "title": "Clifton Village, Bristol BS8 4AA",
        "lat": 51.4557,
        "lng": -2.6164,
        "place_id": "ChIJSynAnchorBS8",
    },
    {
        "keys": ("harbourside", "bs1 5uh"),
        "title": "Harbourside, Bristol BS1 5UH",
        "lat": 51.4513,
        "lng": -2.5988,
        "place_id": "ChIJSynAnchorBS1",
    },
    {
        "keys": ("ls1 5dl", "ls1 7br", "corn exchange", "leeds station"),
        "title": "City Centre, Leeds LS1 5DL",
        "lat": 53.7968,
        "lng": -1.5442,
        "place_id": "ChIJSynAnchorLS1",
    },
    {
        "keys": ("edinburgh", "eh1 1re", "old town, edinburgh"),
        "title": "Old Town, Edinburgh EH1 1RE",
        "lat": 55.9502,
        "lng": -3.1883,
        "place_id": "ChIJSynAnchorEH1",
    },
    {
        "keys": ("cardiff", "cf10 1dd"),
        "title": "Cardiff City Centre CF10 1DD",
        "lat": 51.4816,
        "lng": -3.1791,
        "place_id": "ChIJSynAnchorCF10",
    },
)

_SYNTHETIC_WEATHER_BY_CITY: dict[str, tuple[str, str, int, int]] = {
    "manchester": ("Light showers", "LIGHT_RAIN", 11, 65),
    "leeds": ("Partly cloudy", "PARTLY_CLOUDY", 10, 45),
    "bristol": ("Sunny intervals", "MOSTLY_CLEAR", 13, 20),
    "london": ("Mostly cloudy", "MOSTLY_CLOUDY", 12, 30),
}


def fake_tool_call(
    tool: Tool,
    input: dict[str, Any],
    callback_context: CallbackContext,
) -> dict[str, Any] | None:
    """Deterministic synthetic Google Maps MCP responses for offline tests and FAKE-mode goldens."""
    del callback_context
    op = (tool.name or "").strip().lower()
    payload = input if isinstance(input, dict) else {}
    if op.endswith("search_places"):
        return {"text_output": [_fake_search_places(payload)]}
    if op.endswith("compute_routes"):
        return {"text_output": [_fake_compute_routes(payload)]}
    if op.endswith("lookup_weather"):
        return {"text_output": [_fake_lookup_weather(payload)]}
    return None


def _norm(text: str) -> str:
    """Lowercase alphanumeric normalisation for deterministic query matching."""
    cleaned = "".join(ch if ch.isalnum() or ch == " " else " " for ch in text.lower())
    return " ".join(cleaned.split())


def _haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in metres between two WGS-84 coordinates."""
    r = 6_371_000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = (
        math.sin(dphi / 2.0) * math.sin(dphi / 2.0)
        + math.cos(phi1)
        * math.cos(phi2)
        * math.sin(dlambda / 2.0)
        * math.sin(dlambda / 2.0)
    )
    return r * 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _encode_signed_value(val: int) -> str:
    """Encode a single signed delta integer per Google Encoded Polyline Algorithm."""
    shifted = ~(val << 1) if val < 0 else (val << 1)
    chunks: list[str] = []
    while shifted >= 0x20:
        chunks.append(chr((0x20 | (shifted & 0x1F)) + 63))
        shifted >>= 5
    chunks.append(chr(shifted + 63))
    return "".join(chunks)


def _encode_polyline(points: list[tuple[float, float]]) -> str:
    """Encode (lat, lng) vertices into a valid Google Encoded Polyline string."""
    encoded: list[str] = []
    prev_lat = 0
    prev_lng = 0
    for lat, lng in points:
        lat_e5 = int(round(lat * 1e5))
        lng_e5 = int(round(lng * 1e5))
        encoded.append(_encode_signed_value(lat_e5 - prev_lat))
        encoded.append(_encode_signed_value(lng_e5 - prev_lng))
        prev_lat = lat_e5
        prev_lng = lng_e5
    return "".join(encoded)


def _synthetic_street_polyline(
    o_lat: float, o_lng: float, d_lat: float, d_lng: float
) -> str:
    """Generate a non-straight 4-vertex synthetic street-grid polyline between two coordinates."""
    mid1_lat = o_lat + (d_lat - o_lat) * 0.35 + 0.0004
    mid1_lng = o_lng + (d_lng - o_lng) * 0.25 - 0.0003
    mid2_lat = o_lat + (d_lat - o_lat) * 0.75 - 0.0002
    mid2_lng = o_lng + (d_lng - o_lng) * 0.80 + 0.0003
    return _encode_polyline(
        [(o_lat, o_lng), (mid1_lat, mid1_lng), (mid2_lat, mid2_lng), (d_lat, d_lng)]
    )


def _fake_search_places(payload: dict[str, Any]) -> dict[str, Any]:
    """Synthesize documented Maps MCP PlaceView results for catalogue venues or UK anchors."""
    query = str(payload.get("textQuery") or "").strip()
    norm_q = _norm(query)
    if not norm_q:
        return {"places": [], "summary": "No matching places found."}

    # Ambiguous UK place fixture for testing clarifying-question handling (>50 km apart).
    if "newtown" in norm_q and "powys" not in norm_q and "berkshire" not in norm_q:
        return {
            "places": [
                {
                    "place": "places/ChIJSynAmbig1",
                    "id": "ChIJSynAmbig1",
                    "location": {"latitude": 52.5132, "longitude": -3.3141},
                    "googleMapsLinks": {
                        "placeUrl": "https://www.google.com/maps/place/?q=place_id:ChIJSynAmbig1",
                    },
                    "attribution": {
                        "title": "Newtown, Powys, UK - Google Maps",
                        "url": "https://maps.google.com/?cid=900001",
                    },
                },
                {
                    "place": "places/ChIJSynAmbig2",
                    "id": "ChIJSynAmbig2",
                    "location": {"latitude": 51.3736, "longitude": -1.3292},
                    "googleMapsLinks": {
                        "placeUrl": "https://www.google.com/maps/place/?q=place_id:ChIJSynAmbig2",
                    },
                    "attribution": {
                        "title": "Newtown, Hampshire, UK - Google Maps",
                        "url": "https://maps.google.com/?cid=900002",
                    },
                },
            ],
            "summary": "Newtown, Powys, UK [0] and Newtown, Hampshire, UK [1].",
        }

    # 1. Check participating merchants from synced catalogue first.
    for idx, merchant in enumerate(_REWARDS_MERCHANTS):
        m_name = _norm(str(merchant["name"]))
        m_post = _norm(str(merchant["postcode"]))
        if m_name and m_name in norm_q:
            pid = str(merchant.get("place_id") or f"ChIJSynVenue{idx:04d}")
            lat = float(merchant["lat"])
            lng = float(merchant["lng"])
            hours = merchant["fallback_hours_by_day"]
            return {
                "places": [
                    {
                        "place": f"places/{pid}",
                        "id": pid,
                        "location": {"latitude": lat, "longitude": lng},
                        "googleMapsLinks": {
                            "placeUrl": f"https://www.google.com/maps/place/?q=place_id:{pid}",
                            "directionsUrl": (
                                f"https://www.google.com/maps/dir/?api=1"
                                f"&destination={lat:.4f},{lng:.4f}&destination_place_id={pid}"
                            ),
                        },
                        "attribution": {
                            "title": f"{merchant['name']} - Google Maps",
                            "url": f"https://maps.google.com/?cid={100000 + idx}",
                        },
                    }
                ],
                "summary": (
                    f"{merchant['name']} ({merchant['address']}, {merchant['postcode']}) [0]. "
                    f"Hours: Weekday {hours['weekday']}; Saturday {hours['saturday']}; "
                    f"Sunday {hours['sunday']} [0]."
                ),
            }
        if m_post and m_post == norm_q:
            pid = str(merchant.get("place_id") or f"ChIJSynVenue{idx:04d}")
            return {
                "places": [
                    {
                        "place": f"places/{pid}",
                        "id": pid,
                        "location": {
                            "latitude": float(merchant["lat"]),
                            "longitude": float(merchant["lng"]),
                        },
                        "googleMapsLinks": {
                            "placeUrl": f"https://www.google.com/maps/place/?q=place_id:{pid}",
                        },
                        "attribution": {
                            "title": f"{merchant['postcode']}, {merchant['neighbourhood']} - Google Maps",
                            "url": f"https://maps.google.com/?cid={150000 + idx}",
                        },
                    }
                ],
                "summary": f"{merchant['postcode']}, {merchant['neighbourhood']} [0].",
            }

    # 2. Check synthetic UK postcode / neighbourhood / out-of-area anchors.
    for idx, anchor in enumerate(_SYNTHETIC_UK_ANCHORS):
        for key in anchor["keys"]:
            if _norm(key) in norm_q:
                pid = str(anchor["place_id"])
                return {
                    "places": [
                        {
                            "place": f"places/{pid}",
                            "id": pid,
                            "location": {
                                "latitude": float(anchor["lat"]),
                                "longitude": float(anchor["lng"]),
                            },
                            "googleMapsLinks": {
                                "placeUrl": f"https://www.google.com/maps/place/?q=place_id:{pid}",
                            },
                            "attribution": {
                                "title": f"{anchor['title']} - Google Maps",
                                "url": f"https://maps.google.com/?cid={200000 + idx}",
                            },
                        }
                    ],
                    "summary": f"{anchor['title']} [0].",
                }

    # 3. Check catalogue city display names.
    for idx, (slug, meta) in enumerate(_REWARDS_CITIES.items()):
        if slug in norm_q or _norm(str(meta["display_name"])) in norm_q:
            pid = f"ChIJSynCity{idx:04d}"
            return {
                "places": [
                    {
                        "place": f"places/{pid}",
                        "id": pid,
                        "location": {
                            "latitude": float(meta["center_lat"]),
                            "longitude": float(meta["center_lng"]),
                        },
                        "googleMapsLinks": {
                            "placeUrl": f"https://www.google.com/maps/place/?q=place_id:{pid}",
                        },
                        "attribution": {
                            "title": f"{meta['area_label']} - Google Maps",
                            "url": f"https://maps.google.com/?cid={300000 + idx}",
                        },
                    }
                ],
                "summary": f"{meta['area_label']} [0].",
            }

    return {"places": [], "summary": "No matching places found."}


def _extract_waypoint_coords(waypoint: Any) -> tuple[float, float] | None:
    """Extract (lat, lng) from a compute_routes origin/destination waypoint."""
    if not isinstance(waypoint, dict):
        return None
    ll = waypoint.get("latLng")
    if isinstance(ll, dict):
        lat = ll.get("latitude")
        lng = ll.get("longitude")
        if (
            isinstance(lat, (int, float))
            and not isinstance(lat, bool)
            and isinstance(lng, (int, float))
            and not isinstance(lng, bool)
            and math.isfinite(float(lat))
            and math.isfinite(float(lng))
        ):
            return float(lat), float(lng)
    return None


def _fake_compute_routes(payload: dict[str, Any]) -> dict[str, Any]:
    """Synthesize documented Maps MCP compute_routes output with optional encodedPolyline."""
    origin = _extract_waypoint_coords(payload.get("origin"))
    dest = _extract_waypoint_coords(payload.get("destination"))
    if origin is None or dest is None:
        return {"routes": []}

    o_lat, o_lng = origin
    d_lat, d_lng = dest
    straight = _haversine_meters(o_lat, o_lng, d_lat, d_lng)
    dist_m = max(60, int(round(straight * 1.25)))
    mode = str(payload.get("travelMode") or "WALK").upper()
    if mode == "DRIVE":
        dur_s = max(120, int(round(dist_m / 6.5)) + 90)
    else:
        dur_s = max(60, int(round(dist_m / 1.25)))

    route: dict[str, Any] = {
        "distanceMeters": dist_m,
        "duration": f"{dur_s}s",
        "attribution": {
            "title": "Google Maps Directions",
            "url": (
                f"https://www.google.com/maps/dir/?api=1"
                f"&origin={o_lat:.4f},{o_lng:.4f}&destination={d_lat:.4f},{d_lng:.4f}"
            ),
        },
    }
    if payload.get("includePolyline"):
        route["encodedPolyline"] = _synthetic_street_polyline(o_lat, o_lng, d_lat, d_lng)
    return {"routes": [route]}


def _fake_lookup_weather(payload: dict[str, Any]) -> dict[str, Any]:
    """Synthesize documented Maps MCP lookup_weather output with nested weather.attribution."""
    loc = payload.get("location")
    caps = payload.get("capabilities")
    if not isinstance(loc, dict) or not isinstance(caps, list) or "WEATHER" not in caps:
        return {"status": "error", "error": "Missing location or WEATHER capability."}

    addr = _norm(str(loc.get("address") or ""))
    city_slug = ""
    city_label = "UK"
    for slug, meta in _REWARDS_CITIES.items():
        if slug in addr or _norm(str(meta["display_name"])) in addr:
            city_slug = slug
            city_label = str(meta["display_name"])
            break

    desc, cond_type, temp_c, rain_pct = _SYNTHETIC_WEATHER_BY_CITY.get(
        city_slug, ("Partly cloudy", "PARTLY_CLOUDY", 12, 35)
    )
    return {
        "weather": {
            "weatherCondition": {
                "description": {"text": desc},
                "type": cond_type,
            },
            "maxTemperature": {"degrees": temp_c, "unit": "CELSIUS"},
            "precipitation": {
                "probability": {"percent": rain_pct, "type": "RAIN"}
            },
            "attribution": {
                "title": f"{city_label} Weather - Google",
                "url": f"https://www.google.com/search?q=weather+{city_slug or 'uk'}",
            },
        }
    }
