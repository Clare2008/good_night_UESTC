# AGENTS.md — Keeper 项目开发指南

为在此仓库工作的 AI 编码代理提供关键约定与常见陷阱。保持简洁，未覆盖的细节请直接阅读源码。

## 项目概览

- 原生 Win32 桌面应用（**非 MFC/ATL**），名为 "keeper"。
- 功能：托盘图标程序，定时检测若干外部进程是否存活，崩溃后自动重启，并通过托盘菜单切换其窗口显隐。
  - 默认监控目标：`server.exe`（`C:\26\ConsoleApplication1\x64\Release\server.exe`）
  - 默认监控目标：`webpowershell.exe`（`C:\26\webpowershell\x64\Release\webpowershell.exe`）
- 被守护进程的信息（窗口标题 `name`、进程名 `exe`、可执行文件路径 `path`、启动参数 `args`、无窗口标记 `hidden`、托盘菜单显示名 `menu`）从配置文件 `keeper.ini` 读取，启动时由 `LoadConfig()` 加载；进程数量由 `[processN]` 节的数量决定，文件缺失时回退到内置默认值。
- 两类被守护进程：
  - **带窗口**（默认）：`CREATE_NEW_CONSOLE` 启动，`Sleep(1000)` 后 `FindWindowW(name)` 找窗口，托盘菜单可切换其显隐；
  - **无窗口后台**（`hidden=1`，如 `bsk daemon`）：`CREATE_NO_WINDOW` 启动、不找窗口、不出现在切换菜单里，存活判断改用 `CreateProcessW` 返回的进程句柄（避免同名短命进程误判）。
- 单文件应用：所有逻辑在 `WindowsProject1.cpp`（约 400 行）。入口 `wWinMain`，自定义托盘消息 `WM_TRAYICON`。
- 主窗口默认隐藏（`WS_EX_TOOLWINDOW` + `SW_HIDE`），仅通过系统托盘交互。

## 构建

- 项目配置：Visual Studio 2022（`PlatformToolset=v143`），Windows SDK `10.0`，平台 `Win32`/`x64`，配置 `Debug`/`Release`。
- **本机当前没有 VS/MSBuild**（`vswhere` 无注册、无 `cl.exe`/`rc.exe`），实际可用的是 MSYS2 UCRT64 的 `g++`/`windres`（GCC 16.x）。
- 一键构建：运行仓库根目录的 `build.bat`。它优先查找 MSBuild（VS 环境），找不到则回退到 MinGW：
  - MinGW 路径：`g++ -municode -mwindows -O2 -static WindowsProject1.cpp res.o -o keeper.exe -lshell32`
  - `WindowsProject1.rc` 是 UTF-16，需先转成 UTF-8 并加 `#pragma code_page(65001)` 再交给 `windres` 编译（`build.bat` 已内置该步骤）。
- 在装有 VS 的机器上也可用 MSBuild：
  ```powershell
  msbuild WindowsProject1.sln /p:Configuration=Release /p:Platform=x64
  ```
- MSBuild 输出默认位于 `$(SolutionDir)$(Platform)\$(Configuration)\`（如 `x64\Release\`）；仓库中 `WindowsProject1\x64\` 下是早期构建留下的旧产物。`build.bat` 的 MinGW 输出为 `keeper.exe`。
- ⚠️ `.vscode/` 里的 `C_Cpp_Runner` 配置指向 `gcc/g++`，且 `msvcBatchPath` 指向不存在的路径，**仅用于该扩展的快速运行，不代表真实构建**。

## 约定

- **全部宽字符**：`WCHAR`/`std::wstring`；Win32 API 一律用 `W` 后缀（`CreateWindowExW`、`Shell_NotifyIconW` 等）。
- **文件编码**：`WindowsProject1.cpp` 为 **UTF-8 带 BOM**（含中文注释）；`WindowsProject1.rc` 为 **UTF-16 LE**。编辑时必须保留原编码，否则中文注释/资源会乱码。
- 无 MFC；窗口类手工注册（`MyRegisterClass`），消息循环手工编写。
- 全局状态：`hInst`、`g_processes`/`g_serverWnd`（`std::vector`，与配置一一对应）、`szTitle`/`szWindowClass`。

## 常见陷阱

- 被守护进程不再硬编码：进程数量由 `keeper.ini` 的 `[processN]` 节数量决定（最多 32 个），默认值在 `LoadConfig()` 内，实际配置在 `keeper.ini`（与 exe 同目录）。修改路径/数量请改 `keeper.ini`，不要改代码里的默认值除非想改回退行为。
- `StartServerProcess` 对带窗口进程用 `FindWindowW` 按窗口标题查找，且 `CreateProcessW` 后 `Sleep(1000)` 等窗口出现——时序敏感；`hidden=1` 的后台进程走另一条分支（`CREATE_NO_WINDOW`，不找窗口，返回进程句柄）。
- `CreateProcessW` 的 `lpCommandLine` 必须是可写缓冲区（代码里用 `std::wstring` + `&cmdline[0]`），并且参数要带引号包住 exe 路径。
- 存活判断优先用 `g_procHandles` 里的进程句柄（`GetExitCodeProcess == STILL_ACTIVE`）；只有没拉起过/句柄已失效时才回退到按 exe 名扫描——否则像 `bsk.exe` 这种会被 CLI 客户端短暂占用名字的进程会误判为“还活着”。
- 启动失败有 15 秒退避（`g_lastAttempt` + `GetTickCount`），避免每 3 秒反复拉起；本机 `GetTickCount64` 在 MinGW 下可能未声明，用 `GetTickCount` 的 DWORD 差值比较。
- `StartServerProcess` 用 `FindWindowW` 按窗口标题查找，且 `CreateProcessW` 后 `Sleep(1000)` 等窗口出现——时序敏感。
- `SetTimer(hWnd, TIMER_ID, 3000, ...)` 实际 3 秒一次，注释却写"每秒检测一次"——以代码为准。
- 无控制台窗口（`/SUBSYSTEM:WINDOWS`），调试输出用 `OutputDebugStringW` + DebugView/调试器查看。
- `WindowsProject1.rc` 是 UTF-16 LE；`windres` 无法直接处理（报 `invalid preprocessing directive`），必须先转 UTF-8 并加 `#pragma code_page(65001)`。编辑 `.rc` 时**保持 UTF-16 LE 原编码**，转换交给 `build.bat`。
