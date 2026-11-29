# 微信朋友圈

朋友圈扩展与私聊和电话共用一个 Agent WeChat 登录。它可以按需读取已绑定好友的近期可见动态，也可以手动给指定动态点赞或评论。读取结果包含正文、发布时间和附件记录。已在 macOS 上实测读取、点赞、评论和回读核对。

## 编译扩展版

在 Ubuntu 24.04 x86-64 上准备 Rustup、Git 和编译工具。小内存 VPS 可以使用另一台同架构的 Linux 机器编译，再复制生成的 `wx`。在本项目仓库根目录运行以下命令。

```sh
sudo apt-get install -y git build-essential cmake perl pkg-config
bridge_dir=$(pwd)
git clone --depth 1 --branch v3.1.0 https://github.com/thisnick/agent-wechat.git ../agent-wechat-moments
cd ../agent-wechat-moments
test "$(git rev-parse HEAD)" = 39fe026cbf42bb56605dc58c22252411453e1b81 &&
  git apply "$bridge_dir/patches/agent-wechat-v3.1.0-moments.patch"
cargo build --locked --release --manifest-path packages/native-client-rust/Cargo.toml -p wx-native --bin wx
moments_wx="$PWD/packages/native-client-rust/target/release/wx"
cd "$bridge_dir"
```

新安装时把编译好的版本交给安装脚本。先装齐 [首次部署](../README.md#第一次部署) 的系统依赖。

```sh
moments_sha=$(sha256sum "$moments_wx" | cut -d ' ' -f 1)
sudo env AGENT_WECHAT_NATIVE_BINARY="$moments_wx" AGENT_WECHAT_NATIVE_SHA256="$moments_sha" bash install-agent.sh
sudo bash install-panel.sh
```

已安装的实例可以在没有通话和待发消息时更换程序。账号数据仍在原来的 `hub` 路径，可以沿用该实例的登录。

```sh
wx_bin=/opt/wechat-vps-case/bin/wx
wx_backup="$wx_bin.before-moments-$(date +%Y%m%d-%H%M%S)"
sudo cp -p "$wx_bin" "$wx_backup"
sudo install -m 0755 "$moments_wx" "$wx_bin.moments"
sudo mv "$wx_bin.moments" "$wx_bin"
sudo systemctl restart wechat-vps-case.service
sudo systemctl is-active wechat-vps-case.service wechat-vps-panel.service
```

如果需要回到原版，把备份文件复制回原位并重启。

```sh
sudo install -m 0755 "$wx_backup" "$wx_bin.restore"
sudo mv "$wx_bin.restore" "$wx_bin"
sudo systemctl restart wechat-vps-case.service
```

## 读动态和手动互动

先在工作台绑定一个好友。在服务器上，从本项目仓库执行下面的读取命令。程序从工作台现有配对读取好友的微信身份。

```sh
sudo python3 tools/moments.py read
```

在返回的 `items` 里核对正文与时间，复制该动态的完整 `id`。替换下面的示例编号后，按需单独运行一条操作。

```sh
post_id=12345678901234567890
sudo python3 tools/moments.py like --post "$post_id" --key "like-$post_id"
sudo python3 tools/moments.py comment --post "$post_id" --key "comment-$post_id-1" --text "示例评论"
```

`verified` 表示已从微信回读到该操作，`already_liked` 表示当前账号已有点赞。`needs_review` 时先查看微信里是否已经显示。核对同一次请求时用原来的 `--key`，通道会返回保存的回执。

朋友圈读取和互动由本机命令触发。互动接口使用微信通道的管理员凭据，工作台继续使用现有权限。

扩展基于 Agent WeChat 3.1.0，朋友圈请求格式参考鱼叙的实现。[Agent WeChat 许可证](https://github.com/thisnick/agent-wechat/blob/v3.1.0/LICENSE) · [鱼叙朋友圈源码](https://github.com/Rakon906/yuxu-agent/tree/main/packages/moments)
