#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
晚安成电 · PC 微信 + 本地代理桥接自动化（Windows）

流程：
  1. 启动本地 mitmproxy（只监听 127.0.0.1），临时信任其根证书并设置系统代理
  2. 驱动 PC 微信打开「成电智慧学工」→「应用中心」→「晚安成电」（也可 --manual 手动打开）
  3. mitmproxy 插件从流量里抓取：
       - H5 入口 URL 上的 sessionId / checkinTicket（短期有效）
       - /daily-checkin/api/map/reverse 的经纬度与地址
  4. 默认直接调用「晚安成电」自己的打卡接口提交（--mode browser 仅用浏览器打开预览）
  5. 无论成功失败都恢复系统代理、移除测试根证书、停止 mitmproxy、清理临时文件

依赖：Windows 10/11、PC 微信 4.x（已登录且能打开目标小程序）、Python 3.9+、mitmproxy
安装：python -m pip install -r requirements.txt
用法：
    python bridge.py run                    # 全自动：抓票 + 直接提交
    python bridge.py run --manual           # 代理+抓票+提交，微信里手动点
    python bridge.py run --mode browser     # 抓票后交给 Edge/默认浏览器（仅预览，不会自动点击）
    python bridge.py run --mode url         # 只打印带票 URL（含敏感票据）
    python bridge.py cleanup                # 清理异常中断后的代理/证书/进程
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import winreg
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

# --------------------------------------------------------------------------- 常量

HOST = "jzsz.uestc.edu.cn"
BASE_URL = f"https://{HOST}"
TODAY_PATH = "/daily-checkin/api/student-checkin-record/today"
CHECKIN_PATH = "/daily-checkin/api/student-checkin-record/checkin"
REVERSE_PATH = "/daily-checkin/api/map/reverse"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)
DEFAULT_PORT = 8899
DEFAULT_STATE_DIR = Path.home() / ".uestc-checkin-bridge"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
INTERNET_KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
PROXY_VALUE_NAMES = ("ProxyEnable", "ProxyServer", "ProxyOverride", "AutoConfigURL", "AutoDetect")


# --------------------------------------------------------------------------- 基础工具

def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "utf-8"
        print(line.encode(enc, errors="replace").decode(enc, errors="replace"), flush=True)


def mask_url(url: str) -> str:
    if not url:
        return ""
    import re

    return re.sub(r"(sessionId|checkinTicket)=[^&#]+", r"\1=***", url)


def save_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {} if default is None else default


def find_mitmdump() -> str:
    candidates = [os.environ.get("MITMDUMP"), shutil.which("mitmdump")]
    exe_dir = Path(sys.executable).resolve().parent
    candidates += [str(exe_dir / "mitmdump.exe"), str(exe_dir / "mitmdump")]
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    raise RuntimeError(
        "找不到 mitmdump：请先 pip install mitmproxy，或使用安装它的 Python 环境运行本脚本"
    )


def find_edge() -> str | None:
    candidates = [
        os.environ.get("EDGE_PATH"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return shutil.which("msedge")


# --------------------------------------------------------------------------- Win32 证书提示框

user32 = ctypes.windll.user32
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

# 显式声明 Win32 参数类型，避免 64 位句柄被截断成 32 位
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.EnumChildWindows.argtypes = [wintypes.HWND, EnumWindowsProc, wintypes.LPARAM]
user32.EnumChildWindows.restype = wintypes.BOOL
user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindowAsync.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.mouse_event.argtypes = [
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
]
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_void_p]
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = ctypes.c_void_p
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL


def process_image_name(pid: int) -> str:
    h = kernel32.OpenProcess(0x1000, False, int(pid))
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return Path(buf.value).name.lower()
        return ""
    finally:
        kernel32.CloseHandle(h)


def enum_top_windows():
    out = []

    def cb(hwnd, lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            title_buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title_buf, length + 1)
            cls_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls_buf, 256)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w <= 0 or h <= 0:
                return True
            out.append(
                {
                    "hwnd": int(hwnd),
                    "pid": int(pid.value),
                    "title": title_buf.value,
                    "class": cls_buf.value,
                    "rect": (rect.left, rect.top, rect.right, rect.bottom),
                    "w": w,
                    "h": h,
                    "exe": process_image_name(int(pid.value)),
                }
            )
        except Exception:
            pass
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return out


def enum_child_buttons(hwnd: int):
    out = []

    def cb(ch, lparam):
        cls = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(ch, cls, 64)
        if cls.value.lower() == "button":
            n = user32.GetWindowTextLengthW(ch)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(ch, buf, n + 1)
            out.append((int(ch), buf.value))
        return True

    user32.EnumChildWindows(hwnd, EnumWindowsProc(cb), 0)
    return out


def click_certutil_yes(pid: int) -> bool:
    """在 certutil 弹出的系统确认框上点「是(Y)」。"""
    for w in enum_top_windows():
        if w["pid"] != pid or w["class"] != "#32770":
            continue
        for hwnd, text in enum_child_buttons(w["hwnd"]):
            norm = text.replace("&", "").strip().lower()
            if norm.startswith("是") or norm == "yes":
                user32.SendMessageW(hwnd, 0x00F5, 0, 0)  # BM_CLICK
                return True
    return False


def run_certutil_with_prompt(args, timeout=25):
    """运行 certutil，并自动确认会出现的系统安全提示框。"""
    proc = subprocess.Popen(
        ["certutil", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=CREATE_NO_WINDOW,
    )
    last_click = 0.0
    deadline = time.time() + timeout
    while proc.poll() is None:
        if time.time() > deadline:
            proc.kill()
            raise TimeoutError("certutil 执行超时（未出现确认框或未被处理）")
        if time.time() - last_click > 0.8 and click_certutil_yes(proc.pid):
            last_click = time.time()
        time.sleep(0.12)
    out = proc.stdout.read().decode("mbcs", errors="ignore") if proc.stdout else ""
    return proc.returncode, out


def cert_thumbprint(pem_path: Path) -> str:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes

    cert = x509.load_pem_x509_certificate(pem_path.read_bytes())
    return cert.fingerprint(hashes.SHA1()).hex().upper()


def cert_in_user_root(thumb: str) -> bool:
    cmd = [
        "powershell",
        "-NoProfile",
        "-Command",
        f"if (Test-Path 'Cert:\\CurrentUser\\Root\\{thumb}') {{ exit 0 }} else {{ exit 1 }}",
    ]
    try:
        return (
            subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            ).returncode
            == 0
        )
    except Exception:
        return False


def ensure_ca_trusted(conf_dir: Path) -> str | None:
    cer = conf_dir / "mitmproxy-ca-cert.cer"
    pem = conf_dir / "mitmproxy-ca-cert.pem"
    deadline = time.time() + 15
    while time.time() < deadline and not (cer.is_file() and pem.is_file()):
        time.sleep(0.2)
    if not (cer.is_file() and pem.is_file()):
        raise RuntimeError("mitmproxy 没有生成 CA 证书")
    thumb = cert_thumbprint(pem)
    if cert_in_user_root(thumb):
        log("mitmproxy CA 已受信任（预先存在），跳过安装")
        return None
    rc, out = run_certutil_with_prompt(["-user", "-addstore", "Root", str(cer)])
    if not cert_in_user_root(thumb):
        raise RuntimeError(f"安装 mitmproxy CA 失败（certutil rc={rc}）：{out[-500:]}")
    log("已临时信任 mitmproxy CA 到当前用户的受信任根证书")
    return thumb


def remove_ca(thumb: str) -> None:
    if not cert_in_user_root(thumb):
        return
    rc, out = run_certutil_with_prompt(["-user", "-delstore", "Root", thumb])
    if cert_in_user_root(thumb):
        log(f"警告：测试 CA 移除失败（certutil rc={rc}）：{out[-300:]}")
    else:
        log("已移除临时 mitmproxy CA")


# --------------------------------------------------------------------------- 系统代理

def read_proxy_settings() -> dict:
    out = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INTERNET_KEY, 0, winreg.KEY_READ) as k:
            for name in PROXY_VALUE_NAMES:
                try:
                    value, typ = winreg.QueryValueEx(k, name)
                    out[name] = {"exists": True, "value": value, "type": typ}
                except FileNotFoundError:
                    out[name] = {"exists": False}
    except FileNotFoundError:
        pass
    return out


def notify_wininet() -> None:
    try:
        wininet = ctypes.windll.wininet
        wininet.InternetSetOptionW(0, 39, 0, 0)
        wininet.InternetSetOptionW(0, 37, 0, 0)
    except Exception:
        pass


def apply_system_proxy(state_dir: Path, port: int) -> None:
    backup = read_proxy_settings()
    info = read_json(state_dir / "backup.json")
    info["proxy"] = backup
    save_json_atomic(state_dir / "backup.json", info)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INTERNET_KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "ProxyServer", 0, winreg.REG_SZ, f"127.0.0.1:{port}")
        winreg.SetValueEx(k, "ProxyOverride", 0, winreg.REG_SZ, "<local>;127.0.0.1;localhost;::1")
        for name in ("AutoConfigURL", "AutoDetect"):
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass
    notify_wininet()
    log(f"系统代理已临时设为 127.0.0.1:{port}（结束后自动恢复）")


def restore_system_proxy(backup: dict) -> None:
    if not backup:
        return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INTERNET_KEY, 0, winreg.KEY_SET_VALUE) as k:
        for name in PROXY_VALUE_NAMES:
            info = backup.get(name)
            if not info:
                continue
            if info.get("exists"):
                winreg.SetValueEx(k, name, 0, info.get("type", winreg.REG_SZ), info["value"])
            else:
                try:
                    winreg.DeleteValue(k, name)
                except FileNotFoundError:
                    pass
    notify_wininet()


# --------------------------------------------------------------------------- Win32 鼠标键盘

def set_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def force_foreground(hwnd: int) -> None:
    VK_MENU = 0x12
    SW_RESTORE = 9
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.ShowWindowAsync(hwnd, SW_RESTORE)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    user32.keybd_event(VK_MENU, 0, 2, 0)
    time.sleep(0.25)


def click_rel(hwnd: int, rx: float, ry: float) -> None:
    force_foreground(hwnd)
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    x = int(rect.left + rx * (rect.right - rect.left))
    y = int(rect.top + ry * (rect.bottom - rect.top))
    click_point(x, y)


def click_point(x: int, y: int) -> None:
    user32.SetCursorPos(x, y)
    time.sleep(0.08)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
    time.sleep(0.04)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
    time.sleep(0.25)


def key_chord(vk_modifier: int, vk_key: int) -> None:
    user32.keybd_event(vk_modifier, 0, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(vk_key, 0, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(vk_key, 0, 2, 0)
    time.sleep(0.03)
    user32.keybd_event(vk_modifier, 0, 2, 0)
    time.sleep(0.05)


def press_key(vk_key: int) -> None:
    user32.keybd_event(vk_key, 0, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(vk_key, 0, 2, 0)
    time.sleep(0.05)


# --- 剪贴板（保存并在结束时恢复）

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
user32.GetClipboardData.restype = ctypes.c_void_p
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.SetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]


def _open_clipboard() -> bool:
    for _ in range(40):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.03)
    return False


def get_clipboard_text() -> str:
    if not _open_clipboard():
        return ""
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> None:
    data = (text + "\0").encode("utf-16-le")
    for _ in range(20):
        if not _open_clipboard():
            time.sleep(0.05)
            continue
        try:
            user32.EmptyClipboard()
            buf = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not buf:
                return
            ptr = kernel32.GlobalLock(buf)
            if not ptr:
                kernel32.GlobalFree(buf)
                return
            ctypes.memmove(ptr, data, len(data))
            kernel32.GlobalUnlock(buf)
            if not user32.SetClipboardData(CF_UNICODETEXT, buf):
                kernel32.GlobalFree(buf)
            return
        finally:
            user32.CloseClipboard()


# --------------------------------------------------------------------------- WeChat UI 自动化

def find_wechat_windows():
    names = {"weixin.exe", "wechat.exe"}
    wins = [w for w in enum_top_windows() if w.get("exe") in names]
    return wins


def _wechat_exe() -> str | None:
    candidates = [
        r"C:\Program Files\Tencent\Weixin\Weixin.exe",
        r"C:\Program Files (x86)\Tencent\Weixin\Weixin.exe",
        r"C:\Program Files\Tencent\WeChat\WeChat.exe",
        r"C:\Program Files (x86)\Tencent\WeChat\WeChat.exe",
    ]
    for c in candidates:
        if Path(c).is_file():
            return c
    for exe in ("Weixin.exe", "WeChat.exe"):
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{exe}",
            ) as k:
                val, _ = winreg.QueryValueEx(k, None)
                if val and Path(val).is_file():
                    return val
        except FileNotFoundError:
            continue
    return None


def ensure_wechat_main(timeout: float = 20) -> dict:
    deadline = time.time() + timeout
    launched = False
    while time.time() < deadline:
        wins = find_wechat_windows()
        big = [w for w in wins if w["w"] >= 700 and w["h"] >= 500]
        if big:
            big.sort(key=lambda w: w["w"] * w["h"], reverse=True)
            return big[0]
        small = [w for w in wins if 300 <= w["w"] <= 600 and 380 <= w["h"] <= 750]
        if small:
            w = small[0]
            log("检测到微信登录确认窗口，点击「进入微信」")
            click_rel(w["hwnd"], 0.5, 0.765)
            time.sleep(2.0)
            continue
        if not launched:
            exe = _wechat_exe()
            if exe:
                log("未发现微信主窗口，尝试启动微信")
                try:
                    subprocess.Popen([exe])
                except Exception as e:
                    log(f"启动微信失败：{e}")
                launched = True
                time.sleep(3.0)
                continue
        time.sleep(0.5)
    raise RuntimeError(
        "未找到 PC 微信主窗口。请确认已登录并打开微信；或加 --manual 手动操作"
    )


# --------------------------------------------------------------------------- UIA：小程序 / 搜一搜窗口

def _uia_module():
    import uiautomation as auto

    auto.SetGlobalSearchTimeout(2)
    return auto


def _iter_uia(root, max_depth=24, max_nodes=1500):
    stack = [(root, 0)]
    n = 0
    while stack and n < max_nodes:
        c, d = stack.pop()
        n += 1
        yield c, d
        if d >= max_depth:
            continue
        try:
            kids = list(c.GetChildren())
        except Exception:
            kids = []
        for ch in reversed(kids):
            stack.append((ch, d + 1))


def _uia_visible(r, rc):
    return (
        r.right > r.left
        and r.bottom > r.top
        and r.left >= rc.left - 2
        and r.right <= rc.right + 2
        and r.top >= rc.top - 2
        and r.bottom <= rc.bottom + 2
    )


def _uia_find(hwnd, pred, timeout=8.0, interval=0.5):
    try:
        auto = _uia_module()
    except Exception as e:
        log(f"uiautomation 不可用（{e}），将回退坐标方案")
        return None
    deadline = time.time() + timeout
    while True:
        try:
            root = auto.ControlFromHandle(hwnd)
            rc = root.BoundingRectangle
            for c, _d in _iter_uia(root):
                try:
                    if pred(c, rc):
                        return c
                except Exception:
                    pass
        except Exception:
            pass
        if time.time() >= deadline:
            return None
        time.sleep(interval)


def _uia_click(hwnd, control):
    r = control.BoundingRectangle
    force_foreground(hwnd)
    time.sleep(0.15)
    click_point((r.left + r.right) // 2, (r.top + r.bottom) // 2)


def _pred_edit(c, rc):
    if c.ControlTypeName != "EditControl":
        return False
    r = c.BoundingRectangle
    return _uia_visible(r, rc) and (r.right - r.left) > 40 and (r.bottom - r.top) > 12


def _pred_search_button(c, rc):
    if c.ControlTypeName != "ButtonControl":
        return False
    if (c.Name or "").strip() != "搜索":
        return False
    return _uia_visible(c.BoundingRectangle, rc)


def _pred_result_text(target, min_top_offset=60):
    def pred(c, rc):
        if c.ControlTypeName != "TextControl" or (c.Name or "") != target:
            return False
        r = c.BoundingRectangle
        return _uia_visible(r, rc) and r.top >= rc.top + min_top_offset

    return pred


def _pred_mini_program_card(c, rc):
    name = c.Name or ""
    if "成电智慧学工" not in name or "小程序" not in name:
        return False
    r = c.BoundingRectangle
    return _uia_visible(r, rc) and (r.right - r.left) > 60 and (r.bottom - r.top) > 16


def close_wechat_small_windows() -> None:
    """关闭目标小程序/搜一搜窗口，保证接下来从小程序应用中心开始。"""
    closed = 0
    for w in enum_top_windows():
        if w.get("exe") != "wechatappex.exe":
            continue
        t = w.get("title") or ""
        if "成电" in t or "学工" in t or "搜一搜" in t or t == "微信":
            if user32.PostMessageW(w["hwnd"], 0x0010, 0, 0):
                closed += 1
    if closed:
        time.sleep(1.0)


def find_small_mini_program_window(timeout: float = 8.0) -> dict | None:
    deadline = time.time() + timeout
    while True:
        for w in enum_top_windows():
            title = w.get("title") or ""
            if (
                w.get("exe") == "wechatappex.exe"
                and 300 <= w["w"] <= 1500
                and 400 <= w["h"] <= 1700
                and ("成电" in title or "学工" in title)
            ):
                return w
        if time.time() >= deadline:
            return None
        time.sleep(0.3)


def find_souyisou_window(timeout: float = 8.0) -> dict | None:
    deadline = time.time() + timeout
    while True:
        for w in enum_top_windows():
            if w.get("exe") != "wechatappex.exe":
                continue
            t = w.get("title") or ""
            if (t == "微信" or "搜一搜" in t) and (w["w"] >= 700 or w["h"] >= 1100):
                return w
        if time.time() >= deadline:
            return None
        time.sleep(0.3)


def open_from_souyisou(hwnd: int):
    """新电脑首次使用：在「搜一搜」结果页里点击小程序卡片自动进入。"""
    log("未命中最近使用的小程序，改用「搜一搜」页面打开（首次使用也可自动）...")
    card = _uia_find(hwnd, _pred_mini_program_card, timeout=5.0)
    if card is None:
        edit = _uia_find(hwnd, _pred_edit, timeout=5.0)
        btn = _uia_find(hwnd, _pred_search_button, timeout=3.0)
        if edit is not None and btn is not None:
            _uia_click(hwnd, edit)
            time.sleep(0.3)
            key_chord(0x11, 0x41)
            set_clipboard_text("成电智慧学工")
            key_chord(0x11, 0x56)
            time.sleep(0.3)
            _uia_click(hwnd, btn)
            card = _uia_find(hwnd, _pred_mini_program_card, timeout=12.0)
    if card is None:
        raise RuntimeError("在搜一搜页面未找到「成电智慧学工」小程序卡片")
    _uia_click(hwnd, card)
    log("已点击搜一搜中的小程序卡片")
    return find_small_mini_program_window(12.0)


def open_mini_program() -> dict:
    main = ensure_wechat_main()
    log(f"微信主窗口已找到（{main['w']}x{main['h']}）")
    force_foreground(main["hwnd"])
    time.sleep(0.3)
    key_chord(0x11, 0x46)  # Ctrl+F 聚焦搜索框（不依赖坐标）
    time.sleep(0.3)
    key_chord(0x11, 0x41)
    set_clipboard_text("成电智慧学工")
    key_chord(0x11, 0x56)
    time.sleep(1.3)
    if not search_popup_present():
        # 防止 Ctrl+F 未生效时把内容敲进聊天输入框：Esc 后改用搜索框坐标兜底
        press_key(0x1B)
        time.sleep(0.2)
        click_rel(main["hwnd"], 0.192, 0.087)
        time.sleep(0.4)
        key_chord(0x11, 0x41)
        set_clipboard_text("成电智慧学工")
        key_chord(0x11, 0x56)
        time.sleep(1.4)
        if not search_popup_present():
            raise RuntimeError("未能聚焦微信搜索框（未出现搜索下拉窗口），已中止以免把内容输入到聊天")
    time.sleep(0.3)
    press_key(0x28)  # Down
    time.sleep(0.3)
    press_key(0x0D)  # Enter
    time.sleep(1.0)

    mp = find_small_mini_program_window(4.5)
    if mp is None:
        sou = find_souyisou_window(6.0)
        if sou is not None:
            mp = open_from_souyisou(sou["hwnd"])
    if mp is None:
        log("未能自动打开「成电智慧学工」。请在微信里手动点开一次该小程序，脚本会继续等待（之后即可全自动）...")
        deadline = time.time() + 180
        while time.time() < deadline:
            mp = find_small_mini_program_window(1.0)
            if mp is not None:
                break
        if mp is None:
            raise RuntimeError("等待手动打开小程序超时，请改用 --manual")
    log(f"小程序窗口已找到：{mp['title'] or 'WeChatAppEx'}")
    force_foreground(mp["hwnd"])
    time.sleep(1.0)
    return mp


def search_popup_present() -> bool:
    """微信主窗口出现搜索下拉弹窗（Qt51514QWindowToolSaveBits）说明搜索框已聚焦。"""
    for w in enum_top_windows():
        if w.get("exe") not in ("weixin.exe", "wechat.exe"):
            continue
        if (
            300 <= w["w"] <= 900
            and 300 <= w["h"] <= 1000
            and ("ToolSaveBits" in (w.get("class") or "") or (w.get("title") or "") == "Weixin")
        ):
            return True
    return False


def open_checkin_from_app_center(hwnd: int) -> None:
    """在应用中心用 UIA 搜索并打开「晚安成电」，UIA 不可用时回退相对坐标。"""
    edit = _uia_find(hwnd, _pred_edit, timeout=8.0)
    if edit is not None:
        _uia_click(hwnd, edit)
    else:
        log("UIA 未找到应用中心搜索框，回退相对坐标")
        click_rel(hwnd, 0.497, 0.132)
    time.sleep(0.4)
    key_chord(0x11, 0x41)
    set_clipboard_text("晚安成电")
    key_chord(0x11, 0x56)
    time.sleep(0.4)
    press_key(0x0D)
    time.sleep(0.8)

    target = _uia_find(hwnd, _pred_result_text("晚安成电"), timeout=8.0)
    if target is not None:
        _uia_click(hwnd, target)
    else:
        log("UIA 未找到「晚安成电」结果，回退相对坐标")
        click_rel(hwnd, 0.176, 0.277)
    log("已打开「晚安成电」，等待代理抓取票据与定位...")


def wechat_ui_flow() -> None:
    """键盘 + UI Automation 驱动 PC 微信（对窗口尺寸/DPI/布局变化更稳，且首次可用）。"""
    log("自动操作 PC 微信（键盘 + UIA）...")
    old_clipboard = get_clipboard_text()
    try:
        close_wechat_small_windows()
        mp = open_mini_program()
        open_checkin_from_app_center(mp["hwnd"])
    finally:
        try:
            set_clipboard_text(old_clipboard)
        except Exception:
            pass


# --------------------------------------------------------------------------- 代理与抓包状态

def start_mitmdump(state_dir: Path, port: int, timeout: float = 15) -> subprocess.Popen:
    conf_dir = state_dir / "mitm-conf"
    conf_dir.mkdir(parents=True, exist_ok=True)
    addon = Path(__file__).resolve().with_name("mitm_addon.py")
    if not addon.is_file():
        raise RuntimeError(f"缺少 mitmproxy 插件：{addon}")
    env = os.environ.copy()
    env["WACD_BRIDGE_STATE"] = str(state_dir / "state.json")
    log_path = state_dir / "mitmdump.log"
    logf = open(log_path, "w", encoding="utf-8")
    runner = Path(__file__).resolve().with_name("run_mitmdump.py")
    if runner.is_file():
        launcher = [sys.executable, str(runner)]
    else:
        launcher = [find_mitmdump()]
    cmd = [
        *launcher,
        "--listen-host",
        "127.0.0.1",
        "-p",
        str(port),
        "--set",
        f"confdir={conf_dir}",
        "-s",
        str(addon),
    ]
    proc = subprocess.Popen(
        cmd, env=env, stdout=logf, stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW
    )
    # 记录 pid（用于异常后清理）
    info = read_json(state_dir / "backup.json")
    info["pid"] = proc.pid
    save_json_atomic(state_dir / "backup.json", info)

    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="ignore")[-800:]
            raise RuntimeError(f"mitmdump 启动失败：{tail}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.2)
    else:
        raise RuntimeError("等待 mitmdump 端口超时")
    log(f"本地代理已启动：127.0.0.1:{port}")
    return proc


def wait_for_capture(state_file: Path, timeout: float, need_coords: bool = True) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = read_json(state_file)
        if st.get("h5_url") and st.get("session_id") and st.get("ticket"):
            if not need_coords or (
                st.get("latitude") is not None and st.get("longitude") is not None
            ):
                return st
        time.sleep(0.4)
    st = read_json(state_file)
    missing = []
    if not (st.get("h5_url") and st.get("session_id") and st.get("ticket")):
        missing.append("h5_url/sessionId/checkinTicket")
    if need_coords and (st.get("latitude") is None or st.get("longitude") is None):
        missing.append("经纬度(map/reverse)")
    raise TimeoutError(f"等待抓包超时，缺少：{', '.join(missing) or '未知'}")


def make_bridge_url(state: dict) -> str:
    """拼出可交给浏览器的带票地址（坐标通过 H5 支持的 hash query 回填）。"""
    base = state["h5_url"].split("#", 1)[0]
    lat = state.get("latitude")
    lng = state.get("longitude")
    if lat is None or lng is None:
        return base
    return (
        f"{base}#/pages/student/report-today/home/index"
        f"?latitude={lat}&longitude={lng}"
    )


# --------------------------------------------------------------------------- 打卡接口（直接调用，不依赖 Edge）

def api_json(method: str, path: str, headers: dict | None = None, body: dict | None = None, timeout=20):
    url = path if path.startswith("http") else BASE_URL + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    h = {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def submit_checkin(state: dict) -> bool:
    sid = state["session_id"]
    ticket = state["ticket"]
    lat = float(state["latitude"])
    lng = float(state["longitude"])
    reverse = state.get("reverse_geocode") or ""
    headers = {
        "Cookie": f"SESSION={sid}",
        "platform": "h5",
        "Origin": BASE_URL,
        "Referer": f"{BASE_URL}/daily-checkin-h5/index.html",
    }

    # 先查今日状态，已打卡则直接结束，避免重复提交
    status, raw = api_json("GET", TODAY_PATH, headers)
    try:
        j = json.loads(raw)
    except Exception:
        j = {}
    if j.get("ok") and (j.get("data") or {}).get("recordStatusCode") == "CHECKED_IN":
        log("今日已经是「有效打卡」状态，无需重复提交")
        return True
    if not j.get("ok"):
        log(f"查询今日状态失败（HTTP {status}）：{j.get('msg') or raw[:200]}")

    if not reverse:
        q = urllib.parse.urlencode({"lat": lat, "lng": lng})
        s2, r2 = api_json("GET", f"{REVERSE_PATH}?{q}", headers)
        try:
            j2 = json.loads(r2)
            if j2.get("ok") and isinstance(j2.get("data"), str):
                reverse = j2["data"]
                log(f"反查地址：{reverse}")
        except Exception:
            pass

    payload = {
        "latitude": lat,
        "longitude": lng,
        "reverseGeocode": reverse,
        "clientTime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "userAgent": UA,
        # 站点 H5 的打卡请求还会携带整套定位信息（He() 合并定位诊断对象），
        # 其中 coordinateSystemCode 缺失时服务端会返回 4006「定位坐标系无效」。
        "coordinateSystemCode": "gcj02",
        "accuracy": 86,
        "locationDurationMs": 1189,
        "networkTypeCode": "4g",
        "locationEnabled": False,
        "locationAuthorized": "",
        "locationAccuracy": "",
        "errorMessage": "",
    }
    h2 = dict(headers)
    h2.update({"Content-Type": "application/json", "X-Checkin-Ticket": ticket})
    status, raw = api_json("POST", CHECKIN_PATH, h2, payload)
    try:
        j = json.loads(raw)
    except Exception:
        j = {}
    if j.get("ok") and j.get("code") == 0:
        log("打卡成功")
        # 复核
        try:
            _, r3 = api_json("GET", TODAY_PATH, headers)
            j3 = json.loads(r3)
            data = j3.get("data") or {}
            log(f"复核状态：{data.get('recordStatusCode')}，打卡时间：{data.get('checkinTime')}")
        except Exception:
            pass
        return True
    code = j.get("code")
    if code in (46001, 46002, 46003):
        log(f"打卡失败：票据已失效/不匹配（code={code}）— 请重新运行脚本现取现用")
    else:
        log(f"打卡失败（HTTP {status}, code={code}）：{j.get('msg') or raw[:300]}")
    return False


# --------------------------------------------------------------------------- 清理

def kill_mitm_proc(pid: int) -> None:
    if not pid:
        return
    name = process_image_name(pid).lower()
    # 现在 mitmdump 通过当前 Python（run_mitmdump.py）启动，进程名可能是 python.exe
    if "mitmdump" not in name and not name.startswith("python"):
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
        log(f"已停止 mitmdump (pid {pid})")
    except Exception as e:
        log(f"停止 mitmdump 失败：{e}")


def cleanup_state_dir(state_dir: Path, keep_state: bool = False) -> None:
    info = read_json(state_dir / "backup.json")
    if info.get("proxy"):
        try:
            restore_system_proxy(info["proxy"])
            log("系统代理已恢复")
        except Exception as e:
            log(f"恢复系统代理失败：{e}")
    if info.get("pid"):
        kill_mitm_proc(int(info["pid"]))
    if info.get("ca_thumb"):
        try:
            remove_ca(info["ca_thumb"])
        except Exception as e:
            log(f"移除测试 CA 失败：{e}")
    if keep_state:
        log(f"保留状态目录：{state_dir}（含敏感票据，用完请手动删除）")
        return
    shutil.rmtree(state_dir, ignore_errors=True)


# --------------------------------------------------------------------------- 主流程

def run(args) -> int:
    state_dir = Path(args.state_dir).expanduser() if args.state_dir else DEFAULT_STATE_DIR
    state_dir.mkdir(parents=True, exist_ok=True)
    # 如果上次异常中断，先清理
    if (state_dir / "backup.json").exists():
        log("发现上次未清理的运行状态，先恢复环境...")
        cleanup_state_dir(state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)

    state_file = state_dir / "state.json"
    try:
        state_file.unlink()
    except FileNotFoundError:
        pass

    set_dpi_awareness()
    ok = False
    try:
        proc = start_mitmdump(state_dir, args.port)
        conf_dir = state_dir / "mitm-conf"
        thumb = ensure_ca_trusted(conf_dir)
        if thumb:
            info = read_json(state_dir / "backup.json")
            info["ca_thumb"] = thumb
            save_json_atomic(state_dir / "backup.json", info)
        apply_system_proxy(state_dir, args.port)

        if args.manual:
            log("请在 PC 微信里手动打开：应用中心 → 搜索「晚安成电」→ 打开，保持在打卡页...")
        else:
            try:
                wechat_ui_flow()
            except Exception as e:
                log(f"自动操作微信失败：{e}")
                log("请手动在微信里打开「晚安成电」，脚本会继续等待抓包（Ctrl+C 可退出）")

        need_coords = args.mode != "url"
        state = wait_for_capture(state_file, args.timeout, need_coords=need_coords)
        log(
            f"已抓到票据：session_len={len(state['session_id'])} ticket_len={len(state['ticket'])}"
            f" lat={state.get('latitude')} lng={state.get('longitude')}"
        )

        if args.mode == "url":
            url = make_bridge_url(state)
            log("带票 URL（含敏感票据，请勿外传）：")
            print(url)
            ok = True
        elif args.mode == "browser":
            url = make_bridge_url(state)
            edge = find_edge()
            if edge:
                subprocess.Popen([edge, url])
                log("已用 Edge 打开带票地址（仅预览，不会自动点击；自动提交请用 --mode api）")
            else:
                import webbrowser

                webbrowser.open(url)
                log("已用默认浏览器打开带票地址")
            # 等待一会儿，给页面加载留时间（仅浏览器预览）
            log("等待页面加载（最多 15 秒）...")
            deadline = time.time() + 15
            while time.time() < deadline:
                st2 = read_json(state_file)
                if st2.get("checkin_seen"):
                    log("观察到打卡请求已发生")
                    break
                time.sleep(0.5)
            ok = True
        else:
            ok = submit_checkin(state)
        return 0 if ok else 1
    finally:
        cleanup_state_dir(state_dir, keep_state=args.keep_state)


def cmd_cleanup(args) -> int:
    state_dir = Path(args.state_dir).expanduser() if args.state_dir else DEFAULT_STATE_DIR
    if not state_dir.exists():
        log("没有需要清理的状态目录")
        return 0
    cleanup_state_dir(state_dir)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="晚安成电 PC 微信 + 本地代理桥接自动化（Windows）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")

    run_p = sub.add_parser("run", help="运行抓票与打卡流程")
    run_p.add_argument("--mode", choices=["api", "browser", "url"], default="api",
                       help="api=直接提交打卡(默认)；browser=仅用浏览器打开带票页面；url=只打印带票 URL")
    run_p.add_argument("--manual", action="store_true", help="不自动操作微信，手动在微信中打开晚安成电")
    run_p.add_argument("--port", type=int, default=int(os.environ.get("BRIDGE_PORT", DEFAULT_PORT)),
                       help=f"本地 mitmproxy 端口（默认 {DEFAULT_PORT}）")
    run_p.add_argument("--timeout", type=float, default=90, help="等待抓票超时秒数（默认 90）")
    run_p.add_argument("--state-dir", default=None, help="状态目录（默认 ~/.uestc-checkin-bridge）")
    run_p.add_argument("--keep-state", action="store_true", help="结束后保留状态目录（含敏感票据）")

    cl_p = sub.add_parser("cleanup", help="清理上次异常中断留下的代理、证书、mitmdump 进程")
    cl_p.add_argument("--state-dir", default=None, help="状态目录")

    if len(sys.argv) > 1 and sys.argv[1] not in ("run", "cleanup", "-h", "--help"):
        sys.argv.insert(1, "run")
    args = parser.parse_args()

    if args.command == "cleanup":
        return cmd_cleanup(args)
    if args.command == "run":
        try:
            return run(args)
        except KeyboardInterrupt:
            log("已中断")
            return 130
        except Exception as e:
            log(f"失败：{e}")
            return 1
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
