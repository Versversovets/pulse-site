import os
import psycopg2
import httpx
from datetime import datetime
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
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
    conn = psycopg2.connect(DATABASE_URL, sslmode="require")
    return conn

# ---------- AUTH ----------
@app.get("/auth/login")
async def login():
    url = (
        f"https://discord.com/api/oauth2/authorize"
        f"?client_id={CLIENT_ID}"
        f"&redirect_uri={REDIRECT_URI}"
        f"&response_type=code"
        f"&scope=identify%20guilds%20guilds.members.read"
    )
    return RedirectResponse(url)

@app.get("/auth/callback")
async def callback(request: Request, code: str = None):
    if not code:
        return HTMLResponse("No code", status_code=400)
    data = {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
    }
    async with httpx.AsyncClient() as client:
        r = await client.post("https://discord.com/api/oauth2/token", data=data)
        token = r.json()
        access_token = token.get("access_token")
        if not access_token:
            return HTMLResponse(f"Token error: {token}", status_code=400)
        headers = {"Authorization": f"Bearer {access_token}"}
        user = (await client.get("https://discord.com/api/users/@me", headers=headers)).json()
        member = (await client.get(
            f"https://discord.com/api/users/@me/guilds/{GUILD_ID}/member", headers=headers
        )).json()

    roles = member.get("roles", [])
    allowed = [
        "1581720242755862630", "1581720244081401978", "1581720240683880518",
        "1581720238553174107", "1581720235743121509", "1582871733902516234"
    ]
    if not any(r in allowed for r in roles):
        return HTMLResponse("Нет доступа. Нужна роль модератора/админа.", status_code=403)

    resp = RedirectResponse("/")
    resp.set_cookie("discord_user", user.get("id", ""))
    resp.set_cookie("discord_name", user.get("username", ""))
    return resp

# ---------- API ----------
@app.get("/api/stats")
async def stats():
    conn = db(); cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM punishments"); punishments = cur.fetchone()[0]
    cur.execute("SELECT COALESCE(SUM(warnings), 0) FROM users"); warns = cur.fetchone()[0] or 0
    cur.execute("SELECT COUNT(*) FROM moderators"); moderators = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM users"); users = cur.fetchone()[0]
    cur.close(); conn.close()
    return {"punishments": punishments, "warns": warns, "moderators": moderators, "users": users}

@app.get("/api/punishments")
async def punishments(limit: int = 100):
    conn = db(); cur = conn.cursor()
    cur.execute("SELECT id, user_id, moderator_id, rule, reason, action, created_at FROM punishments ORDER BY id DESC LIMIT %s", (limit,))
    rows = cur.fetchall(); cur.close(); conn.close()
    return [{"id": r[0], "user_id": r[1], "moderator_id": r[2], "rule": r[3], "reason": r[4], "action": r[5], "created_at": r[6]} for r in rows]

@app.get("/api/moderators")
async def moderators():
    conn = db(); cur = conn.cursor()
    cur.execute("SELECT user_id, role, added_by, added_at FROM moderators")
    rows = cur.fetchall(); cur.close(); conn.close()
    return [{"user_id": r[0], "role": r[1], "added_by": r[2], "added_at": r[3]} for r in rows]

@app.get("/api/moderator-stats")
async def moderator_stats():
    conn = db(); cur = conn.cursor()
    cur.execute("SELECT user_id, role, promoted_at, last_promotion, total_punishments, warns_given, mutes_given, bans_given, nick_resets, last_punishment_at FROM moderator_stats ORDER BY total_punishments DESC")
    rows = cur.fetchall(); cur.close(); conn.close()
    return [{"user_id": r[0], "role": r[1], "promoted_at": r[2], "last_promotion": r[3], "total_punishments": r[4], "warns_given": r[5], "mutes_given": r[6], "bans_given": r[7], "nick_resets": r[8], "last_punishment_at": r[9]} for r in rows]

@app.get("/api/moderator/{user_id}")
async def moderator_detail(user_id: str):
    conn = db(); cur = conn.cursor()
    cur.execute("SELECT user_id, role, added_by, added_at FROM moderators WHERE user_id = %s", (user_id,))
    m = cur.fetchone()
    cur.execute("SELECT role, promoted_at, last_promotion, total_punishments, warns_given, mutes_given, bans_given, nick_resets, last_punishment_at FROM moderator_stats WHERE user_id = %s", (user_id,))
    s = cur.fetchone()
    cur.execute("SELECT id, user_id, moderator_id, rule, reason, action, created_at FROM punishments WHERE moderator_id = %s ORDER BY id DESC LIMIT 50", (user_id,))
    puns = cur.fetchall()
    cur.close(); conn.close()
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
        "punishments": [{"id": p[0], "user_id": p[1], "moderator_id": p[2], "rule": p[3], "reason": p[4], "action": p[5], "created_at": p[6]} for p in puns],
    }

@app.post("/api/moderator/{user_id}/role")
async def set_moderator_role(user_id: str, request: Request):
    body = await request.json()
    role = body.get("role")
    conn = db(); cur = conn.cursor()
    now = datetime.now().isoformat()
    cur.execute(
        "INSERT INTO moderators (user_id, role, added_by, added_at) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (user_id) DO UPDATE SET role = EXCLUDED.role, added_by = EXCLUDED.added_by, added_at = EXCLUDED.added_at",
        (user_id, role, body.get("added_by", ""), now)
    )
    cur.execute("UPDATE moderator_stats SET role = %s, last_promotion = %s WHERE user_id = %s", (role, now, user_id))
    conn.commit(); cur.close(); conn.close()
    return {"ok": True}

@app.get("/api/user/{user_id}")
async def user(user_id: str):
    conn = db(); cur = conn.cursor()
    cur.execute("SELECT user_id, coins, gold, energy, streak, xp, level, messages_count, warnings, married_to, family_id FROM users WHERE user_id = %s", (user_id,))
    r = cur.fetchone(); cur.close(); conn.close()
    if not r:
        return {"error": "not found"}
    return {"user_id": r[0], "coins": r[1], "gold": r[2], "energy": r[3], "streak": r[4], "xp": r[5], "level": r[6], "messages_count": r[7], "warnings": r[8], "married_to": r[9], "family_id": r[10]}

@app.get("/api/me/{user_id}")
async def me(user_id: str):
    if not DISCORD_TOKEN:
        return {"id": user_id, "username": f"user_{user_id}", "avatar": "https://cdn.discordapp.com/embed/avatars/0.png"}
    async with httpx.AsyncClient() as client:
        r = await client.get(f"https://discord.com/api/users/{user_id}", headers={"Authorization": f"Bot {DISCORD_TOKEN}"})
        if r.status_code != 200:
            return {"id": user_id, "username": f"user_{user_id}", "avatar": "https://cdn.discordapp.com/embed/avatars/0.png"}
        u = r.json()
        av = f"https://cdn.discordapp.com/avatars/{u['id']}/{u['avatar']}.png" if u.get("avatar") else "https://cdn.discordapp.com/embed/avatars/0.png"
        return {"id": u["id"], "username": u.get("global_name") or u.get("username") or f"user_{u['id']}", "avatar": av}

@app.get("/api/audit")
async def audit(limit: int = 100):
    conn = db(); cur = conn.cursor()
    cur.execute("SELECT id, user_id, moderator_id, rule, reason, action, created_at FROM punishments ORDER BY id DESC LIMIT %s", (limit,))
    rows = cur.fetchall(); cur.close(); conn.close()
    return [{"id": r[0], "user_id": r[1], "moderator_id": r[2], "rule": r[3], "reason": r[4], "action": r[5], "created_at": r[6]} for r in rows]

# ---------- FRONT ----------
@app.get("/", response_class=HTMLResponse)
async def index():
    with open("index.html", "r", encoding="utf-8") as f:
        return f.read()
