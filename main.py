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
    return psycopg2.connect(DATABASE_URL, sslmode="require")

def ensure_schema():
    c = db(); cur = c.cursor()
    cur.execute("ALTER TABLE moderator_stats ADD COLUMN IF NOT EXISTS note TEXT DEFAULT ''")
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
        member = (await client.get(f"https://discord.com/api/users/@me/guilds/{GUILD_ID}/member", headers=headers)).json()

    allowed = {
        "1581720242755862630", "1581720244081401978", "1581720240683880518",
        "1581720238553174107", "1581720235743121509", "1582871733902516234"
    }
    if not any(r in allowed for r in member.get("roles", [])):
        return HTMLResponse("Нет доступа", status_code=403)

    resp = RedirectResponse("/")
    resp.set_cookie("discord_user", user["id"], httponly=True, samesite="lax")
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
    cur.execute("SELECT user_id,role,added_by,added_at FROM moderators")
    r = cur.fetchall(); cur.close(); c.close()
    return [{"user_id":x[0],"role":x[1],"added_by":x[2],"added_at":x[3]} for x in r]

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
    cur.execute("SELECT user_id,role,added_by,added_at FROM moderators WHERE user_id=%s", (user_id,))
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
        "punishments": [{"id":p[0],"user_id":p[1],"moderator_id":p[2],"rule":p[3],"reason":p[4],"action":p[5],"created_at":p[6]} for p in puns],
    }

@app.get("/api/user/{user_id}")
async def user(user_id: str):
    c = db(); cur = c.cursor()
    cur.execute("SELECT user_id,coins,gold,energy,streak,xp,level,messages_count,warnings,married_to,family_id FROM users WHERE user_id=%s", (user_id,))
    r = cur.fetchone(); cur.close(); c.close()
    if not r:
        return {"error": "not found"}
    return {"user_id":r[0],"coins":r[1],"gold":r[2],"energy":r[3],"streak":r[4],"xp":r[5],"level":r[6],"messages_count":r[7],"warnings":r[8],"married_to":r[9],"family_id":r[10]}

@app.post("/api/moderator/{user_id}/update")
async def update_moderator(user_id: str, request: Request):
    body = await request.json()
    role = body.get("role")
    note = body.get("note", "")
    c = db(); cur = c.cursor()
    now = datetime.now().isoformat()
    cur.execute(
        "INSERT INTO moderators (user_id, role, added_by, added_at) VALUES (%s,%s,%s,%s) "
        "ON CONFLICT (user_id) DO UPDATE SET role=EXCLUDED.role, added_at=EXCLUDED.added_at",
        (user_id, role, body.get("added_by", ""), now)
    )
    cur.execute("UPDATE moderator_stats SET role=%s, last_promotion=%s, note=%s WHERE user_id=%s",
                (role, now, note, user_id))
    c.commit(); cur.close(); c.close()
    return {"ok": True}

@app.get("/api/search/{q}")
async def search(q: str):
    c = db(); cur = c.cursor()
    if q.isdigit():
        cur.execute("SELECT user_id,coins,gold,energy,level,xp,messages_count,warnings FROM users WHERE user_id=%s", (q,))
        r = cur.fetchone(); cur.close(); c.close()
        if not r:
            return {"results": []}
        return {"results": [{"user_id": r[0], "coins": r[1], "gold": r[2], "energy": r[3], "level": r[4], "xp": r[5], "messages_count": r[6], "warnings": r[7]}]}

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
async def audit(limit: int = 100):
    c = db(); cur = c.cursor()
    cur.execute("SELECT id,user_id,moderator_id,rule,reason,action,created_at FROM punishments ORDER BY id DESC LIMIT %s", (limit,))
    r = cur.fetchall(); cur.close(); c.close()
    return [{"id":x[0],"user_id":x[1],"moderator_id":x[2],"rule":x[3],"reason":x[4],"action":x[5],"created_at":x[6]} for x in r]

@app.get("/", response_class=HTMLResponse)
async def index():
    with open("index.html", "r", encoding="utf-8") as f:
        return f.read()

ensure_schema()
