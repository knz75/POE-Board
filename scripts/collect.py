# Сбор кандидатов для доски «Полезные органические элементы».
# Запускается GitHub Action раз в сутки, пишет leaderboard.json в корень репозитория.
import json, math, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone

TOKEN = os.environ.get("GITHUB_TOKEN", "")
HDR = {"Accept": "application/vnd.github+json", "User-Agent": "poe-board"}
if TOKEN:
    HDR["Authorization"] = "Bearer " + TOKEN

def get(path, params):
    url = "https://api.github.com" + path + "?" + urllib.parse.urlencode(params)
    for _ in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HDR), timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 422):
                log("отказ", e.code, path)
                errors.append(f"{e.code} {path}")
                return None
            log("ошибка", e.code, path, "- жду 30с")
            time.sleep(30)
        except Exception as e:
            log("сбой сети", path, e)
            time.sleep(10)
    log("не удалось:", path)
    errors.append("не удалось " + path)
    return None

T0 = time.time()
errors = []
def log(*a):
    print(f"[{int(time.time()-T0):4d}с]", *a, flush=True)

def write_status(ok, stage, note=""):
    json.dump({"time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "ok": ok, "seconds": int(time.time() - T0),
               "note": note, "errors": errors[-20:], "stage": stage},
              open("status.json", "w"), ensure_ascii=False, indent=1)

def _hook(t, v, tb):
    write_status(False, {}, f"скрипт упал: {t.__name__}: {v}")
    sys.__excepthook__(t, v, tb)
sys.excepthook = _hook

repos, src = {}, {}
def add(it, why):
    repos[it["full_name"]] = it
    src.setdefault(it["full_name"], set()).add(why)

# 1. Темы репозиториев
for t in ["vibe-coding", "claude-code", "built-with-claude", "ai-generated", "made-with-ai", "cursor-ai", "vibe-coded", "codex"]:
    for page in (1, 2, 3):
        d = get("/search/repositories", {"q": f"topic:{t} stars:3..800 pushed:>2025-06-01 fork:false", "sort": "stars", "per_page": 100, "page": page})
        time.sleep(2.5)
        if not d or not d.get("items"):
            break
        for it in d["items"]:
            add(it, "topic:" + t)
        log(f"тема {t}, стр. {page}: +{len(d['items'])}, всего {len(repos)}")

# 2. Упоминания в README
for kw in ["built with claude", "made with claude", "vibe coded", "written by claude", "generated with claude", "built with cursor", "made with chatgpt", "single html file"]:
    for page in (1, 2):
        d = get("/search/repositories", {"q": f'"{kw}" in:readme stars:3..800 fork:false', "per_page": 100, "page": page})
        time.sleep(2.5)
        if not d or not d.get("items"):
            break
        for it in d["items"]:
            add(it, "readme:" + kw)
        log(f"README «{kw}», стр. {page}: +{len(d['items'])}, всего {len(repos)}")

# 3. Служебные файлы ИИ-агентов в корне репозитория
code_only = []
for f in ["CLAUDE.md", "AGENTS.md", "GEMINI.md", ".cursorrules"]:
    for page in range(1, 6):
        d = get("/search/code", {"q": f"filename:{f} path:/", "per_page": 100, "page": page})
        time.sleep(7)
        if d is None and page == 1 and f == "CLAUDE.md":
            log("поиск по файлам недоступен - пропускаю")
            break
        if not d or not d.get("items"):
            break
        for it in d["items"]:
            fn = it["repository"]["full_name"]
            src.setdefault(fn, set()).add("file:" + f)
            if fn not in repos:
                code_only.append(fn)
        log(f"файл {f}, стр. {page}: +{len(d['items'])}")

# данные для найденных по файлам - пачками через поиск
batch = []
def flush(b):
    d = get("/search/repositories", {"q": " ".join("repo:" + x for x in b), "per_page": 100})
    time.sleep(2.5)
    for it in (d or {}).get("items", []):
        repos[it["full_name"]] = it
log(f"уточняю данные для {len(set(code_only))} репозиториев, найденных по файлам")
for k in dict.fromkeys(code_only):
    if len(" ".join("repo:" + x for x in batch + [k])) > 240:
        flush(batch)
        batch = []
    batch.append(k)
if batch:
    flush(batch)

# 4. Сито
P = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
st = {"найдено по признакам ИИ": len(src)}
c = list(repos.values())
c = [r for r in c if r["owner"]["type"] == "User" and not r["fork"] and not r.get("archived")]; st["личные, не форки"] = len(c)
c = [r for r in c if P(r["created_at"]) >= P("2025-01-01T00:00:00Z")]; st["созданы с 2025 года"] = len(c)
c = [r for r in c if r["stargazers_count"] >= 3]; st["3+ звезды"] = len(c)
c = [r for r in c if r["size"] < 60000]; st["небольшие"] = len(c)
c = [r for r in c if (P(r["pushed_at"]) - P(r["created_at"])).days >= 7]; st["правки после первой недели"] = len(c)
c = [r for r in c if r.get("homepage") or r.get("has_pages")]; st["есть живая ссылка или Pages"] = len(c)

# убрать себя и тех, кто попросил (Issue «Убрать меня» -> добавить логин в exclude.json)
try:
    excl = {x.lower() for x in json.load(open("exclude.json"))}
except Exception:
    excl = set()
c = [r for r in c if r["owner"]["login"].lower() not in excl]

out = []
for r in c:
    life = (P(r["pushed_at"]) - P(r["created_at"])).days
    score = round(10 * math.log10(1 + r["stargazers_count"]) + 6 * math.log10(1 + r["forks_count"]) + 5 * math.log10(1 + life), 1)
    out.append(dict(repo=r["full_name"], login=r["owner"]["login"], avatar=r["owner"]["avatar_url"], name=r["name"],
                    desc=(r.get("description") or "")[:150], stars=r["stargazers_count"], forks=r["forks_count"], life=life,
                    home=r.get("homepage") or f"https://{r['owner']['login'].lower()}.github.io/{r['name']}/",
                    lang=r.get("language") or "", score=score))
best = {}
for x in sorted(out, key=lambda x: -x["score"]):
    best.setdefault(x["login"], x)
people = sorted(best.values(), key=lambda x: -x["score"])
st["уникальных людей"] = len(people)

bad = re.compile(r"awesome|curated|list of|prompts?\b|skills?\b|collection|resources|templates|guide|for dummies|library of|directory|harness|subagent|plugins?\b|mcp|decompile|tutorial|course|roadmap|cheat", re.I)
people = [p for p in people if not bad.search(p["repo"] + " " + p["desc"])]
st["без сборников ссылок и промптов"] = len(people)
ai = re.compile(r"claude|codex|cursor|agent|token|llm|gpt|openai|gemini|copilot|grok|anthropic|proxy|gateway|\bapi\b|ai coding|vibe|opencode|ollama|model", re.I)
life_hall = [p for p in people if not ai.search(p["repo"] + " " + p["desc"])]
tools_hall = [p for p in people if ai.search(p["repo"] + " " + p["desc"])]
st["из них вещи для жизни (не для ИИ)"] = len(life_hall)

log("сито:", json.dumps(st, ensure_ascii=False))
if len(life_hall) < 10:
    write_status(False, st, "слишком мало кандидатов - старая доска оставлена")
    sys.exit("слишком мало кандидатов - похоже, поиск не сработал; старый leaderboard.json не трогаю")

json.dump({"date": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "stage": st,
           "life": life_hall[:60], "tools": tools_hall[:20]},
          open("leaderboard.json", "w"), ensure_ascii=False, indent=1)
write_status(True, st)
log("готово")
