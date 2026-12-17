# 晚安成电 · PC 微信自动打卡桥接脚本

把「成电智慧学工 → 应用中心 → 晚安成电」这条链路自动化：用本地 MITM 代理抓取小程序
打开 H5 时下发的短期 `sessionId` + `checkinTicket` 与定位坐标，然后直接调用打卡接口
完成打卡。

> 仅用于你自己的账号；票据是短期凭证，脚本每次运行时现取现用，不落盘复用（默认结束后删除）。

## 环境要求

- Windows 10 / 11（脚本用 Win32 API 操作微信窗口、系统代理和证书）
- PC 微信 4.x，已登录，且能打开「成电智慧学工」小程序
  （版本过旧时先在微信里更新）
- Python 3.10+（建议 3.12 及以上，64 位）
- 安装依赖（mitmproxy + uiautomation）：

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
```

如果使用根目录的 `check.bat` 安装包，它已内置 `runtime\python`（Python 3.14 + mitmproxy + uiautomation），
无需手动安装依赖。只有在源码目录自行搭建环境时才需要执行上面的 venv/pip 步骤，
或通过环境变量 `CHECK_PYTHON` 指定带依赖的 Python。

## 用法

```powershell
# 全自动（默认）：启动代理 → 驱动微信 → 抓票 → 直接调用打卡接口 → 清理
.\.venv\Scripts\python bridge.py run

# 不自动操作微信：脚本启动代理后，你在微信里手动打开「晚安成电」即可
.\.venv\Scripts\python bridge.py run --manual

# 可选：抓票后交给 Edge / 默认浏览器打开（仅打开页面，不会自动点击）
.\.venv\Scripts\python bridge.py run --mode browser

# 只打印带票 URL（含敏感票据，注意不要外传）
.\.venv\Scripts\python bridge.py run --mode url

# 异常中断后，手动恢复系统代理 / 删除临时 CA / 停 mitmdump
.\.venv\Scripts\python bridge.py cleanup
```

常用参数：

| 参数 | 说明 |
| --- | --- |
| `--mode api` | 默认；直接调 `/daily-checkin/api/student-checkin-record/checkin` 提交 |
| `--mode browser` | 拼好带坐标的带票 URL，用 Edge/默认浏览器打开；仅预览，需手动操作 |
| `--mode url` | 只打印带票 URL |
| `--manual` | 不自动点微信，只开代理并等待你手动打开小程序 |
| `--port 8899` | 本地代理端口（默认 8899） |
| `--timeout 90` | 等待抓票超时秒数（默认 90） |
| `--state-dir PATH` | 状态目录（默认 `~/.uestc-checkin-bridge`） |
| `--keep-state` | 结束后保留状态目录（**含 ticket/session 等敏感内容**） |

## 它做了什么

1. **启动代理**：`mitmdump --listen-host 127.0.0.1 -p 8899`，使用临时配置目录生成一次性 CA。
2. **信任 CA / 设置系统代理**：
   - 把 mitmproxy 根证书临时加入「当前用户 → 受信任的根证书颁发机构」，会自动点击 Windows 的「安全警告」确认框；
   - 备份并临时改写系统代理（`HKCU\...\Internet Settings`），并通知 WinINet 刷新。
3. **驱动 PC 微信**（键盘 + Windows UI Automation，不依赖窗口相对坐标）：
   - 用 `Ctrl+F` 聚焦微信搜索框，输入「成电智慧学工」；有最近使用记录时用方向键选中并回车直接打开；
   - **首次在一台新电脑上使用**：若没有最近使用记录，微信会打开「搜一搜」窗口，脚本通过 UIA 定位「成电智慧学工」小程序卡片并自动点击，无需先手动打开一次；
   - 进入小程序后先关闭旧窗口再重开，保证从「应用中心」开始；通过 UIA 在应用中心搜索框输入「晚安成电」并点击结果；
   - 只有 UIA 找不到控件时（如微信改版/无障碍关闭）才回退到相对坐标或 `--manual`。
4. **抓票**（`mitm_addon.py`）：
   - 从小程序加载 H5 的 `GET /daily-checkin-h5/index.html?sessionId=...&checkinTicket=...#...` 里取 `sessionId`、`checkinTicket`；
   - 从 `GET /daily-checkin/api/map/reverse?lat=&lng=` 取定位坐标与地址。
5. **提交**（`--mode api`）：
   - 先查 `/daily-checkin/api/student-checkin-record/today`，若已是 `CHECKED_IN` 则直接提示无需重复；
   - 否则带 `Cookie: SESSION=<sessionId>`、`X-Checkin-Ticket: <ticket>`、`platform: h5` 调打卡接口，
     body 为 `{latitude, longitude, reverseGeocode, clientTime, userAgent, coordinateSystemCode:"gcj02", accuracy, locationDurationMs, networkTypeCode, locationEnabled, locationAuthorized, locationAccuracy, errorMessage}`
     （必须带 `coordinateSystemCode`，否则服务端返回 4006「定位坐标系无效」）；
   - 成功后复核今日状态。
6. **清理（无论成功失败）**：恢复系统代理、删除加入的根证书、停止 mitmdump、删除状态目录。

## 注意与限制

- **票据短期有效**：脚本抓到票后立即提交；不要缓存到第二天。若失效（返回 46001–46003）重新运行即可。
- **微信定位**：坐标来自微信 web-view 的浏览器定位（`/api/map/reverse` 调用），脚本不伪造坐标；
  如果微信定位不到，抓包会缺少坐标而超时，请检查微信定位权限、系统定位、网络。
- **系统代理是全局临时改动**：运行期间其他程序也会走本地代理；脚本会在结束时恢复（含 PAC 设置）。
  异常强杀时请运行 `python bridge.py cleanup`。
- **CA 提示框**：Windows 信任根证书时会弹「安全警告」，脚本用 `BM_CLICK` 自动确认；某些安全软件可能拦截，请放行。
- **UI 自动化**：已改为键盘（Ctrl+F/方向键/回车）+ UI Automation（按控件名称/类型查找），对窗口大小、DPI、字体缩放不敏感；
  仅在 UIA 不可用时才会退回相对坐标。若微信版本改动导致自动操作仍失败，用 `--manual` 兜底（其余流程仍自动）。
- **不要外传状态目录 / 带票 URL**：其中含 `sessionId` 与 `checkinTicket`，默认结束后删除；`--keep-state` 请谨慎。

## 文件

| 文件 | 作用 |
| --- | --- |
| `bridge.py` | 主程序：代理启动/证书信任/系统代理/微信 UI 自动化/API 提交/清理 |
| `mitm_addon.py` | mitmproxy 插件：从流量提取票据与定位写入 `state.json` |
| `requirements.txt` | Python 依赖（mitmproxy） |

## 关于浏览器打开模式

- `--mode browser` 只负责用 Edge/默认浏览器打开带票 URL，不会自动点击页面；
- 原浏览器扩展已移除；自动打卡请使用默认的 `--mode api`（`check.bat` / keeper 调度均使用此模式）。
