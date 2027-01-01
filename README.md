# Pathfinder 探路者

在一台 Linux VPS 上同时盯住 **DMIT、PPF 补货和 NodeSeek 新帖**。探路者把符合规则的内容发到 Telegram，附上套餐信息或帖子摘要和原文链接。添加站点、修改规则、绑定机器人都在 Web 控制台完成。

[Docker 镜像](https://github.com/users/HalfStepTatian/packages/container/package/pathfinder) · [Compose 文件](./compose.yaml) · [构建记录](https://github.com/HalfStepTatian/Pathfinder/actions/workflows/image.yml) · [升级与回滚](#升级与回滚)

| 监控对象 | 默认行为 | 可调整项 |
| --- | --- | --- |
| DMIT 补货 | StockPing 实时事件，每 120 秒校准快照，DMIT 中文网备用与交叉比对 | 地区、线路、型号、PID、价格关键词 |
| DMIT 官方公告 | 每 300 秒直连 `dmit.news/feed.xml` 官方 RSS | 关键词筛选、检查间隔 |
| PPF / PPFlight | 官方 API 每 15 秒检查，StockPing SSE 备用 | 中文标签、型号正则、关键词 |
| 全网 47+ 商家 | `type="stockping"` 一键接入 V.PS、搬瓦工、GoMami、斯巴达、RackNerd 等 | 商家 ID、中文地区/线路标签、正则筛选 |
| NodeSeek | 每 60 秒检查全站 RSS，首次跳过已有帖子 | 版块、作者、正文、VPS 出售模式 |
| 其他网站 | 按需添加，示例默认关闭 | RSS、Atom、网页新链接、指定文字变化 |

## 用 Docker 镜像部署

公开镜像为 `ghcr.io/halfsteptatian/pathfinder:latest`，可匿名拉取。当前支持 **Linux x86-64（amd64）与 ARM64（arm64）**，内置 `/healthz` 健康检查端点、`HEALTHCHECK` 及进程/内存资源上限。镜像内置默认站点，首次安装无需下载源码或准备配置目录。以下两种方式任选一种，避免重复通知。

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

## 环境变量与 Web 全量配置

所有运行参数均同时支持 **环境变量** 与 **Web 控制台「系统设置」页在线热更新**。默认优先级为 `Web 配置 > 环境变量 > 默认值`；若希望严格遵循容器声明（IaC），设置 `PF_ENV_OVERRIDE=true` 即可锁定已配置的环境变量项。

| 环境变量 | 默认值 | Web 对应项 | 说明 |
| --- | --- | --- | --- |
| `PF_ADMIN_PASSWORD` | — | 初始化登录密码 | 仅首次启动且无管理员配置时自动初始化（12–200 字符） |
| `PF_TG_TOKEN` / `PF_TG_CHAT_ID` | — | Telegram 通知 | 仅首次启动且未绑定时自动完成绑定（支持负号群组/频道 ID） |
| `PF_TG_BOT_NAME` | `环境变量绑定` | Telegram 机器人名 | 可选展示名称 |
| `PF_SITES_JSON` | — | 站点与规则（导入/导出） | 仅首次启动且无 `sites.json` 时批量初始化站点 |
| `PF_DMIT_INTERVAL` / `PF_NS_INTERVAL` / `PF_DMIT_NEWS_INTERVAL` | `120` / `60` / `300` | 站点间隔 | 首次使用内置模板时的默认轮询秒数 |
| `PF_ENV_OVERRIDE` | `false` | 系统设置锁定状态 | 设为 `true` 时强制锁定环境变量，禁止 Web 覆写 |
| `PF_TZ_OFFSET` | `8` | 时区偏移（UTC 小时） | `-12` 至 `14` |
| `PF_SESSION_TTL` | `43200` | 登录会话有效期（秒） | `300` 至 `604800` |
| `PF_PANEL_REFRESH` | `10` | 面板自动刷新间隔（秒） | `5` 至 `120`，保存后立即生效 |
| `PF_LOG_LIMIT` | `200` | 内存日志条数上限 | `50` 至 `2000` |
| `PF_HTTP_TIMEOUT` | `18` | HTTP 请求超时（秒） | `5` 至 `60` |
| `PF_SEND_INTERVAL` | `1.2` | Telegram 发送间隔（秒） | `0.5` 至 `30` |
| `PF_MAX_PENDING` | `100` | 单站点待发队列上限 | `10` 至 `500` |
| `PF_ALLOW_PRIVATE_URLS` | `false` | 允许监控内网地址 | 设为 `true` 后允许监控局域网/本地服务 |
| `PF_NOTIFY_STYLE` | `card` | 补货通知卡片样式 | `card`（精简卡片+底部原生抢购/测速按钮）或 `detail`（详细卡片） |
| `PF_NOTIFY_SOLDOUT` | `true` | VPS 售罄同步通知 | 有货变为缺货时推送售罄卡片与查看详情按钮（新收录缺货套餐不误报） |
| `PF_RESTOCK_COOLDOWN` | `60` | 同款补货防抖冷却（秒） | `0` 至 `86400`，防止短时间内反复补货/售罄刷屏 |
| `PF_QUIET_HOURS` | — | 静音时段 | `HH:MM-HH:MM`（支持跨午夜，如 `23:00-07:00`），留空关闭 |
| `PF_QUIET_MUTE_RESTOCK` | `false` | 静音时段延后补货 | 默认 `false`（补货提醒穿透静音时段） |
| `PF_HEALTH_ALERT` | `true` | 站点异常告警与恢复 | 连续失败 5 次向默认机器人发一次告警，恢复后发一次恢复通知 |
| `PF_DMIT_STOCKPING_BASE` | `https://stockping.meowvps.com/v1/` | StockPing API 根地址 | 主源 API 根地址 |
| `PF_DMIT_BACKUP_URL` | `https://stock.qixi.me/api/state` | DMIT 备用接口 | 备用源 API 地址 |
| `PF_DMIT_NEWS_RSS` | `https://dmit.news/feed.xml` | DMIT 官方公告 RSS | 官方公告订阅地址 |
| `PF_PPF_OFFICIAL_URL` | `https://www.ppflight.com/api/public/v1/stock` | PPF 官方库存 API | PPF 官方接口地址 |
| `PF_NODESEEK_RSS` | `https://rss.nodeseek.com/` | NodeSeek RSS | NodeSeek 订阅地址 |
| `PF_DATA_DIR` / `PF_HOST` / `PF_PORT` | `/data` / `0.0.0.0` / `8179` | — | 部署路径与监听地址/端口 |

Telegram 绑定同时支持 **多机器人管理与按内容精准订阅**（每个机器人可独立设为「只接收选中的内容」，例如 2 号补货机器人只勾 `DMIT 补货` + `PPF 补货`，1 号机器人只勾 `NodeSeek`；支持多机器人同时订阅同一站点且各自独立限流）、**私聊链接配对** 与 **直填 Token & Chat ID**，也可通过 `PF_BOTS_JSON` 环境变量一次性初始化多个机器人。新建机器人只需在 Telegram 向 `@BotFather` 发送 `/newbot` 获取 Token，再到控制台点击「＋ 添加补货专用机器人」粘贴即可。

NodeSeek 支持官网全部 13 个版块（日常、技术、情报、测评、交易、拼车、推广、生活、Dev、贴图、曝光、内版、沙盒）的可视化多选过滤与中英文别名兼容。

## 健康检查与补货历史

- **健康端点 `GET /healthz`**：返回服务运行时长、活跃站点数、机器人数量及各 SSE 流摘要（不含任何 Token、Chat ID、密码或敏感 URL），供 Docker `HEALTHCHECK` 与外部探针监控。
- **补货历史时间线**：自动将最近 300 条补货/售罄变动持久化到数据卷 `/data/history.json`（容器重启不丢失），支持在 Web 控制台按商家、动作与关键词筛选或一键清空。
- **防抖冷却与静音时段**：支持配置同款套餐补货冷却时间与跨午夜静音时段，静音期间非紧急消息仅暂缓不丢失。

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

### PPF / PPFlight

每 15 秒请求一次 [官方库存 API](https://www.ppflight.com/api/public/v1/stock)。官方建议每 30 秒查询，每个出口 IP 每分钟上限 6 次。单实例常规请求约 4 次，预览和手动推送共用缓存。收到 429 或 503 时遵守 Retry-After，多个实例请勿共用同一出口重复抓取。[接口说明](https://www.ppflight.com/faq-page.html)

以官方 PID 识别套餐。官方正常时，StockPing 只补充价格、配置、流量和线路，备用 SSE 不覆盖官方状态。接口异常时使用可核实 PID 的 StockPing 快照和实时事件，恢复后自动切回官方。官方暂停销售时不推送，暂不可用的记录不判定为售罄。轮询间隔内的短暂补货可能漏报。

同名套餐可能有多个 PID。新加坡 Core S 仅把可确认的 OVH 年付套餐匹配到 PID 90，PID 88 独立跟踪，缺少资料时标记待核实。旧版已知型号自动迁移，保留通知队列。官网套餐页如未定位，请按地区和线路选择。自定义规则可包含 `GLIDE|LIFT`、排除 `边角料`。页面搜索不改变通知范围。

### DMIT

DMIT 官网库存页（`www.dmit.io/pages/pricing` 与 `cart.php`）未提供公开库存 API 且受 Cloudflare 反爬保护，无法在普通 VPS 容器内免验证直连。因此探路者采用 **库存实时流 + 备用源交叉比对 + 官方公告 RSS 直连** 的组合：

- **库存监控**：优先使用 StockPing SSE 实时推送与 120 秒快照校准（支持单条滞后容错、库存余量与上次变动时间展示）；同时拉取 DMIT 中文网 https://stock.qixi.me/ 补充特价款并在双方均新鲜时做库存差异标注。备用源全部滞后时自动退避 10 分钟，避免频繁误报。控制台提供一键「检测数据源」可实时查看 VPS 到主/备源、官方公告 RSS 及官网的连通状态。
- **官方公告直连**：内置 `DMIT 官方公告` 站点，每 300 秒直连官方 RSS（`https://dmit.news/feed.xml`），第一时间推送线路调整、活动、维护及服务变更。
- **官网标签离线核对**：内置常规型号及常见特价系列 PID 映射。如需同步官网最新定价页，可在本地浏览器保存定价页 HTML 后运行 `python labels.py sync pricing.html` 离线比对差异，不在后台抓取官网。

默认全地区、全线路抓取和提醒，包括洛杉矶、香港、东京与特价系列。库存列表支持地区、线路、状态和中文搜索的组合筛选，列表筛选不改变 Telegram 通知。选择「自定义规则」可以按完整型号设置包含、排除两个 Python 正则，不区分大小写。排除优先。关键词和正则同时生效。点击「预览匹配」查看每个套餐的筛选原因。改成「全部提醒」会忽略正则和关键词。

DMIT 使用 StockPing SSE，断线后按事件序号分页补漏，间隔设置只控制快照校准。回放通知可能已售罄。事件补漏受上游记录范围限制，发送成功但本地未确认时可能重复通知。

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
