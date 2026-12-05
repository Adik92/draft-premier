#!/usr/bin/env python3
"""Refresh the DATA block inside index.html from the live FPL Draft API.

Usage:
    python refresh.py

Fetches the league details, rebuilds the embedded `const DATA = {...}` block
and writes it back into index.html (UTF-8, so Cyrillic/CJK team names stay
intact). Runs both locally and in GitHub Actions (hourly), which commits the
file so GitHub Pages serves the latest results automatically. The dashboard
computes standings, stats, H2H, the Squid Game funnel and the bank entirely
in-browser from this DATA block.
"""
import json
import datetime
import re
import urllib.request

LEAGUE_ID = 21542
API = f"https://draft.premierleague.com/api/league/{LEAGUE_ID}/details"
HTML = "index.html"


def build_data():
    with urllib.request.urlopen(API) as r:
        d = json.loads(r.read().decode("utf-8"))
    entries = list(d["league_entries"])
    fin = [m for m in d["matches"] if m.get("finished")]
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
        "totalMatches": len(d["matches"]),
        "finishedGWs": sorted({m["event"] for m in fin}),
    }


def main():
    out = build_data()
    js = json.dumps(out, ensure_ascii=False)
    with open(HTML, encoding="utf-8") as f:
        html = f.read()
    html = re.sub(
        r"const DATA = .*?;\s*</script>",
        lambda _: "const DATA = " + js + ";\n</script>",
        html,
        count=1,
        flags=re.S,
    )
    with open(HTML, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Updated {HTML}: {out['snapshot']} | GWs {out['finishedGWs']} | {len(out['matches'])} matches")


if __name__ == "__main__":
    main()
