import logging
from typing import Literal

logger = logging.getLogger(__name__)


_MAX_INPUT_CHARS = 80


_MAX_NEARBY_CANDIDATES = 6


_MAX_ITINERARY_STOPS = 4


_MAX_MAPS_SOURCES = 16


_MAX_POLYLINE_CHARS = 1800


_MAX_POLYLINE_TARGET_CHARS = 500


_MAX_ROUTE_DISTANCE_METERS = 500_000


_MAX_ROUTE_DURATION_MINUTES = 1_440


_OUT_OF_AREA_METERS = 25_000.0


_MAX_WALKABLE_METERS = 2_600


_PLACE_MATCH_MAX_METERS = 250.0


_AMBIGUOUS_CITY_METERS = 50_000.0


_ITINERARY_ROLES: tuple[str, ...] = (
    "morning",
    "late_morning",
    "lunch",
    "afternoon",
    "dinner",
)


_ITINERARY_ROLE_LABELS: dict[str, str] = {
    "morning": "Morning",
    "late_morning": "Late morning",
    "lunch": "Lunch",
    "afternoon": "Afternoon",
    "dinner": "Dinner",
}


_FOOD_CATEGORIES = frozenset({"coffee_and_bakery", "dining", "food_markets"})


_NON_FOOD_CATEGORIES = frozenset({"shops", "florists", "wellness", "activities"})


_HEAVY_FOOD_CATEGORIES = frozenset({"dining", "food_markets"})


_MAX_SLOT_CANDIDATES = 6


_CANONICAL_CATEGORIES: tuple[str, ...] = (
    "coffee_and_bakery",
    "dining",
    "food_markets",
    "shops",
    "florists",
    "wellness",
    "activities",
)


_CATEGORY_DISPLAY_NAMES: dict[str, str] = {
    "coffee_and_bakery": "Cafes & Bakeries",
    "dining": "Restaurants & Pubs",
    "food_markets": "Delis & Grocers",
    "shops": "Independent Shops",
    "florists": "Florists & Plants",
    "wellness": "Wellness & Fitness",
    "activities": "Arts & Activities",
}


_CATEGORY_SPOKEN_NAMES: dict[str, str] = {
    "coffee_and_bakery": "cafes and bakeries",
    "dining": "restaurants and pubs",
    "food_markets": "delis and grocers",
    "shops": "independent shops",
    "florists": "florists and plants",
    "wellness": "wellness and fitness",
    "activities": "arts and activities",
}


_LEGACY_CATEGORY_MAP: dict[str, tuple[str, ...]] = {
    "food_and_drink": ("coffee_and_bakery", "dining"),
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


def assist_rewards(
    query_type: Literal[
        "",
        "nearby_offers",
        "weekend_itinerary",
        "add_itinerary_stop",
        "merchant_details",
        "source_info",
    ] = "",
    categories: str = "",
    location_override: str = "",
    location_confirmed: Literal["", "yes", "no"] = "",
    travel_mode: Literal["", "walking", "driving"] = "",
    day_preference: Literal["", "today", "saturday", "sunday", "weekend"] = "",
    day_parts: str = "",
    stop_count: Literal["", "2", "3", "4"] = "",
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
    """Find nearby local partner offers, plan walking high street itineraries, or explain offer sources.

    Pass only the arguments spoken by the caller on this turn. In voice mode only,
    you may speak one brief, varied conversational pacing phrase before slow live
    Google Maps lookups (when ``query_type`` is ``"nearby_offers"``,
    ``"weekend_itinerary"``, ``"add_itinerary_stop"``, or ``"merchant_details"``).
    Keep pre-call speech silent on ``query_type="source_info"``, ``switch_intent``,
    area/category confirmation turns, and all text-mode turns.

    Args:
        query_type: Rewards request type ("nearby_offers", "weekend_itinerary",
            "add_itinerary_stop", "merchant_details", or "source_info"). Use
            "add_itinerary_stop" to add a nearby, named, meal, or between-meal
            stop onto an active walking itinerary while keeping existing stops
            intact, or "weekend_itinerary" to start or replace an itinerary.
        categories: Comma-separated category slugs ("coffee_and_bakery", "dining",
            "food_markets", "shops", "florists", "wellness", "activities") or
            "all" / "mix".
        location_override: Spoken UK city, neighbourhood, street address, or
            postcode overriding browser or default location.
        location_confirmed: Explicit confirmation ("yes" or "no") when asked to
            confirm the suggested local area, or when accepting (without naming
            a category) or declining an itinerary-extension suggestion.
        travel_mode: Requested travel mode ("walking" or "driving").
        day_preference: Target day spoken by the caller ("today", "saturday",
            "sunday", or "weekend"); defaults to today when omitted.
        day_parts: Comma-separated meal or time-of-day parts requested for an
            itinerary ("morning", "late_morning", "lunch", "afternoon",
            "dinner"), such as "lunch,dinner" or "lunch,afternoon,afternoon,dinner"
            for multiple stops between meals. Pair with
            query_type="add_itinerary_stop" when adding a meal or between-meal
            stop to an active itinerary, or query_type="weekend_itinerary" to
            start or replace a plan.
        stop_count: Desired total number of itinerary stops ("2", "3", or "4");
            pass "4" when the caller asks for multiple stops in between meals or
            a full 4-stop walk, or omit for automatic pacing.
        merchant_name: Participating local business name spoken by the caller
            (for "merchant_details" or "add_itinerary_stop").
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
            _clean_text_input(categories),
            _clean_text_input(location_override),
            (location_confirmed or "").strip(),
            (travel_mode or "").strip(),
            (day_preference or "").strip(),
            _clean_text_input(day_parts),
            (stop_count or "").strip(),
            _clean_text_input(merchant_name),
        )
    except Exception as exc:
        file_name, line_no = _deepest_traceback_location(exc)
        logger.error(
            "assist_rewards failed (%s at %s:%d)",
            type(exc).__name__,
            file_name,
            line_no,
        )
        return {
            "agent_action": "I'm sorry, I ran into a temporary issue checking local rewards. Please try asking again in a moment."
        }


_ALLOWED_MCP_ERROR_CODES = frozenset(
    {
        "CANCELLED",
        "UNKNOWN",
        "INVALID_ARGUMENT",
        "DEADLINE_EXCEEDED",
        "NOT_FOUND",
        "ALREADY_EXISTS",
        "PERMISSION_DENIED",
        "RESOURCE_EXHAUSTED",
        "FAILED_PRECONDITION",
        "ABORTED",
        "OUT_OF_RANGE",
        "UNIMPLEMENTED",
        "INTERNAL",
        "UNAVAILABLE",
        "DATA_LOSS",
        "UNAUTHENTICATED",
        "BAD_REQUEST",
        "UNAUTHORIZED",
        "FORBIDDEN",
        "TOO_MANY_REQUESTS",
        "SERVICE_UNAVAILABLE",
        "GATEWAY_TIMEOUT",
        "TIMEOUT",
    }
)


_PRECIP_TYPE_MAP: dict[str, str] = {
    "RAIN": "rain",
    "LIGHT_RAIN": "rain",
    "HEAVY_RAIN": "rain",
    "SNOW": "snow",
    "SLEET": "sleet",
    "PRECIPITATION_TYPE_HAIL": "hail",
}
