# 微信朋友圈

朋友圈扩展与私聊和电话共用一个 Agent WeChat 登录。它可以按需读取已绑定好友的近期可见动态，也可以手动给指定动态点赞或评论。读取结果包含正文、发布时间和附件记录。已在 macOS 上实测读取、点赞、评论和回读核对。

## 一键安装或补装

在 Ubuntu 24.04 x86-64 VPS 的最新版仓库目录运行。需要 sudo 权限。升级会重启相关服务，请避开通话和待发消息。

```sh
bash install-moments.sh
```

新装会编译扩展、安装工作台并加载互动凭据。已有本项目原版 wx 会先备份，再升级，启动检查失败时恢复原程序。已装互动扩展会跳过编译，复用已有凭据。脚本保留原工作台和账号数据，不覆盖自定义 wx。完成后刷新工作台，按需启用「读取并由助手决定点赞或评论」。

## 读取范围

实时读取先请求绑定好友的个人相册，再用首页动态流补充。两边只保留该好友的动态，按动态编号去重，按发布时间从新到旧排列后再截取。相册返回末页状态时仍会处理随页返回的动态。相册请求失败时可回退到最多两页首页动态。单次读取最多解码两页。

首页即使只有一个好友也可能与个人相册不同。两边都只返回当前登录可见的近期内容。没有找到某条动态时，不能据此判断对方没发过或已删除。每天首次私聊后才发布的内容，可以在私聊中提到朋友圈按需再查。

从旧版升级需要重新编译并替换下方的 `wx`，只更新工作台不会改变读取方式。读取本身不会点赞或评论。

## 编译扩展版

在 Ubuntu 24.04 x86-64 上准备 Rustup、Git 和编译工具。小内存 VPS 可以使用另一台同架构的 Linux 机器编译，再复制生成的 `wx`。在本项目仓库根目录运行以下命令。

```sh
sudo apt-get install -y git build-essential cmake perl pkg-config
bridge_dir=$(pwd)
git clone --depth 1 --branch v3.1.0 https://github.com/thisnick/agent-wechat.git ../agent-wechat-moments
cd ../agent-wechat-moments
test "$(git rev-parse HEAD)" = 39fe026cbf42bb56605dc58c22252411453e1b81 &&
  git apply "$bridge_dir/patches/agent-wechat-v3.1.0-moments.patch" &&
  git apply "$bridge_dir/patches/agent-wechat-v3.1.0-push-renew.patch"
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

手动命令访问本机接口，默认使用微信通道的管理员凭据。

## 当天第一次私聊时查看

安装上面的朋友圈扩展版，在「微信连接 → 朋友圈」选择「当天首次私聊时读取」并保存。每天北京时间第一次收到绑定好友的真实私聊时，后台读取一次近期可见动态。群聊、通话和定时唤醒沿用各自流程。

普通聊天沿用原有上下文。聊到朋友圈时，助手可以按需读取近期动态，带上正文、发布时间和附件数量。

### 私聊按需识图

使用新版朋友圈扩展，配置「模型与声音 → 识图」，再在「微信连接」开启「私聊按需识图」并保存。这个开关默认关闭。你可以在绑定私聊问「我刚发的朋友圈图片拍了什么？」。通道会下载最新可见一条的最多三张图片预览，每张最多 1 MiB，并交给现有识图服务。使用远程识图服务时，这一轮的图片会发给该服务。

最新读过的一条动态的正文和画面要点保留在接下来 5 轮私聊的上下文里。跟着问「刚才那张」可直接接话，第 6 轮起自动过期。图片只作为当轮输入，续聊记录保存的是文字。旧版朋友圈扩展或图片暂不可用时，仍可读正文。「后台识别新动态配图」是独立开关，默认关闭。开启后，当天首次私聊发现新动态时，最新一条的预览图会发送给配置的识图服务。最新动态的正文和可用画面要点供随后 5 轮绑定私聊使用，不保存图片到对话上下文。

### 让助手决定点赞或评论

一键安装已处理凭据，下面仅供手动配置。原有微信连接凭据继续负责聊天、媒体和电话。

```sh
sudo python3 provision.py --moments
sudo systemctl edit wechat-vps-panel.service
```

把下面内容保存到服务的附加配置，重新启动工作台。

```ini
[Service]
LoadCredential=moments.token:/etc/wechat-vps-case/moments.token
```

```sh
sudo systemctl restart wechat-vps-panel.service
```

随后在「朋友圈」改选「读取并由助手决定点赞或评论」。它只处理开启后绑定好友发的新动态，按动态编号去重。自动判断使用工作台配置的聊天模型和人设，模型会收到对应动态的正文、时间和附件数量，以及可用的画面要点。转为「关闭」可停止新的查看和互动。

扩展基于 Agent WeChat 3.1.0，朋友圈请求格式参考鱼叙的实现。[Agent WeChat 许可证](https://github.com/thisnick/agent-wechat/blob/v3.1.0/LICENSE) · [鱼叙朋友圈源码](https://github.com/Rakon906/yuxu-agent/tree/main/packages/moments)

### 视频动态

更新通道并重新构建朋友圈扩展后，以上两个识图开关也分别控制按需、后台的视频预览。最新可见动态含视频时，扩展会尝试从支持的微信媒体地址下载 MP4（最大 32 MiB）。通道用 FFmpeg 抽取最多 6 帧交给识图服务。启用语音识别后，会把前 30 秒内的音频交给配置的听写服务，转写随画面一起提供给模型。请按需开启。

正片下载失败时会尝试封面，并标明仅有封面。微信没有返回动态、媒体地址不可用或未能解码时，可能没有画面。
