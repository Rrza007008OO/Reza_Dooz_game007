import os, json, hmac, hashlib, time, secrets, asyncio
from urllib.parse import parse_qsl
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI(title="دوز 7x7")


rooms = {}
connections = {}

class CreateRoom(BaseModel):
    player_id: str
    name: str = "بازیکن قرمز"

class JoinRoom(BaseModel):
    player_id: str
    name: str = "بازیکن آبی"

def new_board():
    return [[None for _ in range(7)] for _ in range(7)]

def public_state(room):
    return {
        "code": room["code"],
        "board": room["board"],
        "players": room["players"],
        "turn": room["turn"],
        "status": room["status"],
        "winner": room.get("winner"),
        "last_move": room.get("last_move"),
    }

def four_in_a_row(board, r, c, color):
    directions = [(0,1),(1,0),(1,1),(1,-1)]
    for dr, dc in directions:
        count = 1
        for sign in (-1, 1):
            rr, cc = r + sign*dr, c + sign*dc
            while 0 <= rr < 7 and 0 <= cc < 7 and board[rr][cc] == color:
                count += 1
                rr += sign*dr
                cc += sign*dc
        if count >= 4:
            return True
    return False

async def broadcast(code):
    room = rooms.get(code)
    if not room:
        return
    msg = json.dumps({"type":"state", "state":public_state(room)}, ensure_ascii=False)
    for ws in list(connections.get(code, [])):
        try:
            await ws.send_text(msg)
        except Exception:
            pass

@app.get("/")
async def home():
    from fastapi.responses import HTMLResponse
    with open("index.html", encoding="utf-8") as f:
        html = f.read().replace("${BOT_USERNAME}", os.getenv("BOT_USERNAME", "YOUR_BOT_USERNAME").lstrip("@"))
    return HTMLResponse(html)

@app.get("/health")
async def health():
    return {"ok": True, "rooms": len(rooms)}

@app.post("/api/rooms")
async def create_room(data: CreateRoom):
    code = secrets.token_hex(3).upper()
    room = {
        "code": code, "board": new_board(),
        "players": [{"id":data.player_id, "name":data.name[:32], "color":"R"}, None],
        "turn": "R", "status":"waiting", "winner":None, "last_move":None
    }
    rooms[code] = room
    return public_state(room)

@app.post("/api/rooms/{code}/join")
async def join_room(code: str, data: JoinRoom):
    room = rooms.get(code.upper())
    if not room:
        raise HTTPException(404, "اتاق پیدا نشد یا منقضی شده است.")
    if room["players"][0]["id"] == data.player_id:
        return public_state(room)
    if room["players"][1] and room["players"][1]["id"] != data.player_id:
        raise HTTPException(409, "این اتاق دو بازیکن دارد.")
    if room["status"] == "finished":
        raise HTTPException(409, "این بازی تمام شده است.")
    if not room["players"][1]:
        room["players"][1] = {"id":data.player_id, "name":data.name[:32], "color":"B"}
        room["status"] = "playing"
    return public_state(room)

@app.post("/api/rooms/{code}/move")
async def move(code: str, data: dict):
    room = rooms.get(code.upper())
    if not room:
        raise HTTPException(404, "اتاق پیدا نشد.")
    if room["status"] != "playing":
        raise HTTPException(409, "بازی هنوز آماده نیست یا تمام شده است.")
    player_id = str(data.get("player_id",""))
    col = data.get("col")
    if not isinstance(col, int) or not 0 <= col < 7:
        raise HTTPException(400, "ستون نامعتبر است.")
    player = next((p for p in room["players"] if p and p["id"] == player_id), None)
    if not player:
        raise HTTPException(403, "شما عضو این بازی نیستید.")
    color = player["color"]
    if room["turn"] != color:
        raise HTTPException(409, "نوبت شما نیست.")
    row = next((r for r in range(6,-1,-1) if room["board"][r][col] is None), None)
    if row is None:
        raise HTTPException(409, "این ستون پر است.")
    room["board"][row][col] = color
    room["last_move"] = {"row":row, "col":col}
    if four_in_a_row(room["board"], row, col, color):
        room["status"] = "finished"
        room["winner"] = color
    elif all(room["board"][r][c] is not None for r in range(7) for c in range(7)):
        room["status"] = "finished"
        room["winner"] = "draw"
    else:
        room["turn"] = "B" if color == "R" else "R"
    await broadcast(code.upper())
    return public_state(room)

@app.post("/api/rooms/{code}/rematch")
async def rematch(code: str, data: dict):
    room = rooms.get(code.upper())
    if not room:
        raise HTTPException(404, "اتاق پیدا نشد.")
    pid = str(data.get("player_id",""))
    if not any(p and p["id"] == pid for p in room["players"]):
        raise HTTPException(403, "شما عضو این بازی نیستید.")
    room["board"] = new_board()
    room["turn"] = "R"
    room["status"] = "playing" if room["players"][1] else "waiting"
    room["winner"] = None
    room["last_move"] = None
    await broadcast(code.upper())
    return public_state(room)

@app.websocket("/ws/{code}")
async def websocket_endpoint(ws: WebSocket, code: str):
    await ws.accept()
    code = code.upper()
    connections.setdefault(code, []).append(ws)
    if code in rooms:
        await ws.send_text(json.dumps({"type":"state","state":public_state(rooms[code])}, ensure_ascii=False))
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        if ws in connections.get(code, []):
            connections[code].remove(ws)
