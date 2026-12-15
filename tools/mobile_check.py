"""手机端验收：用无头 Edge + CDP 把视口真设成 390×844，量横向溢出并截图。

用法：
    python tools/mobile_check.py                  # 默认查 http://127.0.0.1:8010
    python tools/mobile_check.py https://xxx.trycloudflare.com

依赖：Python 3.10+、websockets、本机 Edge。退出码 0 = 无横向溢出；2 = 有溢出。
"""
import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import websockets

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/microsoft-edge",
    "/usr/bin/chromium",
]
WIDTH, HEIGHT = 390, 844
RX, RY = 0, 0  # 结果文件名前缀由调用方决定


def find_edge():
    for p in EDGE_CANDIDATES:
        if os.path.exists(p):
            return p
    env = os.environ.get("EDGE_BIN")
    if env and os.path.exists(env):
        return env
    raise SystemExit("找不到 Edge/Chromium，可用 EDGE_BIN 指定路径")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def ws_url(port, deadline=15):
    end = time.time() + deadline
    while time.time() < end:
        try:
            data = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2).read())
            pages = [t for t in data if t.get("type") == "page"]
            if pages:
                return pages[0]["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.3)
    raise SystemExit("连不上 DevTools 端口")


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self.n = 0
        self.events = []

    async def send(self, method, **params):
        self.n += 1
        mid = self.n
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)

    async def wait_event(self, name, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            if any(e.get("method") == name for e in self.events):
                return True
            try:
                msg = json.loads(await asyncio.wait_for(self.ws.recv(), timeout=1))
            except asyncio.TimeoutError:
                continue
            if msg.get("method") == name:
                self.events.append(msg)
                return True
            self.events.append(msg)
        return False


PROBE = r"""
(() => {
  const iw = window.innerWidth;
  const sw = document.documentElement.scrollWidth;
  const bad = [];
  document.querySelectorAll("body *").forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    if (r.right > iw + 1 || r.left < -1) {
      bad.push({
        tag: el.tagName.toLowerCase(),
        cls: (el.className || "").toString().slice(0, 40),
        left: Math.round(r.left),
        right: Math.round(r.right),
        w: Math.round(r.width),
        text: (el.innerText || "").trim().slice(0, 30)
      });
    }
  });
  return JSON.stringify({iw, sw, over: bad.slice(0, 12), total: bad.length});
})()
"""


async def run(url, out_png):
    port = free_port()
    profile = tempfile.mkdtemp(prefix="edge-mobile-")
    proc = subprocess.Popen(
        [find_edge(), "--headless=new", "--disable-gpu", "--hide-scrollbars",
         f"--remote-debugging-port={port}", f"--user-data-dir={profile}", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        async with websockets.connect(ws_url(port), max_size=64 * 1024 * 1024) as ws:
            c = CDP(ws)
            await c.send("Page.enable")
            await c.send("Runtime.enable")
            await c.send("Emulation.setDeviceMetricsOverride",
                         width=WIDTH, height=HEIGHT, deviceScaleFactor=2, mobile=True)
            await c.send("Page.navigate", url=url)
            await c.wait_event("Page.loadEventFired", timeout=25)
            # 隧道上 /meta 可能 1–2 秒才回，等页面文案真正到位再量，避免截到静态默认值。
            end = time.time() + 12
            while time.time() < end:
                chk = await c.send("Runtime.evaluate", returnByValue=True,
                                   expression="Boolean(window.__meta)")
                if chk["result"].get("value"):
                    break
                await asyncio.sleep(0.3)
            await asyncio.sleep(0.4)
            r = await c.send("Runtime.evaluate", expression=PROBE, returnByValue=True)
            data = json.loads(r["result"]["value"])
            shot = await c.send("Page.captureScreenshot",
                                format="png", captureBeyondViewport=True)
            with open(out_png, "wb") as f:
                f.write(base64.b64decode(shot["data"]))
            return data
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def main():
    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8010"
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(__file__), "..", "docs", "mobile-390.png")
    d = asyncio.run(run(url, out))
    print(f"innerWidth={d['iw']} scrollWidth={d['sw']} 溢出元素 {d['total']} 个")
    for e in d["over"]:
        print(f"  {e['tag']}.{e['cls']} left={e['left']} right={e['right']} w={e['w']}  {e['text']}")
    print(f"截图: {os.path.abspath(out)}")
    sys.exit(0 if d["sw"] <= d["iw"] + 1 and d["total"] == 0 else 2)


if __name__ == "__main__":
    main()