# Мужыцкий бумеранг — FPL Draft dashboard

Статистический дашборд драфт-лиги Fantasy Premier League (**league 21542**,
сезон 2026/27) для игры с друзьями. Один самодостаточный HTML-файл: всё
считается в браузере из встроенного блока данных.

## Что внутри

`draft.html` — весь дашборд. Вкладки:

- **Таблица** — H2H (победа 3, ничья 1). При равенстве Pts выше тот, у кого
  больше **PF** (сумма набранных фэнтези-очков); дальше GD.
- **Статы** — рекорды сезона, средний балл за тур, топ-скоры, разгромы.
- **Профили** — карточка менеджера + история матчей.
- **H2H** — личка любых двоих.
- **Матрица** — W–D–L каждого против каждого.
- **Squid Game** — мини-игра на выбывание, показана «воронкой-иерархией»
  (SVG): туры колонками, игроки сужаются к чемпиону. Правило: каждый тур
  игроки ниже среднего в группе вылетают, последний забирает банк.
  ₸500 за вылет, приз победителю = банк игры.
- **Касса** — ₸500 за каждое поражение в туре.

`gazeta/index.html` — новая версия в стиле газеты «Утренняя газета», живёт
отдельной страницей: **https://adik92.github.io/draft-premier/gazeta/**
(шрифты Literata + Golos Text, «футбольные двойники» — звёзды АПЛ с фото). Главная — выпуск тура: авто-заголовок и
репортаж, счёт матчей, награды тура, таблица, Squid Game, Касса, «Перед
туром»: дедлайн, «БумерангБет» с осьминогом Паулем и гороскоп. Разделы:
`#table` (таблица, значки, гонка за места), `#players` (FIFA-карточки,
досье), `#h2h/A/B` (очная ставка), `#games` (воронки Squid Game, Касса),
`#stats` (рекорды, параллельная вселенная, матрица), `#issue/N` (архив
выпусков). Персонализация «Я в лиге» и «С прошлого визита» — в
`localStorage`. Русские падежи имён — в словаре `NAMES` в скрипте.

Гороскоп — по настоящим знакам зодиака: дни рождения в словаре `BDAY`
(`'ММ-ДД'`, `null` — знак пока неизвестен). Совет по знаку, совместимость
стихий с соперником и поздравление, если день рождения выпал на неделю тура.

**БумерангБет для всех:** пока линия открыта (до дедлайна тура), каждый, кто
выбрал себя в «Я в лиге», жмёт на коэффициенты — виртуальные ₸500 на матч.
Сервера нет: «В чат ↗» делает ссылку-купон `#bet/<тур>/<id>/<ставки>/<время>`,
её кидают в WhatsApp, и у всех, кто её открыл, купон попадает в «Купоны лиги»
(`localStorage`). После тура — ✓/✗, выигрыш по коэффициенту и «Сезон ставок»
против стратегии «всегда на фаворита». Купоны, сделанные после дедлайна, не
принимаются.

Тексты выпуска — в двух стилях, переключатель в шапке: «Мужики» (по умолчанию,
разговорный сленг и дружеский стёб) и «Газета». Заголовок, разбор, колонку и
подписи наград к каждому доигранному туру пишет нейросеть **Google Gemini**
(бесплатный тариф, `ai_texts.py`, шаг в `refresh.yml`; ключ из
https://aistudio.google.com — в секрете репозитория `GEMINI_API_KEY`; без ключа
шаг ничего не делает). Страница сама считает факты тура
(`#facts/N`, рендер в headless Chrome), модель пишет только по ним, а скрипт
проверяет ответ: каждое число должно быть из фактов, без «братья/братва» и
мата. Готовые тексты лежат в `texts.json` и попадают в `DATA.texts`; если
текста нет или он не прошёл проверку — выпуск выходит с шаблонными текстами.
Дописать архив: Actions → Refresh results → Run workflow → `ai_max = 13`.
Тексты можно писать и вручную (так делаются выпуски с 14-го): в `texts.json`
для тура и голоса, кроме `head/dek/report/quote`, есть необязательные поля на
каждое место выпуска — `rubric`, `heroTag`, `caption`, `by`, `quoteBy`,
`awards` (свои награды: `{icon,title,who,text,href}`), `tags` (ярлык и
пояснение к каждому матчу), `squid`, `kassa`, `ad`, `paul`/`paulAfter` и
`horo` (гороскоп на следующий тур по имени). Чего нет — показывается шаблон.
`ai_texts.check` проверяет и эти поля.

Двойники на карточках — «двойники тура»: подбираются по форме последних 3 туров
(`FORM_N`), поэтому меняются от выпуска к выпуску. В `texts.json` для тура можно
выбрать их вручную: `"twins": {"Имя": {"star": "Холанд", "paper": "…", "bro": "…"}}`
— звезда из пула `DATA.twins`, у каждого своя; остальных добирает расчёт.
Уровень звезды (`STAR_LVL`) привязан к рейтингу карточки: чем выше рейтинг, тем
сильнее двойник; `check_twins` не пропустит слабую звезду у карточки, которая
сильнее другой на 8+.

Данные лежат в одном блоке `const DATA = {...}` внутри
`<script id="data-block">`; вся логика рендера — в следующем `<script>`.

## Обновление данных

Данные тянутся из официального API:
`https://draft.premierleague.com/api/league/21542/details`

```bash
python refresh.py
```

Скрипт забирает свежие результаты, составы и дедлайн и переписывает блок `DATA`
в `index.html` и `gazeta/index.html` (в UTF-8, чтобы кириллица в названиях
команд не билась). Если поменялись только очки игроков в составах, файлы не
трогаются — так Actions не коммитит каждый час во время матчей.

### Автообновление (GitHub Actions)

Workflow [`.github/workflows/refresh.yml`](.github/workflows/refresh.yml)
запускается **каждый час**: прогоняет `refresh.py` и коммитит обе страницы
только если появился новый доигранный тур. Раннеры GitHub имеют обычный
интернет, поэтому доступ к `draft.premierleague.com` есть (в отличие от
облачных агентов Claude, которым он закрыт сетевой политикой организации).
Можно запустить вручную: вкладка **Actions → Refresh results → Run workflow**.

## Живой дашборд

Раздаётся через **GitHub Pages** из ветки `main` — всегда последняя
закоммиченная версия, автоматически:

- старый дашборд — https://adik92.github.io/draft-premier/
- газета — https://adik92.github.io/draft-premier/gazeta/

## До и после редрафта

`refresh.py` stores every manager's 15 players for each finished round, with each player's FPL points, in `DATA.lineups`:
- `xi[gw][entry] = [[element, points, played]]`, where `played` = 1 if the player counted after automatic subs;
- `pl[element] = [name, position, club]`.

Finished rounds are cached in the page itself, so each hourly run re-reads only the two latest rounds.

Redraft rounds are listed in the `REDRAFT` constant in `gazeta/index.html` (now `[13, 27]`). From a redraft round on, each issue gets the «До и после редрафта» section. It compares:
- points per round before and after the redraft;
- the best players lost at the redraft, who owns them now and how much they have scored there;
- who carries the team now.

Each player's profile page shows the same card. The issue can carry a hand-written lead in `texts[gw][paper|bro].redraft`. The numbers for it come from `facts.redraftCompare`.

## «Если бы…» в Squid Game

For every round of every Squid Game, the page tries other scores for one player at a time, from 0 to the season maximum + 10, with everyone else's score unchanged. It keeps only higher scores, at most 25 points above the real one. It looks for scores that would change the result of the round:
- the game ends at once, or the bank goes to someone else;
- a final continues;
- the player stays in the game;
- the player's higher score knocks out rivals.

Up to two scenarios per round are shown, as score ranges (for example «от 26 до 39»):
- in a box under each game tree on `#games/squid`, each scenario drawn as a «Было / Если бы» points axis with the bar and pass/out colours;
- as one line in the issue's Squid brief;
- in `facts.squidWhatIf`.

## «Кто тащил и кто сидел»

Each issue has a section built from `DATA.lineups`. For every manager it shows:
- the two best players in the line-up who counted, with their points;
- the points left on the bench, and the best bench player if he scored 5 or more.

It also marks the league's top player of the round and who left the most on the bench.

The hand-written lead is `texts[gw][paper|bro].squadNote`. Its numbers come from `facts.lineup`.
