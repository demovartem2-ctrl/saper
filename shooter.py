import asyncio, math, os, random, time
from aiohttp import web

ADMIN_ID = int(os.getenv("ADMIN_ID", "26"))
W, H, R, DT = 800, 450, 14, 1 / 30
MAPS = [
    [(180, 90, 30, 270), (590, 90, 30, 270), (330, 210, 140, 30)],
    [(140, 100, 160, 26), (500, 324, 160, 26), (387, 120, 26, 210), (140, 320, 26, 80), (634, 50, 26, 80)],
]
rooms = {}
# цена, урон, пауза, магазин, перезарядка, разброс, пуль за выстрел, скорость, жизнь пули
GUNS = {"pistol": (0, 20, .28, 12, 1.2, .03, 1, 700, 2), "smg": (800, 13, .09, 30, 1.6, .09, 1, 700, 2),
        "shotgun": (1200, 12, .8, 6, 2.0, .22, 7, 600, .35), "rifle": (1800, 25, .15, 30, 2.0, .035, 1, 850, 2),
        "sniper": (2500, 95, 1.3, 5, 2.5, .004, 1, 1300, 2)}
IDLE = {"v": (0, 0, 0, 0)}

def blocked(walls, x, y, r=0):
    return x < r or y < r or x > W - r or y > H - r or any(
        a - r < x < a + w + r and b - r < y < b + h + r for a, b, w, h in walls)

def visible(walls, a, b):
    n = int(math.dist((a["x"], a["y"]), (b["x"], b["y"])) // 6) + 1
    return not any(blocked(walls, a["x"] + (b["x"] - a["x"]) * i / n,
                           a["y"] + (b["y"] - a["y"]) * i / n) for i in range(n + 1))

def player(uid, name):
    return {"uid": uid, "name": name, "ws": None, "score": 0, "wh": False, "in": IDLE, "said": 0}

def reset(room):
    room["bullets"], room["start"] = [], time.time()
    for i, p in enumerate(room["players"]):
        if "own" not in p:
            p.update(money=room["money"], own=["pistol"], gun="pistol", hits=0)
        p.update(x=50 if i == 0 else 750, y=225, a=0 if i == 0 else math.pi, hp=room["hp"],
                 ammo={g: GUNS[g][3] for g in p["own"]}, reload=0, cool=0, pull=False, **{"in": IDLE})

def step(room):
    walls, now = MAPS[room["map"]], time.time()
    if room["winner"] is not None or now < room["pause"]:
        return
    if room["pause"]:
        room["pause"] = 0
        reset(room)
    for i, p in enumerate(room["players"]):
        c, gun = p["in"], p["gun"]
        _, dmg, delay, clip, rtime, spread, pellets, speed, life = GUNS[gun]
        mx, my, ax, ay = c["v"]
        crouch, scope = c.get("c"), c.get("z")
        sprint = c.get("s") and not crouch and not scope
        pace = 90 if crouch else 110 if scope else 250 if sprint else 170
        k = pace * DT / max(1, math.hypot(mx, my))
        if not blocked(walls, p["x"] + mx * k, p["y"], R):
            p["x"] += mx * k
        if not blocked(walls, p["x"], p["y"] + my * k, R):
            p["y"] += my * k
        p["cool"] -= DT
        if p["reload"] > 0:
            p["reload"] -= DT
            if p["reload"] <= 0:
                p["ammo"][gun] = clip
        elif p["ammo"][gun] == 0 or (c.get("r") and p["ammo"][gun] < clip):
            p["reload"] = rtime
        power = math.hypot(ax, ay)
        if power > 0.2:
            p["a"] = math.atan2(ay, ax)
        trigger = p["pull"] or c.get("f") or power > 0.85
        if trigger and not sprint and p["cool"] <= 0 and p["reload"] <= 0 and p["ammo"][gun]:
            spread *= (0.5 if crouch else 1) * (0.35 if scope else 1)
            for _ in range(pellets):
                a = p["a"] + random.uniform(-spread, spread)
                room["bullets"].append([p["x"], p["y"], math.cos(a), math.sin(a), i, dmg, speed, life])
            p["ammo"][gun] -= 1
            p["cool"] = delay
            p["pull"] = False
    alive = []
    for b in room["bullets"]:
        foe = room["players"][1 - b[4]]
        size = 10 if foe["in"].get("c") else R
        n = math.ceil(b[6] * DT / 4)
        for _ in range(n):
            b[0] += b[2] * b[6] * DT / n
            b[1] += b[3] * b[6] * DT / n
            if blocked(walls, b[0], b[1]):
                break
            if math.dist((b[0], b[1]), (foe["x"], foe["y"])) < size + 3:
                foe["hp"] = max(0, foe["hp"] - b[5])
                room["players"][b[4]]["hits"] += 1
                break
        else:
            b[7] -= DT
            if b[7] > 0:
                alive.append(b)
    room["bullets"] = alive
    dead = [i for i, p in enumerate(room["players"]) if p["hp"] <= 0]
    if dead:
        for i, p in enumerate(room["players"]):
            p["money"] += 400 if i in dead else 700
            if i in dead:
                p["own"], p["gun"] = ["pistol"], "pistol"
        if len(dead) == 1:
            win = 1 - dead[0]
            room["players"][win]["score"] += 1
            if room["players"][win]["score"] >= room["rounds"]:
                room["winner"] = win
        room["pause"] = now + 2
        room["bullets"] = []

# разброс прицела, задержка реакции, оружие по приоритету
BOTS = {"easy": (.28, .8, ()), "mid": (.13, .45, ("smg",)), "hard": (.05, .2, ("sniper", "rifle", "smg"))}
CELL = 25

def route(walls, me, foe):
    start = (int(me["x"] // CELL), int(me["y"] // CELL))
    goal = (int(foe["x"] // CELL), int(foe["y"] // CELL))
    came, queue = {goal: goal}, [goal]
    for x, y in queue:
        if (x, y) == start:
            break
        for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if n not in came and (n == start or not blocked(walls, n[0] * CELL + 12, n[1] * CELL + 12, R)):
                came[n] = (x, y)
                queue.append(n)
    x, y = came.get(start, start)
    return x * CELL + 12 - me["x"], y * CELL + 12 - me["y"]

def think(room):
    foe, bot = room["players"]
    if foe["uid"] == 0:
        foe, bot = bot, foe
    if room["winner"] is not None or room["pause"]:
        return
    err, delay, wishes = BOTS[room["bot"]]
    now = time.time()
    for g in wishes:  # закупка в начале раунда
        if now - room["start"] > 11 or g in bot["own"]:
            break
        if bot["money"] >= GUNS[g][0]:
            bot["money"] -= GUNS[g][0]
            bot["own"].append(g)
            bot["ammo"][g], bot["gun"], bot["reload"] = GUNS[g][3], g, 0
            break
    walls = MAPS[room["map"]]
    dx, dy = foe["x"] - bot["x"], foe["y"] - bot["y"]
    dist = math.hypot(dx, dy) or 1
    sees = visible(walls, bot, foe)
    bot["seen"] = bot.get("seen", 0) + DT if sees else 0
    if sees and dist < 330:
        side = 1 if int(now / 1.3) % 2 else -1
        mx, my = -dy / dist * side, dx / dist * side
        if dist > 200 or bot["gun"] == "shotgun":
            mx, my = mx + dx / dist, my + dy / dist
    else:
        mx, my = route(walls, bot, foe)
        k = math.hypot(mx, my) or 1
        mx, my = mx / k, my / k
    ax = ay = 0
    fire = False
    if sees:
        a = math.atan2(dy, dx) + math.sin(now * 3.7) * err
        ax, ay = math.cos(a) * 0.5, math.sin(a) * 0.5
        fire = bot["seen"] >= delay
    bot["in"] = {"v": (mx, my, ax, ay), "f": fire}

def snapshot(room, i):
    me, walls = room["players"][i], MAPS[room["map"]]
    admin = me["uid"] == ADMIN_ID
    out = {"t": "s", "code": room["code"], "admin": admin, "wh": admin and me["wh"],
           "walls": walls, "waiting": len(room["players"]) < 2, "rounds": room["rounds"]}
    if out["waiting"]:
        return out
    foe = room["players"][1 - i]
    def pub(p):
        return {**{k: p[k] for k in ("x", "y", "a", "hp", "reload", "gun")}, "ammo": p["ammo"][p["gun"]],
                "c": bool(p["in"].get("c")), "z": bool(p["in"].get("z"))}
    seen = out["wh"] or visible(walls, me, foe)
    out.update(me=pub(me), maxhp=room["hp"], offline=not foe["ws"] and foe["uid"] != 0,
               money=me["money"], own=me["own"], hits=me["hits"], buy=max(0, int(11 - time.time() + room["start"])),
               score=[me["score"], foe["score"]], foe=pub(foe) if seen else None,
               bullets=[b[:2] for b in room["bullets"]
                        if out["wh"] or b[4] == i or visible(walls, me, {"x": b[0], "y": b[1]})],
               pause=bool(room["pause"]),
               winner=None if room["winner"] is None else room["winner"] == i)
    return out

async def send(ws, data):
    try:
        await ws.send_json(data)
    except Exception:
        pass

async def run(room):
    while rooms.get(room["code"]) is room:
        online = [p for p in room["players"] if p["ws"]]
        if not online:
            break
        if room.get("bot"):
            think(room)
            step(room)
        elif len(online) == 2:
            step(room)
        await asyncio.gather(*(send(p["ws"], snapshot(room, i))
                               for i, p in enumerate(room["players"]) if p["ws"]))
        await asyncio.sleep(DT)
    room["task"] = None
    room["used"] = time.time()

def pick(value, allowed, default):
    return value if value in allowed else default

def handler(auth):
    async def handle(req, ws=None):
        ws = ws or web.WebSocketResponse(heartbeat=20, max_msg_size=4096)
        await ws.prepare(req)
        room = me = None
        try:
            user = auth(await ws.receive_json(timeout=15))
            if not user:
                await send(ws, {"t": "err", "text": "Отправь боту /start и открой игру заново"})
                return ws
            uid, name = user["id"], user.get("first_name", "Игрок")[:20]
            await send(ws, {"t": "hi"})
            async for msg in ws:
                d = msg.json()
                t = d.get("t")
                if t in ("create", "join", "resume"):
                    for c, r in list(rooms.items()):
                        if not r.get("task") and time.time() - r["used"] > 600:
                            del rooms[c]
                    if t == "create":
                        code = str(random.randint(1000, 9999))
                        while code in rooms:
                            code = str(random.randint(1000, 9999))
                        found = rooms[code] = {
                            "code": code, "players": [], "bullets": [], "winner": None, "pause": 0,
                            "rounds": pick(d.get("rounds"), (1, 3, 5, 10), 3),
                            "hp": pick(d.get("hp"), (60, 100, 200), 100),
                            "money": pick(d.get("money"), (800, 3000, 10000), 800), "chat": [],
                            "map": pick(d.get("map"), (0, 1), 0), "used": time.time()}
                        if d.get("bot") in BOTS:
                            found["bot"] = d["bot"]
                            found["players"].append(player(0, "🤖 Бот"))
                    elif t == "join":
                        found = rooms.get(str(d.get("code", "")))
                    else:
                        found = next((r for r in rooms.values() if r["winner"] is None
                                      and any(p["uid"] == uid for p in r["players"])), None)
                        if not found:
                            continue
                    p = found and next((p for p in found["players"] if p["uid"] == uid), None)
                    if found and not p and len(found["players"]) < 2:
                        p = player(uid, name)
                        found["players"].insert(0, p) if found.get("bot") else found["players"].append(p)
                        if len(found["players"]) == 2:
                            reset(found)
                    if not p:
                        await send(ws, {"t": "err", "text": "Комната не найдена или уже занята"})
                        continue
                    room, me = found, p
                    me["ws"] = ws
                    await send(ws, {"t": "chatlog", "log": room["chat"]})
                    if not room.get("task"):
                        room["task"] = asyncio.create_task(run(room))
                elif me and t == "in":
                    v = [max(-1.0, min(1.0, float(x))) for x in d["v"][:4]]
                    if len(v) == 4 and all(math.isfinite(x) for x in v):
                        me["in"] = {**{k: bool(d.get(k)) for k in "rfsczz"}, "v": v}
                        if d.get("f"):
                            me["pull"] = True  # короткий тап не теряется
                elif me and t == "chat":
                    text = str(d.get("text", "")).strip()[:100]
                    if text and time.time() - me["said"] > 0.7:
                        me["said"] = time.time()
                        item = [me["name"], text]
                        room["chat"] = room["chat"][-29:] + [item]
                        for p in room["players"]:
                            if p["ws"]:
                                await send(p["ws"], {"t": "chat", "m": item})
                elif me and t in ("buy", "swap") and "own" in me and not room["pause"]:
                    g = d.get("g")
                    if t == "swap":
                        g = me["own"][(me["own"].index(me["gun"]) + 1) % len(me["own"])]
                    elif g not in GUNS or time.time() - room["start"] > 11:
                        continue
                    elif g not in me["own"]:
                        if me["money"] < GUNS[g][0]:
                            continue
                        me["money"] -= GUNS[g][0]
                        me["own"].append(g)
                        me["ammo"][g] = GUNS[g][3]
                    if g != me["gun"]:
                        me.update(gun=g, reload=0, cool=0.3, pull=False)
                elif me and t == "wh" and uid == ADMIN_ID:
                    me["wh"] = bool(d.get("on"))
                elif me and t == "leave":
                    rooms.pop(room["code"], None)
                    for p in room["players"]:
                        if p is not me and p["ws"]:
                            await send(p["ws"], {"t": "end"})
                    room = me = None
        except (ValueError, TypeError, KeyError, AttributeError, asyncio.TimeoutError):
            pass
        finally:
            if me and me["ws"] is ws:
                me["ws"] = None
                me["in"] = IDLE
        return ws
    return handle

# Запасной канал через обычные запросы: если WebSocket у клиента не проходит
sessions = {}

class Message:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data

class Link:
    def __init__(self, hello):
        self.hello, self.inbox, self.out, self.seen = hello, asyncio.Queue(), [], time.time()

    def __bool__(self):
        return True

    async def prepare(self, req):
        pass

    async def receive_json(self, timeout=None):
        return self.hello

    async def send_json(self, data):
        if data["t"] == "s":
            self.out = [m for m in self.out if m["t"] != "s"]
        self.out = self.out[-40:] + [data]

    async def __aiter__(self):
        while time.time() - self.seen < 10:
            try:
                yield Message(await asyncio.wait_for(self.inbox.get(), 2))
            except asyncio.TimeoutError:
                pass

def poller(auth):
    handle = handler(auth)

    async def poll(req):
        try:
            body = await req.json()
            sid, msgs = str(body["sid"])[:40], list(body["msgs"])[:60]
            link = sessions.get(sid)
            if not link:
                link = sessions[sid] = Link(dict(body["hello"]))
                link.task = asyncio.create_task(handle(req, link))
                link.task.add_done_callback(lambda _: sessions.pop(sid, None))
        except (KeyError, ValueError, TypeError):
            return web.json_response({"in": []}, status=400)
        link.seen = time.time()
        for m in msgs:
            link.inbox.put_nowait(m)
        await asyncio.sleep(0.04)
        out, link.out = link.out, []
        return web.json_response({"in": out})
    return poll
