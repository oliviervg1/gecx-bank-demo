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
        "pronunciation_hint": "Siop Shop as Shop Shop",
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
        "pronunciation_hint": "UNITOM as Unitom",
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
        "pronunciation_hint": "HOME Manchester as Home Manchester",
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
        "offer_title": "counter tapas and seasonal plates",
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
        "offer_title": "Bombay cafe dishes",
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

    o_lat_str = f"{o_lat:.6f}".rstrip("0").rstrip(".")
    o_lng_str = f"{o_lng:.6f}".rstrip("0").rstrip(".")
    d_lat_str = f"{d_lat:.6f}".rstrip("0").rstrip(".")
    d_lng_str = f"{d_lng:.6f}".rstrip("0").rstrip(".")
    route: dict[str, Any] = {
        "distanceMeters": dist_m,
        "duration": f"{dur_s}s",
        "attribution": {
            "title": "Google Maps Directions",
            "url": (
                f"https://www.google.com/maps/dir/?api=1"
                f"&origin={o_lat_str},{o_lng_str}&destination={d_lat_str},{d_lng_str}"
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
