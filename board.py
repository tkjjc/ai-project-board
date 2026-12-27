"""本机项目看板 · Python 3.9+ 标准库。运行 python board.py -h 查看命令。"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import datetime as dt
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent
DATA, HTML, TEMPLATE = "项目.json", "项目看板.html", "board.template.html"
COPY = ("board.py", TEMPLATE, "使用说明.md", "AI配置提示词.txt", "启动实时看板.cmd", "更新快照.cmd",
        "AGENTS.md", "CLAUDE.md", "GEMINI.md", ".github/copilot-instructions.md", ".gitignore")
LISTS = "stages criteria evidence updates risks decisions team runs".split()
EXT = {".md", ".txt", ".log", ".csv", ".json"}
STATES = "未开始 进行中 待审核 审核中 返修中 待复审 待授权 待裁定 阻塞 已通过 暂停 已取消"
AUDIT = "待审核 审核中 通过 驳回 待复审 阻塞"
ACCEPT = "未测 待签收 通过 失败 阻塞 不适用"

def check(test, msg):
    if not test:
        raise ValueError(msg)

def unique_object(pairs):
    out = {}
    for k, v in pairs:
        check(k not in out, f"重复字段 {k!r}")
        out[k] = v
    return out

def text_list(values, where, valid=None):
    check(type(values) is list, where + " 需要数组")
    for value in values:
        check(isinstance(value, str) and value.strip(), where + " 需要非空字符串")
        if valid is not None:
            check(value in valid, f"{where} 引用不存在的编号 {value!r}")

def fields(obj, label, required, optional="", other=""):
    check(type(obj) is dict, label + " 需要对象")
    names = (required + " " + optional).split()
    unknown = obj.keys() - set(names + other.split())
    check(not unknown, f"{label} 未知字段 {sorted(unknown)}")
    for k in names:
        value = obj.get(k, "")
        check(type(value) is str, f"{label}.{k} 需要字符串")
        if k in required.split():
            check(value.strip() and value == value.strip(), f"{label}.{k} 不能为空或带首尾空格")
            if k == "id":
                check(not re.search(r"[\x00-\x1f\x7f]", value), f"{label}.id 不能有控制符")

def status(obj, allowed, label):
    check(obj["state"] in allowed.split(), f"{label}.state 可选 {allowed}")

def evidence_path(root, name):
    parts = name.split("/")
    for part in ["证据", *parts]:
        check(part and part == part.strip() and not part.endswith(".")
              and not re.search(r'[\\:*?"<>|%#\x00-\x1f\x7f]', part)
              and not re.match(r"^(?:con|aux|prn|nul|com[0-9]|lpt[0-9])(?:\.|$)", part, re.I),
              f"证据路径不合法 {name!r}")
    check(Path(name).suffix.lower() in EXT, f"证据类型不允许 {name!r}")
    p = root
    for part in ["证据", *parts]:
        p = p / part
        info = p.lstat()
        check(not stat.S_ISLNK(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & 0x400),
              f"证据不得使用符号链接或联接 {name!r}")
    check(p.resolve(strict=True).is_relative_to(root / "证据") and
          stat.S_ISREG(info.st_mode) and info.st_nlink == 1, f"证据须为独立普通文件 {name!r}")
    return p

def validate(data, root):
    fields(data, "根", "", "", "project " + " ".join(LISTS))
    project = data.get("project")
    fields(project, "project", "name", "scope focus note next", "goals")
    for k in LISTS:
        check(type(data.get(k)) is list, k + " 需要数组，暂无记录用 []")
    goals = project.get("goals", [])
    check(type(goals) is list, "project.goals 需要数组")
    for goal in goals:
        fields(goal, "project.goals[]", "title", "detail")
    ids = {}
    for k in ("evidence", "stages", "criteria", "runs"):
        ids[k] = set()
        for i, obj in enumerate(data[k]):
            ident = obj.get("id") if isinstance(obj, dict) else None
            check(type(ident) is str and ident not in ids[k], f"{k}[{i}] 编号缺失或重复 {ident!r}")
            ids[k].add(ident)
    def refs(obj, label):
        text_list(obj.get("evidence", []), label + ".evidence", ids["evidence"])
    registry = {}
    for item in data["evidence"]:
        fields(item, "evidence[]", "id title file", "kind note")
        path = evidence_path(root, item["file"])
        registry["/证据/" + item["file"]] = path
    for item in data["stages"]:
        key = "stages." + item["id"]
        fields(item, key, "id title state", "group owner dependency work exit estimate",
               "steps remaining reviews evidence")
        status(item, STATES, key)
        refs(item, key)
        text_list(item.get("remaining", []), key + ".remaining")
        for k in ("steps", "reviews"):
            check(type(item.get(k, [])) is list, key + "." + k + " 需要数组")
        for s in item.get("steps", []):
            fields(s, key + ".steps[]", "title owner method pass", "", "done evidence")
            check(type(s.get("done")) is bool, key + ".steps[].done 需要 true 或 false")
            refs(s, key + ".steps[]")
        for rev in item.get("reviews", []):
            fields(rev, key + ".reviews[]", "time by state summary", "fix", "evidence")
            status(rev, AUDIT, key + ".reviews[]")
            refs(rev, key + ".reviews[]")
    for item in data["criteria"]:
        fields(item, "criteria[]", "id title state method pass", "scope ref note", "stages evidence")
        text_list(item.get("stages", []), "criteria.stages", ids["stages"])
        status(item, ACCEPT, "criteria." + item["id"])
        refs(item, "criteria[]")
    for k, required, optional in (
        ("updates", "time title", "detail"),
        ("risks", "state title", "detail owner"),
        ("decisions", "state title", "detail by time"),
        ("team", "owner title state", "detail"),
        ("runs", "id time title", "duration reason detail"),
    ):
        for obj in data[k]:
            fields(obj, k + "[]", required, optional, "evidence" + (" code expected" if k == "runs" else ""))
            refs(obj, k + "[]")
            if k == "runs":
                for field in ["code", "expected"]:
                    value = obj.get(field, 0)
                    check((type(value) is int and abs(value) < 2**53)
                          or (field == "code" and field in obj and value is None),
                          "runs[]." + field + " 需要整数，运行中用 code: null")
                check("code" in obj, "runs[].code 不能为空，运行中用 null")
    return registry

def stamp(ts):
    return dt.datetime.fromtimestamp(ts).astimezone().isoformat(sep=" ", timespec="seconds")

def read_board(root=ROOT, src=None):
    src = src or root / DATA
    with src.open("rb") as stream:
        raw = stream.read()
        updated = stamp(os.fstat(stream.fileno()).st_mtime)
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object)
    registry = validate(data, root)
    times = {key.removeprefix("/证据/"): stamp(p.stat().st_mtime) for key, p in registry.items()}
    body = json.dumps(dict(data=data, updated=updated, fileTimes=times),
                      ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    body.encode("utf-8")
    return body, registry, raw

def render(root, body):
    tpl = (root / TEMPLATE).read_text(encoding="utf-8")
    check(tpl.count("@@BOARD_JSON@@") == 1, "模板缺少唯一的数据位置")
    safe = body.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return tpl.replace("@@BOARD_JSON@@", safe).encode("utf-8")

def atomic(path, contents):
    # 同目录临时文件，先落盘再替换，写入失败不截断旧文件。
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".board-", delete=False)
    try:
        with tmp:
            tmp.write(contents)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)

@contextmanager
def write_lock():
    # 锁定同一文件，不删除锁文件。进程退出时由系统释放锁。
    with (ROOT / ".board.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("无法取得看板写入锁，请稍后重新检查版本再试") from exc
        yield

def build(root=ROOT):
    payload, _, _ = read_board(root)
    page = render(root, payload)
    atomic(root / HTML, page)
    return page

def init(target, name):
    target = target.expanduser().resolve(strict=True)
    check(target.is_dir() and not target.is_relative_to(ROOT), "请选择母版目录外已存在的项目文件夹")
    new = target / "项目看板"
    check(not new.exists() and not new.is_symlink(), f"目标已存在，未覆盖 {new}")
    empty = {k: [] for k in LISTS}
    empty["project"] = dict(name=name or target.name or "新项目", scope="", focus="", note="", next="", goals=[])
    validate(empty, new)
    for filename in COPY:
        check((ROOT / filename).is_file(), "母版缺少 " + filename)
    render(ROOT, "{}")
    new.mkdir()
    for filename in COPY:
        (new / filename).parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / filename, new / filename)
    (new / "证据").mkdir()
    atomic(new / DATA, (json.dumps(empty, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    build(new)
    return new

def digest(data):
    return hashlib.sha256(data).hexdigest()

def draft():
    # 版本与副本来自同一次读取。多个维护者可以各自编辑独立候选。
    body, _, contents = read_board()
    render(ROOT, body)
    with tempfile.NamedTemporaryFile(dir=ROOT, prefix="candidate-", suffix=".json", delete=False) as f:
        f.write(contents)
    return Path(f.name), digest(contents)

def apply(src, revision):
    src = src.resolve(strict=True)
    dst = ROOT / DATA
    check(src != dst and src != ROOT / HTML, "请使用独立的候选 JSON 文件")
    body, _, contents = read_board(src=src)
    render(ROOT, body)
    current = dst.read_bytes()
    check(digest(current) == revision.lower(), "原数据已变化，请重新读取、合并后再提交")
    if current != contents:
        atomic(ROOT / "项目.json.bak", current)
        check(dst.read_bytes() == current, "原数据已变化，已停止写入")
        atomic(dst, contents)
    try:
        build()
    except ERRORS as exc:
        raise ValueError(f"数据已就位，但快照更新失败。请先 check，再 build：{exc}") from exc
    return current != contents

ERRORS = (OSError, ValueError, RecursionError, OverflowError, RuntimeError)

class Page(BaseHTTPRequestHandler):
    def reply(self, body, kind, code=200):
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        host = "127.0.0.1:" + str(self.server.server_port)
        if (self.headers.get("Host") != host or self.headers.get("Origin", "http://" + host) != "http://" + host
                or self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")):
            return self.reply(b"Forbidden", "text/plain", 403)
        try:
            path = urllib.parse.unquote(self.path.split("?", 1)[0], errors="strict")
            if path not in ("/", "/" + HTML, "/api/data") and not path.startswith("/证据/"):
                return self.reply(b"Not found", "text/plain", 404)
            payload, registry, _ = read_board()
            if path in ("/", "/" + HTML):
                return self.reply(render(ROOT, payload), "text/html")
            if path == "/api/data":
                return self.reply(payload.encode(), "application/json")
            if path in registry:
                return self.reply(registry[path].read_bytes(), "text/plain")
            return self.reply(b"Not found", "text/plain", 404)
        except (BrokenPipeError, ConnectionResetError):
            return
        except ERRORS as exc:
            print("读取失败", exc, file=sys.stderr, flush=True)
            if self.path in ("/", "/" + urllib.parse.quote(HTML)):
                return self.reply(self.server.fallback, "text/html")
            return self.reply(b"Data unavailable", "text/plain", 503)

    def log_message(self, *args):
        pass

def serve(port, launch):
    check(0 <= port <= 65535, "端口应在 0 到 65535 之间")
    with write_lock():
        fallback = build()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Page)
    except OSError as exc:
        if exc.errno not in (errno.EADDRINUSE, errno.EACCES, 10048, 10013):
            raise
        server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    with server:
        server.fallback = fallback
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, "  按 Ctrl+C 停止", flush=True)
        if launch:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

def run(args):
    command = args.command or "build"
    root = ROOT
    src = root / DATA
    result = {"ok": True, "command": command}
    if command == "check":
        src = args.file.resolve(strict=True)
        body, _, contents = read_board(src=src)
        render(ROOT, body)
        version = digest(contents)
        message = "校验通过 " + version
    elif command == "draft":
        src, version = draft()
        message = f"已创建候选 {src}\n原版本 {version}"
    else:
        if command == "init":
            root = init(args.target, args.name)
            src = root / DATA
            version = digest(src.read_bytes())
            message = f"已新建空白看板 {root}"
        else:
            with write_lock():
                if command == "apply":
                    result["changed"] = apply(args.file, args.base)
                else:
                    build()
                version = digest(src.read_bytes())
            message = f"已生成 {root / HTML}"
        result["snapshot"] = str(root / HTML)
    result.update(board=str(root), file=str(src), version=version)
    return result, message

def main():
    parser = argparse.ArgumentParser(description="本地项目看板")
    sub = parser.add_subparsers(dest="command")
    build_cmd = sub.add_parser("build", help="校验并生成快照（默认）")
    draft_cmd = sub.add_parser("draft", help="创建独立候选副本并给出原版本")
    check_cmd = sub.add_parser("check", help="校验数据并显示内容版本")
    check_cmd.add_argument("file", nargs="?", type=Path, default=ROOT / DATA)
    init_cmd = sub.add_parser("init", help="在指定项目目录下新建空白看板")
    init_cmd.add_argument("target", type=Path)
    init_cmd.add_argument("--name")
    put = sub.add_parser("apply", help="校验候选数据，核对旧版本后替换并生成快照")
    put.add_argument("file", type=Path)
    put.add_argument("--base", required=True, help="draft 或改动前 check 返回的原版本")
    for cmd in (build_cmd, check_cmd, init_cmd, draft_cmd, put):
        cmd.add_argument("--json", action="store_true", help="输出一行 JSON 供自动化工具读取")
    live = sub.add_parser("serve", help="开启本机实时看板")
    live.add_argument("--port", type=int, default=18762)
    live.add_argument("--open", action="store_true")
    args = parser.parse_args()
    if args.command == "serve":
        serve(args.port, args.open)
        return
    machine = getattr(args, "json", False)
    try:
        result, message = run(args)
    except ERRORS as exc:
        if not machine:
            raise
        print(json.dumps({"ok": False, "command": args.command, "error": str(exc)}))
        sys.exit(1)
    print(json.dumps(result) if machine else message)

if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        main()
    except ERRORS as exc:
        print("看板操作失败", exc, file=sys.stderr)
        sys.exit(1)
