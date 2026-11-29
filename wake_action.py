"""Persistent, opt-in self-wake timers for the bound WeChat private chat."""
from datetime import datetime
from hashlib import sha256
import json
import re
import time

import channel_state as st
import conversation_prompt
import providers
import serein_memory
from wechat_case import esc, wx


ACTION_NOTE = (
    "需要稍后再醒来看看时，单独写一行 [[wake:5]]，数字是从现在起的分钟数。"
    "可以边回复边设，也可以只设定时。到点再决定是否联系对方。"
)
WAKE_NOTE = (
    "这是你之前给自己定的唤醒。结合最近的对话、当前时间和记忆，自行决定现在是否要发一条自然的微信。"
    "也可独立选择是否再次醒来。没有具体事情就留空，不反复催回复。"
    "只输出 JSON，例如 {\"text\":\"\",\"next_wake_minutes\":5,\"reason\":\"五分钟后再看看\"}。"
    "text 为空时不发消息。next_wake_minutes 为正整数分钟或 null，reason 是留给下次的简短备注。"
)
TERMINAL = {'failed', 'rejected', 'needs_review', 'cancelled', 'expired', 'available', 'uncertain'}


def queue(peer, turn, minutes=None, now=None):
    with st.database() as db:
        db.execute("BEGIN IMMEDIATE")
        if not st.profile(db)["wake_timers"] or peer != st.get(db, "peer") or peer.endswith("@chatroom"):
            return False
        seq = db.execute("SELECT max(rowid) FROM incoming WHERE peer=? AND turn=?", (peer, turn)).fetchone()[0]
        if seq is None or changed(db, peer, seq):
            return False
        ident = "turn-" + turn
        current = time.time() if now is None else now
        new = db.execute("""INSERT INTO wake_timers(id,peer,after_message,due,idle) VALUES(?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET due=excluded.due,idle=0
            WHERE wake_timers.idle=1 AND wake_timers.status='pending' AND excluded.idle=0""",
            (ident, peer, seq, current + (7200 if minutes is None else 60 * minutes), minutes is None))
        if new.rowcount:
            db.execute("UPDATE wake_timers SET status='cancelled' WHERE peer=? AND id!=? AND status IN ('pending','ready')",
                       (peer, ident))
        return True


def changed(db, peer, seq):
    return db.execute("SELECT 1 FROM incoming WHERE peer=? AND rowid>? LIMIT 1", (peer, seq)).fetchone() is not None


def is_current(db, task):
    peer = task["peer"]
    return (st.get(db, "peer") == peer and st.profile(db)["wake_timers"]
            and not changed(db, peer, task["after_message"]))


def active_turn(db, peer):
    return db.execute("""SELECT 1 FROM turns WHERE peer=? AND scope='direct'
                         AND status IN ('collecting','sealed','ready','call_requested') LIMIT 1""", (peer,)).fetchone()


def available():
    if not wx().get("authenticated"):
        return False
    state = wx("/calls/current")
    call = state.get("currentCall")
    return not state.get("currentPendingOffer") and (not call or call.get("state") in TERMINAL | {"ended"})


def decide(task, cfg, now):
    peer = task["peer"]
    history = st.recent_dialogue(peer)
    with st.database() as db:
        source = db.execute("SELECT stamp FROM incoming WHERE rowid=? AND peer=?", (task["after_message"], peer)).fetchone()
        link = serein_memory.link_for(db, peer)
    gap = max(0, int((now - source["stamp"]) // 60)) if source else 0
    notes = [f"距最后一条私聊消息已过 {gap} 分钟。"]
    clue = "这段私聊已经安静了两小时，看看有没有自然想说的话。" if task["idle"] else "你给自己设的定时到了。"
    if task["reason"]:
        clue += "\n设定时留下的备注：" + task["reason"]
    if link:
        query = "\n".join([clue, *(msg["content"][:240] for msg in history[-6:])])
        try:
            note = serein_memory.request(link, "recall", {"query": query, "delivered_ids": []}, 8).get("note")
            if isinstance(note, str) and note.strip():
                notes.append("Serein 召回的往事（仅作背景）\n" + note.strip()[:2400])
        except serein_memory.OFFLINE:
            pass
    when = datetime.fromtimestamp(now, conversation_prompt.BEIJING)
    raw = providers.chat(cfg, conversation_prompt.build(cfg, WAKE_NOTE, history, clue, notes, now=when, private=True)).strip()
    if raw.startswith("```") and raw.endswith("```"):
        raw = raw.partition("\n")[2][:-3]
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError("定时唤醒返回格式有误")
    text = result.get("text", "")
    if not isinstance(text, str) or len(text) > 600 or "[[" in text:
        raise ValueError("定时唤醒回复格式有误")
    minutes = result.get("next_wake_minutes")
    if isinstance(minutes, str) and re.fullmatch(r"[0-9]{1,9}", minutes):
        minutes = int(minutes)
    if type(minutes) is not int or not 1 <= minutes < 10**9:
        minutes = None
    reason = result.get("reason")
    return text.strip(), minutes, reason.strip()[:240] if isinstance(reason, str) else ""


def step(clock=time.time):
    now = clock()
    with st.database() as db:
        db.execute("""UPDATE wake_timers SET status='cancelled' WHERE status IN ('pending','ready') AND
            EXISTS(SELECT 1 FROM incoming i WHERE i.peer=wake_timers.peer AND i.rowid>wake_timers.after_message)""")
        task = db.execute("""SELECT * FROM wake_timers WHERE status='posting'
            OR (status IN ('pending','ready') AND due<=?) ORDER BY (status='posting') DESC,due LIMIT 1""", (now,)).fetchone()
        if not task:
            return
        ident, peer = task["id"], task["peer"]
        if task["status"] != "posting":
            if not is_current(db, task):
                db.execute("UPDATE wake_timers SET status='cancelled' WHERE id=?", (ident,))
                return
            if quiet(now) or active_turn(db, peer):
                return
        cfg = st.profile(db)

    if task["status"] == "posting":
        receipt = wx("/sends/" + esc(task["send_id"]))
        state = receipt.get("state")
        who = receipt.get("destination") or receipt.get("threadId")
        server_id = receipt.get("serverId") or receipt.get("serverMessageId") or (receipt.get("result") or {}).get("serverMessageId")
        with st.database() as db:
            if state == "accepted" and who == peer and server_id:
                db.execute("UPDATE wake_timers SET status='sent',sent=? WHERE id=?", (now, ident))
            elif state in TERMINAL or state == "accepted":
                db.execute("UPDATE wake_timers SET status='failed' WHERE id=?", (ident,))
        return

    if not available() or quiet(clock()):
        return
    if task["status"] == "pending":
        text, minutes, reason = decide(task, cfg, now)
        with st.database() as db:
            db.execute("BEGIN IMMEDIATE")
            if not is_current(db, task):
                db.execute("UPDATE wake_timers SET status='cancelled' WHERE id=?", (ident,))
                return
            db.execute("UPDATE wake_timers SET status=?,reply=? WHERE id=?", ("ready" if text else "silent", text, ident))
            if minutes is not None:
                follow = "wake-" + sha256(ident.encode()).hexdigest()
                db.execute("INSERT OR IGNORE INTO wake_timers(id,peer,after_message,due,reason) VALUES(?,?,?,?,?)",
                           (follow, peer, task["after_message"], clock() + 60 * minutes, reason))
        return

    with st.database() as db:
        if not is_current(db, task) or active_turn(db, peer) or quiet(clock()):
            return
    key = "wechat-wake-" + sha256(ident.encode()).hexdigest()
    send = wx("/sends", {"threadId": peer, "text": task["reply"]}, key)
    with st.database() as db:
        db.execute("UPDATE wake_timers SET status='posting',send_id=? WHERE id=?", (send["id"], ident))


def quiet(now):
    return datetime.fromtimestamp(now, conversation_prompt.BEIJING).hour < 8


def worker():
    while True:
        try:
            step()
        except Exception as exc:
            print("WeChat wake timer:", type(exc).__name__, flush=True)
            time.sleep(60)
        time.sleep(5)
