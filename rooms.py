import asyncio, logging, random, time
import chess
import ai

rooms, current = {}, {}

class Oops(Exception):
    pass

def view(code, uid):
    r = rooms[code]
    b, color = r["board"], r["players"].index(uid)  # 0 белые, 1 чёрные
    turn = 0 if b.turn else 1
    over = r["over"]
    if not over and len(r["players"]) == 2:
        o = b.outcome()
        if o:
            over = {"winner": None if o.winner is None else int(not o.winner),
                    "why": "Мат" if o.winner is not None else "Ничья"}
        elif b.is_repetition(3) or b.is_fifty_moves():
            over = {"winner": None, "why": "Ничья"}
        r["over"] = over
    playing = len(r["players"]) == 2 and not over
    return {"code": code, "v": r["v"], "fen": b.board_fen(), "you": color, "turn": turn,
            "names": r["names"], "over": over, "waiting": len(r["players"]) < 2,
            "check": b.is_check(), "last": b.peek().uci() if b.move_stack else "",
            "legal": [m.uci() for m in b.legal_moves] if playing and turn == color else []}

def think(code):
    r = rooms.get(code)
    if not r or not r.get("level") or r["over"] or r.get("thinking"):
        return
    b = r["board"]
    if r["players"][0 if b.turn else 1] != 0 or b.is_game_over():
        return
    r["thinking"] = True

    def done(task):
        r["thinking"] = False
        try:
            move = task.result()
        except Exception:
            logging.exception("Ошибка бота")
            return
        if not r["over"]:
            b.push(move)
            r["v"] += 1

    task = asyncio.get_running_loop().run_in_executor(None, ai.best_move, b.copy(), r["level"])
    task.add_done_callback(done)

def handle(uid, name, act, body):
    now = time.time()
    for k in [k for k, r in rooms.items() if now - r["used"] > 86400]:
        del rooms[k]
    if act == "chess_create":
        code = str(random.randint(100000, 999999))
        while code in rooms:
            code = str(random.randint(100000, 999999))
        first = random.random() < 0.5
        rooms[code] = {"board": chess.Board(), "players": [uid], "names": [name], "over": None,
                       "v": 0, "used": now, "swap": first}
        level = body.get("level")
        if level in ai.LEVELS:
            r = rooms[code]
            r["level"] = level
            r["players"], r["names"] = [uid, 0], [name, "🤖 Бот"]
            if first:
                r["players"].reverse()
                r["names"].reverse()
        current[uid] = code
    elif act == "chess_join":
        code = str(body.get("code", "")).strip()
        r = rooms.get(code)
        if not r:
            raise Oops("Комната не найдена, проверь код")
        if uid not in r["players"]:
            if len(r["players"]) == 2 or r["over"]:
                raise Oops("В этой комнате уже играют")
            r["players"].append(uid)
            r["names"].append(name)
            if r["swap"]:  # случайный цвет создателя
                r["players"].reverse()
                r["names"].reverse()
            r["v"] += 1
        current[uid] = code
    else:
        code = body.get("code") or current.get(uid)
        r = rooms.get(code)
        if not r or uid not in r["players"]:
            current.pop(uid, None)
            return {"room": None}
        if act == "chess_move" and len(r["players"]) == 2 and not r["over"]:
            b, move = r["board"], chess.Move.from_uci(body["move"])
            if r["players"].index(uid) == (0 if b.turn else 1) and move in b.legal_moves:
                b.push(move)
                r["v"] += 1
        elif act == "chess_leave":
            current.pop(uid, None)
            if len(r["players"]) < 2:
                del rooms[code]
            elif not r["over"]:
                r["over"] = {"winner": 1 - r["players"].index(uid), "why": "Соперник сдался"}
                r["v"] += 1
            return {"room": None}
    rooms[code]["used"] = now
    result = view(code, uid)
    think(code)
    return {"room": result}
