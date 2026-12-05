#!/usr/bin/env python3
"""Refresh the DATA block inside the dashboard HTML files from the live FPL Draft API.

Usage:
    python refresh.py

Fetches the league details, rebuilds the embedded `const DATA = {...}` block
and writes it back into every dashboard file listed in HTML_FILES (UTF-8, so
Cyrillic/CJK team names stay intact). Runs both locally and in GitHub Actions
(hourly), which commits the files so GitHub Pages serves the latest results
automatically. The dashboards compute standings, stats, H2H, the Squid Game
funnel and the bank entirely in-browser from this DATA block.
"""
import json
import datetime
import os
import re
import urllib.request

LEAGUE_ID = 21542
BASE = "https://draft.premierleague.com/api"
API = f"{BASE}/league/{LEAGUE_ID}/details"
HTML_FILES = ["index.html", "gazeta/index.html"]


def fetch(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def next_round(game, boot):
    """Next gameweek number and its deadline (ISO, UTC). None if unavailable."""
    nxt = game.get("next_event")
    if not nxt:
        return None
    ev = next((e for e in boot["events"]["data"] if e["id"] == nxt), None)
    return {"gw": nxt, "deadline": ev["deadline_time"] if ev else None}


def player(e, teams):
    """Compact real-footballer record; `code` builds the Premier League photo URL."""
    return {
        "name": e["web_name"],
        "team": teams.get(e["team"], ""),
        "pos": e["element_type"],
        "pts": e["total_points"],
        "code": e["code"],
    }


def squads(entries, game, boot):
    """Top-3 players (by season FPL points) of every manager's current draft squad."""
    gw = game.get("current_event")
    if not gw:
        return {}
    el = {e["id"]: e for e in boot["elements"]}
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    out = {}
    for le in entries:
        try:
            picks = fetch(f"{BASE}/entry/{le['entry_id']}/event/{gw}")["picks"]
        except Exception as exc:
            print(f"warning: squad of {le['id']} unavailable: {exc}")
            continue
        squad = sorted((el[p["element"]] for p in picks if p["element"] in el),
                       key=lambda e: -e["total_points"])
        out[str(le["id"])] = [player(e, teams) for e in squad[:3]]
    return out


# «Футбольный двойник»: archetype -> candidates (first name, surname, name in Russian).
# The first candidate who is in the Premier League this season wins.
TWINS = {
    "atk": [("Erling", "Haaland", "Эрлинг Холанд"), ("Alexander", "Isak", "Александер Исак")],
    "frm": [("Mohamed", "Salah", "Мохаммед Салах"), ("Florian", "Wirtz", "Флориан Вирц"), ("Bukayo", "Saka", "Букайо Сака")],
    "h2h": [("Virgil", "van Dijk", "Вирджил ван Дейк"), ("William", "Saliba", "Вильям Салиба")],
    "stb": [("Declan", "Rice", "Деклан Райс")],
    "klc": [("Cole", "Palmer", "Коул Палмер")],
    "lucky": [("Bruno", "Fernandes", "Бруну Фернандеш")],
    "unlucky": [("Jordan", "Pickford", "Джордан Пикфорд")],
    "wild": [("Alexander", "Isak", "Александер Исак"), ("Viktor", "Gyökeres", "Виктор Дьёкереш")],
}


def twins(boot):
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    out = {}
    for key, cands in TWINS.items():
        for first, last, ru in cands:
            e = next((e for e in boot["elements"]
                      if first.lower() in e["first_name"].lower()
                      and last.lower() in e["second_name"].lower()), None)
            if e:
                out[key] = {"ru": ru, "team": teams.get(e["team"], ""), "code": e["code"]}
                break
    return out


def players_block(entries):
    """Squads, lookalikes and the next deadline; the dashboard works without any of them."""
    try:
        game = fetch(f"{BASE}/game")
        boot = fetch(f"{BASE}/bootstrap-static")
    except Exception as exc:
        print(f"warning: game/bootstrap unavailable: {exc}")
        return None, {}, {}
    return next_round(game, boot), squads(entries, game, boot), twins(boot)


def build_data():
    d = fetch(API)
    entries = list(d["league_entries"])
    fin = [m for m in d["matches"] if m.get("finished")]
    todo = [m for m in d["matches"] if not m.get("finished")]
    nxt, sq, tw = players_block(entries)
    return {
        "league": {
            "id": d["league"]["id"],
            "name": d["league"]["name"],
            "scoring": d["league"]["scoring"],
            "start": d["league"]["start_event"],
            "stop": d["league"]["stop_event"],
        },
        "snapshot": datetime.datetime.now(datetime.timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        "entries": [
            {
                "id": e["id"],
                "manager": e["player_first_name"] + " " + e["player_last_name"],
                "team": e["entry_name"],
                "short": e["short_name"],
            }
            for e in entries
        ],
        "matches": [
            {
                "gw": m["event"],
                "e1": m["league_entry_1"],
                "p1": m["league_entry_1_points"],
                "e2": m["league_entry_2"],
                "p2": m["league_entry_2_points"],
            }
            for m in sorted(fin, key=lambda z: z["event"])
        ],
        "fixtures": [
            {"gw": m["event"], "e1": m["league_entry_1"], "e2": m["league_entry_2"]}
            for m in sorted(todo, key=lambda z: z["event"])
        ],
        "next": nxt,
        "squads": sq,
        "twins": tw,
        "totalMatches": len(d["matches"]),
        "finishedGWs": sorted({m["event"] for m in fin}),
    }


DATA_RE = re.compile(r"const DATA = (.*?);\s*</script>", re.S)


def same_data(html, out):
    """True if the file already holds the same results (ignoring snapshot time and squads)."""
    m = DATA_RE.search(html)
    if not m:
        return False
    try:
        old = json.loads(m.group(1))
    except ValueError:
        return False
    # squads/twins carry live season points that tick every hour on matchdays;
    # they are refreshed together with the next real change (new results, deadline).
    strip = lambda x: {k: v for k, v in x.items() if k not in ("snapshot", "squads", "twins")}
    return strip(old) == strip(out)


def main():
    out = build_data()
    # "<" escaped so a team name like "</script>" can't break out of the <script> block
    js = json.dumps(out, ensure_ascii=False).replace("<", "\\u003c")
    for path in HTML_FILES:
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            html = f.read()
        if same_data(html, out):
            print(f"{path}: no changes")
            continue
        html = re.sub(
            r"const DATA = .*?;\s*</script>",
            lambda _: "const DATA = " + js + ";\n</script>",
            html,
            count=1,
            flags=re.S,
        )
        with open(path, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"Updated {path}: {out['snapshot']} | GWs {out['finishedGWs']} | {len(out['matches'])} matches | next {out['next']}")


if __name__ == "__main__":
    main()
