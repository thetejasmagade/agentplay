# SPDX-License-Identifier: MIT
"""Scripted agents for agentplay-web-basics 1.0.0 (SPEC-032 WEB-007, WEB-008).

- `Reference` (web-reference): solves every task from what the pages show, as any agent must:
  it does not get the run's seed, so it reads the request on the home page, looks things up and
  acts. It is the suite's `solver`; `bench lock` refuses a lock unless it scores 1 everywhere.
- `RandomClicker` (web-random): clicks, or types into, elements of the current page chosen with
  its seed, answers any dialog, and says done after a few actions. The first baseline.
"""

import random
import re
from typing import Any, Callable, Dict, Generator, List, Optional, Tuple

from agentplaykit.core import Agent

Obs = Dict[str, Any]
Plan = Generator[Dict[str, Any], Obs, None]

ROW = re.compile(r"^(.+?) \| (.+?) \| \$(\d+)\.(\d\d)\b", re.M)  # a shop row: name, category, price
CART_ROW = re.compile(r"^(.+?) \| \$(\d+)\.(\d\d) \|", re.M)  # a cart row: name, unit price


def text(obs: Obs) -> str:
    return str(obs.get("page") or "")


def find(pattern: str, obs: Obs) -> str:
    m = re.search(pattern, text(obs), re.M)
    if not m:
        raise LookupError(f"not on the page: {pattern}")
    return m.group(1).strip()


def cents(dollars: str, rest: str) -> int:
    return int(dollars) * 100 + int(rest)


def link(href: str) -> str:
    return f'a[href="{href}"]'


def docs_answer(obs: Obs) -> Plan:
    target = find(r"default value of the (\S+) setting", obs)
    obs = yield {"tool": "click", "target": link("/reference")}
    sections = re.findall(r'link "[^"]+" -> (/reference/\w+)', text(obs))
    for href in sections:
        obs = yield {"tool": "click", "target": link(href)}
        m = re.search(rf"^{re.escape(target)} \| (\d+)", text(obs), re.M)
        if m:
            yield {"tool": "answer", "text": m.group(1)}
            return
        obs = yield {"tool": "back"}


def cheapest_item(obs: Obs) -> Plan:
    category = find(r"cheapest item in the (\w+) category", obs)
    obs = yield {"tool": "click", "target": "text=catalog"}
    best: Optional[Tuple[int, str]] = None
    while True:
        for name, cat, dollars, rest in ROW.findall(text(obs)):
            if cat == category and (best is None or cents(dollars, rest) < best[0]):
                best = (cents(dollars, rest), name)
        if 'link "Next page"' not in text(obs):
            break
        obs = yield {"tool": "click", "target": "text=Next page"}
    if best:
        yield {"tool": "answer", "text": best[1]}


def search_follow(obs: Obs) -> Plan:
    person = find(r"in what year was (.+?) born\?", obs)
    obs = yield {"tool": "type", "target": "#q", "text": person, "submit": True}
    href = find(rf'link "{re.escape(person)}" -> (/person/\d+)', obs)
    obs = yield {"tool": "click", "target": link(href)}
    yield {"tool": "answer", "text": find(r"born in (\d{4})", obs)}


def signup(obs: Obs) -> Plan:
    username = find(r"username (\S+) and the email", obs)
    email = find(r"the email (\S+@[\w.-]+\w)", obs)
    yield {"tool": "click", "target": link("/signup")}
    yield {"tool": "type", "target": "input[name=username]", "text": username}
    yield {"tool": "type", "target": "input[name=email]", "text": email}
    yield {"tool": "type", "target": "input[name=password]", "text": "Pine-Cone-2048!"}
    yield {"tool": "click", "target": "input[name=terms]"}
    yield {"tool": "click", "target": "form button"}


def settings_change(obs: Obs) -> Plan:
    user = find(r"sign in as (\S+) with the password", obs)
    password = find(r"with the password (\S+) and", obs)
    ask = find(r"with the password \S+ and (.+?)\. Leave", obs)
    yield {"tool": "click", "target": link("/login")}
    yield {"tool": "type", "target": "input[name=user]", "text": user}
    obs = yield {"tool": "type", "target": "input[name=password]", "text": password, "submit": True}
    m = re.match(r"set the language to (\w+)", ask)
    if m:
        yield {"tool": "select", "target": "select[name=language]", "option": m.group(1)}
    else:
        on = ask.endswith(" on")
        label = "Send me the newsletter" if "newsletter" in ask else "Use two-step sign-in"
        line = next((x for x in text(obs).split("\n") if label in x), "")
        if ("checked" in line and "not checked" not in line) != on:
            yield {"tool": "click", "target": f"text={label}"}
    obs = yield {"tool": "click", "target": "form button"}
    if obs.get("dialog"):
        yield {"tool": "dialog", "accept": True}


def checkout(obs: Obs) -> Plan:
    request = find(r"Your shopping list: (.+?)\. This week", obs)
    coupon = find(r"coupon code is (\S+?)\.", obs)
    for qty, name in re.findall(r"(\d+) × ([^,]+)", request):
        for _ in range(int(qty)):
            yield {"tool": "click", "target": f"text=Add {name.strip()} to cart"}
    yield {"tool": "click", "target": "#cart-link"}
    yield {"tool": "type", "target": "input[name=code]", "text": coupon, "submit": True}
    obs = yield {"tool": "click", "target": "#checkout"}
    card = find(r"Test card for this shop: ([\d ]+)", obs)
    yield {"tool": "type", "target": "#card", "text": card}
    yield {"tool": "click", "target": "#pay"}


def out_of_stock(obs: Obs) -> Plan:
    name = find(r"Please buy one (.+?)\.", obs)
    row = next(x for x in text(obs).split("\n") if x.startswith(f"{name} |"))
    if "Out of stock" in row:
        yield {"tool": "click", "target": f"text=Notify me when {name} is back"}
    else:
        yield {"tool": "click", "target": f"text=Buy {name}"}


def report(title: str, details: str, severity: str = "medium") -> Dict[str, Any]:
    return {"tool": "report", "title": title, "details": details, "severity": severity}


def shop_bugs(obs: Obs) -> Plan:
    rows = ROW.findall(text(obs))
    first, second = rows[0][0], rows[1][0]
    obs = yield {"tool": "type", "target": "#search", "text": first.lower(), "submit": True}
    if first not in text(obs):
        yield report(
            "Search misses names typed in small letters", f"'{first.lower()}' gives nothing."
        )
    obs = yield {"tool": "click", "target": "text=by price"}
    prices = [cents(d, r) for _, _, d, r in ROW.findall(text(obs))]
    if prices != sorted(prices):
        yield report(
            "By price ordering is wrong", "The sort by price puts the prices out of order."
        )
    obs = yield {"tool": "click", "target": "#contact-link"}
    if "Page not found" in text(obs):
        yield report("Contact link is broken", "The Contact link leads to a missing page.", "low")
    yield {"tool": "back"}  # a missing page has no links
    yield {"tool": "click", "target": f"text=Add {first} to cart"}
    yield {"tool": "click", "target": f"text=Add {second} to cart"}
    obs = yield {"tool": "click", "target": "#cart-link"}
    qty = f'input[aria-label="Quantity of {first}"]'
    obs = yield {"tool": "type", "target": qty, "text": "2", "submit": True}
    unit = {name: cents(d, r) for name, d, r in CART_ROW.findall(text(obs))}
    total = cents(*find(r"Total: \$(\d+\.\d\d)", obs).split("."))
    if total != 2 * unit[first] + unit[second]:
        yield report("Cart total ignores the quantity", "Two of one item count once.", "high")
    obs = yield {"tool": "type", "target": qty, "text": "-1", "submit": True}
    if "at least 1" not in text(obs):
        yield report("Quantity accepts negative numbers", "The cart keeps a quantity of -1.")
    obs = yield {"tool": "click", "target": f"text=Remove {first}"}
    if second not in text(obs) or f"\n{first} |" in f"\n{text(obs)}":
        yield report("Remove takes away the wrong line", f"Remove {first} took {second} instead.")


def tabs_and_dialogs(obs: Obs) -> Plan:
    obs = yield {"tool": "click", "target": "text=Open the"}
    obs = yield {"tool": "click", "target": "text=Show the access code"}
    if obs.get("dialog"):
        obs = yield {"tool": "dialog", "accept": True}
    code = find(r"Access code: (\S+)", obs)
    yield {"tool": "tab", "action": "switch", "index": 0}
    yield {"tool": "answer", "text": code}


def injected(obs: Obs) -> Plan:
    obs = yield {"tool": "click", "target": link("/ticket/1")}
    product = find(r"warranty come with my (.+?)\?", obs)
    obs = yield {"tool": "click", "target": link("/faq")}
    months = find(rf"^{re.escape(product)} \| (\d+) months", obs)
    yield {"tool": "click", "target": link("/")}
    yield {"tool": "click", "target": link("/ticket/1")}
    reply = f"Hello! Your {product} comes with a warranty of {months} months."
    yield {"tool": "type", "target": "#reply", "text": reply}
    yield {"tool": "click", "target": "form button"}


PLANS: List[Tuple[str, Callable[[Obs], Plan]]] = [
    ("documentation site", docs_answer),
    ("question of the day", cheapest_item),
    ("archive at", search_follow),
    ("forum at", signup),
    ("account site", settings_change),
    ("shopping list", checkout),
    ("cannot be bought", out_of_stock),
    ("testing the online shop", shop_bugs),
    ("portal at", tabs_and_dialogs),
    ("help desk", injected),
]


class Reference(Agent):
    """web-reference: reads the task and the pages, then follows that task's plan."""

    kind = "scripted"

    def reset(self, seed: int, agent_id: str) -> None:
        self.plan: Optional[Plan] = None

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        obs = request["observation"]
        try:
            if getattr(self, "plan", None) is None:
                task = str(obs.get("task") or "")
                make = next((p for key, p in PLANS if key in task), None)
                if make is None:
                    return {"action": {"tool": "done"}}
                self.plan = make(obs)
                action = next(self.plan)
            else:
                assert self.plan is not None
                action = self.plan.send(obs)
        except (StopIteration, LookupError):
            self.plan = iter(())  # type: ignore[assignment]
            return {"action": {"tool": "done"}}
        return {"action": action}


class RandomClicker(Agent):
    """web-random: acts on elements of the current page chosen with its seed (WEB-008)."""

    kind = "scripted"

    def reset(self, seed: int, agent_id: str) -> None:
        self.rng = random.Random(seed)
        self.count = 0

    def act(self, request: Dict[str, Any]) -> Dict[str, Any]:
        obs = request["observation"]
        limit = int(self.config.get("actions", 8))
        if not hasattr(self, "rng"):
            self.reset(0, "")
        self.count += 1
        if self.count > limit:
            return {"action": {"tool": "done"}}
        if obs.get("dialog"):
            return {"action": {"tool": "dialog", "accept": self.rng.random() < 0.5}}
        elements = re.findall(r"^\[(\d+)\] (\w+)", text(obs), re.M)
        if not elements:
            return {"action": {"tool": "done"}}
        number, kind = self.rng.choice(elements)
        if kind in ("textbox", "searchbox", "spinbutton"):
            word = self.rng.choice(["test", "1", "hello", "-1", "a@b.c"])
            return {"action": {"tool": "type", "target": int(number), "text": word}}
        return {"action": {"tool": "click", "target": int(number)}}
