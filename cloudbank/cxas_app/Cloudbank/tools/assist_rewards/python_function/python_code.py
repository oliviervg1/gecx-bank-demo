import json
import logging
import math
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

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
        "category": "coffee_and_bakery",
        "reward_type": "free_perk",
        "reward_badge": "Free doughnut",
        "estimated_saving_pence": 380,
        "offer_title": "with any speciality coffee",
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
        "id": "manchester-pollen-bakery",
        "name": "Pollen Bakery",
        "city": "manchester",
        "neighbourhood": "Ancoats",
        "address": "8 New Union Street, Manchester",
        "postcode": "M4 6FQ",
        "lat": 53.4838,
        "lng": -2.2247,
        "category": "coffee_and_bakery",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "viennoiserie and sourdough bakes",
        "typical_spend_pence": 1400,
        "fallback_hours_by_day": {
            "weekday": "08:00-16:00",
            "saturday": "08:30-16:00",
            "sunday": "08:30-16:00",
        },
        "indoor": True,
        "short_blurb": "Independent Ancoats sourdough bakery and viennoiserie kitchen overlooking New Islington Marina.",
        "itinerary_slot": "morning",
    },
    {
        "id": "manchester-foundation-coffee",
        "name": "Foundation Coffee House",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "Sevendale House, Lever Street, Manchester",
        "postcode": "M1 1JB",
        "lat": 53.4825,
        "lng": -2.2345,
        "category": "coffee_and_bakery",
        "reward_type": "cashback",
        "discount_pct": 12,
        "offer_title": "artisan coffee and breakfast bowls",
        "typical_spend_pence": 1300,
        "fallback_hours_by_day": {
            "weekday": "07:30-18:00",
            "saturday": "08:30-18:00",
            "sunday": "09:00-17:30",
        },
        "indoor": True,
        "short_blurb": "Spacious Northern Quarter independent coffee house serving seasonal roasts and brunch.",
        "itinerary_slot": "morning",
    },
    {
        "id": "manchester-evelyns-cafe-bar",
        "name": "Evelyn's Cafe Bar",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "44 Tib Street, Manchester",
        "postcode": "M4 1LA",
        "lat": 53.4829,
        "lng": -2.2357,
        "category": "dining",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "brunch and lunch dishes",
        "typical_spend_pence": 2800,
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
        "id": "manchester-bundobust",
        "name": "Bundobust Manchester",
        "city": "manchester",
        "neighbourhood": "Piccadilly",
        "address": "61 Piccadilly, Manchester",
        "postcode": "M1 2AG",
        "lat": 53.4809,
        "lng": -2.2346,
        "category": "dining",
        "reward_type": "fixed_off",
        "discount_pence": 500,
        "min_spend_pence": 2500,
        "offer_title": "Indian street food and craft beer",
        "typical_spend_pence": 3000,
        "fallback_hours_by_day": {
            "weekday": "12:00-22:00",
            "saturday": "12:00-22:30",
            "sunday": "12:00-21:00",
        },
        "indoor": True,
        "short_blurb": "Independent vegetarian Indian street food canteen and craft beer taproom near Piccadilly.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "manchester-rudys-ancoats",
        "name": "Rudy's Pizza Napoletana",
        "city": "manchester",
        "neighbourhood": "Ancoats",
        "address": "9 Cotton Street, Manchester",
        "postcode": "M4 5BF",
        "lat": 53.4841,
        "lng": -2.2293,
        "category": "dining",
        "reward_type": "cashback",
        "discount_pct": 10,
        "offer_title": "Neapolitan pizza and sides",
        "typical_spend_pence": 2600,
        "fallback_hours_by_day": {
            "weekday": "12:00-22:00",
            "saturday": "12:00-22:30",
            "sunday": "12:00-21:30",
        },
        "indoor": True,
        "short_blurb": "Neighbourhood pizzeria in Cutting Room Square making slow-fermented Neapolitan dough daily.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "manchester-mackie-mayor",
        "name": "Mackie Mayor",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "1 Eagle Street, Manchester",
        "postcode": "M4 5BU",
        "lat": 53.4855,
        "lng": -2.2349,
        "category": "food_markets",
        "reward_type": "fixed_off",
        "discount_pence": 400,
        "min_spend_pence": 2000,
        "offer_title": "independent food hall kitchens",
        "typical_spend_pence": 2600,
        "fallback_hours_by_day": {
            "weekday": "09:00-22:00",
            "saturday": "09:00-22:00",
            "sunday": "09:00-18:00",
        },
        "indoor": True,
        "short_blurb": "Restored Victorian market hall bringing together independent kitchens, bakeries, and wine bars.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "manchester-ancoats-general-store",
        "name": "Ancoats General Store",
        "city": "manchester",
        "neighbourhood": "Ancoats",
        "address": "57 Great Ancoats Street, Manchester",
        "postcode": "M4 5AB",
        "lat": 53.4835,
        "lng": -2.2309,
        "category": "food_markets",
        "reward_type": "percentage_off",
        "discount_pct": 10,
        "offer_title": "local deli provisions and craft drinks",
        "typical_spend_pence": 2200,
        "fallback_hours_by_day": {
            "weekday": "07:30-21:30",
            "saturday": "08:00-21:30",
            "sunday": "08:30-20:00",
        },
        "indoor": True,
        "short_blurb": "Independent neighbourhood grocer, bakery counter, and refill pantry in Ancoats.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "manchester-unitom",
        "name": "UNITOM",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "1a Stevenson Square, Manchester",
        "postcode": "M1 1DN",
        "lat": 53.4829,
        "lng": -2.2339,
        "category": "shops",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "design books and prints",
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
        "id": "manchester-piccadilly-records",
        "name": "Piccadilly Records",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "53 Oldham Street, Manchester",
        "postcode": "M1 1JR",
        "lat": 53.4829,
        "lng": -2.2357,
        "category": "shops",
        "reward_type": "fixed_off",
        "discount_pence": 500,
        "min_spend_pence": 3000,
        "offer_title": "vinyl records and independent releases",
        "typical_spend_pence": 3200,
        "fallback_hours_by_day": {
            "weekday": "10:00-18:00",
            "saturday": "10:00-18:00",
            "sunday": "11:00-17:00",
        },
        "indoor": True,
        "short_blurb": "Landmark independent Manchester record shop curating vinyl, CDs, and local music.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "manchester-frog-flowers",
        "name": "Frog Flowers",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "51 Turner Street, Manchester",
        "postcode": "M4 1DN",
        "lat": 53.4835,
        "lng": -2.2367,
        "category": "florists",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "seasonal bouquets and plants",
        "typical_spend_pence": 3000,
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
        "id": "manchester-flourish-florist",
        "name": "Flourish Manchester",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "68 Oldham Street, Manchester",
        "postcode": "M4 1LE",
        "lat": 53.4834,
        "lng": -2.2341,
        "category": "florists",
        "reward_type": "free_perk",
        "reward_badge": "Free mini plant",
        "estimated_saving_pence": 600,
        "offer_title": "with seasonal cut-stem orders",
        "typical_spend_pence": 2800,
        "fallback_hours_by_day": {
            "weekday": "10:00-17:30",
            "saturday": "10:00-17:30",
            "sunday": "11:00-16:00",
        },
        "indoor": True,
        "short_blurb": "Independent botanical studio offering British-grown blooms, dried stems, and planters.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "manchester-yoga-soul",
        "name": "Yoga Soul Manchester",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "49a Newton Street, Manchester",
        "postcode": "M1 1FT",
        "lat": 53.4818,
        "lng": -2.2333,
        "category": "wellness",
        "reward_type": "free_perk",
        "reward_badge": "Free guest pass",
        "estimated_saving_pence": 1400,
        "offer_title": "on drop-in studio yoga classes",
        "typical_spend_pence": 2000,
        "fallback_hours_by_day": {
            "weekday": "07:00-20:30",
            "saturday": "08:30-16:00",
            "sunday": "09:00-16:00",
        },
        "indoor": True,
        "short_blurb": "Independent Northern Quarter yoga and breathwork studio welcoming all experience levels.",
        "itinerary_slot": "morning",
    },
    {
        "id": "manchester-form-pilates",
        "name": "Form Pilates Studio",
        "city": "manchester",
        "neighbourhood": "Ancoats",
        "address": "24 Blossom Street, Manchester",
        "postcode": "M4 5AF",
        "lat": 53.4841,
        "lng": -2.2302,
        "category": "wellness",
        "reward_type": "cashback",
        "discount_pct": 15,
        "offer_title": "reformer pilates and recovery sessions",
        "typical_spend_pence": 2400,
        "fallback_hours_by_day": {
            "weekday": "07:00-20:00",
            "saturday": "08:00-17:00",
            "sunday": "09:00-15:00",
        },
        "indoor": True,
        "short_blurb": "Boutique Ancoats reformer pilates and mobility studio in a converted mill space.",
        "itinerary_slot": "afternoon",
    },
    {
        "id": "manchester-home",
        "name": "HOME Manchester",
        "city": "manchester",
        "neighbourhood": "First Street",
        "address": "2 Tony Wilson Place, Manchester",
        "postcode": "M15 4FN",
        "lat": 53.4729,
        "lng": -2.2466,
        "category": "activities",
        "reward_type": "two_for_one",
        "estimated_saving_pence": 1200,
        "offer_title": "independent cinema tickets",
        "typical_spend_pence": 2400,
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
        "id": "manchester-craft-design-centre",
        "name": "Manchester Craft and Design Centre",
        "city": "manchester",
        "neighbourhood": "Northern Quarter",
        "address": "17 Oak Street, Manchester",
        "postcode": "M4 5JD",
        "lat": 53.4841,
        "lng": -2.2358,
        "category": "activities",
        "reward_type": "two_for_one",
        "estimated_saving_pence": 1500,
        "offer_title": "weekend maker studio workshops",
        "typical_spend_pence": 3000,
        "fallback_hours_by_day": {
            "weekday": "10:00-17:30",
            "saturday": "10:00-17:30",
            "sunday": "11:00-17:00",
        },
        "indoor": True,
        "short_blurb": "Victorian fish market housing over thirty independent designer-maker studios and craft classes.",
        "itinerary_slot": "afternoon",
    },
    {
        "id": "leeds-laynes-espresso",
        "name": "Laynes",
        "city": "leeds",
        "neighbourhood": "City Centre",
        "address": "16 New Station Street, Leeds",
        "postcode": "LS1 5DL",
        "lat": 53.7954,
        "lng": -1.5451,
        "category": "coffee_and_bakery",
        "reward_type": "free_perk",
        "reward_badge": "Free pastry",
        "estimated_saving_pence": 350,
        "offer_title": "with any speciality coffee",
        "typical_spend_pence": 1200,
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
        "id": "leeds-kapow-coffee",
        "name": "Kapow Coffee",
        "city": "leeds",
        "neighbourhood": "Thornton's Arcade",
        "address": "15 Thornton's Arcade, Leeds",
        "postcode": "LS1 6LQ",
        "lat": 53.7987,
        "lng": -1.5428,
        "category": "coffee_and_bakery",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "filter coffee and seasonal bakes",
        "typical_spend_pence": 1100,
        "fallback_hours_by_day": {
            "weekday": "08:00-17:00",
            "saturday": "09:00-17:00",
            "sunday": "10:00-16:00",
        },
        "indoor": True,
        "short_blurb": "Independent espresso bar tucked inside Thornton's Arcade pouring rotating UK roasters.",
        "itinerary_slot": "morning",
    },
    {
        "id": "leeds-mrs-athas",
        "name": "Mrs Atha's",
        "city": "leeds",
        "neighbourhood": "City Centre",
        "address": "18 Central Road, Leeds",
        "postcode": "LS1 6DE",
        "lat": 53.7966,
        "lng": -1.5411,
        "category": "coffee_and_bakery",
        "reward_type": "cashback",
        "discount_pct": 10,
        "offer_title": "morning coffee and brunch plates",
        "typical_spend_pence": 1400,
        "fallback_hours_by_day": {
            "weekday": "08:00-16:30",
            "saturday": "08:30-17:00",
            "sunday": "09:00-16:30",
        },
        "indoor": True,
        "short_blurb": "Family-run independent Leeds coffee shop known for homemade cakes and hot brunches.",
        "itinerary_slot": "morning",
    },
    {
        "id": "leeds-friends-of-ham",
        "name": "Friends of Ham",
        "city": "leeds",
        "neighbourhood": "City Centre",
        "address": "4-8 New Station Street, Leeds",
        "postcode": "LS1 5DL",
        "lat": 53.7954,
        "lng": -1.5451,
        "category": "dining",
        "reward_type": "fixed_off",
        "discount_pence": 500,
        "min_spend_pence": 2500,
        "offer_title": "sharing boards and lunch",
        "typical_spend_pence": 3000,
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
        "id": "leeds-bundobust",
        "name": "Bundobust Leeds",
        "city": "leeds",
        "neighbourhood": "Mill Hill",
        "address": "6 Mill Hill, Leeds",
        "postcode": "LS1 5DQ",
        "lat": 53.7953,
        "lng": -1.5455,
        "category": "dining",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "Gujarati street food and craft beer",
        "typical_spend_pence": 2600,
        "fallback_hours_by_day": {
            "weekday": "12:00-22:00",
            "saturday": "12:00-22:30",
            "sunday": "12:00-21:00",
        },
        "indoor": True,
        "short_blurb": "Original Leeds home of vegetarian Gujarati street food paired with independent Yorkshire beers.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "leeds-whitelocks",
        "name": "Whitelock's Ale House",
        "city": "leeds",
        "neighbourhood": "Briggate",
        "address": "Turk's Head Yard, Briggate, Leeds",
        "postcode": "LS1 6HB",
        "lat": 53.7972,
        "lng": -1.5429,
        "category": "dining",
        "reward_type": "cashback",
        "discount_pct": 12,
        "offer_title": "Yorkshire pub lunches and ales",
        "typical_spend_pence": 2800,
        "fallback_hours_by_day": {
            "weekday": "11:00-23:00",
            "saturday": "11:00-23:00",
            "sunday": "12:00-21:30",
        },
        "indoor": True,
        "short_blurb": "Historic independent Victorian pub tucked off Briggate serving seasonal Yorkshire dishes.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "leeds-kirkgate-market-kitchen",
        "name": "Kirkgate Market Kitchen",
        "city": "leeds",
        "neighbourhood": "Kirkgate",
        "address": "Vicar Lane, Leeds",
        "postcode": "LS2 7HY",
        "lat": 53.7976,
        "lng": -1.5383,
        "category": "food_markets",
        "reward_type": "fixed_off",
        "discount_pence": 300,
        "min_spend_pence": 1500,
        "offer_title": "independent food market stalls",
        "typical_spend_pence": 1800,
        "fallback_hours_by_day": {
            "weekday": "08:00-17:30",
            "saturday": "08:00-17:30",
            "sunday": "closed",
        },
        "indoor": True,
        "short_blurb": "Historic indoor market hall featuring independent street food kitchens and Yorkshire produce.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "leeds-george-and-joseph",
        "name": "George & Joseph Cheesemongers",
        "city": "leeds",
        "neighbourhood": "Chapel Allerton",
        "address": "140 Harrogate Road, Leeds",
        "postcode": "LS7 4NZ",
        "lat": 53.8308,
        "lng": -1.5382,
        "category": "food_markets",
        "reward_type": "percentage_off",
        "discount_pct": 10,
        "offer_title": "Yorkshire farmhouse cheeses and deli",
        "typical_spend_pence": 2400,
        "fallback_hours_by_day": {
            "weekday": "09:30-17:30",
            "saturday": "09:00-17:00",
            "sunday": "10:00-15:00",
        },
        "indoor": True,
        "short_blurb": "Specialist independent Leeds cheesemonger championing small Yorkshire dairies and chutneys.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "leeds-village-books",
        "name": "Village",
        "city": "leeds",
        "neighbourhood": "Thornton's Arcade",
        "address": "10-12 Thornton's Arcade, Leeds",
        "postcode": "LS1 6LQ",
        "lat": 53.7987,
        "lng": -1.5428,
        "category": "shops",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "books, zines, and prints",
        "typical_spend_pence": 2200,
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
        "id": "leeds-jumbo-records",
        "name": "Jumbo Records",
        "city": "leeds",
        "neighbourhood": "Merrion Centre",
        "address": "1-3 Merrion Centre, Leeds",
        "postcode": "LS2 8NG",
        "lat": 53.8016,
        "lng": -1.544,
        "category": "shops",
        "reward_type": "fixed_off",
        "discount_pence": 500,
        "min_spend_pence": 3000,
        "offer_title": "independent vinyl and music",
        "typical_spend_pence": 3200,
        "fallback_hours_by_day": {
            "weekday": "09:30-17:30",
            "saturday": "09:30-17:30",
            "sunday": "11:00-16:00",
        },
        "indoor": True,
        "short_blurb": "Long-standing independent Leeds record store stocking vinyl, gig tickets, and local bands.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "leeds-the-plant-point",
        "name": "The Plant Point",
        "city": "leeds",
        "neighbourhood": "Corn Exchange",
        "address": "Leeds Corn Exchange, Call Lane, Leeds",
        "postcode": "LS1 7BR",
        "lat": 53.7959,
        "lng": -1.5402,
        "category": "florists",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "indoor plants and dried stems",
        "typical_spend_pence": 2600,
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
        "id": "leeds-daisy-chain-florist",
        "name": "The Daisy Chain",
        "city": "leeds",
        "neighbourhood": "Grand Arcade",
        "address": "25 Grand Arcade, Leeds",
        "postcode": "LS1 6PG",
        "lat": 53.8002,
        "lng": -1.5403,
        "category": "florists",
        "reward_type": "free_perk",
        "reward_badge": "Free gift wrap",
        "estimated_saving_pence": 450,
        "offer_title": "on hand-tied seasonal bouquets",
        "typical_spend_pence": 2800,
        "fallback_hours_by_day": {
            "weekday": "09:30-17:00",
            "saturday": "09:30-17:00",
            "sunday": "closed",
        },
        "indoor": True,
        "short_blurb": "Independent Grand Arcade florist creating seasonal British bouquets and potted arrangements.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "leeds-yoga-hero",
        "name": "Yoga Hero",
        "city": "leeds",
        "neighbourhood": "Leeds Dock",
        "address": "Leeds Dock, Boulevard, Leeds",
        "postcode": "LS10 1PZ",
        "lat": 53.7905,
        "lng": -1.5318,
        "category": "wellness",
        "reward_type": "free_perk",
        "reward_badge": "Free intro class",
        "estimated_saving_pence": 1200,
        "offer_title": "for waterfront yoga and pilates",
        "typical_spend_pence": 1800,
        "fallback_hours_by_day": {
            "weekday": "07:00-20:30",
            "saturday": "08:30-16:30",
            "sunday": "09:00-16:00",
        },
        "indoor": True,
        "short_blurb": "Community-focused yoga and mindfulness studio overlooking the water at Leeds Dock.",
        "itinerary_slot": "morning",
    },
    {
        "id": "leeds-calls-recovery",
        "name": "Calls Recovery & Sauna",
        "city": "leeds",
        "neighbourhood": "The Calls",
        "address": "36 The Calls, Leeds",
        "postcode": "LS2 7EY",
        "lat": 53.7945,
        "lng": -1.5371,
        "category": "wellness",
        "reward_type": "cashback",
        "discount_pct": 15,
        "offer_title": "contrast sauna and cold plunge sessions",
        "typical_spend_pence": 2500,
        "fallback_hours_by_day": {
            "weekday": "07:30-21:00",
            "saturday": "08:30-19:00",
            "sunday": "09:00-18:00",
        },
        "indoor": True,
        "short_blurb": "Independent Nordic-style sauna and recovery space by the River Aire on The Calls.",
        "itinerary_slot": "afternoon",
    },
    {
        "id": "leeds-corn-exchange-makers",
        "name": "Leeds Corn Exchange",
        "city": "leeds",
        "neighbourhood": "Call Lane",
        "address": "Call Lane, Leeds",
        "postcode": "LS1 7BR",
        "lat": 53.7959,
        "lng": -1.5402,
        "category": "activities",
        "reward_type": "two_for_one",
        "estimated_saving_pence": 1400,
        "offer_title": "weekend maker workshops",
        "typical_spend_pence": 2800,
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
        "id": "leeds-hyde-park-picture-house",
        "name": "Hyde Park Picture House",
        "city": "leeds",
        "neighbourhood": "Hyde Park",
        "address": "73 Brudenell Road, Leeds",
        "postcode": "LS6 1JD",
        "lat": 53.8117,
        "lng": -1.5707,
        "category": "activities",
        "reward_type": "two_for_one",
        "estimated_saving_pence": 1100,
        "offer_title": "independent cinema screenings",
        "typical_spend_pence": 2200,
        "fallback_hours_by_day": {
            "weekday": "12:00-22:30",
            "saturday": "11:00-22:30",
            "sunday": "11:00-22:00",
        },
        "indoor": True,
        "short_blurb": "Grade II listed gas-lit independent cinema screening world cinema and restorations.",
        "itinerary_slot": "afternoon",
    },
    {
        "id": "bristol-primrose-cafe",
        "name": "Primrose Cafe",
        "city": "bristol",
        "neighbourhood": "Clifton Village",
        "address": "1 Boyce's Avenue, Clifton, Bristol",
        "postcode": "BS8 4AA",
        "lat": 51.4554,
        "lng": -2.6183,
        "category": "coffee_and_bakery",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "morning coffee and bakes",
        "typical_spend_pence": 1400,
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
        "id": "bristol-harts-bakery",
        "name": "Hart's Bakery",
        "city": "bristol",
        "neighbourhood": "Temple Meads",
        "address": "Arch 35 Lower Approach Road, Bristol",
        "postcode": "BS1 6QS",
        "lat": 51.449,
        "lng": -2.5819,
        "category": "coffee_and_bakery",
        "reward_type": "free_perk",
        "reward_badge": "Free sourdough bun",
        "estimated_saving_pence": 350,
        "offer_title": "with any hot drink",
        "typical_spend_pence": 1200,
        "fallback_hours_by_day": {
            "weekday": "07:00-15:00",
            "saturday": "08:00-15:00",
            "sunday": "closed",
        },
        "indoor": True,
        "short_blurb": "Independent railway-arch bakery turning out sourdough loaves, pastel de nata, and seasonal bakes.",
        "itinerary_slot": "morning",
    },
    {
        "id": "bristol-small-street-espresso",
        "name": "Small Street Espresso",
        "city": "bristol",
        "neighbourhood": "Old City",
        "address": "23 Small Street, Bristol",
        "postcode": "BS1 1DW",
        "lat": 51.4548,
        "lng": -2.5943,
        "category": "coffee_and_bakery",
        "reward_type": "cashback",
        "discount_pct": 12,
        "offer_title": "single-origin espresso and pastries",
        "typical_spend_pence": 1100,
        "fallback_hours_by_day": {
            "weekday": "07:30-16:00",
            "saturday": "09:00-16:30",
            "sunday": "09:30-16:00",
        },
        "indoor": True,
        "short_blurb": "Independent Old City coffee bar highlighting small-batch UK roasters and local bakes.",
        "itinerary_slot": "morning",
    },
    {
        "id": "bristol-no1-harbourside",
        "name": "No. 1 Harbourside",
        "city": "bristol",
        "neighbourhood": "Harbourside",
        "address": "1 Canons Road, Harbourside, Bristol",
        "postcode": "BS1 5UH",
        "lat": 51.4509,
        "lng": -2.5984,
        "category": "dining",
        "reward_type": "fixed_off",
        "discount_pence": 500,
        "min_spend_pence": 2500,
        "offer_title": "seasonal harbourside lunch",
        "typical_spend_pence": 2800,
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
        "id": "bristol-root-wapping-wharf",
        "name": "Root",
        "city": "bristol",
        "neighbourhood": "Wapping Wharf",
        "address": "Unit 9 Cargo 1, Gaol Ferry Steps, Bristol",
        "postcode": "BS1 6WP",
        "lat": 51.447,
        "lng": -2.5991,
        "category": "dining",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "vegetable-led small plates",
        "typical_spend_pence": 3400,
        "fallback_hours_by_day": {
            "weekday": "12:00-22:00",
            "saturday": "12:00-22:00",
            "sunday": "12:00-16:00",
        },
        "indoor": True,
        "short_blurb": "Independent shipping-container restaurant celebrating seasonal Somerset vegetables and growers.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "bristol-caper-and-cure",
        "name": "Caper and Cure",
        "city": "bristol",
        "neighbourhood": "Stokes Croft",
        "address": "108A Stokes Croft, Bristol",
        "postcode": "BS1 3RU",
        "lat": 51.4641,
        "lng": -2.5895,
        "category": "dining",
        "reward_type": "cashback",
        "discount_pct": 10,
        "offer_title": "seasonal West Country dining",
        "typical_spend_pence": 3600,
        "fallback_hours_by_day": {
            "weekday": "12:00-22:00",
            "saturday": "12:00-22:30",
            "sunday": "12:00-20:00",
        },
        "indoor": True,
        "short_blurb": "Independent neighbourhood bistro on Stokes Croft serving rotating local tasting plates.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "bristol-st-nicholas-market",
        "name": "St Nicholas Market Food Hall",
        "city": "bristol",
        "neighbourhood": "Old City",
        "address": "Corn Street, Bristol",
        "postcode": "BS1 1JQ",
        "lat": 51.4544,
        "lng": -2.5935,
        "category": "food_markets",
        "reward_type": "fixed_off",
        "discount_pence": 300,
        "min_spend_pence": 1500,
        "offer_title": "independent street food traders",
        "typical_spend_pence": 1800,
        "fallback_hours_by_day": {
            "weekday": "09:30-17:00",
            "saturday": "09:30-17:00",
            "sunday": "closed",
        },
        "indoor": True,
        "short_blurb": "Georgian covered market packed with independent Bristol street food stalls and delis.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "bristol-better-food-wapping",
        "name": "Better Food Wapping Wharf",
        "city": "bristol",
        "neighbourhood": "Wapping Wharf",
        "address": "1-5 Gaol Ferry Steps, Bristol",
        "postcode": "BS1 6WE",
        "lat": 51.4464,
        "lng": -2.5998,
        "category": "food_markets",
        "reward_type": "percentage_off",
        "discount_pct": 10,
        "offer_title": "organic local groceries and deli",
        "typical_spend_pence": 2600,
        "fallback_hours_by_day": {
            "weekday": "08:00-20:00",
            "saturday": "08:30-20:00",
            "sunday": "09:00-18:00",
        },
        "indoor": True,
        "short_blurb": "Independent organic grocer and ethical deli sourcing fruit, veg, and bread around Bristol.",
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
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "fiction and local guides",
        "typical_spend_pence": 2000,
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
        "id": "bristol-rough-trade",
        "name": "Rough Trade Bristol",
        "city": "bristol",
        "neighbourhood": "Old City",
        "address": "3 New Bridewell, Nelson Street, Bristol",
        "postcode": "BS1 2QD",
        "lat": 51.4571,
        "lng": -2.5931,
        "category": "shops",
        "reward_type": "fixed_off",
        "discount_pence": 500,
        "min_spend_pence": 3000,
        "offer_title": "vinyl records and books",
        "typical_spend_pence": 3200,
        "fallback_hours_by_day": {
            "weekday": "10:00-19:00",
            "saturday": "10:00-19:00",
            "sunday": "11:00-17:00",
        },
        "indoor": True,
        "short_blurb": "Independent record store, bookshop, and live music space on Nelson Street.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "bristol-floral-design",
        "name": "Bristol Floral Design",
        "city": "bristol",
        "neighbourhood": "Clifton Village",
        "address": "1 Waterloo Street, Clifton, Bristol",
        "postcode": "BS8 4BT",
        "lat": 51.4551,
        "lng": -2.6205,
        "category": "florists",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "hand-tied bouquets",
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
        "id": "bristol-wild-leaf",
        "name": "Wild Leaf",
        "city": "bristol",
        "neighbourhood": "Gloucester Road",
        "address": "64 Gloucester Road, Bristol",
        "postcode": "BS7 8BH",
        "lat": 51.4735,
        "lng": -2.5915,
        "category": "florists",
        "reward_type": "free_perk",
        "reward_badge": "Free care kit",
        "estimated_saving_pence": 500,
        "offer_title": "with any houseplant purchase",
        "typical_spend_pence": 2400,
        "fallback_hours_by_day": {
            "weekday": "10:00-17:30",
            "saturday": "10:00-17:30",
            "sunday": "11:00-16:00",
        },
        "indoor": True,
        "short_blurb": "Independent Gloucester Road botanical shop specialising in rare houseplants and ceramics.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "bristol-trika-yoga",
        "name": "Trika Yoga",
        "city": "bristol",
        "neighbourhood": "Bedminster",
        "address": "126 North Street, Bristol",
        "postcode": "BS3 1HF",
        "lat": 51.4405,
        "lng": -2.6067,
        "category": "wellness",
        "reward_type": "free_perk",
        "reward_badge": "Free guest class",
        "estimated_saving_pence": 1300,
        "offer_title": "on yoga and breathwork sessions",
        "typical_spend_pence": 2000,
        "fallback_hours_by_day": {
            "weekday": "07:00-20:30",
            "saturday": "08:30-16:30",
            "sunday": "09:00-16:00",
        },
        "indoor": True,
        "short_blurb": "Warm independent South Bristol studio running daily vinyasa, yin, and restorative classes.",
        "itinerary_slot": "morning",
    },
    {
        "id": "bristol-clifton-pilates",
        "name": "Clifton Pilates Studio",
        "city": "bristol",
        "neighbourhood": "Clifton Village",
        "address": "28 Princess Victoria Street, Clifton, Bristol",
        "postcode": "BS8 4BU",
        "lat": 51.4547,
        "lng": -2.6202,
        "category": "wellness",
        "reward_type": "cashback",
        "discount_pct": 15,
        "offer_title": "small-group pilates classes",
        "typical_spend_pence": 2600,
        "fallback_hours_by_day": {
            "weekday": "07:30-19:30",
            "saturday": "08:30-16:00",
            "sunday": "09:30-15:00",
        },
        "indoor": True,
        "short_blurb": "Independent Clifton Village studio offering matwork and reformer pilates in small groups.",
        "itinerary_slot": "afternoon",
    },
    {
        "id": "bristol-watershed",
        "name": "Watershed",
        "city": "bristol",
        "neighbourhood": "Harbourside",
        "address": "1 Canons Road, Harbourside, Bristol",
        "postcode": "BS1 5TX",
        "lat": 51.4518,
        "lng": -2.5981,
        "category": "activities",
        "reward_type": "two_for_one",
        "estimated_saving_pence": 1100,
        "offer_title": "independent film screenings",
        "typical_spend_pence": 2200,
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
        "id": "bristol-arnolfini",
        "name": "Arnolfini Arts",
        "city": "bristol",
        "neighbourhood": "Harbourside",
        "address": "16 Narrow Quay, Bristol",
        "postcode": "BS1 4QA",
        "lat": 51.4498,
        "lng": -2.5971,
        "category": "activities",
        "reward_type": "two_for_one",
        "estimated_saving_pence": 1000,
        "offer_title": "exhibition prints and weekend talks",
        "typical_spend_pence": 2000,
        "fallback_hours_by_day": {
            "weekday": "11:00-18:00",
            "saturday": "11:00-18:00",
            "sunday": "11:00-18:00",
        },
        "indoor": True,
        "short_blurb": "International contemporary arts centre on Bristol Harbourside with bookshop and talks.",
        "itinerary_slot": "afternoon",
    },
    {
        "id": "london-algerian-coffee-stores",
        "name": "Algerian Coffee Stores",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "52 Old Compton Street, London",
        "postcode": "W1D 4QE",
        "lat": 51.513,
        "lng": -0.1322,
        "category": "coffee_and_bakery",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "coffee beans and espresso",
        "typical_spend_pence": 1500,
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
        "id": "london-monmouth-coffee",
        "name": "Monmouth Coffee Company",
        "city": "london",
        "neighbourhood": "Covent Garden",
        "address": "27 Monmouth Street, London",
        "postcode": "WC2H 9EU",
        "lat": 51.5144,
        "lng": -0.1268,
        "category": "coffee_and_bakery",
        "reward_type": "free_perk",
        "reward_badge": "Free filter coffee",
        "estimated_saving_pence": 380,
        "offer_title": "with any bag of single-origin beans",
        "typical_spend_pence": 1600,
        "fallback_hours_by_day": {
            "weekday": "08:00-18:30",
            "saturday": "08:00-18:30",
            "sunday": "closed",
        },
        "indoor": True,
        "short_blurb": "Pioneering London coffee roaster and tasting bar on Monmouth Street since 1978.",
        "itinerary_slot": "morning",
    },
    {
        "id": "london-kaffeine",
        "name": "Kaffeine",
        "city": "london",
        "neighbourhood": "Fitzrovia",
        "address": "66 Great Titchfield Street, London",
        "postcode": "W1W 7QJ",
        "lat": 51.5185,
        "lng": -0.1403,
        "category": "coffee_and_bakery",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "breakfast pastries and speciality coffee",
        "typical_spend_pence": 1400,
        "fallback_hours_by_day": {
            "weekday": "07:30-17:00",
            "saturday": "08:30-17:00",
            "sunday": "09:00-17:00",
        },
        "indoor": True,
        "short_blurb": "Independent Fitzrovia cafe serving Antipodean espresso, breakfast bowls, and fresh pastries.",
        "itinerary_slot": "morning",
    },
    {
        "id": "london-pophams-bakery",
        "name": "Pophams Bakery",
        "city": "london",
        "neighbourhood": "Hackney",
        "address": "197 Richmond Road, London",
        "postcode": "E8 3NJ",
        "lat": 51.5437,
        "lng": -0.0589,
        "category": "coffee_and_bakery",
        "reward_type": "cashback",
        "discount_pct": 12,
        "offer_title": "laminated pastries and espresso",
        "typical_spend_pence": 1400,
        "fallback_hours_by_day": {
            "weekday": "07:30-15:00",
            "saturday": "08:00-16:00",
            "sunday": "08:00-16:00",
        },
        "indoor": True,
        "short_blurb": "Artisanal East London bakery renowned for inventive handmade pastries and fresh pasta.",
        "itinerary_slot": "morning",
    },
    {
        "id": "london-koya-soho",
        "name": "Koya Soho",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "50 Frith Street, London",
        "postcode": "W1D 4SQ",
        "lat": 51.5136,
        "lng": -0.1317,
        "category": "dining",
        "reward_type": "fixed_off",
        "discount_pence": 500,
        "min_spend_pence": 2500,
        "offer_title": "handmade udon and small plates",
        "typical_spend_pence": 2800,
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
        "id": "london-barrafina-soho",
        "name": "Barrafina Dean Street",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "26-27 Dean Street, London",
        "postcode": "W1D 3LL",
        "lat": 51.5141,
        "lng": -0.1326,
        "category": "dining",
        "reward_type": "cashback",
        "discount_pct": 10,
        "offer_title": "counter tapas and lunch specials",
        "typical_spend_pence": 4500,
        "fallback_hours_by_day": {
            "weekday": "12:00-15:00, 17:00-22:30",
            "saturday": "12:00-22:30",
            "sunday": "12:00-21:30",
        },
        "indoor": True,
        "short_blurb": "Marble-counter Soho tapas bar preparing daily market seafood and regional Spanish dishes.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "london-dishoom-carnaby",
        "name": "Dishoom Carnaby",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "22 Kingly Street, London",
        "postcode": "W1B 5QP",
        "lat": 51.513,
        "lng": -0.1396,
        "category": "dining",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "Bombay cafe lunch dishes",
        "typical_spend_pence": 3400,
        "fallback_hours_by_day": {
            "weekday": "08:00-23:00",
            "saturday": "09:00-23:00",
            "sunday": "09:00-22:00",
        },
        "indoor": True,
        "short_blurb": "Bombay-inspired Soho cafe serving bacon naan breakfasts, grills, and small plates.",
        "itinerary_slot": "lunch",
    },
    {
        "id": "london-lina-stores-soho",
        "name": "Lina Stores Delicatessen",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "18 Brewer Street, London",
        "postcode": "W1F 0SH",
        "lat": 51.5124,
        "lng": -0.1343,
        "category": "food_markets",
        "reward_type": "percentage_off",
        "discount_pct": 10,
        "offer_title": "fresh pasta and Italian deli items",
        "typical_spend_pence": 2400,
        "fallback_hours_by_day": {
            "weekday": "09:30-19:30",
            "saturday": "09:30-19:30",
            "sunday": "10:00-18:00",
        },
        "indoor": True,
        "short_blurb": "Iconic mint-green Soho Italian delicatessen making fresh pasta and antipasti since 1944.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "london-neals-yard-dairy",
        "name": "Neal's Yard Dairy",
        "city": "london",
        "neighbourhood": "Covent Garden",
        "address": "17 Shorts Gardens, London",
        "postcode": "WC2H 9AT",
        "lat": 51.5141,
        "lng": -0.1265,
        "category": "food_markets",
        "reward_type": "fixed_off",
        "discount_pence": 400,
        "min_spend_pence": 2000,
        "offer_title": "British farmhouse cheeses",
        "typical_spend_pence": 2600,
        "fallback_hours_by_day": {
            "weekday": "10:00-18:30",
            "saturday": "10:00-18:30",
            "sunday": "11:00-17:00",
        },
        "indoor": True,
        "short_blurb": "Specialist British and Irish farmhouse cheese shop maturing wheels from small dairies.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "london-sister-ray",
        "name": "Sister Ray",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "75 Berwick Street, London",
        "postcode": "W1F 8TG",
        "lat": 51.5144,
        "lng": -0.1359,
        "category": "shops",
        "reward_type": "fixed_off",
        "discount_pence": 500,
        "min_spend_pence": 3000,
        "offer_title": "independent vinyl and music gifts",
        "typical_spend_pence": 3400,
        "fallback_hours_by_day": {
            "weekday": "10:00-19:00",
            "saturday": "10:00-19:00",
            "sunday": "12:00-18:00",
        },
        "indoor": True,
        "short_blurb": "Iconic Berwick Street independent record shop stocking new releases, rare vinyl, and music gifts.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "london-choosing-keeping",
        "name": "Choosing Keeping",
        "city": "london",
        "neighbourhood": "Covent Garden",
        "address": "21 Tower Street, London",
        "postcode": "WC2H 9NS",
        "lat": 51.5133,
        "lng": -0.1277,
        "category": "shops",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "fine stationery and gifts",
        "typical_spend_pence": 2800,
        "fallback_hours_by_day": {
            "weekday": "10:00-18:30",
            "saturday": "10:00-18:30",
            "sunday": "11:30-17:30",
        },
        "indoor": True,
        "short_blurb": "Independent Seven Dials stationery and gift boutique curating Japanese paper, pens, and art supplies.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "london-the-common-press",
        "name": "The Common Press",
        "city": "london",
        "neighbourhood": "Shoreditch",
        "address": "118 Bethnal Green Road, London",
        "postcode": "E2 6DG",
        "lat": 51.525,
        "lng": -0.0712,
        "category": "shops",
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "independent books and gifts",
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
        "id": "london-gays-the-word",
        "name": "Gay's The Word",
        "city": "london",
        "neighbourhood": "Bloomsbury",
        "address": "66 Marchmont Street, London",
        "postcode": "WC1N 1AB",
        "lat": 51.5254,
        "lng": -0.1251,
        "category": "shops",
        "reward_type": "fixed_off",
        "discount_pence": 500,
        "min_spend_pence": 2500,
        "offer_title": "independent books and zines",
        "typical_spend_pence": 2800,
        "fallback_hours_by_day": {
            "weekday": "10:00-18:00",
            "saturday": "10:00-18:00",
            "sunday": "14:00-18:00",
        },
        "indoor": True,
        "short_blurb": "Historic Bloomsbury independent bookshop hosting author readings and curated fiction.",
        "itinerary_slot": "late_morning",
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
        "reward_type": "percentage_off",
        "discount_pct": 15,
        "offer_title": "fresh bouquets",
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
        "id": "london-bloomsbury-flowers",
        "name": "Bloomsbury Flowers",
        "city": "london",
        "neighbourhood": "Covent Garden",
        "address": "29 Great Queen Street, London",
        "postcode": "WC2B 5BB",
        "lat": 51.5156,
        "lng": -0.1214,
        "category": "florists",
        "reward_type": "cashback",
        "discount_pct": 15,
        "offer_title": "hand-tied seasonal bouquets",
        "typical_spend_pence": 3400,
        "fallback_hours_by_day": {
            "weekday": "09:00-18:00",
            "saturday": "10:00-18:00",
            "sunday": "closed",
        },
        "indoor": True,
        "short_blurb": "Independent Covent Garden florist creating seasonal hand-tied arrangements and botanical gifts.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "london-conservatory-archives",
        "name": "Conservatory Archives",
        "city": "london",
        "neighbourhood": "Hackney Road",
        "address": "493 Hackney Road, London",
        "postcode": "E2 9ED",
        "lat": 51.5325,
        "lng": -0.0587,
        "category": "florists",
        "reward_type": "free_perk",
        "reward_badge": "Free plant pot",
        "estimated_saving_pence": 700,
        "offer_title": "with any indoor botanical purchase",
        "typical_spend_pence": 2800,
        "fallback_hours_by_day": {
            "weekday": "10:00-18:00",
            "saturday": "10:00-18:00",
            "sunday": "11:00-17:00",
        },
        "indoor": True,
        "short_blurb": "Independent botanical studio packed with tropical houseplants, pots, and care advice.",
        "itinerary_slot": "late_morning",
    },
    {
        "id": "london-triyoga-soho",
        "name": "Triyoga Soho",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "Kingly Court, Carnaby Street, London",
        "postcode": "W1B 5PW",
        "lat": 51.5125,
        "lng": -0.1387,
        "category": "wellness",
        "reward_type": "free_perk",
        "reward_badge": "Free class pass",
        "estimated_saving_pence": 1800,
        "offer_title": "for drop-in yoga and pilates",
        "typical_spend_pence": 2400,
        "fallback_hours_by_day": {
            "weekday": "07:00-21:00",
            "saturday": "08:30-18:30",
            "sunday": "09:00-18:00",
        },
        "indoor": True,
        "short_blurb": "Central London yoga, pilates, and wellness studio tucked above Kingly Court.",
        "itinerary_slot": "morning",
    },
    {
        "id": "london-soho-recovery",
        "name": "Berwick Street Sauna & Breath",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "19 Berwick Street, London",
        "postcode": "W1F 0PX",
        "lat": 51.5137,
        "lng": -0.1348,
        "category": "wellness",
        "reward_type": "cashback",
        "discount_pct": 15,
        "offer_title": "sauna and guided breathwork",
        "typical_spend_pence": 2800,
        "fallback_hours_by_day": {
            "weekday": "07:30-21:00",
            "saturday": "08:30-19:00",
            "sunday": "09:30-18:00",
        },
        "indoor": True,
        "short_blurb": "Independent Soho recovery studio offering Finnish sauna, cold plunge, and breathwork.",
        "itinerary_slot": "afternoon",
    },
    {
        "id": "london-prince-charles-cinema",
        "name": "Prince Charles Cinema",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "7 Leicester Place, London",
        "postcode": "WC2H 7BY",
        "lat": 51.5115,
        "lng": -0.1302,
        "category": "activities",
        "reward_type": "two_for_one",
        "estimated_saving_pence": 1400,
        "offer_title": "repertory film screenings",
        "typical_spend_pence": 2800,
        "fallback_hours_by_day": {
            "weekday": "12:00-23:00",
            "saturday": "11:30-23:00",
            "sunday": "11:30-22:30",
        },
        "indoor": True,
        "short_blurb": "Independent West End repertory cinema screening classics and new releases.",
        "itinerary_slot": "afternoon",
    },
    {
        "id": "london-photographers-gallery",
        "name": "The Photographers' Gallery",
        "city": "london",
        "neighbourhood": "Soho",
        "address": "16-18 Ramillies Street, London",
        "postcode": "W1F 7LW",
        "lat": 51.5149,
        "lng": -0.139,
        "category": "activities",
        "reward_type": "two_for_one",
        "estimated_saving_pence": 1000,
        "offer_title": "gallery entry and print shop",
        "typical_spend_pence": 2000,
        "fallback_hours_by_day": {
            "weekday": "10:00-18:00",
            "saturday": "10:00-18:00",
            "sunday": "11:00-18:00",
        },
        "indoor": True,
        "short_blurb": "Independent Soho photography gallery with exhibitions, print sales, and bookshop.",
        "itinerary_slot": "afternoon",
    },
)
# END SYNCED_REWARDS_MERCHANTS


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
            "add_itinerary_stop" to append a nearby or named stop onto an
            active walking itinerary while keeping existing stops intact.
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
            for multiple stops between meals; omit query_type when adding a
            missing meal or time of day to an active itinerary, or pass
            query_type="weekend_itinerary" explicitly to replace the plan.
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
        "projections, your mortgage payments and renewal options, or local partner "
        "rewards and walking plans. Which area would you like to explore?"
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
        "agent_action": f"You're very welcome{suffix}. Have a great rest of your day, and goodbye."
    }


def _shared_navigation_response(intent: str) -> dict[str, str]:
    """Handle NAVIGATE_HOME, NAVIGATE_PROFILE, or CAPABILITIES consistently across hub and spokes."""
    context.state["unclear_count"] = "0"
    if intent == "NAVIGATE_HOME":
        context.state["handoff_context"] = {}
        _emit_ui_view({"page": "home"})
        return {
            "agent_action": "I've opened your Home summary on screen. What would you like to check next?"
        }
    if intent == "NAVIGATE_PROFILE":
        context.state["handoff_context"] = {}
        _emit_ui_view({"page": "profile"})
        return {
            "agent_action": "I've opened your Profile page, where your personal details and card controls live. Let me know what else you'd like to look at."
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
        "agent_action": f"I've opened your Home summary on screen. {_capabilities_message()}"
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


# BEGIN SYNCED_POLYLINE_UTILS
_MIN_POLYLINE_CHARS = 2
_MAX_WIRE_POLYLINE_CHARS = 1800
_MAX_RAW_POLYLINE_CHARS = 20000
_MAX_LAT_E5 = 9_000_000
_MAX_LNG_E5 = 18_000_000
_COORD_3DP_QUANT = Decimal("0.001")
# Bounded street-level tolerances in 1e5 degree units (~2.2 m to ~24.5 m max deviation).
_RDP_TOLERANCES_E5 = (
    2.0,
    4.0,
    8.0,
    12.0,
    16.0,
    22.0,
)


def _quantize_coord_3dp_decimal(coord: float) -> Decimal:
    """Quantize a finite WGS-84 degree coordinate to exact 3dp (~110 m) using Decimal ROUND_HALF_UP."""
    quantized = Decimal(str(float(coord))).quantize(
        _COORD_3DP_QUANT, rounding=ROUND_HALF_UP
    )
    if quantized == 0:
        return Decimal("0.000")
    return quantized


def _quantize_coord_3dp(coord: float) -> float:
    """Return exact half-up 3dp quantized float coordinate (never -0.0)."""
    val = float(_quantize_coord_3dp_decimal(coord))
    return 0.0 if val == 0.0 else val


def _format_coord_3dp(coord: float) -> str:
    """Format exact half-up 3dp quantized coordinate string (e.g. '53.481', '-2.004', '0.000')."""
    return str(_quantize_coord_3dp_decimal(coord))


def _is_valid_polyline_chars(
    raw_poly: Any, max_chars: int = _MAX_WIRE_POLYLINE_CHARS
) -> bool:
    """Validate encoded polyline ASCII charset (0x3F..0x7E) and bounded length."""
    if not isinstance(raw_poly, str):
        return False
    length = len(raw_poly)
    if length < _MIN_POLYLINE_CHARS or length > max_chars:
        return False
    return all(0x3F <= ord(ch) <= 0x7E for ch in raw_poly)


def _round_e5(coord: float) -> int:
    """Convert a finite degree coordinate to nearest integer 1e5 units without round()."""
    scaled = coord * 100000.0
    if scaled >= 0.0:
        return int(math.floor(scaled + 0.5))
    return -int(math.floor(-scaled + 0.5))


def _decode_polyline_e5(
    encoded: str, max_chars: int = _MAX_RAW_POLYLINE_CHARS
) -> list[tuple[int, int]]:
    """Decode a Google encoded polyline into exact integer 1e5 (lat, lng) pairs, or []."""
    if not _is_valid_polyline_chars(encoded, max_chars):
        return []
    n = len(encoded)
    idx = 0
    lat_e5 = 0
    lng_e5 = 0
    points: list[tuple[int, int]] = []

    while idx < n:
        deltas: list[int] = []
        for _ in range(2):
            if idx >= n:
                return []
            result = 0
            shift = 0
            while True:
                if idx >= n or shift >= 35:
                    return []
                chunk = ord(encoded[idx]) - 63
                idx += 1
                result |= (chunk & 0x1F) << shift
                shift += 5
                if chunk < 0x20:
                    break
            delta = ~(result >> 1) if (result & 1) else (result >> 1)
            deltas.append(delta)
        lat_e5 += deltas[0]
        lng_e5 += deltas[1]
        if abs(lat_e5) > _MAX_LAT_E5 or abs(lng_e5) > _MAX_LNG_E5:
            return []
        points.append((lat_e5, lng_e5))

    if len(points) < 2:
        return []
    return points


def _decode_polyline(
    encoded: str, max_chars: int = _MAX_RAW_POLYLINE_CHARS
) -> list[tuple[float, float]]:
    """Decode a Google encoded polyline into (lat, lng) degree pairs, or []."""
    pts_e5 = _decode_polyline_e5(encoded, max_chars)
    if not pts_e5:
        return []
    return [(lat_e5 / 100000.0, lng_e5 / 100000.0) for lat_e5, lng_e5 in pts_e5]


def _encode_signed_varint(delta: int) -> str:
    """Encode one signed integer coordinate delta in Google polyline varint format."""
    val = ~(delta << 1) if delta < 0 else (delta << 1)
    chars: list[str] = []
    while val >= 0x20:
        chars.append(chr((0x20 | (val & 0x1F)) + 63))
        val >>= 5
    chars.append(chr(val + 63))
    return "".join(chars)


def _encode_polyline_e5(points_e5: list[tuple[int, int]]) -> str:
    """Encode exact integer 1e5 (lat, lng) pairs into a Google encoded polyline."""
    if len(points_e5) < 2:
        return ""
    out: list[str] = []
    prev_lat = 0
    prev_lng = 0
    for lat_e5, lng_e5 in points_e5:
        if abs(lat_e5) > _MAX_LAT_E5 or abs(lng_e5) > _MAX_LNG_E5:
            return ""
        out.append(_encode_signed_varint(lat_e5 - prev_lat))
        out.append(_encode_signed_varint(lng_e5 - prev_lng))
        prev_lat = lat_e5
        prev_lng = lng_e5
    return "".join(out)


def _encode_polyline(points: list[tuple[float, float]]) -> str:
    """Encode finite (lat, lng) degree waypoints into a Google encoded polyline."""
    if len(points) < 2:
        return ""
    pts_e5: list[tuple[int, int]] = []
    for lat, lng in points:
        if (
            not math.isfinite(lat)
            or not math.isfinite(lng)
            or lat < -90.0
            or lat > 90.0
            or lng < -180.0
            or lng > 180.0
        ):
            return ""
        pts_e5.append((_round_e5(lat), _round_e5(lng)))
    return _encode_polyline_e5(pts_e5)


def _point_segment_dist_sq(
    p: tuple[int, int], a: tuple[int, int], b: tuple[int, int]
) -> float:
    """Return squared perpendicular distance from p to segment a-b in 1e5 coordinates."""
    px = float(p[0])
    py = float(p[1])
    ax = float(a[0])
    ay = float(a[1])
    bx = float(b[0])
    by = float(b[1])
    dx = bx - ax
    dy = by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 0.0:
        ex = px - ax
        ey = py - ay
        return ex * ex + ey * ey
    t = ((px - ax) * dx + (py - ay) * dy) / seg_len_sq
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    rx = px - proj_x
    ry = py - proj_y
    return rx * rx + ry * ry


def _rdp_simplify_e5(
    points_e5: list[tuple[int, int]], tolerance_e5: float
) -> list[tuple[int, int]]:
    """Iterative Ramer-Douglas-Peucker simplification preserving first and last vertices."""
    n = len(points_e5)
    if n <= 2:
        return list(points_e5)
    tol_sq = tolerance_e5 * tolerance_e5
    keep = [False] * n
    keep[0] = True
    keep[n - 1] = True
    ranges: list[tuple[int, int]] = [(0, n - 1)]
    cursor = 0
    while cursor < len(ranges):
        start_idx, end_idx = ranges[cursor]
        cursor += 1
        if end_idx - start_idx <= 1:
            continue
        start_pt = points_e5[start_idx]
        end_pt = points_e5[end_idx]
        max_dist_sq = -1.0
        max_idx = -1
        for idx in range(start_idx + 1, end_idx):
            d_sq = _point_segment_dist_sq(points_e5[idx], start_pt, end_pt)
            if d_sq > max_dist_sq:
                max_dist_sq = d_sq
                max_idx = idx
        if max_idx != -1 and max_dist_sq > tol_sq:
            keep[max_idx] = True
            ranges.append((start_idx, max_idx))
            ranges.append((max_idx, end_idx))
    return [points_e5[idx] for idx in range(n) if keep[idx]]


def _simplify_encoded_polyline(
    encoded: str,
    max_chars: int = 500,
    max_raw_chars: int = _MAX_RAW_POLYLINE_CHARS,
) -> str:
    """Validate, decode, and progressively RDP-simplify an encoded polyline within bounded geometric error."""
    if max_chars < _MIN_POLYLINE_CHARS:
        return ""
    pts_e5 = _decode_polyline_e5(encoded, max_raw_chars)
    if len(pts_e5) < 2:
        return ""
    if len(encoded) <= max_chars:
        return encoded
    for tol_e5 in _RDP_TOLERANCES_E5:
        simplified = _rdp_simplify_e5(pts_e5, tol_e5)
        candidate = _encode_polyline_e5(simplified)
        if _MIN_POLYLINE_CHARS <= len(candidate) <= max_chars:
            return candidate
    # Never fabricate a straight chord when a winding route cannot fit within bounded tolerance.
    return ""
# END SYNCED_POLYLINE_UTILS


def _is_valid_polyline(raw_poly: Any) -> bool:
    """Validate Google encoded polyline charset (ASCII 0x3F..0x7E) and schema length 2..1800."""
    return _is_valid_polyline_chars(raw_poly, _MAX_POLYLINE_CHARS)


def _coerce_grant_id(raw_val: Any) -> int | None:
    """Coerce an exact integer or integral Protobuf Struct float in 1..1_000_000."""
    if isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, int):
        return raw_val if 1 <= raw_val <= 1_000_000 else None
    if isinstance(raw_val, float) and math.isfinite(raw_val) and raw_val.is_integer():
        val = int(raw_val)
        return val if 1 <= val <= 1_000_000 else None
    return None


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


def _resolve_target_day(day_preference: str) -> tuple[str, date, str]:
    """Return (day_key, calendar_date, spoken_day_label); defaults to today unless weekend/Saturday/Sunday is requested."""
    today = _resolve_wall_clock_date()
    wd = today.weekday()  # Monday=0 .. Saturday=5, Sunday=6

    if day_preference == "saturday":
        return "saturday", today + timedelta(days=(5 - wd) % 7), "Saturday"
    if day_preference == "sunday":
        return "sunday", today + timedelta(days=(6 - wd) % 7), "Sunday"
    if day_preference == "weekend":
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


def _deepest_traceback_location(exc: BaseException) -> tuple[str, int]:
    """Return safe (basename, lineno) for the deepest traceback frame without logging messages."""
    try:
        tb = exc.__traceback__
        if tb is None:
            return "<unknown>", 0
        while tb.tb_next is not None:
            tb = tb.tb_next
        filename = str(tb.tb_frame.f_code.co_filename or "<unknown>")
        basename = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] or "<unknown>"
        return basename, int(tb.tb_lineno or 0)
    except Exception:
        return "<unknown>", 0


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


def _safe_error_code(raw: Any) -> str:
    """Allow only known canonical symbolic gRPC/HTTP error codes; map everything else safely."""
    if isinstance(raw, str) and raw in _ALLOWED_MCP_ERROR_CODES:
        return raw
    return "UNKNOWN_ERROR_CODE"


def _extract_mcp_error_code(body: dict[str, Any]) -> str:
    """Extract an allowlisted symbolic error code strictly from structured code fields."""
    for key in ("error_code", "errorCode", "code"):
        if key in body:
            return _safe_error_code(body.get(key))
    err_field = body.get("error")
    if isinstance(err_field, dict):
        for key in ("code", "status", "error_code"):
            if key in err_field:
                return _safe_error_code(err_field.get(key))
    return "UNKNOWN_ERROR_CODE"


def _safe_http_status(resp: Any) -> int | None:
    """Read integer HTTP status_code if present on an ExternalResponse without raising."""
    try:
        raw_status = resp.status_code
    except Exception:
        return None
    if isinstance(raw_status, int) and not isinstance(raw_status, bool):
        return raw_status
    return None


def _log_mcp_error(
    op_name: str,
    status_code: int | None,
    body: dict[str, Any] | None = None,
    *,
    reason: str = "error",
) -> None:
    """Log strictly safe integer status_code and symbolic error code; never raise."""
    try:
        label = op_name or "mcp"
        status_str = str(status_code) if status_code is not None else "none"
        if body is not None:
            err_code = _extract_mcp_error_code(body)
            logger.warning(
                "assist_rewards %s %s (status_code=%s, error_code=%s)",
                label,
                reason,
                status_str,
                err_code,
            )
        else:
            logger.warning(
                "assist_rewards %s %s (status_code=%s)",
                label,
                reason,
                status_str,
            )
    except Exception:
        pass


def _unwrap_mcp_response(
    resp: Any, op_name: str = ""
) -> tuple[dict[str, Any] | None, bool]:
    """Unwrap live CXAS ExternalResponse or fake dict; return (payload_dict, had_error)."""
    if resp is None:
        _log_mcp_error(op_name, None, reason="empty_response")
        return None, True
    status_code: int | None = None
    if isinstance(resp, dict):
        body: Any = resp
    else:
        status_code = _safe_http_status(resp)
        if not resp.ok or not resp.text:
            _log_mcp_error(op_name, status_code, reason="http_error")
            return None, True
        try:
            body = resp.json()
        except Exception:
            _log_mcp_error(op_name, status_code, reason="invalid_json")
            return None, True
    if not isinstance(body, dict):
        _log_mcp_error(op_name, status_code, reason="non_dict_payload")
        return None, True
    if body.get("status") == "error" or body.get("isError") is True:
        _log_mcp_error(op_name, status_code, body, reason="error_envelope")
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
                    _log_mcp_error(op_name, status_code, reason="invalid_text_output_json")
                    return None, True
                if not isinstance(parsed, dict):
                    _log_mcp_error(op_name, status_code, reason="non_dict_text_output")
                    return None, True
                body = parsed
            else:
                _log_mcp_error(op_name, status_code, reason="empty_text_output")
                return None, True
        elif isinstance(body.get("content"), list) and body["content"]:
            first_content = body["content"][0]
            if isinstance(first_content, dict) and isinstance(first_content.get("text"), str):
                try:
                    parsed = json.loads(first_content["text"])
                except Exception:
                    _log_mcp_error(op_name, status_code, reason="invalid_content_json")
                    return None, True
                if not isinstance(parsed, dict):
                    _log_mcp_error(op_name, status_code, reason="non_dict_content")
                    return None, True
                body = parsed

    if body.get("status") == "error" or body.get("isError") is True:
        _log_mcp_error(op_name, status_code, body, reason="inner_error_envelope")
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
            body, had_err = _unwrap_mcp_response(fut(), op_name=op_name)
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
    if nearest_dist_m <= _OUT_OF_AREA_METERS:
        return True
    combined = f"{title} {scoped_summary}"
    low_combined = combined.lower()
    has_northern_ireland = "northern ireland" in low_combined
    # Strip 'northern ireland' before checking 'ireland' so Belfast, Northern Ireland is not falsely rejected.
    scrubbed_for_non_uk = low_combined.replace("northern ireland", " ")
    if set(_norm_tokens(scrubbed_for_non_uk)) & _NON_UK_GEO_TOKENS:
        return False
    if has_northern_ireland or "united kingdom" in low_combined or "great britain" in low_combined:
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


def _parse_single_hours_interval(raw_interval: str) -> str | None:
    """Parse one strict 'HH:MM-HH:MM' / '10AM-5:30PM' / '1:30-6PM' range with zero noise."""
    normalized = raw_interval.strip().replace("\u2013", "-").replace(" to ", "-")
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

    return f"{start_norm}-{end_norm}"


def _parse_strict_hours_value(raw_val: str) -> tuple[str, str] | None:
    """Parse exact 'closed', one strict hours range, or two chronological split service ranges."""
    cleaned = _strip_citation_brackets(raw_val).strip(" .,)")
    if not cleaned:
        return None
    if cleaned.lower() == "closed":
        return "Closed", "closed"

    segments = [seg.strip() for seg in cleaned.split(",")]
    if len(segments) == 1:
        parsed = _parse_single_hours_interval(segments[0])
        return (parsed, "verified") if parsed is not None else None
    if len(segments) == 2:
        first = _parse_single_hours_interval(segments[0])
        second = _parse_single_hours_interval(segments[1])
        if first is None or second is None:
            return None
        s1, e1 = first.split("-", 1)
        s2, e2 = second.split("-", 1)
        if not (
            _clock_to_minutes(s1)
            < _clock_to_minutes(e1)
            < _clock_to_minutes(s2)
            < _clock_to_minutes(e2)
        ):
            return None
        return f"{first}, {second}", "verified"
    return None


def _format_12h_time(hhmm: str) -> str | None:
    """Convert 24-hour 'HH:MM' into natural British 12-hour speech ('7am', '5:30pm', '12pm', 'midnight')."""
    text = hhmm.strip()
    if len(text) != 5 or text[2] != ":":
        return None
    h_s, m_s = text[:2], text[3:]
    if not (h_s.isdigit() and m_s.isdigit()):
        return None
    hour = int(h_s)
    minute = int(m_s)
    if not (0 <= minute <= 59):
        return None
    if hour == 24 and minute == 0:
        return "midnight"
    if not (0 <= hour <= 23):
        return None
    if hour == 0 and minute == 0:
        return "midnight"
    if hour == 0:
        return f"12:{minute:02d}am"
    if hour < 12:
        return f"{hour}am" if minute == 0 else f"{hour}:{minute:02d}am"
    if hour == 12:
        return "12pm" if minute == 0 else f"12:{minute:02d}pm"
    h12 = hour - 12
    return f"{h12}pm" if minute == 0 else f"{h12}:{minute:02d}pm"


def _format_spoken_hours(hours_text: str) -> str:
    """Format 24-hour intervals (including split service hours) into natural spoken British 12-hour prose."""
    cleaned = hours_text.strip()
    if not cleaned:
        return ""
    if cleaned.lower() == "closed":
        return "closed"

    spoken_parts: list[str] = []
    for raw_seg in cleaned.split(","):
        seg = raw_seg.strip().replace("\u2013", "-")
        bounds = [b.strip() for b in seg.split("-")]
        if len(bounds) != 2:
            return cleaned
        start_spoken = _format_12h_time(bounds[0])
        end_spoken = _format_12h_time(bounds[1])
        if start_spoken is None or end_spoken is None:
            return cleaned
        spoken_parts.append(f"{start_spoken} to {end_spoken}")
    if not spoken_parts:
        return cleaned
    return " and ".join(spoken_parts)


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
                    if want_polyline:
                        raw_poly = route.get("encodedPolyline")
                        if isinstance(raw_poly, str):
                            simplified = _simplify_encoded_polyline(
                                raw_poly,
                                max_chars=_MAX_POLYLINE_TARGET_CHARS,
                                max_raw_chars=_MAX_RAW_POLYLINE_CHARS,
                            )
                            if simplified and _is_valid_polyline(simplified):
                                poly = simplified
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
            "date_label": _safe_ui_text(
                "Today" if day_label == "today" else day_label, 40
            ),
            "indoor_hint": _safe_ui_text(indoor_hint, 120),
        },
        valid_source,
    )


# ---------------------------------------------------------------------------
# Catalogue helpers, multi-reward formatting, and location resolution
# ---------------------------------------------------------------------------


def _merchant_reward_type(merchant: dict[str, Any]) -> str:
    """Return canonical reward_type for merchant (defaulting to percentage_off)."""
    return str(merchant.get("reward_type") or "percentage_off").strip()


def _merchant_saving_pence(merchant: dict[str, Any]) -> int:
    """Compute deterministic integer-pence estimated saving across all 5 reward variants."""
    rtype = _merchant_reward_type(merchant)
    if rtype in ("percentage_off", "cashback"):
        return _half_up(
            int(merchant["typical_spend_pence"]) * int(merchant["discount_pct"]), 100
        )
    if rtype == "fixed_off":
        return int(merchant["discount_pence"])
    if rtype in ("free_perk", "two_for_one"):
        return int(merchant["estimated_saving_pence"])
    return 0


def _merchant_badge(merchant: dict[str, Any]) -> str:
    """Derive concise deterministic reward badge label for a merchant."""
    rtype = _merchant_reward_type(merchant)
    if rtype == "percentage_off":
        return f"{int(merchant['discount_pct'])}% off"
    if rtype == "cashback":
        return f"{int(merchant['discount_pct'])}% cashback"
    if rtype == "fixed_off":
        disc = _format_gbp(int(merchant["discount_pence"]))
        min_spend = int(merchant.get("min_spend_pence") or 0)
        if min_spend > 0:
            return f"{disc} off {_format_gbp(min_spend)}+"
        return f"{disc} off"
    if rtype == "free_perk":
        return str(merchant["reward_badge"])
    if rtype == "two_for_one":
        return "2-for-1"
    return "Local offer"


def _format_offer_phrase(merchant: dict[str, Any]) -> str:
    """Compose natural British English offer phrasing across all 5 reward variants."""
    rtype = _merchant_reward_type(merchant)
    title = str(merchant["offer_title"])
    if rtype == "percentage_off":
        return f"{int(merchant['discount_pct'])}% off {title}"
    if rtype == "cashback":
        return f"{int(merchant['discount_pct'])}% cashback on {title}"
    if rtype == "fixed_off":
        disc = _format_gbp(int(merchant["discount_pence"]))
        min_spend = int(merchant.get("min_spend_pence") or 0)
        if min_spend > 0:
            return f"{disc} off {title} when you spend {_format_gbp(min_spend)} or more"
        return f"{disc} off {title}"
    if rtype == "free_perk":
        badge = str(merchant["reward_badge"])
        if title.lower().startswith(("with ", "on ", "for ", "when ")):
            return f"{badge} {title}"
        return f"{badge} on {title}"
    if rtype == "two_for_one":
        return f"2-for-1 on {title}"
    return title


def _catalogue_header_summary(
    merchants: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    catalog_mode: str,
) -> str:
    """Compute separated discount vs cashback catalogue summary matching rewardsCatalog.ts."""
    discount_pcts = sorted(
        {
            int(m["discount_pct"])
            for m in merchants
            if _merchant_reward_type(m) == "percentage_off"
        }
    )
    cashback_pcts = sorted(
        {
            int(m["discount_pct"])
            for m in merchants
            if _merchant_reward_type(m) == "cashback"
        }
    )
    has_non_pct = any(
        _merchant_reward_type(m) in ("fixed_off", "free_perk", "two_for_one")
        for m in merchants
    )
    is_demo = catalog_mode == "sample_demo"

    if discount_pcts and not cashback_pcts and not has_non_pct:
        rate = (
            f"{discount_pcts[0]}%"
            if len(discount_pcts) == 1
            else f"{discount_pcts[0]}%\u2013{discount_pcts[-1]}%"
        )
        return f"{rate} local rewards" if is_demo else f"{rate} partner offers"
    if cashback_pcts and not discount_pcts and not has_non_pct:
        rate = (
            f"{cashback_pcts[0]}%"
            if len(cashback_pcts) == 1
            else f"{cashback_pcts[0]}%\u2013{cashback_pcts[-1]}%"
        )
        return f"{rate} cashback rewards" if is_demo else f"{rate} cashback offers"
    if discount_pcts:
        if cashback_pcts:
            return f"Up to {discount_pcts[-1]}% off, cashback & perks"
        return f"Up to {discount_pcts[-1]}% off & local perks"
    if cashback_pcts:
        return f"Up to {cashback_pcts[-1]}% cashback & local perks"
    return "Local rewards & perks" if is_demo else "Local partner perks & savings"


def _catalogue_spoken_summary(
    merchants: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    catalog_mode: str,
) -> tuple[str, str]:
    """Return (kind, spoken_phrase) separating percentage_off discounts from cashback and perks."""
    discount_pcts = sorted(
        {
            int(m["discount_pct"])
            for m in merchants
            if _merchant_reward_type(m) == "percentage_off"
        }
    )
    cashback_pcts = sorted(
        {
            int(m["discount_pct"])
            for m in merchants
            if _merchant_reward_type(m) == "cashback"
        }
    )
    has_non_pct = any(
        _merchant_reward_type(m) in ("fixed_off", "free_perk", "two_for_one")
        for m in merchants
    )

    if discount_pcts and not cashback_pcts and not has_non_pct:
        phrase = (
            f"{discount_pcts[0]}%"
            if len(discount_pcts) == 1
            else f"{discount_pcts[0]}% to {discount_pcts[-1]}%"
        )
        return "only_discount", phrase
    if cashback_pcts and not discount_pcts and not has_non_pct:
        phrase = (
            f"{cashback_pcts[0]}%"
            if len(cashback_pcts) == 1
            else f"{cashback_pcts[0]}% to {cashback_pcts[-1]}%"
        )
        return "only_cashback", phrase
    if discount_pcts:
        if cashback_pcts:
            return "mixed", f"up to {discount_pcts[-1]}% off, cashback, and local perks"
        return "mixed", f"up to {discount_pcts[-1]}% off and local perks"
    if cashback_pcts:
        return "mixed", f"up to {cashback_pcts[-1]}% cashback and local perks"
    if catalog_mode == "sample_demo":
        return "mixed", "local rewards and perks"
    return "mixed", "local partner perks and savings"


def _join_natural_list(items: list[str], conj: str = "and") -> str:
    """Join a list of phrases in British English with commas and a conjunction."""
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} {conj} {items[1]}"
    return ", ".join(items[:-1]) + f", {conj} {items[-1]}"


def _parse_categories_arg(raw: str) -> tuple[list[str], bool]:
    """Parse comma-separated categories or 'all'/'mix'; returns (canonical_list, was_provided)."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return [], False
    tokens = [
        tok.strip().lower()
        for tok in cleaned.replace(";", ",").split(",")
        if tok.strip()
    ]
    if not tokens:
        return [], False
    if any(tok in ("all", "mix") for tok in tokens):
        return ["all"], True
    found: set[str] = set()
    for tok in tokens:
        if tok in _CATEGORY_DISPLAY_NAMES:
            found.add(tok)
        elif tok in _LEGACY_CATEGORY_MAP:
            found.update(_LEGACY_CATEGORY_MAP[tok])
    ordered = [cat for cat in _CANONICAL_CATEGORIES if cat in found]
    return ordered, True


def _coerce_saved_categories(raw: Any) -> list[str]:
    """Safely normalize persisted category list from rewards_state."""
    if not isinstance(raw, list):
        return []
    str_vals = [str(item).strip().lower() for item in raw if isinstance(item, str)]
    if "all" in str_vals:
        return ["all"]
    found: set[str] = set()
    for val in str_vals:
        if val in _CATEGORY_DISPLAY_NAMES:
            found.add(val)
        elif val in _LEGACY_CATEGORY_MAP:
            found.update(_LEGACY_CATEGORY_MAP[val])
    return [cat for cat in _CANONICAL_CATEGORIES if cat in found]


def _normalize_day_parts(raw_roles: Any) -> list[str]:
    """Order canonical itinerary day_parts chronologically, allowing up to two afternoon slots within 4 stops."""
    if not isinstance(raw_roles, (list, tuple, set)):
        return []
    found: set[str] = set()
    afternoon_count = 0
    for item in raw_roles:
        if not isinstance(item, str):
            continue
        norm = item.strip().lower()
        if norm in _ITINERARY_ROLE_LABELS:
            found.add(norm)
            if norm == "afternoon":
                afternoon_count += 1
    distinct = [role for role in _ITINERARY_ROLES if role in found]
    if len(distinct) > _MAX_ITINERARY_STOPS:
        return ["morning", "lunch", "afternoon", "dinner"]
    if afternoon_count >= 2 and len(distinct) < _MAX_ITINERARY_STOPS:
        idx = distinct.index("afternoon")
        distinct.insert(idx + 1, "afternoon")
    return distinct


def _parse_stop_count_arg(raw: Any) -> int:
    """Parse an optional desired stop count ("2", "3", or "4") into an integer (0 when unset/invalid)."""
    if isinstance(raw, bool) or raw is None:
        return 0
    if isinstance(raw, (int, float)):
        val = int(raw)
        return val if float(val) == float(raw) and val in (2, 3, 4) else 0
    cleaned = str(raw).strip()
    if cleaned in ("2", "3", "4"):
        return int(cleaned)
    return 0


def _parse_day_parts_arg(raw: str) -> tuple[list[str], bool]:
    """Parse comma-separated canonical itinerary day_parts; returns (ordered_roles, valid_found)."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return [], False
    tokens = [
        tok.strip().lower().replace("-", "_").replace(" ", "_")
        for tok in cleaned.replace(";", ",").split(",")
        if tok.strip()
    ]
    ordered = _normalize_day_parts(tokens)
    return ordered, bool(ordered)


def _coerce_saved_day_parts(raw: Any) -> list[str]:
    """Safely normalize persisted itinerary day_parts list from rewards_state."""
    return _normalize_day_parts(raw)


def _city_merchants(city_slug: str) -> list[dict[str, Any]]:
    """Return all active catalogue merchants belonging to city_slug."""
    return [m for m in _REWARDS_MERCHANTS if m["city"] == city_slug]


def _city_available_categories(city_slug: str) -> list[str]:
    """Return canonical category slugs present in city_slug in canonical display order."""
    present = {str(m["category"]) for m in _REWARDS_MERCHANTS if m["city"] == city_slug}
    return [cat for cat in _CANONICAL_CATEGORIES if cat in present]


def _format_categories_display_list(cat_slugs: list[str]) -> str:
    """Format canonical category slugs into human display names joined with commas and 'and'."""
    labels = [_CATEGORY_DISPLAY_NAMES[c] for c in cat_slugs if c in _CATEGORY_DISPLAY_NAMES]
    return _join_natural_list(labels)


def _format_categories_spoken_list(cat_slugs: list[str]) -> str:
    """Format canonical category slugs into lowercase spoken phrases."""
    if not cat_slugs:
        return "local businesses"
    labels = [_CATEGORY_SPOKEN_NAMES[c] for c in cat_slugs if c in _CATEGORY_SPOKEN_NAMES]
    return _join_natural_list(labels) if labels else "local businesses"


def _participating_cities_phrase() -> str:
    """Return natural comma-separated participating city names from active catalogue."""
    names = [str(meta["display_name"]) for meta in _REWARDS_CITIES.values()]
    if not names:
        return "our participating UK cities"
    return _join_natural_list(names)


def _default_city_slug() -> str:
    """Resolve active persona's default city slug from synced catalogue."""
    persona_id = str(context.state.get("persona_id") or "").strip().lower()
    for slug, meta in _REWARDS_CITIES.items():
        if persona_id in (meta.get("default_for_personas") or ()):
            return slug
    return next(iter(_REWARDS_CITIES))


def _nearest_city(
    lat: float, lng: float, *, require_merchants: bool = False
) -> tuple[str, float]:
    """Return (city_slug, distance_meters) for the closest participating city."""
    best_slug = next(iter(_REWARDS_CITIES))
    best_dist = float("inf")
    for slug, meta in _REWARDS_CITIES.items():
        if require_merchants and not _city_merchants(slug):
            continue
        dist = _haversine_meters(
            lat, lng, float(meta["center_lat"]), float(meta["center_lng"])
        )
        if dist < best_dist:
            best_dist = dist
            best_slug = slug
    return best_slug, best_dist


def _origin_key(origin: dict[str, Any]) -> str:
    """Build a stable coarse 3dp location key for Stage-1 confirmation and overview correlation."""
    lat_str = _format_coord_3dp(float(origin["lat"]))
    lng_str = _format_coord_3dp(float(origin["lng"]))
    src = str(origin["source"])
    if src == "browser":
        gid = _coerce_grant_id(origin.get("grant_id")) or 0
        return f"browser|{gid}|{lat_str}|{lng_str}"
    return f"{src}|{origin['area_label']}|{lat_str}|{lng_str}"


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
                if _city_merchants(slug):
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
        # Only persist in-area overrides so out-of-area probes never overwrite a valid confirmed area.
        if nearest_dist <= _OUT_OF_AREA_METERS and _city_merchants(nearest_slug):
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
    browser_grant_id = _coerce_grant_id(cust_loc.get("grant_id"))
    if (
        browser_lat is not None
        and browser_lng is not None
        and browser_grant_id is not None
    ):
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
                "grant_id": browser_grant_id,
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
    categories: list[str],
    city_display: str,
    area_label: str,
    location_source: str,
    mode_api: str,
    merchant_ids: list[str],
    items: dict[str, dict[str, Any]] | None = None,
    arrival_leg: dict[str, Any] | None = None,
    legs: list[dict[str, Any]] | None = None,
    weather: dict[str, Any] | None = None,
    sources: list[dict[str, str]] | None = None,
    selected_merchant_id: str = "",
    out_of_area_note: str = "",
    location_grant_id: int | None = None,
    origin_coords: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Assemble schema-compliant v2 Rewards ui_view_state payload with strict privacy invariants."""
    clean_cats = [c for c in _CANONICAL_CATEGORIES if c in set(categories)]
    legacy_cat = clean_cats[0] if len(clean_cats) == 1 else "all"
    payload: dict[str, Any] = {
        "page": "rewards",
        "rewards_view": view,
        "rewards_category": legacy_cat,
        "rewards_categories": clean_cats,
        "rewards_city": _safe_ui_text(city_display, 60),
        "rewards_area_label": _safe_ui_text(area_label, 120),
        "rewards_location_source": location_source,
        "rewards_travel_mode": mode_api,
        "rewards_sample_offers": (_REWARDS_CATALOG_MODE == "sample_demo"),
        "rewards_merchant_ids": merchant_ids[:6],
    }
    if (
        location_source == "browser"
        and isinstance(location_grant_id, int)
        and not isinstance(location_grant_id, bool)
    ):
        payload["rewards_location_grant_id"] = location_grant_id
    elif location_source in ("spoken", "persona") and isinstance(origin_coords, dict):
        o_lat = _as_finite_coord(origin_coords.get("lat"), -90.0, 90.0)
        o_lng = _as_finite_coord(origin_coords.get("lng"), -180.0, 180.0)
        if o_lat is not None and o_lng is not None:
            payload["rewards_origin_coords"] = {
                "lat": _quantize_coord_3dp(o_lat),
                "lng": _quantize_coord_3dp(o_lng),
            }
    if selected_merchant_id:
        payload["rewards_selected_merchant_id"] = selected_merchant_id
    if out_of_area_note:
        payload["rewards_out_of_area_note"] = _safe_ui_text(out_of_area_note, 180)
    if items:
        payload["rewards_items"] = items
    if arrival_leg is not None:
        payload["rewards_arrival_leg"] = arrival_leg
    if legs is not None:
        payload["rewards_itinerary_legs"] = legs[:5]
    if weather is not None:
        payload["rewards_weather"] = weather
    if sources:
        payload["maps_sources"] = sources[:_MAX_MAPS_SOURCES]
    return payload


def _format_item_entry(
    place_info: dict[str, Any],
    route_info: dict[str, Any],
    itinerary_role: str = "",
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
    if itinerary_role in _ITINERARY_ROLE_LABELS:
        entry["itinerary_role"] = itinerary_role
    return entry


def _format_travel_phrase(
    duration_minutes: int, mode_api: str, distance_status: str
) -> str:
    """Format spoken walking or driving time cleanly with natural English articles."""
    verb = "drive" if mode_api == "DRIVE" else "walk"
    dur_str = str(duration_minutes)
    article = (
        "an"
        if (dur_str in ("11", "18") or dur_str.startswith("8"))
        else "a"
    )
    prefix = f"about {article} " if distance_status != "live" else f"{article} "
    return f"{prefix}{duration_minutes}-minute {verb}"


def _format_hours_phrase(hours_text: str, hours_status: str, day_label: str = "") -> str:
    """Format natural spoken 12-hour hours clearly distinguishing live-verified vs typical hours."""
    if not day_label:
        day_suffix = ""
    elif day_label == "today":
        day_suffix = " today"
    else:
        day_suffix = f" on {day_label}"
    if hours_status == "closed":
        return f"closed{day_suffix}"
    spoken_hours = _format_spoken_hours(hours_text)
    if hours_status == "verified":
        return f"open {spoken_hours}{day_suffix}"
    return f"typical hours {spoken_hours} (unconfirmed)"


def _maps_disclosure(has_sources: bool) -> str:
    """Return concise voice attribution disclosure whenever Google Maps data supported the turn."""
    if not has_sources:
        return ""
    return " This uses Google Maps data; source links are in the Rewards panel."


# ---------------------------------------------------------------------------
# Conversational-first 4-stage dispatch and focused domain handlers
# ---------------------------------------------------------------------------


def _clear_last_itinerary(rewards_st: dict[str, Any]) -> None:
    """Clear persisted itinerary follow-up metadata consistently across state transitions."""
    rewards_st["last_itinerary_day_pref"] = ""
    rewards_st["last_itinerary_travel_mode"] = ""
    rewards_st["last_itinerary_categories"] = []
    rewards_st["last_itinerary_day_parts"] = []
    rewards_st["last_itinerary_roles"] = []
    rewards_st["last_itinerary_stop_ids"] = []
    rewards_st["last_itinerary_stop_count"] = 0


def _clear_transient_stage(rewards_st: dict[str, Any]) -> None:
    """Clear transient multi-turn stage, pending slots, itinerary follow-up flags, and proposed-city state."""
    rewards_st["stage"] = ""
    rewards_st["pending_intent"] = ""
    rewards_st["pending_day"] = ""
    rewards_st["pending_travel_mode"] = ""
    rewards_st["pending_categories"] = []
    rewards_st["pending_day_parts"] = []
    rewards_st["pending_stop_count"] = 0
    rewards_st["pending_proposed_city"] = ""
    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    _clear_last_itinerary(rewards_st)


def _save_pending_slots(
    rewards_st: dict[str, Any],
    *,
    stage: str,
    intent: str,
    day: str,
    travel_mode: str,
    categories: list[str],
    day_parts: list[str] | None = None,
    stop_count: int = 0,
    proposed_city: str = "",
) -> None:
    """Persist recoverable multi-turn intent and slots in rewards_state."""
    rewards_st["stage"] = stage
    rewards_st["pending_intent"] = intent
    rewards_st["pending_day"] = day
    rewards_st["pending_travel_mode"] = travel_mode
    rewards_st["pending_categories"] = list(categories)
    rewards_st["pending_day_parts"] = list(day_parts or [])
    rewards_st["pending_stop_count"] = _parse_stop_count_arg(stop_count)
    rewards_st["pending_proposed_city"] = proposed_city
    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    context.state["rewards_state"] = rewards_st


def _alternative_day_suggestion(day_label: str) -> str:
    """Suggest only days supported by day_preference (today, saturday, sunday) when all venues are closed."""
    if day_label == "Saturday":
        if _resolve_wall_clock_date().weekday() < 5:
            return "today or Sunday"
        return "Sunday"
    return "Saturday"


def _origin_coords_for_ui(origin: dict[str, Any]) -> dict[str, float] | None:
    """Return coarse 3dp origin coordinates ONLY for non-browser origins (never browser GPS)."""
    if str(origin.get("source") or "") not in ("spoken", "persona"):
        return None
    return {
        "lat": _quantize_coord_3dp(float(origin["lat"])),
        "lng": _quantize_coord_3dp(float(origin["lng"])),
    }


def _resolve_effective_intent(
    query: str,
    pending_intent: str,
    day_preference: str,
    stage: str,
    *,
    cats_provided: bool = False,
    day_parts_provided: bool = False,
    stop_count_provided: bool = False,
    pending_itinerary_extend: bool = False,
    location_confirmed: str = "",
) -> str:
    """Apply explicit intent precedence: explicit query > day_parts/stop_count > pending_intent > extend > inferred."""
    if query == "add_itinerary_stop":
        return "weekend_itinerary"
    if query in ("nearby_offers", "weekend_itinerary"):
        return query
    if day_parts_provided or stop_count_provided:
        return "weekend_itinerary"
    if pending_intent in ("nearby_offers", "weekend_itinerary"):
        return pending_intent
    if (
        stage == "itinerary_shown"
        and pending_itinerary_extend
        and cats_provided
        and location_confirmed != "no"
    ):
        return "weekend_itinerary"
    if day_preference in ("saturday", "sunday", "weekend") and stage not in (
        "offers_shown",
        "awaiting_categories",
    ):
        return "weekend_itinerary"
    return "nearby_offers"


def _handle_location_decline(
    rewards_st: dict[str, Any],
    stage: str,
    eff_intent: str,
    pre_day: str,
    pre_mode: str,
    pre_cats: list[str],
    pre_day_parts: list[str],
    pre_stop_count: int = 0,
) -> dict:
    """Handle location_confirmed='no' at awaiting_location or awaiting_proposed_city while preserving non-location slots."""
    context.state["unclear_count"] = "0"
    _save_pending_slots(
        rewards_st,
        stage="awaiting_location",
        intent=eff_intent,
        day=pre_day,
        travel_mode=pre_mode,
        categories=pre_cats,
        day_parts=pre_day_parts,
        stop_count=pre_stop_count,
        proposed_city="",
    )
    if stage == "awaiting_location":
        rewards_st["override_location"] = {}
        rewards_st["confirmed_origin_key"] = ""
        rewards_st["last_overview_ids"] = []
        context.state["rewards_state"] = rewards_st
        return {
            "agent_action": (
                "No problem. Which UK city, neighbourhood, or postcode are you near? "
                "You can also tap Use my location on the left if you prefer."
            )
        }
    return {
        "agent_action": (
            "No problem. Which UK city, neighbourhood, or postcode would you like to explore instead? "
            "You can also tap Use my location on the left if you prefer."
        )
    }


def _handle_itinerary_extend_reply(
    rewards_st: dict[str, Any],
    location_confirmed: str,
    city_slug: str,
) -> dict:
    """Handle bare yes/no or category-less follow-ups to a between-meal or single-stop itinerary upsell."""
    context.state["unclear_count"] = "0"
    if location_confirmed == "no":
        rewards_st["pending_itinerary_extend"] = False
        rewards_st["pending_day"] = ""
        rewards_st["pending_travel_mode"] = ""
        context.state["rewards_state"] = rewards_st
        return {
            "agent_action": (
                "No problem, I have left your walking plan as it is. "
                "Would you like more details on any of these stops, or help with anything else?"
            )
        }
    saved_cats = _coerce_saved_categories(rewards_st.get("selected_categories"))
    avail = _city_available_categories(city_slug)
    last_parts = _coerce_saved_day_parts(rewards_st.get("last_itinerary_day_parts"))
    is_lunch_dinner_gap = (
        "lunch" in last_parts
        and "dinner" in last_parts
        and "afternoon" not in last_parts
    )
    preferred_order = (
        ("activities", "shops", "coffee_and_bakery", "florists")
        if is_lunch_dinner_gap
        else ("activities", "shops", "coffee_and_bakery", "florists", "wellness")
    )
    suggestions = [
        _CATEGORY_DISPLAY_NAMES[c]
        for c in preferred_order
        if c in avail and c not in saved_cats
    ][:3]
    if not suggestions:
        suggestions = [
            _CATEGORY_DISPLAY_NAMES[c]
            for c in avail
            if c not in saved_cats and (not is_lunch_dinner_gap or c != "wellness")
        ][:3]
    sugg_text = _join_natural_list(suggestions, "or") if suggestions else "another local category"
    gap_phrase = "between lunch and dinner" if is_lunch_dinner_gap else "to extend your walk"
    return {
        "agent_action": (
            f"Sure, which category would you like to add {gap_phrase}? "
            f"We can add {sugg_text}, or you can say all."
        )
    }


def _handle_bare_confirmation_or_empty(
    rewards_st: dict[str, Any],
    stage: str,
    location_confirmed: str,
) -> tuple[str, dict | None]:
    """Handle bare yes/empty turns (declines are handled earlier in _dispatch_rewards)."""
    if location_confirmed == "yes":
        if stage == "awaiting_proposed_city":
            proposed_slug = str(rewards_st.get("pending_proposed_city") or "").strip()
            if proposed_slug in _REWARDS_CITIES and _city_merchants(proposed_slug):
                rewards_st["pending_proposed_city"] = ""
                context.state["rewards_state"] = rewards_st
                return str(_REWARDS_CITIES[proposed_slug]["display_name"]), None
            return "", _handle_unclear_in_stage(rewards_st)
        if stage == "awaiting_location":
            return "", None
        return "", _handle_unclear_in_stage(rewards_st)

    return "", _handle_unclear_in_stage(rewards_st)


def _sync_origin_change_and_revocation(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    city_slug: str,
) -> tuple[str, bool, list[str]]:
    """Persist browser revocation reset and origin-change invalidation directly onto rewards_state."""
    confirmed_origin_key = str(rewards_st.get("confirmed_origin_key") or "")
    was_browser = (
        str(rewards_st.get("last_origin_source") or "") == "browser"
        or confirmed_origin_key.startswith("browser|")
    )
    if was_browser and str(origin["source"]) == "persona":
        confirmed_origin_key = ""
        rewards_st["confirmed_origin_key"] = ""
        rewards_st["selected_categories"] = []
        rewards_st["last_overview_ids"] = []
        rewards_st["confirmed_day_key"] = ""
        rewards_st["confirmed_day_preference"] = ""
        rewards_st["stage"] = ""
        rewards_st["pending_proposed_city"] = ""
        rewards_st["pending_day"] = ""
        rewards_st["pending_travel_mode"] = ""
        rewards_st["pending_day_parts"] = []
        rewards_st["pending_stop_count"] = 0
        rewards_st["pending_itinerary_extend"] = False
        rewards_st["pending_itinerary_retry"] = False
        _clear_last_itinerary(rewards_st)
        rewards_st["last_origin_source"] = "persona"
        context.state["rewards_state"] = rewards_st

    cur_origin_key = _origin_key(origin)
    origin_changed = bool(confirmed_origin_key) and (cur_origin_key != confirmed_origin_key)
    city_avail_cats = _city_available_categories(city_slug)
    if origin_changed:
        rewards_st["last_overview_ids"] = []
        rewards_st["pending_itinerary_extend"] = False
        rewards_st["pending_itinerary_retry"] = False
        if str(rewards_st.get("stage") or "") == "itinerary_shown":
            rewards_st["pending_day"] = ""
            rewards_st["pending_travel_mode"] = ""
            rewards_st["pending_stop_count"] = 0
        _clear_last_itinerary(rewards_st)
        saved_cats = _coerce_saved_categories(rewards_st.get("selected_categories"))
        if (
            saved_cats
            and saved_cats != ["all"]
            and not any(c in city_avail_cats for c in saved_cats)
        ):
            rewards_st["selected_categories"] = []
        context.state["rewards_state"] = rewards_st
    return cur_origin_key, origin_changed, city_avail_cats


def _auto_add_day_part_categories(
    city_slug: str,
    day_key: str,
    eff_categories: list[str],
    eff_day_parts: list[str],
    *,
    target_stops: int = 0,
) -> list[str]:
    """Include qualifying meal, cafe, or between-meal non-food categories only when open venues exist."""
    if not eff_categories or eff_categories == ["all"]:
        return eff_categories
    city_open = [
        m
        for m in _city_merchants(city_slug)
        if str(m["fallback_hours_by_day"][day_key]).lower() != "closed"
    ]
    merged = set(eff_categories)
    requested = set(eff_day_parts)

    if "dinner" in requested:
        has_dinner_now = any(
            str(m["category"]) in merged
            and str(m["category"]) in _HEAVY_FOOD_CATEGORIES
            and _is_dinner_suitable(m, day_key)
            for m in city_open
        )
        if not has_dinner_now:
            for cand_cat in ("dining", "food_markets"):
                if any(
                    str(m["category"]) == cand_cat and _is_dinner_suitable(m, day_key)
                    for m in city_open
                ):
                    merged.add(cand_cat)
                    break
    if "lunch" in requested and not (merged & _HEAVY_FOOD_CATEGORIES):
        for cand_cat in ("dining", "food_markets"):
            if any(str(m["category"]) == cand_cat for m in city_open):
                merged.add(cand_cat)
                break

    if "morning" in requested:
        has_morning_now = any(
            str(m["category"]) in merged and _is_morning_suitable(m, day_key)
            for m in city_open
        )
        if not has_morning_now and any(
            str(m["category"]) == "coffee_and_bakery" and _is_morning_suitable(m, day_key)
            for m in city_open
        ):
            merged.add("coffee_and_bakery")

    if "lunch" in requested and "dinner" in requested:
        non_aft_count = sum(1 for r in eff_day_parts if r != "afternoon")
        target_aft_need = (target_stops - non_aft_count) if target_stops >= 3 else 0
        needed_afternoon = min(
            2, max(eff_day_parts.count("afternoon"), target_aft_need)
        )
        if needed_afternoon > 0:
            open_non_workout_cats = {
                c
                for c in ("activities", "shops", "florists")
                if c in merged and any(str(m["category"]) == c for m in city_open)
            }
            for cand_cat in ("activities", "shops", "florists"):
                if len(open_non_workout_cats) >= needed_afternoon:
                    break
                if cand_cat not in merged and any(
                    str(m["category"]) == cand_cat for m in city_open
                ):
                    merged.add(cand_cat)
                    open_non_workout_cats.add(cand_cat)

    return [c for c in _CANONICAL_CATEGORIES if c in merged]


def _expand_active_roles_for_stop_count(
    active_roles: list[str],
    target_stops: int,
    eff_categories: list[str],
) -> list[str]:
    """Preserve active itinerary roles when expanding or shrinking via stop_count."""
    if target_stops <= len(active_roles):
        return list(active_roles)
    if "lunch" in active_roles and "dinner" in active_roles:
        expanded = list(active_roles)
        if "afternoon" not in expanded:
            lunch_idx = expanded.index("lunch")
            expanded.insert(lunch_idx + 1, "afternoon")
        return expanded
    expanded = list(active_roles)
    has_food_cat = (
        not eff_categories
        or eff_categories == ["all"]
        or any(c in _FOOD_CATEGORIES for c in eff_categories)
    )
    missing_order = (
        ("late_morning", "afternoon", "morning", "lunch")
        if has_food_cat
        else ("late_morning", "afternoon", "morning")
    )
    for role in missing_order:
        if len(expanded) >= target_stops:
            break
        if role not in expanded:
            expanded.append(role)
    if len(expanded) < target_stops and expanded.count("afternoon") < 2:
        expanded.append("afternoon")
    return _normalize_day_parts(expanded)


def _merge_category_filters(base_cats: list[str], added_cats: list[str]) -> list[str]:
    """Union two canonical category lists while preserving ['all'] precedence."""
    if base_cats == ["all"] or added_cats == ["all"]:
        return ["all"]
    merged = set(base_cats) | set(added_cats)
    return [c for c in _CANONICAL_CATEGORIES if c in merged]


def _resolve_effective_slots(
    rewards_st: dict[str, Any],
    query: str,
    eff_intent: str,
    parsed_cats: list[str],
    cats_provided: bool,
    parsed_day_parts: list[str],
    day_parts_provided: bool,
    parsed_stop_count: int,
    stop_count_provided: bool,
    travel_mode: str,
    day_preference: str,
    location_confirmed: str,
    origin_changed: bool,
    city_slug: str,
    *,
    has_named_stop: bool = False,
) -> tuple[str, str, list[str], list[str], list[str], list[str], int, bool]:
    """Resolve travel mode, day, categories, carryover, locked stops, day_parts, stop_count, and day_changed."""
    stage = str(rewards_st.get("stage") or "")
    pending_day = str(rewards_st.get("pending_day") or "")
    pending_mode = str(rewards_st.get("pending_travel_mode") or "")
    pending_cats = _coerce_saved_categories(rewards_st.get("pending_categories"))
    pending_day_parts = _coerce_saved_day_parts(rewards_st.get("pending_day_parts"))
    pending_stop_count = _parse_stop_count_arg(rewards_st.get("pending_stop_count"))
    saved_cats = _coerce_saved_categories(rewards_st.get("selected_categories"))
    confirmed_day_key = str(rewards_st.get("confirmed_day_key") or "")
    confirmed_day_pref = str(rewards_st.get("confirmed_day_preference") or "")
    last_itin_day = str(rewards_st.get("last_itinerary_day_pref") or "")
    last_itin_mode = str(rewards_st.get("last_itinerary_travel_mode") or "")
    last_itin_cats = _coerce_saved_categories(rewards_st.get("last_itinerary_categories"))
    last_itin_day_parts = _coerce_saved_day_parts(
        rewards_st.get("last_itinerary_day_parts")
    )
    last_itin_roles = _coerce_saved_day_parts(rewards_st.get("last_itinerary_roles"))
    last_itin_stop_count = _parse_stop_count_arg(
        rewards_st.get("last_itinerary_stop_count")
    )
    last_itin_stop_ids = [
        str(x)
        for x in (rewards_st.get("last_itinerary_stop_ids") or [])
        if isinstance(x, str)
    ]
    pending_extend = bool(rewards_st.get("pending_itinerary_extend"))
    pending_retry = bool(rewards_st.get("pending_itinerary_retry"))
    overview_ids = [
        str(x)
        for x in (rewards_st.get("last_overview_ids") or [])
        if isinstance(x, str)
    ]

    if day_preference and confirmed_day_key:
        explicit_day_key, _, _ = _resolve_target_day(day_preference)
        day_changed = explicit_day_key != confirmed_day_key
    else:
        day_changed = False

    same_origin_itinerary = (
        not origin_changed
        and stage == "itinerary_shown"
        and eff_intent == "weekend_itinerary"
    )
    has_saved_itinerary = (
        not origin_changed
        and eff_intent == "weekend_itinerary"
        and bool(last_itin_stop_ids)
        and bool(last_itin_roles)
    )
    is_itinerary_extend = (
        same_origin_itinerary
        and pending_extend
        and not query
        and cats_provided
        and location_confirmed != "no"
    )
    is_explicit_add_stop = (
        query == "add_itinerary_stop"
        and has_saved_itinerary
        and location_confirmed != "no"
        and not day_changed
    )
    # Adding a meal, time of day, or extra stops preserves an active itinerary even after a browsing side-question.
    is_day_part_add = (
        has_saved_itinerary
        and not query
        and day_parts_provided
        and location_confirmed != "no"
        and not day_changed
    )
    is_stop_expand = (
        has_saved_itinerary
        and not query
        and stop_count_provided
        and location_confirmed != "no"
        and not day_changed
    )
    is_itinerary_retry = (
        same_origin_itinerary
        and pending_retry
        and not cats_provided
        and not day_parts_provided
        and not stop_count_provided
    )
    is_additive_followup = (
        is_itinerary_extend
        or is_day_part_add
        or is_stop_expand
        or is_explicit_add_stop
    )

    use_pending_day_mode = stage != "itinerary_shown" or is_itinerary_extend
    eff_travel_mode = travel_mode or (pending_mode if use_pending_day_mode else "")
    if not eff_travel_mode and (is_additive_followup or is_itinerary_retry) and last_itin_mode:
        eff_travel_mode = last_itin_mode

    eff_day = day_preference or (pending_day if use_pending_day_mode else "")
    if not eff_day and (is_additive_followup or is_itinerary_retry) and last_itin_day:
        eff_day = last_itin_day
    elif (
        not eff_day
        and eff_intent == "weekend_itinerary"
        and stage == "offers_shown"
        and overview_ids
        and not origin_changed
        and confirmed_day_pref
    ):
        eff_day = confirmed_day_pref

    eff_stop_count = parsed_stop_count or (
        pending_stop_count if use_pending_day_mode else 0
    )
    if is_explicit_add_stop and not eff_stop_count and not day_parts_provided:
        eff_stop_count = min(_MAX_ITINERARY_STOPS, len(last_itin_stop_ids) + 1)
    if not eff_stop_count and is_itinerary_retry and last_itin_stop_count:
        eff_stop_count = last_itin_stop_count

    resolved_day_key, _, _ = _resolve_target_day(eff_day)
    if confirmed_day_key and resolved_day_key != confirmed_day_key:
        day_changed = True
        overview_ids = []
        last_itin_stop_ids = []

    itin_base_cats = last_itin_cats or saved_cats
    if is_additive_followup:
        if cats_provided:
            eff_categories = _merge_category_filters(itin_base_cats, parsed_cats)
        elif stage == "offers_shown" and saved_cats:
            # Merge categories from a recent browsing side-question (e.g. presents) with the active trip.
            eff_categories = _merge_category_filters(itin_base_cats, saved_cats)
        elif is_explicit_add_stop and not day_parts_provided and not has_named_stop:
            eff_categories = ["all"]
        else:
            eff_categories = list(itin_base_cats)
    elif cats_provided:
        eff_categories = parsed_cats
    elif pending_cats:
        eff_categories = pending_cats
    elif saved_cats:
        eff_categories = saved_cats
    else:
        eff_categories = []

    if is_day_part_add or (is_explicit_add_stop and day_parts_provided):
        eff_day_parts = _normalize_day_parts(list(last_itin_roles) + list(parsed_day_parts))
    elif is_stop_expand or is_explicit_add_stop:
        eff_day_parts = _expand_active_roles_for_stop_count(
            last_itin_roles,
            eff_stop_count or min(_MAX_ITINERARY_STOPS, len(last_itin_roles) + 1),
            eff_categories,
        )
    elif is_itinerary_extend:
        eff_day_parts = _normalize_day_parts(
            list(last_itin_day_parts)
            + (list(parsed_day_parts) if day_parts_provided else [])
        )
    elif day_parts_provided:
        eff_day_parts = list(parsed_day_parts)
    elif pending_day_parts:
        eff_day_parts = list(pending_day_parts)
    elif is_itinerary_retry:
        eff_day_parts = list(last_itin_day_parts)
    else:
        eff_day_parts = []

    is_pending_gap_prompt = (
        stage == "itinerary_shown"
        and pending_extend
        and location_confirmed != "no"
        and not origin_changed
        and not query
        and not cats_provided
        and day_parts_provided
        and parsed_day_parts == ["afternoon"]
        and not stop_count_provided
        and bool(saved_cats)
        and saved_cats != ["all"]
        and all(c in _FOOD_CATEGORIES for c in saved_cats)
    )
    explicit_cats_for_request = cats_provided or (
        not is_additive_followup and bool(pending_cats)
    )
    wants_between_meal_broaden = (
        eff_intent == "weekend_itinerary"
        and "lunch" in eff_day_parts
        and "dinner" in eff_day_parts
        and ("afternoon" in eff_day_parts or eff_stop_count >= 3)
    )
    if (
        not explicit_cats_for_request
        and not is_pending_gap_prompt
        and not is_itinerary_retry
    ):
        if is_day_part_add or (is_explicit_add_stop and day_parts_provided):
            eff_categories = _auto_add_day_part_categories(
                city_slug,
                resolved_day_key,
                eff_categories,
                eff_day_parts if wants_between_meal_broaden else parsed_day_parts,
                target_stops=eff_stop_count,
            )
        elif wants_between_meal_broaden:
            eff_categories = _auto_add_day_part_categories(
                city_slug,
                resolved_day_key,
                eff_categories,
                eff_day_parts,
                target_stops=eff_stop_count,
            )

    same_day_origin = not origin_changed and not day_changed
    locked_ids: list[str] = []
    if (
        same_day_origin
        and (is_additive_followup or is_itinerary_retry)
        and last_itin_stop_ids
    ):
        prioritized = list(last_itin_stop_ids)
        target_plan_len = max(len(eff_day_parts), eff_stop_count)
        if is_additive_followup and (
            is_itinerary_extend or len(last_itin_stop_ids) < target_plan_len
        ):
            locked_ids = list(last_itin_stop_ids)
    elif same_day_origin:
        prioritized = overview_ids
    else:
        prioritized = []
    return (
        eff_travel_mode,
        eff_day,
        eff_categories,
        prioritized,
        locked_ids,
        eff_day_parts,
        eff_stop_count,
        day_changed,
    )


def _dispatch_rewards(
    rewards_st: dict[str, Any],
    query: str,
    categories_raw: str,
    location_override: str,
    location_confirmed: str,
    travel_mode: str,
    day_preference: str,
    day_parts_raw: str,
    stop_count_raw: str,
    merchant_name: str,
) -> dict:
    """Run explicit precedence dispatch and the 4-stage conversational discovery state machine."""
    # Step 0: Immediate non-discovery intents (never blocked by Stage 1 or Stage 2 prompts).
    if query == "source_info":
        context.state["unclear_count"] = "0"
        return _handle_source_info()
    if query == "merchant_details" or (merchant_name and query != "add_itinerary_stop"):
        context.state["unclear_count"] = "0"
        return _handle_merchant_details(
            rewards_st, merchant_name, location_override, travel_mode, day_preference
        )

    stage = str(rewards_st.get("stage") or "")
    parsed_cats, cats_provided = _parse_categories_arg(categories_raw)
    parsed_day_parts, day_parts_provided = _parse_day_parts_arg(day_parts_raw)
    parsed_stop_count = _parse_stop_count_arg(stop_count_raw)
    stop_count_provided = parsed_stop_count > 0
    has_other_slot = bool(
        query
        or cats_provided
        or day_parts_provided
        or stop_count_provided
        or location_override
        or travel_mode
        or day_preference
    )

    pending_intent = str(rewards_st.get("pending_intent") or "")
    pending_day = str(rewards_st.get("pending_day") or "")
    pending_mode = str(rewards_st.get("pending_travel_mode") or "")
    pending_cats = _coerce_saved_categories(rewards_st.get("pending_categories"))
    pending_day_parts = _coerce_saved_day_parts(rewards_st.get("pending_day_parts"))
    pending_stop_count = _parse_stop_count_arg(rewards_st.get("pending_stop_count"))
    pending_extend = bool(rewards_st.get("pending_itinerary_extend"))
    eff_intent = _resolve_effective_intent(
        query,
        pending_intent,
        day_preference,
        stage,
        cats_provided=cats_provided,
        day_parts_provided=day_parts_provided,
        stop_count_provided=stop_count_provided,
        pending_itinerary_extend=pending_extend,
        location_confirmed=location_confirmed,
    )
    carry_itinerary_pending = stage != "itinerary_shown" or (
        pending_extend
        and not query
        and not location_override
        and cats_provided
        and location_confirmed != "no"
    )
    pre_day = day_preference or (pending_day if carry_itinerary_pending else "")
    pre_mode = travel_mode or (pending_mode if carry_itinerary_pending else "")
    pre_cats = parsed_cats if cats_provided else pending_cats
    pre_day_parts = parsed_day_parts if day_parts_provided else pending_day_parts
    pre_stop_count = parsed_stop_count or (
        pending_stop_count if carry_itinerary_pending else 0
    )

    effective_override = location_override
    if (
        location_confirmed == "no"
        and not effective_override
        and stage in ("awaiting_location", "awaiting_proposed_city")
    ):
        return _handle_location_decline(
            rewards_st,
            stage,
            eff_intent,
            pre_day,
            pre_mode,
            pre_cats,
            pre_day_parts,
            pre_stop_count,
        )
    is_bare_extend_candidate = (
        stage == "itinerary_shown"
        and pending_extend
        and not has_other_slot
        and location_confirmed in ("yes", "no")
    )
    if not has_other_slot and not is_bare_extend_candidate:
        proposed_override, immediate = _handle_bare_confirmation_or_empty(
            rewards_st, stage, location_confirmed
        )
        if immediate is not None:
            return immediate
        if proposed_override:
            effective_override = proposed_override
    elif (
        location_confirmed == "yes"
        and not effective_override
        and stage == "awaiting_proposed_city"
    ):
        proposed_slug = str(rewards_st.get("pending_proposed_city") or "").strip()
        if proposed_slug in _REWARDS_CITIES and _city_merchants(proposed_slug):
            rewards_st["pending_proposed_city"] = ""
            context.state["rewards_state"] = rewards_st
            effective_override = str(_REWARDS_CITIES[proposed_slug]["display_name"])

    mode_api = "DRIVE" if pre_mode == "driving" else "WALK"

    origin, geo_sources, err_msg = _resolve_origin(effective_override, rewards_st)
    if err_msg or origin is None:
        _save_pending_slots(
            rewards_st,
            stage="awaiting_location",
            intent=eff_intent,
            day=pre_day,
            travel_mode=pre_mode,
            categories=pre_cats,
            day_parts=pre_day_parts,
            stop_count=pre_stop_count,
        )
        return {"agent_action": err_msg}

    if float(origin["nearest_dist_m"]) > _OUT_OF_AREA_METERS:
        context.state["unclear_count"] = "0"
        return _handle_out_of_area(
            rewards_st,
            origin,
            geo_sources,
            eff_intent,
            pre_day,
            pre_mode,
            pre_cats,
            pre_day_parts,
            mode_api,
            pre_stop_count,
        )

    city_slug = str(origin["city_slug"])
    if not _city_merchants(city_slug):
        context.state["unclear_count"] = "0"
        return _handle_zero_merchant_city(
            rewards_st,
            origin,
            geo_sources,
            eff_intent,
            pre_day,
            pre_mode,
            pre_cats,
            pre_day_parts,
            mode_api,
            pre_stop_count,
        )

    cur_origin_key, origin_changed, city_avail_cats = _sync_origin_change_and_revocation(
        rewards_st, origin, city_slug
    )
    # Re-read stage and extend flags AFTER revocation/origin sync so revoked browser state never bypasses Stage 1.
    cur_stage = str(rewards_st.get("stage") or "")
    cur_pending_extend = bool(rewards_st.get("pending_itinerary_extend"))

    if is_bare_extend_candidate:
        if cur_stage == "itinerary_shown" and cur_pending_extend and not origin_changed:
            return _handle_itinerary_extend_reply(rewards_st, location_confirmed, city_slug)
        if not str(rewards_st.get("confirmed_origin_key") or "") and str(origin["source"]) != "browser":
            context.state["unclear_count"] = "0"
            return _handle_location_prompt(
                rewards_st, origin, eff_intent, pre_day, pre_mode, [], []
            )
        return _handle_unclear_in_stage(rewards_st)

    if cur_stage == "itinerary_shown" and cur_pending_extend and location_confirmed == "no":
        rewards_st["pending_itinerary_extend"] = False
        rewards_st["pending_day"] = ""
        rewards_st["pending_travel_mode"] = ""
        rewards_st["pending_stop_count"] = 0
        cur_pending_extend = False
        context.state["rewards_state"] = rewards_st

    (
        eff_travel_mode,
        eff_day,
        eff_categories,
        prioritized,
        locked_ids,
        eff_day_parts,
        eff_stop_count,
        day_changed,
    ) = _resolve_effective_slots(
        rewards_st,
        query,
        eff_intent,
        parsed_cats,
        cats_provided,
        parsed_day_parts,
        day_parts_provided,
        parsed_stop_count,
        stop_count_provided,
        travel_mode,
        day_preference,
        location_confirmed,
        origin_changed,
        city_slug,
        has_named_stop=bool(merchant_name),
    )

    # Category-less between-meal day_parts follow-up on a food-only plan prompts for which category to add.
    if (
        cur_stage == "itinerary_shown"
        and cur_pending_extend
        and location_confirmed != "no"
        and not origin_changed
        and not query
        and not cats_provided
        and day_parts_provided
        and parsed_day_parts == ["afternoon"]
        and not stop_count_provided
        and bool(eff_categories)
        and eff_categories != ["all"]
        and all(c in _FOOD_CATEGORIES for c in eff_categories)
    ):
        if day_preference:
            rewards_st["pending_day"] = day_preference
        if travel_mode:
            rewards_st["pending_travel_mode"] = travel_mode
        if day_preference or travel_mode:
            context.state["rewards_state"] = rewards_st
        return _handle_itinerary_extend_reply(rewards_st, "yes", city_slug)

    if day_changed:
        rewards_st["last_overview_ids"] = []
        rewards_st["last_itinerary_stop_ids"] = []
        context.state["rewards_state"] = rewards_st

    confirmed_origin_key = str(rewards_st.get("confirmed_origin_key") or "")
    location_answered = (
        bool(effective_override)
        or str(origin["source"]) == "browser"
        or (cur_stage == "awaiting_location" and location_confirmed == "yes")
        or (bool(confirmed_origin_key) and confirmed_origin_key == cur_origin_key)
    )
    if not location_answered:
        context.state["unclear_count"] = "0"
        return _handle_location_prompt(
            rewards_st,
            origin,
            eff_intent,
            eff_day,
            eff_travel_mode,
            pre_cats,
            pre_day_parts,
            eff_stop_count,
        )

    # Persist confirmed_origin_key immediately upon passing Stage 1 so multi-turn follow-ups never loop back.
    rewards_st["confirmed_origin_key"] = cur_origin_key
    rewards_st["last_origin_source"] = str(origin["source"])
    rewards_st["pending_proposed_city"] = ""
    context.state["rewards_state"] = rewards_st

    explicit_include_ids: list[str] = []
    if query == "add_itinerary_stop":
        saved_stop_ids = [
            str(x)
            for x in (rewards_st.get("last_itinerary_stop_ids") or [])
            if isinstance(x, str)
        ]
        if merchant_name:
            added_m = _match_merchant_by_name(merchant_name, city_slug)
            if added_m is None or str(added_m["city"]) != city_slug:
                city_display = str(_REWARDS_CITIES[city_slug]["display_name"])
                return {
                    "agent_action": (
                        f"I could not find {merchant_name} among our participating stops in {city_display}. "
                        "Would you like to add another nearby stop to your walking itinerary?"
                    )
                }
            added_id = str(added_m["id"])
            if not origin_changed and not day_changed and added_id in saved_stop_ids:
                return {
                    "agent_action": (
                        f"{added_m['name']} is already on your walking itinerary. "
                        "Would you like to add a different nearby stop instead?"
                    )
                }
            added_cat = str(added_m["category"])
            eff_categories = _merge_category_filters(eff_categories, [added_cat])
            if added_id not in locked_ids:
                locked_ids.append(added_id)
            explicit_include_ids.append(added_id)
        elif (
            not origin_changed
            and not day_changed
            and not day_parts_provided
            and len(saved_stop_ids) >= _MAX_ITINERARY_STOPS
        ):
            return {
                "agent_action": (
                    "Your walking itinerary already has 4 stops, which is the maximum for one route. "
                    "Would you like to swap out one of the stops or start a new itinerary?"
                )
            }

    if not eff_categories:
        context.state["unclear_count"] = "0"
        return _handle_category_prompt(
            rewards_st,
            origin,
            geo_sources,
            eff_intent,
            eff_day,
            eff_travel_mode,
            eff_day_parts,
            city_avail_cats,
            pending_stop_count=eff_stop_count,
            unrecognised_category=cats_provided,
        )

    if eff_categories == ["all"]:
        active_filter_cats: list[str] = []
    else:
        valid_cats = [c for c in eff_categories if c in city_avail_cats]
        if not valid_cats:
            context.state["unclear_count"] = "0"
            return _handle_unavailable_categories(
                rewards_st,
                origin,
                geo_sources,
                eff_intent,
                eff_day,
                eff_travel_mode,
                eff_day_parts,
                eff_categories,
                city_avail_cats,
                pending_stop_count=eff_stop_count,
            )
        active_filter_cats = valid_cats
        eff_categories = valid_cats

    # Execution branch: both location and categories confirmed -> branch BEFORE Stage 3.
    context.state["unclear_count"] = "0"
    rewards_st["selected_categories"] = list(eff_categories)
    rewards_st["pending_intent"] = ""
    rewards_st["pending_day"] = ""
    rewards_st["pending_travel_mode"] = ""
    rewards_st["pending_categories"] = []
    rewards_st["pending_day_parts"] = []
    rewards_st["pending_stop_count"] = 0
    rewards_st["pending_proposed_city"] = ""
    context.state["rewards_state"] = rewards_st

    if eff_intent == "weekend_itinerary":
        return _handle_weekend_itinerary(
            rewards_st,
            origin,
            geo_sources,
            active_filter_cats,
            eff_travel_mode,
            eff_day,
            prioritized,
            eff_day_parts,
            target_stops=eff_stop_count,
            locked_ids=locked_ids,
            explicit_include_ids=explicit_include_ids,
        )
    return _handle_nearby_offers(
        rewards_st,
        origin,
        geo_sources,
        active_filter_cats,
        eff_travel_mode,
        eff_day,
    )


def _handle_location_prompt(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    eff_intent: str,
    eff_day: str,
    eff_travel_mode: str,
    pending_cats: list[str],
    pending_day_parts: list[str],
    pending_stop_count: int = 0,
) -> dict:
    """Stage 1: Preview default city on screen and confirm the caller's UK area."""
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    rewards_st["stage"] = "awaiting_location"
    rewards_st["pending_intent"] = eff_intent
    rewards_st["pending_day"] = eff_day
    rewards_st["pending_travel_mode"] = eff_travel_mode
    rewards_st["pending_categories"] = list(pending_cats)
    rewards_st["pending_day_parts"] = list(pending_day_parts)
    rewards_st["pending_stop_count"] = _parse_stop_count_arg(pending_stop_count)
    rewards_st["last_origin_source"] = str(origin["source"])
    context.state["rewards_state"] = rewards_st

    _emit_ui_view(
        _build_rewards_ui_payload(
            view="nearby",
            categories=[],
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api="DRIVE" if eff_travel_mode == "driving" else "WALK",
            merchant_ids=[
                str(m["id"]) for m in _city_merchants(city_slug)[:_MAX_NEARBY_CANDIDATES]
            ],
        )
    )
    return {
        "agent_action": (
            f"I can check your Cloudbank local rewards. Are you around {origin['area_label']} today, "
            "or somewhere else in the UK? You can also tap Use my location on the left if you prefer."
        )
    }


def _handle_category_prompt(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    eff_intent: str,
    eff_day: str,
    eff_travel_mode: str,
    pending_day_parts: list[str],
    available_cats: list[str],
    *,
    pending_stop_count: int = 0,
    unrecognised_category: bool = False,
) -> dict:
    """Stage 2: Update Rewards UI for the confirmed area and suggest available city categories."""
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    rewards_st["stage"] = "awaiting_categories"
    rewards_st["pending_intent"] = eff_intent
    rewards_st["pending_day"] = eff_day
    rewards_st["pending_travel_mode"] = eff_travel_mode
    rewards_st["pending_categories"] = []
    rewards_st["pending_day_parts"] = list(pending_day_parts)
    rewards_st["pending_stop_count"] = _parse_stop_count_arg(pending_stop_count)
    context.state["rewards_state"] = rewards_st

    _emit_ui_view(
        _build_rewards_ui_payload(
            view="itinerary" if eff_intent == "weekend_itinerary" else "nearby",
            categories=[],
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api="DRIVE" if eff_travel_mode == "driving" else "WALK",
            merchant_ids=[
                str(m["id"]) for m in _city_merchants(city_slug)[:_MAX_NEARBY_CANDIDATES]
            ],
            sources=geo_sources,
        )
    )
    cats_text = _format_categories_display_list(available_cats)
    itinerary_hint = (
        " for your walking itinerary" if eff_intent == "weekend_itinerary" else ""
    )
    if unrecognised_category:
        return {
            "agent_action": (
                f"I don't have that category listed in {origin['area_label']}. "
                f"Locally we have {cats_text}. You can pick one, combine a few, or say all."
                f"{_maps_disclosure(bool(geo_sources))}"
            )
        }
    return {
        "agent_action": (
            f"Great, I've set your area to {origin['area_label']}. "
            f"Which categories are you interested in{itinerary_hint}? "
            f"Locally we have {cats_text}. You can pick one, combine a few, or say all."
            f"{_maps_disclosure(bool(geo_sources))}"
        )
    }


def _handle_unavailable_categories(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    eff_intent: str,
    eff_day: str,
    eff_travel_mode: str,
    pending_day_parts: list[str],
    requested_cats: list[str],
    available_cats: list[str],
    *,
    pending_stop_count: int = 0,
) -> dict:
    """Report cleanly when requested canonical categories have zero venues in the active city."""
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    rewards_st["stage"] = "awaiting_categories"
    rewards_st["pending_intent"] = eff_intent
    rewards_st["pending_day"] = eff_day
    rewards_st["pending_travel_mode"] = eff_travel_mode
    rewards_st["pending_categories"] = []
    rewards_st["pending_day_parts"] = list(pending_day_parts)
    rewards_st["pending_stop_count"] = _parse_stop_count_arg(pending_stop_count)
    context.state["rewards_state"] = rewards_st

    _emit_ui_view(
        _build_rewards_ui_payload(
            view="nearby",
            categories=requested_cats,
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api="DRIVE" if eff_travel_mode == "driving" else "WALK",
            merchant_ids=[],
            sources=geo_sources,
        )
    )
    req_label = _format_categories_spoken_list(requested_cats)
    avail_text = _format_categories_display_list(available_cats)
    return {
        "agent_action": (
            f"There aren't any participating {req_label} listed in {city_meta['display_name']} right now. "
            f"Locally we have {avail_text}. Which would you like to explore, or would you like to see all?"
            f"{_maps_disclosure(bool(geo_sources))}"
        )
    }


def _handle_zero_merchant_city(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    eff_intent: str,
    eff_day: str,
    eff_travel_mode: str,
    pending_cats: list[str],
    pending_day_parts: list[str],
    mode_api: str,
    pending_stop_count: int = 0,
) -> dict:
    """Immediately report when a valid catalogue city currently lists zero participating offers."""
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    nearest_slug, _ = _nearest_city(
        float(origin["lat"]), float(origin["lng"]), require_merchants=True
    )
    nearest_name = str(_REWARDS_CITIES[nearest_slug]["display_name"])
    has_alternative = nearest_slug != city_slug and bool(_city_merchants(nearest_slug))
    _save_pending_slots(
        rewards_st,
        stage="awaiting_proposed_city" if has_alternative else "awaiting_location",
        intent=eff_intent,
        day=eff_day,
        travel_mode=eff_travel_mode,
        categories=pending_cats,
        day_parts=pending_day_parts,
        stop_count=pending_stop_count,
        proposed_city=nearest_slug if has_alternative else "",
    )
    note = (
        f"No participating partners listed in {city_meta['display_name']} right now. "
        f"Nearest participating city: {nearest_name}."
    )
    _emit_ui_view(
        _build_rewards_ui_payload(
            view="itinerary" if eff_intent == "weekend_itinerary" else "nearby",
            categories=[],
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=[],
            sources=geo_sources,
            out_of_area_note=note,
        )
    )
    if has_alternative:
        return {
            "agent_action": (
                f"There aren't any participating Cloudbank local offers listed in {city_meta['display_name']} right now. "
                f"The closest participating city with offers is {nearest_name}. "
                f"Would you like to explore local offers in {nearest_name} instead?{_maps_disclosure(bool(geo_sources))}"
            )
        }
    return {
        "agent_action": (
            f"There aren't any participating Cloudbank local offers listed in {city_meta['display_name']} right now."
            f"{_maps_disclosure(bool(geo_sources))}"
        )
    }


def _handle_source_info() -> dict:
    """Explain offer catalogue provenance and Google Maps live enrichment clearly."""
    summary_kind, spoken_summary = _catalogue_spoken_summary(
        _REWARDS_MERCHANTS, _REWARDS_CATALOG_MODE
    )
    cities_phrase = _participating_cities_phrase()
    current_ui = dict(context.state.get("ui_view_state") or {})
    if current_ui.get("page") != "rewards":
        default_slug = _default_city_slug()
        city_meta = _REWARDS_CITIES[default_slug]
        _emit_ui_view(
            _build_rewards_ui_payload(
                view="nearby",
                categories=[],
                city_display=str(city_meta["display_name"]),
                area_label=str(city_meta["area_label"]),
                location_source="persona",
                origin_coords={
                    "lat": _quantize_coord_3dp(float(city_meta["center_lat"])),
                    "lng": _quantize_coord_3dp(float(city_meta["center_lng"])),
                },
                mode_api="WALK",
                merchant_ids=[
                    str(m["id"])
                    for m in _city_merchants(default_slug)[:_MAX_NEARBY_CANDIDATES]
                ],
            )
        )

    has_live_sources = bool(
        current_ui.get("page") == "rewards" and current_ui.get("maps_sources")
    )
    maps_links_clause = (
        "Live walking and driving times, opening hours, and local weather come from Google Maps, "
        "and you can review the source links in the Rewards panel."
        if has_live_sources
        else (
            "Live walking and driving times, opening hours, and local weather come from Google Maps; "
            "when live data is available, source links appear in the Rewards panel."
        )
    )

    if _REWARDS_CATALOG_MODE == "sample_demo":
        if summary_kind == "only_discount":
            lead = (
                f"These {spoken_summary} Cloudbank local rewards across {cities_phrase} "
                "are demo sample partner offers built for this preview."
            )
        elif summary_kind == "only_cashback":
            lead = (
                f"These {spoken_summary} cashback Cloudbank local rewards across {cities_phrase} "
                "are demo sample partner offers built for this preview."
            )
        else:
            lead = (
                f"These Cloudbank local rewards across {cities_phrase} ({spoken_summary}) "
                "are demo sample partner offers built for this preview."
            )
        return {"agent_action": f"{lead} {maps_links_clause}"}

    if summary_kind == "only_discount":
        lead = (
            f"These {spoken_summary} discounts come from Cloudbank's local partner "
            f"rewards programme across {cities_phrase}."
        )
    elif summary_kind == "only_cashback":
        lead = (
            f"These {spoken_summary} cashback offers come from Cloudbank's local partner "
            f"rewards programme across {cities_phrase}."
        )
    else:
        lead = (
            f"These local partner offers ({spoken_summary}) come from Cloudbank's local "
            f"partner rewards programme across {cities_phrase}."
        )
    return {"agent_action": f"{lead} {maps_links_clause}"}


def _handle_out_of_area(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    eff_intent: str,
    eff_day: str,
    eff_travel_mode: str,
    pending_cats: list[str],
    pending_day_parts: list[str],
    mode_api: str,
    pending_stop_count: int = 0,
) -> dict:
    """Emit out-of-area Rewards screen and record proposed nearest city for explicit yes/no resolution."""
    nearest_slug, _ = _nearest_city(
        float(origin["lat"]), float(origin["lng"]), require_merchants=True
    )
    nearest_name = str(_REWARDS_CITIES[nearest_slug]["display_name"])
    has_alt = bool(_city_merchants(nearest_slug))
    _save_pending_slots(
        rewards_st,
        stage="awaiting_proposed_city" if has_alt else "awaiting_location",
        intent=eff_intent,
        day=eff_day,
        travel_mode=eff_travel_mode,
        categories=pending_cats,
        day_parts=pending_day_parts,
        stop_count=pending_stop_count,
        proposed_city=nearest_slug if has_alt else "",
    )
    area_label = str(origin["area_label"])
    note = f"No participating partners near {area_label} yet. Nearest participating city: {nearest_name}."
    ui_cats = [c for c in pending_cats if c in _CATEGORY_DISPLAY_NAMES]
    _emit_ui_view(
        _build_rewards_ui_payload(
            view="itinerary" if eff_intent == "weekend_itinerary" else "nearby",
            categories=ui_cats,
            city_display=nearest_name,
            area_label=area_label,
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=[],
            sources=geo_sources,
            out_of_area_note=note,
        )
    )
    return {
        "agent_action": (
            f"There aren't any participating Cloudbank local partner offers near {area_label} just yet. "
            f"Current participating cities are {_participating_cities_phrase()}, with {nearest_name} the closest. "
            f"Would you like to explore local offers in {nearest_name} instead?{_maps_disclosure(bool(geo_sources))}"
        )
    }


def _select_nearby_candidates(
    city_slug: str,
    filter_cats: list[str],
    day_key: str,
    o_lat: float,
    o_lng: float,
    *,
    travel_mode: str = "",
) -> list[dict[str, Any]]:
    """Rank up to 6 city candidates, preferring walkable open venues when not driving."""
    cat_set = set(filter_cats)
    matching = [
        m
        for m in _REWARDS_MERCHANTS
        if m["city"] == city_slug and (not cat_set or m["category"] in cat_set)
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
    if travel_mode != "driving":
        walkable_open = [
            m
            for m in open_cands
            if _haversine_meters(o_lat, o_lng, float(m["lat"]), float(m["lng"]))
            <= _MAX_WALKABLE_METERS
        ]
        if walkable_open:
            return walkable_open[:_MAX_NEARBY_CANDIDATES]
    return (open_cands + closed_cands)[:_MAX_NEARBY_CANDIDATES]


def _handle_nearby_offers(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    filter_cats: list[str],
    travel_mode: str,
    day_preference: str,
) -> dict:
    """Stage 3: Find up to 6 open matching venues, update UI, and offer details or walking itinerary."""
    mode_api = "DRIVE" if travel_mode == "driving" else "WALK"
    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    context.state["rewards_state"] = rewards_st

    o_lat3 = _quantize_coord_3dp(float(origin["lat"]))
    o_lng3 = _quantize_coord_3dp(float(origin["lng"]))
    day_key, target_date, day_label = _resolve_target_day(day_preference)
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    selected = _select_nearby_candidates(
        city_slug, filter_cats, day_key, o_lat3, o_lng3, travel_mode=travel_mode
    )

    specs: list[tuple[str, str, dict[str, Any]]] = []
    for m in selected:
        mid = str(m["id"])
        specs.append((f"place:{mid}", "search_places", _build_place_search_request(m)))
        specs.append(
            (
                f"route:{mid}",
                "compute_routes",
                _build_route_request(
                    o_lat3,
                    o_lng3,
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
        _add_source(sources, seen_uris, p_info["source"])
        if p_info["hours_status"] == "closed":
            closed_names.append(str(m["name"]))
            continue

        approx_m = _approx_distance_meters(
            o_lat3, o_lng3, float(m["lat"]), float(m["lng"])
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
    open_ids = [str(m["id"]) for m, _ in enriched]

    _emit_ui_view(
        _build_rewards_ui_payload(
            view="nearby",
            categories=filter_cats,
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=open_ids,
            items={str(m["id"]): item for m, item in enriched},
            sources=sources,
        )
    )

    if not enriched:
        rewards_st["last_overview_ids"] = []
        _save_pending_slots(
            rewards_st,
            stage="awaiting_categories",
            intent="nearby_offers",
            day=day_preference,
            travel_mode=travel_mode,
            categories=[],
        )
        closed_clause = f" ({', '.join(closed_names[:2])})" if closed_names else ""
        cat_label = _format_categories_spoken_list(filter_cats)
        alt_day = _alternative_day_suggestion(day_label)
        day_prep = "today" if day_label == "today" else f"on {day_label}"
        return {
            "agent_action": (
                f"Participating {cat_label} near {origin['area_label']}{closed_clause} are closed "
                f"{day_prep}. Would you like to check {alt_day} instead, or look at another category?"
                f"{_maps_disclosure(bool(sources))}"
            )
        }

    rewards_st["stage"] = "offers_shown"
    rewards_st["last_overview_ids"] = open_ids
    rewards_st["confirmed_day_key"] = day_key
    rewards_st["confirmed_day_preference"] = day_preference or (
        "today" if day_key == "weekday" else day_key
    )
    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    # Keep last_itinerary_* intact across browsing turns so the caller can add a stop to their trip.
    has_active_itinerary = bool(rewards_st.get("last_itinerary_stop_ids"))
    context.state["rewards_state"] = rewards_st

    top_items = enriched[:4]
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
    outage_note = _format_rewards_outage_note(
        "nearby", full_outage=full_outage, partial_outage=partial_outage
    )
    next_offer_prompt = (
        "Would you like more details on any of these offers, add one to your walking itinerary, or start a new itinerary with them?"
        if has_active_itinerary
        else "Would you like more details on any of these offers, or shall I turn them into a walking itinerary?"
    )
    closing_parts = [
        p
        for p in (
            outage_note,
            _maps_disclosure(bool(sources)).strip(),
            next_offer_prompt,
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


def _parse_hours_intervals(hours_str: str) -> list[tuple[int, int]]:
    """Parse comma-separated 24-hour HH:MM-HH:MM spans into (start_min, end_min) pairs."""
    cleaned = (hours_str or "").strip()
    if not cleaned or cleaned.lower() == "closed":
        return []
    intervals: list[tuple[int, int]] = []
    for part in cleaned.split(","):
        seg = part.strip()
        if "-" not in seg:
            continue
        pieces = seg.split("-", 1)
        start_tok = pieces[0].strip()
        end_tok = pieces[1].strip()
        if ":" not in start_tok or ":" not in end_tok:
            continue
        sh_s, sm_s = start_tok.split(":", 1)
        eh_s, em_s = end_tok.split(":", 1)
        if not (sh_s.isdigit() and sm_s.isdigit() and eh_s.isdigit() and em_s.isdigit()):
            continue
        sh, sm, eh, em = int(sh_s), int(sm_s), int(eh_s), int(em_s)
        if not (0 <= sh <= 24 and 0 <= sm <= 59 and 0 <= eh <= 24 and 0 <= em <= 59):
            continue
        if (sh == 24 and sm != 0) or (eh == 24 and em != 0):
            continue
        start_min = sh * 60 + sm
        end_min = eh * 60 + em
        if end_min == start_min:
            continue
        if end_min < start_min:
            end_min += 1440
        intervals.append((start_min, end_min))
    return intervals


def _is_dinner_suitable(merchant: dict[str, Any], day_key: str) -> bool:
    """Return True when the venue's hours cover evening dinner service (>= 17:00 start or >= 19:30 close)."""
    intervals = _parse_hours_intervals(
        str((merchant.get("fallback_hours_by_day") or {}).get(day_key) or "")
    )
    return any(start >= 1020 or end >= 1170 for start, end in intervals)


def _dinner_service_score(merchant: dict[str, Any], day_key: str) -> int:
    """Rank dinner suitability: 2 for split evening shift (>= 17:00), 1 for late close (>= 22:00), else 0."""
    intervals = _parse_hours_intervals(
        str((merchant.get("fallback_hours_by_day") or {}).get(day_key) or "")
    )
    if len(intervals) >= 2 and any(start >= 1020 for start, _ in intervals):
        return 2
    if any(end >= 1320 for _, end in intervals):
        return 1
    return 0


def _is_morning_suitable(merchant: dict[str, Any], day_key: str) -> bool:
    """Return True when the venue opens by 10:30am on day_key."""
    intervals = _parse_hours_intervals(
        str((merchant.get("fallback_hours_by_day") or {}).get(day_key) or "")
    )
    return bool(intervals) and intervals[0][0] <= 630


def _pair_distance_meters(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    """Return integer haversine metres between two WGS-84 points (matches TypeScript parity kernel)."""
    return int(math.floor(_haversine_meters(lat1, lng1, lat2, lng2) + 0.5))


def _merchant_coords(merchant: dict[str, Any]) -> tuple[float, float] | None:
    """Extract finite (lat, lng) coordinates from a merchant dict when present."""
    lat = _as_finite_coord(merchant.get("lat"), -90.0, 90.0)
    lng = _as_finite_coord(merchant.get("lng"), -180.0, 180.0)
    if lat is None or lng is None:
        return None
    return lat, lng


def _preferred_cats_for_role(
    role: str,
    has_non_food: bool,
    has_food: bool,
    has_non_workout_non_food: bool,
    has_cafe: bool,
    has_meal_food: bool,
) -> tuple[str, ...]:
    """Return preferred category tuple for an itinerary day-part role."""
    if role == "morning":
        if has_food:
            return ("coffee_and_bakery", "wellness")
        return ("wellness", "shops", "florists", "activities")
    if role == "late_morning":
        if has_non_food:
            return ("shops", "florists", "wellness", "activities")
        return ("food_markets", "coffee_and_bakery", "dining")
    if role == "lunch":
        if has_meal_food:
            return ("dining", "food_markets")
        if has_food:
            return ("coffee_and_bakery",)
        return ("shops", "florists", "activities", "wellness")
    if role == "afternoon":
        if has_non_workout_non_food:
            return ("activities", "shops", "florists")
        if has_cafe and has_food:
            return ("coffee_and_bakery",)
        if has_non_food:
            return ("wellness",)
        return ("food_markets", "dining")
    if has_food:
        return ("dining", "food_markets")
    return ("activities", "shops", "florists", "wellness")


def _role_specs_explicit(
    city_open: list[dict[str, Any]],
    explicit_day_parts: list[str],
    day_key: str,
    *,
    avail_cats: set[str],
    food_open: list[dict[str, Any]],
    non_food_open: list[dict[str, Any]],
    non_workout_non_food: list[dict[str, Any]],
    has_meal_food: bool,
    target_stops: int = 0,
) -> list[tuple[str, tuple[str, ...]]]:
    """Build role specs when the caller explicitly requested meal or time-of-day parts."""
    has_food = bool(food_open)
    has_non_food = bool(non_food_open)
    has_non_workout = bool(non_workout_non_food)
    cafe_open = [m for m in city_open if str(m["category"]) == "coffee_and_bakery"]
    has_cafe = bool(cafe_open)
    # Only food/meal venues open in the evening qualify for the Dinner slot (never cinemas/gyms).
    meal_dinner_open = [
        m
        for m in city_open
        if str(m["category"]) in _HEAVY_FOOD_CATEGORIES and _is_dinner_suitable(m, day_key)
    ]

    requested_meal_pair = (
        "lunch" in explicit_day_parts and "dinner" in explicit_day_parts
    )
    roles = list(explicit_day_parts)
    if "dinner" in roles and not meal_dinner_open:
        roles = [r for r in roles if r != "dinner"]
    # Two distinct meal roles require at least two distinct open food venues so non-food venues are never labelled Lunch.
    if "lunch" in roles and (not has_food or ("dinner" in roles and len(food_open) < 2)):
        roles = [r for r in roles if r != "lunch"]
    if not roles:
        return []

    effective_cap = (
        min(_MAX_ITINERARY_STOPS, target_stops)
        if target_stops in (2, 3, 4)
        else _MAX_ITINERARY_STOPS
    )
    max_slots = min(len(city_open), effective_cap)
    # Require a dedicated second cafe when morning is already requested so one cafe does not stack 4 meals.
    has_cafe_afternoon_filler = (
        has_cafe
        and "dining" in avail_cats
        and ("morning" not in roles or len(cafe_open) >= 2)
    )
    has_afternoon_filler = has_non_workout or has_cafe_afternoon_filler
    if requested_meal_pair:
        # Remove unsupported afternoon fillers whenever a meal pair was requested, even if lunch or dinner dropped.
        max_between_afternoon = (
            2
            if len(non_workout_non_food) >= 2
            else (1 if has_afternoon_filler else 0)
        )
        while roles.count("afternoon") > max_between_afternoon:
            roles.remove("afternoon")
        if "afternoon" not in roles and len(roles) < max_slots:
            if has_afternoon_filler and "lunch" in roles and "dinner" in roles:
                lunch_idx = roles.index("lunch")
                roles = roles[: lunch_idx + 1] + ["afternoon"] + roles[lunch_idx + 1 :]
            elif (
                "wellness" in avail_cats
                and "morning" not in roles
                and ("lunch" in roles or "dinner" in roles)
            ):
                roles = ["morning"] + roles
        if (
            "lunch" in roles
            and "dinner" in roles
            and target_stops >= 4
            and roles.count("afternoon") == 1
            and len(roles) < max_slots
            and len(non_workout_non_food) >= 2
        ):
            aft_idx = roles.index("afternoon")
            roles = roles[: aft_idx + 1] + ["afternoon"] + roles[aft_idx + 1 :]
    needed_non_food_for_late_morning = (
        1
        + (0 if has_cafe else 1)
        + (roles.count("afternoon") if has_non_workout else 0)
    )
    if (
        "morning" in explicit_day_parts
        and "morning" in roles
        and "lunch" in roles
        and "late_morning" not in roles
        and len(roles) < max_slots
        and len(non_food_open) >= needed_non_food_for_late_morning
    ):
        morn_idx = roles.index("morning")
        roles = roles[: morn_idx + 1] + ["late_morning"] + roles[morn_idx + 1 :]

    if len(roles) > max_slots:
        if max_slots == 2 and "lunch" in roles and "dinner" in roles:
            roles = ["lunch", "dinner"]
        elif "dinner" in roles and max_slots >= 2:
            while len(roles) > max_slots and roles.count("afternoon") >= 2:
                roles.remove("afternoon")
            if len(roles) > max_slots:
                roles = roles[: max_slots - 1] + ["dinner"]
        else:
            roles = roles[:max_slots]
    return [
        (
            role,
            _preferred_cats_for_role(
                role, has_non_food, has_food, has_non_workout, has_cafe, has_meal_food
            ),
        )
        for role in roles
    ]


def _role_specs_food_only(
    city_open: list[dict[str, Any]],
    *,
    avail_cats: set[str],
    food_open: list[dict[str, Any]],
    dining_open: list[dict[str, Any]],
    dining_dinner_open: list[dict[str, Any]],
    has_cafe: bool,
    has_meal_food: bool,
    max_slots: int = _MAX_ITINERARY_STOPS,
) -> list[tuple[str, tuple[str, ...]]]:
    """Build role specs for food-only selections without stacking 3+ consecutive lunches."""
    if avail_cats == {"dining"}:
        roles = (
            ["lunch", "dinner"]
            if len(dining_open) >= 2 and bool(dining_dinner_open)
            else ["lunch"]
        )
    elif len(avail_cats) == 1:
        first_role = "morning" if has_cafe else "late_morning"
        roles = [first_role, "afternoon"] if len(food_open) >= 2 else [first_role]
    else:
        roles = []
        if has_cafe:
            roles.append("morning")
        elif "food_markets" in avail_cats:
            roles.append("late_morning")
        if "dining" in avail_cats or (
            "food_markets" in avail_cats and "late_morning" not in roles
        ):
            roles.append("lunch")
        if len(dining_open) >= 2 and bool(dining_dinner_open) and len(roles) < 3:
            roles.append("dinner")
        if not roles:
            roles = ["lunch"]
    roles = roles[: min(len(roles), len(city_open), max_slots, 3)]
    return [
        (
            role,
            _preferred_cats_for_role(
                role, False, True, False, has_cafe, has_meal_food
            ),
        )
        for role in roles
    ]


def _role_specs_non_food_only(
    non_food_open: list[dict[str, Any]],
    *,
    avail_cats: set[str],
    has_non_workout: bool,
    max_slots: int = _MAX_ITINERARY_STOPS,
) -> list[tuple[str, tuple[str, ...]]]:
    """Build role specs for non-food-only selections (never labelling shops/arts as Lunch or Dinner)."""
    count = min(max_slots, len(non_food_open))
    if count == 1:
        raw_slot = str(non_food_open[0].get("itinerary_slot") or "afternoon")
        roles = [
            raw_slot
            if raw_slot in ("morning", "late_morning", "afternoon")
            else "afternoon"
        ]
    elif count == 2:
        roles = (
            ["morning", "afternoon"]
            if "wellness" in avail_cats
            else ["late_morning", "afternoon"]
        )
    elif count == 3:
        roles = ["morning", "late_morning", "afternoon"]
    else:
        roles = ["morning", "late_morning", "afternoon", "afternoon"]
    return [
        (
            role,
            _preferred_cats_for_role(role, True, False, has_non_workout, False, False),
        )
        for role in roles
    ]


def _role_specs_mixed(
    *,
    avail_cats: set[str],
    food_open: list[dict[str, Any]],
    non_food_open: list[dict[str, Any]],
    dining_dinner_open: list[dict[str, Any]],
    has_non_workout: bool,
    has_cafe: bool,
    has_meal_food: bool,
) -> list[tuple[str, tuple[str, ...]]]:
    """Build alternating food/non-food role specs that never schedule wellness after dining."""
    if not has_non_workout:
        if has_cafe and "dining" in avail_cats:
            return [
                ("morning", ("coffee_and_bakery",)),
                ("late_morning", ("wellness",)),
                ("lunch", ("dining",)),
            ]
        if has_meal_food:
            return [
                ("morning", ("wellness",)),
                ("lunch", ("dining", "food_markets")),
            ]
        return [
            ("morning", ("wellness",)),
            ("late_morning", ("coffee_and_bakery",)),
        ]

    if len(non_food_open) >= 2 and len(food_open) >= 2:
        if has_cafe or "wellness" in avail_cats:
            if has_meal_food:
                return [
                    ("morning", ("coffee_and_bakery", "wellness")),
                    ("late_morning", ("shops", "florists", "wellness", "activities")),
                    ("lunch", ("dining", "food_markets")),
                    ("afternoon", ("activities", "shops", "florists")),
                ]
            return [
                ("morning", ("coffee_and_bakery", "wellness")),
                ("late_morning", ("shops", "florists", "wellness", "activities")),
                ("afternoon", ("coffee_and_bakery",)),
                ("afternoon", ("activities", "shops", "florists")),
            ]
        if bool(dining_dinner_open):
            return [
                ("late_morning", ("shops", "florists", "activities")),
                ("lunch", ("dining", "food_markets")),
                ("afternoon", ("activities", "shops", "florists")),
                ("dinner", ("dining", "food_markets")),
            ]
        return [
            ("late_morning", ("shops", "florists", "activities")),
            ("lunch", ("dining", "food_markets")),
            ("afternoon", ("activities", "shops", "florists")),
        ]

    if len(non_food_open) == 1 and len(food_open) >= 2:
        if "dining" in avail_cats and bool(dining_dinner_open) and not has_cafe:
            return [
                ("lunch", ("dining", "food_markets")),
                ("afternoon", ("activities", "shops", "florists")),
                ("dinner", ("dining", "food_markets")),
            ]
        if has_cafe and has_meal_food:
            return [
                ("morning", ("coffee_and_bakery",)),
                ("late_morning", ("shops", "florists", "activities")),
                ("lunch", ("dining", "food_markets")),
            ]
        if has_cafe:
            return [
                ("morning", ("coffee_and_bakery",)),
                ("late_morning", ("shops", "florists", "activities")),
                ("afternoon", ("coffee_and_bakery",)),
            ]
        return [
            ("late_morning", ("shops", "florists", "activities")),
            ("lunch", ("dining", "food_markets")),
        ]

    if len(food_open) == 1 and len(non_food_open) >= 2:
        if str(food_open[0]["category"]) == "coffee_and_bakery":
            return [
                ("morning", ("coffee_and_bakery",)),
                ("late_morning", ("shops", "florists", "wellness", "activities")),
                ("afternoon", ("activities", "shops", "florists")),
            ]
        return [
            ("late_morning", ("shops", "florists", "wellness", "activities")),
            ("lunch", ("dining", "food_markets")),
            ("afternoon", ("activities", "shops", "florists")),
        ]

    if str(food_open[0]["category"]) == "coffee_and_bakery":
        return [
            ("morning", ("coffee_and_bakery",)),
            ("late_morning", ("shops", "florists", "wellness", "activities")),
        ]
    if (
        str(non_food_open[0]["category"]) == "activities"
        or str(non_food_open[0].get("itinerary_slot") or "") == "afternoon"
    ):
        return [
            ("lunch", ("dining", "food_markets")),
            ("afternoon", ("activities", "shops", "florists")),
        ]
    return [
        ("late_morning", ("shops", "florists", "wellness")),
        ("lunch", ("dining", "food_markets")),
    ]


def _build_itinerary_role_specs(
    city_open: list[dict[str, Any]],
    explicit_day_parts: list[str],
    day_key: str,
    *,
    target_stops: int = 0,
) -> list[tuple[str, tuple[str, ...]]]:
    """Dispatch chronological day-part role planning to focused branch helpers."""
    if not city_open:
        return []
    effective_cap = (
        min(_MAX_ITINERARY_STOPS, target_stops)
        if target_stops in (2, 3, 4)
        else _MAX_ITINERARY_STOPS
    )
    max_slots = min(len(city_open), effective_cap)
    avail_cats = {str(m["category"]) for m in city_open}
    food_open = [m for m in city_open if str(m["category"]) in _FOOD_CATEGORIES]
    non_food_open = [m for m in city_open if str(m["category"]) in _NON_FOOD_CATEGORIES]
    non_workout_non_food = [
        m for m in non_food_open if str(m["category"]) != "wellness"
    ]
    has_non_workout = bool(non_workout_non_food)
    has_cafe = "coffee_and_bakery" in avail_cats
    has_meal_food = "dining" in avail_cats or "food_markets" in avail_cats
    dining_open = [m for m in city_open if str(m["category"]) == "dining"]
    dining_dinner_open = [m for m in dining_open if _is_dinner_suitable(m, day_key)]

    if explicit_day_parts:
        return _role_specs_explicit(
            city_open,
            explicit_day_parts,
            day_key,
            avail_cats=avail_cats,
            food_open=food_open,
            non_food_open=non_food_open,
            non_workout_non_food=non_workout_non_food,
            has_meal_food=has_meal_food,
            target_stops=target_stops,
        )
    if food_open and not non_food_open:
        return _role_specs_food_only(
            city_open,
            avail_cats=avail_cats,
            food_open=food_open,
            dining_open=dining_open,
            dining_dinner_open=dining_dinner_open,
            has_cafe=has_cafe,
            has_meal_food=has_meal_food,
            max_slots=max_slots,
        )
    if non_food_open and not food_open:
        return _role_specs_non_food_only(
            non_food_open,
            avail_cats=avail_cats,
            has_non_workout=has_non_workout,
            max_slots=max_slots,
        )
    return _role_specs_mixed(
        avail_cats=avail_cats,
        food_open=food_open,
        non_food_open=non_food_open,
        dining_dinner_open=dining_dinner_open,
        has_non_workout=has_non_workout,
        has_cafe=has_cafe,
        has_meal_food=has_meal_food,
    )[:max_slots]


def _score_itinerary_candidate(
    seq: list[dict[str, Any]],
    role_specs: list[tuple[str, tuple[str, ...]]],
    day_key: str,
    prio_set: set[str],
    cat_index: dict[str, int],
    origin_coords: tuple[float, float] | None,
    locked_set: set[str] | None = None,
) -> tuple[Any, ...]:
    """Compute lexicographic pacing + locked stops + hours + variety + shortest-path cost (lower is better)."""
    k = len(seq)
    adjacent_food = sum(
        1
        for i in range(k - 1)
        if str(seq[i]["category"]) in _FOOD_CATEGORIES
        and str(seq[i + 1]["category"]) in _FOOD_CATEGORIES
    )
    post_dining_wellness = sum(
        1
        for i in range(k)
        if str(seq[i]["category"]) in _HEAVY_FOOD_CATEGORIES
        for j in range(i + 1, k)
        if str(seq[j]["category"]) == "wellness"
    )
    non_dinner_in_dinner = sum(
        1
        for i in range(k)
        if role_specs[i][0] == "dinner"
        and (
            str(seq[i]["category"]) not in _HEAVY_FOOD_CATEGORIES
            or not _is_dinner_suitable(seq[i], day_key)
        )
    )
    non_lunch_in_lunch = sum(
        1
        for i in range(k)
        if role_specs[i][0] == "lunch"
        and any(cat in _FOOD_CATEGORIES for cat in role_specs[i][1])
        and str(seq[i]["category"]) not in _FOOD_CATEGORIES
    )
    chosen_ids = {str(m["id"]) for m in seq}
    missing_locked = (
        sum(1 for lid in locked_set if lid not in chosen_ids) if locked_set else 0
    )
    non_morning_in_morning = sum(
        1
        for i in range(k)
        if role_specs[i][0] == "morning" and not _is_morning_suitable(seq[i], day_key)
    )
    preferred_matches = sum(
        1 for i in range(k) if str(seq[i]["category"]) in role_specs[i][1]
    )
    distinct_cats = len({str(m["category"]) for m in seq})
    dinner_bonus = sum(
        _dinner_service_score(seq[i], day_key)
        for i in range(k)
        if role_specs[i][0] == "dinner"
    )
    prio_overlap = sum(1 for m in seq if str(m["id"]) in prio_set)

    total_meters = 0
    prev_coords = origin_coords
    for m in seq:
        cur_coords = _merchant_coords(m)
        if prev_coords is not None and cur_coords is not None:
            total_meters += _pair_distance_meters(
                prev_coords[0], prev_coords[1], cur_coords[0], cur_coords[1]
            )
        prev_coords = cur_coords

    index_tiebreak = tuple(cat_index.get(str(m["id"]), 9999) for m in seq)
    return (
        non_dinner_in_dinner,
        non_lunch_in_lunch,
        missing_locked,
        adjacent_food,
        post_dining_wellness,
        non_morning_in_morning,
        -preferred_matches,
        -distinct_cats,
        -dinner_bonus,
        -prio_overlap,
        total_meters,
        index_tiebreak,
    )


def _filter_walkable_open_merchants(
    city_open: list[dict[str, Any]],
    origin_coords: tuple[float, float] | None,
    keep_ids: set[str],
) -> list[dict[str, Any]]:
    """Keep open venues within walkable range of origin (or clustered around the nearest open venue)."""
    if origin_coords is None or not city_open:
        return city_open

    def _dist_from_origin(m: dict[str, Any]) -> int:
        coords = _merchant_coords(m)
        if coords is None:
            return 0
        return _pair_distance_meters(
            origin_coords[0], origin_coords[1], coords[0], coords[1]
        )

    nearby = [
        m
        for m in city_open
        if _dist_from_origin(m) <= _MAX_WALKABLE_METERS or str(m["id"]) in keep_ids
    ]
    if any(_dist_from_origin(m) <= _MAX_WALKABLE_METERS for m in nearby):
        return nearby

    anchor = min(city_open, key=_dist_from_origin)
    a_coords = _merchant_coords(anchor)
    if a_coords is None:
        return city_open
    clustered = [
        m
        for m in city_open
        if str(m["id"]) in keep_ids
        or (mc := _merchant_coords(m)) is None
        or _pair_distance_meters(a_coords[0], a_coords[1], mc[0], mc[1])
        <= _MAX_WALKABLE_METERS
    ]
    return clustered or city_open


def _select_itinerary_plan(
    city_slug: str,
    selected_categories: list[str],
    day_key: str,
    prioritized_ids: list[str] | None = None,
    merchants: tuple[dict[str, Any], ...] | list[dict[str, Any]] | None = None,
    origin_lat: float | None = None,
    origin_lng: float | None = None,
    day_parts: list[str] | None = None,
    target_stops: int = 0,
    locked_ids: list[str] | None = None,
    explicit_include_ids: list[str] | None = None,
) -> list[tuple[dict[str, Any], str]]:
    """Deterministically plan logically paced, walkable, geographically coherent (merchant, role) stops."""
    pool_src = _REWARDS_MERCHANTS if merchants is None else merchants
    cat_index = {str(m["id"]): idx for idx, m in enumerate(pool_src)}
    filter_set = {c for c in selected_categories if c in _CATEGORY_DISPLAY_NAMES}
    city_merchants = [
        m
        for m in pool_src
        if m["city"] == city_slug and (not filter_set or m["category"] in filter_set)
    ]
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

    effective_cap = (
        min(_MAX_ITINERARY_STOPS, target_stops)
        if target_stops in (2, 3, 4)
        else _MAX_ITINERARY_STOPS
    )
    if not city_open:
        role_rank = {role: idx for idx, role in enumerate(_ITINERARY_ROLES)}
        fallback_stops = list(city_closed[:effective_cap])
        fallback_stops.sort(
            key=lambda m: (
                role_rank.get(str(m.get("itinerary_slot") or ""), 99),
                cat_index.get(str(m["id"]), 9999),
            )
        )
        return [
            (
                m,
                str(m.get("itinerary_slot") or "afternoon")
                if str(m.get("itinerary_slot") or "") in _ITINERARY_ROLE_LABELS
                else "afternoon",
            )
            for m in fallback_stops
        ]

    valid_lat = _as_finite_coord(origin_lat, -90.0, 90.0)
    valid_lng = _as_finite_coord(origin_lng, -180.0, 180.0)
    origin_coords = (
        (valid_lat, valid_lng)
        if (valid_lat is not None and valid_lng is not None)
        else None
    )
    prio_set = {mid for mid in (prioritized_ids or []) if isinstance(mid, str)}
    raw_locked_set = {mid for mid in (locked_ids or []) if isinstance(mid, str)}
    keep_walkable_ids = raw_locked_set | {
        mid for mid in (explicit_include_ids or []) if isinstance(mid, str)
    }
    city_open = _filter_walkable_open_merchants(city_open, origin_coords, keep_walkable_ids)
    open_ids = {str(m["id"]) for m in city_open}
    active_locked_set = {mid for mid in raw_locked_set if mid in open_ids}

    explicit_parts = _normalize_day_parts(day_parts)
    role_specs = _build_itinerary_role_specs(
        city_open, explicit_parts, day_key, target_stops=target_stops
    )
    if not role_specs:
        return []

    def _origin_dist(m: dict[str, Any]) -> int:
        coords = _merchant_coords(m)
        if origin_coords is None or coords is None:
            return 0
        return _pair_distance_meters(
            origin_coords[0], origin_coords[1], coords[0], coords[1]
        )

    locked_merchants = [m for m in city_open if str(m["id"]) in active_locked_set]
    slot_candidates: list[list[dict[str, Any]]] = []
    for role, pref_cats in role_specs:
        ranked = sorted(
            city_open,
            key=lambda m, r=role, pc=pref_cats: (
                0 if str(m["category"]) in pc else 1,
                0
                if (
                    (
                        r == "dinner"
                        and str(m["category"]) in _HEAVY_FOOD_CATEGORIES
                        and _is_dinner_suitable(m, day_key)
                    )
                    or (r == "morning" and _is_morning_suitable(m, day_key))
                    or r not in ("dinner", "morning")
                )
                else 1,
                0 if str(m["id"]) in active_locked_set else 1,
                0 if str(m["id"]) in prio_set else 1,
                _origin_dist(m),
                cat_index.get(str(m["id"]), 9999),
            ),
        )
        cands = ranked[:_MAX_SLOT_CANDIDATES]
        cand_ids = {str(m["id"]) for m in cands}
        for lm in locked_merchants:
            if str(lm["id"]) not in cand_ids:
                cands.append(lm)
                cand_ids.add(str(lm["id"]))
        slot_candidates.append(cands)

    best_score: tuple[Any, ...] | None = None
    best_seq: list[dict[str, Any]] = []
    num_slots = len(role_specs)

    def _search(slot_idx: int, chosen: list[dict[str, Any]], used_ids: set[str]) -> None:
        nonlocal best_score, best_seq
        if slot_idx == num_slots:
            score = _score_itinerary_candidate(
                chosen,
                role_specs,
                day_key,
                prio_set,
                cat_index,
                origin_coords,
                active_locked_set,
            )
            if best_score is None or score < best_score:
                best_score = score
                best_seq = list(chosen)
            return
        for cand in slot_candidates[slot_idx]:
            cid = str(cand["id"])
            if cid in used_ids:
                continue
            _search(slot_idx + 1, chosen + [cand], used_ids | {cid})

    _search(0, [], set())
    return [(best_seq[i], role_specs[i][0]) for i in range(len(best_seq))]


def _select_itinerary_stops(
    city_slug: str,
    selected_categories: list[str],
    day_key: str,
    prioritized_ids: list[str] | None = None,
    merchants: tuple[dict[str, Any], ...] | list[dict[str, Any]] | None = None,
    origin_lat: float | None = None,
    origin_lng: float | None = None,
    day_parts: list[str] | None = None,
    target_stops: int = 0,
) -> list[dict[str, Any]]:
    """Return ordered stop dicts from _select_itinerary_plan for compatibility callers."""
    return [
        m
        for m, _ in _select_itinerary_plan(
            city_slug,
            selected_categories,
            day_key,
            prioritized_ids=prioritized_ids,
            merchants=merchants,
            origin_lat=origin_lat,
            origin_lng=origin_lng,
            day_parts=day_parts,
            target_stops=target_stops,
        )
    ]


def _build_itinerary_route_specs(
    o_lat3: float,
    o_lng3: float,
    stops: list[dict[str, Any]],
    mode_api: str,
    *,
    include_arrival: bool = True,
    skip_leg_keys: set[str] | None = None,
) -> list[tuple[str, str, dict[str, Any]]]:
    """Build ordered WALK arrival + optional DRIVE arrival + inter-stop WALK compute_routes specs."""
    specs: list[tuple[str, str, dict[str, Any]]] = []
    if not stops:
        return specs
    if include_arrival:
        first = stops[0]
        specs.append(
            (
                "arrival_walk",
                "compute_routes",
                _build_route_request(
                    o_lat3, o_lng3, float(first["lat"]), float(first["lng"]), "WALK", True
                ),
            )
        )
        if mode_api == "DRIVE":
            specs.append(
                (
                    "arrival_drive",
                    "compute_routes",
                    _build_route_request(
                        o_lat3, o_lng3, float(first["lat"]), float(first["lng"]), "DRIVE", False
                    ),
                )
            )
    excluded = skip_leg_keys or set()
    for idx in range(len(stops) - 1):
        src_m, dst_m = stops[idx], stops[idx + 1]
        leg_key = f"leg:{src_m['id']}:{dst_m['id']}"
        if leg_key in excluded:
            continue
        specs.append(
            (
                leg_key,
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
    return specs


def _bridge_closed_itinerary_routes(
    o_lat3: float,
    o_lng3: float,
    stops: list[dict[str, Any]],
    open_stops: list[dict[str, Any]],
    planned_leg_keys: set[str],
    mode_api: str,
    batch: dict[str, dict[str, Any] | None],
    skipped_closed: list[str],
) -> tuple[dict[str, dict[str, Any] | None], int, int]:
    """Reuse valid Hop 2 routes and run Hop 2b bridging for closed first or middle stops."""
    first_remained = bool(open_stops) and str(open_stops[0]["id"]) == str(stops[0]["id"])
    active_routes: dict[str, dict[str, Any] | None] = {}
    if first_remained:
        if "arrival_walk" in batch:
            active_routes["arrival_walk"] = batch["arrival_walk"]
        if mode_api == "DRIVE" and "arrival_drive" in batch:
            active_routes["arrival_drive"] = batch["arrival_drive"]
    for leg_key in planned_leg_keys:
        if leg_key in batch:
            active_routes[leg_key] = batch[leg_key]

    if not open_stops or not skipped_closed:
        return active_routes, 0, 0

    bridge_specs = _build_itinerary_route_specs(
        o_lat3,
        o_lng3,
        open_stops,
        mode_api,
        include_arrival=not first_remained,
        skip_leg_keys=planned_leg_keys,
    )
    if not bridge_specs:
        return active_routes, 0, 0
    bridge_batch, b_attempted, b_failed = _execute_mcp_batch(bridge_specs)
    for key, val in bridge_batch.items():
        active_routes[key] = val
    return active_routes, b_attempted, b_failed


def _parse_itinerary_routes_and_items(
    o_lat3: float,
    o_lng3: float,
    open_stops: list[dict[str, Any]],
    roles_by_id: dict[str, str],
    place_results: dict[str, dict[str, Any]],
    active_routes: dict[str, dict[str, Any] | None],
    mode_api: str,
    sources: list[dict[str, str]],
    seen_uris: set[str],
) -> tuple[
    dict[str, Any] | None,
    dict[str, Any] | None,
    dict[str, Any] | None,
    list[dict[str, Any]],
    dict[str, dict[str, Any]],
]:
    """Parse arrival route, inter-stop WALK legs, and per-stop rewards_items entries."""
    arr_walk_info: dict[str, Any] | None = None
    arr_drive_info: dict[str, Any] | None = None
    arrival_leg_ui: dict[str, Any] | None = None
    if open_stops:
        active_first = open_stops[0]
        arr_approx = _approx_distance_meters(
            o_lat3, o_lng3, float(active_first["lat"]), float(active_first["lng"])
        )
        arr_walk_info = _parse_route_result(
            active_routes.get("arrival_walk"),
            arr_approx,
            "WALK",
            True,
            route_label=f"Walk to {active_first['name']} - Google Maps",
        )
        _add_source(sources, seen_uris, arr_walk_info["source"])
        if arr_walk_info["within_bounds"]:
            arrival_leg_ui = {
                "to_id": str(active_first["id"]),
                "distance_meters": arr_walk_info["distance_meters"],
                "duration_minutes": arr_walk_info["duration_minutes"],
                "distance_status": arr_walk_info["distance_status"],
            }
            if arr_walk_info["encoded_polyline"]:
                arrival_leg_ui["encoded_polyline"] = arr_walk_info["encoded_polyline"]
        if mode_api == "DRIVE":
            arr_drive_info = _parse_route_result(
                active_routes.get("arrival_drive"),
                arr_approx,
                "DRIVE",
                False,
                route_label=f"Drive to {active_first['name']} - Google Maps",
            )
            _add_source(sources, seen_uris, arr_drive_info["source"])

    itinerary_legs: list[dict[str, Any]] = []
    for idx in range(len(open_stops) - 1):
        src_m, dst_m = open_stops[idx], open_stops[idx + 1]
        leg_key = f"leg:{src_m['id']}:{dst_m['id']}"
        approx_leg = _approx_distance_meters(
            float(src_m["lat"]),
            float(src_m["lng"]),
            float(dst_m["lat"]),
            float(dst_m["lng"]),
        )
        leg_info = _parse_route_result(
            active_routes.get(leg_key),
            approx_leg,
            "WALK",
            True,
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

    items_ui: dict[str, dict[str, Any]] = {}
    for idx, m in enumerate(open_stops):
        mid = str(m["id"])
        if idx == 0 and (arr_drive_info is not None or arr_walk_info is not None):
            r_info = (
                arr_drive_info
                if (mode_api == "DRIVE" and arr_drive_info is not None)
                else arr_walk_info
            )
        else:
            approx_d = _approx_distance_meters(
                o_lat3, o_lng3, float(m["lat"]), float(m["lng"])
            )
            r_info = _parse_route_result(None, approx_d, mode_api, False)
        if r_info is not None:
            entry = _format_item_entry(
                place_results[mid], r_info, itinerary_role=roles_by_id.get(mid, "")
            )
            if entry is not None:
                items_ui[mid] = entry

    return arrival_leg_ui, arr_walk_info, arr_drive_info, itinerary_legs, items_ui


def _build_itinerary_upsell_note(
    *,
    city_slug: str,
    city_display: str,
    day_label: str,
    open_stops: list[dict[str, Any]],
    active_roles: list[str],
    skipped_closed: list[str],
    filter_cats: list[str],
    target_stops: int = 0,
) -> tuple[str, bool, bool]:
    """Return (upsell_or_sparse_note, should_arm_extend, is_lunch_dinner_gap)."""
    if len(open_stops) == 1:
        return (
            f" Only 1 matching stop is open in {city_display} for {day_label}; "
            "would you like to add another category to extend your walk?",
            True,
            False,
        )

    avail_cats = _city_available_categories(city_slug)
    filter_set = set(filter_cats)
    target_satisfied = target_stops > 0 and len(open_stops) >= target_stops
    if (
        "lunch" in active_roles
        and "dinner" in active_roles
        and "afternoon" not in active_roles
        and not target_satisfied
    ):
        between_order = ("activities", "shops", "coffee_and_bakery", "florists")
        sugg_labels = [
            _CATEGORY_DISPLAY_NAMES[c]
            for c in between_order
            if c in avail_cats and c not in filter_set
        ][:3]
        if sugg_labels:
            sugg_text = _join_natural_list(sugg_labels, "or")
            return (
                f" Would you like to add a stop between lunch and dinner, such as {sugg_text}?",
                True,
                True,
            )

    if (
        filter_cats
        and all(str(m["category"]) in _FOOD_CATEGORIES for m in open_stops)
        and not target_satisfied
    ):
        non_food_order = ("activities", "shops", "florists", "wellness")
        sugg_labels = [
            _CATEGORY_DISPLAY_NAMES[c]
            for c in non_food_order
            if c in avail_cats and c not in filter_set
        ][:3]
        if sugg_labels:
            sugg_text = _join_natural_list(sugg_labels, "or")
            between_word = (
                "between stops"
                if all(str(m["category"]) == "coffee_and_bakery" for m in open_stops)
                else "between meals"
            )
            return (
                f" Would you like to add a non-food stop {between_word}, such as {sugg_text}?",
                True,
                False,
            )

    if (
        len(open_stops) < 3
        and not skipped_closed
        and not filter_cats
        and not target_satisfied
    ):
        return (
            f" Only {len(open_stops)} participating stops are listed in "
            f"{city_display} right now.",
            False,
            False,
        )
    return "", False, False


def _format_itinerary_saving_clause(total_saving_pence: int) -> str:
    """Format the canonical typical-spend savings sentence for itinerary responses."""
    return f"Across typical spend, you can save around {_format_gbp(total_saving_pence)} in total."


def _format_itinerary_walk_clause(itinerary_legs: list[dict[str, Any]]) -> str:
    """Format the canonical inter-stop walking duration sentence when legs exist."""
    if not itinerary_legs:
        return ""
    inter_stop_mins = sum(int(leg["duration_minutes"]) for leg in itinerary_legs)
    all_legs_live = all(leg["distance_status"] == "live" for leg in itinerary_legs)
    approx_prefix = "" if all_legs_live else "about "
    min_unit = "minute" if inter_stop_mins == 1 else "minutes"
    return (
        f"Walking between stops takes {approx_prefix}{inter_stop_mins} {min_unit} in total, "
        "separate from getting to Stop 1."
    )


def _format_itinerary_weather_clause(weather_ui: dict[str, Any], day_label: str) -> str:
    """Format the canonical weather forecast sentence including temperature, chance, and indoor hint."""
    deg_unit = "degree Celsius" if weather_ui["temp_c"] in (1, -1) else "degrees Celsius"
    temp_phrase = (
        f"with a high around {weather_ui['temp_c']} {deg_unit}"
        if weather_ui.get("is_daily_high")
        else f"around {weather_ui['temp_c']} {deg_unit}"
    )
    precip_label = str(weather_ui.get("precip_type") or "precipitation")
    weather_day_lead = "Today's weather" if day_label == "today" else f"{day_label} weather"
    precip_pct = int(weather_ui["rain_chance_pct"])
    precip_article = "an" if precip_pct in (8, 11, 18) or 80 <= precip_pct <= 89 else "a"
    return (
        f"{weather_day_lead} is forecast as {weather_ui['summary'].lower()} "
        f"{temp_phrase}, with {precip_article} {precip_pct}% chance of {precip_label}. "
        f"{weather_ui['indoor_hint']}"
    ).strip()


def _format_rewards_outage_note(
    view: str,
    *,
    full_outage: bool,
    partial_outage: bool,
    has_incomplete_route: bool = False,
) -> str:
    """Format the canonical Google Maps outage or incomplete-route disclosure sentence."""
    if full_outage:
        return (
            "Live Google Maps routes, hours, and weather are unavailable right now, "
            "so these show approximate walking times and typical hours."
            if view == "itinerary"
            else "Live Google Maps times and hours are unavailable right now, "
            "so these show approximate distances and typical hours."
        )
    if view == "itinerary" and has_incomplete_route:
        return (
            "Part of the street walking path couldn't be loaded on the map right now, "
            "so approximate walking times or typical hours are shown where needed. "
            "You can ask me to try again to refresh the full route."
        )
    if partial_outage:
        return (
            "Some live Google Maps details couldn't be loaded, "
            "so approximate times or typical hours are shown where needed."
        )
    return ""


def _render_itinerary_speech(
    *,
    city_display: str,
    area_label: str,
    day_label: str,
    mode_api: str,
    open_stops: list[dict[str, Any]],
    roles_by_id: dict[str, str],
    place_results: dict[str, dict[str, Any]],
    arr_walk_info: dict[str, Any] | None,
    arr_drive_info: dict[str, Any] | None,
    itinerary_legs: list[dict[str, Any]],
    weather_ui: dict[str, Any] | None,
    skipped_closed: list[str],
    dinner_unavailable_note: str,
    upsell_or_sparse_note: str,
    full_outage: bool,
    partial_outage: bool,
    has_incomplete_route: bool,
    has_sources: bool,
) -> str:
    """Format spoken/chat walking itinerary summary with explicit role labels and route totals."""
    total_saving_pence = sum(_merchant_saving_pence(m) for m in open_stops)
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
        role_slug = roles_by_id.get(mid, str(m.get("itinerary_slot") or ""))
        role_label = _ITINERARY_ROLE_LABELS.get(role_slug, "")
        stop_prefix = (
            f"- Stop {idx + 1} ({role_label})" if role_label else f"- Stop {idx + 1}"
        )
        line = f"{stop_prefix}: {m['name']} ({_format_offer_phrase(m)}, {hrs_phrase})"
        if idx == 0 and arr_walk_info is not None:
            if mode_api == "DRIVE" and arr_drive_info is not None:
                drive_str = _format_travel_phrase(
                    int(arr_drive_info["duration_minutes"]),
                    "DRIVE",
                    str(arr_drive_info["distance_status"]),
                )
                walk_str = _format_travel_phrase(
                    int(arr_walk_info["duration_minutes"]),
                    "WALK",
                    str(arr_walk_info["distance_status"]),
                )
                line = f"{line}, {drive_str} from {area_label} ({walk_str} on foot)"
            else:
                arr_str = _format_travel_phrase(
                    int(arr_walk_info["duration_minutes"]),
                    "WALK",
                    str(arr_walk_info["distance_status"]),
                )
                line = f"{line}, {arr_str} from {area_label}"
        elif idx > 0:
            prev_stop = open_stops[idx - 1]
            leg = legs_by_pair.get((str(prev_stop["id"]), mid))
            if leg is not None:
                leg_str = _format_travel_phrase(
                    int(leg["duration_minutes"]), "WALK", str(leg["distance_status"])
                )
                line = f"{line}, {leg_str} from {prev_stop['name']}"
        stop_phrases.append(f"{line}.")

    walk_sentence = (
        _format_itinerary_walk_clause(itinerary_legs) if len(open_stops) >= 2 else ""
    )
    inter_stop_clause = f" {walk_sentence}" if walk_sentence else ""

    weather_clause = (
        f" {_format_itinerary_weather_clause(weather_ui, day_label)}"
        if weather_ui is not None
        else ""
    )
    day_prep = "today" if day_label == "today" else f"on {day_label}"
    closed_verb = "they're" if len(skipped_closed) > 1 else "it's"
    skipped_note = (
        f" I skipped {', '.join(skipped_closed)} because {closed_verb} closed {day_prep}."
        if skipped_closed
        else ""
    )

    raw_outage_note = _format_rewards_outage_note(
        "itinerary",
        full_outage=full_outage,
        partial_outage=partial_outage,
        has_incomplete_route=has_incomplete_route,
    )
    outage_note = f" {raw_outage_note}" if raw_outage_note else ""

    is_question_note = upsell_or_sparse_note.rstrip().endswith("?")
    trailing_note = "" if is_question_note else upsell_or_sparse_note
    closing_question = upsell_or_sparse_note if is_question_note else ""

    return (
        f"Here's your local high street walking plan for {day_label} in {city_display}:\n"
        f"{chr(10).join(stop_phrases)}\n\n"
        f"{_format_itinerary_saving_clause(total_saving_pence)}"
        f"{inter_stop_clause}{skipped_note}{dinner_unavailable_note}{weather_clause}{trailing_note}{outage_note}{_maps_disclosure(has_sources)}{closing_question}"
    )


def _handle_weekend_itinerary(
    rewards_st: dict[str, Any],
    origin: dict[str, Any],
    geo_sources: list[dict[str, str]],
    filter_cats: list[str],
    travel_mode: str,
    day_preference: str,
    prioritized_ids: list[str],
    day_parts: list[str],
    *,
    target_stops: int = 0,
    locked_ids: list[str] | None = None,
    explicit_include_ids: list[str] | None = None,
) -> dict:
    """Orchestrate Hop 2 + Hop 2b walking itinerary lookup, UI emission, and spoken summary."""
    mode_api = "DRIVE" if travel_mode == "driving" else "WALK"
    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    context.state["rewards_state"] = rewards_st

    o_lat3 = _quantize_coord_3dp(float(origin["lat"]))
    o_lng3 = _quantize_coord_3dp(float(origin["lng"]))
    day_key, target_date, day_label = _resolve_target_day(day_preference)
    city_slug = str(origin["city_slug"])
    city_meta = _REWARDS_CITIES[city_slug]
    planned = _select_itinerary_plan(
        city_slug,
        filter_cats,
        day_key,
        prioritized_ids=prioritized_ids,
        origin_lat=o_lat3,
        origin_lng=o_lng3,
        day_parts=day_parts,
        target_stops=target_stops,
        locked_ids=locked_ids,
        explicit_include_ids=explicit_include_ids,
    )
    stops = [m for m, _ in planned]
    roles_by_id = {str(m["id"]): role for m, role in planned}

    if not stops:
        _save_pending_slots(
            rewards_st,
            stage="awaiting_categories",
            intent="weekend_itinerary",
            day=day_preference,
            travel_mode=travel_mode,
            categories=[],
            day_parts=day_parts,
            stop_count=target_stops,
        )
        _emit_ui_view(
            _build_rewards_ui_payload(
                view="itinerary",
                categories=filter_cats,
                city_display=str(city_meta["display_name"]),
                area_label=str(origin["area_label"]),
                location_source=str(origin["source"]),
                location_grant_id=_coerce_grant_id(origin.get("grant_id")),
                origin_coords=_origin_coords_for_ui(origin),
                mode_api=mode_api,
                merchant_ids=[],
                sources=geo_sources,
            )
        )
        alt_day = _alternative_day_suggestion(day_label)
        has_daytime_open = any(
            m["city"] == city_slug
            and (not filter_cats or m["category"] in filter_cats)
            and str(m["fallback_hours_by_day"][day_key]).lower() != "closed"
            for m in _REWARDS_MERCHANTS
        )
        if ("dinner" in day_parts or "lunch" in day_parts) and has_daytime_open:
            if "lunch" in day_parts and "dinner" in day_parts:
                meal_word = "lunch or dinner"
            elif "dinner" in day_parts:
                meal_word = "dinner"
            else:
                meal_word = "lunch"
            dining_hint = "" if "dining" in filter_cats else ", try Restaurants & Pubs"
            return {
                "agent_action": (
                    f"There are no matching venues open for {meal_word} in {city_meta['display_name']} for {day_label}. "
                    f"Would you like to check daytime stops{dining_hint}, or check {alt_day} instead?"
                    f"{_maps_disclosure(bool(geo_sources))}"
                )
            }
        return {
            "agent_action": (
                f"There are no matching open stops in {city_meta['display_name']} for {day_label}. "
                f"Would you like to check {alt_day} instead, or add another category?{_maps_disclosure(bool(geo_sources))}"
            )
        }

    route_specs = _build_itinerary_route_specs(o_lat3, o_lng3, stops, mode_api)
    planned_leg_keys = {key for key, _, _ in route_specs if key.startswith("leg:")}
    specs: list[tuple[str, str, dict[str, Any]]] = [
        (f"place:{m['id']}", "search_places", _build_place_search_request(m))
        for m in stops
    ]
    specs.extend(route_specs)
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

    active_routes, b_attempted, b_failed = _bridge_closed_itinerary_routes(
        o_lat3, o_lng3, stops, open_stops, planned_leg_keys, mode_api, batch, skipped_closed
    )
    arrival_leg_ui, arr_walk_info, arr_drive_info, itinerary_legs, items_ui = (
        _parse_itinerary_routes_and_items(
            o_lat3,
            o_lng3,
            open_stops,
            roles_by_id,
            place_results,
            active_routes,
            mode_api,
            sources,
            seen_uris,
        )
    )

    all_indoor = bool(open_stops) and all(bool(m["indoor"]) for m in open_stops)
    weather_ui, weather_source = _parse_weather_result(
        batch.get("weather"), day_label, all_indoor
    )
    if weather_ui is not None and open_stops:
        _add_source(sources, seen_uris, weather_source)
    elif not open_stops:
        weather_ui = None

    total_attempted = attempted + b_attempted
    total_failed = failed + b_failed
    full_outage = total_attempted > 0 and total_failed == total_attempted
    partial_outage = 0 < total_failed < total_attempted
    arrival_has_poly = bool(arrival_leg_ui and arrival_leg_ui.get("encoded_polyline"))
    legs_complete = (
        len(itinerary_legs) == max(0, len(open_stops) - 1)
        and all(bool(leg.get("encoded_polyline")) for leg in itinerary_legs)
    )
    has_incomplete_route = bool(open_stops) and (not arrival_has_poly or not legs_complete)

    _emit_ui_view(
        _build_rewards_ui_payload(
            view="itinerary",
            categories=filter_cats,
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
            mode_api=mode_api,
            merchant_ids=[str(m["id"]) for m in open_stops],
            items=items_ui,
            arrival_leg=arrival_leg_ui,
            legs=itinerary_legs,
            weather=weather_ui,
            sources=sources,
        )
    )

    if not open_stops:
        _save_pending_slots(
            rewards_st,
            stage="awaiting_categories",
            intent="weekend_itinerary",
            day=day_preference,
            travel_mode=travel_mode,
            categories=[],
            day_parts=day_parts,
            stop_count=target_stops,
        )
        alt_day = _alternative_day_suggestion(day_label)
        day_prep = "today" if day_label == "today" else f"on {day_label}"
        return {
            "agent_action": (
                f"All matching stops in {city_meta['display_name']} appear closed {day_prep}. "
                f"Would you like to check {alt_day} instead, or add another category?{_maps_disclosure(bool(sources))}"
            )
        }

    active_roles = [roles_by_id[str(m["id"])] for m in open_stops]
    missing_meals = [
        meal
        for meal in ("lunch", "dinner")
        if meal in day_parts
        and meal not in active_roles
        and meal not in roles_by_id.values()
    ]
    dinner_unavailable_note = ""
    if missing_meals:
        alt_day = _alternative_day_suggestion(day_label)
        if len(missing_meals) == 2:
            meal_phrase = "lunch or dinner"
        elif missing_meals[0] == "lunch" and "dinner" in active_roles:
            meal_phrase = "a separate lunch stop as well as dinner"
        else:
            meal_phrase = missing_meals[0]
        dinner_unavailable_note = (
            f" No matching venues are open for {meal_phrase} in {city_meta['display_name']} "
            f"for {day_label}; you could also check {alt_day}."
        )
    upsell_note, should_extend, is_lunch_dinner_gap = _build_itinerary_upsell_note(
        city_slug=city_slug,
        city_display=str(city_meta["display_name"]),
        day_label=day_label,
        open_stops=open_stops,
        active_roles=active_roles,
        skipped_closed=skipped_closed,
        filter_cats=filter_cats,
        target_stops=target_stops,
    )

    resolved_day_pref = day_preference or (
        "today" if day_key == "weekday" else day_key
    )
    rewards_st["stage"] = "itinerary_shown"
    rewards_st["confirmed_day_key"] = day_key
    rewards_st["confirmed_day_preference"] = resolved_day_pref
    rewards_st["last_itinerary_day_pref"] = resolved_day_pref
    rewards_st["last_itinerary_travel_mode"] = travel_mode
    rewards_st["last_itinerary_categories"] = list(filter_cats) if filter_cats else ["all"]
    rewards_st["last_itinerary_day_parts"] = (
        list(active_roles) if (day_parts or is_lunch_dinner_gap) else []
    )
    rewards_st["last_itinerary_roles"] = list(active_roles)
    rewards_st["last_itinerary_stop_ids"] = [str(m["id"]) for m in open_stops]
    rewards_st["last_itinerary_stop_count"] = target_stops
    rewards_st["pending_itinerary_extend"] = should_extend
    rewards_st["pending_itinerary_retry"] = has_incomplete_route
    context.state["rewards_state"] = rewards_st

    return {
        "agent_action": _render_itinerary_speech(
            city_display=str(city_meta["display_name"]),
            area_label=str(origin["area_label"]),
            day_label=day_label,
            mode_api=mode_api,
            open_stops=open_stops,
            roles_by_id=roles_by_id,
            place_results=place_results,
            arr_walk_info=arr_walk_info,
            arr_drive_info=arr_drive_info,
            itinerary_legs=itinerary_legs,
            weather_ui=weather_ui,
            skipped_closed=skipped_closed,
            dinner_unavailable_note=dinner_unavailable_note,
            upsell_or_sparse_note=upsell_note,
            full_outage=full_outage,
            partial_outage=partial_outage,
            has_incomplete_route=has_incomplete_route,
            has_sources=bool(sources),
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
    """Return offer, address, natural spoken hours, and bounded route for one participating merchant."""
    mode_api = "DRIVE" if travel_mode == "driving" else "WALK"
    origin, geo_sources, err_msg = _resolve_origin(location_override, rewards_st)
    if err_msg or origin is None:
        return {"agent_action": err_msg}

    rewards_st["pending_itinerary_extend"] = False
    rewards_st["pending_itinerary_retry"] = False
    rewards_st["pending_day_parts"] = []
    # Preserve last_itinerary_* on same-origin venue details; invalidate on origin change or revocation.
    _sync_origin_change_and_revocation(rewards_st, origin, str(origin["city_slug"]))
    context.state["rewards_state"] = rewards_st

    o_lat3 = _quantize_coord_3dp(float(origin["lat"]))
    o_lng3 = _quantize_coord_3dp(float(origin["lng"]))
    if (
        (location_override or str(origin["source"]) == "browser")
        and float(origin["nearest_dist_m"]) <= _OUT_OF_AREA_METERS
    ):
        prev_key = str(rewards_st.get("confirmed_origin_key") or "")
        new_key = _origin_key(origin)
        if prev_key and new_key != prev_key:
            rewards_st["last_overview_ids"] = []
        rewards_st["confirmed_origin_key"] = new_key
        rewards_st["last_origin_source"] = str(origin["source"])
        rewards_st["pending_proposed_city"] = ""
        context.state["rewards_state"] = rewards_st

    preferred_city = str(origin["city_slug"])
    merchant = _match_merchant_by_name(merchant_name, preferred_city)
    if merchant is None:
        city_meta = _REWARDS_CITIES[preferred_city]
        city_merchants = _city_merchants(preferred_city)
        sample_names = ", ".join(str(m["name"]) for m in city_merchants[:4])
        is_origin_out = float(origin["nearest_dist_m"]) > _OUT_OF_AREA_METERS
        note = (
            f"No participating partners near {origin['area_label']} yet. Nearest participating city: {city_meta['display_name']}."
            if is_origin_out
            else ""
        )
        _emit_ui_view(
            _build_rewards_ui_payload(
                view="nearby",
                categories=[],
                city_display=str(city_meta["display_name"]),
                area_label=str(origin["area_label"]),
                location_source=str(origin["source"]),
                location_grant_id=_coerce_grant_id(origin.get("grant_id")),
                origin_coords=_origin_coords_for_ui(origin),
                mode_api=mode_api,
                merchant_ids=[]
                if is_origin_out
                else [str(m["id"]) for m in city_merchants[:_MAX_NEARBY_CANDIDATES]],
                sources=geo_sources,
                out_of_area_note=note,
            )
        )
        if is_origin_out:
            detail_tail = (
                f" There aren't any participating partners near {origin['area_label']} yet. "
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
                f"I don't have a participating Cloudbank local offer listed for {merchant_name or 'that venue'}."
                f"{detail_tail}"
                f"{_maps_disclosure(bool(geo_sources))}"
            )
        }

    day_key, target_date, day_label = _resolve_target_day(day_preference)
    mid = str(merchant["id"])
    city_meta = _REWARDS_CITIES[str(merchant["city"])]
    dist_from_origin = _haversine_meters(
        o_lat3,
        o_lng3,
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
                    o_lat3,
                    o_lng3,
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
        travel_clause = f"is in {city_meta['display_name']}, outside {origin['area_label']}"
    else:
        approx_m = _approx_distance_meters(
            o_lat3,
            o_lng3,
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
            categories=[str(merchant["category"])],
            city_display=str(city_meta["display_name"]),
            area_label=str(city_meta["area_label"] if is_distant else origin["area_label"]),
            location_source=str(origin["source"]),
            location_grant_id=_coerce_grant_id(origin.get("grant_id")),
            origin_coords=_origin_coords_for_ui(origin),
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
        f"It's {hours_clause}."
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
    followup = (
        " Would you like me to build a walking itinerary around here, or check another category?"
        if not is_distant
        else ""
    )
    return {
        "agent_action": (
            f"{merchant['name']} at {merchant['address']}, {merchant['postcode']} offers "
            f"{_format_offer_phrase(merchant)} with Cloudbank. It {travel_clause}. "
            f"{hours_sentence}{outage_note}{_maps_disclosure(bool(sources))}{followup}"
        )
    }


def _handle_switch_intent(switch_intent: str) -> dict:
    """Handle local navigation, capabilities, farewell, or cross-spoke pivots."""
    if switch_intent == "FAREWELL":
        context.state["rewards_state"] = {}
        return _farewell_response()

    if switch_intent in ("NAVIGATE_HOME", "NAVIGATE_PROFILE", "CAPABILITIES"):
        if switch_intent in ("NAVIGATE_HOME", "NAVIGATE_PROFILE"):
            rewards_st = dict(context.state.get("rewards_state") or {})
            if rewards_st:
                _clear_transient_stage(rewards_st)
                rewards_st["last_overview_ids"] = []
                context.state["rewards_state"] = rewards_st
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
                "agent_action": f"Sure, tell me what you'd like to check on your {label}."
            }
        # Clear transient multi-turn stage and pending slots on cross-spoke pivots.
        rewards_st = dict(context.state.get("rewards_state") or {})
        if rewards_st:
            _clear_transient_stage(rewards_st)
            rewards_st["last_overview_ids"] = []
            context.state["rewards_state"] = rewards_st
        context.state["unclear_count"] = "0"
        context.state["handoff_context"] = {}
        context.state["target_agent"] = target
        return {"agent_action": f"Customer wants to explore {label}."}

    return _handle_unclear()


def _handle_unclear_in_stage(rewards_st: dict[str, Any]) -> dict:
    """Apply two-strike unclear ladder respecting active location/proposed-city/category prompts."""
    stage = str(rewards_st.get("stage") or "")
    if stage == "awaiting_location":
        strike_one = _increment_unclear(
            "Sorry, I didn't quite catch that. Are you in that local area today, or somewhere else in the UK?"
        )
        if strike_one is not None:
            return strike_one
        _clear_transient_stage(rewards_st)
        context.state["rewards_state"] = rewards_st
        return _unclear_reset_home_response()
    if stage == "awaiting_proposed_city":
        proposed = str(rewards_st.get("pending_proposed_city") or "")
        city_name = (
            str(_REWARDS_CITIES[proposed]["display_name"])
            if proposed in _REWARDS_CITIES
            else "our nearest participating city"
        )
        strike_one = _increment_unclear(
            f"Sorry, I didn't quite catch that. Would you like to explore local offers in {city_name}, or somewhere else in the UK?"
        )
        if strike_one is not None:
            return strike_one
        _clear_transient_stage(rewards_st)
        context.state["rewards_state"] = rewards_st
        return _unclear_reset_home_response()
    if stage == "awaiting_categories":
        strike_one = _increment_unclear(
            "Sorry, I didn't quite catch which categories you'd like. You can pick one or more local categories, or say all."
        )
        if strike_one is not None:
            return strike_one
        _clear_transient_stage(rewards_st)
        context.state["rewards_state"] = rewards_st
        return _unclear_reset_home_response()
    return _handle_unclear()


def _handle_unclear() -> dict:
    """Two-strike non-terminating unclear input ladder."""
    strike_one = _increment_unclear(
        "Sorry, I didn't quite catch that. Would you like help with local rewards, everyday banking, savings, or your mortgage?"
    )
    if strike_one is not None:
        return strike_one
    return _unclear_reset_home_response()
