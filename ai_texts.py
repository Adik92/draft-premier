#!/usr/bin/env python3
"""Write the round texts of «Утренняя газета» with a neural network (Google Gemini, free tier).

Runs in GitHub Actions right after refresh.py. For every finished round that has no texts yet:
  1. renders gazeta/index.html#facts/<gw> in headless Chrome: the page itself computes the facts
     (results, table, storylines, both template versions), so nothing is re-implemented here;
  2. asks the model for a headline, dek, report, column and award blurbs in both voices;
  3. checks the answer: structure, lengths, banned words, and every number must come from the facts;
  4. saves good texts to texts.json and embeds them as DATA.texts.
A round whose answer fails the checks is skipped: the page simply keeps its template texts.

Auth: GEMINI_API_KEY (repository secret in Actions / env var locally), from https://aistudio.google.com.
No key → the step does nothing and the page keeps its template texts.
(GitHub Models was the first choice, but GitHub retired it on 30 Jul 2026.)

Usage:
    python ai_texts.py              # newest rounds without texts, at most 2 per run
    python ai_texts.py --max 13     # backfill
    python ai_texts.py --gw 13 --redo
"""
import argparse
import html
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

import refresh

PAGE = "gazeta/index.html"
# Gemini's OpenAI-compatible endpoint; flash-lite is free for both input and output.
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
MODEL = os.environ.get("AI_MODEL", "gemini-3.5-flash-lite")
# Adik's rules: «брат»/«бро» are fine, «братья»/«братва» are not; no profanity anywhere.
BANNED = re.compile(r"братья|братв|\bбля|хуй|хуё|пизд|еба[тнл]|ёба|сука|мудак|долбо", re.I)

SYSTEM = """Ты пишешь тексты для «Утренней газеты» — сайта фэнтези-драфт-лиги друзей «Мужыцкий бумеранг» (FPL Draft: каждый тур матчи один на один по очкам фэнтези, 3 очка за победу, 1 за ничью).
Тебе дают факты тура в JSON. Пиши ТОЛЬКО по фактам: не придумывай события, футболистов, цифры, причины. Каждое число в тексте должно встречаться в фактах. Имена менеджеров склоняй строго по формам из names (gen_acc — родительный и винительный, dat — дательный, instr — творительный).

Два голоса:
• paper — ироничная спортивная газета: живо, остроумно, грамотно, без сленга.
• bro — друзья разбирают тур в общем чате: разговорно, со сленгом (вынес, слил, затащил, на чилле, без понтов, разнос, обнесли) и дружеским стёбом. Обращения: «брат», «бро», «мужики», «джиги» (джиги — сокращение от «джигиты»). НЕЛЬЗЯ слова «братья» и «братва». Без мата и оскорблений; подкалывать только за игру в фэнтези — не за внешность, семью, национальность, религию.

Для каждого голоса верни:
head — заголовок до 90 символов про главный сюжет тура. Какой сюжет главный, видно по template.<голос>.head: сюжет тот же, слова свои;
dek — подзаголовок, 1–2 предложения, до 260 символов;
report — ровно 2 абзаца по 250–600 символов: первый — сам тур (лучший и худший результат, сенсации, неудачники); второй — таблица, серии, Squid Game (игра на выбывание: кто набрал ниже среднего среди оставшихся — вылетает и платит ₸500 в банк игры) и касса (₸500 за каждое поражение);
quote — колонка редактора (для bro — «слово старшего»): 1–2 фразы до 200 символов, про средний балл тура или настроение лиги;
awards — подписи к наградам ровно в том же порядке и количестве, что template.<голос>.awards: для каждой 1–2 предложения до 220 символов про того же человека и тот же факт.
Шаблонные тексты из template — только подсказка, какие факты важны. Не повторяй их дословно, пиши свежо и смешно.
Ответ — строго JSON без пояснений: {"paper":{"head":"…","dek":"…","report":["…","…"],"quote":"…","awards":["…"]},"bro":{…то же…}}"""


def read_data():
    with open(PAGE, encoding="utf-8") as f:
        return json.loads(refresh.DATA_RE.search(f.read()).group(1))


def complete_gws(data):
    """Rounds the page publishes: every match played (same rule as PEND in the page)."""
    pend = {f["gw"] for f in data.get("fixtures") or []}
    return sorted({m["gw"] for m in data["matches"]} - pend)


def browser():
    for name in (os.environ.get("CHROME"), "google-chrome", "google-chrome-stable", "chromium",
                 "chromium-browser", "microsoft-edge", "msedge"):
        if name and shutil.which(name):
            return shutil.which(name)
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    if os.path.exists(chrome):
        return chrome
    edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    if os.path.exists(edge):
        return edge
    raise RuntimeError("no Chrome/Edge to render the facts")


def facts(gw):
    url = pathlib.Path(PAGE).resolve().as_uri() + f"#facts/{gw}"
    out = subprocess.run([browser(), "--headless=new", "--disable-gpu", "--no-sandbox",
                          "--virtual-time-budget=10000", "--dump-dom", url],
                         capture_output=True, timeout=120)
    m = re.search(r'<pre id="facts">(.*?)</pre>', out.stdout.decode("utf-8", "replace"), re.S)
    if not m:
        raise RuntimeError(f"facts for GW{gw} not rendered")
    f = json.loads(html.unescape(m.group(1)))
    if not f:
        raise RuntimeError(f"GW{gw} is not a published round")
    return f


def token():
    t = os.environ.get("GEMINI_API_KEY", "").strip()
    if not t:
        raise RuntimeError("GEMINI_API_KEY is not set")
    return t


def ask(messages):
    body = json.dumps({"model": MODEL, "messages": messages, "temperature": 0.9, "max_tokens": 3500,
                       "response_format": {"type": "json_object"}}).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=body, method="POST", headers={
        "Authorization": f"Bearer {token()}", "Content-Type": "application/json",
        "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            raw = r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Gemini HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")
    try:
        return json.loads(raw)["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError):
        raise RuntimeError(f"unexpected answer: {raw[:300]}")


NUM = re.compile(r"\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?")


def numbers(s):
    out = set()
    for n in NUM.findall(s):
        x = float(re.sub(r"[ \u00a0\u202f]", "", n).replace(",", "."))
        out.add(str(int(x)) if x == int(x) else f"{x:.1f}")
    return out


def check(ans, f):
    """List of problems; empty means the texts can be published."""
    allowed = numbers(json.dumps(f, ensure_ascii=False)) | {str(i) for i in range(6)}
    probs = []
    for v in ("paper", "bro"):
        t = ans.get(v) if isinstance(ans, dict) else None
        if not isinstance(t, dict):
            probs.append(f"нет блока {v}")
            continue
        def need(key, lo, hi, val=None):
            val = t.get(key) if val is None else val
            if not isinstance(val, str) or not lo <= len(val.strip()) <= hi:
                probs.append(f"{v}.{key}: нужна строка {lo}–{hi} символов")
                return ""
            return val
        parts = [need("head", 10, 110), need("dek", 20, 320), need("quote", 10, 260)]
        rep, aw, n_aw = t.get("report"), t.get("awards"), len(f["template"][v]["awards"])
        if not isinstance(rep, list) or len(rep) != 2:
            probs.append(f"{v}.report: нужно ровно 2 абзаца")
        else:
            parts += [need(f"report[{i}]", 120, 900, p) for i, p in enumerate(rep)]
        if isinstance(aw, list) and aw and all(isinstance(a, dict) for a in aw):
            # hand-written award set: own titles, 3–5 of them
            if not 3 <= len(aw) <= 5:
                probs.append(f"{v}.awards: нужно 3–5 наград")
            for i, a in enumerate(aw):
                parts += [need(f"awards[{i}].title", 3, 40, a.get("title")),
                          need(f"awards[{i}].who", 2, 60, a.get("who")),
                          need(f"awards[{i}].text", 10, 300, a.get("text"))]
        elif not isinstance(aw, list) or len(aw) != n_aw:
            probs.append(f"{v}.awards: нужно ровно {n_aw} подписей")
        else:
            parts += [need(f"awards[{i}]", 10, 300, a) for i, a in enumerate(aw)]
        # optional extra spots of the issue page; each, when present, obeys the same rules
        for key, lo, hi in (("rubric", 3, 60), ("heroTag", 3, 40), ("caption", 10, 160), ("by", 5, 80),
                            ("quoteBy", 3, 40), ("squid", 20, 400), ("kassa", 20, 400), ("ad", 10, 140),
                            ("paul", 20, 300), ("paulAfter", 20, 300), ("redraft", 30, 400), ("squadNote", 30, 400),
                            ("market", 30, 400)):
            if key in t:
                parts.append(need(key, lo, hi))
        if "tags" in t:
            tg = t["tags"]
            if not isinstance(tg, list) or len(tg) != len(f["matches"]):
                probs.append(f"{v}.tags: нужно ровно {len(f['matches'])} ярлыков, по порядку матчей")
            else:
                for i, x in enumerate(tg):
                    x = x if isinstance(x, dict) else {}
                    if x.get("label"):
                        parts.append(need(f"tags[{i}].label", 3, 26, x.get("label")))
                    parts.append(need(f"tags[{i}].note", 3, 90, x.get("note")))
        if "horo" in t:
            hz = t["horo"] if isinstance(t["horo"], dict) else {}
            missing = set(f["names"]) - set(hz)
            if missing:
                probs.append(f"{v}.horo: нет гороскопа для {', '.join(sorted(missing))}")
            parts += [need(f"horo[{k}]", 20, 420, x) for k, x in hz.items()]
        if "avoid" in t:
            av = t["avoid"] if isinstance(t["avoid"], dict) else {"?": None}
            if set(av) - set(f["names"]):
                probs.append(f"{v}.avoid: неизвестный менеджер")
            parts += [need(f"avoid[{k}]", 5, 200, x) for k, x in av.items()]
        if "said" in t:
            sd = t["said"] if isinstance(t["said"], list) else []
            if not 2 <= len(sd) <= 8:
                probs.append(f"{v}.said: нужно 2–8 карточек")
            for i, x in enumerate(sd):
                x = x if isinstance(x, dict) else {}
                parts += [need(f"said[{i}].who", 2, 60, x.get("who")), need(f"said[{i}].said", 5, 200, x.get("said")),
                          need(f"said[{i}].got", 5, 240, x.get("got"))]
        if "wishes" in t:
            w = t["wishes"] if isinstance(t["wishes"], dict) else {}
            it = w.get("items") if isinstance(w.get("items"), dict) else {}
            if not it or set(it) - set(f["names"]):
                probs.append(f"{v}.wishes: нужен словарь items по именам менеджеров")
            parts += [need("wishes.title", 3, 50, w.get("title")), need("wishes.note", 3, 90, w.get("note"))]
            parts += [need(f"wishes[{k}]", 5, 200, x) for k, x in it.items()]
        text = " | ".join(parts)
        extra = numbers(text) - allowed
        if extra:
            probs.append(f"{v}: числа не из фактов: {', '.join(sorted(extra))}")
        bad = BANNED.findall(text)
        if bad:
            probs.append(f"{v}: запрещённые слова: {', '.join(sorted(set(bad)))}")
    if isinstance(ans, dict) and "twins" in ans:
        probs += check_twins(ans["twins"], f, allowed)
    return probs


def check_twins(tw, f, allowed):
    """Hand-picked twins: {name: {star, paper, bro}}; stars from the pool, each used once."""
    probs, pool = [], {x for v in f.get("twinPool", {}).values() for x in v}
    if not isinstance(tw, dict):
        return ["twins: нужен словарь {имя: {star, paper, bro}}"]
    stars = [x.get("star") for x in tw.values() if isinstance(x, dict)]
    if len(stars) != len(set(stars)):
        probs.append("twins: одна звезда у двоих")
    lvl, rt = f.get("starLevel", {}), f.get("ratings", {})
    picked = {n: x.get("star") for n, x in tw.items() if isinstance(x, dict) and x.get("star") in lvl}
    for a in picked:
        for b in picked:
            # a clearly stronger card (by 8+) must not get a weaker star
            if rt.get(a, 0) - rt.get(b, 0) >= 8 and lvl[picked[a]] < lvl[picked[b]]:
                probs.append(f"twins: у {a} (рейтинг {rt[a]}) звезда слабее, чем у {b} ({rt[b]})")
    for name, x in tw.items():
        if name not in f["names"] or not isinstance(x, dict) or x.get("star") not in pool:
            probs.append(f"twins[{name}]: неизвестный менеджер или звезда не из пула")
            continue
        for v in ("paper", "bro"):
            note = x.get(v, "")
            if not isinstance(note, str) or not 10 <= len(note.strip()) <= 220:
                probs.append(f"twins[{name}].{v}: нужна подпись 10–220 символов")
                continue
            extra = numbers(note) - allowed
            if extra:
                probs.append(f"twins[{name}].{v}: числа не из фактов: {', '.join(sorted(extra))}")
            if BANNED.search(note):
                probs.append(f"twins[{name}].{v}: запрещённые слова")
    return probs


def write(gw, f):
    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": "Факты тура:\n" + json.dumps(f, ensure_ascii=False)}]
    for attempt in range(3):
        content = ask(msgs)
        try:
            ans = json.loads(content)
        except ValueError:
            ans, probs = None, ["ответ не JSON"]
        else:
            probs = check(ans, f)
        if not probs:
            return {"paper": ans["paper"], "bro": ans["bro"], "model": MODEL}
        print(f"GW{gw} attempt {attempt + 1}: " + "; ".join(probs))
        msgs += [{"role": "assistant", "content": content},
                 {"role": "user", "content": "Исправь и верни весь JSON заново: " + "; ".join(probs)}]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=2)
    ap.add_argument("--gw", type=int)
    ap.add_argument("--redo", action="store_true")
    a = ap.parse_args()
    data, texts = read_data(), refresh.load_texts()
    if not os.environ.get("GEMINI_API_KEY", "").strip():
        print("AI texts: no GEMINI_API_KEY — templates stay")
        return
    gws = [a.gw] if a.gw else [g for g in reversed(complete_gws(data)) if a.redo or str(g) not in texts]
    done = 0
    for gw in gws[:max(a.max, 0)]:
        try:
            t = write(gw, facts(gw))
        except Exception as exc:  # the page falls back to templates, so never fail the workflow
            print(f"GW{gw}: skipped — {exc}")
            continue
        if t:
            texts[str(gw)] = t
            done += 1
            print(f"GW{gw}: «{t['paper']['head']}» / «{t['bro']['head']}»")
        else:
            print(f"GW{gw}: texts rejected, templates stay")
    if done:
        texts = dict(sorted(texts.items(), key=lambda kv: int(kv[0])))
        with open(refresh.TEXTS, "w", encoding="utf-8") as fh:
            json.dump(texts, fh, ensure_ascii=False, indent=1)
            fh.write("\n")
        data["texts"] = texts
        refresh.write_data(data, force=True)
    print(f"AI texts: {done} new, {len(texts)} rounds total")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
