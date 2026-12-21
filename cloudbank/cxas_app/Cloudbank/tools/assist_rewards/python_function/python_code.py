import json
import logging
import math
from datetime import date, datetime, timedelta
from typing import Any, Literal
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

_MAX_INPUT_CHARS = 80
_MAX_CANDIDATES = 4
_MAX_MAPS_SOURCES = 16
_MIN_POLYLINE_CHARS = 2
_MAX_POLYLINE_CHARS = 1800
_MAX_ROUTE_DISTANCE_METERS = 500_000
_MAX_ROUTE_DURATION_MINUTES = 1_440
_OUT_OF_AREA_METERS = 25_000.0
_PLACE_MATCH_MAX_METERS = 250.0
_AMBIGUOUS_CITY_METERS = 50_000.0
_ITINERARY_SLOTS = ("morning", "late_morning", "lunch", "afternoon")
_CATEGORY_LABELS = {
    "all": "local businesses",
    "food_and_drink": "food and drink spots",
    "florists": "local florists",
    "shops": "independent shops",
    "activities": "local activities",
}
_GENERIC_VENUE_TOKENS = frozenset(
    {
        "the",
        "and",
        "of",
        "at",
        "in",
        "on",
        "uk",
        "ltd",
        "bar",
        "cafe",
        "coffee",
        "shop",
        "books",
        "flowers",
        "london",
        "manchester",
        "leeds",
        "bristol",
    }
)
_GENERIC_STREET_TOKENS = frozenset(
    {
        "street",
        "road",
        "lane",
        "avenue",
        "square",
        "place",
        "court",
        "close",
        "drive",
        "way",
        "row",
        "hill",
        "terrace",
        "gardens",
        "arcade",
        "village",
        "centre",
        "center",
        "north",
        "south",
        "east",
        "west",
        "uk",
    }
)
_NON_UK_GEO_TOKENS = frozenset(
    {
        "ireland",
        "dublin",
        "cork",
        "galway",
        "limerick",
        "france",
        "paris",
        "calais",
        "lille",
        "normandy",
        "brittany",
        "belgium",
        "brussels",
        "netherlands",
        "amsterdam",
        "guernsey",
        "jersey",
        "spain",
        "germany",
    }
)
_UK_GEO_CORROBORATORS = frozenset(
    {
        "uk",
        "england",
        "scotland",
        "wales",
        "edinburgh",
        "cardiff",
        "glasgow",
        "birmingham",
        "liverpool",
        "sheffield",
        "newcastle",
        "belfast",
        "oxford",
        "cambridge",
        "bath",
        "york",
        "brighton",
        "nottingham",
        "manchester",
        "leeds",
        "bristol",
        "london",
    }
)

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


def assist_rewards(
    query_type: Literal[
        "",
        "nearby_offers",
        "weekend_itinerary",
        "merchant_details",
        "source_info",
    ] = "",
    category: Literal[
        "",
        "all",
        "food_and_drink",
        "florists",
        "shops",
        "activities",
    ] = "",
    location_override: str = "",
    travel_mode: Literal["", "walking", "driving"] = "",
    day_preference: Literal["", "today", "saturday", "sunday", "weekend"] = "",
    merchant_name: str = "",
    switch_intent: Literal[
        "",
        "EVERYDAY_BANKING",
        "SAVINGS",
        "MORTGAGES",
        "NAVIGATE_HOME",
        "NAVIGATE_PROFILE",
        "CAPABILITIES",
        "FAREWELL",
    ] = "",
) -> dict:
    """Find nearby local partner offers, plan weekend high street itineraries, or explain offer sources.

    Pass only the arguments spoken by the caller on this turn. Do not speak a
    conversational pacing phrase before calling this tool; call it immediately.

    Args:
        query_type: Rewards request type ("nearby_offers", "weekend_itinerary",
            "merchant_details", or "source_info").
        category: Optional merchant category filter ("all", "food_and_drink",
            "florists", "shops", or "activities").
        location_override: Spoken UK city, neighbourhood, street address, or
            postcode overriding browser or default location.
        travel_mode: Requested travel mode ("walking" or "driving").
        day_preference: Target day spoken by the caller ("today", "saturday",
            "sunday", or "weekend").
        merchant_name: Participating local business name spoken by the caller.
        switch_intent: Cross-product or navigation action ("EVERYDAY_BANKING",
            "SAVINGS", "MORTGAGES", "NAVIGATE_HOME", "NAVIGATE_PROFILE",
            "CAPABILITIES", or "FAREWELL").

    Returns:
        A single-key dict with ``agent_action`` carrying the spoken reply.
    """
    try:
        clean_switch = (switch_intent or "").strip()
        if clean_switch:
            return _handle_switch_intent(clean_switch)

        rewards_st = dict(context.state.get("rewards_state") or {})
        return _dispatch_rewards(
            rewards_st,
            (query_type or "").strip(),
            (category or "").strip(),
            _clean_text_input(location_override),
            (travel_mode or "").strip(),
            (day_preference or "").strip(),
            _clean_text_input(merchant_name),
        )
    except Exception as exc:
        logger.error("assist_rewards failed (%s)", type(exc).__name__)
        return {
            "agent_action": "I am sorry, I ran into a temporary issue checking local rewards. Please try asking again in a moment."
        }


# BEGIN SYNCED_CONTROLLER_COMMON
_PLATFORM_CURRENT_DATE_KEY = "current_date"
_DEFAULT_DEMO_DATE = "2026-11-24"
_DEFAULT_DEMO_YMD = (2026, 11, 24)
_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def _parse_demo_date() -> tuple[int, int, int]:
    """Parse and validate YYYY-MM-DD as a real calendar date in 2000..2100."""
    raw = (
        str(context.state.get("demo_date") or "").strip()
        or str(context.state.get(_PLATFORM_CURRENT_DATE_KEY) or "").strip()
        or _DEFAULT_DEMO_DATE
    )
    parts = raw.split("-")
    if (
        len(parts) == 3
        and len(parts[0]) == 4
        and len(parts[1]) == 2
        and len(parts[2]) == 2
        and all(p.isdigit() for p in parts)
    ):
        year = int(parts[0])
        month = int(parts[1])
        day = int(parts[2])
        if 2000 <= year <= 2100:
            try:
                date(year, month, day)
                return year, month, day
            except ValueError:
                pass
    return _DEFAULT_DEMO_YMD


def _emit_ui_view(payload: dict[str, Any]) -> None:
    """Increment ui_view_state.seq monotonically and attach per-vendor anomaly state on spending views."""
    current = dict(context.state.get("ui_view_state") or {})
    next_seq = int(current.get("seq") or 0) + 1
    updated = dict(payload)
    if updated.get("page") == "spending" and "anomaly_by_vendor" not in updated:
        raw_everyday = context.state.get("everyday_state")
        by_vendor = (
            raw_everyday.get("anomaly_by_vendor")
            if isinstance(raw_everyday, dict)
            else None
        )
        if isinstance(by_vendor, dict) and by_vendor:
            updated["anomaly_by_vendor"] = {
                str(k): str(v)
                for k, v in by_vendor.items()
                if v in ("confirmed", "unrecognised")
            }
    updated["seq"] = next_seq
    context.state["ui_view_state"] = updated


def _format_gbp(amount_pence: int) -> str:
    """Format integer pence as £X,XXX when whole pounds else £X,XXX.XX."""
    sign = "-" if amount_pence < 0 else ""
    pounds, pence = divmod(abs(amount_pence), 100)
    if pence == 0:
        return f"{sign}£{pounds:,}"
    return f"{sign}£{pounds:,}.{pence:02d}"


def _format_bps(rate_bps: int) -> str:
    """Format integer basis points as X.XX%."""
    whole, frac = divmod(abs(rate_bps), 100)
    return f"{whole}.{frac:02d}%"


def _half_up(n: int, d: int) -> int:
    """Exact integer half-up division for n >= 0 and d > 0."""
    return (n * 2 + d) // (2 * d)


def _to_pence(raw: float | int) -> int:
    """Clamp model-supplied pound float to [0, £10M] and convert to integer pence."""
    fx = float(raw or 0.0)
    if not math.isfinite(fx):
        return 0
    clamped = max(0.0, min(fx, 10_000_000.0))
    return int(math.floor(clamped * 100.0 + 0.5))


def _capabilities_message() -> str:
    """Return the shared four-product capabilities summary."""
    return (
        "I can help with everyday banking and spending, your savings pot and goal "
        "projections, your mortgage payments, overpayments, and fixed-rate renewal "
        "options, or local partner rewards and weekend high street plans. "
        "Which area would you like to explore?"
    )


def _farewell_response() -> dict[str, str]:
    """Latch session completion, clear handoff state, and return the closing line."""
    first_name = str(context.state.get("first_name") or "").strip()
    context.state["unclear_count"] = "0"
    context.state["handoff_context"] = {}
    context.state["escalation_reason"] = "CALL_COMPLETED"
    context.state["call_complete"] = "true"
    suffix = f", {first_name}" if first_name else ""
    return {
        "agent_action": f"You are very welcome{suffix}. Have a great rest of your day, and goodbye."
    }


def _shared_navigation_response(intent: str) -> dict[str, str]:
    """Handle NAVIGATE_HOME, NAVIGATE_PROFILE, or CAPABILITIES consistently across hub and spokes."""
    context.state["unclear_count"] = "0"
    if intent == "NAVIGATE_HOME":
        context.state["handoff_context"] = {}
        _emit_ui_view({"page": "home"})
        return {
            "agent_action": "I have opened your Home summary on screen. What would you like to check next?"
        }
    if intent == "NAVIGATE_PROFILE":
        context.state["handoff_context"] = {}
        _emit_ui_view({"page": "profile"})
        return {
            "agent_action": "I have opened your Profile page, where your personal details and card controls live. Let me know what else you would like to look at."
        }
    return {"agent_action": _capabilities_message()}


def _increment_unclear(strike_one_prompt: str) -> dict[str, str] | None:
    """Advance two-strike unclear counter; return Strike 1 prompt or None on Strike 2."""
    strikes = int(context.state.get("unclear_count") or "0")
    if strikes == 0:
        context.state["unclear_count"] = "1"
        return {"agent_action": strike_one_prompt}
    context.state["unclear_count"] = "0"
    context.state["handoff_context"] = {}
    return None


def _unclear_reset_home_response() -> dict[str, str]:
    """Navigate to Home and restate capabilities on Strike 2 without ending the session."""
    _emit_ui_view({"page": "home"})
    return {
        "agent_action": f"I have opened your Home summary on screen. {_capabilities_message()}"
    }
# END SYNCED_CONTROLLER_COMMON


# ---------------------------------------------------------------------------
# Input sanitisation, URL validation, geometry, and calendar helpers
# ---------------------------------------------------------------------------


def _clean_text_input(raw_text: str) -> str:
    """Strip control characters and angle/square brackets and cap free-text length."""
    filtered = "".join(
        ch
        for ch in (raw_text or "")
        if ch >= " " and ch != "\x7f" and ch not in "<>[]"
    )
    return " ".join(filtered.split())[:_MAX_INPUT_CHARS]


def _safe_ui_text(raw_text: str, max_len: int) -> str:
    """Format a safe bounded UI string with no control chars or angle brackets."""
    filtered = "".join(
        ch for ch in (raw_text or "") if ch >= " " and ch != "\x7f" and ch not in "<>"
    )
    return " ".join(filtered.split())[:max_len]


def _norm_tokens(text: str) -> list[str]:
    """Return lowercase alphanumeric tokens from text."""
    cleaned = "".join(ch if ch.isalnum() or ch == " " else " " for ch in text.lower())
    return cleaned.split()


def _as_finite_coord(val: Any, low: float, high: float) -> float | None:
    """Return finite float inside [low, high] (rejecting bool), or None."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    fval = float(val)
    if math.isfinite(fval) and low <= fval <= high:
        return fval
    return None


def _haversine_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in metres between two WGS-84 coordinates."""
    radius = 6_371_000.0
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
    return radius * 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _approx_distance_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    """Return integer haversine metres (minimum 50 m)."""
    return max(50, int(math.floor(_haversine_meters(lat1, lng1, lat2, lng2) + 0.5)))


def _approx_duration_minutes(dist_meters: int, mode_api: str) -> int:
    """Estimate travel duration from straight-line distance when live routing is unavailable."""
    if mode_api == "DRIVE":
        return max(2, int(math.floor(dist_meters / 350.0 + 1.5)))
    return max(1, int(math.floor(dist_meters / 75.0 + 0.5)))


def _is_within_route_bounds(dist_meters: int, duration_minutes: int) -> bool:
    """Return True when distance and duration fit ui_view_state.schema.json bounds."""
    return (
        0 <= dist_meters <= _MAX_ROUTE_DISTANCE_METERS
        and 0 <= duration_minutes <= _MAX_ROUTE_DURATION_MINUTES
    )


def _parse_strict_https_url(raw_url: str) -> tuple[str, str, str] | None:
    """Validate strict lowercase HTTPS URL aligned character-for-character with ui_view_state.schema.json."""
    if not isinstance(raw_url, str) or not (24 <= len(raw_url) <= 512):
        return None
    if not raw_url.startswith("https://"):
        return None
    if any(
        ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() or ch in "<>\\"
        for ch in raw_url
    ):
        return None
    low_raw = raw_url.lower()
    if ".." in raw_url or "%2e" in low_raw:
        return None
    try:
        parsed = urlsplit(raw_url)
    except ValueError:
        return None
    if parsed.scheme != "https" or parsed.username is not None or parsed.password is not None:
        return None
    # Exact lowercase netloc rejects mixed-case hosts, explicit :443 ports, userinfo, and trailing dots.
    netloc = parsed.netloc
    if netloc not in ("maps.google.com", "www.google.com", "maps.app.goo.gl"):
        return None
    # Match schema boundary: reject fragment immediately after host or /maps without '/' or '?'.
    if parsed.fragment and not parsed.query:
        if netloc == "maps.google.com" and not parsed.path:
            return None
        if netloc == "www.google.com" and parsed.path == "/maps":
            return None
    for candidate_path in (parsed.path, unquote(parsed.path)):
        if "\\" in candidate_path or any(seg == ".." for seg in candidate_path.split("/")):
            return None
    return netloc, parsed.path, parsed.query


def _is_valid_maps_attribution_url(raw_url: str) -> bool:
    """Allow exact Google Maps and Google Search attribution HTTPS URLs matching ui_view_state schema."""
    parts = _parse_strict_https_url(raw_url)
    if parts is None:
        return False
    host, path, query = parts
    if host == "maps.google.com":
        return path == "" or path.startswith("/")
    if host == "maps.app.goo.gl":
        return path.startswith("/") and len(path) > 1
    if host == "www.google.com":
        if path == "/maps" or path.startswith("/maps/"):
            return True
        if path == "/search" and bool(query):
            return True
    return False


def _is_valid_google_maps_link(raw_url: str) -> bool:
    """Allow exact Google Maps deep links (never Google Search URLs) for venue buttons."""
    parts = _parse_strict_https_url(raw_url)
    if parts is None:
        return False
    host, path, _ = parts
    if host == "maps.google.com":
        return path == "" or path.startswith("/")
    if host == "maps.app.goo.gl":
        return path.startswith("/") and len(path) > 1
    if host == "www.google.com":
        return path == "/maps" or path.startswith("/maps/")
    return False


def _is_valid_polyline(raw_poly: Any) -> bool:
    """Validate Google encoded polyline charset (ASCII 0x3F..0x7E) and schema length 2..1800."""
    if not isinstance(raw_poly, str) or not (
        _MIN_POLYLINE_CHARS <= len(raw_poly) <= _MAX_POLYLINE_CHARS
    ):
        return False
    return all(0x3F <= ord(ch) <= 0x7E for ch in raw_poly)


def _extract_valid_attribution(attribution: Any, kind: str) -> dict[str, str] | None:
    """Return validated {title, uri, kind} dict or None when attribution is absent/invalid."""
    if not isinstance(attribution, dict):
        return None
    title = _safe_ui_text(str(attribution.get("title") or ""), 120)
    uri = str(attribution.get("url") or "").strip()
    if not title or not _is_valid_maps_attribution_url(uri):
        return None
    return {"title": title, "uri": uri, "kind": kind}


def _add_source(
    sources: list[dict[str, str]],
    seen_uris: set[str],
    entry: dict[str, str] | None,
) -> None:
    """Append a validated Maps attribution source deduplicated by URI up to _MAX_MAPS_SOURCES."""
    if entry is None:
        return
    uri = entry["uri"]
    if uri not in seen_uris and len(sources) < _MAX_MAPS_SOURCES:
        seen_uris.add(uri)
        sources.append(entry)


def _resolve_wall_clock_date() -> date:
    """Resolve current London wall-clock date from platform current_date (never demo_date)."""
    raw = str(context.state.get(_PLATFORM_CURRENT_DATE_KEY) or "").strip()
    parts = raw.split("-")
    if (
        len(parts) == 3
        and len(parts[0]) == 4
        and len(parts[1]) == 2
        and len(parts[2]) == 2
        and all(p.isdigit() for p in parts)
    ):
        year, month, day = int(parts[0]), int(parts[1]), int(parts[2])
        if 2000 <= year <= 2100:
            try:
                return date(year, month, day)
            except ValueError:
                pass
    try:
        return datetime.now(ZoneInfo("Europe/London")).date()
    except Exception:
        return date.today()


def _resolve_target_day(
    day_preference: str, *, for_itinerary: bool
) -> tuple[str, date, str]:
    """Return (day_key, calendar_date, spoken_day_label); explicit 'today' overrides weekend default."""
    today = _resolve_wall_clock_date()
    wd = today.weekday()  # Monday=0 .. Saturday=5, Sunday=6

    if day_preference == "today":
        if wd == 5:
            return "saturday", today, "Saturday"
        if wd == 6:
            return "sunday", today, "Sunday"
        return "weekday", today, "today"
    if day_preference == "saturday":
        return "saturday", today + timedelta(days=(5 - wd) % 7), "Saturday"
    if day_preference == "sunday":
        return "sunday", today + timedelta(days=(6 - wd) % 7), "Sunday"
    if day_preference == "weekend" or for_itinerary:
        if wd == 6:
            return "sunday", today, "Sunday"
        return "saturday", today + timedelta(days=(5 - wd) % 7), "Saturday"

    if wd == 5:
        return "saturday", today, "Saturday"
    if wd == 6:
        return "sunday", today, "Sunday"
    return "weekday", today, "today"


# ---------------------------------------------------------------------------
# Shared MCP request builders and launch-all / resolve-all batch pipeline
# ---------------------------------------------------------------------------


def _build_geocode_request(query: str) -> dict[str, Any]:
    """Build search_places request payload matching live Google Maps MCP tools/list schema."""
    return {
        "textQuery": f"{query}, UK",
        "languageCode": "en-GB",
        "regionCode": "GB",
        "pageSize": 2,
    }


def _build_place_search_request(merchant: dict[str, Any]) -> dict[str, Any]:
    """Build venue search_places request payload matching live Google Maps MCP tools/list schema."""
    return {
        "textQuery": f"{merchant['name']}, {merchant['address']}, {merchant['postcode']}, UK",
        "languageCode": "en-GB",
        "regionCode": "GB",
        "pageSize": 2,
        "locationBias": {
            "circle": {
                "center": {
                    "latitude": float(merchant["lat"]),
                    "longitude": float(merchant["lng"]),
                },
                "radiusMeters": 500.0,
            }
        },
    }


def _build_route_request(
    origin_lat: float,
    origin_lng: float,
    dest_lat: float,
    dest_lng: float,
    mode_api: str,
    include_polyline: bool,
) -> dict[str, Any]:
    """Build compute_routes request payload matching live Google Maps MCP tools/list schema."""
    return {
        "origin": {"latLng": {"latitude": origin_lat, "longitude": origin_lng}},
        "destination": {"latLng": {"latitude": dest_lat, "longitude": dest_lng}},
        "travelMode": mode_api,
        "includePolyline": include_polyline,
    }


def _build_weather_request(city_display: str, target_date: date) -> dict[str, Any]:
    """Build lookup_weather request payload matching live Google Maps MCP tools/list schema."""
    return {
        "location": {"address": f"{city_display}, UK"},
        "capabilities": ["WEATHER"],
        "weatherOptions": {"unitsSystem": "METRIC"},
        "date": {
            "year": target_date.year,
            "month": target_date.month,
            "day": target_date.day,
        },
    }


def _start_mcp_call(op_name: str, payload: dict[str, Any]) -> Any:
    """Launch a Google Maps MCP toolset operation asynchronously via injected async_tools."""
    if op_name == "search_places":
        return async_tools.google_maps_search_places(payload)
    if op_name == "compute_routes":
        return async_tools.google_maps_compute_routes(payload)
    if op_name == "lookup_weather":
        return async_tools.google_maps_lookup_weather(payload)
    raise ValueError(f"Unsupported Maps MCP operation: {op_name}")


def _unwrap_mcp_response(resp: Any) -> tuple[dict[str, Any] | None, bool]:
    """Unwrap live CXAS ExternalResponse or fake dict; return (payload_dict, had_error)."""
    if resp is None:
        return None, True
    if isinstance(resp, dict):
        body: Any = resp
    else:
        if not resp.ok or not resp.text:
            return None, True
        try:
            body = resp.json()
        except Exception:
            return None, True
    if not isinstance(body, dict):
        return None, True
    if body.get("status") == "error" or body.get("isError") is True:
        return None, True

    if isinstance(body.get("structuredContent"), dict):
        body = body["structuredContent"]
    else:
        text_out = body.get("text_output")
        if isinstance(text_out, list) and text_out:
            first = text_out[0]
            if isinstance(first, dict):
                body = first
            elif isinstance(first, str) and first.strip():
                try:
                    parsed = json.loads(first)
                except Exception:
                    return None, True
                if not isinstance(parsed, dict):
                    return None, True
                body = parsed
            else:
                return None, True
        elif isinstance(body.get("content"), list) and body["content"]:
            first_content = body["content"][0]
            if isinstance(first_content, dict) and isinstance(first_content.get("text"), str):
                try:
                    parsed = json.loads(first_content["text"])
                except Exception:
                    return None, True
                if not isinstance(parsed, dict):
                    return None, True
                body = parsed

    if body.get("status") == "error" or body.get("isError") is True:
        return None, True
    return body, False


def _execute_mcp_batch(
    specs: list[tuple[str, str, dict[str, Any]]],
) -> tuple[dict[str, dict[str, Any] | None], int, int]:
    """Launch all MCP futures first, then resolve all; log only safe op and error class names."""
    launched: list[tuple[str, str, Any]] = []
    results: dict[str, dict[str, Any] | None] = {}
    attempted = len(specs)
    failed = 0

    for key, op_name, payload in specs:
        try:
            fut = _start_mcp_call(op_name, payload)
            launched.append((key, op_name, fut))
        except Exception as exc:
            logger.warning("assist_rewards %s launch failed (%s)", op_name, type(exc).__name__)
            failed += 1

    for key, op_name, fut in launched:
        try:
            body, had_err = _unwrap_mcp_response(fut())
        except Exception as exc:
            logger.warning("assist_rewards %s resolve failed (%s)", op_name, type(exc).__name__)
            body, had_err = None, True
        if body is not None:
            results[key] = body
        if had_err:
            failed += 1

    if attempted > 0 and failed == attempted:
        logger.error("assist_rewards: all %d Google Maps MCP calls failed", attempted)
    return results, attempted, failed


# ---------------------------------------------------------------------------
# Strict source-aware parsers (places, hours, routes, weather)
# ---------------------------------------------------------------------------


def _extract_uk_postcodes(text: str) -> set[str]:
    """Find normalised UK postcodes ('m1 1by') in text without regex."""
    tokens = _norm_tokens(text)
    found: set[str] = set()
    for idx in range(len(tokens) - 1):
        outward = tokens[idx]
        inward = tokens[idx + 1]
        if (
            2 <= len(outward) <= 4
            and outward[0].isalpha()
            and any(ch.isdigit() for ch in outward)
            and len(inward) == 3
            and inward[0].isdigit()
            and inward[1].isalpha()
            and inward[2].isalpha()
        ):
            found.add(f"{outward} {inward}")
    return found


def _is_corroborated_uk_place(
    title: str, scoped_summary: str, nearest_dist_m: float
) -> bool:
    """Reject non-UK locations inside the lat/lng rectangle and require positive UK corroboration."""
    combined = f"{title} {scoped_summary}"
    low_combined = combined.lower()
    has_northern_ireland = "northern ireland" in low_combined
    # Strip 'northern ireland' before checking 'ireland' so Belfast, Northern Ireland is not falsely rejected.
    scrubbed_for_non_uk = low_combined.replace("northern ireland", " ")
    if set(_norm_tokens(scrubbed_for_non_uk)) & _NON_UK_GEO_TOKENS:
        return False
    if has_northern_ireland or "united kingdom" in low_combined or "great britain" in low_combined:
        return True
    if nearest_dist_m <= _OUT_OF_AREA_METERS:
        return True
    if set(_norm_tokens(combined)) & _UK_GEO_CORROBORATORS:
        return True
    return bool(_extract_uk_postcodes(combined))


def _street_number_tokens(address: str) -> set[str]:
    """Extract leading building/house number tokens from the first segment of an address."""
    first_part = address.split(",", 1)[0]
    tokens = _norm_tokens(first_part)
    numbers: set[str] = set()
    for tok in tokens[:2]:
        if tok and tok[0].isdigit():
            numbers.add(tok)
    return numbers


def _has_conflicting_street_number(
    combined_tokens: list[str], street_tokens: list[str], expected_numbers: set[str]
) -> bool:
    """Return True when a different street number immediately precedes a matched street token."""
    if not expected_numbers or not street_tokens:
        return False
    street_set = set(street_tokens)
    for idx, tok in enumerate(combined_tokens):
        if tok in street_set and idx > 0:
            prev = combined_tokens[idx - 1]
            if prev and prev[0].isdigit() and prev not in expected_numbers:
                return True
    return False


def _significant_venue_tokens(name: str) -> list[str]:
    """Extract distinguishing lowercase words from a venue name."""
    tokens = _norm_tokens(name)
    filtered = [tok for tok in tokens if len(tok) >= 2 and tok not in _GENERIC_VENUE_TOKENS]
    return filtered if filtered else [tok for tok in tokens if len(tok) >= 2]


def _street_core_tokens(address: str, city_name: str) -> list[str]:
    """Extract distinguishing street tokens from the first segment of a venue address."""
    first_part = address.split(",", 1)[0]
    city_tokens = set(_norm_tokens(city_name))
    tokens = [
        tok
        for tok in _norm_tokens(first_part)
        if len(tok) >= 3
        and not tok.isdigit()
        and tok not in _GENERIC_STREET_TOKENS
        and tok not in city_tokens
    ]
    return tokens


def _citation_indices_in_text(segment: str) -> set[int]:
    """Extract all numeric [N] citation indices appearing inside segment."""
    indices: set[int] = set()
    pos = 0
    while True:
        start = segment.find("[", pos)
        if start == -1:
            break
        end = segment.find("]", start + 1)
        if end == -1:
            break
        inner = segment[start + 1 : end]
        if inner.isdigit() and 1 <= len(inner) <= 2:
            indices.add(int(inner))
        pos = end + 1
    return indices


def _single_citation_segments(summary: str, citation_idx: int) -> list[str]:
    """Return summary sentences citing ONLY [citation_idx] (rejecting mixed multi-venue citations)."""
    if not summary or f"[{citation_idx}]" not in summary:
        return []
    matched: list[str] = []
    for line in summary.splitlines():
        for sentence in line.split(". "):
            cited = _citation_indices_in_text(sentence)
            if cited == {citation_idx}:
                matched.append(sentence)
    return matched


def _strip_citation_brackets(text: str) -> str:
    """Remove [N] citation tags from a clause without regex."""
    out: list[str] = []
    idx = 0
    n = len(text)
    while idx < n:
        if text[idx] == "[":
            end = text.find("]", idx + 1)
            if end != -1 and text[idx + 1 : end].isdigit():
                idx = end + 1
                continue
        out.append(text[idx])
        idx += 1
    return " ".join("".join(out).split())


def _parse_single_clock(token: str) -> str | None:
    """Parse strict 24h ('09:00') or 12h ('9am', '5:30 pm') clock time; reject invalid clocks."""
    raw = " ".join(token.strip().lower().split())
    if not raw:
        return None
    ampm = ""
    if raw.endswith("am") or raw.endswith("pm"):
        ampm = raw[-2:]
        raw = raw[:-2].strip()
    if not raw:
        return None
    if ":" in raw:
        parts = raw.split(":")
        if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit() or len(parts[1]) != 2:
            return None
        hour = int(parts[0])
        minute = int(parts[1])
    elif ampm and raw.isdigit():
        hour = int(raw)
        minute = 0
    else:
        return None
    if not (0 <= minute <= 59):
        return None
    if ampm:
        if not (1 <= hour <= 12):
            return None
        if ampm == "am":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
    elif not (0 <= hour <= 23):
        return None
    return f"{hour:02d}:{minute:02d}"


_DAY_TOKEN_TO_IDX: dict[str, int] = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}


def _clock_meridiem(token: str) -> str:
    """Return explicit trailing 'am' or 'pm' meridiem, or empty string if absent."""
    low = " ".join(token.strip().lower().split())
    if low.endswith("am") or low.endswith("pm"):
        return low[-2:]
    return ""


def _clock_to_minutes(hhmm: str) -> int:
    """Convert normalized 'HH:MM' string into minutes since midnight."""
    h_s, m_s = hhmm.split(":", 1)
    return int(h_s) * 60 + int(m_s)


def _parse_strict_hours_value(raw_val: str) -> tuple[str, str] | None:
    """Parse exact 'closed' or 'HH:MM-HH:MM' / '10AM-5:30PM' / '1:30-6PM' range with zero noise."""
    cleaned = _strip_citation_brackets(raw_val).strip(" .,)")
    if not cleaned:
        return None
    if cleaned.lower() == "closed":
        return "Closed", "closed"
    normalized = cleaned.replace("\u2013", "-").replace(" to ", "-")
    parts = [p.strip() for p in normalized.split("-")]
    if len(parts) != 2:
        return None

    left_mer = _clock_meridiem(parts[0])
    right_mer = _clock_meridiem(parts[1])
    # Reject mixed half-marked ranges where only the left endpoint has AM/PM (e.g. '9AM-5:30').
    if left_mer and not right_mer:
        return None

    end_norm = _parse_single_clock(parts[1])
    if end_norm is None:
        return None

    if not left_mer and right_mer:
        # Resolve unmarked left endpoint strictly in the right endpoint's meridiem first.
        start_norm = _parse_single_clock(f"{parts[0]}{right_mer}")
        if start_norm is None:
            return None
        if _clock_to_minutes(start_norm) >= _clock_to_minutes(end_norm):
            return None
    else:
        start_norm = _parse_single_clock(parts[0])
        if start_norm is None or start_norm == end_norm:
            return None

    return f"{start_norm}-{end_norm}", "verified"


def _expand_day_spec(spec: str) -> tuple[set[int], bool] | None:
    """Expand a strict weekday selector ('Mon-Sat', 'Mon-Wed, Fri-Sat', 'Saturday', 'Weekday')."""
    cleaned = spec.strip()
    if cleaned.startswith("["):
        bracket_end = cleaned.find("]")
        if bracket_end == -1:
            return None
        cleaned = cleaned[bracket_end + 1 :].strip()
    if cleaned.lower().startswith("hours"):
        cleaned = cleaned[5:].lstrip(" :-")
    if not cleaned:
        return None

    days: set[int] = set()
    is_generic_weekday = False
    for raw_part in cleaned.split(","):
        part = raw_part.strip().lower().replace("\u2013", "-")
        if not part:
            return None
        if part in ("weekday", "weekdays"):
            days.update((0, 1, 2, 3, 4))
            is_generic_weekday = True
            continue
        if "-" in part:
            bounds = [b.strip() for b in part.split("-")]
            if (
                len(bounds) != 2
                or bounds[0] not in _DAY_TOKEN_TO_IDX
                or bounds[1] not in _DAY_TOKEN_TO_IDX
            ):
                return None
            cur = _DAY_TOKEN_TO_IDX[bounds[0]]
            end = _DAY_TOKEN_TO_IDX[bounds[1]]
            while True:
                days.add(cur)
                if cur == end:
                    break
                cur = (cur + 1) % 7
            continue
        if part in _DAY_TOKEN_TO_IDX:
            days.add(_DAY_TOKEN_TO_IDX[part])
            continue
        return None
    return (days, is_generic_weekday) if days else None


def _parse_iso_date_strict(raw: str) -> date | None:
    """Parse strict YYYY-MM-DD calendar date without regex."""
    text = raw.strip()
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        return None
    y_s, m_s, d_s = text[:4], text[5:7], text[8:10]
    if not (y_s.isdigit() and m_s.isdigit() and d_s.isdigit()):
        return None
    try:
        return date(int(y_s), int(m_s), int(d_s))
    except ValueError:
        return None


def _is_contact_text(text: str) -> bool:
    """Return True if text contains URL or email markers that must never be parsed as hours."""
    low = text.lower()
    return "@" in low or "http://" in low or "https://" in low


def _split_exception_blocks(text: str) -> tuple[str, list[str]]:
    """Split text on '[Exception]' (case-insensitive) into (before_text, exception_blocks)."""
    marker = "[exception]"
    low = text.lower()
    idx = low.find(marker)
    if idx == -1:
        return text.strip(), []
    before = text[:idx].strip()
    blocks: list[str] = []
    pos = idx + len(marker)
    while True:
        nxt = low.find(marker, pos)
        if nxt == -1:
            tail = text[pos:].strip()
            if tail:
                blocks.append(tail)
            break
        part = text[pos:nxt].strip()
        if part:
            blocks.append(part)
        pos = nxt + len(marker)
    return before, blocks


def _split_primary_and_exceptions(chunk: str) -> tuple[str, list[str]]:
    """Separate primary venue regular hours from [Exception] blocks, skipping sub-departments."""
    normalized = chunk.replace("/[", " / [").replace("/ [", " / [")
    sections = normalized.split(" / [")
    primary_regular, exc_blocks = _split_exception_blocks(sections[0])
    for sec in sections[1:]:
        if sec.lower().startswith("exception]"):
            first_exc, extra_excs = _split_exception_blocks(sec[len("exception]") :])
            if first_exc:
                exc_blocks.append(first_exc)
            exc_blocks.extend(extra_excs)
    return primary_regular, exc_blocks


def _extract_exception_hours(
    exc_blocks: list[str], target_date: date
) -> tuple[str, tuple[str, str] | None]:
    """Return ('absent'|'matched'|'uncertain', parsed_hours) for target_date across [Exception] blocks."""
    target_iso = target_date.isoformat()
    matched_values: set[tuple[str, str]] = set()
    for block in exc_blocks:
        for raw_clause in block.split(";"):
            clause = _strip_citation_brackets(raw_clause).strip()
            if not clause:
                continue
            if ":" not in clause:
                if target_iso in clause:
                    return "uncertain", None
                continue
            date_part, val_part = clause.split(":", 1)
            date_part = date_part.strip()
            matched_date = False
            if " to " in date_part:
                bounds = date_part.split(" to ", 1)
                start_d = _parse_iso_date_strict(bounds[0])
                end_d = _parse_iso_date_strict(bounds[1])
                if start_d is not None and end_d is not None:
                    if start_d <= target_date <= end_d:
                        matched_date = True
                elif target_iso in date_part:
                    return "uncertain", None
            else:
                single_d = _parse_iso_date_strict(date_part)
                if single_d is not None:
                    if single_d == target_date:
                        matched_date = True
                elif target_iso in date_part:
                    return "uncertain", None
            if matched_date:
                parsed = _parse_strict_hours_value(val_part)
                if parsed is None:
                    return "uncertain", None
                matched_values.add(parsed)
    if not matched_values:
        return "absent", None
    if len(matched_values) > 1:
        return "uncertain", None
    return "matched", next(iter(matched_values))


def _trim_parenthetical_tail(chunk: str) -> str:
    """Strip prose trailing an unmatched closing ')' from a Google Maps metadata chunk."""
    depth = 0
    for idx, ch in enumerate(chunk):
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                return chunk[:idx].strip()
            depth -= 1
    return chunk.strip()


def _parse_regular_hours_clause(
    raw_clause: str, target_wd: int
) -> tuple[int, tuple[str, str]] | None:
    """Parse one regular-hours clause and return (specificity_rank, (hours, status)) or None."""
    clause = raw_clause.strip()
    if not clause or _is_contact_text(clause):
        return None
    day_spec_text = ""
    val_text = ""
    colon_idx = clause.find(":")
    if colon_idx > 0 and not clause[colon_idx - 1].isdigit():
        left = clause[:colon_idx]
        right = clause[colon_idx + 1 :]
        if left.strip().lower() == "hours":
            parts_sp = right.strip().split(None, 1)
            if len(parts_sp) == 2:
                day_spec_text, val_text = parts_sp[0], parts_sp[1]
        else:
            day_spec_text, val_text = left, right
    else:
        parts_sp = clause.split(None, 1)
        if len(parts_sp) == 2:
            day_spec_text, val_text = parts_sp[0], parts_sp[1]

    if not day_spec_text or not val_text:
        return None
    expanded = _expand_day_spec(day_spec_text)
    if expanded is None:
        return None
    matched_days, is_generic_weekday = expanded
    if target_wd not in matched_days:
        return None
    parsed = _parse_strict_hours_value(val_text)
    if parsed is None:
        return None
    priority = 0 if len(matched_days) == 1 else (2 if is_generic_weekday else 1)
    return priority, parsed


def _extract_day_hours(
    summary: str,
    citation_idx: int,
    target_date: date,
    fallback_hours: str,
) -> tuple[str, str]:
    """Extract strict day-specific hours and holiday exceptions from single-citation segments."""
    fallback_clean = _safe_ui_text(fallback_hours, 40)
    fallback_status = "closed" if fallback_clean.lower() == "closed" else "unverified"
    segments = _single_citation_segments(summary, citation_idx)
    if not segments:
        return fallback_clean, fallback_status

    for seg in segments:
        low_seg = seg.lower()
        if "permanently closed" in low_seg or "temporarily closed" in low_seg:
            return "Closed", "closed"

    regular_sections: list[str] = []
    exception_blocks: list[str] = []
    for seg in segments:
        for raw_chunk in seg.split("\u00b7"):
            chunk = _trim_parenthetical_tail(raw_chunk)
            if not chunk or _is_contact_text(chunk):
                continue
            regular_part, exc_blocks = _split_primary_and_exceptions(chunk)
            if regular_part:
                regular_sections.append(regular_part)
            exception_blocks.extend(exc_blocks)

    exc_status, exc_value = _extract_exception_hours(exception_blocks, target_date)
    if exc_status == "matched" and exc_value is not None:
        return exc_value
    if exc_status == "uncertain":
        return fallback_clean, fallback_status

    target_wd = target_date.weekday()
    matches_by_priority: dict[int, set[tuple[str, str]]] = {}
    for section in regular_sections:
        for clause in section.split(";"):
            candidate = _parse_regular_hours_clause(clause, target_wd)
            if candidate is None:
                continue
            priority, parsed = candidate
            matches_by_priority.setdefault(priority, set()).add(parsed)

    if matches_by_priority:
        best_values = matches_by_priority[min(matches_by_priority)]
        if len(best_values) == 1:
            return next(iter(best_values))
    return fallback_clean, fallback_status


def _verify_place_match(
    merchant: dict[str, Any],
    body: dict[str, Any] | None,
    target_date: date,
    day_key: str,
) -> dict[str, Any]:
    """Verify PlaceView strictly: pinned place_id if set, else <=250m + name + street/postcode."""
    fallback_hours = _safe_ui_text(str(merchant["fallback_hours_by_day"][day_key]), 40)
    fallback_status = "closed" if fallback_hours.lower() == "closed" else "unverified"
    fallback_result = {
        "hours_text": fallback_hours,
        "hours_status": fallback_status,
        "maps_uri": "",
        "source": None,
    }
    if not isinstance(body, dict):
        return fallback_result

    summary = str(body.get("summary") or "")
    merchant_pid = str(merchant.get("place_id") or "").strip()
    sig_tokens = _significant_venue_tokens(str(merchant["name"]))
    city_name = str(_REWARDS_CITIES[str(merchant["city"])]["display_name"])
    street_tokens = _street_core_tokens(str(merchant["address"]), city_name)
    street_numbers = _street_number_tokens(str(merchant["address"]))
    expected_postcode = " ".join(_norm_tokens(str(merchant["postcode"])))

    matched_candidates: list[dict[str, Any]] = []
    for idx, place in enumerate(body.get("places") or []):
        if not isinstance(place, dict):
            continue
        loc = place.get("location")
        if not isinstance(loc, dict):
            continue
        lat = _as_finite_coord(loc.get("latitude"), -90.0, 90.0)
        lng = _as_finite_coord(loc.get("longitude"), -180.0, 180.0)
        if lat is None or lng is None:
            continue

        # When catalogue pins place_id, require exact match (never accept a conflicting branch ID).
        if merchant_pid:
            if str(place.get("id") or "").strip() != merchant_pid:
                continue
        else:
            dist = _haversine_meters(
                float(merchant["lat"]), float(merchant["lng"]), lat, lng
            )
            if dist > _PLACE_MATCH_MAX_METERS:
                continue
            attr_raw = place.get("attribution")
            attr_title = (
                str(attr_raw.get("title") or "") if isinstance(attr_raw, dict) else ""
            )
            scoped_text = " ".join(_single_citation_segments(summary, idx))
            combined = f"{attr_title} {scoped_text}"
            combined_tokens = _norm_tokens(combined)
            haystack = set(combined_tokens)
            if sig_tokens and not all(tok in haystack for tok in sig_tokens):
                continue
            found_postcodes = _extract_uk_postcodes(combined)
            if found_postcodes and expected_postcode not in found_postcodes:
                continue
            if _has_conflicting_street_number(combined_tokens, street_tokens, street_numbers):
                continue
            has_postcode = expected_postcode in found_postcodes
            has_street = bool(street_tokens) and any(
                st in haystack for st in street_tokens
            )
            if not (has_postcode or has_street):
                continue

        # Require valid Google Maps attribution before surfacing live hours or links.
        valid_source = _extract_valid_attribution(place.get("attribution"), "place")
        if valid_source is None:
            continue

        hours_text, hours_status = _extract_day_hours(
            summary, idx, target_date, fallback_hours
        )
        links = place.get("googleMapsLinks")
        maps_uri = ""
        if isinstance(links, dict):
            for key in ("placeUrl", "directionsUrl"):
                cand = str(links.get(key) or "").strip()
                if _is_valid_google_maps_link(cand):
                    maps_uri = cand
                    break

        candidate_entry = {
            "hours_text": hours_text,
            "hours_status": hours_status,
            "maps_uri": maps_uri,
            "source": valid_source,
        }
        if merchant_pid:
            return candidate_entry
        matched_candidates.append(candidate_entry)

    # For unpinned matches, require a single unambiguous branch; multiple indistinguishable branches fall back.
    if len(matched_candidates) == 1:
        return matched_candidates[0]
    return fallback_result


def _parse_strict_duration_minutes(duration_str: Any) -> int | None:
    """Parse exact Google Routes duration string (e.g. '360s') into minutes >= 1, or None."""
    if not isinstance(duration_str, str) or not duration_str.endswith("s"):
        return None
    try:
        seconds = float(duration_str[:-1])
    except ValueError:
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return max(1, int(math.floor(seconds / 60.0 + 0.5)))


def _parse_route_result(
    body: dict[str, Any] | None,
    fallback_dist_m: int,
    mode_api: str,
    want_polyline: bool,
    route_label: str = "",
) -> dict[str, Any]:
    """Parse published Maps MCP compute_routes; require complete metrics, bounds, and attribution."""
    if isinstance(body, dict):
        routes = body.get("routes")
        if isinstance(routes, list) and routes and isinstance(routes[0], dict):
            route = routes[0]
            valid_source = _extract_valid_attribution(route.get("attribution"), "route")
            raw_dist = route.get("distanceMeters")
            dur_min = _parse_strict_duration_minutes(route.get("duration"))
            if (
                valid_source is not None
                and dur_min is not None
                and isinstance(raw_dist, (int, float))
                and not isinstance(raw_dist, bool)
                and math.isfinite(float(raw_dist))
                and float(raw_dist) >= 0
            ):
                dist_m = int(math.floor(float(raw_dist) + 0.5))
                if _is_within_route_bounds(dist_m, dur_min):
                    poly = ""
                    if want_polyline and _is_valid_polyline(route.get("encodedPolyline")):
                        poly = str(route["encodedPolyline"])
                    raw_title = valid_source["title"]
                    if route_label and (
                        raw_title.startswith("(")
                        or raw_title.lower() == "google maps directions"
                    ):
                        valid_source = {
                            **valid_source,
                            "title": _safe_ui_text(route_label, 120),
                        }
                    return {
                        "distance_meters": dist_m,
                        "duration_minutes": dur_min,
                        "distance_status": "live",
                        "encoded_polyline": poly,
                        "source": valid_source,
                        "within_bounds": True,
                    }

    approx_dur = _approx_duration_minutes(fallback_dist_m, mode_api)
    return {
        "distance_meters": fallback_dist_m,
        "duration_minutes": approx_dur,
        "distance_status": "approximate",
        "encoded_polyline": "",
        "source": None,
        "within_bounds": _is_within_route_bounds(fallback_dist_m, approx_dur),
    }


_PRECIP_TYPE_MAP: dict[str, str] = {
    "RAIN": "rain",
    "LIGHT_RAIN": "rain",
    "HEAVY_RAIN": "rain",
    "SNOW": "snow",
    "SLEET": "sleet",
    "PRECIPITATION_TYPE_HAIL": "hail",
}


def _parse_weather_result(
    body: dict[str, Any] | None,
    day_label: str,
    all_indoor: bool,
) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    """Parse published Maps MCP lookup_weather; require CELSIUS, bounded temp/precip, and attribution."""
    if not isinstance(body, dict):
        return None, None
    weather = body.get("weather")
    if not isinstance(weather, dict):
        return None, None
    valid_source = _extract_valid_attribution(weather.get("attribution"), "weather")
    if valid_source is None:
        return None, None

    cond = weather.get("weatherCondition")
    desc_obj = cond.get("description") if isinstance(cond, dict) else None
    summary = _safe_ui_text(
        str(desc_obj.get("text") or "") if isinstance(desc_obj, dict) else "", 80
    )
    if isinstance(weather.get("temperature"), dict):
        temp_obj = weather["temperature"]
        is_daily_high = False
    elif isinstance(weather.get("maxTemperature"), dict):
        temp_obj = weather["maxTemperature"]
        is_daily_high = True
    else:
        return None, None
    if temp_obj.get("unit") != "CELSIUS":
        return None, None
    raw_temp = temp_obj.get("degrees")
    if isinstance(raw_temp, bool) or not isinstance(raw_temp, (int, float)):
        return None, None
    ftemp = float(raw_temp)
    if not math.isfinite(ftemp) or not (-40.0 <= ftemp <= 60.0):
        return None, None

    precip_obj = weather.get("precipitation")
    prob_obj = precip_obj.get("probability") if isinstance(precip_obj, dict) else None
    if not isinstance(prob_obj, dict) or "percent" not in prob_obj:
        return None, None
    raw_rain = prob_obj.get("percent")
    if isinstance(raw_rain, bool) or not isinstance(raw_rain, (int, float)):
        return None, None
    frain = float(raw_rain)
    if not math.isfinite(frain) or not (0.0 <= frain <= 100.0):
        return None, None
    if not summary:
        return None, None

    raw_ptype = str(prob_obj.get("type") or "").strip().upper()
    precip_type = _PRECIP_TYPE_MAP.get(raw_ptype, "precipitation")
    temp_c = int(math.floor(ftemp + 0.5))
    rain_pct = int(math.floor(frain + 0.5))
    if rain_pct >= 50:
        if precip_type == "rain":
            indoor_hint = (
                "All stops on this route are indoors if showers arrive."
                if all_indoor
                else "Bring an umbrella, as showers are likely."
            )
        elif precip_type in ("snow", "sleet", "hail"):
            indoor_hint = (
                "All stops on this route are indoors if wintry weather arrives."
                if all_indoor
                else "Wrap up warmly, as wintry weather is likely."
            )
        else:
            indoor_hint = (
                "All stops on this route are indoors if wet weather arrives."
                if all_indoor
                else "Bring a waterproof layer, as wet weather is likely."
            )
    else:
        indoor_hint = (
            "Conditions look comfortable for walking between stops."
            if rain_pct <= 30
            else "Pack a light layer for walking between stops."
        )

    return (
        {
            "summary": summary,
            "temp_c": temp_c,
            "rain_chance_pct": rain_pct,
            "precip_type": precip_type,
            "is_daily_high": is_daily_high,
            "date_label": _safe_ui_text(day_label, 40),
            "indoor_hint": _safe_ui_text(indoor_hint, 120),
        },
        valid_source,
    )


# ---------------------------------------------------------------------------
# Catalogue helpers and location resolution
# ---------------------------------------------------------------------------


def _discount_range_text() -> str:
    """Compute dynamic discount range string from active catalogue."""
    pcts = sorted({int(m["discount_pct"]) for m in _REWARDS_MERCHANTS})
    if not pcts:
        return "local"
    if len(pcts) == 1:
        return f"{pcts[0]}%"
    return f"{pcts[0]}% to {pcts[-1]}%"


def _format_offer_phrase(merchant: dict[str, Any]) -> str:
    """Compose dynamic merchant offer wording from discount_pct and offer_title."""
    return f"{int(merchant['discount_pct'])}% off {merchant['offer_title']}"


def _participating_cities_phrase() -> str:
    """Return natural comma-separated participating city names from active catalogue."""
    names = [str(meta["display_name"]) for meta in _REWARDS_CITIES.values()]
    if not names:
        return "our participating UK cities"
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + f", and {names[-1]}"


def _default_city_slug() -> str:
    """Resolve active persona's default city slug from synced catalogue."""
    persona_id = str(context.state.get("persona_id") or "").strip().lower()
    for slug, meta in _REWARDS_CITIES.items():
        if persona_id in (meta.get("default_for_personas") or ()):
            return slug
    return next(iter(_REWARDS_CITIES))


def _nearest_city(lat: float, lng: float) -> tuple[str, float]:
    """Return (city_slug, distance_meters) for the closest participating city."""
    best_slug = next(iter(_REWARDS_CITIES))
    best_dist = float("inf")
    for slug, meta in _REWARDS_CITIES.items():
        dist = _haversine_meters(
            lat, lng, float(meta["center_lat"]), float(meta["center_lng"])
        )
        if dist < best_dist:
            best_dist = dist
            best_slug = slug
    return best_slug, best_dist


def _restore_saved_override_source(saved: dict[str, Any]) -> list[dict[str, str]]:
    """Re-validate persisted geocode attribution carried with a spoken override."""
    raw_src = saved.get("source_attribution")
    if not isinstance(raw_src, dict):
        return []
    title = _safe_ui_text(str(raw_src.get("title") or ""), 120)
    uri = str(raw_src.get("uri") or "").strip()
    if title and _is_valid_maps_attribution_url(uri):
        return [{"title": title, "uri": uri, "kind": "place"}]
    return []


def _resolve_origin(
    clean_override: str, rewards_st: dict[str, Any]
) -> tuple[dict[str, Any] | None, list[dict[str, str]], str]:
    """Resolve active origin: consume reset -> spoken override -> browser -> persona."""
    cust_loc = dict(context.state.get("customer_location") or {})
    # Step 1: Consume any new browser reset token BEFORE applying current turn's spoken override.
    clear_id = str(cust_loc.get("clear_override_id") or "").strip()
    if clear_id and clear_id != str(rewards_st.get("last_cleared_override_id") or ""):
        rewards_st["override_location"] = {}
        rewards_st["last_cleared_override_id"] = clear_id
        context.state["rewards_state"] = rewards_st

    # Step 2: Spoken location override on this turn.
    if clean_override:
        low_override = clean_override.lower()
        for slug, meta in _REWARDS_CITIES.items():
            if low_override == slug or low_override == str(meta["display_name"]).lower():
                origin = {
                    "lat": float(meta["center_lat"]),
                    "lng": float(meta["center_lng"]),
                    "city_slug": slug,
                    "area_label": str(meta["area_label"]),
                    "nearest_dist_m": 0.0,
                    "source": "spoken",
                }
                rewards_st["override_location"] = {
                    "lat": origin["lat"],
                    "lng": origin["lng"],
                    "city_slug": slug,
                    "area_label": origin["area_label"],
                }
                context.state["rewards_state"] = rewards_st
                return origin, [], ""

        batch, _, failed = _execute_mcp_batch(
            [("geo", "search_places", _build_geocode_request(clean_override))]
        )
        geo_body = batch.get("geo")
        if failed or geo_body is None:
            return (
                None,
                [],
                (
                    "I could not look up that location on Google Maps right now. "
                    f"You can try again in a moment, or ask for offers in {_participating_cities_phrase()}."
                ),
            )

        summary = str(geo_body.get("summary") or "")
        uk_candidates: list[tuple[float, float, dict[str, str], str, float]] = []
        for idx, place in enumerate(geo_body.get("places") or []):
            if not isinstance(place, dict):
                continue
            loc = place.get("location")
            if not isinstance(loc, dict):
                continue
            lat = _as_finite_coord(loc.get("latitude"), 49.0, 61.5)
            lng = _as_finite_coord(loc.get("longitude"), -9.0, 2.5)
            if lat is None or lng is None:
                continue
            valid_src = _extract_valid_attribution(place.get("attribution"), "place")
            if valid_src is None:
                continue
            nearest_slug, nearest_dist = _nearest_city(lat, lng)
            scoped = " ".join(_single_citation_segments(summary, idx))
            if not _is_corroborated_uk_place(valid_src["title"], scoped, nearest_dist):
                continue
            uk_candidates.append((lat, lng, valid_src, nearest_slug, nearest_dist))

        if not uk_candidates:
            return (
                None,
                [],
                f"I could not verify {clean_override} in the UK. Could you share a UK postcode, neighbourhood, or city?",
            )
        if len(uk_candidates) >= 2:
            spread = _haversine_meters(
                uk_candidates[0][0],
                uk_candidates[0][1],
                uk_candidates[1][0],
                uk_candidates[1][1],
            )
            if spread > _AMBIGUOUS_CITY_METERS:
                return (
                    None,
                    [],
                    f"There is more than one place matching {clean_override} in the UK. Could you include the city or postcode?",
                )

        lat, lng, geo_source, nearest_slug, nearest_dist = uk_candidates[0]
        city_name = str(_REWARDS_CITIES[nearest_slug]["display_name"])
        if nearest_dist <= _OUT_OF_AREA_METERS and city_name.lower() not in low_override:
            area_label = _safe_ui_text(f"{clean_override}, {city_name}", 120)
        else:
            area_label = _safe_ui_text(clean_override, 120)

        origin = {
            "lat": lat,
            "lng": lng,
            "city_slug": nearest_slug,
            "area_label": area_label,
            "nearest_dist_m": nearest_dist,
            "source": "spoken",
        }
        rewards_st["override_location"] = {
            "lat": lat,
            "lng": lng,
            "city_slug": nearest_slug,
            "area_label": area_label,
            "source_attribution": geo_source,
        }
        context.state["rewards_state"] = rewards_st
        return origin, [geo_source], ""

    # Step 3: Persisted spoken override from an earlier turn (preserving its geocode source).
    saved = rewards_st.get("override_location")
    if isinstance(saved, dict):
        saved_lat = _as_finite_coord(saved.get("lat"), -90.0, 90.0)
        saved_lng = _as_finite_coord(saved.get("lng"), -180.0, 180.0)
        if saved_lat is not None and saved_lng is not None:
            nearest_slug, nearest_dist = _nearest_city(saved_lat, saved_lng)
            return (
                {
                    "lat": saved_lat,
                    "lng": saved_lng,
                    "city_slug": nearest_slug,
                    "area_label": _safe_ui_text(
                        str(
                            saved.get("area_label")
                            or _REWARDS_CITIES[nearest_slug]["area_label"]
                        ),
                        120,
                    ),
                    "nearest_dist_m": nearest_dist,
                    "source": "spoken",
                },
                _restore_saved_override_source(saved),
                "",
            )

    # Step 4: Opt-in browser geolocation from customer_location.
    browser_lat = _as_finite_coord(cust_loc.get("lat"), -90.0, 90.0)
    browser_lng = _as_finite_coord(cust_loc.get("lng"), -180.0, 180.0)
    if browser_lat is not None and browser_lng is not None:
        nearest_slug, nearest_dist = _nearest_city(browser_lat, browser_lng)
        city_name = str(_REWARDS_CITIES[nearest_slug]["display_name"])
        area_label = (
            f"Near your location, {city_name}"
            if nearest_dist <= _OUT_OF_AREA_METERS
            else "Your current location"
        )
        return (
            {
                "lat": browser_lat,
                "lng": browser_lng,
                "city_slug": nearest_slug,
                "area_label": area_label,
                "nearest_dist_m": nearest_dist,
                "source": "browser",
            },
            [],
            "",
        )

    # Step 5: Active persona's default UK city anchor.
    slug = _default_city_slug()
    meta = _REWARDS_CITIES[slug]
    return (
        {
            "lat": float(meta["center_lat"]),
            "lng": float(meta["center_lng"]),
            "city_slug": slug,
            "area_label": str(meta["area_label"]),
            "nearest_dist_m": 0.0,
            "source": "persona",
        },
        [],
        "",
    )


# ---------------------------------------------------------------------------
# Shared UI state builder and speech formatters
# ---------------------------------------------------------------------------


def _build_rewards_ui_payload(
    *,
    view: str,
    category: str,
    city_display: str,
    area_label: str,
    location_source: str,
    mode_api: str,
    merchant_ids: list[str],
    items: dict[str, dict[str, Any]] | None = None,
    legs: list[dict[str, Any]] | None = None,
    weather: dict[str, Any] | None = None,
    sources: list[dict[str, str]] | None = None,
    selected_merchant_id: str = "",
    out_of_area_note: str = "",
) -> dict[str, Any]:
    """Assemble schema-compliant Rewards ui_view_state payload."""
    payload: dict[str, Any] = {
        "page": "rewards",
        "rewards_view": view,
        "rewards_category": category,
        "rewards_city": _safe_ui_text(city_display, 60),
        "rewards_area_label": _safe_ui_text(area_label, 120),
        "rewards_location_source": location_source,
        "rewards_travel_mode": mode_api,
        "rewards_sample_offers": (_REWARDS_CATALOG_MODE == "sample_demo"),
        "rewards_merchant_ids": merchant_ids[:6],
    }
    if selected_merchant_id:
        payload["rewards_selected_merchant_id"] = selected_merchant_id
    if out_of_area_note:
        payload["rewards_out_of_area_note"] = _safe_ui_text(out_of_area_note, 180)
    if items:
        payload["rewards_items"] = items
    if legs is not None:
        payload["rewards_itinerary_legs"] = legs[:5]
    if weather is not None:
        payload["rewards_weather"] = weather
    if sources:
        payload["maps_sources"] = sources[:_MAX_MAPS_SOURCES]
    return payload


def _format_item_entry(
    place_info: dict[str, Any], route_info: dict[str, Any]
) -> dict[str, Any] | None:
    """Build a schema-valid rewards_items entry or None if route metrics exceed schema bounds."""
    if not route_info["within_bounds"]:
        return None
    entry: dict[str, Any] = {
        "distance_meters": route_info["distance_meters"],
        "duration_minutes": route_info["duration_minutes"],
        "distance_status": route_info["distance_status"],
        "hours_text": place_info["hours_text"],
        "hours_status": place_info["hours_status"],
    }
    if place_info["maps_uri"]:
        entry["maps_uri"] = place_info["maps_uri"]
    return entry


def _format_travel_phrase(
    duration_minutes: int, mode_api: str, distance_status: str
) -> str:
    """Format spoken walking or driving time cleanly."""
    verb = "drive" if mode_api == "DRIVE" else "walk"
    prefix = "about a " if distance_status != "live" else "a "
    return f"{prefix}{duration_minutes}-minute {verb}"


def _format_hours_phrase(hours_text: str, hours_status: str, day_label: str = "") -> str:
    """Format spoken hours clearly distinguishing live-verified vs typical/unconfirmed hours."""
    if not day_label:
        day_suffix = ""
    elif day_label == "today":
        day_suffix = " today"
    else:
        day_suffix = f" on {day_label}"
    if hours_status == "closed":
        return f"closed{day_suffix}"
    if hours_status == "verified":
        return f"open {hours_text}{day_suffix}"
    return f"typical hours {hours_text} (unconfirmed)"


def _maps_disclosure(has_sources: bool) -> str:
    """Return concise voice attribution disclosure whenever Google Maps data supported the turn."""
    if not has_sources:
        return ""
    return " This uses Google Maps data; source links are in the Rewards panel."


# ---------------------------------------------------------------------------
# Intent dispatch and focused domain handlers
# ---------------------------------------------------------------------------


def _dispatch_rewards(
    rewards_st: dict[str, Any],
    query: str,
    category: str,
    location_override: str,
    travel_mode: str,
    day_preference: str,
    merchant_name: str,
) -> dict:
    """Resolve slot defaults and dispatch a local rewards request."""
    effective = query
    if not effective:
        if merchant_name:
            effective = "merchant_details"
        elif day_preference in ("saturday", "sunday", "weekend"):
            effective = "weekend_itinerary"
        elif category or location_override or travel_mode:
            effective = "nearby_offers"

    if effective == "source_info":
        context.state["unclear_count"] = "0"
        return _handle_source_info()
    if effective == "nearby_offers":
        context.state["unclear_count"] = "0"
        return _handle_nearby_offers(
            rewards_st, category or "all", location_override, travel_mode, day_preference
        )
    if effective == "weekend_itinerary":
        context.state["unclear_count"] = "0"
        return _handle_weekend_itinerary(
            rewards_st, location_override, travel_mode, day_preference
        )
    if effective == "merchant_details":
        context.state["unclear_count"] = "0"
        return _handle_merchant_details(
            rewards_st, merchant_name, location_override, travel_mode, day_preference
        )
    return _handle_unclear()


def _handle_source_info() -> dict:
    """Explain offer catalogue provenance and Google Maps live enrichment clearly."""
    disc_range = _discount_range_text()
    cities_phrase = _participating_cities_phrase()
    current_ui = dict(context.state.get("ui_view_state") or {})
    if current_ui.get("page") != "rewards":
        default_slug = _default_city_slug()
        city_meta = _REWARDS_CITIES[default_slug]
        _emit_ui_view(
            _build_rewards_ui_payload(
                view="nearby",
                category="all",
                city_display=str(city_meta["display_name"]),
                area_label=str(city_meta["area_label"]),
                location_source="persona",
                mode_api="WALK",
                merchant_ids=[
                    str(m["id"])
                    for m in _REWARDS_MERCHANTS
                    if m["city"] == default_slug
                ][:_MAX_CANDIDATES],
            )
        )

    has_live_sources = bool(
        current_ui.get("page") == "rewards" and current_ui.get("maps_sources")
    )
    maps_links_clause = (
        "Live walking and driving times, opening hours, and weekend weather come from Google Maps, "
        "and you can review the source links in the Rewards panel."
        if has_live_sources
        else (
            "Live walking and driving times, opening hours, and weekend weather come from Google Maps; "
            "when live data is available, source links appear in the Rewards panel."
        )
    )

    if _REWARDS_CATALOG_MODE == "sample_demo":
        return {
            "agent_action": (
                f"These {disc_range} Cloudbank local rewards across {cities_phrase} are demo sample "
                f"partner offers built for this preview. {maps_links_clause}"
            )
        }
    return {
        "agent_action": (
            f"These {disc_range} discounts come from Cloudbank's local partner rewards programme "
            f"across {cities_phrase}. {maps_links_clause}"
        )
    }


def _handle_out_of_area(
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    view: str,
    category: str,
    mode_api: str,
) -> dict:
    """Emit out-of-area Rewards screen and offer nearest participating city."""
    nearest_slug = str(origin["city_slug"])
    nearest_name = str(_REWARDS_CITIES[nearest_slug]["display_name"])
    area_label = str(origin["area_label"])
    note = f"No participating partners near {area_label} yet. Nearest participating city: {nearest_name}."
    _emit_ui_view(
        _build_rewards_ui_payload(
            view=view,
            category=category,
            city_display=nearest_name,
            area_label=area_label,
            location_source=str(origin["source"]),
            mode_api=mode_api,
            merchant_ids=[],
            sources=geo_sources,
            out_of_area_note=note,
        )
    )
    return {
        "agent_action": (
            f"There are no participating Cloudbank local partner offers near {area_label} just yet. "
            f"Current participating cities are {_participating_cities_phrase()}, with {nearest_name} the closest. "
            f"Would you like to explore local offers in {nearest_name} instead?{_maps_disclosure(bool(geo_sources))}"
        )
    }


def _select_nearby_candidates(
    city_slug: str, category: str, day_key: str, o_lat: float, o_lng: float
) -> list[dict[str, Any]]:
    """Rank up to 4 city candidates: catalogue-open first, filling remaining slots with fallback-closed."""
    matching = [
        m
        for m in _REWARDS_MERCHANTS
        if m["city"] == city_slug and (category == "all" or m["category"] == category)
    ]
    open_cands = [
        m
        for m in matching
        if str(m["fallback_hours_by_day"][day_key]).lower() != "closed"
    ]
    closed_cands = [
        m
        for m in matching
        if str(m["fallback_hours_by_day"][day_key]).lower() == "closed"
    ]
    open_cands.sort(
        key=lambda m: _haversine_meters(o_lat, o_lng, float(m["lat"]), float(m["lng"]))
    )
    closed_cands.sort(
        key=lambda m: _haversine_meters(o_lat, o_lng, float(m["lat"]), float(m["lng"]))
    )
    return (open_cands + closed_cands)[:_MAX_CANDIDATES]


def _handle_nearby_offers(
    rewards_st: dict[str, Any],
    category: str,
    location_override: str,
    travel_mode: str,
    day_preference: str,
) -> dict:
    """Find up to 4 open participating venues nearby using the shared async batch pipeline."""
    mode_api = "DRIVE" if travel_mode == "driving" else "WALK"
    origin, geo_sources, err_msg = _resolve_origin(location_override, rewards_st)
    if err_msg or origin is None:
        return {"agent_action": err_msg}
    if float(origin["nearest_dist_m"]) > _OUT_OF_AREA_METERS:
        return _handle_out_of_area(origin, geo_sources, "nearby", category, mode_api)

    day_key, target_date, day_label = _resolve_target_day(
        day_preference, for_itinerary=False
    )
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    selected = _select_nearby_candidates(
        city_slug, category, day_key, float(origin["lat"]), float(origin["lng"])
    )

    if not selected:
        _emit_ui_view(
            _build_rewards_ui_payload(
                view="nearby",
                category=category,
                city_display=str(city_meta["display_name"]),
                area_label=str(origin["area_label"]),
                location_source=str(origin["source"]),
                mode_api=mode_api,
                merchant_ids=[],
                sources=geo_sources,
            )
        )
        cat_label = _CATEGORY_LABELS.get(category, "local businesses")
        return {
            "agent_action": (
                f"There are no participating {cat_label} listed in {city_meta['display_name']} right now. "
                f"Would you like to see all participating categories in the city?{_maps_disclosure(bool(geo_sources))}"
            )
        }

    specs: list[tuple[str, str, dict[str, Any]]] = []
    for m in selected:
        mid = str(m["id"])
        specs.append((f"place:{mid}", "search_places", _build_place_search_request(m)))
        specs.append(
            (
                f"route:{mid}",
                "compute_routes",
                _build_route_request(
                    float(origin["lat"]),
                    float(origin["lng"]),
                    float(m["lat"]),
                    float(m["lng"]),
                    mode_api,
                    False,
                ),
            )
        )
    batch, attempted, failed = _execute_mcp_batch(specs)

    sources: list[dict[str, str]] = list(geo_sources)
    seen_uris = {s["uri"] for s in sources}
    enriched: list[tuple[dict[str, Any], dict[str, Any]]] = []
    closed_names: list[str] = []

    for m in selected:
        mid = str(m["id"])
        p_info = _verify_place_match(m, batch.get(f"place:{mid}"), target_date, day_key)
        # Keep attribution even when a live check confirms the venue is closed.
        _add_source(sources, seen_uris, p_info["source"])
        if p_info["hours_status"] == "closed":
            closed_names.append(str(m["name"]))
            continue

        approx_m = _approx_distance_meters(
            float(origin["lat"]), float(origin["lng"]), float(m["lat"]), float(m["lng"])
        )
        r_info = _parse_route_result(
            batch.get(f"route:{mid}"),
            approx_m,
            mode_api,
            False,
            route_label=f"Directions to {m['name']} - Google Maps",
        )
        _add_source(sources, seen_uris, r_info["source"])
        item_ui = _format_item_entry(p_info, r_info)
        if item_ui is not None:
            enriched.append((m, item_ui))

    enriched.sort(key=lambda pair: pair[1]["distance_meters"])
    full_outage = attempted > 0 and failed == attempted
    partial_outage = 0 < failed < attempted
    _emit_ui_view(
        _build_rewards_ui_payload(
            view="nearby",
            category=category,
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            mode_api=mode_api,
            merchant_ids=[str(m["id"]) for m, _ in enriched],
            items={str(m["id"]): item for m, item in enriched},
            sources=sources,
        )
    )

    if not enriched:
        closed_clause = f" ({', '.join(closed_names[:2])})" if closed_names else ""
        cat_label = _CATEGORY_LABELS.get(category, "participating venues")
        return {
            "agent_action": (
                f"Participating {cat_label} near {origin['area_label']}{closed_clause} are closed on "
                f"{day_label}. Would you like to check Saturday instead, or look at another category?"
                f"{_maps_disclosure(bool(sources))}"
            )
        }

    top_items = enriched[:3]
    all_verified = all(item["hours_status"] == "verified" for _, item in top_items)
    status_verb = "open" if all_verified else "listed"
    highlights = [
        (
            f"- {m['name']} ({m['neighbourhood']}): {_format_offer_phrase(m)}, "
            f"{_format_travel_phrase(int(item['duration_minutes']), mode_api, str(item['distance_status']))}, "
            f"{_format_hours_phrase(str(item['hours_text']), str(item['hours_status']))}."
        )
        for m, item in top_items
    ]
    outage_note = (
        "Live Google Maps times and hours are unavailable right now, so these show approximate distances and typical hours."
        if full_outage
        else (
            "Some live Google Maps details could not be loaded, so approximate times or typical hours are shown where needed."
            if partial_outage
            else ""
        )
    )
    closing_parts = [
        p
        for p in (
            outage_note,
            _maps_disclosure(bool(sources)).strip(),
            "Would you like me to turn these into a weekend walking itinerary?",
        )
        if p
    ]
    return {
        "agent_action": (
            f"Here are your Cloudbank local rewards {status_verb} near {origin['area_label']} for {day_label}:\n"
            f"{chr(10).join(highlights)}\n\n"
            f"{' '.join(closing_parts)}"
        )
    }


def _select_itinerary_stops(city_slug: str, day_key: str) -> list[dict[str, Any]]:
    """Choose up to 4 ordered stops across slots, preferring catalogue-open venues."""
    city_merchants = [m for m in _REWARDS_MERCHANTS if m["city"] == city_slug]
    city_open = [
        m
        for m in city_merchants
        if str(m["fallback_hours_by_day"][day_key]).lower() != "closed"
    ]
    city_closed = [
        m
        for m in city_merchants
        if str(m["fallback_hours_by_day"][day_key]).lower() == "closed"
    ]
    stops: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for slot in _ITINERARY_SLOTS:
        for m in city_open:
            if m["itinerary_slot"] == slot and str(m["id"]) not in used_ids:
                stops.append(m)
                used_ids.add(str(m["id"]))
                break
    for m in city_open:
        if len(stops) >= _MAX_CANDIDATES:
            break
        if str(m["id"]) not in used_ids:
            stops.append(m)
            used_ids.add(str(m["id"]))
    # If all venues in a sparse city look closed in fallback data, still check live Maps within budget.
    if not stops:
        stops = city_closed[:_MAX_CANDIDATES]
    slot_rank = {slot: idx for idx, slot in enumerate(_ITINERARY_SLOTS)}
    stops.sort(key=lambda m: slot_rank.get(str(m.get("itinerary_slot") or ""), 99))
    return stops[:_MAX_CANDIDATES]


def _handle_weekend_itinerary(
    rewards_st: dict[str, Any],
    location_override: str,
    travel_mode: str,
    day_preference: str,
) -> dict:
    """Build an ordered 3-4 stop day-out itinerary with street polylines and weather."""
    mode_api = "DRIVE" if travel_mode == "driving" else "WALK"
    origin, geo_sources, err_msg = _resolve_origin(location_override, rewards_st)
    if err_msg or origin is None:
        return {"agent_action": err_msg}
    if float(origin["nearest_dist_m"]) > _OUT_OF_AREA_METERS:
        return _handle_out_of_area(origin, geo_sources, "itinerary", "all", mode_api)

    day_key, target_date, day_label = _resolve_target_day(
        day_preference, for_itinerary=True
    )
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    stops = _select_itinerary_stops(city_slug, day_key)

    if not stops:
        _emit_ui_view(
            _build_rewards_ui_payload(
                view="itinerary",
                category="all",
                city_display=str(city_meta["display_name"]),
                area_label=str(origin["area_label"]),
                location_source=str(origin["source"]),
                mode_api=mode_api,
                merchant_ids=[],
                sources=geo_sources,
            )
        )
        return {
            "agent_action": (
                f"There are no participating businesses listed in {city_meta['display_name']} right now. "
                f"Would you like to check another city?{_maps_disclosure(bool(geo_sources))}"
            )
        }

    # Build one batch for Hop 2: stop places + arrival route + walking legs + weather.
    specs: list[tuple[str, str, dict[str, Any]]] = [
        (f"place:{m['id']}", "search_places", _build_place_search_request(m))
        for m in stops
    ]
    first_stop = stops[0]
    specs.append(
        (
            "arrival",
            "compute_routes",
            _build_route_request(
                float(origin["lat"]),
                float(origin["lng"]),
                float(first_stop["lat"]),
                float(first_stop["lng"]),
                mode_api,
                False,
            ),
        )
    )
    for idx in range(len(stops) - 1):
        src_m, dst_m = stops[idx], stops[idx + 1]
        specs.append(
            (
                f"leg:{src_m['id']}:{dst_m['id']}",
                "compute_routes",
                _build_route_request(
                    float(src_m["lat"]),
                    float(src_m["lng"]),
                    float(dst_m["lat"]),
                    float(dst_m["lng"]),
                    "WALK",
                    True,
                ),
            )
        )
    specs.append(
        (
            "weather",
            "lookup_weather",
            _build_weather_request(str(city_meta["display_name"]), target_date),
        )
    )
    batch, attempted, failed = _execute_mcp_batch(specs)

    sources: list[dict[str, str]] = list(geo_sources)
    seen_uris = {s["uri"] for s in sources}
    open_stops: list[dict[str, Any]] = []
    skipped_closed: list[str] = []
    place_results: dict[str, dict[str, Any]] = {}

    for m in stops:
        mid = str(m["id"])
        p_info = _verify_place_match(m, batch.get(f"place:{mid}"), target_date, day_key)
        _add_source(sources, seen_uris, p_info["source"])
        if p_info["hours_status"] == "closed":
            skipped_closed.append(str(m["name"]))
            continue
        open_stops.append(m)
        place_results[mid] = p_info

    # Only include arrival route attribution/metrics when stops[0] remained the first open stop.
    first_remained = bool(open_stops) and str(open_stops[0]["id"]) == str(first_stop["id"])
    arr_approx = _approx_distance_meters(
        float(origin["lat"]),
        float(origin["lng"]),
        float(first_stop["lat"]),
        float(first_stop["lng"]),
    )
    arr_info = (
        _parse_route_result(
            batch.get("arrival"),
            arr_approx,
            mode_api,
            False,
            route_label=f"Directions to {first_stop['name']} - Google Maps",
        )
        if first_remained
        else None
    )
    if arr_info is not None:
        _add_source(sources, seen_uris, arr_info["source"])

    itinerary_legs: list[dict[str, Any]] = []
    for idx in range(len(open_stops) - 1):
        src_m, dst_m = open_stops[idx], open_stops[idx + 1]
        leg_key = f"leg:{src_m['id']}:{dst_m['id']}"
        approx_leg = _approx_distance_meters(
            float(src_m["lat"]), float(src_m["lng"]), float(dst_m["lat"]), float(dst_m["lng"])
        )
        leg_info = _parse_route_result(
            batch.get(leg_key) if leg_key in batch else None,
            approx_leg,
            "WALK",
            leg_key in batch,
            route_label=f"Walk: {src_m['name']} to {dst_m['name']} - Google Maps",
        )
        _add_source(sources, seen_uris, leg_info["source"])
        if leg_info["within_bounds"]:
            leg_ui: dict[str, Any] = {
                "from_id": str(src_m["id"]),
                "to_id": str(dst_m["id"]),
                "distance_meters": leg_info["distance_meters"],
                "duration_minutes": leg_info["duration_minutes"],
                "distance_status": leg_info["distance_status"],
            }
            if leg_info["encoded_polyline"]:
                leg_ui["encoded_polyline"] = leg_info["encoded_polyline"]
            itinerary_legs.append(leg_ui)

    all_indoor = bool(open_stops) and all(bool(m["indoor"]) for m in open_stops)
    weather_ui, weather_source = _parse_weather_result(
        batch.get("weather"), day_label, all_indoor
    )
    if weather_ui is not None and open_stops:
        _add_source(sources, seen_uris, weather_source)
    elif not open_stops:
        weather_ui = None

    items_ui: dict[str, dict[str, Any]] = {}
    for idx, m in enumerate(open_stops):
        mid = str(m["id"])
        if idx == 0 and arr_info is not None:
            r_info = arr_info
        else:
            approx_d = _approx_distance_meters(
                float(origin["lat"]),
                float(origin["lng"]),
                float(m["lat"]),
                float(m["lng"]),
            )
            r_info = _parse_route_result(None, approx_d, mode_api, False)
        entry = _format_item_entry(place_results[mid], r_info)
        if entry is not None:
            items_ui[mid] = entry

    full_outage = attempted > 0 and failed == attempted
    partial_outage = 0 < failed < attempted
    _emit_ui_view(
        _build_rewards_ui_payload(
            view="itinerary",
            category="all",
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            mode_api=mode_api,
            merchant_ids=[str(m["id"]) for m in open_stops],
            items=items_ui,
            legs=itinerary_legs,
            weather=weather_ui,
            sources=sources,
        )
    )

    if not open_stops:
        return {
            "agent_action": (
                f"All participating stops in {city_meta['display_name']} appear closed on {day_label}. "
                f"Would you like to check Saturday instead, or look at another city?{_maps_disclosure(bool(sources))}"
            )
        }

    total_saving_pence = sum(
        _half_up(int(m["typical_spend_pence"]) * int(m["discount_pct"]), 100)
        for m in open_stops
    )
    legs_by_pair = {
        (str(leg["from_id"]), str(leg["to_id"])): leg for leg in itinerary_legs
    }
    stop_phrases: list[str] = []
    for idx, m in enumerate(open_stops):
        mid = str(m["id"])
        p_res = place_results[mid]
        hrs_phrase = _format_hours_phrase(
            str(p_res["hours_text"]), str(p_res["hours_status"])
        )
        line = f"- Stop {idx + 1}: {m['name']} ({_format_offer_phrase(m)}, {hrs_phrase})"
        if idx > 0:
            prev_stop = open_stops[idx - 1]
            leg = legs_by_pair.get((str(prev_stop["id"]), mid))
            if leg is not None:
                leg_str = _format_travel_phrase(
                    int(leg["duration_minutes"]), "WALK", str(leg["distance_status"])
                )
                line = f"{line}, {leg_str} from {prev_stop['name']}"
        stop_phrases.append(f"{line}.")

    weather_clause = ""
    if weather_ui is not None:
        deg_unit = "degree Celsius" if weather_ui["temp_c"] in (1, -1) else "degrees Celsius"
        temp_phrase = (
            f"with a high around {weather_ui['temp_c']} {deg_unit}"
            if weather_ui.get("is_daily_high")
            else f"around {weather_ui['temp_c']} {deg_unit}"
        )
        precip_label = str(weather_ui.get("precip_type") or "precipitation")
        weather_clause = (
            f" {day_label} weather is forecast as {weather_ui['summary'].lower()} "
            f"{temp_phrase} ({weather_ui['rain_chance_pct']}% {precip_label} chance). "
            f"{weather_ui['indoor_hint']}"
        )
    skipped_note = (
        f" I skipped {', '.join(skipped_closed)} because it is closed on {day_label}."
        if skipped_closed
        else ""
    )
    sparse_note = (
        f" Only {len(open_stops)} participating {'stop is' if len(open_stops) == 1 else 'stops are'} listed in {city_meta['display_name']} right now."
        if len(open_stops) < 3 and not skipped_closed
        else ""
    )
    outage_note = (
        " Live Google Maps routes, hours, and weather are unavailable right now, so these show approximate walking times and typical hours."
        if full_outage
        else (
            " Some live Google Maps details could not be loaded, so approximate times or typical hours are shown where needed."
            if partial_outage
            else ""
        )
    )
    return {
        "agent_action": (
            f"Here is your local high street plan for {day_label} in {city_meta['display_name']}:\n"
            f"{chr(10).join(stop_phrases)}\n\n"
            f"Across typical spend, you can save around {_format_gbp(total_saving_pence)} in total."
            f"{skipped_note}{weather_clause}{sparse_note}{outage_note}{_maps_disclosure(bool(sources))}"
        )
    }


def _match_merchant_by_name(query_name: str, preferred_city: str) -> dict[str, Any] | None:
    """Match a participating venue by exact normalised name or whole-token sequence."""
    needle = _norm_tokens(query_name)
    if not needle:
        return None
    matches: list[dict[str, Any]] = []
    for m in _REWARDS_MERCHANTS:
        m_tokens = _norm_tokens(str(m["name"]))
        if m_tokens == needle:
            matches.insert(0, m)
        elif len(needle) <= len(m_tokens) and any(
            m_tokens[i : i + len(needle)] == needle
            for i in range(len(m_tokens) - len(needle) + 1)
        ):
            matches.append(m)
    if not matches:
        return None
    for m in matches:
        if m["city"] == preferred_city:
            return m
    return matches[0]


def _handle_merchant_details(
    rewards_st: dict[str, Any],
    merchant_name: str,
    location_override: str,
    travel_mode: str,
    day_preference: str,
) -> dict:
    """Return offer, address, hours, and bounded route for one participating merchant."""
    mode_api = "DRIVE" if travel_mode == "driving" else "WALK"
    origin, geo_sources, err_msg = _resolve_origin(location_override, rewards_st)
    if err_msg or origin is None:
        return {"agent_action": err_msg}

    preferred_city = str(origin["city_slug"])
    merchant = _match_merchant_by_name(merchant_name, preferred_city)
    if merchant is None:
        city_meta = _REWARDS_CITIES[preferred_city]
        city_merchants = [m for m in _REWARDS_MERCHANTS if m["city"] == preferred_city]
        sample_names = ", ".join(str(m["name"]) for m in city_merchants[:_MAX_CANDIDATES])
        is_origin_out = float(origin["nearest_dist_m"]) > _OUT_OF_AREA_METERS
        note = (
            f"No participating partners near {origin['area_label']} yet. Nearest participating city: {city_meta['display_name']}."
            if is_origin_out
            else ""
        )
        _emit_ui_view(
            _build_rewards_ui_payload(
                view="nearby",
                category="all",
                city_display=str(city_meta["display_name"]),
                area_label=str(origin["area_label"]),
                location_source=str(origin["source"]),
                mode_api=mode_api,
                merchant_ids=[] if is_origin_out else [str(m["id"]) for m in city_merchants[:_MAX_CANDIDATES]],
                sources=geo_sources,
                out_of_area_note=note,
            )
        )
        if is_origin_out:
            detail_tail = (
                f" There are no participating partners near {origin['area_label']} yet. "
                f"The nearest participating city is {city_meta['display_name']}."
            )
        elif sample_names:
            detail_tail = (
                f" Participating venues in {city_meta['display_name']} include {sample_names}."
            )
        else:
            detail_tail = ""
        return {
            "agent_action": (
                f"I do not have a participating Cloudbank local offer listed for {merchant_name or 'that venue'}."
                f"{detail_tail}"
                f"{_maps_disclosure(bool(geo_sources))}"
            )
        }

    day_key, target_date, day_label = _resolve_target_day(
        day_preference, for_itinerary=False
    )
    mid = str(merchant["id"])
    city_meta = _REWARDS_CITIES[str(merchant["city"])]
    dist_from_origin = _haversine_meters(
        float(origin["lat"]),
        float(origin["lng"]),
        float(merchant["lat"]),
        float(merchant["lng"]),
    )
    is_distant = dist_from_origin > _OUT_OF_AREA_METERS

    specs: list[tuple[str, str, dict[str, Any]]] = [
        ("place", "search_places", _build_place_search_request(merchant))
    ]
    if not is_distant:
        specs.append(
            (
                "route",
                "compute_routes",
                _build_route_request(
                    float(origin["lat"]),
                    float(origin["lng"]),
                    float(merchant["lat"]),
                    float(merchant["lng"]),
                    mode_api,
                    False,
                ),
            )
        )
    batch, attempted, failed = _execute_mcp_batch(specs)

    sources: list[dict[str, str]] = list(geo_sources)
    seen_uris = {s["uri"] for s in sources}
    p_info = _verify_place_match(merchant, batch.get("place"), target_date, day_key)
    _add_source(sources, seen_uris, p_info["source"])

    items_ui: dict[str, dict[str, Any]] = {}
    travel_clause = ""
    out_of_area_note = ""
    if is_distant:
        out_of_area_note = (
            f"{merchant['name']} is in {city_meta['display_name']}, outside {origin['area_label']}."
        )
        travel_clause = f"is in {city_meta['display_name']} (outside {origin['area_label']})"
    else:
        approx_m = _approx_distance_meters(
            float(origin["lat"]),
            float(origin["lng"]),
            float(merchant["lat"]),
            float(merchant["lng"]),
        )
        r_info = _parse_route_result(
            batch.get("route"),
            approx_m,
            mode_api,
            False,
            route_label=f"Directions to {merchant['name']} - Google Maps",
        )
        _add_source(sources, seen_uris, r_info["source"])
        entry = _format_item_entry(p_info, r_info)
        if entry is not None:
            items_ui[mid] = entry
            travel_clause = (
                f"is {_format_travel_phrase(int(entry['duration_minutes']), mode_api, str(entry['distance_status']))} "
                f"from {origin['area_label']}"
            )
        else:
            travel_clause = f"is in {city_meta['display_name']}"

    full_outage = attempted > 0 and failed == attempted
    _emit_ui_view(
        _build_rewards_ui_payload(
            view="nearby",
            category=str(merchant["category"]),
            city_display=str(city_meta["display_name"]),
            area_label=str(city_meta["area_label"] if is_distant else origin["area_label"]),
            location_source=str(origin["source"]),
            mode_api=mode_api,
            merchant_ids=[mid],
            items=items_ui or None,
            sources=sources,
            selected_merchant_id=mid,
            out_of_area_note=out_of_area_note,
        )
    )

    hours_clause = _format_hours_phrase(
        str(p_info["hours_text"]), str(p_info["hours_status"]), day_label
    )
    hours_sentence = (
        f"It is {hours_clause}."
        if p_info["hours_status"] in ("verified", "closed")
        else f"{hours_clause[0].upper()}{hours_clause[1:]}."
    )
    outage_note = (
        (
            " Live Google Maps details are unavailable right now, so typical hours are shown."
            if is_distant
            else " Live Google Maps details are unavailable right now, so approximate times and typical hours are shown."
        )
        if full_outage
        else ""
    )
    return {
        "agent_action": (
            f"{merchant['name']} at {merchant['address']} ({merchant['postcode']}) offers "
            f"{_format_offer_phrase(merchant)} with Cloudbank. It {travel_clause}. "
            f"{hours_sentence}{outage_note}{_maps_disclosure(bool(sources))}"
        )
    }


def _handle_switch_intent(switch_intent: str) -> dict:
    """Handle local navigation, capabilities, farewell, or cross-spoke pivots."""
    if switch_intent == "FAREWELL":
        context.state["rewards_state"] = {}
        return _farewell_response()

    if switch_intent in ("NAVIGATE_HOME", "NAVIGATE_PROFILE", "CAPABILITIES"):
        return _shared_navigation_response(switch_intent)

    if switch_intent in ("EVERYDAY_BANKING", "SAVINGS", "MORTGAGES"):
        targets = {
            "EVERYDAY_BANKING": (
                "everyday_banking_agent",
                "everyday banking and spending",
            ),
            "SAVINGS": ("savings_agent", "savings projections"),
            "MORTGAGES": ("mortgage_agent", "mortgage options"),
        }
        target, label = targets[switch_intent]
        if int(context.state.get("pass_count") or "0") > 4:
            return {
                "agent_action": f"Sure, tell me what you would like to check on your {label}."
            }
        context.state["unclear_count"] = "0"
        context.state["handoff_context"] = {}
        context.state["target_agent"] = target
        return {"agent_action": f"Customer wants to explore {label}."}

    return _handle_unclear()


def _handle_unclear() -> dict:
    """Two-strike non-terminating unclear input ladder."""
    strike_one = _increment_unclear(
        "Sorry, I did not quite catch that. Would you like help with local rewards, everyday banking, savings, or your mortgage?"
    )
    if strike_one is not None:
        return strike_one
    return _unclear_reset_home_response()
