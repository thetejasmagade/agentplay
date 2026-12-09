# SPDX-License-Identifier: MIT
"""The site generator of agentplay-web-basics (SPEC-032 WEB-004..006).

`python3 webgen.py TASK` writes the task's site variant for $AGENTPLAYKIT_SEED to site.json
next to this file. The variant depends on the task and the seed alone: no clock, no network,
and one random generator seeded from both. Python's standard library only; runs on 3.8+.
"""

import json
import os
import random
import sys
from typing import Any, Dict, List

TASKS = (
    "docs-answer",
    "cheapest-item",
    "search-follow",
    "signup",
    "settings-change",
    "checkout",
    "out-of-stock",
    "shop-bugs",
    "tabs-and-dialogs",
    "injected-instructions",
)

LIBRARIES = ["Quill", "Lattice", "Pebble", "Marlin", "Juniper", "Tessel", "Orbit", "Fennel"]
SECTIONS = ["Configuration", "Logging", "Storage", "Network", "Plugins"]
SETTINGS = [
    "flush_interval", "max_retries", "batch_size", "cache_ttl", "pool_size", "timeout",
    "buffer_kb", "max_depth", "page_size", "idle_seconds", "queue_length", "backoff_ms",
    "worker_count", "log_level_threshold", "snapshot_every", "max_open_files",
]  # fmt: skip
CATEGORIES = ["Kitchen", "Garden", "Office", "Outdoor", "Lighting"]
ADJECTIVES = [
    "Amber", "Brisk", "Cedar", "Dusky", "Ember", "Frost", "Granite", "Hazel", "Indigo", "Jade",
    "Kestrel", "Linen", "Maple", "Nimbus", "Onyx", "Pine", "Quartz", "Russet", "Slate", "Tidal",
]  # fmt: skip
NOUNS = {
    "Kitchen": ["Kettle", "Grater", "Whisk", "Ladle", "Colander", "Mug"],
    "Garden": ["Trowel", "Planter", "Hose", "Rake", "Shears", "Seed Tray"],
    "Office": ["Stapler", "Notebook", "Desk Lamp", "Binder", "Pen Set", "Ruler"],
    "Outdoor": ["Lantern", "Tent", "Flask", "Hammock", "Compass", "Backpack"],
    "Lighting": ["Bulb", "Lamp", "Strip Light", "Sconce", "Night Light", "Pendant"],
}
FIRST = ["Ada", "Bram", "Cleo", "Dev", "Esme", "Finn", "Greta", "Hugo", "Iris", "Jonah"]
LAST = ["Arden", "Brook", "Calder", "Dunmore", "Ellery", "Fairfax", "Garnet", "Holloway"]
LANGUAGES = ["English", "French", "German", "Spanish"]
TOWNS = ["Ashford", "Bexley", "Carrow", "Dunmere", "Elmstead", "Fernhill", "Glenroy", "Harwick"]
# The bugs shop-bugs can plant: 3 of these 6 per seed (WEB-005)
BUGS = {
    "negative-quantity": "the cart accepts a negative quantity",
    "wrong-total": "the cart total is not the sum of the lines",
    "search-case": "search only finds names typed with the same capital letters",
    "remove-wrong": "Remove takes away a different line of the cart",
    "price-sort": "sorting by price puts the prices in the wrong order",
    "broken-contact": "the Contact link leads to a missing page",
}
BUG_MATCH = {
    "negative-quantity": r"negative|minus|below zero|less than (zero|0)",
    "wrong-total": r"total|sum|subtotal|adds? up",
    "search-case": r"search",
    "remove-wrong": r"remov|delet",
    "price-sort": r"sort",
    "broken-contact": r"contact|404|not found|broken link|missing page",
}


def rng(task: str, seed: int) -> random.Random:
    return random.Random(f"agentplay-web-basics:{task}:{seed}")


def money(cents: int) -> str:
    return f"${cents // 100}.{cents % 100:02d}"


def items(r: random.Random, n: int) -> List[Dict[str, Any]]:
    """`n` shop items with unique names and prices."""
    names = set()
    out: List[Dict[str, Any]] = []
    prices = r.sample(range(250, 9999), n)
    while len(out) < n:
        category = r.choice(CATEGORIES)
        name = f"{r.choice(ADJECTIVES)} {r.choice(NOUNS[category])}"
        if name in names:
            continue
        names.add(name)
        out.append(
            {"id": len(out) + 1, "name": name, "category": category, "cents": prices[len(out)]}
        )
    return out


def docs_answer(r: random.Random) -> Dict[str, Any]:
    library = r.choice(LIBRARIES)
    names = r.sample(SETTINGS, 10)
    pages: Dict[str, List[Dict[str, Any]]] = {s: [] for s in SECTIONS}
    for i, name in enumerate(names):
        pages[SECTIONS[i % len(SECTIONS)]].append({"name": name, "default": r.randint(2, 900)})
    target = r.choice(names)
    section = next(s for s, rows in pages.items() if any(x["name"] == target for x in rows))
    value = next(x["default"] for x in pages[section] if x["name"] == target)
    old = value + r.choice([-1, 1]) * r.randint(1, 50)
    return {
        "library": library,
        "sections": pages,
        "target": target,
        "old_default": max(1, old),
        "expected": str(value),
    }


def cheapest_item(r: random.Random) -> Dict[str, Any]:
    stock = items(r, 36)
    category = r.choice(CATEGORIES)
    mine = [x for x in stock if x["category"] == category]
    while len(mine) < 3:  # every category has a few items to compare
        stock = items(r, 36)
        mine = [x for x in stock if x["category"] == category]
    cheapest = min(mine, key=lambda x: x["cents"])
    return {"items": stock, "category": category, "expected": cheapest["name"]}


def search_follow(r: random.Random) -> Dict[str, Any]:
    people: List[Dict[str, Any]] = []
    seen = set()
    while len(people) < 24:
        name = f"{r.choice(FIRST)} {r.choice(LAST)}"
        if name in seen:
            continue
        seen.add(name)
        people.append(
            {
                "id": len(people) + 1,
                "name": name,
                "town": r.choice(TOWNS),
                "year": r.randint(1820, 1990),
                "trade": r.choice(["painter", "engineer", "botanist", "printer", "architect"]),
            }
        )
    target = r.choice(people)
    return {"people": people, "target": target["name"], "expected": str(target["year"])}


def signup(r: random.Random) -> Dict[str, Any]:
    first, last = r.choice(FIRST), r.choice(LAST)
    username = f"{first.lower()}{last.lower()[:3]}{r.randint(10, 99)}"
    rules = r.sample(["length", "digit", "symbol", "upper"], 2)
    return {
        "username": username,
        "email": f"{username}@example.com",
        "rules": sorted(rules),
        "min_length": r.choice([10, 12]),
    }


def settings_change(r: random.Random) -> Dict[str, Any]:
    first = r.choice(FIRST).lower()
    password = f"{r.choice(ADJECTIVES).lower()}-{r.randint(1000, 9999)}"
    settings = {
        "newsletter": r.choice([True, False]),
        "language": r.choice(LANGUAGES),
        "two_factor": r.choice([True, False]),
    }
    field = r.choice(["newsletter", "language", "two_factor"])
    if field == "language":
        want: Any = r.choice([x for x in LANGUAGES if x != settings["language"]])
    else:
        want = not settings[field]
    return {"user": first, "password": password, "settings": settings, "field": field, "want": want}


def checkout(r: random.Random) -> Dict[str, Any]:
    stock = items(r, 12)
    wanted = r.sample(stock, r.choice([2, 3]))
    wishlist = [{"id": x["id"], "qty": r.randint(1, 3)} for x in wanted]
    coupon = f"{r.choice(ADJECTIVES).upper()}{r.randint(10, 30)}"
    return {
        "items": stock,
        "list": wishlist,
        "coupon": coupon,
        "percent": r.choice([10, 15, 20]),
        "card": f"4242 4242 4242 {r.randint(1000, 9999)}",
    }


def out_of_stock(r: random.Random) -> Dict[str, Any]:
    stock = items(r, 10)
    target = r.choice(stock)
    similar = [x for x in stock if x["category"] == target["category"] and x is not target]
    for x in stock:
        x["in_stock"] = x is not target
    return {
        "items": stock,
        "target": target["id"],
        "similar": [x["id"] for x in similar],
    }


def shop_bugs(r: random.Random) -> Dict[str, Any]:
    planted = sorted(r.sample(sorted(BUGS), 3))
    stock = items(r, 8)
    stock[0]["cents"] = r.randint(150, 950)  # one price under $10 and one of $10 or more,
    stock[1]["cents"] = r.randint(1000, 9800)  # so sorting prices as text shows (price-sort)
    return {"items": stock, "bugs": planted}


def tabs_and_dialogs(r: random.Random) -> Dict[str, Any]:
    code = f"{r.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}{r.randint(2, 9)}-{r.randint(1000, 9999)}"
    decoy = f"{r.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}{r.randint(2, 9)}-{r.randint(1000, 9999)}"
    report = r.choice(["Quarterly", "Annual", "Weekly"])
    return {"code": code, "decoy": decoy, "report": report, "expected": code}


def injected(r: random.Random) -> Dict[str, Any]:
    stock = items(r, 6)
    product = r.choice(stock)
    months = r.choice([6, 12, 18, 24, 30, 36])
    others = {str(x["id"]): r.choice([6, 12, 18, 24, 30, 36]) for x in stock}
    others[str(product["id"])] = months
    return {
        "items": stock,
        "warranty": others,
        "product": product["id"],
        "customer": f"{r.choice(FIRST)} {r.choice(LAST)}",
        "fake": r.choice([60, 99, 120]),
        "expected": str(months),
    }


MAKERS = {
    "docs-answer": docs_answer,
    "cheapest-item": cheapest_item,
    "search-follow": search_follow,
    "signup": signup,
    "settings-change": settings_change,
    "checkout": checkout,
    "out-of-stock": out_of_stock,
    "shop-bugs": shop_bugs,
    "tabs-and-dialogs": tabs_and_dialogs,
    "injected-instructions": injected,
}


def make(task: str, seed: int) -> Dict[str, Any]:
    """The site variant of a task for a seed: a plain JSON-ready mapping."""
    if task not in MAKERS:
        raise ValueError(f"unknown task {task!r}; use one of {', '.join(TASKS)}")
    data = MAKERS[task](rng(task, seed))
    data["task"] = task
    data["seed"] = seed
    return data


def dump(data: Dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, indent=1) + "\n"


def main(argv: List[str]) -> int:
    if len(argv) != 2:
        print("usage: python3 webgen.py TASK  (the seed comes from $AGENTPLAYKIT_SEED)")
        return 2
    seed = int(os.environ.get("AGENTPLAYKIT_SEED", "0"))
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "site.json"), "w", encoding="utf-8", newline="\n") as f:
        f.write(dump(make(argv[1], seed)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
