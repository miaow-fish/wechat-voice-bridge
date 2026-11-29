#!/usr/bin/env python3
"""Read or interact with the already-paired friend's visible Moments."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def bound_friend(state_dir):
    db_uri = (state_dir / "channel.sqlite").resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(db_uri, uri=True) as connection:
        row = connection.execute("SELECT v FROM config WHERE k = 'peer'").fetchone()
    peer = json.loads(row[0]) if row else None
    if not isinstance(peer, str) or not peer:
        raise ValueError("请先在工作台绑定一个微信好友。")
    return peer


def request(args, peer):
    path = f"/v1/accounts/{quote(args.account, safe='')}/contacts/{quote(peer, safe='')}/moments"
    token = args.token_file.read_text().strip()
    if not token:
        raise ValueError("微信接口凭据为空。")
    headers = {"Authorization": "Bearer " + token}
    if args.action == "read":
        path += "?fresh=true&limit=10"
        data = None
    else:
        path += f"/{quote(args.post, safe='')}/reaction"
        body = {"kind": args.action}
        if args.action == "comment":
            body["text"] = args.text
        headers.update({"Content-Type": "application/json", "Idempotency-Key": args.key})
        data = json.dumps(body, ensure_ascii=False).encode()
    client = build_opener(ProxyHandler({}), NoRedirect())
    req = Request(f"http://127.0.0.1:{args.port}" + path, headers=headers, data=data)
    with client.open(req, timeout=50) as response:
        raw = response.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("微信接口响应超出大小限制。")
    report = json.loads(raw)
    if not isinstance(report, dict):
        raise ValueError("微信接口响应格式有误。")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=28220)
    parser.add_argument("--account", default="channel-test")
    parser.add_argument("--state-dir", type=Path, default=Path("/var/lib/wechat-vps-panel"))
    parser.add_argument("--token-file", type=Path, default=Path("/var/lib/wechat-vps-case/hub/api-token"))
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("read", help="读取已绑定好友的近期可见动态")
    for action, description in (("like", "点一个赞"), ("comment", "写一条评论")):
        reaction = sub.add_parser(action, help=description)
        reaction.add_argument("--post", required=True, help="从 read 返回的完整动态编号")
        reaction.add_argument("--key", required=True, help="此操作的唯一键，查询或重试时使用同一键")
        if action == "comment":
            reaction.add_argument("--text", required=True, help="要发送的评论原文")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port 必须是有效的本机端口")
    try:
        report = request(args, bound_friend(args.state_dir))
    except HTTPError as exc:
        try:
            code = json.loads(exc.read(4096)).get("error", {}).get("code")
        except (ValueError, AttributeError):
            code = None
        suffix = f" ({code})" if isinstance(code, str) and code.replace("_", "").isalnum() else ""
        print(f"微信接口返回 HTTP {exc.code}{suffix}", file=sys.stderr)
        return 1
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"操作遇到错误（{type(exc).__name__}）。", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.action == "read":
        return 0 if report.get("source") == "wechat" else 1
    return 0 if report.get("state") in ("verified", "already_liked") else 1


if __name__ == "__main__":
    raise SystemExit(main())
