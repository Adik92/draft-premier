#!/usr/bin/env python3
"""Refresh the DATA block inside the dashboard HTML files from the live FPL Draft API.

Usage:
    python refresh.py            # writes only when results/fixtures changed
    python refresh.py --force    # rewrite DATA anyway (e.g. after editing TWINS)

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
import sys
import unicodedata
import urllib.request

LEAGUE_ID = 21542
BASE = "https://draft.premierleague.com/api"
API = f"{BASE}/league/{LEAGUE_ID}/details"
HTML_FILES = ["index.html", "gazeta/index.html"]
TEXTS = "texts.json"   # AI-written round texts (ai_texts.py), embedded as DATA.texts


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


# «Футбольный двойник»: archetype -> candidates (first name, surname, full and short name
# in Russian), most iconic first. The page assigns every manager a different player,
# so several managers can share an archetype. Players not in the PL this season are skipped.
TWINS = {
    "atk": [("Erling", "Haaland", "Эрлинг Холанд", "Холанд"),
            ("Alexander", "Isak", "Александер Исак", "Исак"),
            ("João Pedro", "Junqueira", "Жоао Педро", "Жоао Педро")],
    "frm": [("Florian", "Wirtz", "Флориан Вирц", "Вирц"),
            ("Bukayo", "Saka", "Букайо Сака", "Сака"),
            ("Antoine", "Semenyo", "Антуан Семеньо", "Семеньо")],
    "h2h": [("Virgil", "van Dijk", "Вирджил ван Дейк", "ван Дейк"),
            ("Gabriel", "Magalhães", "Габриэл Магальяйнс", "Габриэл"),
            ("William", "Saliba", "Вильям Салиба", "Салиба")],
    "stb": [("Declan", "Rice", "Деклан Райс", "Райс"),
            ("Moisés", "Caicedo", "Мойсес Кайседо", "Кайседо"),
            ("Alexis", "Mac Allister", "Алексис Мак Аллистер", "Мак Аллистер")],
    "klc": [("Cole", "Palmer", "Коул Палмер", "Палмер"),
            ("Martin", "Ødegaard", "Мартин Эдегор", "Эдегор"),
            ("Rayan", "Cherki", "Райан Шерки", "Шерки")],
    "lucky": [("Bruno", "Fernandes", "Бруну Фернандеш", "Бруну"),
              ("Bryan", "Mbeumo", "Брайан Мбемо", "Мбемо"),
              ("Morgan", "Rogers", "Морган Роджерс", "Роджерс")],
    "unlucky": [("Jordan", "Pickford", "Джордан Пикфорд", "Пикфорд"),
                ("Emiliano", "Martínez", "Эмилиано Мартинес", "Мартинес"),
                ("Dean", "Henderson", "Дин Хендерсон", "Хендерсон")],
    "wild": [("Viktor", "Gyökeres", "Виктор Дьёкереш", "Дьёкереш"),
             ("Jérémy", "Doku", "Жереми Доку", "Доку"),
             ("Hugo", "Ekitiké", "Уго Экитике", "Экитике")],
}


def _norm(s):
    """Lower-case, accents stripped: 'Ødegaard' == 'odegaard', 'Ekitiké' == 'ekitike'."""
    s = unicodedata.normalize("NFKD", s.lower().replace("ø", "o"))
    return "".join(c for c in s if not unicodedata.combining(c))


def twins(boot):
    teams = {t["id"]: t["short_name"] for t in boot["teams"]}
    out, used = {}, set()
    for key, cands in TWINS.items():
        found = []
        for first, last, ru, short in cands:
            e = next((e for e in boot["elements"]
                      if _norm(first) in _norm(e["first_name"])
                      and _norm(last) in _norm(e["second_name"])
                      and e["code"] not in used), None)
            if e:
                used.add(e["code"])
                found.append({"ru": ru, "short": short, "team": teams.get(e["team"], ""), "code": e["code"]})
        if found:
            out[key] = found
    return out


def old_data():
    """DATA already embedded in the gazeta page (used as a cache between runs)."""
    try:
        with open(HTML_FILES[-1], encoding="utf-8") as f:
            m = DATA_RE.search(f.read())
        return json.loads(m.group(1)) if m else {}
    except (OSError, ValueError):
        return {}


def lineups(entries, gws, old):
    """Squads of every manager per finished round, with each player's FPL points.

    {"xi": {gw: {league_entry_id: [[element, points, played, club], ...15]}},
     "pl": {element: [web_name, position 1-4, team short name]}}
    played = 1 if the player counted for the team (starting XI after automatic subs).
    Finished rounds are cached in the page; only the two latest are re-read
    (bonus points can still change), so the hourly run stays light.
    """
    prev = (old or {}).get("lineups") or {}
    xi = {str(g): v for g, v in (prev.get("xi") or {}).items()}
    pl = dict(prev.get("pl") or {})
    fresh = set(map(str, gws[-2:]))
    todo = [g for g in gws if str(g) not in xi or str(g) in fresh
            or len(xi[str(g)]) != len(entries)]
    try:
        boot = fetch(f"{BASE}/bootstrap-static") if todo else None
        teams = {t["id"]: t["short_name"] for t in boot["teams"]} if boot else {}
        els = {e["id"]: e for e in boot["elements"]} if boot else {}
        for g in todo:
            live = fetch(f"{BASE}/event/{g}/live")["elements"]
            pts = {int(k): v["stats"]["total_points"] for k, v in live.items()}
            row = {}
            for e in entries:
                p = fetch(f"{BASE}/entry/{e['entry_id']}/event/{g}")
                ids = [x["element"] for x in sorted(p["picks"], key=lambda x: x["position"])]
                on = set(ids[:11])
                for sub in p.get("subs") or []:
                    on.discard(sub["element_out"])
                    on.add(sub["element_in"])
                # 4th value: the player's club at the time (older cached rounds don't have it)
                row[str(e["id"])] = [[i, pts.get(i, 0), int(i in on),
                                      teams.get(els[i]["team"], "") if i in els else ""] for i in ids]
                for i in ids:
                    if i in els:
                        el = els[i]
                        pl[str(i)] = [el["web_name"], el["element_type"], teams.get(el["team"], "")]
            xi[str(g)] = row
    except Exception as exc:  # squads are a bonus section; results must still update
        print(f"warning: lineups unavailable: {exc}")
        if not xi:
            return None
    used = {str(x[0]) for r in xi.values() for t in r.values() for x in t}
    return {"xi": dict(sorted(xi.items(), key=lambda kv: int(kv[0]))),
            "pl": {k: v for k, v in pl.items() if k in used}}


def moves(entries, gws, old):
    """Squad changes made before every finished round, with both players' points in that round.

    {gw: [{"k": "p"|"w"|"f", "id": league_entry_id, "to": other id (trades only),
           "out": [name, points], "in": [name, points]}]}
    p = trade between managers, w = waiver, f = free agent. The two latest rounds are re-read.
    """
    prev = {str(g): v for g, v in ((old or {}).get("moves") or {}).items()}
    fresh = set(map(str, gws[-2:]))
    todo = [g for g in gws if str(g) not in prev or str(g) in fresh]
    if not todo:
        return prev
    try:
        eid = {e["entry_id"]: e["id"] for e in entries}
        names = {e["id"]: e["web_name"] for e in fetch(f"{BASE}/bootstrap-static")["elements"]}
        tx = fetch(f"{BASE}/draft/league/{LEAGUE_ID}/transactions")["transactions"]
        trades = fetch(f"{BASE}/draft/league/{LEAGUE_ID}/trades")["trades"]
        for g in todo:
            live = fetch(f"{BASE}/event/{g}/live")["elements"]
            pl = lambda i: [names.get(i, "?"), live.get(str(i), {}).get("stats", {}).get("total_points", 0)]
            row = [{"k": "p", "id": eid[t["offered_entry"]], "to": eid[t["received_entry"]],
                    "out": pl(i["element_out"]), "in": pl(i["element_in"])}
                   for t in trades if t["event"] == g and t["state"] == "p" for i in t["tradeitem_set"]]
            row += [{"k": t["kind"], "id": eid[t["entry"]], "out": pl(t["element_out"]), "in": pl(t["element_in"])}
                    for t in tx if t["event"] == g and t["result"] == "a"]
            prev[str(g)] = row
    except Exception as exc:  # a bonus section; results must still update
        print(f"warning: moves unavailable: {exc}")
    return dict(sorted(prev.items(), key=lambda kv: int(kv[0])))


def players_block():
    """Lookalikes and the next deadline; the dashboard works without either."""
    try:
        game = fetch(f"{BASE}/game")
        boot = fetch(f"{BASE}/bootstrap-static")
    except Exception as exc:
        print(f"warning: game/bootstrap unavailable: {exc}")
        return None, {}
    return next_round(game, boot), twins(boot)


def build_data():
    d = fetch(API)
    entries = list(d["league_entries"])
    old = old_data()
    fin = [m for m in d["matches"] if m.get("finished")]
    todo = [m for m in d["matches"] if not m.get("finished")]
    nxt, tw = players_block()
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
        "twins": tw,
        "totalMatches": len(d["matches"]),
        "finishedGWs": sorted({m["event"] for m in fin}),
        "lineups": lineups(entries, sorted({m["event"] for m in fin}), old),
        "moves": moves(entries, sorted({m["event"] for m in fin}), old),
    }


DATA_RE = re.compile(r"const DATA = (.*?);\s*</script>", re.S)


def same_data(html, out):
    """True if the file already holds the same results (ignoring snapshot time and lookalikes)."""
    m = DATA_RE.search(html)
    if not m:
        return False
    try:
        old = json.loads(m.group(1))
    except ValueError:
        return False
    # lookalikes alone never justify a commit; they ride along with the next real change.
    strip = lambda x: {k: v for k, v in x.items() if k not in ("snapshot", "squads", "twins")}
    return strip(old) == strip(out)


def load_texts():
    try:
        with open(TEXTS, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_data(out, force=False):
    """Embed `out` as the DATA block of every dashboard file; returns the files changed."""
    # "<" escaped so a team name like "</script>" can't break out of the <script> block
    js = json.dumps(out, ensure_ascii=False).replace("<", "\\u003c")
    changed = []
    for path in HTML_FILES:
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            html = f.read()
        if same_data(html, out) and not force:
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
        changed.append(path)
        print(f"Updated {path}: {out['snapshot']} | GWs {out['finishedGWs']} | {len(out['matches'])} matches | next {out['next']}")
    return changed


def main():
    out = build_data()
    out["texts"] = load_texts()
    write_data(out, force="--force" in sys.argv)


if __name__ == "__main__":
    main()
