#!/usr/bin/env bash
# Add the scoped credential to an existing Moments-enabled panel.
set -euo pipefail
cd -- "$(dirname -- "$0")"
unit=wechat-vps-panel.service
dir=/etc/systemd/system/$unit.d
file=$dir/50-moments.conf
token=/etc/wechat-vps-case/moments.token
line="LoadCredential=moments.token:$token"
if [[ $(id -u) != 0 ]]; then echo "请使用 sudo bash install-moments-token.sh" >&2; exit 1; fi
exec 9>/run/lock/wechat-voice-bridge-install.lock
flock -n 9 || { echo "已有安装正在运行。" >&2; exit 1; }
if ! LC_ALL=C grep -aFq 'moments-react' /opt/wechat-vps-case/bin/wx; then
    echo "当前 wx 缺少朋友圈互动扩展，请先按 docs/moments.md 安装扩展版。" >&2
    exit 1
fi
systemctl cat "$unit" >/dev/null
/usr/bin/python3 provision.py --moments
test -s "$token"
config=$(systemctl cat "$unit")
if ! grep -Fxq "$line" <<< "$config"; then
    if grep -Eq '^[[:space:]]*LoadCredential=moments\.token:' <<< "$config" || [[ -e "$file" || -L "$file" ]]; then
        echo "已有不同的朋友圈配置，未覆盖，请检查 $unit。" >&2
        exit 1
    fi
    mkdir -p "$dir"
    printf '[Service]\n%s\n' "$line" > "$file"
fi
systemctl daemon-reload
ready() {
    curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:28222/api/state |
        /usr/bin/python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin).get("moments_ready") else 1)'
}
if ! ready 2>/dev/null; then
    systemctl restart "$unit"
fi
for attempt in {1..15}; do
    if ready 2>/dev/null || { pid=$(systemctl show -p MainPID --value "$unit") && [[ "$pid" -gt 0 && -s "/proc/$pid/root/run/credentials/$unit/moments.token" ]] && curl -fsS -o /dev/null --max-time 3 http://127.0.0.1:28222/api/state; }; then
        echo "朋友圈互动凭据已加载。请到工作台选择是否启用点赞和评论。"
        exit 0
    fi
    sleep 1
done
echo "工作台或凭据尚未就绪，请检查 journalctl -u $unit -n 30" >&2
exit 1
