# NS论坛监控

默认只启用 NodeSeek 交易区出售帖。一个容器可同时监控多个网站，共用一个 Telegram 私聊，站点有各自的检查间隔、去重记录和待发队列。无需开放端口。使用 Linux VPS、Docker Engine 和 Docker Compose v2。VPS 需要能访问镜像仓库、目标网站及 Telegram API。

## 首次部署

将仓库克隆到 VPS，或下载 ZIP 后解压。进入包含 compose.yaml 的项目目录，在 SSH 中执行以下命令。如果之前已运行旧版 ns-watch，先用 sudo systemctl disable --now ns-watch 停止旧版，避免双份推送。旧版状态不会自动迁移。

```bash
docker compose config -q
docker compose build
docker compose run --rm watch preview
docker compose run --rm watch setup
```

预览每站最多展示三条匹配，不发消息，也不修改记录。匹配 0 条并不代表读取失败。配对前用 Telegram 官方 [@BotFather](https://t.me/BotFather) 的 /newbot 创建专用机器人。已有空闲机器人也可以使用。请在交互式 SSH 终端运行 setup，粘贴 Token（不回显），按提示私聊机器人发送配对码。收到测试消息后输入 y 确认。无需手查 Chat ID。

```bash
docker compose up -d
docker compose logs --tail=50 -f watch
```

看到「首次建立基线」表示读取成功，首次跳过存量内容。Ctrl+C 只退出日志查看。容器随 Docker 服务启动，手动停止后用 docker compose up -d 恢复。

## 添加站点

修改 config/sites.json。文件是 JSON 数组，不能加注释或尾逗号。复制相应模板，改成真实网址，给每个站点不同的 id 和 name，把 enabled 改成 true。保留现有开关便可继续监控 NS。修改后执行以下命令，无需重新构建镜像。

```bash
docker compose run --rm watch preview
docker compose restart watch
docker compose logs --tail=50 watch
```

| 类型 | 检查内容 | 配置要点 |
| --- | --- | --- |
| nodeseek | 公开 RSS 的交易区 VPS 出售帖 | 不限品牌。strict 改成 true 可减少无关卖帖，也可能漏掉冷门品牌 |
| feed | RSS 2.0 或 Atom 新条目 | url 填订阅地址。按 guid、id 或链接去重，附订阅摘要 |
| links | 公开静态列表的新链接 | url 填列表页，path_prefix 填文章路径开头，如 /post-。只取同域链接，推送链接文字及网址，不抓全文 |
| page | 公开静态网页的文字变化 | start 与 end 是网页中实际出现的前后文字，不是 CSS 选择器。去掉两个字段会比较整页，容易受日期、广告影响。推送变化后的文本前 900 字 |

- id 仅使用小写英文、数字、下划线或短横线。换站或换监控对象时使用新 id 建立新基线。只改关键词不会补发旧帖。
- interval 单位为秒，取值 30 到 86400。include 数组为空时不限制关键词，否则命中任意一个即可。exclude 命中任何一个即排除。忽略大小写及空白。page 模式匹配变化后的区域，其他模式匹配标题和摘要。
- 网页模式按 UTF-8 读取，可加 "encoding": "gb18030"。仅配置可信公开网址。无法执行网页 JavaScript、登录、绕过验证码或读取隐藏内容。动态网页建议提供官方 RSS 或公开接口以便适配。请遵守各站访问规则。
- NS 发送标题、作者、北京时间、RSS 摘要和原帖链接，其他站点显示发现时间。公开 RSS 可能截断或延迟，本次 NS 实测只保留最近 20 条。关键词判断可能误报或漏报。links 模式若每次 URL 的参数都变化，可能产生重复提醒。
- 初次成功读取后才开始监控。失败时自动延后重试，发送失败保留队列，极端情况下可能重复。停用站点会暂停其队列。默认每站保留最近 5000 个条目标识，page 只比较上次内容。
- 凭据以明文保存在 Docker 命名卷 /data/bot.json 中，仅容器用户和具备管理权限者可读。不要公开数据卷。不要运行 docker compose down -v，否则会清除绑定和状态。保持项目目录名不变，更新时保留自定义 config。重新绑定前先 docker compose stop watch，再运行 setup 和 up -d，未发队列也会发给新收件人。
- 排错先查看 docker compose logs --tail=100 watch。401 检查 Token，409 检查 webhook 或机器人冲突，429 等待退避。若配置目录权限不足，确保容器 UID 10001 可以读取 config/sites.json。自测可在未修改示例配置的解压目录运行 python3 -B test_watch.py。
