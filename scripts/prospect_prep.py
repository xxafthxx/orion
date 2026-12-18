"""Preparation for the accessibility outreach (ORION Enterprise, experiment "Preparation: a qualified prospect list").

    .venv\\Scripts\\python.exe scripts\\prospect_prep.py list       # build the list of shops and draw the sample
    .venv\\Scripts\\python.exe scripts\\prospect_prep.py inspect    # visit each sampled shop and gather its evidence
    .venv\\Scripts\\python.exe scripts\\prospect_prep.py inspect --all   # ... then every other shop on the list

Read-only. One visit to a shop's home page, one to a product page and at most one to a contact or terms page, in a
normal visible Chrome that is closed at the end. Nothing is clicked except by going to a link's address; nothing is
typed or submitted. What is kept for each shop: whether it has a cart, which storefront software it runs on, the
operating company it names, and ONE control on the way to a purchase that has no name for assistive technology,
confirmed twice: by axe-core's rule and by the name Chrome itself computes for that element.
"""
from __future__ import annotations

import json
import random
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urljoin, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "enterprise" / "ventures" / "prospects"
SEED = 20261129
CATEGORIES = ["мебели", "обувки", "дрехи", "козметика", "електроника", "играчки", "спортни стоки",
              "строителни материали", "авточасти", "храни и напитки", "домашни потреби", "бижута", "книги", "зоомагазин"]
# Not a single seller's own shop: marketplaces, comparison sites, classifieds, social networks, media, directories.
NOT_A_SHOP = re.compile(r"(facebook|instagram|youtube|tiktok|pinterest|linkedin|twitter|x\.com|wikipedia|google|olx|bazar\.bg|"
                        r"pazaruvaj|glami|emag\.bg|amazon|aliexpress|temu|ebay|allegro|alo\.bg|bg-mamma|trustpilot|"
                        r"capital\.bg|dnevnik|novini|news|blog|forum|grabo|sravni|cenite|izgodni|tiendeo|broshura|katalozi|"
                        r"gov\.bg|government|nsi\.bg|top10|reddit|quora|medium\.com)", re.I)
# Storefront software by what its pages carry. "hosted": the seller edits a theme, the platform owns the checkout.
PLATFORMS = [("Shopify", "hosted", r"cdn\.shopify\.com|Shopify\.theme"), ("CloudCart", "hosted", r"cloudcart|cdncloudcart"),
             ("Shopiko", "hosted", r"shopiko"), ("GombaShop", "hosted", r"gombashop"), ("Summer Cart", "hosted", r"summercart|summer-cart"),
             ("Wix", "hosted", r"wixstatic|wix\.com"), ("Seliton", "hosted", r"seliton"), ("eCommerce.bg / Zashev", "hosted", r"storeden"),
             ("WooCommerce", "own", r"woocommerce|wp-content/plugins/woo"), ("OpenCart", "own", r"catalog/view/theme|route=common|route=product"),
             ("Magento", "own", r"Magento_|mage/cookies|/static/version\d+|data-mage-init"), ("PrestaShop", "own", r"prestashop|/modules/ps_"),
             ("nopCommerce", "own", r"nopCommerce|nop-commerce"), ("WordPress (no shop plugin seen)", "own", r"wp-content/themes")]
BUYING = re.compile(r"cart|basket|bag|checkout|add[-_ ]?to|buy|kupi|купи|кошниц|количк|поръч|search|търс|menu|меню|nav|qty|"
                    r"quantity|количество|wishlist|любими|login|account|вход|профил|size|размер|compare|сравн|filter|филтър", re.I)
# Prices are in euro since 2026 and are written "12,50 €": no word boundary follows the sign.
PRICE = re.compile(r"\d[\d.,]*\s*(лв\.?|BGN|€|EUR|евро)|(€|EUR)\s*\d", re.I)
CART = re.compile(r"cart|basket|кошниц|количк|checkout|добави в|купи|поръчай", re.I)
# The name a control of each kind is given in the rehearsal. Generic on purpose: the real wording needs a person.
REHEARSAL_LABEL = {"link-name": "Количка", "button-name": "Добави в количката", "label": "Количество",
                   "select-name": "Избор", "input-button-name": "Изпрати", "aria-command-name": "Действие",
                   "input-image-alt": "Изпрати"}
NAME_RULES = ["button-name", "link-name", "label", "select-name", "input-button-name", "aria-command-name", "input-image-alt"]
COMPANY = re.compile(r"[\"“„«]?([A-ZА-Я][\w .&’'\-]{1,50}?)[\"”“»]?\s*,?\s*(ЕООД|ООД|ЕАД|АД|ЕТ|EOOD|OOD|EAD|AD)\b")
EIK = re.compile(r"(?:ЕИК|EIK|Булстат|БУЛСТАТ|UIC|ДДС\s*№?\s*BG|VAT\s*:?\s*BG)\D{0,14}(\d{9})\b")


def build_list() -> None:
    from enterprise.connectors import sources
    found: dict[str, dict] = {}
    for cat in CATEGORIES:
        q = f"онлайн магазин {cat}"
        for r in sources.brave(q, 20):
            host = (urlparse(r["url"]).hostname or "").lower().removeprefix("www.")
            if not host or NOT_A_SHOP.search(host) or host.count(".") > 2:
                continue
            blurb = (r["title"] + " " + r["snippet"]).lower()
            if not re.search(r"магазин|shop|store|поръч|доставка|цени", blurb):
                continue
            # "онлайн магазин" is Russian too. Bulgarian only: a .bg address, or wording that Russian does not have.
            if re.search(r"\.(ru|ua|by|kz|su)$", host) or not (host.endswith(".bg") or re.search(r"българ|ъ|лв|софия", blurb)):
                continue
            found.setdefault(host, {"domain": host, "category": cat, "query": q, "title": r["title"][:90]})
    hosts = sorted(found)
    sample = sorted(random.Random(SEED).sample(hosts, min(40, len(hosts))))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "list.json").write_text(json.dumps({"rule": "Brave Search, 'онлайн магазин <category>' for 14 categories, 20 results "
                                               "each; non-shops dropped by host name; Bulgarian only (.bg, or Bulgarian wording in the result); deduplicated "
                                               "by host. The first draw, made before the language rule, included Russian "
                                               "and Ukrainian shops; it was discarded before any shop was visited.", "seed": SEED,
                                               "shops": [found[h] for h in hosts], "sample": sample}, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
    print(f"{len(hosts)} shops on the list; sample of {len(sample)} drawn with seed {SEED}")


FIND_PRODUCT = """() => {
  const here = location.hostname.replace(/^www\\./, '');
  const ok = a => { try { const u = new URL(a.href); return u.hostname.replace(/^www\\./, '') === here && u.pathname.length > 1
                          && !/cart|checkout|login|account|contact|blog|about|kontakt|category|categories/i.test(u.pathname); } catch (e) { return false; } };
  const cards = [...document.querySelectorAll('[class*=product] a[href], [class*=Product] a[href], [class*=item] a[href], article a[href]')]
      .filter(a => a.querySelector('img') && ok(a));
  const byUrl = [...document.querySelectorAll('a[href]')].filter(a => ok(a) && /\\/(product|produkt|p|item)s?\\/|[-_]p[-_]?\\d+|\\.html?$/i.test(a.href));
  const pick = cards[0] || byUrl[0];
  return pick ? pick.href : '';
}"""
FIND_COMPANY_PAGE = """() => { const a = [...document.querySelectorAll('a[href]')].find(a => /общи условия|условия за ползване|контакт|за нас|terms|contact/i.test(a.textContent || ''));
  return a ? a.href : ''; }"""


def ax_name(cdp, selector: str) -> dict | None:
    """What Chrome itself tells assistive technology about the element: its role, its name, whether it is exposed."""
    got = cdp.send("Runtime.evaluate", {"expression": f"document.querySelector({json.dumps(selector)})"})
    oid = (got.get("result") or {}).get("objectId")
    if not oid:
        return None
    nodes = cdp.send("Accessibility.getPartialAXTree", {"objectId": oid, "fetchRelatives": False}).get("nodes") or []
    if not nodes:
        return None
    n = nodes[0]
    return {"role": (n.get("role") or {}).get("value", ""), "name": ((n.get("name") or {}).get("value") or "").strip(),
            "ignored": bool(n.get("ignored"))}


def inspect_shop(page, cdp, domain: str) -> dict:
    from axe_playwright_python.sync_playwright import Axe
    from orion.agency import accessibility
    row: dict = {"domain": domain}
    try:
        page.goto(f"https://{domain}/", wait_until="load", timeout=35000)
    except Exception:  # noqa: BLE001  (some shops answer only with www.)
        page.goto("about:blank")
        page.goto(f"https://www.{domain}/", wait_until="load", timeout=35000)
    page.wait_for_timeout(2500)
    home_html, home_text = page.content(), page.inner_text("body")[:60000]
    row["home"] = page.url
    row["cart"] = bool(CART.search(home_html) or CART.search(home_text))
    row["prices"] = bool(PRICE.search(home_text))
    plat = next(((n, c) for n, c, rx in PLATFORMS if re.search(rx, home_html, re.I)), ("not identified (own build or unknown)", "own or unidentified"))
    row["platform"], row["control"] = plat
    text = home_text
    if not EIK.search(text):
        link = page.evaluate(FIND_COMPANY_PAGE)
        if link:
            try:
                page.goto(link, wait_until="load", timeout=25000)
                page.wait_for_timeout(1200)
                text += "\n" + page.inner_text("body")[:80000]
            except Exception:  # noqa: BLE001
                pass
            page.goto(row["home"], wait_until="load", timeout=35000)
            page.wait_for_timeout(1500)
    m, c = EIK.search(text), COMPANY.search(text)
    row["company_number"] = m.group(1) if m else ""
    row["company"] = f"{c.group(1).strip()} {c.group(2)}" if c else ""
    product = page.evaluate(FIND_PRODUCT)
    if product:
        try:
            page.goto(urljoin(row["home"], product), wait_until="load", timeout=35000)
            page.wait_for_timeout(2500)
        except Exception:  # noqa: BLE001
            product = ""
    row["checked_page"], row["page_kind"] = page.url, "product" if product else "home"
    res = Axe().run(page, options={"runOnly": {"type": "tag", "values": accessibility.TAGS}, "resultTypes": ["violations"]}).response
    viol = res.get("violations", [])
    row["rules_failed"] = len(viol)
    row["serious_or_critical"] = sum(1 for v in viol if v.get("impact") in ("serious", "critical"))
    # One control that belongs to buying and has no name, confirmed by Chrome's own accessibility tree.
    for rule in NAME_RULES:
        for v in (x for x in viol if x["id"] == rule):
            for node in v.get("nodes", []):
                target, html = node.get("target") or [], node.get("html", "")
                if len(target) != 1 or not isinstance(target[0], str) or not BUYING.search(html):
                    continue
                loc = page.locator(target[0]).first
                try:
                    if not loc.is_visible():
                        continue
                    chrome = ax_name(cdp, target[0])
                    if not chrome or chrome["ignored"] or chrome["name"]:
                        continue                                  # Chrome finds a name, or hides it: not confirmed
                    folder = OUT / domain
                    folder.mkdir(parents=True, exist_ok=True)
                    loc.scroll_into_view_if_needed(timeout=4000)
                    box = loc.bounding_box() or {"x": 0, "y": 0, "width": 40, "height": 40}
                    vp = page.viewport_size or {"width": 1366, "height": 900}
                    # Mark the control for the picture (in this browser only), then take the mark off again.
                    page.evaluate("s => { const e = document.querySelector(s); e.dataset.o = e.style.outline; "
                                  "e.style.outline = '3px solid #e11d48'; e.style.outlineOffset = '3px'; }", target[0])
                    box = loc.bounding_box() or box
                    x0, y0 = max(0, box["x"] - 280), max(0, box["y"] - 170)
                    page.screenshot(path=str(folder / "barrier.png"), clip={
                        "x": x0, "y": y0, "width": max(60, min(vp["width"] - x0, box["width"] + 560)),
                        "height": max(60, min(vp["height"] - y0, box["height"] + 340))})
                    page.evaluate("s => { const e = document.querySelector(s); e.style.outline = e.dataset.o || ''; }", target[0])
                    row["barrier"] = {"rule": rule, "what_axe_says": v.get("help", ""), "impact": v.get("impact", ""),
                                      "selector": target[0], "html": html[:300], "chrome_role": chrome["role"],
                                      "chrome_name": chrome["name"], "page": page.url, "picture": f"{domain}/barrier.png"}
                    # Rehearse the fix here, in this browser only: name the control, then ask both methods again.
                    page.evaluate("([s, l]) => document.querySelector(s).setAttribute('aria-label', l)",
                                  [target[0], REHEARSAL_LABEL[rule]])
                    after = ax_name(cdp, target[0]) or {}
                    again = Axe().run(page, context=target[0], options={"runOnly": {"type": "rule", "values": [rule]},
                                                                      "resultTypes": ["violations"]}).response
                    row["rehearsal"] = {"name_before": "", "name_after": after.get("name", ""),
                                        "axe_still_fails": any(n for x in again.get("violations", []) for n in x.get("nodes", [])),
                                        "change": f'aria-label="{REHEARSAL_LABEL[rule]}" on the control in its template'}
                    (folder / "pack.json").write_text(json.dumps(row, ensure_ascii=False, indent=1), encoding="utf-8")
                    return row
                except Exception:  # noqa: BLE001  (an element that moved or vanished: try the next one)
                    continue
    return row


LEGAL_PAGES = """() => { const want = [/поверителност|лични данни|privacy|gdpr/i, /общи условия|условия за|terms/i, /контакт|contact/i, /за нас|about/i];
  const out = []; for (const rx of want) { const a = [...document.querySelectorAll('a[href]')].find(a => rx.test(a.textContent || '') && /^https?:/.test(a.href));
    if (a && !out.includes(a.href)) out.push(a.href); } return out; }"""
EIK_WIDE = re.compile(r"(?:ЕИК|EIK|Булстат|БУЛСТАТ|UIC|ЗДДС|ДДС|VAT|Идент\w*\s+номер)[^\d\n]{0,25}(?:BG)?\s*(\d{9})\b", re.I)


def companies() -> None:
    """For prospects whose company number is not known yet: read their privacy, terms, contact and about pages."""
    from playwright.sync_api import sync_playwright
    f = OUT / "inspected.json"
    rows = json.loads(f.read_text(encoding="utf-8"))
    todo = [r for r in rows if r.get("barrier") and r.get("cart") and r.get("prices") and r["control"] != "hosted"
            and not r.get("company_number") and "company_pages_read" not in r]
    with tempfile.TemporaryDirectory(prefix="orion-prep-") as profile, sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(profile, channel="chrome", headless=False, viewport={"width": 1366, "height": 900})
        try:
            for r in todo:
                page, read = ctx.new_page(), 0
                try:
                    page.goto(r["home"], wait_until="load", timeout=30000)
                    page.wait_for_timeout(1500)
                    for link in page.evaluate(LEGAL_PAGES)[:4]:
                        try:
                            page.goto(link, wait_until="load", timeout=25000)
                            page.wait_for_timeout(900)
                            text, read = page.inner_text("body")[:120000], read + 1
                        except Exception:  # noqa: BLE001
                            continue
                        m, c = EIK_WIDE.search(text), COMPANY.search(text)
                        if c and not r.get("company"):
                            r["company"] = f"{c.group(1).strip()} {c.group(2)}"
                        if m:
                            r["company_number"], r["company_number_page"] = m.group(1), link
                            break
                except Exception as e:  # noqa: BLE001
                    r["company_error"] = str(e).splitlines()[0][:100]
                finally:
                    page.close()
                r["company_pages_read"] = read
                f.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"{r['domain']:<28} {r.get('company_number') or '-':<11} {r.get('company', '')[:40]}", flush=True)
        finally:
            ctx.close()


def register() -> None:
    """Shortlist 20 and read each one's entry in the Commercial Register (the official portal, by company number).

    Rule for the shortlist, fixed here: a confirmed barrier, a storefront the seller can change (not a hosted
    platform), a company number found on the shop's own site; sellers on identified own software first, then
    alphabetical. The register gives the legal entity, its seat and its managers. It does not give staff or turnover.
    """
    from playwright.sync_api import sync_playwright
    f = OUT / "inspected.json"
    rows = json.loads(f.read_text(encoding="utf-8"))
    pool = [r for r in rows if r.get("barrier") and r.get("cart") and r.get("prices") and r["control"] != "hosted"
            and r.get("company_number")]
    pool.sort(key=lambda r: (r["control"] != "own", r["domain"]))
    found = 0
    with tempfile.TemporaryDirectory(prefix="orion-prep-") as profile, sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(profile, channel="chrome", headless=False, viewport={"width": 1366, "height": 900})
        try:
            for r in pool:
                if found >= 20:
                    break
                if (r.get("register") or {}).get("found"):     # already read on an earlier run
                    found += 1
                    continue
                page = ctx.new_page()
                try:
                    url = f"https://portal.registryagency.bg/CR/en/Reports/ActiveConditionTabResult?uic={r['company_number']}"
                    page.goto(url, wait_until="load", timeout=40000)
                    try:                              # the page fills itself in after loading, sometimes slowly
                        page.wait_for_function("document.body.innerText.includes('UIC/PIC')", timeout=20000)
                    except Exception:  # noqa: BLE001  (really not there, or the portal is slow: recorded as not found)
                        pass
                    page.wait_for_timeout(4000)       # and a pause, so the register is asked no faster than a person would
                    t = re.sub(r"\s+", " ", page.inner_text("body"))
                    if re.search(r"captcha|not a robot", t, re.I):
                        r["register"] = {"error": "the register asked for a human check; not attempted"}
                        break
                    # Each entry on the page ends with its 14-digit filing number.
                    grab = lambda rx: (re.search(rx, t) or [None, ""])[1].strip()  # noqa: E731
                    people = grab(r"7\. Managers (.+?) \d{14}") or grab(r"10\. Representatives (.+?) \d{14}")
                    r["register"] = {
                        "source": url, "found": "UIC/PIC" in t, "name": grab(r"2\. Company/Name (.+?) \d{14}"),
                        "legal_form": grab(r"3\. Legal form (.+?) \d{14}"), "seat": grab(r"City/Village: (.+?),? p\.c\."),
                        "managers": [m.strip() for m in re.split(r", Country: \S+ ?", people) if m.strip()][:4],
                        "first_entry_year": (re.search(r"UIC/PIC \d+ (\d{4})\d{10}", t) or [None, ""])[1],
                        "in_liquidation_or_insolvency": bool(re.search(r"liquidation|insolvency", t, re.I))}
                except Exception as e:  # noqa: BLE001
                    r["register"] = {"error": str(e).splitlines()[0][:100], "found": False}
                finally:
                    page.close()
                g = r["register"]
                r["shortlisted"] = bool(g.get("found"))
                found += r["shortlisted"]
                f.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"{r['domain']:<24} {r['company_number']} {'OK ' if g.get('found') else 'NOT FOUND '}{g.get('name', '')[:26]:<27} "
                      f"{g.get('legal_form', '')[:22]:<23} {g.get('seat', '')[:13]:<14} since {g.get('first_entry_year', '')} "
                      f"managers {len(g.get('managers', []))} {g.get('error', '')}", flush=True)
        finally:
            ctx.close()
    print(f"pool with a company number: {len(pool)}; found in the register and shortlisted: {found}")


def inspect(everything: bool = False) -> None:
    from playwright.sync_api import sync_playwright
    plan = json.loads((OUT / "list.json").read_text(encoding="utf-8"))
    done_file = OUT / "inspected.json"
    rows = json.loads(done_file.read_text(encoding="utf-8")) if done_file.exists() else []
    seen = {r["domain"] for r in rows}
    with tempfile.TemporaryDirectory(prefix="orion-prep-") as profile, sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(profile, channel="chrome", headless=False,
                                                   viewport={"width": 1366, "height": 900})
        try:
            todo = plan["sample"] + ([s["domain"] for s in plan["shops"] if s["domain"] not in plan["sample"]] if everything else [])
            for domain in todo:
                if domain in seen:
                    continue
                page = ctx.new_page()            # a fresh tab each time: a failed visit must not disturb the next
                try:
                    cdp = ctx.new_cdp_session(page)
                    cdp.send("Accessibility.enable")
                    row = inspect_shop(page, cdp, domain)
                except Exception as e:  # noqa: BLE001  one shop failing must not end the run
                    row = {"domain": domain, "error": str(e).splitlines()[0][:140]}
                finally:
                    try:
                        page.close()
                    except Exception:  # noqa: BLE001
                        pass
                row["in_random_sample"] = domain in plan["sample"]
                rows.append(row)
                done_file.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
                b = row.get("barrier")
                print(f"{domain:<28} {'ERR ' + row['error'][:50] if 'error' in row else ''}"
                      f"{'cart ' if row.get('cart') else ''}{row.get('platform', '')[:22]:<23} "
                      f"{'co#' + row['company_number'] if row.get('company_number') else '':<13}"
                      f"{(b['rule'] + ' on ' + row['page_kind']) if b else 'no confirmed barrier'}", flush=True)
        finally:
            ctx.close()


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "list"
    if what == "companies":
        companies()
    elif what == "register":
        register()
    elif what == "inspect":
        inspect(everything="--all" in sys.argv)      # the sample alone, or the sample and then the rest of the list
    else:
        build_list()
