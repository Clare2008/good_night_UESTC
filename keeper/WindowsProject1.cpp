// WindowsProject1.cpp : 定义应用程序的入口点。
//

#include "framework.h"
#include "WindowsProject1.h"
#include <shellapi.h>   // 托盘图标支持
#include <tlhelp32.h>   // 进程快照支持
#include <string>       // 字符串处理
#include <vector>       // 动态数组

#define MAX_LOADSTRING 100
#define WM_TRAYICON (WM_USER + 1)  // 自定义托盘消息
#define TIMER_ID 1                 // 定时器ID
#define IDM_TOGGLE_BASE 1000       // 切换窗口菜单项的起始 ID

// 被守护进程的配置信息（从 keeper.ini 读取）
struct ProcessConfig {
    std::wstring name;  // 窗口标题
    std::wstring exe;   // 进程名（用于进程检测）
    std::wstring path;  // 可执行文件完整路径
    std::wstring menu;  // 托盘菜单显示名（缺省时用 name）
    std::wstring args;  // 可选：启动参数（无窗口后台进程必备，如 daemon start --foreground）
    bool hidden = false; // true = 无窗口后台进程：CREATE_NO_WINDOW 启动、不找窗口、不提供切换菜单
};

// 全局变量
HINSTANCE hInst;                    // 当前实例句柄
WCHAR szTitle[MAX_LOADSTRING];      // 标题栏文本
WCHAR szWindowClass[MAX_LOADSTRING]; // 主窗口类名
std::vector<ProcessConfig> g_processes; // 被守护进程的配置列表
std::vector<HWND> g_serverWnd;          // 与配置对应的窗口句柄列表
std::vector<HANDLE> g_procHandles;      // 由本程序拉起的进程句柄（判断存活更可靠）
std::vector<DWORD> g_lastAttempt;       // 上次尝试启动的时间（失败退避，避免每 3 秒狂拉）

// 函数前向声明
ATOM MyRegisterClass(HINSTANCE hInstance);
BOOL InitInstance(HINSTANCE, int);
LRESULT CALLBACK WndProc(HWND, UINT, WPARAM, LPARAM);
void AddTrayIcon(HWND hWnd);
void RemoveTrayIcon(HWND hWnd);
BOOL IsProcessRunning(LPCWSTR processName);
BOOL IsGuardedProcessRunning(size_t index);
void UpdateTrayTooltip(HWND hWnd, const std::vector<BOOL>& running);
BOOL StartServerProcess(const ProcessConfig& cfg, int id);
void LoadConfig();


// 入口函数 wWinMain
int APIENTRY wWinMain(
    _In_ HINSTANCE hInstance,
    _In_opt_ HINSTANCE hPrevInstance,
    _In_ LPWSTR lpCmdLine,
    _In_ int nCmdShow)
{
    UNREFERENCED_PARAMETER(hPrevInstance);
    UNREFERENCED_PARAMETER(lpCmdLine);

    // 从配置文件读取被守护进程的信息
    LoadConfig();

    // 加载字符串资源
    LoadStringW(hInstance, IDS_APP_TITLE, szTitle, MAX_LOADSTRING);
    LoadStringW(hInstance, IDC_WINDOWSPROJECT1, szWindowClass, MAX_LOADSTRING);

    // 注册窗口类
    MyRegisterClass(hInstance);

    // 创建应用程序主窗口（隐藏）
    if (!InitInstance(hInstance, SW_HIDE)) {
        return FALSE;
    }

    // 加载快捷键表
    HACCEL hAccelTable = LoadAccelerators(hInstance, MAKEINTRESOURCE(IDC_WINDOWSPROJECT1));

    // 主消息循环
    MSG msg;
    while (GetMessage(&msg, nullptr, 0, 0)) {
        if (!TranslateAccelerator(msg.hwnd, hAccelTable, &msg)) {
            TranslateMessage(&msg);
            DispatchMessage(&msg);
        }
    }

    return (int)msg.wParam;
}


// 注册窗口类
ATOM MyRegisterClass(HINSTANCE hInstance)
{
    WNDCLASSEXW wcex;
    wcex.cbSize = sizeof(WNDCLASSEXW);

    // 窗口类样式和属性
    wcex.style = CS_HREDRAW | CS_VREDRAW;
    wcex.lpfnWndProc = WndProc;
    wcex.cbClsExtra = 0;
    wcex.cbWndExtra = 0;
    wcex.hInstance = hInstance;
    wcex.hIcon = LoadIcon(hInstance, MAKEINTRESOURCE(IDI_WINDOWSPROJECT1));
    wcex.hCursor = LoadCursor(nullptr, IDC_ARROW);
    wcex.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
    wcex.lpszMenuName = nullptr;
    wcex.lpszClassName = szWindowClass;
    wcex.hIconSm = LoadIcon(hInstance, MAKEINTRESOURCE(IDI_SMALL));

    return RegisterClassExW(&wcex);
}

// 创建隐藏窗口实例
BOOL InitInstance(HINSTANCE hInstance, int nCmdShow)
{
    hInst = hInstance;

    // 创建无任务栏显示的窗口
    HWND hWnd = CreateWindowExW(
        WS_EX_TOOLWINDOW,      // 扩展样式
        szWindowClass,
        szTitle,
        WS_OVERLAPPEDWINDOW,
        CW_USEDEFAULT, 0,
        CW_USEDEFAULT, 0,
        nullptr,
        nullptr,
        hInstance,
        nullptr
    );

    if (!hWnd) return FALSE;

    ShowWindow(hWnd, SW_HIDE); // 确保窗口隐藏
    UpdateWindow(hWnd);

    return TRUE;
}


// 窗口消息处理
LRESULT CALLBACK WndProc(HWND hWnd, UINT message, WPARAM wParam, LPARAM lParam)
{
    switch (message)
    {
    case WM_CREATE:
        AddTrayIcon(hWnd);          // 初始化托盘图标
        SetTimer(hWnd, TIMER_ID, 3000, nullptr); // 每秒检测一次进程
        break;

    case WM_TIMER:
        if (wParam == TIMER_ID)
        {
            // 检测所有被守护进程
            std::vector<BOOL> running(g_processes.size(), FALSE);
            for (size_t i = 0; i < g_processes.size(); i++) {
                running[i] = IsGuardedProcessRunning(i);
            }

            UpdateTrayTooltip(hWnd, running);

            // 自动重启逻辑
            for (size_t i = 0; i < g_processes.size(); i++) {
                if (running[i]) continue;

                // 启动失败时退避 15 秒，避免每 3 秒反复拉起
                DWORD now = GetTickCount();
                if (i < g_lastAttempt.size() && (DWORD)(now - g_lastAttempt[i]) < 15000U) continue;
                if (i < g_lastAttempt.size()) g_lastAttempt[i] = now;

                OutputDebugStringW(L"检测到服务未运行，尝试启动...");
                if (StartServerProcess(g_processes[i], (int)i)) {
                    OutputDebugStringW(L"服务启动成功");
                }
                else {
                    OutputDebugStringW(L"服务启动失败");
                }
            }
        }
        break;

    case WM_TRAYICON:
        if (lParam == WM_RBUTTONUP)
        {
            POINT pt;
            GetCursorPos(&pt);
            HMENU hMenu = CreatePopupMenu();

            // 为每个被守护进程生成切换窗口菜单项（显示名来自配置）
            // 后台进程（hidden）没有窗口可切，跳过
            int toggleCount = 0;
            for (size_t i = 0; i < g_processes.size(); i++) {
                if (g_processes[i].hidden) continue;
                const std::wstring& label = g_processes[i].menu.empty() ? g_processes[i].name : g_processes[i].menu;
                std::wstring item = L"切换窗口显示" + label;
                AppendMenuW(hMenu, MF_STRING, IDM_TOGGLE_BASE + (UINT)i, item.c_str());
                toggleCount++;
            }
            if (toggleCount > 0) {
                AppendMenuW(hMenu, MF_SEPARATOR, 0, NULL);  // 分隔线
            }
            AppendMenuW(hMenu, MF_STRING, 1, L"退出");

            SetForegroundWindow(hWnd);
            int cmd = TrackPopupMenu(hMenu, TPM_RETURNCMD, pt.x, pt.y, 0, hWnd, nullptr);

            // 处理切换窗口菜单项命令
            if (cmd >= IDM_TOGGLE_BASE && cmd < IDM_TOGGLE_BASE + (int)g_processes.size())
            {
                size_t idx = (size_t)(cmd - IDM_TOGGLE_BASE);
                if (idx < g_serverWnd.size() && g_serverWnd[idx])
                {
                    // 切换窗口显示状态
                    if (IsWindowVisible(g_serverWnd[idx]))
                    {
                        ShowWindow(g_serverWnd[idx], SW_HIDE);
                    }
                    else
                    {
                        ShowWindow(g_serverWnd[idx], SW_SHOW);
                        BringWindowToTop(g_serverWnd[idx]);  // 置顶窗口
                    }
                }
                else
                {
                    // 显示错误提示（可选）
                    NOTIFYICONDATAW nid = { sizeof(nid) };
                    nid.hWnd = hWnd;
                    nid.uID = 1;
                    nid.uFlags = NIF_INFO;
                    wcscpy_s(nid.szInfo, L"未找到目标窗口");
                    wcscpy_s(nid.szInfoTitle, L"操作失败");
                    nid.dwInfoFlags = NIIF_ERROR;
                    Shell_NotifyIconW(NIM_MODIFY, &nid);
                }
            }
            else if (cmd == 1)
            {
                PostQuitMessage(0);
            }

            DestroyMenu(hMenu);
        }
        break;

    case WM_DESTROY:
        KillTimer(hWnd, TIMER_ID);  // 清除定时器
        RemoveTrayIcon(hWnd);       // 移除托盘图标
        PostQuitMessage(0);
        break;

    default:
        return DefWindowProc(hWnd, message, wParam, lParam);
    }
    return 0;
}

// 托盘图标管理
void AddTrayIcon(HWND hWnd)
{
    NOTIFYICONDATAW nid = { sizeof(nid) };
    nid.hWnd = hWnd;
    nid.uID = 1;
    nid.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP;
    nid.uCallbackMessage = WM_TRAYICON;
    nid.hIcon = LoadIconW(hInst, MAKEINTRESOURCE(IDI_SMALL));
    wcscpy_s(nid.szTip, L"服务状态: 检测中...");
    Shell_NotifyIconW(NIM_ADD, &nid);
}

void RemoveTrayIcon(HWND hWnd)
{
    NOTIFYICONDATAW nid = { sizeof(nid) };
    nid.hWnd = hWnd;
    nid.uID = 1;
    Shell_NotifyIconW(NIM_DELETE, &nid);
}

// 进程检测逻辑
BOOL IsProcessRunning(LPCWSTR processName)
{
    HANDLE hSnapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (hSnapshot == INVALID_HANDLE_VALUE) return FALSE;

    PROCESSENTRY32W pe;
    pe.dwSize = sizeof(PROCESSENTRY32W);

    if (!Process32FirstW(hSnapshot, &pe)) {
        CloseHandle(hSnapshot);
        return FALSE;
    }

    BOOL isRunning = FALSE;
    do {
        if (_wcsicmp(pe.szExeFile, processName) == 0) {
            isRunning = TRUE;
            break;
        }
    } while (Process32NextW(hSnapshot, &pe));

    CloseHandle(hSnapshot);
    return isRunning;
}

// 更新托盘提示
void UpdateTrayTooltip(HWND hWnd, const std::vector<BOOL>& running)
{
    NOTIFYICONDATAW nid = { sizeof(nid) };
    nid.hWnd = hWnd;
    nid.uID = 1;
    nid.uFlags = NIF_TIP;

    std::wstring text;
    for (size_t i = 0; i < g_processes.size(); i++) {
        if (i > 0) text += L"\n";
        text += running[i] ? (L"运行中 (" + g_processes[i].exe + L")") : (L"未运行 (" + g_processes[i].exe + L")");
    }
    wcscpy_s(nid.szTip, text.c_str());

    Shell_NotifyIconW(NIM_MODIFY, &nid);
}
BOOL StartServerProcess(const ProcessConfig& cfg, int id)
{
    // CreateProcessW 的 lpCommandLine 必须是可写缓冲区
    std::wstring cmdline = L"\"" + cfg.path + L"\"";
    if (!cfg.args.empty()) cmdline += L" " + cfg.args;

    STARTUPINFOW si = { sizeof(si) };
    PROCESS_INFORMATION pi = { 0 };

    // 后台进程用 CREATE_NO_WINDOW：从源头上就不创建控制台窗口
    DWORD flags = cfg.hidden ? CREATE_NO_WINDOW : CREATE_NEW_CONSOLE;

    // 创建进程
    BOOL success = CreateProcessW(
        nullptr,          // 可执行文件由命令行首项给出
        &cmdline[0],      // 命令行（含参数）
        nullptr,          // 进程句柄不继承
        nullptr,          // 线程句柄不继承
        FALSE,            // 不继承句柄
        flags,            // 无窗口 or 新控制台
        nullptr,          // 使用父进程环境
        nullptr,          // 使用父进程目录
        &si,              // 启动信息
        &pi               // 进程信息
    );

    if (!success)
    {
        DWORD err = GetLastError();
        wchar_t buf[256];
        swprintf_s(buf, L"启动失败(%s)，错误代码: %u", cfg.exe.c_str(), err);
        OutputDebugStringW(buf);
        return FALSE;
    }

    CloseHandle(pi.hThread);

    if (cfg.hidden)
    {
        // 后台进程：没有窗口可找，保留进程句柄用于存活判断
        if (id >= (int)g_procHandles.size()) g_procHandles.resize((size_t)id + 1, nullptr);
        if (g_procHandles[id]) CloseHandle(g_procHandles[id]);
        g_procHandles[id] = pi.hProcess;
        if (id < (int)g_serverWnd.size()) g_serverWnd[id] = nullptr;
        return TRUE;
    }

    // 以下为带窗口进程的原有逻辑
    CloseHandle(pi.hProcess);
    Sleep(1000);
    g_serverWnd[id] = FindWindowW(NULL, cfg.name.c_str());
    if (g_serverWnd[id])
    {
        // 切换窗口显示状态
        if (IsWindowVisible(g_serverWnd[id]))
        {
            ShowWindow(g_serverWnd[id], SW_HIDE);
        }
        else
        {
            ShowWindow(g_serverWnd[id], SW_SHOW);
            BringWindowToTop(g_serverWnd[id]);  // 置顶窗口
        }
        return TRUE;
    }
    else
    {
        // 获取错误信息（调试用）
        DWORD err = GetLastError();
        wchar_t buf[256];
        swprintf_s(buf, L"启动后未找到窗口(%s)，错误代码: %u", cfg.exe.c_str(), err);
        OutputDebugStringW(buf);
        return FALSE;
    }
}

// 判断某个被守护进程是否存活：
//   - 由本程序拉起过的，用进程句柄判断（不受同名短命进程干扰，例如 bsk 的 CLI 客户端）
//   - 尚未拉起/句柄已失效时，回退到按进程名扫描
BOOL IsGuardedProcessRunning(size_t index)
{
    if (index >= g_processes.size()) return FALSE;

    if (index < g_procHandles.size() && g_procHandles[index])
    {
        DWORD code = 0;
        BOOL alive = GetExitCodeProcess(g_procHandles[index], &code) && code == STILL_ACTIVE;
        if (!alive)
        {
            CloseHandle(g_procHandles[index]);
            g_procHandles[index] = nullptr;
        }
        return alive;
    }

    return IsProcessRunning(g_processes[index].exe.c_str());
}

// 从 keeper.ini 读取被守护进程的配置；缺失时使用默认值
void LoadConfig()
{
    // 配置文件与可执行文件位于同一目录
    WCHAR exePath[MAX_PATH] = { 0 };
    GetModuleFileNameW(nullptr, exePath, MAX_PATH);
    std::wstring iniPath(exePath);
    size_t pos = iniPath.find_last_of(L'\\');
    if (pos != std::wstring::npos) {
        iniPath = iniPath.substr(0, pos + 1) + L"keeper.ini";
    }
    else {
        iniPath = L"keeper.ini";
    }

    // 内置默认值（无配置文件或某项缺失时使用）
    struct DefaultProc { const WCHAR* name; const WCHAR* exe; const WCHAR* path; };
    const DefaultProc defaults[] = {
        { L"server", L"server.exe", L"C:\\26\\ConsoleApplication1\\x64\\Release\\server.exe" },
        { L"PowerShell Web Server", L"webpowershell.exe", L"C:\\26\\webpowershell\\x64\\Release\\webpowershell.exe" }
    };
    const int defCount = sizeof(defaults) / sizeof(defaults[0]);

    g_processes.clear();
    g_serverWnd.clear();
    g_procHandles.clear();
    g_lastAttempt.clear();

    const int MAX_PROCESS = 32;
    WCHAR buf[1024];
    WCHAR section[32];
    for (int i = 1; i <= MAX_PROCESS; i++)
    {
        swprintf_s(section, L"process%d", i);

        // 该节不存在则停止扫描
        if (GetPrivateProfileStringW(section, NULL, L"", buf, 1024, iniPath.c_str()) == 0) {
            break;
        }

        ProcessConfig cfg;
        const DefaultProc* def = (i - 1 < defCount) ? &defaults[i - 1] : nullptr;

        GetPrivateProfileStringW(section, L"name", def ? def->name : L"", buf, 1024, iniPath.c_str());
        cfg.name = buf;
        GetPrivateProfileStringW(section, L"exe", def ? def->exe : L"", buf, 1024, iniPath.c_str());
        cfg.exe = buf;
        GetPrivateProfileStringW(section, L"path", def ? def->path : L"", buf, 1024, iniPath.c_str());
        cfg.path = buf;
        GetPrivateProfileStringW(section, L"menu", L"", buf, 1024, iniPath.c_str());
        cfg.menu = buf;
        GetPrivateProfileStringW(section, L"args", L"", buf, 1024, iniPath.c_str());
        cfg.args = buf;
        cfg.hidden = GetPrivateProfileIntW(section, L"hidden", 0, iniPath.c_str()) != 0;

        g_processes.push_back(cfg);
        g_serverWnd.push_back(nullptr);
        g_procHandles.push_back(nullptr);
        g_lastAttempt.push_back(0);
    }

    // 没有配置任何进程时，回退到内置默认值
    if (g_processes.empty()) {
        for (int i = 0; i < defCount; i++) {
            ProcessConfig cfg;
            cfg.name = defaults[i].name;
            cfg.exe = defaults[i].exe;
            cfg.path = defaults[i].path;
            g_processes.push_back(cfg);
            g_serverWnd.push_back(nullptr);
            g_procHandles.push_back(nullptr);
            g_lastAttempt.push_back(0);
        }
    }
}