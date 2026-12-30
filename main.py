import os
import psycopg2
import httpx
from datetime import datetime
from fastapi import FastAPI, Request, UploadFile, File
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from dotenv import load_dotenv

load_dotenv()

CLIENT_ID = os.getenv("CLIENT_ID")
CLIENT_SECRET = os.getenv("CLIENT_SECRET")
GUILD_ID = os.getenv("GUILD_ID")
REDIRECT_URI = os.getenv("REDIRECT_URI", "https://pulse-site-3gx3.onrender.com/auth/callback")
DATABASE_URL = os.getenv("DATABASE_URL")
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")

app = FastAPI()

def db():
    return psycopg2.connect(DATABASE_URL, sslmode="require")

def ensure_schema():
    c = db(); cur = c.cursor()
    for sql in [
        "ALTER TABLE moderator_stats ADD COLUMN IF NOT EXISTS note TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_comment TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_avatar TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_banner TEXT DEFAULT ''",
    ]:
        try:
            cur.execute(sql)
        except Exception as e:
            print("schema:", e); c.rollback()
    c.commit(); cur.close(); c.close()

# ---------- AUTH ----------
@app.get("/auth/login")
async def login():
    return RedirectResponse(
        f"https://discord.com/api/oauth2/authorize?client_id={CLIENT_ID}"
        f"&redirect_uri={REDIRECT_URI}&response_type=code&scope=identify%20guilds%20guilds.members.read"
    )

@app.get("/auth/callback")
async def callback(request: Request, code: str = None):
    if not code:
        return HTMLResponse("No code", status_code=400)
    data = {
        "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
    }
    async with httpx.AsyncClient() as client:
        token = (await client.post("https://discord.com/api/oauth2/token", data=data)).json()
        access = token.get("access_token")
        if not access:
            return HTMLResponse(f"Token error: {token}", status_code=400)
        headers = {"Authorization": f"Bearer {access}"}
        user = (await client.get("https://discord.com/api/users/@me", headers=headers)).json()
    resp = RedirectResponse("/")
    resp.set_cookie("discord_user", user["id"], httponly=True, samesite="lax")
    return resp

@app.post("/auth/code")
async def auth_code(request: Request):
    body = await request.json()
    code = (body.get("code") or "").strip().upper()
    if not code:
        return JSONResponse({"ok": False, "error": "Введите код"})
    c = db(); cur = c.cursor()
    cur.execute("SELECT user_id, expires_at FROM login_codes WHERE code = %s", (code,))
    row = cur.fetchone()
    if not row:
        cur.close(); c.close()
        return JSONResponse({"ok": False, "error": "Код не найден"})
    user_id, expires_at = row
    if datetime.fromisoformat(expires_at) < datetime.now():
        cur.execute("DELETE FROM login_codes WHERE code = %s", (code,))
        c.commit(); cur.close(); c.close()
        return JSONResponse({"ok": False, "error": "Код истёк"})
    cur.execute("DELETE FROM login_codes WHERE code = %s", (code,))
    c.commit(); cur.close(); c.close()
    resp = JSONResponse({"ok": True})
    resp.set_cookie("discord_user", user_id, httponly=True, samesite="lax")
    return resp

# ---------- API ----------
@app.get("/api/session")
async def session(request: Request):
    uid = request.cookies.get("discord_user")
    return {"logged_in": bool(uid), "user_id": uid}

@app.get("/api/stats")
async def stats():
    c = db(); cur = c.cursor()
    cur.execute("SELECT COUNT(*) FROM punishments"); p = cur.fetchone()[0]
    cur.execute("SELECT COALESCE(SUM(warnings),0) FROM users"); w = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM moderators"); m = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM users"); u = cur.fetchone()[0]
    cur.close(); c.close()
    return {"punishments": p, "warns": w, "moderators": m, "users": u}

@app.get("/api/punishments")
async def punishments(limit: int = 100):
    c = db(); cur = c.cursor()
    cur.execute("SELECT id,user_id,moderator_id,rule,reason,action,created_at FROM punishments ORDER BY id DESC LIMIT %s", (limit,))
    r = cur.fetchall(); cur.close(); c.close()
    return [{"id":x[0],"user_id":x[1],"moderator_id":x[2],"rule":x[3],"reason":x[4],"action":x[5],"created_at":x[6]} for x in r]

@app.get("/api/moderators")
async def moderators():
    c = db(); cur = c.cursor()
    cur.execute("SELECT user_id,role,added_by,added_at,status,fired_at,fired_reason,points,reprimands,mod_warnings FROM moderators")
    r = cur.fetchall(); cur.close(); c.close()
    return [{"user_id":x[0],"role":x[1],"added_by":x[2],"added_at":x[3],"status":x[4],"fired_at":x[5],"fired_reason":x[6],"points":x[7],"reprimands":x[8],"mod_warnings":x[9]} for x in r]

@app.get("/api/me/{user_id}")
async def me(user_id: str):
    if not DISCORD_TOKEN:
        return {"id": user_id, "username": f"user_{user_id}", "avatar": "https://cdn.discordapp.com/embed/avatars/0.png"}
    async with httpx.AsyncClient() as cl:
        r = await cl.get(f"https://discord.com/api/users/{user_id}", headers={"Authorization": f"Bot {DISCORD_TOKEN}"})
        if r.status_code != 200:
            return {"id": user_id, "username": f"user_{user_id}", "avatar": "https://cdn.discordapp.com/embed/avatars/0.png"}
        u = r.json()
        av = f"https://cdn.discordapp.com/avatars/{u['id']}/{u['avatar']}.png" if u.get("avatar") else "https://cdn.discordapp.com/embed/avatars/0.png"
        return {"id": u["id"], "username": u.get("global_name") or u.get("username") or f"user_{u['id']}", "avatar": av}

@app.get("/api/moderator/{user_id}")
async def moderator_detail(user_id: str):
    c = db(); cur = c.cursor()
    cur.execute("SELECT user_id,role,added_by,added_at,status,fired_at,fired_reason,points,reprimands,mod_warnings FROM moderators WHERE user_id=%s", (user_id,))
    m = cur.fetchone()
    cur.execute(
        "SELECT role,promoted_at,last_promotion,total_punishments,warns_given,"
        "mutes_given,bans_given,nick_resets,last_punishment_at,note "
        "FROM moderator_stats WHERE user_id=%s", (user_id,)
    )
    s = cur.fetchone()
    cur.execute("SELECT id,user_id,moderator_id,rule,reason,action,created_at FROM punishments WHERE moderator_id=%s ORDER BY id DESC LIMIT 50", (user_id,))
    puns = cur.fetchall()
    cur.close(); c.close()
    if not m and not s:
        return {"error": "not found"}
    return {
        "user_id": user_id,
        "role": s[0] if s and s[0] else (m[1] if m else "—"),
        "added_at": m[3] if m else None,
        "added_by": m[2] if m else None,
        "promoted_at": s[1] if s else None,
        "last_promotion": s[2] if s else None,
        "total_punishments": s[3] if s else 0,
        "warns_given": s[4] if s else 0,
        "mutes_given": s[5] if s else 0,
        "bans_given": s[6] if s else 0,
        "nick_resets": s[7] if s else 0,
        "last_punishment_at": s[8] if s else None,
        "note": s[9] if s and len(s) > 9 else "",
        "status": m[4] if m else None,
        "fired_at": m[5] if m else None,
        "fired_reason": m[6] if m else None,
        "points": m[7] if m else 0,
        "reprimands": m[8] if m else 0,
        "mod_warnings": m[9] if m else 0,
        "punishments": [{"id":p[0],"user_id":p[1],"moderator_id":p[2],"rule":p[3],"reason":p[4],"action":p[5],"created_at":p[6]} for p in puns],
    }

@app.get("/api/mod_events/{user_id}")
async def mod_events(user_id: str):
    c = db(); cur = c.cursor()
    cur.execute("SELECT event_type, description, created_at FROM mod_events WHERE user_id=%s ORDER BY id DESC LIMIT 50", (user_id,))
    r = cur.fetchall(); cur.close(); c.close()
    return [{"event_type":x[0],"description":x[1],"created_at":x[2]} for x in r]

@app.get("/api/mod_punishments/{user_id}")
async def mod_punishments(user_id: str):
    c = db(); cur = c.cursor()
    cur.execute("SELECT moderator_id, kind, reason, created_at FROM mod_punishments WHERE user_id=%s ORDER BY id DESC", (user_id,))
    r = cur.fetchall(); cur.close(); c.close()
    return [{"moderator_id":x[0],"kind":x[1],"reason":x[2],"created_at":x[3]} for x in r]

@app.get("/api/inactive")
async def inactive_list():
    c = db(); cur = c.cursor()
    cur.execute("SELECT id, user_id, start_date, end_date, duration, status, created_at FROM inactive_requests ORDER BY id DESC")
    r = cur.fetchall(); cur.close(); c.close()
    return [{"id":x[0],"user_id":x[1],"start_date":x[2],"end_date":x[3],"duration":x[4],"status":x[5],"created_at":x[6]} for x in r]

@app.get("/api/mod_shop")
async def mod_shop():
    return {
        "items": [
            {"name": "Снятие выговора", "price": 100},
            {"name": "Снятие предупреждения", "price": 50},
            {"name": "VIP Пользователь 30 дней", "price": 150},
            {"name": "VIP Пользователь 60 дней", "price": 250},
            {"name": "VIP Пользователь 90 дней", "price": 350},
            {"name": "VIP Пользователь навсегда", "price": 700},
        ]
    }

@app.get("/api/sessions/{user_id}")
async def sessions_list(user_id: str):
    c = db(); cur = c.cursor()
    cur.execute("SELECT id, device, ip, created_at FROM mod_sessions WHERE user_id=%s ORDER BY id DESC", (user_id,))
    r = cur.fetchall(); cur.close(); c.close()
    return [{"id":x[0],"device":x[1],"ip":x[2],"created_at":x[3]} for x in r]

@app.get("/api/user/{user_id}")
async def user(user_id: str):
    c = db(); cur = c.cursor()
    cur.execute(
        "SELECT user_id,coins,gold,energy,streak,xp,level,messages_count,warnings,married_to,family_id,"
        "profile_comment,profile_avatar,profile_banner FROM users WHERE user_id=%s", (user_id,)
    )
    r = cur.fetchone()
    if not r:
        cur.close(); c.close()
        return {"user_id": user_id, "coins": 0, "gold": 0, "energy": 0, "streak": 0, "xp": 0,
                "level": 0, "messages_count": 0, "warnings": 0, "married_to": None, "family_id": None,
                "profile_comment": "", "profile_avatar": "", "profile_banner": "", "family_name": None}
    family_name = None
    if r[10]:
        cur.execute("SELECT name FROM families WHERE id=%s", (r[10],))
        f = cur.fetchone()
        if f: family_name = f[0]
    cur.close(); c.close()
    return {"user_id": r[0], "coins": r[1], "gold": r[2], "energy": r[3], "streak": r[4], "xp": r[5],
            "level": r[6], "messages_count": r[7], "warnings": r[8], "married_to": r[9], "family_id": r[10],
            "profile_comment": r[11] or "", "profile_avatar": r[12] or "", "profile_banner": r[13] or "",
            "family_name": family_name}

@app.post("/api/profile/update")
async def profile_update(request: Request):
    body = await request.json()
    uid = body.get("user_id")
    comment = body.get("comment", "")
    avatar = body.get("avatar", "")
    banner = body.get("banner", "")
    c = db(); cur = c.cursor()
    cur.execute("INSERT INTO users (user_id) VALUES (%s) ON CONFLICT DO NOTHING", (uid,))
    cur.execute("UPDATE users SET profile_comment=%s, profile_avatar=%s, profile_banner=%s WHERE user_id=%s",
                (comment, avatar, banner, uid))
    c.commit(); cur.close(); c.close()
    return {"ok": True}

@app.post("/api/moderator/{user_id}/update")
async def update_moderator(user_id: str, request: Request):
    body = await request.json()
    role = body.get("role")
    note = body.get("note", "")
    promoted_at = body.get("promoted_at")
    last_promotion = body.get("last_promotion")
    total = body.get("total_punishments")
    warns = body.get("warns_given")
    mutes = body.get("mutes_given")
    bans = body.get("bans_given")
    nicks = body.get("nick_resets")
    c = db(); cur = c.cursor()
    now = datetime.now().isoformat()
    cur.execute(
        "INSERT INTO moderators (user_id, role, added_by, added_at) VALUES (%s,%s,%s,%s) "
        "ON CONFLICT (user_id) DO UPDATE SET role=EXCLUDED.role, added_at=EXCLUDED.added_at",
        (user_id, role, body.get("added_by", ""), promoted_at or now)
    )
    cur.execute(
        "UPDATE moderator_stats SET role=%s, promoted_at=%s, last_promotion=%s, note=%s, "
        "total_punishments=%s, warns_given=%s, mutes_given=%s, bans_given=%s, nick_resets=%s "
        "WHERE user_id=%s",
        (role, promoted_at, last_promotion, note, total, warns, mutes, bans, nicks, user_id)
    )
    c.commit(); cur.close(); c.close()
    return {"ok": True}

@app.get("/api/search/{q}")
async def search(q: str):
    c = db(); cur = c.cursor()
    if q.isdigit():
        cur.close(); c.close()
        return {"results": [{"user_id": q}]}
    cur.execute("SELECT user_id FROM users")
    ids = [x[0] for x in cur.fetchall()]
    cur.close(); c.close()
    results = []
    async with httpx.AsyncClient() as cl:
        for uid in ids[:200]:
            r = await cl.get(f"https://discord.com/api/users/{uid}", headers={"Authorization": f"Bot {DISCORD_TOKEN}"})
            if r.status_code != 200:
                continue
            u = r.json()
            name = (u.get("global_name") or u.get("username") or "").lower()
            if q.lower() in name:
                results.append({"user_id": uid, "username": u.get("global_name") or u.get("username"),
                                "avatar": f"https://cdn.discordapp.com/avatars/{u['id']}/{u['avatar']}.png" if u.get("avatar") else "https://cdn.discordapp.com/embed/avatars/0.png"})
    return {"results": results[:20]}

@app.get("/api/audit")
async def audit(limit: int = 50):
    if not DISCORD_TOKEN:
        return {"entries": []}
    async with httpx.AsyncClient() as cl:
        r = await cl.get(
            f"https://discord.com/api/guilds/{GUILD_ID}/audit-logs?limit={limit}",
            headers={"Authorization": f"Bot {DISCORD_TOKEN}"}
        )
        if r.status_code != 200:
            return {"entries": [], "error": r.text}
        data = r.json()
    users = data.get("users", [])
    user_map = {u["id"]: u for u in users}
    entries = []
    for e in data.get("audit_log_entries", []):
        uid = e.get("user_id")
        u = user_map.get(uid, {})
        entries.append({
            "id": e.get("id"),
            "action_type": e.get("action_type"),
            "user_id": uid,
            "username": u.get("username") or u.get("global_name") or f"user_{uid}",
            "avatar": f"https://cdn.discordapp.com/avatars/{uid}/{u['avatar']}.png" if u.get("avatar") else "https://cdn.discordapp.com/embed/avatars/0.png",
            "target_id": (e.get("options") or {}).get("id"),
            "reason": e.get("reason"),
        })
    return {"entries": entries}

@app.get("/", response_class=HTMLResponse)
async def index():
    with open("index.html", "r", encoding="utf-8") as f:
        return f.read()

@app.get("/", response_class=HTMLResponse)
async def index():
    with open("index.html", "r", encoding="utf-8") as f:
        return f.read()

@app.post("/api/mod_shop/buy")
async def mod_shop_buy(request: Request):
    body = await request.json()
    uid = body.get("user_id")
    item = body.get("item")
    prices = {
        "Снятие выговора": 100,
        "Снятие предупреждения": 50,
        "VIP Пользователь 30 дней": 150,
        "VIP Пользователь 60 дней": 250,
        "VIP Пользователь 90 дней": 350,
        "VIP Пользователь навсегда": 700,
    }
    price = prices.get(item)
    if not price:
        return {"ok": False, "error": "Товар не найден"}
    c = db(); cur = c.cursor()
    cur.execute("SELECT points FROM moderators WHERE user_id=%s", (uid,))
    row = cur.fetchone()
    if not row or (row[0] or 0) < price:
        cur.close(); c.close()
        return {"ok": False, "error": "Недостаточно баллов"}
    cur.execute("UPDATE moderators SET points = points - %s WHERE user_id=%s", (price, uid))
    cur.execute("INSERT INTO mod_shop_purchases (user_id, item, price, created_at) VALUES (%s,%s,%s,%s)",
                (uid, item, price, datetime.now().isoformat()))
    if item == "Снятие выговора":
        cur.execute("UPDATE moderators SET reprimands = GREATEST(reprimands - 1, 0) WHERE user_id=%s", (uid,))
    elif item == "Снятие предупреждения":
        cur.execute("UPDATE moderators SET mod_warnings = GREATEST(mod_warnings - 1, 0) WHERE user_id=%s", (uid,))
    c.commit(); cur.close(); c.close()
    return {"ok": True}

ensure_schema()
