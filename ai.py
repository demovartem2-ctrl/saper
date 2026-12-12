import random, time
import chess

VAL = {1: 100, 2: 320, 3: 330, 4: 500, 5: 900, 6: 0}
LEVELS = {"easy": (1, 1.0), "mid": (2, 2.0), "hard": (4, 4.0)}  # глубина, секунды

class Timeout(Exception):
    pass

def score(b):
    total = 0
    for sq, p in b.piece_map().items():
        x, y = sq % 8, sq // 8
        center = 7 - abs(2 * x - 7) // 2 - abs(2 * y - 7) // 2
        if p.piece_type == chess.PAWN:
            bonus = (y - 1 if p.color else 6 - y) * 8 + center * 2
        elif p.piece_type == chess.KING:
            bonus = -center * 6 if len(b.piece_map()) > 12 else center * 8
        else:
            bonus = center * 6
        total += (VAL[p.piece_type] + bonus) * (1 if p.color else -1)
    return total if b.turn else -total

def order(b, moves):
    return sorted(moves, key=lambda m: -(10 * VAL[b.piece_type_at(m.to_square) or 6]
                  - VAL[b.piece_type_at(m.from_square)] / 10 if b.is_capture(m) else 0) - (900 if m.promotion else 0))

def search(b, depth, a, beta, ply, end):
    if time.time() > end:
        raise Timeout
    if b.is_checkmate():
        return -100000 + ply
    if b.is_stalemate() or b.is_insufficient_material() or b.is_repetition(3) or b.is_fifty_moves():
        return 0
    moves = list(b.legal_moves)
    if depth <= 0:  # досчитываем взятия
        best = score(b)
        if best >= beta or depth <= -4:
            return best
        a = max(a, best)
        moves = [m for m in moves if b.is_capture(m)]
    else:
        best = -10**9
    for m in order(b, moves):
        b.push(m)
        v = -search(b, depth - 1, -beta, -a, ply + 1, end)
        b.pop()
        best, a = max(best, v), max(a, v)
        if a >= beta:
            break
    return best

def best_move(board, level):
    depth, seconds = LEVELS[level]
    moves = list(board.legal_moves)
    random.shuffle(moves)
    if level == "easy" and random.random() < 0.35:
        return moves[0]
    best, end = order(board, moves)[0], time.time() + seconds
    try:
        for d in range(1, depth + 1):
            b, top, pick = board.copy(), -10**9, best
            for m in sorted(order(b, moves), key=lambda m: m != best):
                b.push(m)
                v = -search(b, d - 1, -10**9, -top, 1, end)
                b.pop()
                if v > top:
                    top, pick = v, m
            best = pick
    except Timeout:
        pass
    return best
