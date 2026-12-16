# -*- coding: utf-8 -*-
"""通过当前 Python 解释器启动 mitmdump（不依赖 Scripts\\mitmdump.exe，便于打包内置）。"""

import sys

from mitmproxy.tools.main import mitmdump

if __name__ == "__main__":
    sys.argv[0] = "mitmdump"
    mitmdump()
