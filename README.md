# 成电「晚安成电」自动打卡（PC 微信自动化脚本 + keeper 定时）

本目录是一个 **PC 微信自动打卡脚本**，内置 Python 运行时，使用 keeper 守护定时任务。

> 本 GitHub 仓库是源码仓库（不含 `runtime\` 内置运行环境和 `test\` 等本地测试产物）。  
> 直接使用请到 [Releases](https://github.com/Clare2008/good_night_UESTC/releases) 下载完整安装包 `UESTC-AutoCheckin.zip`；从源码运行需自行安装 Python 依赖。

## 快速开始：立即打一次卡

1. 把压缩包完整解压到一个固定目录（如 `D:\UESTC-AutoCheckin`），不要只解压部分文件。
2. 确保 **PC 微信 4.x 已登录**，并且电脑能打开「成电智慧学工」小程序（首次打开会自动完成初始化）。
3. 双击 `check.bat`。
   - 压缩包已**内置** Python 3.14 运行时与全部依赖（`runtime\python`，含 `mitmproxy`、`uiautomation`），**不需要安装 Python、pip 或联网装依赖**，解压后即可离线运行脚本本体。
   - 脚本会临时启动本地代理、信任临时 CA、自动操作 PC 微信打开「成电智慧学工 → 应用中心 → 晚安成电」、抓取短期票据与坐标并直接提交打卡。
   - 结束后（无论成功失败）自动恢复系统代理、移除临时 CA、停止代理、清理敏感状态文件。
4. 控制台会打印结果，成功时显示「打卡成功 ✅」并复核「有效打卡」状态；如果今天已打过卡，会提示无需重复提交。

> 要求：Windows 10/11、PC 微信 4.x 已登录、能访问打卡站点。（脚本运行本身不需要额外安装 Python/依赖；只需完整解压压缩包，勿删除 `runtime` 目录。）
> 首次在新电脑运行如遇微信版本过旧，请先更新 PC 微信。

## 每晚 21:10 自动打卡（keeper 定时守护）

压缩包内置了原版 `keeper`（`keeper\`）和调度器 `bridge\scheduler.py`。解压到固定目录后（不要移到别的路径）：

1. 双击 `setup_schedule.bat` 运行一次安装脚本。它会：
   - 生成 `keeper\keeper.ini`，让 keeper 以无窗口方式守护 `runtime\python\python.exe bridge\scheduler.py`；
   - 在「当前用户 → 启动」文件夹创建 `UESTC-AutoCheckin-Keeper.lnk` 开机自启快捷方式；
   - 立即启动 keeper（若本机已有 keeper 进程在运行则不会重复启动，只更新配置）。
2. 之后保持 PC 微信登录、电脑开机（不要休眠/锁屏更好），scheduler 会在**每天 21:10**自动调用打卡流程：
   - 如果 21:10 时电脑关机/休眠，启动后只要还在当天打卡时段内（默认到 23:30）且当天未成功，会自动补跑；
   - 单日最多尝试 3 次，每次失败间隔 10 分钟重试；
   - 当天成功后不会重复跑，等次日 21:10；
   - 日志在 `logs\scheduler.log`，状态在 `logs\scheduler_state.json`。
3. 如果本机原本就有另一个 keeper 在跑（例如全局的 keeper），`setup_schedule.bat` 不会杀它；需要自行停止旧 keeper，或手动运行本目录的 `keeper\keeper.exe` 来加载本目录 `keeper.ini`。

## 命令行用法

```powershell
# 立即执行一次打卡（等价于双击 check.bat）
.\check.bat

# 不自动操作微信，手动在微信中打开「晚安成电」（脚本自动抓票、提交、清理）
.\check.bat --manual

# 可选：用 Edge/默认浏览器打开带票页面（仅预览，不会自动点击；自动打卡请用默认 API 模式）
.\check.bat --mode browser

# 只打印带票 URL（含敏感票据）
.\check.bat --mode url

# 异常中断后清理代理 / 证书 / 残留进程
.\runtime\python\python.exe .\bridge\bridge.py cleanup
```

脚本内部实现与更多参数见 `bridge/README.md`。

## 目录说明

| 路径 | 说明 |
| --- | --- |
| `check.bat` | 一键立即打卡入口 |
| `setup_schedule.bat` / `setup_schedule.ps1` | 一键配置 keeper + 开机自启 + 每晚 21:10 自动打卡 |
| `bridge/` | PC 微信 + 本地代理自动化脚本（`bridge.py`、`mitm_addon.py`、`run_mitmdump.py`、`scheduler.py`、`requirements.txt`、`README.md`） |
| `keeper/` | 内置 keeper 可执行文件及源码（用于守护 scheduler） |
| `runtime/python/` | 内置 Python 3.14 运行时 + 全部第三方依赖（离线可用） |
| `logs/` | 运行后生成：`scheduler.log`、`scheduler_state.json` |
| `docs/` | 站点逻辑与方案验证分析 |
| `README.md` | 本说明 |

## 注意事项

- 票据短期有效，脚本现取现用；不要保存/传播控制台或带票 URL。
- 脚本只针对 Windows；系统代理在运行期间会临时切换到本地代理，结束时自动恢复。
- 仅用于本人账号；请遵守学校与微信的相关规定。
- 压缩包已内置运行环境，首次运行不再安装依赖；网络只需要用于访问打卡站点与微信小程序。
- 如需开发调试且想用系统 Python，可设置环境变量 `CHECK_PYTHON` 指向带依赖的 python.exe，再运行 `check.bat`。
