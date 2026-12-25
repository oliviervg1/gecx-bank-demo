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
    {"name": "Siop Shop", "neighbourhood": "Northern Quarter", "address": "53 Tib Street, Manchester", "postcode": "M4 1LS", "lat": 53.4845, "lng": -2.234, "fallback_hours_by_day": {"weekday": "08:30-16:00", "saturday": "10:00-16:00", "sunday": "10:00-16:00"}},
    {"name": "Pollen Bakery", "neighbourhood": "Ancoats", "address": "8 New Union Street, Manchester", "postcode": "M4 6FQ", "lat": 53.4838, "lng": -2.2247, "fallback_hours_by_day": {"weekday": "08:00-16:00", "saturday": "08:30-16:00", "sunday": "08:30-16:00"}},
    {"name": "Foundation Coffee House", "neighbourhood": "Northern Quarter", "address": "Sevendale House, Lever Street, Manchester", "postcode": "M1 1JB", "lat": 53.4825, "lng": -2.2345, "fallback_hours_by_day": {"weekday": "07:30-18:00", "saturday": "08:30-18:00", "sunday": "09:00-17:30"}},
    {"name": "Evelyn's Cafe Bar", "neighbourhood": "Northern Quarter", "address": "44 Tib Street, Manchester", "postcode": "M4 1LA", "lat": 53.4829, "lng": -2.2357, "fallback_hours_by_day": {"weekday": "09:00-22:00", "saturday": "09:00-22:30", "sunday": "09:00-21:00"}},
    {"name": "Bundobust Manchester", "neighbourhood": "Piccadilly", "address": "61 Piccadilly, Manchester", "postcode": "M1 2AG", "lat": 53.4809, "lng": -2.2346, "fallback_hours_by_day": {"weekday": "12:00-22:00", "saturday": "12:00-22:30", "sunday": "12:00-21:00"}},
    {"name": "Rudy's Pizza Napoletana", "neighbourhood": "Ancoats", "address": "9 Cotton Street, Manchester", "postcode": "M4 5BF", "lat": 53.4841, "lng": -2.2293, "fallback_hours_by_day": {"weekday": "12:00-22:00", "saturday": "12:00-22:30", "sunday": "12:00-21:30"}},
    {"name": "Mackie Mayor", "neighbourhood": "Northern Quarter", "address": "1 Eagle Street, Manchester", "postcode": "M4 5BU", "lat": 53.4855, "lng": -2.2349, "fallback_hours_by_day": {"weekday": "09:00-22:00", "saturday": "09:00-22:00", "sunday": "09:00-18:00"}},
    {"name": "Ancoats General Store", "neighbourhood": "Ancoats", "address": "57 Great Ancoats Street, Manchester", "postcode": "M4 5AB", "lat": 53.4835, "lng": -2.2309, "fallback_hours_by_day": {"weekday": "07:30-21:30", "saturday": "08:00-21:30", "sunday": "08:30-20:00"}},
    {"name": "UNITOM", "neighbourhood": "Northern Quarter", "address": "1a Stevenson Square, Manchester", "postcode": "M1 1DN", "lat": 53.4829, "lng": -2.2339, "fallback_hours_by_day": {"weekday": "10:00-18:00", "saturday": "10:00-18:00", "sunday": "11:00-17:00"}},
    {"name": "Piccadilly Records", "neighbourhood": "Northern Quarter", "address": "53 Oldham Street, Manchester", "postcode": "M1 1JR", "lat": 53.4829, "lng": -2.2357, "fallback_hours_by_day": {"weekday": "10:00-18:00", "saturday": "10:00-18:00", "sunday": "11:00-17:00"}},
    {"name": "Frog Flowers", "neighbourhood": "Northern Quarter", "address": "51 Turner Street, Manchester", "postcode": "M4 1DN", "lat": 53.4835, "lng": -2.2367, "fallback_hours_by_day": {"weekday": "09:30-17:30", "saturday": "10:00-17:00", "sunday": "closed"}},
    {"name": "Flourish Manchester", "neighbourhood": "Northern Quarter", "address": "68 Oldham Street, Manchester", "postcode": "M4 1LE", "lat": 53.4834, "lng": -2.2341, "fallback_hours_by_day": {"weekday": "10:00-17:30", "saturday": "10:00-17:30", "sunday": "11:00-16:00"}},
    {"name": "Yoga Soul Manchester", "neighbourhood": "Northern Quarter", "address": "49a Newton Street, Manchester", "postcode": "M1 1FT", "lat": 53.4818, "lng": -2.2333, "fallback_hours_by_day": {"weekday": "07:00-20:30", "saturday": "08:30-16:00", "sunday": "09:00-16:00"}},
    {"name": "Form Pilates Studio", "neighbourhood": "Ancoats", "address": "24 Blossom Street, Manchester", "postcode": "M4 5AF", "lat": 53.4841, "lng": -2.2302, "fallback_hours_by_day": {"weekday": "07:00-20:00", "saturday": "08:00-17:00", "sunday": "09:00-15:00"}},
    {"name": "HOME Manchester", "neighbourhood": "First Street", "address": "2 Tony Wilson Place, Manchester", "postcode": "M15 4FN", "lat": 53.4729, "lng": -2.2466, "fallback_hours_by_day": {"weekday": "11:00-22:00", "saturday": "11:00-22:00", "sunday": "11:00-21:00"}},
    {"name": "Manchester Craft and Design Centre", "neighbourhood": "Northern Quarter", "address": "17 Oak Street, Manchester", "postcode": "M4 5JD", "lat": 53.4841, "lng": -2.2358, "fallback_hours_by_day": {"weekday": "10:00-17:30", "saturday": "10:00-17:30", "sunday": "11:00-17:00"}},
    {"name": "Laynes", "neighbourhood": "City Centre", "address": "16 New Station Street, Leeds", "postcode": "LS1 5DL", "lat": 53.7954, "lng": -1.5451, "fallback_hours_by_day": {"weekday": "07:30-16:00", "saturday": "08:30-16:00", "sunday": "09:00-15:30"}},
    {"name": "Kapow Coffee", "neighbourhood": "Thornton's Arcade", "address": "15 Thornton's Arcade, Leeds", "postcode": "LS1 6LQ", "lat": 53.7987, "lng": -1.5428, "fallback_hours_by_day": {"weekday": "08:00-17:00", "saturday": "09:00-17:00", "sunday": "10:00-16:00"}},
    {"name": "Mrs Atha's", "neighbourhood": "City Centre", "address": "18 Central Road, Leeds", "postcode": "LS1 6DE", "lat": 53.7966, "lng": -1.5411, "fallback_hours_by_day": {"weekday": "08:00-16:30", "saturday": "08:30-17:00", "sunday": "09:00-16:30"}},
    {"name": "Friends of Ham", "neighbourhood": "City Centre", "address": "4-8 New Station Street, Leeds", "postcode": "LS1 5DL", "lat": 53.7954, "lng": -1.5451, "fallback_hours_by_day": {"weekday": "12:00-22:00", "saturday": "12:00-22:30", "sunday": "12:00-20:00"}},
    {"name": "Bundobust Leeds", "neighbourhood": "Mill Hill", "address": "6 Mill Hill, Leeds", "postcode": "LS1 5DQ", "lat": 53.7953, "lng": -1.5455, "fallback_hours_by_day": {"weekday": "12:00-22:00", "saturday": "12:00-22:30", "sunday": "12:00-21:00"}},
    {"name": "Whitelock's Ale House", "neighbourhood": "Briggate", "address": "Turk's Head Yard, Briggate, Leeds", "postcode": "LS1 6HB", "lat": 53.7972, "lng": -1.5429, "fallback_hours_by_day": {"weekday": "11:00-23:00", "saturday": "11:00-23:00", "sunday": "12:00-21:30"}},
    {"name": "Kirkgate Market Kitchen", "neighbourhood": "Kirkgate", "address": "Vicar Lane, Leeds", "postcode": "LS2 7HY", "lat": 53.7976, "lng": -1.5383, "fallback_hours_by_day": {"weekday": "08:00-17:30", "saturday": "08:00-17:30", "sunday": "closed"}},
    {"name": "George & Joseph Cheesemongers", "neighbourhood": "Chapel Allerton", "address": "140 Harrogate Road, Leeds", "postcode": "LS7 4NZ", "lat": 53.8308, "lng": -1.5382, "fallback_hours_by_day": {"weekday": "09:30-17:30", "saturday": "09:00-17:00", "sunday": "10:00-15:00"}},
    {"name": "Village", "neighbourhood": "Thornton's Arcade", "address": "10-12 Thornton's Arcade, Leeds", "postcode": "LS1 6LQ", "lat": 53.7987, "lng": -1.5428, "fallback_hours_by_day": {"weekday": "10:30-17:30", "saturday": "10:00-17:30", "sunday": "11:00-16:30"}},
    {"name": "Jumbo Records", "neighbourhood": "Merrion Centre", "address": "1-3 Merrion Centre, Leeds", "postcode": "LS2 8NG", "lat": 53.8016, "lng": -1.544, "fallback_hours_by_day": {"weekday": "09:30-17:30", "saturday": "09:30-17:30", "sunday": "11:00-16:00"}},
    {"name": "The Plant Point", "neighbourhood": "Corn Exchange", "address": "Leeds Corn Exchange, Call Lane, Leeds", "postcode": "LS1 7BR", "lat": 53.7959, "lng": -1.5402, "fallback_hours_by_day": {"weekday": "10:00-17:30", "saturday": "10:00-17:30", "sunday": "10:30-16:30"}},
    {"name": "The Daisy Chain", "neighbourhood": "Grand Arcade", "address": "25 Grand Arcade, Leeds", "postcode": "LS1 6PG", "lat": 53.8002, "lng": -1.5403, "fallback_hours_by_day": {"weekday": "09:30-17:00", "saturday": "09:30-17:00", "sunday": "closed"}},
    {"name": "Yoga Hero", "neighbourhood": "Leeds Dock", "address": "Leeds Dock, Boulevard, Leeds", "postcode": "LS10 1PZ", "lat": 53.7905, "lng": -1.5318, "fallback_hours_by_day": {"weekday": "07:00-20:30", "saturday": "08:30-16:30", "sunday": "09:00-16:00"}},
    {"name": "Calls Recovery & Sauna", "neighbourhood": "The Calls", "address": "36 The Calls, Leeds", "postcode": "LS2 7EY", "lat": 53.7945, "lng": -1.5371, "fallback_hours_by_day": {"weekday": "07:30-21:00", "saturday": "08:30-19:00", "sunday": "09:00-18:00"}},
    {"name": "Leeds Corn Exchange", "neighbourhood": "Call Lane", "address": "Call Lane, Leeds", "postcode": "LS1 7BR", "lat": 53.7959, "lng": -1.5402, "fallback_hours_by_day": {"weekday": "10:00-18:00", "saturday": "10:00-18:00", "sunday": "10:30-16:30"}},
    {"name": "Hyde Park Picture House", "neighbourhood": "Hyde Park", "address": "73 Brudenell Road, Leeds", "postcode": "LS6 1JD", "lat": 53.8117, "lng": -1.5707, "fallback_hours_by_day": {"weekday": "12:00-22:30", "saturday": "11:00-22:30", "sunday": "11:00-22:00"}},
    {"name": "Primrose Cafe", "neighbourhood": "Clifton Village", "address": "1 Boyce's Avenue, Clifton, Bristol", "postcode": "BS8 4AA", "lat": 51.4554, "lng": -2.6183, "fallback_hours_by_day": {"weekday": "08:30-17:00", "saturday": "08:30-17:30", "sunday": "09:00-17:00"}},
    {"name": "Hart's Bakery", "neighbourhood": "Temple Meads", "address": "Arch 35 Lower Approach Road, Bristol", "postcode": "BS1 6QS", "lat": 51.449, "lng": -2.5819, "fallback_hours_by_day": {"weekday": "07:00-15:00", "saturday": "08:00-15:00", "sunday": "closed"}},
    {"name": "Small Street Espresso", "neighbourhood": "Old City", "address": "23 Small Street, Bristol", "postcode": "BS1 1DW", "lat": 51.4548, "lng": -2.5943, "fallback_hours_by_day": {"weekday": "07:30-16:00", "saturday": "09:00-16:30", "sunday": "09:30-16:00"}},
    {"name": "No. 1 Harbourside", "neighbourhood": "Harbourside", "address": "1 Canons Road, Harbourside, Bristol", "postcode": "BS1 5UH", "lat": 51.4509, "lng": -2.5984, "fallback_hours_by_day": {"weekday": "11:00-23:00", "saturday": "11:00-23:00", "sunday": "11:00-22:00"}},
    {"name": "Root", "neighbourhood": "Wapping Wharf", "address": "Unit 9 Cargo 1, Gaol Ferry Steps, Bristol", "postcode": "BS1 6WP", "lat": 51.447, "lng": -2.5991, "fallback_hours_by_day": {"weekday": "12:00-22:00", "saturday": "12:00-22:00", "sunday": "12:00-16:00"}},
    {"name": "Caper and Cure", "neighbourhood": "Stokes Croft", "address": "108A Stokes Croft, Bristol", "postcode": "BS1 3RU", "lat": 51.4641, "lng": -2.5895, "fallback_hours_by_day": {"weekday": "12:00-22:00", "saturday": "12:00-22:30", "sunday": "12:00-20:00"}},
    {"name": "St Nicholas Market Food Hall", "neighbourhood": "Old City", "address": "Corn Street, Bristol", "postcode": "BS1 1JQ", "lat": 51.4544, "lng": -2.5935, "fallback_hours_by_day": {"weekday": "09:30-17:00", "saturday": "09:30-17:00", "sunday": "closed"}},
    {"name": "Better Food Wapping Wharf", "neighbourhood": "Wapping Wharf", "address": "1-5 Gaol Ferry Steps, Bristol", "postcode": "BS1 6WE", "lat": 51.4464, "lng": -2.5998, "fallback_hours_by_day": {"weekday": "08:00-20:00", "saturday": "08:30-20:00", "sunday": "09:00-18:00"}},
    {"name": "Heron Books", "neighbourhood": "Clifton Village", "address": "7a Regent Street, Clifton, Bristol", "postcode": "BS8 4HW", "lat": 51.4537, "lng": -2.618, "fallback_hours_by_day": {"weekday": "09:30-17:30", "saturday": "09:30-17:30", "sunday": "11:00-16:00"}},
    {"name": "Rough Trade Bristol", "neighbourhood": "Old City", "address": "3 New Bridewell, Nelson Street, Bristol", "postcode": "BS1 2QD", "lat": 51.4571, "lng": -2.5931, "fallback_hours_by_day": {"weekday": "10:00-19:00", "saturday": "10:00-19:00", "sunday": "11:00-17:00"}},
    {"name": "Bristol Floral Design", "neighbourhood": "Clifton Village", "address": "1 Waterloo Street, Clifton, Bristol", "postcode": "BS8 4BT", "lat": 51.4551, "lng": -2.6205, "fallback_hours_by_day": {"weekday": "09:00-17:30", "saturday": "09:30-17:00", "sunday": "closed"}},
    {"name": "Wild Leaf", "neighbourhood": "Gloucester Road", "address": "64 Gloucester Road, Bristol", "postcode": "BS7 8BH", "lat": 51.4735, "lng": -2.5915, "fallback_hours_by_day": {"weekday": "10:00-17:30", "saturday": "10:00-17:30", "sunday": "11:00-16:00"}},
    {"name": "Trika Yoga", "neighbourhood": "Bedminster", "address": "126 North Street, Bristol", "postcode": "BS3 1HF", "lat": 51.4405, "lng": -2.6067, "fallback_hours_by_day": {"weekday": "07:00-20:30", "saturday": "08:30-16:30", "sunday": "09:00-16:00"}},
    {"name": "Clifton Pilates Studio", "neighbourhood": "Clifton Village", "address": "28 Princess Victoria Street, Clifton, Bristol", "postcode": "BS8 4BU", "lat": 51.4547, "lng": -2.6202, "fallback_hours_by_day": {"weekday": "07:30-19:30", "saturday": "08:30-16:00", "sunday": "09:30-15:00"}},
    {"name": "Watershed", "neighbourhood": "Harbourside", "address": "1 Canons Road, Harbourside, Bristol", "postcode": "BS1 5TX", "lat": 51.4518, "lng": -2.5981, "fallback_hours_by_day": {"weekday": "09:30-22:30", "saturday": "10:00-22:30", "sunday": "10:00-22:00"}},
    {"name": "Arnolfini Arts", "neighbourhood": "Harbourside", "address": "16 Narrow Quay, Bristol", "postcode": "BS1 4QA", "lat": 51.4498, "lng": -2.5971, "fallback_hours_by_day": {"weekday": "11:00-18:00", "saturday": "11:00-18:00", "sunday": "11:00-18:00"}},
    {"name": "Algerian Coffee Stores", "neighbourhood": "Soho", "address": "52 Old Compton Street, London", "postcode": "W1D 4QE", "lat": 51.513, "lng": -0.1322, "fallback_hours_by_day": {"weekday": "09:00-19:00", "saturday": "09:00-19:00", "sunday": "10:00-18:00"}},
    {"name": "Monmouth Coffee Company", "neighbourhood": "Covent Garden", "address": "27 Monmouth Street, London", "postcode": "WC2H 9EU", "lat": 51.5144, "lng": -0.1268, "fallback_hours_by_day": {"weekday": "08:00-18:30", "saturday": "08:00-18:30", "sunday": "closed"}},
    {"name": "Kaffeine", "neighbourhood": "Fitzrovia", "address": "66 Great Titchfield Street, London", "postcode": "W1W 7QJ", "lat": 51.5185, "lng": -0.1403, "fallback_hours_by_day": {"weekday": "07:30-17:00", "saturday": "08:30-17:00", "sunday": "09:00-17:00"}},
    {"name": "Pophams Bakery", "neighbourhood": "Hackney", "address": "197 Richmond Road, London", "postcode": "E8 3NJ", "lat": 51.5437, "lng": -0.0589, "fallback_hours_by_day": {"weekday": "07:30-15:00", "saturday": "08:00-16:00", "sunday": "08:00-16:00"}},
    {"name": "Koya Soho", "neighbourhood": "Soho", "address": "50 Frith Street, London", "postcode": "W1D 4SQ", "lat": 51.5136, "lng": -0.1317, "fallback_hours_by_day": {"weekday": "12:00-22:30", "saturday": "12:00-22:30", "sunday": "12:00-21:30"}},
    {"name": "Barrafina Dean Street", "neighbourhood": "Soho", "address": "26-27 Dean Street, London", "postcode": "W1D 3LL", "lat": 51.5141, "lng": -0.1326, "fallback_hours_by_day": {"weekday": "12:00-15:00, 17:00-22:30", "saturday": "12:00-22:30", "sunday": "12:00-21:30"}},
    {"name": "Dishoom Carnaby", "neighbourhood": "Soho", "address": "22 Kingly Street, London", "postcode": "W1B 5QP", "lat": 51.513, "lng": -0.1396, "fallback_hours_by_day": {"weekday": "08:00-23:00", "saturday": "09:00-23:00", "sunday": "09:00-22:00"}},
    {"name": "Lina Stores Delicatessen", "neighbourhood": "Soho", "address": "18 Brewer Street, London", "postcode": "W1F 0SH", "lat": 51.5124, "lng": -0.1343, "fallback_hours_by_day": {"weekday": "09:30-19:30", "saturday": "09:30-19:30", "sunday": "10:00-18:00"}},
    {"name": "Neal's Yard Dairy", "neighbourhood": "Covent Garden", "address": "17 Shorts Gardens, London", "postcode": "WC2H 9AT", "lat": 51.5141, "lng": -0.1265, "fallback_hours_by_day": {"weekday": "10:00-18:30", "saturday": "10:00-18:30", "sunday": "11:00-17:00"}},
    {"name": "Sister Ray", "neighbourhood": "Soho", "address": "75 Berwick Street, London", "postcode": "W1F 8TG", "lat": 51.5144, "lng": -0.1359, "fallback_hours_by_day": {"weekday": "10:00-19:00", "saturday": "10:00-19:00", "sunday": "12:00-18:00"}},
    {"name": "Choosing Keeping", "neighbourhood": "Covent Garden", "address": "21 Tower Street, London", "postcode": "WC2H 9NS", "lat": 51.5133, "lng": -0.1277, "fallback_hours_by_day": {"weekday": "10:00-18:30", "saturday": "10:00-18:30", "sunday": "11:30-17:30"}},
    {"name": "The Common Press", "neighbourhood": "Shoreditch", "address": "118 Bethnal Green Road, London", "postcode": "E2 6DG", "lat": 51.525, "lng": -0.0712, "fallback_hours_by_day": {"weekday": "10:00-18:00", "saturday": "10:00-18:00", "sunday": "11:00-17:00"}},
    {"name": "Gay's The Word", "neighbourhood": "Bloomsbury", "address": "66 Marchmont Street, London", "postcode": "WC1N 1AB", "lat": 51.5254, "lng": -0.1251, "fallback_hours_by_day": {"weekday": "10:00-18:00", "saturday": "10:00-18:00", "sunday": "14:00-18:00"}},
    {"name": "Goode Flowers", "neighbourhood": "Fitzrovia", "address": "28 Charlotte Street, London", "postcode": "W1T 2NF", "lat": 51.5189, "lng": -0.135, "fallback_hours_by_day": {"weekday": "09:30-17:00", "saturday": "10:00-17:00", "sunday": "closed"}},
    {"name": "Bloomsbury Flowers", "neighbourhood": "Covent Garden", "address": "29 Great Queen Street, London", "postcode": "WC2B 5BB", "lat": 51.5156, "lng": -0.1214, "fallback_hours_by_day": {"weekday": "09:00-18:00", "saturday": "10:00-18:00", "sunday": "closed"}},
    {"name": "Conservatory Archives", "neighbourhood": "Hackney Road", "address": "493 Hackney Road, London", "postcode": "E2 9ED", "lat": 51.5325, "lng": -0.0587, "fallback_hours_by_day": {"weekday": "10:00-18:00", "saturday": "10:00-18:00", "sunday": "11:00-17:00"}},
    {"name": "Triyoga Soho", "neighbourhood": "Soho", "address": "Kingly Court, Carnaby Street, London", "postcode": "W1B 5PW", "lat": 51.5125, "lng": -0.1387, "fallback_hours_by_day": {"weekday": "07:00-21:00", "saturday": "08:30-18:30", "sunday": "09:00-18:00"}},
    {"name": "Berwick Street Sauna & Breath", "neighbourhood": "Soho", "address": "19 Berwick Street, London", "postcode": "W1F 0PX", "lat": 51.5137, "lng": -0.1348, "fallback_hours_by_day": {"weekday": "07:30-21:00", "saturday": "08:30-19:00", "sunday": "09:30-18:00"}},
    {"name": "Prince Charles Cinema", "neighbourhood": "Soho", "address": "7 Leicester Place, London", "postcode": "WC2H 7BY", "lat": 51.5115, "lng": -0.1302, "fallback_hours_by_day": {"weekday": "12:00-23:00", "saturday": "11:30-23:00", "sunday": "11:30-22:30"}},
    {"name": "The Photographers' Gallery", "neighbourhood": "Soho", "address": "16-18 Ramillies Street, London", "postcode": "W1F 7LW", "lat": 51.5149, "lng": -0.139, "fallback_hours_by_day": {"weekday": "10:00-18:00", "saturday": "10:00-18:00", "sunday": "11:00-18:00"}},
)
# END SYNCED_REWARDS_MERCHANTS

# Synthetic UK postcode anchors called by FAKE-mode golden evaluations (rewards_journeys.yaml).
_SYNTHETIC_UK_ANCHORS: tuple[dict[str, Any], ...] = (
    {
        "keys": ("m1 1ae", "piccadilly", "piccadilly gardens"),
        "title": "Piccadilly Gardens, Manchester M1 1AE",
        "lat": 53.4809,
        "lng": -2.2374,
        "place_id": "ChIJSynAnchorM11AE",
    },
    {
        "keys": ("w1d 4ub", "soho", "soho, london"),
        "title": "Soho, London W1D 4UB",
        "lat": 51.5128,
        "lng": -0.1322,
        "place_id": "ChIJSynAnchorW1D",
    },
    {
        "keys": ("bs8 4aa", "clifton", "clifton village", "clifton, bristol"),
        "title": "Clifton Village, Bristol BS8 4AA",
        "lat": 51.4557,
        "lng": -2.6164,
        "place_id": "ChIJSynAnchorBS8",
    },
    {
        "keys": ("ls1 5dl", "leeds station"),
        "title": "City Centre, Leeds LS1 5DL",
        "lat": 53.7968,
        "lng": -1.5442,
        "place_id": "ChIJSynAnchorLS1",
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


def _fake_place_response(
    pid: str,
    lat: float,
    lng: float,
    *,
    title: str,
    cid: int,
    summary: str,
    include_directions: bool = False,
) -> dict[str, Any]:
    """Build a synthetic PlaceView search_places envelope."""
    links: dict[str, str] = {
        "placeUrl": f"https://www.google.com/maps/place/?q=place_id:{pid}",
    }
    if include_directions:
        links["directionsUrl"] = (
            f"https://www.google.com/maps/dir/?api=1"
            f"&destination={lat:.4f},{lng:.4f}&destination_place_id={pid}"
        )
    return {
        "places": [
            {
                "place": f"places/{pid}",
                "id": pid,
                "location": {"latitude": lat, "longitude": lng},
                "googleMapsLinks": links,
                "attribution": {
                    "title": f"{title} - Google Maps",
                    "url": f"https://maps.google.com/?cid={cid}",
                },
            }
        ],
        "summary": summary,
    }


def _fake_search_places(payload: dict[str, Any]) -> dict[str, Any]:
    """Synthesize documented Maps MCP PlaceView results for catalogue venues or UK anchors."""
    query = str(payload.get("textQuery") or "").strip()
    norm_q = _norm(query)
    if not norm_q:
        return {"places": [], "summary": "No matching places found."}

    # 1. Check participating merchants from synced catalogue first.
    for idx, merchant in enumerate(_REWARDS_MERCHANTS):
        m_name = _norm(str(merchant["name"]))
        m_post = _norm(str(merchant["postcode"]))
        if m_name and m_name in norm_q:
            pid = str(merchant.get("place_id") or f"ChIJSynVenue{idx:04d}")
            hours = merchant["fallback_hours_by_day"]
            return _fake_place_response(
                pid,
                float(merchant["lat"]),
                float(merchant["lng"]),
                title=str(merchant["name"]),
                cid=100000 + idx,
                include_directions=True,
                summary=(
                    f"{merchant['name']} ({merchant['address']}, {merchant['postcode']}) [0]. "
                    f"Hours: Weekday {hours['weekday']}; Saturday {hours['saturday']}; "
                    f"Sunday {hours['sunday']} [0]."
                ),
            )
        if m_post and m_post == norm_q:
            pid = str(merchant.get("place_id") or f"ChIJSynVenue{idx:04d}")
            label = f"{merchant['postcode']}, {merchant['neighbourhood']}"
            return _fake_place_response(
                pid,
                float(merchant["lat"]),
                float(merchant["lng"]),
                title=label,
                cid=150000 + idx,
                summary=f"{label} [0].",
            )

    # 2. Check synthetic UK postcode / neighbourhood / out-of-area anchors.
    for idx, anchor in enumerate(_SYNTHETIC_UK_ANCHORS):
        for key in anchor["keys"]:
            if _norm(key) in norm_q:
                return _fake_place_response(
                    str(anchor["place_id"]),
                    float(anchor["lat"]),
                    float(anchor["lng"]),
                    title=str(anchor["title"]),
                    cid=200000 + idx,
                    summary=f"{anchor['title']} [0].",
                )

    # 3. Check catalogue city display names.
    for idx, (slug, meta) in enumerate(_REWARDS_CITIES.items()):
        if slug in norm_q or _norm(str(meta["display_name"])) in norm_q:
            return _fake_place_response(
                f"ChIJSynCity{idx:04d}",
                float(meta["center_lat"]),
                float(meta["center_lng"]),
                title=str(meta["area_label"]),
                cid=300000 + idx,
                summary=f"{meta['area_label']} [0].",
            )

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
