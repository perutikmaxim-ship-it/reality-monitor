#!/usr/bin/env python3
"""
Reality Monitor v2
Zdroje:    Sreality, Bezrealitky, iDnes Reality, Bazos
Lokalita:  Melnik
Typ:       Prodej bytu — 1+kk, 1+1, 2+kk, 2+1
Interval:  kazdou 1 minutu
"""

import os, json, time, hashlib, logging, requests
from datetime import datetime
from bs4 import BeautifulSoup

# ──────────────────────────────────────────────────────
#  KONFIGURACE
# ──────────────────────────────────────────────────────

TELEGRAM_BOT_TOKEN     = "8752089221:AAG97rxqW3eSaHxr7G1IJ-xVbUuS8Mho2Wc"
TELEGRAM_CHAT_ID       = "7358077550"
CHECK_INTERVAL_SECONDS = 60   # 1 minuta

SEARCH_URLS = {
    "bezrealitky": "https://www.bezrealitky.cz/vyhledat?offerType=PRODEJ&estateType=BYT&regionOsmIds=R438781",
    "idnes":       "https://reality.idnes.cz/s/prodej/byty/melnik/?",
    "bazos":       "https://www.bazos.cz/search.php?hledat=byt&rubriky=reality&hlokalita=Melnik&humkreis=25&cenaod=&cenado=&Submit=hledat&kitx=ano",
}

# Sreality — filtry dispozic: 2=1+kk, 3=1+1, 4=2+kk, 5=2+1
SREALITY_PARAMS = {
    "category_main_cb":  1,      # byty
    "category_type_cb":  1,      # prodej
    "locality_district_id": 5106, # Melnik
    "category_sub_cb":   "2|3|4|5",  # 1+kk, 1+1, 2+kk, 2+1
    "per_page": 20,
    "page": 1,
}

# ──────────────────────────────────────────────────────
#  LOGGING
# ──────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("reality_monitor.log", encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)

SEEN_FILE = "seen_listings.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "cs-CZ,cs;q=0.9",
}

# ──────────────────────────────────────────────────────
#  POMOCNE FUNKCE
# ──────────────────────────────────────────────────────

def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()

def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(list(seen), f, ensure_ascii=False, indent=2)

def make_id(url):
    return hashlib.md5(url.encode()).hexdigest()

def send_telegram(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": False,
        }, timeout=10)
        if r.status_code != 200:
            log.error(f"Telegram chyba: {r.text}")
    except Exception as e:
        log.error(f"Telegram vyjimka: {e}")

def fetch_page(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        return BeautifulSoup(r.text, "html.parser")
    except Exception as e:
        log.warning(f"Chyba pri nacitani {url}: {e}")
        return None

# ──────────────────────────────────────────────────────
#  SCRAPERY
# ──────────────────────────────────────────────────────

def scrape_sreality():
    listings = []
    try:
        r = requests.get(
            "https://www.sreality.cz/api/cs/v2/estates",
            params=SREALITY_PARAMS,
            headers=HEADERS,
            timeout=15
        )
        data = r.json()
        for item in data.get("_embedded", {}).get("estates", []):
            title    = item.get("name", "Bez nazvu")
            price    = item.get("price_czk", {}).get("value_raw", 0)
            price_s  = f"{price:,} Kc".replace(",", " ") if price else "Cena neuvedena"
            hash_id  = item.get("hash_id", "")
            link     = f"https://www.sreality.cz/detail/{hash_id}" if hash_id else ""
            locality = item.get("locality", "")
            if link:
                listings.append({"id": make_id(link), "title": title,
                                  "price": price_s, "locality": locality,
                                  "url": link, "source": "Sreality"})
    except Exception as e:
        log.warning(f"Sreality chyba: {e}")
    return listings


def scrape_bezrealitky():
    listings = []
    soup = fetch_page(SEARCH_URLS["bezrealitky"])
    if not soup:
        return listings
    for script in soup.find_all("script", {"id": "__NEXT_DATA__"}):
        try:
            data  = json.loads(script.string)
            props = data["props"]["pageProps"]
            items = (
                props.get("initialProps", {}).get("adverts", []) or
                props.get("adverts", []) or
                props.get("data", {}).get("listAdverts", {}).get("list", [])
            )
            for item in items:
                title     = item.get("name") or item.get("headline") or "Inzerat"
                price_raw = item.get("price") or item.get("priceOrder") or 0
                price_s   = f"{price_raw:,} Kc".replace(",", " ") if price_raw else "Cena neuvedena"
                uri       = item.get("uri") or item.get("slug") or ""
                link      = f"https://www.bezrealitky.cz/nemovitosti-byty-domy/{uri}" if uri else ""
                locality  = (item.get("address") or {}).get("city", "")
                if link:
                    listings.append({"id": make_id(link), "title": title,
                                     "price": price_s, "locality": locality,
                                     "url": link, "source": "Bezrealitky"})
        except Exception as e:
            log.debug(f"Bezrealitky parse: {e}")
    # zaloha — HTML scraping
    if not listings:
        for card in soup.select("article.product, [class*='PropertyCard']"):
            title_el = card.select_one("h2, h3, [class*='title']")
            price_el = card.select_one("[class*='price']")
            link_el  = card.select_one("a[href]")
            title = title_el.get_text(strip=True) if title_el else "Inzerat"
            price = price_el.get_text(strip=True) if price_el else "Cena neuvedena"
            href  = link_el["href"] if link_el else ""
            if href and not href.startswith("http"):
                href = "https://www.bezrealitky.cz" + href
            if href:
                listings.append({"id": make_id(href), "title": title,
                                  "price": price, "locality": "",
                                  "url": href, "source": "Bezrealitky"})
    return listings


def scrape_idnes():
    listings = []
    soup = fetch_page(SEARCH_URLS["idnes"])
    if not soup:
        return listings
    for card in soup.select(".c-products__item, .b-rlist__item, article[class*='product']"):
        title_el    = card.select_one("h2, h3, .b-reality__title, [class*='title']")
        price_el    = card.select_one(".b-reality__price, [class*='price']")
        locality_el = card.select_one(".b-reality__locality, [class*='locality']")
        link_el     = card.select_one("a[href]")
        title    = title_el.get_text(strip=True)    if title_el    else "Inzerat"
        price    = price_el.get_text(strip=True)    if price_el    else "Cena neuvedena"
        locality = locality_el.get_text(strip=True) if locality_el else ""
        href     = link_el["href"]                  if link_el     else ""
        if href and not href.startswith("http"):
            href = "https://reality.idnes.cz" + href
        if href:
            listings.append({"id": make_id(href), "title": title,
                              "price": price, "locality": locality,
                              "url": href, "source": "iDnes Reality"})
    return listings


def scrape_bazos():
    listings = []
    soup = fetch_page(SEARCH_URLS["bazos"])
    if not soup:
        return listings
    for card in soup.select(".inzerat"):
        title_el = card.select_one("h2 a, .nadpis a")
        price_el = card.select_one(".cena")
        title = title_el.get_text(strip=True) if title_el else "Inzerat"
        price = price_el.get_text(strip=True) if price_el else "Cena neuvedena"
        href  = title_el["href"] if title_el and title_el.has_attr("href") else ""
        if href and not href.startswith("http"):
            href = "https://www.bazos.cz" + href
        if href:
            listings.append({"id": make_id(href), "title": title,
                              "price": price, "locality": "Melnik",
                              "url": href, "source": "Bazos.cz"})
    return listings


SCRAPERS = {
    "sreality":    scrape_sreality,
    "bezrealitky": scrape_bezrealitky,
    "idnes":       scrape_idnes,
    "bazos":       scrape_bazos,
}

# ──────────────────────────────────────────────────────
#  HLAVNI SMYCKA
# ──────────────────────────────────────────────────────

def check_all(seen, first_run):
    new_count = 0
    total     = 0

    for source, scraper in SCRAPERS.items():
        listings = scraper()
        total += len(listings)
        for item in listings:
            if item["id"] not in seen:
                seen.add(item["id"])
                if not first_run:
                    new_count += 1
                    locality_s = f" | {item['locality']}" if item["locality"] else ""
                    msg = (
                        f"🏠 <b>Nova nabidka — {item['source']}</b>\n"
                        f"📋 {item['title']}\n"
                        f"💰 {item['price']}{locality_s}\n"
                        f"🔗 <a href=\"{item['url']}\">Zobrazit inzerat</a>\n"
                        f"🕐 {datetime.now().strftime('%d.%m.%Y %H:%M')}"
                    )
                    send_telegram(msg)

    return seen, new_count, total


def main():
    log.info("=" * 55)
    log.info("Reality Monitor v2 — Melnik | Prodej bytu")
    log.info("Dispozice: 1+kk, 1+1, 2+kk, 2+1")
    log.info("Zdroje: Sreality, Bezrealitky, iDnes, Bazos")
    log.info(f"Interval: kazdych {CHECK_INTERVAL_SECONDS} sekund")
    log.info("=" * 55)

    seen = load_seen()
    first_run = len(seen) == 0

    if first_run:
        log.info("Prvni spusteni — nacitam existujici nabidky...")
        seen, _, total = check_all(seen, first_run=True)
        save_seen(seen)
        log.info(f"Ulozeno {len(seen)} existujicich nabidek (celkem {total} nalezenych). Hlidas!")
        send_telegram(
            f"✅ <b>Reality Monitor v2 spusten</b>\n"
            f"📍 Melnik | Prodej bytu\n"
            f"🛏 Dispozice: 1+kk, 1+1, 2+kk, 2+1\n"
            f"🔍 Sreality + Bezrealitky + iDnes + Bazos\n"
            f"⏱ Kontrola kazdou minutu\n\n"
            f"Jsem na stazi — poslu ti zprávu hned jak se objevi neco noveho! 🏠"
        )
    else:
        log.info(f"Nacteno {len(seen)} drive videnych nabidek.")

    check_num = 0
    while True:
        try:
            time.sleep(CHECK_INTERVAL_SECONDS)
            check_num += 1
            seen, new_count, total = check_all(seen, first_run=False)
            save_seen(seen)

            now = datetime.now().strftime("%H:%M:%S")
            if new_count > 0:
                log.info(f"[#{check_num} | {now}] ✅ {new_count} NOVYCH nabidek odeslano!")
            else:
                log.info(f"[#{check_num} | {now}] Zadne nove nabidky ({total} celkem sledovano)")
                send_telegram(f"🔍 <b>Kontrola #{check_num}</b> | {now}\nZadne nove nabidky ({total} inzeratu sledovano)")

        except KeyboardInterrupt:
            log.info("Script zastaven (Ctrl+C).")
            break
        except Exception as e:
            log.error(f"Chyba: {e}")


if __name__ == "__main__":
    main()