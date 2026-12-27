# Pathfinder 探路者

在一台 Linux VPS 上同时盯住 **DMIT、PPF 补货和 NodeSeek 新帖**。探路者把符合规则的内容发到 Telegram，附上套餐信息或帖子摘要和原文链接。添加站点、修改规则、绑定机器人都在 Web 控制台完成。

[Docker 镜像](https://github.com/users/HalfStepTatian/packages/container/package/pathfinder) · [Compose 文件](./compose.yaml) · [构建记录](https://github.com/HalfStepTatian/Pathfinder/actions/workflows/image.yml) · [升级与回滚](#升级与回滚)

| 监控对象 | 默认行为 | 可调整项 |
| --- | --- | --- |
| DMIT | StockPing 实时事件，每 120 秒校准快照，DMIT 中文网备用 | 地区、线路、型号、PID、价格关键词 |
| PPF / PPFlight | StockPing 实时事件，每 60 秒校准快照 | 中文标签、型号正则、关键词 |
| NodeSeek | 每 60 秒检查全站 RSS，首次跳过已有帖子 | 版块、作者、正文、VPS 出售模式 |
| 其他网站 | 按需添加，示例默认关闭 | RSS、Atom、网页新链接、指定文字变化 |

## 用 Docker 镜像部署

公开镜像为 `ghcr.io/halfsteptatian/pathfinder:latest`，可匿名拉取。当前支持 **Linux x86-64（amd64）**。镜像内置默认站点，首次安装无需下载源码或准备配置目录。以下两种方式任选一种，避免重复通知。

### 方式一 · Docker Compose（推荐）

在已安装 Docker、Compose v2 和 curl 的 VPS 上执行。旧版用户请先看[升级与回滚](#升级与回滚)。

```bash
mkdir -p pathfinder && cd pathfinder
curl -fSL --retry 3 https://raw.githubusercontent.com/HalfStepTatian/Pathfinder/refs/heads/main/compose.yaml -o compose.yaml
docker compose config -q && docker compose pull && docker compose up -d
docker compose ps
```

看到 `watch` 为 `Up` 后，继续下方的控制台设置。以后在同一目录执行 `docker compose logs --tail 50 watch` 查看启动日志。

### 方式二 · Docker Run

```bash
docker pull ghcr.io/halfsteptatian/pathfinder:latest
docker run -d --name pathfinder --restart unless-stopped --init \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  -p 127.0.0.1:8179:8179 -v pathfinder-data:/data \
  --log-opt max-size=256k --log-opt max-file=1 \
  ghcr.io/halfsteptatian/pathfinder:latest
docker logs --tail 50 pathfinder
```

## 打开控制台并绑定 Telegram

控制台仅监听 VPS 的回环地址。在**自己的电脑**上执行下列命令，将 `user` 和 `vps.example.com` 换成 SSH 用户名和服务器地址。SSH 使用其他端口时，在 `ssh` 后加 `-p 端口号`。

```bash
ssh -N -L 127.0.0.1:8179:127.0.0.1:8179 user@vps.example.com
```

使用 FinalShell 时也可添加本地端口转发，本地监听 127.0.0.1:8179，远端目标 127.0.0.1:8179。保持转发连接，浏览器打开 [控制台](http://127.0.0.1:8179/)。此版本限制为本机访问，不支持直接从公网 IP 登录。请在可信的个人 VPS 上使用，首次打开即可设置管理员密码，不要公开转发未初始化的控制台。

1. 首次访问设置至少 12 个字符的密码。登录有效期 12 小时，可在右上角修改密码或退出。
2. 点击「绑定机器人」。在 Telegram 里用 [@BotFather](https://t.me/BotFather) 的 /newbot 创建专用机器人，把 Token 填到控制台。已有空闲专用机器人可直接使用。
3. 点击「生成私聊链接」，5 分钟内打开链接点击「开始」，再回控制台点「确认绑定并测试」。收到测试通知后，所有已启用站点自动开始监控。重新绑定也会把待发消息转到新私聊。
4. 在「监控站点」中添加、编辑、暂停、启用或移除站点。保存后后台自动应用，正在进行的网络请求可能需要一段时间才结束。关掉网页和 SSH 隧道不会中断监控。

## 升级与回滚

**先备份数据卷，保留原项目名。** 管理员密码摘要、机器人 Token、站点、事件序号和待发队列都在 `/data`。Token 在卷内以明文保存，请限制备份访问。不要执行 `docker compose down -v`。如果升级后出现首次设置密码页面，请先检查是否挂错数据卷。

### 从旧版 NS-Forum-Monitor 迁移

沿用原来的部署目录和 Compose 项目名。原先使用 `-p` 指定项目名的用户，以下命令也要沿用同一参数。若曾手工编辑 `config/sites.json`，先在原控制台保存站点配置，确认 `/data/sites.json` 已存在。新版优先读取数据卷中的站点，缺失时读取镜像模板。

在旧版目录执行以下命令，保留旧 Compose 文件，先检查新配置的端口和卷是否与原配置一致。

```bash
docker compose config --volumes
curl -fSL --retry 3 https://raw.githubusercontent.com/HalfStepTatian/Pathfinder/refs/heads/main/compose.yaml -o compose.image.yaml
docker compose -f compose.image.yaml config
```

确认无误后切换。若原来使用自定义数据卷或端口，请先将这些设置同步到 `compose.image.yaml`。

```bash
docker compose -f compose.image.yaml pull &&
  cp -n compose.yaml compose.before-image.yaml &&
  cp compose.image.yaml compose.yaml &&
  docker compose up -d
```

### 日常更新

使用 Compose 时，在原目录执行以下命令。更新前记下当前镜像摘要。

```bash
docker image inspect "$(docker compose images -q watch)" --format '{{json .RepoDigests}}'
docker compose pull && docker compose up -d
docker compose ps
```

使用 Docker Run 时，先拉取新镜像，成功后执行 `docker stop pathfinder && docker rm pathfinder`，再运行上面的 `docker run` 命令，保留 `pathfinder-data:/data`。

回滚时，将 `:latest` 换成之前记录的 `@sha256:摘要` 或镜像页面列出的完整提交标签，再重新创建容器。旧版本地构建用户可用 `docker compose -f compose.before-image.yaml up -d --no-build` 恢复仍保留在本机的旧镜像。

## 补货通知与过滤

每个库存站点首次成功读取时推送符合规则的有货套餐汇总，普通重启不会重复发送。之后按补货和新增有货型号提醒。点击「立即推送当前库存」可手动获取汇总。列表搜索仅影响当前显示，修改 Telegram 提醒范围请使用「编辑规则」。

控制台为 DMIT、PPF 分别订阅 StockPing 的 /v1/stream，同时接收补货与售罄。首次订阅从接入时的序号开始，之后在 /data/state-站点ID.json 原子保存已处理的 seq、库存状态和 Telegram 待发队列。断开后按 2 至 60 秒退避重试，先通过 /v1/events 分页补漏，再从最后序号续接 SSE。心跳或数据持续 65 秒未收到时重连。补发消息显示原事件时间，可能已售罄。仅能补回上游实际记录的事件。Telegram 已接收但本地尚未确认时进程意外退出，仍可能重复发送。

控制台中的间隔仅控制库存快照校准。手动推送会额外读取当前快照。暂停期间的事件在同一站点恢复时也会补回，使用恢复时的规则。不要手动清空状态文件。终端旧版 watch.py 独立运行仍使用轮询。

### DMIT

DMIT 优先使用 StockPing，同 PID 数据优先取主源，保留 DMIT 中文网 https://stock.qixi.me/ 独有的套餐。默认每 120 秒校准，最短 60 秒。StockPing 快照失败或检查时间超过 90 秒时改用中文网，同一 PID 共享库存状态。备用源上游时间超过 10 分钟或不可解析时标为待核实，不参与库存变更或推送。SSE 单独掉线时，快照和事件补漏仍会继续。

官网定价页仅用于离线标签核对，不在后台定期访问。标签按地区、平台、网络系列解释，不代表实测路由或性能保证。官网缺货的套餐可能没有 PID，活动型号若官网目录未收录会标为推断。上游检查时间由第三方提供，可能滞后。

默认全地区、全线路抓取和提醒，包括洛杉矶、香港、东京与特价系列。库存列表支持地区、线路、状态和中文搜索的组合筛选，列表筛选不改变 Telegram 通知。选择「自定义规则」可以按完整型号设置包含、排除两个 Python 正则，不区分大小写。排除优先。关键词和正则同时生效。点击「预览匹配」查看每个套餐的筛选原因。改成「全部提醒」会忽略正则和关键词。

### PPF 补货

PPFlight 使用 StockPing 的公开产品清单 https://stockping.meowvps.com/v1/products?merchant=ppf ，默认每 60 秒校准一次。首次成功读取时汇总推送关注范围内的有货套餐，后续补货及新增有货型号才通知。中文地区、配置、线路和上游时间来自第三方，控制台和新发 Telegram 通知仅链接 PPFlight 官网套餐页，使用浏览器文本片段定位已显示的型号。如未显示，请手动选择提示的地区与线路，库存以商家为准。型号与 PID 映射见 labels.py，新加坡 Core S 还需匹配线路及价格。未知型号会标明缺少直达地址。线路未注明时不猜测。

「PPF 补货」支持地区、线路、库存和搜索筛选。要调整 Telegram 通知，请进「编辑规则」选择自定义，包含正则例如 `GLIDE|LIFT`，排除正则例如 `边角料`。已有旧版数据卷可在左侧 PPF 页面添加监控。

## 论坛与网页规则

| 方式 | 在控制台填写 | 提醒内容 |
| --- | --- | --- |
| NodeSeek | 全部提醒、自定义规则、VPS 出售 | 版块、标题、作者、北京时间、RSS 摘要、原帖链接 |
| RSS / Atom | 订阅源 URL | 新条目的标题、可用摘要、发现时间及链接 |
| 网页新链接 | 列表页 URL、文章路径前缀，如 /post- | 新出现的同域链接及标题 |
| 网页文字变化 | 网址、可选起止文字标记 | 两个标记之间的文本变化，展示更新后前 900 字。整页模式容易受日期和广告干扰 |

- 将示例中的 example.org 换成真实地址再启用。仅添加可信的公开来源。静态网页模式不执行 JavaScript，不处理登录或验证码。
- 检查间隔为 30 至 86400 秒。关键词用中文或英文逗号分隔，可以要求命中任意一项或全部关键词，排除优先。留空不限制。在「编辑规则」选择「自定义规则」可指定标题或正文、版块和作者。版块和作者分别按名称精确匹配，多个值任选其一。选择「全部提醒」将忽略其他筛选条件。VPS 出售模式仅检查交易区，严格模式可减少误报，也可能漏掉冷门品牌。
- 「预览匹配」最多显示 3 条，不会推送。论坛首次读取跳过已有内容。换来源、路径或监控范围会重新建立基线。更改关键词不会补发旧帖。暂停会保留待发队列。
- RSS 可能截断、更新延迟或只保留近期帖子。关键词判断、网络异常和发帖高峰可能造成误报或漏报。发送失败会重试，确认响应丢失时可能重复。

## 排查问题

| 现象 | 检查方法 |
| --- | --- |
| 网页无法打开 | 确认容器正在运行、SSH 隧道未关闭、本地端口空闲，浏览器使用 `http://127.0.0.1:8179/` |
| 收不到 Telegram | 确认机器人已完成私聊绑定，检查站点开关和规则预览，再点「立即推送当前库存」验证 |
| 库存显示待核实 | 查看最新通信时间和备用源数据时间，过期数据暂停触发变化提醒 |
| 日志消失 | 控制台日志保存在内存，满 200 条后下一条触发整批清空，重启也会清空。Docker 额外保留最多一个 256 KB 日志文件 |

## 开发与发布

在源码目录执行 `python -B -m unittest` 运行测试，Telegram 测试使用模拟服务。执行 `docker build -t pathfinder:local .` 可本地构建。主分支的应用、模板或镜像构建文件更新后，GitHub Actions 会运行测试、检查镜像默认站点，再发布 `latest` 和完整提交编号两个标签。仅修改 README 不触发镜像构建。

## 源码与许可

本项目公开提供源码供查看和下载。保留所有权利（All rights reserved），未授予开源许可。
