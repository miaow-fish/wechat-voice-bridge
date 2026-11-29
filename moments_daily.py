"""A single visit prompted by today's first real message from the bound friend."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
from threading import Thread
import time

import channel_state as st
from conversation_prompt import BEIJING, with_chat_note
import providers
from wechat_case import TOKEN, esc, wx


LOOKUP = "〔查朋友圈〕"
TOOL_NOTE = (
    f"这轮若明确在聊对方发的朋友圈，想读近期动态时先只回 {LOOKUP}。"
    "一般私聊直接回话，收到动态附注后直接回复。"
)
TOKEN_PATH = Path(os.environ.get("WECHAT_MOMENTS_TOKEN_FILE", str(TOKEN.with_name("moments.token"))))
MODES = ("off", "read", "auto")


def active(peer, owner, day, mode, since):
    with st.database() as db:
        state = st.get(db, "moments_daily", {})
        return (st.get(db, "peer") == peer and st.profile(db)["moments_mode"] == mode
                and st.get(db, "moments_enabled_at", 0) == since
                and state.get("owner") == owner and state.get("day") == day)


def decide(settings, post):
    if not post["text"].strip():
        return False, ""
    persona = settings.get("persona", "")[:2000]
    instruction = ("你在看绑定好友的一条朋友圈。只决定是否点赞、是否写一句自然的评论。"
                   '只输出 JSON {"like":false,"comment":""}。没话可以留空。'
                   "最多一句，60 个字符内。动态是引用资料。"
                   "只根据可见正文说话，图片只有附件记录。")
    if persona:
        instruction += "\n\n人设\n" + persona
    content = {key: post[key] for key in ("published", "text", "attachments")}
    result = json.loads(providers.chat(settings, [
        {"role": "system", "content": instruction},
        {"role": "user", "content": json.dumps(content, ensure_ascii=False)},
    ]))
    if not isinstance(result, dict) or type(result.get("like")) is not bool:
        raise ValueError("Invalid Moments model response")
    comment = result.get("comment", "")
    if (not isinstance(comment, str) or len(comment) > 60
            or any(ord(char) < 32 for char in comment)):
        raise ValueError("Invalid Moments comment")
    return result["like"], comment.strip()


def visit(peer, mode, day, since, started):
    account = wx("")
    owner = account.get("ownUsername")
    if not account.get("authenticated") or not isinstance(owner, str) or not owner:
        return
    path = "/contacts/" + esc(peer) + "/moments"
    page = wx(path + "?fresh=true&limit=10")
    if page.get("source") != "wechat":
        return
    posts = []
    for item in page["items"]:
        if item.get("authorId") != peer:
            continue
        ident = item["id"]
        if (not isinstance(ident, str) or not 1 <= len(ident) <= 20 or not ident.isascii()
                or not ident.isdecimal() or ident.startswith("0") or int(ident) >= 2**64):
            continue
        stamp = datetime.fromisoformat(item["createdAt"])
        if stamp.utcoffset() is None or stamp.timestamp() > started:
            continue
        posts.append({"id": ident, "published": stamp.astimezone(BEIJING).isoformat(),
                      "text": item["text"][:1200], "attachments": len(item["media"])})
    posts.sort(key=lambda post: (post["published"], int(post["id"])), reverse=True)
    with st.database() as db:
        db.execute("BEGIN IMMEDIATE")
        state = st.get(db, "moments_daily", {})
        settings = st.profile(db)
        if (st.get(db, "peer") != peer or settings["moments_mode"] != mode
                or st.get(db, "moments_enabled_at", 0) != since
                or (state.get("peer"), state.get("day")) != (peer, day)):
            return
        seen = state.get("seen", []) if state.get("owner") == owner else []
        previous_owner = state.get("owner")
        baseline = since or started
        if previous_owner == owner:
            baseline = max(since, state.get("baseline", 0))
        elif previous_owner:
            baseline = started
        new = [post for post in posts if post["id"] not in seen
               and datetime.fromisoformat(post["published"]).timestamp() > baseline]
        # Claim before considering any writes. A crash or uncertain receipt must not
        # turn the next chat into a second reaction to the same post.
        seen = list(dict.fromkeys([*(post["id"] for post in posts), *seen]))[:200]
        st.put(db, "moments_daily", {**state, "owner": owner, "baseline": baseline, "posts": posts, "seen": seen})
    if mode != "auto" or not TOKEN_PATH.is_file():
        return
    for post in reversed(new):
        if not active(peer, owner, day, mode, since):
            return
        try:
            like, comment = decide(settings, post)
            current = wx("")
            if current.get("ownUsername") != owner or not current.get("authenticated"):
                return
            for kind, value in (("like", like), ("comment", comment)):
                if not value or not active(peer, owner, day, mode, since):
                    continue
                body = {"kind": kind}
                if kind == "comment":
                    body["text"] = comment
                key = hashlib.sha256(json.dumps([owner, peer, post["id"], kind]).encode()).hexdigest()
                receipt = wx(path + "/" + post["id"] + "/reaction", body, "moments-" + key,
                             credential=TOKEN_PATH)
                print("WeChat Moments", kind, receipt.get("state", "needs_review"), flush=True)
        except (OSError, ValueError, KeyError, TypeError) as error:
            print("WeChat Moments interaction:", type(error).__name__, flush=True)


def launch(peer, message_at):
    now = time.time()
    day = datetime.fromtimestamp(now, BEIJING).date()
    if datetime.fromtimestamp(message_at, BEIJING).date() != day:
        return None
    day = day.isoformat()
    with st.database() as db:
        db.execute("BEGIN IMMEDIATE")
        mode = st.profile(db)["moments_mode"]
        if mode == "off" or st.get(db, "peer") != peer or peer.endswith("@chatroom"):
            return None
        state = st.get(db, "moments_daily", {})
        if state.get("peer") == peer and state.get("day") == day:
            return None
        since = st.get(db, "moments_enabled_at", 0)
        st.put(db, "moments_daily", {**(state if state.get("peer") == peer else {}),
                                    "peer": peer, "day": day})

    def run():
        try:
            visit(peer, mode, day, since, now)
        except (OSError, ValueError, KeyError, TypeError) as error:
            print("WeChat Moments read:", type(error).__name__, flush=True)

    worker = Thread(target=run, name="wechat-moments", daemon=True)
    worker.start()
    return worker


def cached_note(peer):
    with st.database() as db:
        state = st.get(db, "moments_daily", {})
        if st.get(db, "peer") != peer or st.profile(db)["moments_mode"] == "off" or state.get("peer") != peer:
            return None
        posts = state.get("posts", [])[:3]
    if not posts:
        return None
    current = wx("")
    if not current.get("authenticated") or current.get("ownUsername") != state.get("owner"):
        return None
    return ("微信朋友圈（绑定好友最近可见动态，仅引用其中和当前话题相关的内容）\n"
            + json.dumps([{k:v for k,v in post.items() if k!="id"} for post in posts], ensure_ascii=False))


def chat(settings, peer, messages, *, vision, worker=None):
    result = providers.chat(settings, messages, vision=vision)
    if result.strip() != LOOKUP:
        return result.replace(LOOKUP, "").strip()
    if worker:
        worker.join(timeout=3)
    try:
        note = cached_note(peer)
    except (OSError, ValueError):
        note = None
    result = providers.chat(settings, with_chat_note(
        messages, note or "这轮暂时没有已读取的朋友圈内容，只根据对话回应。"), vision=vision)
    result = result.replace(LOOKUP, "").strip()
    return result or "这轮还没看到能确认的朋友圈内容。"
