"""Pingib Discordis, kui uued patch noted ilmuvad."""

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Muuda seda listi, kui mainid vahetuvad. Kirjuta nimi nagu patch notes'is, nt "Kai'Sa".
CHAMPIONS = ["Akali", "Akshan", "Ahri", "Orianna", "Azir", "Naafiri"]

LIST_URL = "https://www.leagueoflegends.com/en-us/news/tags/patch-notes/"
STATE_FILE = Path(__file__).with_name("state.json")


http = requests.Session()
http.headers["User-Agent"] = "lol-patch-ping (isiklik teavitus)"
http.mount("https://", HTTPAdapter(max_retries=Retry(
    total=5, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504], allowed_methods=None)))


def get_page(url):
    response = http.get(url, timeout=30)
    response.raise_for_status()
    return BeautifulSoup(response.content, "html.parser")


def clean(element):
    return " ".join(element.get_text().split())


def latest_patch():
    patches = []
    for link in get_page(LIST_URL).select('a[href*="patch-"][href*="notes"]'):
        published = link.find("time")
        if published:
            patches.append({
                "date": published["datetime"],
                "url": urljoin(LIST_URL, link["href"]),
                "title": link.get("aria-label") or "Uus LoL patch",
            })
    if not patches:
        raise RuntimeError("Patchide nimekiri on tühi, Riot muutis vist lehte")
    return max(patches, key=lambda patch: patch["date"])


def highlights_image(page):
    heading = page.find(id="patch-patch-highlights")
    image = heading.find_next("img") if heading else None
    if image and image.get("src"):
        return image["src"]
    cover = page.find("meta", property="og:image")
    return cover["content"].split("?")[0] if cover else None


def champion_changes(page):
    wanted = {name.casefold() for name in CHAMPIONS}
    changes = {}
    for heading in page.select("h3.change-title"):
        name = clean(heading)
        block = heading.find_parent(class_="patch-change-block")
        if name.casefold() not in wanted or block is None:
            continue
        ability, lines = "", []
        for element in block.select("h4, li"):
            if element.name == "h4":
                ability = clean(element).split(" - ")[0]  # "Q - Orb of Deception" -> "Q"
            elif not element.find_parent("li"):
                lines.append(f"• {ability} {clean(element)}")
        changes[name] = lines
    return changes


def send(text, embed=None):
    message = {"content": f"@everyone {text}", "allowed_mentions": {"parse": ["everyone"]}}
    if embed:
        message["embeds"] = [embed]
    try:
        http.post(os.environ["DISCORD_WEBHOOK"], json=message, timeout=30).raise_for_status()
    except requests.RequestException as error:
        reason = getattr(error.response, "status_code", None) or type(error).__name__
        raise SystemExit(f"Discord ei võtnud sõnumit vastu ({reason}). Kontrolli DISCORD_WEBHOOK secretit.") from None


def announce(patch, prefix=""):
    try:
        page = get_page(patch["url"])
        changes, image = champion_changes(page), highlights_image(page)
    except Exception as error:
        print("Artikli lugemine ebaõnnestus:", error)
        changes, image = {}, None

    text = f"{prefix}**{patch['title']}** on väljas!"
    embed = {"title": patch["title"], "url": patch["url"], "color": 0xC89B3C}

    if image:
        embed["image"] = {"url": image}
    if changes:
        text += f" Muudatusi said: {', '.join(changes)}"
        sections = [f"**{name}**\n" + "\n".join(lines) for name, lines in changes.items()]
        # Discordi piir on 4096 märki, pikema sõnumi lükkaks ta tagasi.
        embed["description"] = ("**Sinu championid**\n\n" + "\n\n".join(sections))[:4000]

    send(text, embed)


def load_state():
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}


def save_state(**state):
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")


def release_window():
    """Patch notes'id tulevad tavaliselt T või K kell 21:00 Eesti aja järgi."""
    now = datetime.now(ZoneInfo("Europe/Tallinn"))
    return now.weekday() in (1, 2) and "20:30" <= now.strftime("%H:%M") < "21:45"


def check():
    """Tagastab True, kui uus patch leiti."""
    state = load_state()
    try:
        patch = latest_patch()
    except Exception as error:
        # Ütle ainult esimesel korral, muidu tuleks sama teade iga 5 minuti tagant.
        print("Lehe lugemine ebaõnnestus:", error)
        if not state.get("broken"):
            send(f"Patchi valvur ei saa Rioti lehte lugeda: `{error}`"[:1500])
            save_state(**{**state, "broken": True})
        return False

    known = state.get("date")
    is_new = known is not None and patch["url"] != state["url"] and patch["date"] > known
    if is_new:
        announce(patch)
    if is_new or known is None or state.get("broken"):
        save_state(**patch)
    print("Uus patch!" if is_new else "Midagi uut pole.", patch["title"])
    return is_new


if __name__ == "__main__":
    if "--test" in sys.argv:
        newest = latest_patch()
        announce(newest, prefix="[TEST] ")
        save_state(**newest)
    else:
        while not check() and release_window():
            time.sleep(30)
