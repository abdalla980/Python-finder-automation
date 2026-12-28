"""Searches Kleinanzeigen for people who need SEO or website help
and sends new matches to Telegram.

Each run does one check: "python monitor.py" goes through all searches,
"python monitor.py quick" only reads the page where most leads appear.
Searches and filters live in filters.toml.
Without Telegram settings it only prints the matches.
"""
import os
import random
import re
import sqlite3
import sys
import time
import tomllib
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

BASE_DIR = Path(__file__).resolve().parent
SITE = "https://www.kleinanzeigen.de"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
}

CONFIG = tomllib.loads((BASE_DIR / "filters.toml").read_text(encoding="utf-8"))
TOPICS = re.compile("|".join(CONFIG["topics"]))
EXCLUDE = re.compile("|".join(CONFIG["exclude"]))
EXCLUDE_FULL_TEXT = re.compile("|".join(CONFIG["exclude_full_text"]))

BLOCKED = 3  # exit code: the site refused us or changed, so pause for longer


# --- Reading the search pages ------------------------------------------------
def pages(quick):
    """Pages with the newest wanted ads ("Gesuche"), all of Germany."""
    if quick:
        return [CONFIG["quick_page"]]
    return [f"/s-anzeige:gesuche/{quote(query.replace(' ', '-'))}/k0?sortingField=SORTING_DATE"
            for query in CONFIG["searches"]]


def fetch(path):
    time.sleep(random.uniform(2, 3))  # go easy on the site
    response = requests.get(SITE + path, headers=HEADERS, timeout=20)
    response.raise_for_status()
    return response


def parse_posted(text, now):
    """Reads "Heute, 13:59", "Gestern, 18:16" and "24.12.2026"."""
    recent = re.fullmatch(r"(Heute|Gestern), (\d\d):(\d\d)", text)
    if recent:
        day = now - timedelta(days=recent[1] == "Gestern")
        return day.replace(hour=int(recent[2]), minute=int(recent[3]), second=0, microsecond=0)
    try:
        return datetime.strptime(text, "%d.%m.%Y")
    except ValueError:
        return None


def parse_page(html, now):
    ads = []
    for card in BeautifulSoup(html, "html.parser").select("article[data-adid]"):
        title, href = card.find("h3"), card.get("data-href")
        if not (title and href):
            continue
        spans = [s.get_text(" ", strip=True) for s in card.find_all("span")]
        paragraphs = [p.get_text(" ", strip=True) for p in card.find_all("p")]
        category = re.search(r"/\d+-(\d+)-\d+", href)
        ads.append({
            "id": card["data-adid"],
            "title": title.get_text(" ", strip=True),
            "desc": paragraphs[0] if paragraphs else "",
            "price": paragraphs[1] if len(paragraphs) > 2 else "",
            "location": next((s for s in spans if re.match(r"\d{5}\b", s)), ""),
            "posted": next((d for d in (parse_posted(s, now) for s in spans) if d), None),
            "category": int(category[1]) if category else None,
            "wanted": "Gesuch" in spans,
            "link": SITE + href,
        })
    return ads


def read_ad(ad, get):
    """Full text of an ad, "" if it cannot be read, None if the ad is gone."""
    try:
        response = get(ad["link"].removeprefix(SITE))
    except requests.RequestException as error:
        print(f"Ad {ad['id']} not readable: {error}")
        return None if status(error) in (404, 410) else ""
    if ad["id"] not in response.url:  # missing ads redirect to a category list
        return None
    page = BeautifulSoup(response.text, "html.parser")
    return " ".join(part.get_text(" ", strip=True)
                    for part in page.select("#viewad-details, #viewad-description-text"))


def status(error):
    return getattr(error.response, "status_code", None)


# --- Filtering ---------------------------------------------------------------
def normalise(text):
    text = " ".join(text.lower().split())
    for umlaut, plain in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(umlaut, plain)
    return text


def is_lead(ad, now):
    if not ad["wanted"] or ad["category"] in CONFIG["skip_categories"]:
        return False
    if now - ad["posted"] > timedelta(hours=CONFIG["max_age_hours"]):
        return False
    text = normalise(f"{ad['title']} {ad['desc']}")
    return bool(TOPICS.search(text)) and not EXCLUDE.search(text)


def unwanted(full_text):
    """The words that show an offer or a job in the full ad text, else None."""
    match = EXCLUDE_FULL_TEXT.search(normalise(full_text))
    return match and match[0]


# --- Storage and Telegram ----------------------------------------------------
def open_db(path):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS seen (ad_id TEXT PRIMARY KEY, seen_at INTEGER)")
    return db


def format_message(ad, now):
    minutes = max(0, int((now - ad["posted"]).total_seconds() // 60))
    age = f"vor {minutes} Min." if minutes < 60 else f"vor {minutes // 60} Std."
    facts = [ad["location"], ad["price"]]
    return "\n\n".join(filter(None, [
        f"🎯 {ad['title']} · {age}", ad["desc"], " · ".join(filter(None, facts)), ad["link"]]))


def send_telegram(token, chat_id, text):
    try:
        response = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                                 json={"chat_id": chat_id, "text": text}, timeout=15)
    except requests.RequestException as error:
        # the original error text contains the bot token
        raise RuntimeError(f"Telegram not reachable: {type(error).__name__}") from None
    if not response.ok:
        raise RuntimeError(f"Telegram error {response.status_code}: {response.text[:200]}")
    time.sleep(1)


# --- Main --------------------------------------------------------------------
def check(db, paths, get, send, clock):
    found, sent, blocked = 0, 0, False
    for path in paths:
        try:
            html = get(path).text
        except requests.RequestException as error:
            print(f"Page failed: {error}")
            blocked = blocked or status(error) in (403, 429)
            continue
        now = clock()  # after loading, or "Heute" may mean the wrong day at midnight
        # Paid top ads show no time. Their normal copy further down does.
        ads = [ad for ad in parse_page(html, now) if ad["posted"]]
        found += len(ads)
        blocked = blocked or not ads
        for ad in ads:
            if db.execute("SELECT 1 FROM seen WHERE ad_id = ?", (ad["id"],)).fetchone():
                continue
            if is_lead(ad, now):
                full_text = read_ad(ad, get)
                reason = "ad is gone" if full_text is None else unwanted(full_text)
                if reason:
                    print(f"Dropped {ad['id']} '{ad['title']}': {reason}")
                else:
                    send(format_message(ad, now))
                    sent += 1
            db.execute("INSERT INTO seen VALUES (?, ?)", (ad["id"], int(time.time())))
            db.commit()
    if not found:
        print("No ads found: " + ("blocked, or the page layout changed." if blocked else "site not reachable."))
        raise SystemExit(BLOCKED if blocked else 1)
    print(f"{found} ads checked, {sent} new leads sent")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles choke on emoji
    token, chat_id = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if token and chat_id:
        def send(text):
            send_telegram(token, chat_id, text)
    elif os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("Secrets TELEGRAM_TOKEN / TELEGRAM_CHAT_ID are missing.")
    else:
        def send(text):
            print(f"{text}\n{'-' * 40}")
    db = open_db(BASE_DIR / "seen_ads.db")
    try:
        check(db, pages(quick="quick" in sys.argv[1:]), fetch, send, datetime.now)
    finally:
        db.close()


if __name__ == "__main__":
    main()
