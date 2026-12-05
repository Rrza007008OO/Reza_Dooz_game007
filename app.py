import os, json, secrets, hmac
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import Application as TelegramApplication, CommandHandler, ContextTypes

rooms = {}
connections = {}
tg_app = None
webhook_secret = None

def new_board():
    return [[None for _ in range(7)] for _ in range(7)]

def public_state(room):
    return {"code": room["code"], "board": room["board"], "players": room["players"],
            "turn": room["turn"], "status": room["status"], "winner": room.get("winner"),
            "last_move": room.get("last_move")}

def four_in_a_row(board, r, c, color):
    for dr, dc in [(0,1),(1,0),(1,1),(1,-1)]:
        count = 1
        for sign in (-1,1):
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

async def telegram_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    app_url = os.getenv("APP_URL", "").rstrip("/")
    if not app_url:
        await update.message.reply_text("آدرس بازی هنوز تنظیم نشده است. کمی بعد دوباره امتحان کن.")
        return
    room = context.args[0][5:] if context.args and context.args[0].startswith("join_") else None
    url = app_url + (f"/?room={room}" if room else "")
    keyboard = [[InlineKeyboardButton("🎮 ورود به بازی دوز", web_app=WebAppInfo(url=url))]]
    await update.message.reply_text(
        "به بازی دوز ۷×۷ خوش اومدی!\nچهار مهره هم‌رنگ رو افقی، عمودی یا مورب ردیف کن و برنده شو.",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def setup_telegram_bot():
    global tg_app, webhook_secret
    token = os.getenv("BOT_TOKEN")
    app_url = os.getenv("APP_URL", "").rstrip("/")
    webhook_secret = os.getenv("WEBHOOK_SECRET")
    if not token:
        return
    if not app_url or not webhook_secret:
        raise RuntimeError("APP_URL و WEBHOOK_SECRET باید در تنظیمات سرور تعریف شوند.")
    tg_app = TelegramApplication.builder().token(token).build()
    tg_app.add_handler(CommandHandler("start", telegram_start))
    await tg_app.initialize()
    await tg_app.start()
    await tg_app.bot.set_webhook(
        url=f"{app_url}/telegram/{webhook_secret}",
        secret_token=webhook_secret,
        allowed_updates=Update.ALL_TYPES
    )

@asynccontextmanager
async def lifespan(app):
    await setup_telegram_bot()
    yield
    if tg_app:
        await tg_app.bot.delete_webhook()
        await tg_app.stop()
        await tg_app.shutdown()

app = FastAPI(title="دوز 7x7", lifespan=lifespan)

class CreateRoom(BaseModel):
    player_id: str
    name: str = "بازیکن قرمز"

class JoinRoom(BaseModel):
    player_id: str
    name: str = "بازیکن آبی"

@app.get("/")
async def home():
    with open("index.html", encoding="utf-8") as f:
        html = f.read().replace("${BOT_USERNAME}", os.getenv("BOT_USERNAME", "YOUR_BOT_USERNAME").lstrip("@"))
    return HTMLResponse(html)

@app.post("/telegram/{secret}")
async def telegram_webhook(secret: str, update_data: dict, x_telegram_bot_api_secret_token: str | None = None):
    if not webhook_secret or not hmac.compare_digest(secret, webhook_secret):
        raise HTTPException(403, "Forbidden")
    if not x_telegram_bot_api_secret_token or not hmac.compare_digest(x_telegram_bot_api_secret_token, webhook_secret):
        raise HTTPException(403, "Invalid Telegram secret")
    if tg_app:
        update = Update.de_json(update_data, tg_app.bot)
        await tg_app.process_update(update)
    return {"ok": True}

@app.get("/health")
async def health():
    return {"ok": True, "rooms": len(rooms), "telegram_bot": bool(os.getenv("BOT_TOKEN"))}

@app.post("/api/rooms")
async def create_room(data: CreateRoom):
    code = secrets.token_hex(3).upper()
    room = {"code":code, "board":new_board(),
            "players":[{"id":data.player_id,"name":data.name[:32],"color":"R"},None],
            "turn":"R","status":"waiting","winner":None,"last_move":None}
    rooms[code] = room
    return public_state(room)

@app.post("/api/rooms/{code}/join")
async def join_room(code: str, data: JoinRoom):
    code = code.upper()
    room = rooms.get(code)
    if not room:
        raise HTTPException(404, "اتاق پیدا نشد یا منقضی شده است.")
    if room["players"][0]["id"] == data.player_id:
        return public_state(room)
    if room["players"][1] and room["players"][1]["id"] != data.player_id:
        raise HTTPException(409, "این اتاق دو بازیکن دارد.")
    if room["status"] == "finished":
        raise HTTPException(409, "این بازی تمام شده است.")
    if not room["players"][1]:
        room["players"][1] = {"id":data.player_id,"name":data.name[:32],"color":"B"}
        room["status"] = "playing"
        await broadcast(code)
    return public_state(room)

@app.post("/api/rooms/{code}/move")
async def move(code: str, data: dict):
    code = code.upper()
    room = rooms.get(code)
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
    room["last_move"] = {"row":row,"col":col}
    if four_in_a_row(room["board"],row,col,color):
        room["status"], room["winner"] = "finished", color
    elif all(room["board"][r][c] is not None for r in range(7) for c in range(7)):
        room["status"], room["winner"] = "finished", "draw"
    else:
        room["turn"] = "B" if color == "R" else "R"
    await broadcast(code)
    return public_state(room)

@app.post("/api/rooms/{code}/rematch")
async def rematch(code: str, data: dict):
    code = code.upper()
    room = rooms.get(code)
    if not room:
        raise HTTPException(404, "اتاق پیدا نشد.")
    pid = str(data.get("player_id",""))
    if not any(p and p["id"] == pid for p in room["players"]):
        raise HTTPException(403, "شما عضو این بازی نیستید.")
    if not room["players"][1]:
        raise HTTPException(409, "بازیکن دوم هنوز وارد نشده است.")
    room["board"], room["turn"], room["status"] = new_board(), "R", "playing"
    room["winner"], room["last_move"] = None, None
    await broadcast(code)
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
