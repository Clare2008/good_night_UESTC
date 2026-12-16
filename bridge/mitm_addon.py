# -*- coding: utf-8 -*-
"""mitmproxy 插件：只记录与晚安成电/平台登录相关的请求，写入状态文件。"""

import json
import os
import threading
import time
from urllib.parse import parse_qs, urlsplit

from mitmproxy import http

STATE_PATH = os.environ.get("WACD_BRIDGE_STATE", "")
HOST = "jzsz.uestc.edu.cn"
_LOCK = threading.Lock()


def _read_state():
    if not STATE_PATH:
        return {}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _update(patch):
    if not STATE_PATH:
        return
    with _LOCK:
        state = _read_state()
        state.update(patch)
        state["updated_at"] = time.time()
        tmp = STATE_PATH + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False)
            os.replace(tmp, STATE_PATH)
        except Exception:
            pass


def _query(path):
    try:
        q = urlsplit(path).query
        return {k: v[-1] for k, v in parse_qs(q).items() if v}
    except Exception:
        return {}


def _json_body(flow):
    try:
        ctype = (flow.response.headers.get("content-type") or "").lower()
        if "json" not in ctype:
            return None
        text = flow.response.get_text(strict=False)
        if not text:
            return None
        return json.loads(text)
    except Exception:
        return None


class BridgeAddon:
    def request(self, flow: http.HTTPFlow):
        try:
            if flow.request.pretty_host.lower() != HOST:
                return
            path = flow.request.path
            if path.startswith("/daily-checkin-h5/index.html") or path.startswith(
                "/daily-checkin-h5-test/index.html"
            ):
                q = _query(path)
                sid = q.get("sessionId")
                ticket = q.get("checkinTicket")
                if sid and ticket:
                    _update(
                        {
                            "session_id": sid,
                            "ticket": ticket,
                            "h5_url": flow.request.pretty_url,
                            "h5_at": time.time(),
                        }
                    )
            elif path.startswith("/daily-checkin/api/map/reverse"):
                q = _query(path)
                if "lat" in q and "lng" in q:
                    try:
                        _update(
                            {
                                "latitude": float(q["lat"]),
                                "longitude": float(q["lng"]),
                                "coords_at": time.time(),
                            }
                        )
                    except ValueError:
                        pass
        except Exception:
            pass

    def response(self, flow: http.HTTPFlow):
        try:
            if flow.request.pretty_host.lower() != HOST:
                return
            path = flow.request.path
            if "/platform-app/api/auth/check-bind" in path:
                data = _json_body(flow)
                if data and data.get("ok"):
                    d = data.get("data") or {}
                    if d.get("sessionId"):
                        _update({"session_id": d["sessionId"], "bind_at": time.time()})
            elif "/platform-app/api/auth/checkin-ticket" in path:
                data = _json_body(flow)
                if data and data.get("ok"):
                    d = data.get("data") or {}
                    if d.get("ticket"):
                        _update(
                            {
                                "ticket_from_response": d["ticket"],
                                "ticket_at": time.time(),
                            }
                        )
            elif path.startswith("/daily-checkin/api/map/reverse"):
                data = _json_body(flow)
                if data and data.get("ok") and isinstance(data.get("data"), str):
                    _update({"reverse_geocode": data["data"], "reverse_at": time.time()})
            elif "/daily-checkin/api/student-checkin-record/checkin" in path:
                data = _json_body(flow)
                _update(
                    {
                        "checkin_seen": {
                            "at": time.time(),
                            "status": flow.response.status_code,
                            "code": (data or {}).get("code") if isinstance(data, dict) else None,
                            "ok": (data or {}).get("ok") if isinstance(data, dict) else None,
                        }
                    }
                )
        except Exception:
            pass


addons = [BridgeAddon()]
