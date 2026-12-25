#!/usr/bin/env python3
"""STRM 生成工具 - 双击 启动.bat 或运行: python strm_tool.py
CloudDrive2(Z盘) -> 生成 .strm 到 F:\\JAV -> SMB 共享给 Kodi
无需安装任何第三方库。"""
import json, os, shutil, sys, threading, webbrowser, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from urllib.parse import quote

BASE = Path(__file__).parent
CFG = BASE / "config.json"
PORT = 8765
DEFAULT = {
    "source": "Z:\\115\\JAV", "output": "F:\\JAV",
    "mode": "http", "smb_host": "192.168.2.22", "smb_share": "Z",
    "source_root": "Z:\\", "custom_prefix": "http://192.168.2.22:19798/static/http/192.168.2.22:19798/False/",
    "video_ext": "mp4,mkv,avi,ts,m2ts,wmv,mov,iso,rmvb,flv,webm,mpg",
    "copy_meta": False, "meta_ext": "nfo,jpg,jpeg,png,srt,ass,ssa,sub,vtt",
    "overwrite": False, "encode": True, "clean": False,
}
cfg = dict(DEFAULT)
if CFG.exists():
    try: cfg.update(json.loads(CFG.read_text("utf-8")))
    except Exception: pass

job = {"running": False, "log": [], "total": 0, "done": 0, "created": 0, "skipped": 0, "copied": 0, "error": 0, "dry": False, "finished": False}
lock = threading.Lock()

def log(kind, msg):
    with lock: job["log"].append([kind, msg]); job["log"] = job["log"][-1500:]

def build_content(c, src: Path):
    src_root = c["source_root"] or str(Path(c["source"]).anchor)
    try: rel = PureWindowsPath(str(src)).relative_to(PureWindowsPath(src_root)) if "\\" in src_root or ":" in src_root else Path(src).relative_to(src_root)
    except Exception: rel = Path(src.name)
    parts = list(rel.parts)
    import unicodedata
    mode = c["mode"]
    parts = [unicodedata.normalize("NFC", x) for x in parts]
    # Kodi 要求 URL 为严格的 UTF-8 百分号编码(空格/中文/#?%[]&|+ 等都必须编码),否则报错或卡很久
    enc = (lambda s: quote(s, safe="")) if mode in ("http", "smb") else (lambda s: s)
    if mode == "smb":
        share = c["smb_share"].strip("/\\")
        return "smb://%s/%s/%s" % (c["smb_host"], share, "/".join(enc(p) for p in parts))
    if mode == "unc":
        return "\\\\%s\\%s\\%s" % (c["smb_host"], c["smb_share"].strip("/\\"), "\\".join(parts))
    if mode == "local":
        return str(src)
    pre = c["custom_prefix"]
    if not pre.endswith("/"): pre += "/"
    return pre + "/".join(enc(p) for p in parts)

def run(c, dry):
    with lock:
        job.update(running=True, finished=False, log=[], total=0, done=0, created=0, skipped=0, copied=0, error=0, dry=dry)
    src, out = Path(c["source"]), Path(c["output"])
    vexts = {"." + e.strip().lower().lstrip(".") for e in c["video_ext"].split(",") if e.strip()}
    mexts = {"." + e.strip().lower().lstrip(".") for e in c["meta_ext"].split(",") if e.strip()} if c["copy_meta"] else set()
    try:
        if not src.exists(): raise RuntimeError("源目录不存在: %s" % src)
        files = []
        for root, _, names in os.walk(src):
            for n in names:
                ext = os.path.splitext(n)[1].lower()
                if ext in vexts or ext in mexts: files.append(Path(root) / n)
        job["total"] = len(files)
        log("info", "%s共发现 %d 个文件" % ("[预览] " if dry else "", len(files)))
        keep = set()
        for f in files:
            rel = f.relative_to(src)
            ext = f.suffix.lower()
            try:
                if ext in vexts:
                    dst = out / rel.with_suffix(".strm"); keep.add(dst)
                    if dst.exists() and not c["overwrite"]:
                        job["skipped"] += 1; log("skip", "跳过(已存在) " + str(rel))
                    else:
                        content = build_content(c, f)
                        if not dry:
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            dst.write_text(content, "utf-8")
                        job["created"] += 1; log("ok", "%s  →  %s" % (rel.with_suffix(".strm"), content))
                else:
                    dst = out / rel; keep.add(dst)
                    if dst.exists() and not c["overwrite"]:
                        job["skipped"] += 1
                    else:
                        if not dry:
                            dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(f, dst)
                        job["copied"] += 1; log("meta", "复制 " + str(rel))
            except Exception as e:
                job["error"] += 1; log("err", "%s: %s" % (rel, e))
            job["done"] += 1
        if c["clean"] and out.exists():
            n = 0
            for root, _, names in os.walk(out):
                for nm in names:
                    p = Path(root) / nm
                    if p.suffix.lower() == ".strm" and p not in keep:
                        n += 1
                        if not dry: p.unlink()
                        log("skip", "清理失效 " + str(p.relative_to(out)))
            log("info", "清理失效 strm: %d" % n)
        log("info", "完成 ✔")
    except Exception as e:
        job["error"] += 1; log("err", str(e))
    finally:
        with lock: job["running"] = False; job["finished"] = True

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, data, ctype="application/json"):
        b = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(200); self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path == "/": self.send((BASE / "index.html").read_bytes(), "text/html")
        elif self.path == "/api/config": self.send(cfg)
        elif self.path.startswith("/api/status"):
            since = int(self.path.split("since=")[-1]) if "since=" in self.path else 0
            with lock: d = {k: v for k, v in job.items() if k != "log"}; d["log"] = job["log"][since:]; d["next"] = len(job["log"])
            self.send(d)
        elif self.path.startswith("/api/ls"):
            p = self.path.split("p=", 1)[-1] if "p=" in self.path else ""
            from urllib.parse import unquote; p = unquote(p)
            try:
                if not p:
                    items = [{"n": "%s:\\" % l, "p": "%s:\\" % l} for l in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists("%s:\\" % l)] if os.name == "nt" else [{"n": "/", "p": "/"}]
                    self.send({"path": "", "items": items}); return
                d = sorted(x for x in Path(p).iterdir() if x.is_dir() and not x.name.startswith("."))
                par = str(Path(p).parent) if str(Path(p).parent) != p else ""
                self.send({"path": p, "parent": par, "items": [{"n": x.name, "p": str(x)} for x in d]})
            except Exception as e: self.send({"path": p, "items": [], "error": str(e)})
        else: self.send_error(404)
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or "{}")
        if self.path == "/api/start":
            if job["running"]: return self.send({"ok": False, "msg": "任务正在运行"})
            dry = body.pop("dry", False); cfg.update(body)
            CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
            threading.Thread(target=run, args=(dict(cfg), dry), daemon=True).start()
            self.send({"ok": True})
        else: self.send_error(404)

if __name__ == "__main__":
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    url = "http://127.0.0.1:%d" % PORT
    print("STRM 工具已启动:", url, "(关闭此窗口即退出)")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try: srv.serve_forever()
    except KeyboardInterrupt: pass
