# 方案 A 验证记录：PC 微信小程序 + 本地代理桥接

- 验证日期：2026-12-16
- 环境：Windows 11；PC 微信（原 4.2.1 提示过旧，更新后可用）；Edge；mitmproxy 12.3.2（本机 127.0.0.1:8899）
- 目标：验证能否从 PC 微信小程序拿到 `sessionId + checkinTicket`，交给 Edge 页面完成打卡

## 结论

**可行，已端到端跑通。**

## 实测流程

1. PC 微信登录后，在微信搜索框搜「成电智慧学工」→ 打开小程序 → 应用中心搜索「晚安成电」→ 打开应用。
2. 本地 mitmproxy 抓到（已脱敏）：
   - `POST https://jzsz.uestc.edu.cn/platform-app/api/auth/check-bind`（登录绑定/会话建立，返回 `sessionId` 并下发 `Set-Cookie: SESSION=…`）
   - `GET https://jzsz.uestc.edu.cn/platform-app/api/auth/user-info`
   - `POST https://jzsz.uestc.edu.cn/platform-app/api/auth/checkin-ticket` → 200，`{ ok:true, code:0, data:{ ticket:"<43 字符>" } }`
   - 小程序 webview 加载的 H5 地址（query 部分）：
     `https://jzsz.uestc.edu.cn/daily-checkin-h5/index.html?sessionId=<…>&checkinTicket=<…>#/pages/student/report-today/home/index`
3. 小程序 webview 内的 H5 自己调了：
   - `GET /daily-checkin/api/checkin-schedule/effective`（`studentCheckinStartOffsetMinute=1260`、`end=1410`，即 21:00–23:30）
   - `GET /daily-checkin/api/student-checkin-record/today`（当时 `recordStatusCode=PENDING`）
   - `GET /daily-checkin/api/map/reverse?lat=30.79589&lng=103.90256`（反查地址为成都市郫都区一带，坐标来自微信 webview 的浏览器定位）
4. 用抓到的 query 拼出 Edge 可打开的地址（坐标通过 H5 支持的 hash query 传入，与小程序 getLocation 的回填方式一致）：

   ```
   https://jzsz.uestc.edu.cn/daily-checkin-h5/index.html?sessionId=<…>&checkinTicket=<…>#/pages/student/report-today/home/index?latitude=30.79589&longitude=103.90256
   ```

5. 用 bsk 在 Edge 中打开该地址：页面正常登录，显示「请打卡」与「打卡时间：每天21:00-23:30」，**没有出现「请使用微信小程序」弹窗**。
6. 在 Edge 中点击「请打卡」→ 出现「确认打卡 / 是否确认打卡？」→ 点击「确定」：
   - 抓包：`POST /daily-checkin/api/student-checkin-record/checkin?` → HTTP 200，`{"code":0,"msg":"操作成功","data":true,"ok":true}`
   - 页面状态变为「有效打卡（2026-12-16 (周三)）」

## 关键点与限制

- **票据是短期凭证**：本次从取得 ticket 到在 Edge 提交约 3–4 分钟，成功；自动化必须“现取现用”，不能缓存到第二天。
- **需要 PC 微信处于登录状态并运行**，且小程序可正常打开（版本过旧时要在微信里更新）。
- **需要本地代理 + 受信任 CA 才能抓包**：本次临时设置了系统代理并信任 mitmproxy 根证书，验证后已全部恢复/清理。
- **坐标**：本次坐标是微信 webview 的定位结果，通过 hash query 传给 H5 后被服务端接受并成功打卡；在 Edge 直接用浏览器定位可能不同，所以在桥接方案里最好复用小程序侧实际拿到的坐标（不要伪造）。
- **环境恢复**：系统代理已恢复为原值（PAC `http://127.0.0.1:26561/pac`，ProxyEnable=0），mitmproxy 测试 CA 已从当前用户受信任根存储删除，mitmdump 已停止，bsk 会话已关闭；含 `sessionId / checkinTicket` 的抓包文件已删除。

## 自动化落地建议

- **桥接器**（Python/Node 小工具）：
  1. 启动本地 HTTPS 代理，只对 `jzsz.uestc.edu.cn` 做记录/转发；
  2. 定时或由脚本唤起 PC 微信小程序页面（可用 UI 自动化打开「成电智慧学工 → 应用中心 → 晚安成电」）；
  3. 抓到含 `sessionId`、`checkinTicket` 的 H5 index URL 与 `map/reverse` 的经纬度，写入本地最新状态文件（仅本机）；
  4. 脚本抓到票据后直接调用打卡接口提交（可选 `--mode browser` 仅用浏览器打开预览）。
- 最终实现采用 API 直接提交，不再依赖浏览器扩展；`check.bat` 默认走此路径。

> 可移植实现已提供：`uestc-checkin/bridge/`（`bridge.py` + `mitm_addon.py` + `README.md`），
> 在本机实测了「自动打开微信小程序 → 抓票/抓坐标 → 今日状态预检（已打卡跳过）→ 恢复代理/移除 CA/清理」全链路。
