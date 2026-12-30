import os
import json
import time
import sqlite3
import logging
import threading
import requests
from flask import Flask, request, jsonify

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("SPORT")

TOKEN = os.getenv("CATLINK_API_TOKEN", "").strip()
SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
BASE_URL = f"https://cr0.ir/bot{TOKEN}"
DB_PATH = os.getenv("DATABASE_PATH", "sport.db")
OWNER_ID = os.getenv("OWNER_ID", "").strip()

GAMES = {
    "football": ("⚽ فوتبال", "⚽", 4),
    "basketball": ("🏀 بسکتبال", "🏀", 4),
    "bowling": ("🎳 بولینگ", "🎳", 4),
    "darts": ("🎯 دارت", "🎯", 5),
    "casino": ("🎰 کازینو", "🎰", 4),
}

def db():
    con = sqlite3.connect(DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS users(
            chat_id TEXT NOT NULL, user_id TEXT NOT NULL, name TEXT,
            points INTEGER NOT NULL DEFAULT 0, level INTEGER NOT NULL DEFAULT 1,
            games INTEGER NOT NULL DEFAULT 0, wins INTEGER NOT NULL DEFAULT 0,
            losses INTEGER NOT NULL DEFAULT 0, stats TEXT NOT NULL DEFAULT '{}',
            PRIMARY KEY(chat_id,user_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS pending(
            chat_id TEXT NOT NULL,user_id TEXT NOT NULL,game TEXT NOT NULL,
            created REAL NOT NULL,PRIMARY KEY(chat_id,user_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS rooms(
            id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id TEXT NOT NULL,
            owner_id TEXT NOT NULL,game TEXT NOT NULL,capacity INTEGER NOT NULL,
            players TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'waiting',
            created REAL NOT NULL)""")
init_db()

def api(method, payload=None):
    if not TOKEN:
        log.error("CATLINK_API_TOKEN is missing")
        return None
    try:
        r = requests.post(f"{BASE_URL}/{method}", json=payload or {}, timeout=20)
        data = r.json()
        if r.status_code != 200 or not data.get("ok"):
            log.error("API %s failed: %s %s", method, r.status_code, data)
            return None
        return data
    except Exception:
        log.exception("API request failed: %s", method)
        return None

def send(chat_id, text, keyboard=None, reply_to=None):
    p = {"chat_id": chat_id, "text": text}
    if keyboard: p["reply_markup"] = keyboard
    if reply_to: p["reply_to_message_id"] = reply_to
    return api("sendMessage", p)

def callback_answer(cid, text=""):
    if cid: api("answerCallbackQuery", {"callback_query_id": cid, "text": text})

def kb(rows):
    return {"inline_keyboard": rows}

def main_menu():
    rows = [
        [{"text": "⚽ فوتبال", "callback_data": "solo:football"},
         {"text": "🏀 بسکتبال", "callback_data": "solo:basketball"}],
        [{"text": "🎳 بولینگ", "callback_data": "solo:bowling"},
         {"text": "🎯 دارت", "callback_data": "solo:darts"}],
        [{"text": "🎰 کازینو", "callback_data": "solo:casino"}],
        [{"text": "👥 بازی گروهی", "callback_data": "group:open"}],
    ]
    return kb(rows)

def group_menu():
    return kb([[{"text":"۲ نفره","callback_data":"group:2"},
                {"text":"۳ نفره","callback_data":"group:3"}],
               [{"text":"بازگشت","callback_data":"menu"}]])

def game_menu():
    return kb([
        [{"text":"⚽ فوتبال","callback_data":"groupgame:football"},
         {"text":"🏀 بسکتبال","callback_data":"groupgame:basketball"}],
        [{"text":"🎳 بولینگ","callback_data":"groupgame:bowling"},
         {"text":"🎯 دارت","callback_data":"groupgame:darts"}],
        [{"text":"🎰 کازینو","callback_data":"groupgame:casino"}],
    ])

def display_name(user):
    return (user or {}).get("first_name") or (user or {}).get("username") or "بازیکن"

def ensure_user(chat_id, user):
    uid = str(user.get("id"))
    name = display_name(user)
    with db() as c:
        c.execute("INSERT OR IGNORE INTO users(chat_id,user_id,name) VALUES(?,?,?)",
                  (str(chat_id), uid, name))
        c.execute("UPDATE users SET name=? WHERE chat_id=? AND user_id=?", (name,str(chat_id),uid))
    return uid

def add_result(chat_id, user, game, points, outcome):
    uid = ensure_user(chat_id, user)
    with db() as c:
        row = c.execute("SELECT stats,games,wins,losses,points FROM users WHERE chat_id=? AND user_id=?",
                        (str(chat_id),uid)).fetchone()
        stats = json.loads(row["stats"] or "{}")
        g = stats.get(game, {"games":0,"points":0,"wins":0,"losses":0})
        g["games"] += 1
        g["points"] += points
        if outcome == "win": g["wins"] += 1
        if outcome == "loss": g["losses"] += 1
        stats[game] = g
        total_games = row["games"] + 1
        total_points = max(0, row["points"] + points)
        level = 1 + total_points // 50
        c.execute("""UPDATE users SET points=?,level=?,games=?,wins=wins+?,losses=losses+?,stats=?
                     WHERE chat_id=? AND user_id=?""",
                  (total_points,level,total_games,1 if outcome=="win" else 0,
                   1 if outcome=="loss" else 0,json.dumps(stats),str(chat_id),uid))

def dice(chat_id, emoji, reply_to=None):
    p = {"chat_id": chat_id, "emoji": emoji}
    if reply_to: p["reply_to_message_id"] = reply_to
    result = api("sendDice", p)
    try:
        return int(result["result"]["dice"]["value"]) if result else None
    except Exception:
        return None

def score_for(game, value):
    if value is None: return None
    if game in ("football","basketball"):
        return 4 if value == 6 else 0
    if game == "bowling":
        return max(0, min(6, value))
    if game == "darts":
        return {6:5,5:4,4:3,3:2,2:1,1:0}.get(value,0)
    if game == "casino":
        # Native slot value is interpreted only after the platform returns its value.
        # 64 is jackpot; 1-63 receive a conservative base score.
        return 8 if value == 64 else (4 if value in (32,48) else (2 if value in (16,24,40,56) else 0))
    return 0

def game_label(game):
    return GAMES[game][0]

def start_solo(chat_id, user, game, reply_msg_id=None):
    if not reply_msg_id:
        with db() as c:
            c.execute("INSERT OR REPLACE INTO pending(chat_id,user_id,game,created) VALUES(?,?,?,?)",
                      (str(chat_id),str(user["id"]),game,time.time()))
        send(chat_id, f"برای شروع {game_label(game)}، روی پیام یکی از اعضا ریپلای کن و بنویس «بازی».")
        return
    value = dice(chat_id, GAMES[game][1], reply_msg_id)
    if value is None:
        send(chat_id, "ارسال تاس بازی ناموفق بود. ممکن است API این بازی را پشتیبانی نکند.")
        return
    points = score_for(game,value)
    add_result(chat_id,user,game,points,"")
    send(chat_id, f"{game_label(game)}\nنتیجه: {value}\nامتیاز این بازی: +{points}")

def profile(chat_id, user):
    uid = str(user["id"])
    ensure_user(chat_id,user)
    with db() as c:
        r = c.execute("SELECT * FROM users WHERE chat_id=? AND user_id=?", (str(chat_id),uid)).fetchone()
    stats = json.loads(r["stats"] or "{}")
    lines = [f"👤 {r['name']}",f"⭐ امتیاز: {r['points']}",f"🏅 سطح: {r['level']}",
             f"🎮 بازی‌ها: {r['games']} | 🏆 برد: {r['wins']} | ❌ باخت: {r['losses']}","",
             "آمار بازی‌ها:"]
    for g,(label,_,_) in GAMES.items():
        s=stats.get(g,{"games":0,"points":0})
        lines.append(f"{label}: {s['games']} بازی، {s['points']} امتیاز")
    send(chat_id,"\n".join(lines))

def create_room(chat_id, user, game, capacity):
    uid = str(user["id"])
    with db() as c:
        old = c.execute("SELECT id FROM rooms WHERE chat_id=? AND owner_id=? AND status='waiting'",
                        (str(chat_id),uid)).fetchone()
        if old:
            send(chat_id,"شما یک بازی در انتظار دارید.")
            return
        c.execute("INSERT INTO rooms(chat_id,owner_id,game,capacity,players,status,created) VALUES(?,?,?,?,?,'waiting',?)",
                  (str(chat_id),uid,game,capacity,json.dumps([{"id":uid,"name":display_name(user)}]),time.time()))
        rid = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    send(chat_id,f"🎮 بازی گروهی {game_label(game)} ساخته شد.\nمنتظر حریف هستیم... (۱/{capacity})",
         kb([[{"text":"➕ جویین شدن","callback_data":f"join:{rid}"},
              {"text":"لغو بازی","callback_data":f"cancel:{rid}"}]]))

def join_room(chat_id,user,rid):
    uid=str(user["id"])
    with db() as c:
        r=c.execute("SELECT * FROM rooms WHERE id=? AND chat_id=? AND status='waiting'",(rid,str(chat_id))).fetchone()
        if not r: return send(chat_id,"این بازی دیگر فعال نیست.")
        if uid == r["owner_id"]: return send(chat_id,"سازنده نمی‌تواند به بازی خودش جویین شود.")
        players=json.loads(r["players"])
        if any(p["id"]==uid for p in players): return send(chat_id,"شما قبلاً جویین شده‌اید.")
        if len(players)>=r["capacity"]: return send(chat_id,"ظرفیت بازی تکمیل شده.")
        players.append({"id":uid,"name":display_name(user)})
        status="ready" if len(players)>=r["capacity"] else "waiting"
        c.execute("UPDATE rooms SET players=?,status=? WHERE id=?",(json.dumps(players),status,rid))
    if status=="ready":
        run_group(chat_id,r["game"],players,rid)
    else:
        send(chat_id,f"✅ {display_name(user)} جویین شد. ({len(players)}/{r['capacity']})")

def cancel_room(chat_id,user,rid):
    with db() as c:
        r=c.execute("SELECT * FROM rooms WHERE id=? AND chat_id=? AND status='waiting'",(rid,str(chat_id))).fetchone()
        if not r: return send(chat_id,"این بازی فعال نیست.")
        if str(user["id"]) != r["owner_id"]: return send(chat_id,"فقط سازنده می‌تواند بازی را لغو کند.")
        c.execute("UPDATE rooms SET status='cancelled' WHERE id=?",(rid,))
    send(chat_id,"بازی لغو شد.")

def run_group(chat_id,game,players,rid):
    send(chat_id,f"🚀 شروع بازی گروهی {game_label(game)}!")
    scores=[]
    for p in players:
        val=dice(chat_id,GAMES[game][1])
        if val is None:
            send(chat_id,"API ارسال تاس را پشتیبانی نکرد یا خطا داد؛ بازی متوقف شد.")
            with db() as c: c.execute("UPDATE rooms SET status='error' WHERE id=?",(rid,))
            return
        scores.append((p,score_for(game,val),val))
        time.sleep(0.7)
    high=max(x[1] for x in scores)
    winners=[x for x in scores if x[1]==high]
    # Tie-break: repeat only tied players, up to 5 rounds.
    round_no=1
    while len(winners)>1 and round_no<=5:
        send(chat_id,"🤝 مساوی شد! ضربه مجدد بازیکنان مساوی...")
        new=[]
        for p,_,_ in winners:
            val=dice(chat_id,GAMES[game][1])
            if val is None: break
            new.append((p,score_for(game,val),val))
        if not new: break
        high=max(x[1] for x in new)
        winners=[x for x in new if x[1]==high]
        scores=new
        round_no+=1
        time.sleep(0.5)
    winner_ids={x[0]["id"] for x in winners}
    base=GAMES[game][2]
    lines=["🏁 نتیجه بازی گروهی:"]
    for p,pts,val in scores:
        won=p["id"] in winner_ids
        delta=base*2 if won else -base
        # floor at zero
        with db() as c:
            c.execute("INSERT OR IGNORE INTO users(chat_id,user_id,name) VALUES(?,?,?)",(str(chat_id),p["id"],p["name"]))
            row=c.execute("SELECT points,stats,games,wins,losses FROM users WHERE chat_id=? AND user_id=?",(str(chat_id),p["id"])).fetchone()
            stats=json.loads(row["stats"] or "{}")
            st=stats.get(game,{"games":0,"points":0,"wins":0,"losses":0})
            st["games"]+=1; st["points"]+=delta
            if won: st["wins"]+=1
            else: st["losses"]+=1
            stats[game]=st
            newpoints=max(0,row["points"]+delta)
            c.execute("UPDATE users SET points=?,level=?,games=games+1,wins=wins+?,losses=losses+?,stats=? WHERE chat_id=? AND user_id=?",
                      (newpoints,1+newpoints//50,1 if won else 0,0 if won else 1,json.dumps(stats),str(chat_id),p["id"]))
        lines.append(f"{'🏆' if won else '▫️'} {p['name']}: {pts} امتیاز | {'+' if won else ''}{delta}")
    send(chat_id,"\n".join(lines))
    with db() as c: c.execute("UPDATE rooms SET status='finished' WHERE id=?",(rid,))

@app.route("/",methods=["GET"])
def home():
    return jsonify({"status":"online","bot":"SPORT","platform":"Catroom","version":"1.0"})

@app.route("/webhook",methods=["POST"])
def webhook():
    if SECRET and request.headers.get("X-Telegram-Bot-Api-Secret-Token","") != SECRET:
        return jsonify({"ok":False}),403
    data=request.get_json(silent=True) or {}
    try:
        msg=data.get("message")
        if isinstance(msg,dict):
            chat=msg.get("chat") or {}
            chat_id=chat.get("id")
            user=msg.get("from") or {}
            text=(msg.get("text") or "").strip()
            if chat_id and user:
                uid=ensure_user(chat_id,user)
                lower=text.lower()
                if lower in ("/start","start","بازی","game","/game"):
                    send(chat_id,"🎮 به SPORT خوش اومدی!\nیک بازی انتخاب کن:",main_menu())
                elif lower in ("پروفایل من","بیوگرافیم","profile","/profile"):
                    profile(chat_id,user)
                elif lower in ("راهنما","help","/help"):
                    send(chat_id,"برای بازی، «بازی» را بزن. برای پروفایل: «پروفایل من».",main_menu())
                else:
                    reply=msg.get("reply_to_message") or {}
                    with db() as c:
                        p=c.execute("SELECT game FROM pending WHERE chat_id=? AND user_id=?",(str(chat_id),uid)).fetchone()
                        if p and reply and lower in ("بازی","game"):
                            c.execute("DELETE FROM pending WHERE chat_id=? AND user_id=?",(str(chat_id),uid))
                            game=p["game"]
                            start_solo(chat_id,user,game,reply.get("message_id"))
        cb=data.get("callback_query")
        if isinstance(cb,dict):
            cid=cb.get("id"); val=cb.get("data","")
            cm=cb.get("message") or {}; chat_id=(cm.get("chat") or {}).get("id")
            user=cb.get("from") or {}
            if not chat_id or not user:
                callback_answer(cid,"اطلاعات کاربر دریافت نشد"); return jsonify({"ok":True})
            if val=="menu":
                callback_answer(cid); send(chat_id,"یک بازی انتخاب کن:",main_menu())
            elif val.startswith("solo:"):
                game=val.split(":",1)[1]
                if game in GAMES:
                    callback_answer(cid,"حالت انفرادی انتخاب شد")
                    start_solo(chat_id,user,game)
            elif val=="group:open":
                callback_answer(cid); send(chat_id,"تعداد بازیکنان را انتخاب کن:",group_menu())
            elif val in ("group:2","group:3"):
                callback_answer(cid); cap=int(val.split(":")[1])
                send(chat_id,"حالا بازی گروهی را انتخاب کن:",game_menu())
                with db() as c:
                    c.execute("INSERT OR REPLACE INTO pending(chat_id,user_id,game,created) VALUES(?,?,?,?)",
                              (str(chat_id),str(user["id"]),f"capacity:{cap}",time.time()))
            elif val.startswith("groupgame:"):
                game=val.split(":",1)[1]
                with db() as c:
                    p=c.execute("SELECT game FROM pending WHERE chat_id=? AND user_id=?",(str(chat_id),str(user["id"]))).fetchone()
                    c.execute("DELETE FROM pending WHERE chat_id=? AND user_id=?",(str(chat_id),str(user["id"])))
                if p and p["game"].startswith("capacity:") and game in GAMES:
                    callback_answer(cid,"بازی ساخته شد")
                    create_room(chat_id,user,game,int(p["game"].split(":")[1]))
                else: callback_answer(cid,"اول ظرفیت بازی را انتخاب کن")
            elif val.startswith("join:"):
                callback_answer(cid,"در حال ورود...")
                join_room(chat_id,user,int(val.split(":")[1]))
            elif val.startswith("cancel:"):
                callback_answer(cid)
                cancel_room(chat_id,user,int(val.split(":")[1]))
            else: callback_answer(cid,"گزینه نامعتبر")
    except Exception:
        log.exception("Webhook processing error")
    return jsonify({"ok":True}),200

if __name__=="__main__":
    app.run(host="0.0.0.0",port=int(os.getenv("PORT","5000")))
