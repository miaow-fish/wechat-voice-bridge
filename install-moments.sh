#!/usr/bin/env bash
# Run from the checkout as the deployment user.
set -euo pipefail
cd -- "$(dirname -- "$0")"
wx=/opt/wechat-vps-case/bin/wx
if [[ $(uname -sm) != 'Linux x86_64' ]]; then echo '请在 Ubuntu 24.04 x86-64 VPS 上运行。' >&2; exit 1; fi
if ! LC_ALL=C grep -aFq moments-react "$wx" 2>/dev/null; then
    sudo apt-get update
    sudo apt-get install -y build-essential git ca-certificates curl ffmpeg iproute2 util-linux python3-venv cmake perl pkg-config
    if ! command -v cargo >/dev/null; then
        sudo apt-get install -y rustup
        rustup toolchain install stable --profile minimal
        rustup default stable
    fi
    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    git clone --depth 1 --branch v3.1.0 https://github.com/thisnick/agent-wechat.git "$work/src"
    test "$(git -C "$work/src" rev-parse HEAD)" = 39fe026cbf42bb56605dc58c22252411453e1b81
    git -C "$work/src" apply "$PWD/patches/agent-wechat-v3.1.0-moments.patch"
    git -C "$work/src" apply "$PWD/patches/agent-wechat-v3.1.0-push-renew.patch"
    rust="$work/src/packages/native-client-rust"
    (cd "$rust"; cargo build --locked --release -j "${CARGO_BUILD_JOBS:-1}" -p wx-native --bin wx)
    binary=$rust/target/release/wx
    LC_ALL=C grep -aFq moments-react "$binary"
    "$binary" --json version
    digest=$(sha256sum "$binary" | cut -d ' ' -f 1)
    if [[ -e "$wx" ]]; then
        if [[ $(sha256sum "$wx" | cut -d ' ' -f 1) != 36398c555b4c785f832f9124a1c713552396d7bccef52fa8a87c64bcdb2dad12 ]]; then
            echo "检测到自定义 wx，未覆盖。请按 docs/moments.md 手动升级。" >&2
            exit 1
        fi
        backup="$wx.before-moments-$(date +%Y%m%d-%H%M%S)"
        sudo cp -p "$wx" "$backup"
        sudo install -m 0755 "$binary" "$wx.moments"
        sudo mv "$wx.moments" "$wx"
        healthy() {
            for attempt in {1..20}; do
                if curl --noproxy '*' -fs --max-time 2 -o /dev/null http://127.0.0.1:28220/health; then return 0; fi
                sleep 1
            done
            return 1
        }
        if ! sudo systemctl restart wechat-vps-case.service || ! healthy; then
            sudo mv "$backup" "$wx"
            sudo systemctl restart wechat-vps-case.service
            echo '扩展启动失败，已恢复原程序。' >&2
            exit 1
        fi
    else
        sudo env AGENT_WECHAT_NATIVE_BINARY="$binary" AGENT_WECHAT_NATIVE_SHA256="$digest" bash install-agent.sh
    fi
fi
if [[ -d /opt/wechat-vps-case/panel ]]; then
    sudo bash install-moments-token.sh
else
    sudo bash install-panel.sh
fi
