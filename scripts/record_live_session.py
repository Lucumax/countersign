#!/usr/bin/env python3
"""Record the console session while a person clicks (docs/LIVE_SESSION_PREREG_2026-11-02.md, "Recording").

Opens the console's sign-in link in a visible (headed) Chrome window with a fresh, empty browser profile (no tabs, bookmarks or
accounts), records what the page shows (CDP screencast, native size of the window) into one continuous MP4 with a visible
pointer and click ring, and logs every navigation and POST status (paths only: never the sign-in token, never a cookie).
The person clicks; this script clicks nothing and types nothing, except one step at the very end (see below).

Stop: the launcher creates <out>/stop.flag when the person presses Enter in the terminal (or press Ctrl+C here, or close the window).
On stop, if the window is still open, the script opens /receipts, saves receipts_end.png and receipts_end.txt (the page's Verify result),
then closes. Those two files are read-only captures of a page the console already serves.

Needs Playwright for Python (the launcher uses COUNTERSIGN_PLAYWRIGHT_PYTHON if set) and ffmpeg on PATH or in a WinGet install.
No key, no network except 127.0.0.1.

usage: python record_live_session.py --url <sign-in link> --out <folder> [--zoom 1.0] [--fps 15] [--channel chrome|msedge]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

def _winget_ffmpeg() -> str:
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    hits = sorted(base.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe")) if base.is_dir() else []
    return str(hits[-1]) if hits else ""


INIT = r"""
(() => {
  const KEY='__cs_ptr';
  const place=(x,y)=>{const d=document.getElementById('__cs_cursor'); if(d){d.style.left=x+'px'; d.style.top=y+'px';} try{sessionStorage.setItem(KEY,x+','+y);}catch(e){}};
  const build=()=>{
    if(document.getElementById('__cs_cursor')||!document.documentElement) return;
    const st=document.createElement('style');
    st.textContent='#__cs_cursor{position:fixed;z-index:2147483647;pointer-events:none;width:0;height:0;left:-50px;top:-50px}'+
     '#__cs_cursor i{position:absolute;left:-15px;top:-15px;width:30px;height:30px;border-radius:50%;box-sizing:border-box;background:rgba(255,200,40,.35);border:3px solid #1d2733;box-shadow:0 0 0 2px #fff}'+
     '#__cs_cursor b{position:absolute;left:-5px;top:-5px;width:10px;height:10px;border-radius:50%;background:#e11d48}'+
     '#__cs_cursor u{position:absolute;left:-15px;top:-15px;width:30px;height:30px;border-radius:50%;border:4px solid #e11d48;opacity:0;box-sizing:border-box}'+
     '#__cs_cursor.down u{animation:csr .55s ease-out}@keyframes csr{0%{opacity:.95;transform:scale(1)}100%{opacity:0;transform:scale(3.2)}}';
    document.documentElement.appendChild(st);
    const d=document.createElement('div'); d.id='__cs_cursor'; d.innerHTML='<u></u><i></i><b></b>'; document.documentElement.appendChild(d);
    try{const p=(sessionStorage.getItem(KEY)||'').split(','); if(p.length===2) place(+p[0],+p[1]);}catch(e){}
  };
  addEventListener('mousemove',e=>place(e.clientX,e.clientY),true);
  addEventListener('mousedown',()=>{const d=document.getElementById('__cs_cursor'); if(d){d.classList.remove('down'); void d.offsetWidth; d.classList.add('down');}},true);
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',build); else build();
})();
"""


def find_ffmpeg() -> str:
    return shutil.which("ffmpeg") or _winget_ffmpeg() or "ffmpeg"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True, help="the console's one-time sign-in link")
    ap.add_argument("--out", required=True, help="folder for session_recording.mp4, rec_events.jsonl, receipts_end.*")
    ap.add_argument("--zoom", type=float, default=1.0)
    ap.add_argument("--fps", type=int, default=15)
    ap.add_argument("--channel", default="chrome", help="chrome (default) or msedge")
    ap.add_argument("--min-free-mb", type=int, default=500, help="stop recording if the disk has less free space than this")
    ap.add_argument("--selftest-seconds", type=float, default=0, help="rehearsal only: stop by itself after this many seconds")
    a = ap.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright for Python is not installed in this interpreter. Use an interpreter that has it, or screen-record with Win+Shift+R instead.", file=sys.stderr)
        return 2

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    mp4 = out / "session_recording.mp4"
    events = open(out / "rec_events.jsonl", "a", encoding="utf-8")
    t0 = time.time()
    base = f"{urlsplit(a.url).scheme}://{urlsplit(a.url).netloc}"

    def log(kind: str, **kw):
        events.write(json.dumps({"t": round(time.time() - t0, 2), "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "event": kind, **kw}) + "\n")
        events.flush()

    ff = subprocess.Popen([find_ffmpeg(), "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(a.fps), "-c:v", "mjpeg", "-i", "-",
                           "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", str(mp4)],
                          stdin=subprocess.PIPE)
    latest = {"jpg": None}
    stop = threading.Event()

    def feeder():  # a constant frame rate from the newest screencast frame, so a still page costs no disk and no RAM
        period, nxt = 1.0 / a.fps, time.time()
        while not stop.is_set():
            j = latest["jpg"]
            if j is not None:
                try:
                    ff.stdin.write(j)
                except (BrokenPipeError, OSError):
                    return
            nxt += period
            time.sleep(max(0.0, nxt - time.time()))

    th = threading.Thread(target=feeder, daemon=True)
    low_disk = False
    try:
        with sync_playwright() as p:
            br = p.chromium.launch(channel=a.channel, headless=False, args=["--start-maximized", "--disable-infobars", "--no-first-run", "--no-default-browser-check"])
            ctx = br.new_context(no_viewport=True)
            ctx.add_init_script(INIT)
            if a.zoom != 1.0:
                ctx.add_init_script(f"document.addEventListener('DOMContentLoaded', () => {{ document.body.style.zoom = {a.zoom}; }});")
            page = ctx.new_page()
            cdp = ctx.new_cdp_session(page)

            import base64

            def on_frame(ev):
                latest["jpg"] = base64.b64decode(ev["data"])
                try:
                    cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
                except Exception:
                    pass

            cdp.on("Page.screencastFrame", on_frame)
            page.on("framenavigated", lambda fr: log("navigate", path=urlsplit(fr.url).path) if fr == page.main_frame else None)
            page.on("response", lambda r: log("post", path=urlsplit(r.url).path, status=r.status) if r.request.method == "POST" else None)
            page.on("console", lambda m: log("console_error", text=m.text[:200]) if m.type == "error" else None)
            page.goto(a.url)
            page.wait_for_load_state("load")
            cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 90, "maxWidth": 1920, "maxHeight": 1200, "everyNthFrame": 1})
            page.mouse.move(40, 40)  # force a first paint
            th.start()
            log("recording_started", viewport=page.evaluate("[innerWidth, innerHeight, devicePixelRatio]"), zoom=a.zoom, fps=a.fps)
            print(f"Recording. The console is open in the Chrome window. Click through the session; press Enter in the terminal when done.")
            stopflag = out / "stop.flag"
            last_check = 0.0
            try:
                while not stopflag.exists() and not page.is_closed():
                    page.wait_for_timeout(200)
                    now = time.time()
                    if a.selftest_seconds and now - t0 > a.selftest_seconds:
                        break
                    if now - last_check > 5:
                        last_check = now
                        if shutil.disk_usage(out).free < a.min_free_mb * 1024 * 1024:
                            low_disk = True
                            log("stopped_low_disk")
                            break
            except KeyboardInterrupt:
                log("stopped_ctrl_c")
            if not page.is_closed():
                try:
                    page.goto(base + "/receipts")
                    page.wait_for_load_state("load")
                    page.wait_for_timeout(1500)
                    page.screenshot(path=str(out / "receipts_end.png"))
                    (out / "receipts_end.txt").write_text(page.inner_text("body"), encoding="utf-8")
                    log("receipts_captured")
                    page.wait_for_timeout(1500)
                except Exception as exc:  # the window may be closing
                    log("receipts_capture_failed", error=type(exc).__name__)
            try:
                cdp.send("Page.stopScreencast")
            except Exception:
                pass
            try:
                br.close()
            except Exception:
                pass
    finally:
        stop.set()
        time.sleep(0.3)
        try:
            ff.stdin.close()
        except Exception:
            pass
        ff.wait(timeout=120)
        log("recording_finished", mp4=str(mp4), bytes=mp4.stat().st_size if mp4.exists() else 0)
        events.close()
    if low_disk:
        print("Stopped: low disk space.", file=sys.stderr)
        return 3
    print(f"Saved {mp4}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
