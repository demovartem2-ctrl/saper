import asyncio, hashlib, hmac, json, logging, os, random, time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode
import aiohttp
from aiohttp import web
import rooms
import shooter

TOKEN = os.environ["BOT_TOKEN"]
API = os.getenv("API_BASE", "https://api.telegram.org/bot").rstrip("/")
URL = (os.getenv("WEBAPP_URL") or os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
SSL = os.getenv("API_INSECURE") != "1"
DSN = os.getenv("DATABASE_URL")
LEVELS = {"easy": (9, 9, 10), "mid": (10, 14, 25), "hard": (12, 18, 45)}
games, memory, pool = {}, [], None
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("saper")

def auth(init):
    try:
        data = dict(parse_qsl(init, keep_blank_values=True))
        got = data.pop("hash")
        check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
        key = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
        good = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(good, got) or time.time() - int(data["auth_date"]) > 86400:
            return None
        return json.loads(data["user"])
    except (KeyError, ValueError, TypeError):
        return None

# Подпись в ссылке кнопки: не зависит от того, передаёт ли клиент initData
def sign(uid, name, exp):
    return hmac.new(TOKEN.encode(), f"link|{uid}|{exp}|{name}".encode(), hashlib.sha256).hexdigest()

def link(user, path="/"):
    uid, name = user["id"], user.get("first_name", "Игрок")[:32]
    exp = int(time.time()) + 30 * 86400
    return f"{URL}{path}?" + urlencode({"u": uid, "n": name, "e": exp, "s": sign(uid, name, exp)})

def auth_link(query):
    try:
        d = dict(parse_qsl(query.lstrip("?")))
        uid, exp = int(d["u"]), int(d["e"])
        name = d.get("n", "")
        if exp < time.time() or not hmac.compare_digest(sign(uid, name, exp).encode(), d["s"].encode()):
            return None
        return {"id": uid, "first_name": name or "Игрок"}
    except (KeyError, ValueError):
        return None

def near(g, i):
    x, y = i % g["w"], i // g["w"]
    return [b * g["w"] + a for b in range(y - 1, y + 2) for a in range(x - 1, x + 2)
            if 0 <= a < g["w"] and 0 <= b < g["h"] and (a, b) != (x, y)]

def reveal(g, cells):
    if g["mines"] is None:  # первый ход всегда безопасный
        safe = {cells[0], *near(g, cells[0])}
        free = [i for i in range(g["w"] * g["h"]) if i not in safe]
        g["mines"] = set(random.sample(free, g["m"]))
        g["start"] = time.time()
    stack = list(cells)
    while stack:
        i = stack.pop()
        if i in g["open"]:
            continue
        if i in g["mines"]:
            g["status"], g["boom"] = "lose", i
            break
        n = sum(j in g["mines"] for j in near(g, i))
        g["open"][i] = n
        if n == 0:
            stack += near(g, i)
    if g["status"] == "play" and len(g["open"]) == g["w"] * g["h"] - g["m"]:
        g["status"] = "win"
    if g["status"] != "play":
        g["end"] = time.time()

def view(g):
    if not g:
        return None
    over = g["status"] != "play"
    end = g["end"] or time.time()
    return {"level": g["level"], "w": g["w"], "h": g["h"], "m": g["m"],
            "open": g["open"], "status": g["status"], "boom": g["boom"],
            "mines": list(g["mines"]) if over else [],
            "ms": int((end - g["start"]) * 1000) if g["start"] else 0}

async def save(uid, name, g):
    row = (uid, name, g["level"], int((g["end"] - g["start"]) * 1000), g["status"] == "win")
    if pool:
        await pool.execute("insert into scores(uid,name,level,ms,won) values($1,$2,$3,$4,$5)", *row)
    else:
        memory.append(row)

async def top(level):
    if pool:
        rows = await pool.fetch("""select max(name) n, min(ms) ms from scores
            where level=$1 and won group by uid order by ms limit 20""", level)
        return [[r["n"], r["ms"]] for r in rows]
    best = {}
    for uid, name, lv, ms, won in memory:
        if won and lv == level and (uid not in best or ms < best[uid][1]):
            best[uid] = [name, ms]
    return sorted(best.values(), key=lambda r: r[1])[:20]

async def stats(uid):
    if pool:
        rows = await pool.fetch("""select level, count(*) g, count(*) filter (where won) w,
            min(ms) filter (where won) b from scores where uid=$1 group by level""", uid)
        return {r["level"]: [r["g"], r["w"], r["b"]] for r in rows}
    out = {}
    for u, _, lv, ms, won in memory:
        if u == uid:
            s = out.setdefault(lv, [0, 0, None])
            s[0] += 1
            if won:
                s[1] += 1
                s[2] = min(s[2] or ms, ms)
    return out

async def api(req):
    try:
        body = await req.json()
        user = auth(body.get("init", "")) or auth_link(body.get("link", ""))
        if not user:
            return web.json_response({"error": "Отправь боту /start и нажми новую кнопку «Играть»"}, status=401)
        uid, act = user["id"], req.match_info["act"]
        name = user.get("first_name", "Игрок")[:32]
        if act.startswith("chess_"):
            try:
                return web.json_response(rooms.handle(uid, name, act, body))
            except rooms.Oops as e:
                return web.json_response({"error": str(e)}, status=400)
        g = games.get(uid)
        if act == "top":
            return web.json_response({"top": await top(body.get("level"))})
        if act == "stats":
            return web.json_response({"stats": await stats(uid)})
        if act == "new":
            w, h, m = LEVELS[body["level"]]
            for k in [k for k, v in games.items() if time.time() - v["made"] > 86400]:
                del games[k]
            g = games[uid] = dict(level=body["level"], w=w, h=h, m=m, mines=None, open={},
                                  status="play", boom=None, start=None, end=None, made=time.time())
        elif act in ("open", "chord"):
            if not g:
                return web.json_response({"error": "Игра потеряна после перезапуска, начни новую"}, status=409)
            i = int(body["i"])
            if g["status"] == "play" and 0 <= i < g["w"] * g["h"]:
                cells = [i]
                if act == "chord":
                    flags, around = set(body.get("flags", [])), near(g, i)
                    ok = g["open"].get(i) == sum(j in flags for j in around)
                    cells = [j for j in around if j not in flags] if ok else []
                if cells:
                    reveal(g, cells)
                    if g["status"] != "play":
                        try:
                            await save(uid, name, g)
                        except Exception:
                            log.exception("Результат не сохранён")
        return web.json_response({"game": view(g), "id": uid})
    except (KeyError, ValueError, TypeError):
        return web.json_response({"error": "Неверный запрос"}, status=400)
    except Exception:
        log.exception("Ошибка API")
        return web.json_response({"error": "Сервер не ответил, попробуй ещё раз"}, status=500)

async def call(s, method, **data):
    async with s.post(f"{API}{TOKEN}/{method}", json=data, ssl=SSL) as r:
        res = await r.json(content_type=None)
        if not res.get("ok"):
            raise RuntimeError(f"{method}: {res.get('description')}")
        return res["result"]

async def poll():
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=40)) as s:
        offset, ready = 0, False
        while True:
            try:
                if not ready:
                    await call(s, "deleteWebhook")
                    try:
                        await call(s, "setChatMenuButton", menu_button={"type": "default"})
                    except RuntimeError as e:
                        log.warning("%s", e)
                    ready = True
                for u in await call(s, "getUpdates", offset=offset, timeout=25):
                    offset = u["update_id"] + 1
                    msg = u.get("message")
                    if msg and msg["chat"]["type"] == "private":
                        button = {"text": "💣 Сапёр", "web_app": {"url": link(msg["from"])}}
                        chess_button = {"text": "♞ Шахматы", "web_app": {"url": link(msg["from"], "/chess")}}
                        shooter_button = {"text": "🔫 Стрелялка", "web_app": {"url": link(msg["from"], "/shooter")}}
                        try:
                            await call(s, "sendMessage", chat_id=msg["chat"]["id"],
                                       text=f"🎮 Выбирай игру: сапёр, шахматы или стрелялка.\n\n🆔 Твой ID: <code>{msg['from']['id']}</code>",
                                       parse_mode="HTML",
                                       reply_markup={"inline_keyboard": [[button], [chess_button], [shooter_button]]})
                        except RuntimeError as e:
                            log.warning("%s", e)
                        try:
                            await call(s, "setChatMenuButton", chat_id=msg["chat"]["id"],
                                       menu_button={"type": "web_app", **button})
                        except RuntimeError as e:
                            log.warning("%s", e)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # в тексте сетевых ошибок может быть токен
                log.warning("Bot API: %s", e if isinstance(e, RuntimeError) else type(e).__name__)
                await asyncio.sleep(3)

async def lifecycle(app):
    global pool
    if DSN:
        pool = await asyncpg.create_pool(DSN, statement_cache_size=0, min_size=1, max_size=4)
        await pool.execute("""create table if not exists scores(id bigserial primary key,
            uid bigint, name text, level text, ms int, won boolean);
            alter table scores enable row level security""")
    task = asyncio.create_task(poll())
    yield
    task.cancel()
    if pool:
        await pool.close()

if DSN:
    import asyncpg

async def index(_):
    return web.FileResponse(Path(__file__).with_name("index.html"), headers={"Cache-Control": "no-cache"})

async def chess_page(_):
    return web.FileResponse(Path(__file__).with_name("chess.html"), headers={"Cache-Control": "no-cache"})

async def shooter_page(_):
    return web.FileResponse(Path(__file__).with_name("shooter.html"), headers={"Cache-Control": "no-cache"})

app = web.Application()
def player_auth(d):
    return auth(d.get("init", "")) or auth_link(d.get("link", ""))

app.add_routes([web.get("/shooter", shooter_page), web.get("/ws", shooter.handler(player_auth)),
                web.post("/poll", shooter.poller(player_auth))])
app.add_routes([web.get("/", index), web.get("/chess", chess_page), web.post("/api/{act}", api)])
app.cleanup_ctx.append(lifecycle)
if __name__ == "__main__":
    web.run_app(app, port=int(os.getenv("PORT", 8080)))
