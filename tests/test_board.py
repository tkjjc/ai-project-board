"""End-to-end checks using only Python's standard library and temporary projects."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]
DATA = "项目.json"
HTML = "项目看板.html"


def command(root, *args):
    return [sys.executable, "-B", str(root / "board.py"), *map(str, args)]


def cli(root, *args, expect=0):
    proc = subprocess.run(command(root, *args, "--json"), capture_output=True,
                          encoding="utf-8", timeout=30)
    assert proc.returncode == expect, (proc.returncode, proc.stdout, proc.stderr)
    assert not proc.stderr and len(proc.stdout.splitlines()) == 1, (proc.stdout, proc.stderr)
    row = json.loads(proc.stdout)
    assert row["ok"] is (expect == 0), row
    assert row["command"] == args[0], row
    if expect:
        assert row["error"], row
    else:
        assert re.fullmatch("[a-f0-9]{64}", row["version"]), row
    return row


def payload(root):
    page = (root / HTML).read_text(encoding="utf-8")
    return json.loads(page.split('<script id="payload" type="application/json">')[1]
                      .split("</script>")[0])["data"]


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@contextmanager
def server(root):
    proc = subprocess.Popen(command(root, "serve", "--port", 0), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, encoding="utf-8")
    try:
        line = proc.stdout.readline()
        assert line.startswith("http://127.0.0.1:"), line or proc.stderr.read()
        yield line.split()[0]
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        proc.stdout.close()
        proc.stderr.close()


class BoardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="board-test-")
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve() / "样例 A"
        self.project.mkdir()
        self.init = cli(ROOT, "init", self.project, "--name", "项目 甲")
        self.root = self.project / "项目看板"
        self.src = self.root / DATA
        self.page = self.root / HTML
        self.backup = self.root / (DATA + ".bak")
        self.initial = self.src.read_bytes()

    def draft(self, name):
        info = cli(self.root, "draft")
        path = Path(info["file"])
        self.assertEqual(self.src.read_bytes(), path.read_bytes())
        data = json.loads(path.read_bytes())
        data["project"]["name"] = name
        save(path, data)
        return path, info["version"]

    def test_template_and_new_project(self):
        cli(ROOT, "check")
        self.assertEqual(payload(ROOT), json.loads((ROOT / DATA).read_bytes()))
        self.assertEqual(Path(self.init["board"]), self.root)
        self.assertEqual(Path(self.init["snapshot"]), self.page)
        self.assertEqual(self.init["version"], hashlib.sha256(self.initial).hexdigest())
        self.assertEqual(payload(self.root), json.loads(self.initial))
        self.assertEqual(payload(self.root)["project"]["name"], "项目 甲")
        self.assertFalse(any(self.root.joinpath("证据").iterdir()))
        for key in "stages criteria evidence updates risks decisions team runs".split():
            self.assertEqual(payload(self.root)[key], [])
        self.assertEqual(list(self.project.iterdir()), [self.root])

    def test_agent_instructions(self):
        for root in (ROOT, self.root):
            rules = (root / "AGENTS.md").read_text(encoding="utf-8")
            for cmd in ("init", "check", "draft", "apply", "--base", "--json"):
                self.assertIn(cmd, rules)
            for name in ("CLAUDE.md", "GEMINI.md"):
                ref = (root / name).read_text(encoding="utf-8").strip()
                self.assertTrue(ref.startswith("@"))
                self.assertEqual((root / ref[1:]).resolve(), root / "AGENTS.md")
            copilot = root / ".github/copilot-instructions.md"
            self.assertIn("../AGENTS.md", copilot.read_text(encoding="utf-8"))
            prompt = (root / "AI配置提示词.txt").read_text(encoding="utf-8")
            self.assertNotRegex(prompt, r"[A-Za-z]:\\")
            self.assertIn("draft --json", prompt)

    def test_init_never_overwrites(self):
        cli(ROOT, "init", self.project, expect=1)
        cli(ROOT, "init", ROOT, expect=1)
        cli(ROOT, "init", self.project / "missing", expect=1)
        self.assertEqual(self.src.read_bytes(), self.initial)

    def test_unicode_output_and_classic_cli(self):
        proc = subprocess.run(command(self.root, "check"), capture_output=True,
                              encoding="utf-8", check=True, timeout=20)
        self.assertEqual(proc.stdout.strip(), "校验通过 " + self.init["version"])
        self.page.unlink()
        subprocess.run(command(self.root), capture_output=True, check=True, timeout=20)
        self.assertEqual(payload(self.root), json.loads(self.initial))

    def test_round_trip_and_noop(self):
        path, base = self.draft("项目 </script> & 🔖")
        candidate = cli(self.root, "check", path)
        self.assertNotEqual(base, candidate["version"])
        applied = cli(self.root, "apply", path, "--base", base)
        self.assertTrue(applied["changed"])
        self.assertEqual(applied["version"], candidate["version"])
        self.assertEqual(cli(self.root, "check")["version"], candidate["version"])
        self.assertEqual(payload(self.root), json.loads(path.read_bytes()))
        self.assertNotIn("项目 </script>", self.page.read_text(encoding="utf-8"))
        self.assertEqual(self.backup.read_bytes(), self.initial)
        repeated = cli(self.root, "apply", path, "--base", applied["version"])
        self.assertFalse(repeated["changed"])
        self.assertEqual(self.backup.read_bytes(), self.initial)

    def test_bad_input_preserves_board(self):
        path, base = self.draft("待修改")
        page = self.page.read_bytes()
        for content in (b"{", b'{"x":1,"x":2}', b'{"project":{}}', b"\xff"):
            path.write_bytes(content)
            cli(self.root, "apply", path, "--base", base, expect=1)
        cli(self.root, "apply", self.src, "--base", base, expect=1)
        self.assertEqual(self.src.read_bytes(), self.initial)
        self.assertEqual(self.page.read_bytes(), page)
        self.assertFalse(self.backup.exists())

    def test_rebuild_after_snapshot_failure(self):
        path, base = self.draft("待恢复的快照")
        self.page.unlink()
        self.page.mkdir()
        result = cli(self.root, "apply", path, "--base", base, expect=1)
        self.assertIn("build", result["error"])
        self.assertEqual(self.src.read_bytes(), path.read_bytes())
        self.assertEqual(self.backup.read_bytes(), self.initial)
        self.page.rmdir()
        rebuilt = cli(self.root, "build")
        self.assertEqual(rebuilt["version"], cli(self.root, "check")["version"])
        self.assertEqual(payload(self.root), json.loads(path.read_bytes()))

    def test_validation_and_missing_evidence(self):
        path, _ = self.draft("测试校验")
        data = json.loads(self.initial)
        for key, items in (
            ("stages", [{"id": "一", "title": "准备", "state": "完成"}]),
            ("stages", [{"id": "一", "title": "准备", "state": "进行中",
                         "evidence": ["没有登记"]}]),
            ("runs", [{"id": "R", "time": "今天", "title": "测试", "code": True}]),
            ("evidence", [{"id": "E", "title": "记录", "file": "missing.txt"}]),
            ("evidence", [{"id": "E", "title": "记录", "file": "../项目.json"}]),
        ):
            save(path, {**data, key: items})
            cli(self.root, "check", path, expect=1)

    def test_conflicting_writers(self):
        first, base = self.draft("张三")
        second, other_base = self.draft("李四")
        self.assertEqual(base, other_base)
        self.assertNotEqual(first, second)

        def attempt(path):
            proc = subprocess.run(command(self.root, "apply", path, "--base", base, "--json"),
                                  capture_output=True, encoding="utf-8", timeout=30)
            self.assertEqual(json.loads(proc.stdout)["ok"], proc.returncode == 0)
            return proc.returncode

        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(attempt, [first, second]))
        self.assertEqual(sorted(codes), [0, 1])
        winner, loser = (first, second) if codes[0] == 0 else (second, first)
        cli(self.root, "apply", loser, "--base", base, expect=1)
        self.assertEqual(self.src.read_bytes(), winner.read_bytes())
        self.assertEqual(self.backup.read_bytes(), self.initial)
        self.assertEqual(payload(self.root), json.loads(winner.read_bytes()))

    def test_live_board_and_evidence(self):
        path, base = self.draft("实时演示")
        data = json.loads(path.read_bytes())
        file = "复核/记录 1.md"
        evidence = self.root / "证据" / file
        evidence.parent.mkdir()
        evidence.write_text("公开记录", encoding="utf-8")
        (evidence.parent / "其他.txt").write_text("未登记", encoding="utf-8")
        data["evidence"] = [{"id": "A", "title": "记录", "file": file}]
        save(path, data)
        opener = build_opener(ProxyHandler({}))
        with server(self.root) as url:
            def get(route):
                with opener.open(url + quote(route), timeout=5) as response:
                    return response.read()

            self.assertEqual(json.loads(get("api/data"))["data"], json.loads(self.initial))
            cli(self.root, "apply", path, "--base", base)
            self.assertEqual(json.loads(get("api/data"))["data"], data)
            self.assertIn("实时演示", get("").decode())
            self.assertEqual(get("证据/" + file).decode(), "公开记录")
            for route in ("证据/复核/其他.txt", DATA, DATA + ".bak", path.name):
                with self.assertRaises(HTTPError) as error:
                    get(route)
                self.assertEqual(error.exception.code, 404)
            self.src.write_bytes(b"{")
            with self.assertRaises(HTTPError) as error:
                get("api/data")
            self.assertEqual(error.exception.code, 503)
            self.src.write_bytes(path.read_bytes())
            self.assertEqual(json.loads(get("api/data"))["data"], data)


if __name__ == "__main__":
    unittest.main()
