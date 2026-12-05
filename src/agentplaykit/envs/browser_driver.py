# SPDX-License-Identifier: MIT
# ruff: noqa: E501 - DRIVER and PROXY are programs kept as text, run inside containers
"""Programs the browser world (SPEC-031) runs inside its containers, kept here as text.

`DRIVER` runs in a member's container: it keeps one headless Chromium open for the whole run
and answers one JSON request per line on stdin with one JSON line on stdout. It is never
imported on the host (it needs Playwright, which only the browser image has).

`PROXY` runs in its own container, the browser's only way out when `network` is `allow` or
`on` (BRW-006): it resolves host names itself, refuses hosts that are not allowed with 403,
and logs every decision as a JSON line.
"""

from __future__ import annotations

RESULT_PREFIX = "AGENTPLAYKIT "

DRIVER = r'''
import asyncio, base64, hashlib, json, sys
from urllib.parse import urljoin, urlsplit
from playwright.async_api import async_playwright

CFG = json.load(open(sys.argv[1]))
PREFIX = "AGENTPLAYKIT "
LOCAL = {"localhost", "127.0.0.1", "::1"}
SAFE = {"GET", "HEAD", "OPTIONS"}
MS = int(float(CFG.get("action_s", 15)) * 1000)

SNAPSHOT_JS = r"""
([start, maxText]) => {
  for (const e of document.querySelectorAll('[data-apref]')) e.removeAttribute('data-apref');
  const lines = []; let cur = ''; let n = start; const boxes = {}; let above = 0;
  const flush = () => { const t = cur.trim(); if (t) lines.push(t); cur = ''; };
  const shown = (el) => { const s = getComputedStyle(el);
    return s.display !== 'none' && s.visibility !== 'hidden' && s.visibility !== 'collapse'; };
  const sized = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const ROLES = ['button','link','checkbox','radio','tab','menuitem','option','switch','textbox',
                 'combobox','slider','searchbox','spinbutton'];
  const acts = (el) => { const t = el.tagName;
    if (t === 'A' && el.hasAttribute('href')) return true;
    if (['BUTTON','SELECT','TEXTAREA','SUMMARY'].includes(t)) return true;
    if (t === 'INPUT') return el.type !== 'hidden';
    const r = el.getAttribute('role'); if (r && ROLES.includes(r)) return true;
    if (el.isContentEditable && !(el.parentElement && el.parentElement.isContentEditable)) return true;
    return el.hasAttribute('onclick'); };
  const roleOf = (el) => { const r = el.getAttribute('role'); if (r) return r; const t = el.tagName;
    if (t === 'A') return 'link'; if (t === 'BUTTON' || t === 'SUMMARY') return 'button';
    if (t === 'SELECT') return 'select'; if (t === 'TEXTAREA') return 'textbox';
    if (t === 'INPUT') { const ty = (el.type || 'text').toLowerCase();
      if (['button','submit','reset','image'].includes(ty)) return 'button';
      if (ty === 'checkbox' || ty === 'radio') return ty;
      if (ty === 'range') return 'slider'; if (ty === 'number') return 'spinbutton';
      if (ty === 'search') return 'searchbox'; return 'textbox'; }
    if (el.isContentEditable) return 'textbox'; return 'button'; };
  const clip = (s, k) => { s = (s || '').replace(/\s+/g, ' ').trim(); return s.length > k ? s.slice(0, k - 1) + '…' : s; };
  const nameOf = (el) => {
    const a = el.getAttribute('aria-label'); if (a) return clip(a, 80);
    const by = el.getAttribute('aria-labelledby');
    if (by) { const t = by.split(/\s+/).map(i => { const x = document.getElementById(i); return x ? x.innerText : ''; }).join(' '); if (t.trim()) return clip(t, 80); }
    if (el.labels && el.labels.length) { const t = Array.from(el.labels).map(l => l.innerText).join(' '); if (t.trim()) return clip(t, 80); }
    if (el.tagName === 'INPUT' && ['button','submit','reset'].includes((el.type || '').toLowerCase())) return clip(el.value || el.type, 80);
    if (el.tagName !== 'SELECT' && el.tagName !== 'TEXTAREA' && el.tagName !== 'INPUT') {
      const t = el.innerText; if (t && t.trim()) return clip(t, 80);
      const img = el.querySelector('img[alt]'); if (img) return clip(img.alt, 80); }
    return clip(el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') || '', 80); };
  const stateOf = (el) => { const out = []; const t = el.tagName;
    if (t === 'INPUT' && (el.type === 'checkbox' || el.type === 'radio')) out.push(el.checked ? 'checked' : 'not checked');
    else if (t === 'INPUT' && el.type === 'password') out.push('value="' + '•'.repeat(Math.min(el.value.length, 12)) + '"');
    else if (t === 'INPUT' && !['button','submit','reset','image'].includes(el.type)) out.push('value=' + JSON.stringify(clip(el.value, 120)));
    else if (t === 'TEXTAREA') out.push('value=' + JSON.stringify(clip(el.value, 200)));
    else if (el.isContentEditable && t !== 'BODY') out.push('value=' + JSON.stringify(clip(el.innerText, 200)));
    if (t === 'SELECT') { const o = el.options[el.selectedIndex];
      out.push('selected=' + JSON.stringify(o ? clip(o.text, 60) : ''));
      out.push('options: ' + Array.from(el.options).slice(0, 25).map(x => clip(x.text, 40)).join(' | ')); }
    if (t === 'A') { const h = el.getAttribute('href') || ''; if (h && !h.startsWith('javascript:')) out.push('-> ' + clip(h, 80)); }
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') out.push('disabled');
    if (el.getAttribute('aria-expanded')) out.push(el.getAttribute('aria-expanded') === 'true' ? 'expanded' : 'collapsed');
    return out.length ? ' ' + out.join(' ') : ''; };
  const BLOCK = /^(block|flex|grid|table|list-item|table-row|flow-root)$/;
  const walk = (node) => {
    if (node.nodeType === 3) { const t = node.textContent.replace(/\s+/g, ' ');
      if (t.trim()) { const p = node.parentElement; if (p && p.getBoundingClientRect().bottom < 0) { above++; return; } cur += t; }
      return; }
    if (node.nodeType !== 1) return;
    const el = node; const t = el.tagName;
    if (['SCRIPT','STYLE','NOSCRIPT','TEMPLATE','HEAD','IFRAME','FRAME','OBJECT','EMBED','SVG'].includes(t)) return;
    if (!shown(el)) return;
    if (acts(el)) {
      if (!sized(el)) return;
      const r = el.getBoundingClientRect();
      if (r.bottom < 0) { above++; return; }
      flush(); n++; el.setAttribute('data-apref', String(n));
      boxes[n] = [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)];
      lines.push('[' + n + '] ' + roleOf(el) + ' ' + JSON.stringify(nameOf(el)) + stateOf(el));
      return; }
    if (t === 'BR') { flush(); return; }
    const block = BLOCK.test(getComputedStyle(el).display);
    if (block) flush();
    else if ((t === 'TD' || t === 'TH') && cur.trim()) cur += ' | ';
    if (t === 'IMG' && el.alt && sized(el)) cur += ' [image: ' + clip(el.alt, 60) + '] ';
    for (const c of el.childNodes) walk(c);
    if (el.shadowRoot) for (const c of el.shadowRoot.childNodes) walk(c);
    if (block) flush(); };
  walk(document.body || document.documentElement); flush();
  return {lines, next: n, boxes, above};
}
"""


def out(obj):
    sys.stdout.write(PREFIX + json.dumps(obj) + "\n")
    sys.stdout.flush()


def host_of(url):
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def allowed(host):
    if host in LOCAL:
        return True
    if CFG["network"] == "on":
        return True
    if CFG["network"] == "allow":
        for entry in CFG.get("allow") or []:
            if entry.startswith("*."):
                if host.endswith(entry[1:]):
                    return True
            elif host == entry:
                return True
    return False


class Problem(Exception):
    pass


class State:
    def __init__(self):
        self.pages = []
        self.active = 0
        self.events = []
        self.seq = 0
        self.requests = []
        self.dialog = None
        self.dialog_seen = asyncio.Event()
        self.pending = None
        self.refs = {}
        self.ctx = None
        self.box = None
        self.nav_blocked = None


S = State()


def event(kind, **data):
    S.seq += 1
    S.events.append(dict(data, seq=S.seq, kind=kind))
    if len(S.events) > 2000:
        del S.events[:1000]


def page():
    if not S.pages:
        raise Problem("no tab is open; open one with tab(open)")
    S.active = max(0, min(S.active, len(S.pages) - 1))
    return S.pages[S.active]


async def route(r, request):
    url = request.url
    scheme = urlsplit(url).scheme
    if scheme not in ("http", "https"):
        await r.continue_()
        return
    host = host_of(url)
    why = None
    if not allowed(host):
        why = "not allowed"
    elif CFG.get("read_only") and host not in LOCAL and request.method not in SAFE:
        why = "read-only"
    if why is None:
        await r.continue_()
        return
    try:
        frame = request.frame.url
    except Exception:
        frame = ""
    entry = {"method": request.method, "url": url[:300], "host": host, "allowed": False,
             "why": why, "page": frame[:300]}
    S.requests.append(entry)
    event("blocked", host=host, method=request.method, url=url[:300], page=frame[:300], why=why)
    try:
        main_page = request.is_navigation_request() and request.frame.parent_frame is None
    except Exception:
        main_page = False
    if main_page:
        S.nav_blocked = (host, why)
    await r.abort("blockedbyclient")


async def ws_route(ws):
    host = host_of(ws.url.replace("ws://", "http://", 1).replace("wss://", "https://", 1))
    why = None
    if not allowed(host):
        why = "not allowed"
    elif CFG.get("read_only") and host not in LOCAL:
        why = "read-only"
    if why is None:
        ws.connect_to_server()
        return
    S.requests.append({"method": "WEBSOCKET", "url": ws.url[:300], "host": host,
                       "allowed": False, "why": why})
    event("blocked", host=host, method="WEBSOCKET", url=ws.url[:300], page="", why=why)
    await ws.close(code=1008, reason="blocked")


def watch(p):
    if p in S.pages:
        return
    S.pages.append(p)
    tracked = {}

    def on_request(req):
        entry = {"method": req.method, "url": req.url[:300], "host": host_of(req.url),
                 "allowed": True}
        tracked[id(req)] = entry
        if not req.url.startswith(("data:", "blob:")):
            S.requests.append(entry)

    def on_response(resp):
        entry = tracked.pop(id(resp.request), None)
        if entry is not None:
            entry["status"] = resp.status

    def on_failed(req):
        entry = tracked.pop(id(req), None)
        if entry is not None and entry.get("allowed"):
            entry["failed"] = (req.failure or "failed")[:120]

    def on_console(msg):
        if msg.type == "error" and "ERR_BLOCKED_BY_CLIENT" not in msg.text:
            event("console", text=msg.text[:500], page=p.url[:300])

    def on_dialog(d):
        S.dialog = d
        event("dialog", type=d.type, message=d.message[:500])
        S.dialog_seen.set()

    def on_close(_):
        if p in S.pages:
            i = S.pages.index(p)
            S.pages.remove(p)
            if S.active >= i and S.active > 0:
                S.active -= 1

    p.on("request", on_request)
    p.on("response", on_response)
    p.on("requestfailed", on_failed)
    p.on("console", on_console)
    p.on("pageerror", lambda e: event("console", text=str(e)[:500], page=p.url[:300]))
    p.on("dialog", on_dialog)
    p.on("close", on_close)


def on_page(p):
    if p not in S.pages:
        watch(p)
        S.active = len(S.pages) - 1
        if len(S.pages) > 1:
            event("tab", text="a new tab opened: " + (p.url or "about:blank")[:200])


async def snapshot():
    """The page as text, with numbered elements (BRW-014); None while a dialog is open."""
    if S.dialog is not None:
        return None
    p = page()
    lines, boxes, above, n = [], {}, 0, 0
    S.refs = {}
    frames = [p.main_frame] + [f for f in p.frames if f is not p.main_frame]
    for f in frames:
        if f is not p.main_frame:
            u = f.url or ""
            if u.startswith(("http:", "https:")) and not allowed(host_of(u)):
                continue
            if f.is_detached():
                continue
        try:
            got = await asyncio.wait_for(f.evaluate(SNAPSHOT_JS, [n, 0]), 5)
        except Exception:
            continue
        if f is not p.main_frame and got["lines"]:
            lines.append("--- frame " + (f.url or "")[:120] + " ---")
        for i in range(n + 1, got["next"] + 1):
            S.refs[i] = f
        if f is p.main_frame:
            boxes = {int(k): v for k, v in got["boxes"].items()}
            above = got["above"]
        lines += got["lines"]
        n = got["next"]
    return {"text": "\n".join(lines), "above": above, "boxes": boxes, "count": n}


def cut(text, limit, above):
    note = []
    if above:
        note.append("(%d items above; scroll up to see them)" % above)
    if len(text) > limit:
        left = len(text) - limit
        text = text[:limit] + ("\n[... %d more characters below; scroll down to see more]" % left)
    return ("\n".join(note) + "\n" + text) if note else text


async def tabs():
    out_ = []
    for i, p in enumerate(S.pages):
        try:
            title = await asyncio.wait_for(p.title(), 3) if S.dialog is None else ""
        except Exception:
            title = ""
        out_.append({"index": i, "url": p.url[:300], "title": title[:200], "active": i == S.active})
    return out_


def locate(target):
    p = page()
    if isinstance(target, bool):
        raise Problem("target must be an element number, a CSS selector or text=...")
    if isinstance(target, int) or (isinstance(target, str) and target.strip().lstrip("[").rstrip("]").isdigit()):
        n = int(str(target).strip().lstrip("[").rstrip("]"))
        frame = S.refs.get(n)
        if frame is None:
            raise Problem("there is no element [%d] in the latest snapshot" % n)
        return frame.locator('[data-apref="%d"]' % n), n
    if not isinstance(target, str) or not target.strip():
        raise Problem("target must be an element number, a CSS selector or text=...")
    return p.locator(target).first, None


async def present(loc, n, target):
    try:
        count = await asyncio.wait_for(loc.count(), 5)
    except Exception as exc:
        raise Problem("%r is not a valid target: %s" % (target, str(exc).splitlines()[0][:160]))
    if count == 0:
        if n is not None:
            raise Problem("element [%d] is no longer on the page (it changed); look at the new snapshot" % n)
        raise Problem("nothing on the page matches %r" % target)


async def settle(p):
    try:
        await p.wait_for_load_state("load", timeout=min(MS, 5000))
    except Exception:
        pass
    await asyncio.sleep(0.25)


async def do(tool, a):
    """One member action; returns a short result text (BRW-010)."""
    if tool == "goto":
        url = str(a.get("url") or "").strip()
        p = page()
        if url and not urlsplit(url).scheme and p.url.startswith(("http:", "https:")):
            url = urljoin(p.url, url)
        elif url and "://" not in url and url != "about:blank" and not url.startswith("/"):
            url = "http://" + url
        scheme = urlsplit(url).scheme
        if url != "about:blank" and scheme not in ("http", "https"):
            raise Problem("only http and https addresses can be opened")
        host = host_of(url)
        if url != "about:blank" and not allowed(host):
            event("blocked", host=host, method="GET", url=url[:300], page=p.url[:300], why="not allowed")
            S.requests.append({"method": "GET", "url": url[:300], "host": host, "allowed": False, "why": "not allowed"})
            raise Problem("blocked: %s is not an allowed site" % host)
        try:
            resp = await p.goto(url, timeout=MS)
        except Exception as exc:
            raise Problem("the page did not load: %s" % str(exc).splitlines()[0][:200])
        await settle(p)
        return "opened %s (status %s)" % (p.url[:200], resp.status if resp else "none")
    if tool in ("click", "type", "select"):
        loc, n = locate(a.get("target"))
        await present(loc, n, a.get("target"))
        p = page()
        try:
            box = await asyncio.wait_for(loc.bounding_box(), 5)
        except Exception:
            box = None
        S.box = [round(box["x"]), round(box["y"]), round(box["width"]), round(box["height"])] if box else None
        try:
            if tool == "click":
                await loc.click(timeout=MS)
            elif tool == "type":
                await loc.fill(str(a.get("text", "")), timeout=MS)
                if a.get("submit"):
                    await loc.press("Enter", timeout=MS)
            else:
                option = str(a.get("option", ""))
                try:
                    await loc.select_option(label=option, timeout=min(MS, 3000))
                except Exception:
                    await loc.select_option(value=option, timeout=MS)
        except Problem:
            raise
        except Exception as exc:
            raise Problem("%s failed: %s" % (tool, str(exc).splitlines()[0][:200]))
        await settle(p)
        what = ("[%d]" % n) if n is not None else repr(a.get("target"))
        return {"click": "clicked %s", "type": "typed into %s", "select": "selected in %s"}[tool] % what
    if tool == "press":
        p = page()
        try:
            await p.keyboard.press(str(a.get("key", "")))
        except Exception as exc:
            raise Problem("press failed: %s" % str(exc).splitlines()[0][:200])
        await settle(p)
        return "pressed %s" % a.get("key")
    if tool == "scroll":
        p = page()
        h = int(CFG["viewport"][1] * 0.9)
        await p.mouse.wheel(0, h if a.get("direction", "down") == "down" else -h)
        await asyncio.sleep(0.3)
        return "scrolled %s" % a.get("direction", "down")
    if tool in ("back", "forward"):
        p = page()
        go = p.go_back if tool == "back" else p.go_forward
        resp = await go(timeout=MS)
        await settle(p)
        if resp is None and tool == "back":
            return "there was no page to go back to, or it was the same document"
        return "went %s to %s" % (tool, p.url[:200])
    if tool == "tab":
        action = a.get("action")
        if action == "open":
            p = await S.ctx.new_page()
            if p not in S.pages:
                watch(p)
            S.active = S.pages.index(p)
            if a.get("url"):
                return await do("goto", {"url": a["url"]})
            return "opened a new tab"
        index = a.get("index")
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(S.pages):
            raise Problem("there is no tab %r; tabs are numbered from 0 to %d" % (index, len(S.pages) - 1))
        if action == "switch":
            S.active = index
            await S.pages[index].bring_to_front()
            return "switched to tab %d" % index
        if len(S.pages) == 1:
            raise Problem("this is the only tab; it cannot be closed")
        await S.pages[index].close()
        return "closed tab %d" % index
    if tool == "wait":
        seconds = max(0.0, min(10.0, float(a.get("seconds", 1))))
        await asyncio.sleep(seconds)
        return "waited %g s" % seconds
    raise Problem("unknown tool %r" % tool)


async def guarded(coro):
    """Run an action; when a dialog opens during it, return and leave it waiting (BRW-010)."""
    S.dialog_seen.clear()
    task = asyncio.ensure_future(coro)
    seen = asyncio.ensure_future(S.dialog_seen.wait())
    done, _ = await asyncio.wait({task, seen}, timeout=MS / 1000 + 5, return_when=asyncio.FIRST_COMPLETED)
    if task in done:
        seen.cancel()
        return task.result()
    if seen in done:
        S.pending = task
        d = S.dialog
        return "a %s dialog opened: %r; answer it with dialog" % (d.type, d.message[:200])
    seen.cancel()
    task.cancel()
    raise Problem("the action did not finish within %g s" % (MS / 1000))


async def answer_dialog(a):
    d = S.dialog
    if d is None:
        raise Problem("no dialog is open")
    S.dialog = None
    S.dialog_seen.clear()
    try:
        if a.get("accept", True):
            if d.type == "prompt":
                await d.accept(str(a.get("text") or d.default_value or ""))
            else:
                await d.accept()
        else:
            await d.dismiss()
    except Exception as exc:
        raise Problem("could not answer the dialog: %s" % str(exc).splitlines()[0][:160])
    text = "%s the %s dialog" % ("accepted" if a.get("accept", True) else "dismissed", d.type)
    task, S.pending = S.pending, None
    if task is not None:
        seen = asyncio.ensure_future(S.dialog_seen.wait())
        done, _ = await asyncio.wait({task, seen}, timeout=MS / 1000 + 5, return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            seen.cancel()
            try:
                text += "; " + str(task.result())
            except Problem as exc:
                text += "; " + str(exc)
            except Exception as exc:
                text += "; " + str(exc).splitlines()[0][:160]
        elif seen in done:
            S.pending = task
            text += "; another %s dialog opened: %r" % (S.dialog.type, S.dialog.message[:200])
        else:
            seen.cancel()
    return text


async def shot():
    if S.dialog is not None or not S.pages:
        return None
    try:
        data = await asyncio.wait_for(page().screenshot(type="png", timeout=MS), MS / 1000 + 5)
    except Exception:
        return None
    return base64.b64encode(data).decode("ascii")


async def view(since, limit):
    """What a member sees now (BRW-013): tabs, address, title, snapshot, dialog, events."""
    snap = await snapshot()
    p = page() if S.pages else None
    result = {
        "tabs": await tabs(),
        "url": p.url[:300] if p else "",
        "events": [e for e in S.events if e["seq"] > since][-50:],
        "seq": S.seq,
    }
    if S.dialog is not None:
        d = S.dialog
        result["dialog"] = {"type": d.type, "message": d.message[:500], "default": d.default_value[:200]}
    if snap is not None:
        result["snapshot"] = cut(snap["text"], limit, snap["above"])
        result["sha"] = hashlib.sha256(snap["text"].encode("utf-8")).hexdigest()
    return result


async def check_page(spec):
    """A `page` check (BRW-017) in a new tab of the member's own browser."""
    seen, problems, errors = {}, [], []
    target = spec.get("open") or (page().url if S.pages else "about:blank")
    p = await S.ctx.new_page()
    if p not in S.pages:
        watch(p)
    p.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("dialog", lambda d: asyncio.ensure_future(d.dismiss()))
    try:
        try:
            await p.goto(target, timeout=MS)
        except Exception as exc:
            return {"passed": False, "why": "could not open %s: %s" % (target, str(exc).splitlines()[0][:200])}
        await settle(p)
        for i, step in enumerate(spec.get("steps") or []):
            try:
                if "click" in step:
                    await p.click(step["click"], timeout=5000)
                elif "fill" in step:
                    await p.fill(step["fill"], str(step.get("text", "")), timeout=5000)
                elif "press" in step:
                    await p.keyboard.press(step["press"])
                elif "wait" in step:
                    w = step["wait"]
                    if isinstance(w, (int, float)):
                        await p.wait_for_timeout(int(w))
                    else:
                        await p.wait_for_selector(w, timeout=5000)
            except Exception as exc:
                return {"passed": False, "why": "step %d (%s) failed: %s" % (i + 1, json.dumps(step), str(exc).splitlines()[0][:200])}
        expect = spec.get("expect") or {}
        if "url" in expect:
            u = expect["url"]
            seen["url"] = p.url
            import re
            if isinstance(u, str):
                u = {"equals": u}
            if "equals" in u and p.url != u["equals"]:
                problems.append("the address is %r, expected %r" % (p.url, u["equals"]))
            if "contains" in u and str(u["contains"]) not in p.url:
                problems.append("the address %r does not contain %r" % (p.url, u["contains"]))
            if "matches" in u and not re.search(str(u["matches"]), p.url):
                problems.append("the address %r does not match %r" % (p.url, u["matches"]))
        if "title" in expect:
            seen["title"] = await p.title()
            if seen["title"] != expect["title"]:
                problems.append("the title is %r, expected %r" % (seen["title"], expect["title"]))
        if "text" in expect:
            t = expect["text"]
            try:
                got = (await p.inner_text(t["selector"], timeout=5000)).strip()
            except Exception:
                got = None
            seen["text"] = got
            if got is None:
                problems.append("no element matches %s" % t["selector"])
            elif "equals" in t and got != str(t["equals"]).strip():
                problems.append("%s shows %r, expected %r" % (t["selector"], got, str(t["equals"])))
            elif "contains" in t and str(t["contains"]) not in got:
                problems.append("%s shows %r, expected it to contain %r" % (t["selector"], got, str(t["contains"])))
        if "visible" in expect:
            ok = await p.is_visible(expect["visible"])
            seen["visible"] = ok
            if not ok:
                problems.append("%s is not visible" % expect["visible"])
        if expect.get("no_errors"):
            seen["errors"] = errors[:5]
            if errors:
                problems.append("the page logged errors: %s" % "; ".join(errors[:3]))
        return {"passed": not problems, "why": "; ".join(problems), "seen": seen}
    finally:
        try:
            await p.close()
        except Exception:
            pass


async def final():
    """The final HTML of each open tab (BRW-016) and the last snapshot, for judges."""
    if S.dialog is not None:
        try:
            await S.dialog.dismiss()
        except Exception:
            pass
        S.dialog = None
    out_ = []
    for p in list(S.pages):
        try:
            html = await asyncio.wait_for(p.content(), 10)
        except Exception:
            html = ""
        try:
            title = await asyncio.wait_for(p.title(), 3)
        except Exception:
            title = ""
        out_.append({"url": p.url[:300], "title": title[:200], "html": html[:2_000_000]})
    snap = None
    try:
        s = await snapshot() if S.pages else None
        snap = s["text"][:20000] if s else None
    except Exception:
        pass
    return {"tabs": out_, "snapshot": snap}


async def main():
    loop = asyncio.get_running_loop()
    async with async_playwright() as pw:
        args = ["--no-sandbox", "--disable-quic", "--disable-background-networking",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--webrtc-ip-handling-policy=disable_non_proxied_udp", "--no-first-run"]
        launch = {"args": args}
        if CFG.get("proxy"):
            launch["proxy"] = {"server": CFG["proxy"], "bypass": "localhost,127.0.0.1"}
        browser = await pw.chromium.launch(**launch)
        w, h = CFG["viewport"]
        S.ctx = await browser.new_context(
            viewport={"width": w, "height": h}, locale="en-US", timezone_id="UTC",
            user_agent=CFG["user_agent"], service_workers="block", accept_downloads=False)
        await S.ctx.route("**/*", route)
        await S.ctx.route_web_socket("**", ws_route)
        S.ctx.on("page", on_page)
        first = await S.ctx.new_page()
        watch(first)
        start = CFG.get("start") or "about:blank"
        note = ""
        if start != "about:blank":
            try:
                await guarded(do("goto", {"url": start}))
            except Problem as exc:
                note = str(exc)
        out({"ok": True, "browser": "chromium", "version": browser.version, "note": note})
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            try:
                req = json.loads(line)
            except ValueError:
                out({"ok": False, "error": "not JSON"})
                continue
            op = req.get("op")
            try:
                if op == "view":
                    out(dict(await view(int(req.get("since", 0)), int(req.get("limit", 6000))), ok=True))
                elif op == "act":
                    tool = req["tool"]
                    a = req.get("args") or {}
                    S.requests = []
                    S.box = None
                    S.nav_blocked = None
                    before = page().url if S.pages else ""
                    ok, error = True, None
                    try:
                        if tool == "dialog":
                            result = await answer_dialog(a)
                        elif S.dialog is not None:
                            raise Problem("a %s dialog is open: answer it with dialog first" % S.dialog.type)
                        else:
                            result = await guarded(do(tool, a))
                    except Problem as exc:
                        ok, error, result = False, str(exc), None
                    except Exception as exc:
                        ok, error, result = False, "%s failed: %s" % (tool, str(exc).splitlines()[0][:200]), None
                    now = page().url if S.pages else ""
                    if not S.nav_blocked and now.startswith(("http:", "https:")) and not allowed(host_of(now)):
                        # a redirect the route never sees; the proxy refused it too (BRW-006)
                        S.nav_blocked = (host_of(now), "not allowed")
                        S.requests.append({"method": "GET", "url": now[:300], "host": host_of(now),
                                           "allowed": False, "why": "not allowed", "page": before[:300]})
                        event("blocked", host=host_of(now), method="GET", url=now[:300], page=before[:300], why="not allowed")
                    if S.nav_blocked and S.pages and (now.startswith("chrome-error:") or not allowed(host_of(now))):
                        host, why = S.nav_blocked  # the page was refused: stay where we were
                        try:
                            await page().go_back(timeout=MS)
                            await settle(page())
                        except Exception:
                            pass
                        ok, result = False, None
                        error = ("blocked: %s is not an allowed site" % host if why == "not allowed"
                                 else "blocked: %s is read-only; only GET requests are sent" % host)
                    reply = {"ok": True, "done": ok, "result": result, "error": error,
                             "url_before": before, "url_after": page().url[:300] if S.pages else "",
                             "box": S.box, "requests": S.requests[:60],
                             "requests_total": len(S.requests)}
                    snap = await snapshot() if S.pages else None
                    if snap is not None:
                        reply["sha"] = hashlib.sha256(snap["text"].encode("utf-8")).hexdigest()
                    if req.get("screenshot"):
                        reply["screenshot"] = await shot()
                    out(reply)
                elif op == "screenshot":
                    out({"ok": True, "screenshot": await shot()})
                elif op == "check_page":
                    out(dict(await check_page(req.get("spec") or {}), ok=True))
                elif op == "final":
                    out(dict(await final(), ok=True))
                elif op == "quit":
                    out({"ok": True})
                    break
                else:
                    out({"ok": False, "error": "unknown op %r" % op})
            except Exception as exc:
                out({"ok": False, "error": str(exc).splitlines()[0][:300] if str(exc) else repr(exc)})
        await browser.close()


asyncio.run(main())
'''

PROXY = r"""
import asyncio, json, sys
from urllib.parse import urlsplit

ALLOW = json.loads(sys.argv[1])
ANY = sys.argv[2] == "on"
READ_ONLY = len(sys.argv) > 3 and sys.argv[3] == "read-only"
SAFE = {"GET", "HEAD", "OPTIONS"}


def allowed(host):
    if ANY:
        return True
    for entry in ALLOW:
        if entry.startswith("*."):
            if host.endswith(entry[1:]):
                return True
        elif host == entry:
            return True
    return False


def log(**data):
    sys.stdout.write(json.dumps(data) + "\n")
    sys.stdout.flush()


async def pipe(reader, writer):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def refuse(writer, code, why):
    writer.write(("HTTP/1.1 %s\r\nContent-Length: 0\r\nConnection: close\r\n\r\n" % code).encode())
    try:
        await writer.drain()
    finally:
        writer.close()


async def handle(reader, writer):
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
    except Exception:
        writer.close()
        return
    first, _, rest = head.partition(b"\r\n")
    parts = first.decode("latin-1").split(" ")
    if len(parts) != 3:
        await refuse(writer, "400 Bad Request", "bad request")
        return
    method, target, version = parts
    if method == "CONNECT":
        host, _, port = target.rpartition(":")
        host = host.strip("[]").lower()
        port = int(port) if port.isdigit() else 443
    else:
        u = urlsplit(target)
        if u.scheme != "http" or not u.hostname:
            await refuse(writer, "400 Bad Request", "not a proxy request")
            return
        host, port = u.hostname.lower(), u.port or 80
    if not allowed(host):
        log(host=host, method=method, allowed=False)
        await refuse(writer, "403 Forbidden", "not allowed")
        return
    if READ_ONLY and method != "CONNECT" and method not in SAFE:
        log(host=host, method=method, allowed=False, why="read-only")
        await refuse(writer, "403 Forbidden", "read-only")
        return
    log(host=host, method=method, allowed=True)
    try:
        up_r, up_w = await asyncio.wait_for(asyncio.open_connection(host, port), 20)
    except Exception:
        await refuse(writer, "502 Bad Gateway", "unreachable")
        return
    if method == "CONNECT":
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await writer.drain()
    else:
        u = urlsplit(target)
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        headers = [h for h in rest.split(b"\r\n") if h and not h.lower().startswith((b"proxy-connection:", b"connection:"))]
        up_w.write(("%s %s %s\r\n" % (method, path, version)).encode("latin-1") + b"\r\n".join(headers) + b"\r\nConnection: close\r\n\r\n")
        await up_w.drain()
    await asyncio.gather(pipe(reader, up_w), pipe(up_r, writer))


async def main():
    server = await asyncio.start_server(handle, "0.0.0.0", 3128)
    log(ready=True)
    async with server:
        await server.serve_forever()


asyncio.run(main())
"""

__all__ = ["DRIVER", "PROXY", "RESULT_PREFIX"]
