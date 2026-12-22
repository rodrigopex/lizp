"""Drive tools/lizp-lsp over stdio with an independent JSON-RPC client.

Needs pygls in the running interpreter (frontends/lizp/lsp/requirements.txt).
Run as a script, it exits with status 77 (CTest SKIP_RETURN_CODE) without it.
"""

import importlib.util
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[4]
SERVER = ROOT / "tools/lizp-lsp"
MSLEEP = ROOT / "samples/zephyr/msleep"
TIMEOUT = 20.0


def uri(path: Path) -> str:
    return path.resolve().as_uri()


class Client:
    def __init__(self, encodings=None, *, server=SERVER):
        self.process = subprocess.Popen(
            [sys.executable, "-B", str(server)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.messages: queue.Queue = queue.Queue()
        self.diagnostics: dict[str, list] = {}
        self.next_id = 0
        threading.Thread(target=self._read, daemon=True).start()
        capabilities = {"textDocument": {"publishDiagnostics": {"relatedInformation": True}}}
        if encodings:
            capabilities["general"] = {"positionEncodings": encodings}
        self.initialized = self.request("initialize", {
            "processId": os.getpid(), "rootUri": None, "capabilities": capabilities,
            "initializationOptions": {}})
        self.notify("initialized", {})

    def _read(self):
        stream = self.process.stdout
        while True:
            headers = {}
            while True:
                line = stream.readline()
                if not line:
                    return
                if line in (b"\r\n", b"\n"):
                    break
                name, _, value = line.decode("ascii").partition(":")
                headers[name.strip().lower()] = value.strip()
            body = stream.read(int(headers["content-length"]))
            self.messages.put(json.loads(body))

    def send(self, message):
        body = json.dumps(message).encode("utf-8")
        self.process.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.process.stdin.flush()

    def notify(self, method, params):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def request(self, method, params):
        self.next_id += 1
        ident = self.next_id
        self.send({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
        found = self.wait(lambda message: message.get("id") == ident and "method" not in message)
        if "error" in found:
            raise AssertionError(found["error"])
        return found["result"]

    def wait(self, predicate, timeout=TIMEOUT):
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError("timed out waiting for the server")
            message = self.messages.get(timeout=remaining)
            if message.get("method") == "textDocument/publishDiagnostics":
                self.diagnostics[message["params"]["uri"]] = message["params"]["diagnostics"]
            if predicate(message):
                return message

    def wait_diagnostics(self, document_uri, predicate):
        if document_uri in self.diagnostics and predicate(self.diagnostics[document_uri]):
            return self.diagnostics[document_uri]
        self.wait(lambda message: message.get("method") == "textDocument/publishDiagnostics"
                  and message["params"]["uri"] == document_uri
                  and predicate(message["params"]["diagnostics"]))
        return self.diagnostics[document_uri]

    def open(self, path: Path, text=None):
        text = path.read_text(encoding="utf-8") if text is None else text
        self.notify("textDocument/didOpen", {"textDocument": {
            "uri": uri(path), "languageId": "lizp", "version": 1, "text": text}})

    def change(self, path: Path, text, version=2):
        self.notify("textDocument/didChange", {
            "textDocument": {"uri": uri(path), "version": version},
            "contentChanges": [{"text": text}]})

    def save(self, path: Path):
        self.notify("textDocument/didSave", {"textDocument": {"uri": uri(path)}})

    def close(self):
        self.request("shutdown", None)
        self.notify("exit", None)
        try:
            self.process.wait(timeout=TIMEOUT)
        finally:
            self.process.kill()
            self.process.stdin.close()
            self.process.stdout.close()
            self.stderr = self.process.stderr.read().decode("utf-8", "replace")
            self.process.stderr.close()


def codes(diagnostics):
    return [diagnostic.get("code") for diagnostic in diagnostics]


@unittest.skipUnless(importlib.util.find_spec("pygls"), "pygls is not installed")
class ServerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.app = self.root / "app"
        shutil.copytree(MSLEEP, self.app, ignore=shutil.ignore_patterns("build*"))
        self.policy, self.trait = self.app / "policy.lizp", self.app / "sleepy.lizp"
        self.out = self.root / "never-written"
        build = self.app / "build"
        build.mkdir()
        inputs = [str(self.app / name) for name in ("machine.lizp", "sleepy.lizp", "policy.lizp")]
        (build / "lizp_commands.json").write_text(json.dumps({"version": 1, "commands": [{
            "directory": str(ROOT),
            "arguments": [inputs[0], "--emit", "vm", "--trait", inputs[1],
                          "--behavior-source", inputs[2], "--declarations", "app.h",
                          "--out-dir", str(self.out)],
            "inputs": inputs}]}), encoding="utf-8")
        self.client = Client()
        self.addCleanup(self.client.process.kill)

    def tearDown(self):
        self.client.close()
        self.assertNotIn("Traceback", self.client.stderr)
        self.assertFalse(self.out.exists(), "the server must not write build outputs")

    def test_open_save_change_close(self):
        client = self.client
        client.open(self.policy)
        warning, = client.wait_diagnostics(uri(self.policy), lambda d: codes(d) == ["W_ZEPHYR_MSLEEP"])
        self.assertEqual(warning["range"], {"start": {"line": 2, "character": 17},
                                            "end": {"line": 2, "character": 44}})
        self.assertEqual((warning["severity"], warning["source"]), (2, "lizpc"))

        # Reader errors appear while typing, without a save.
        client.change(self.policy, "(import zephyr as z)\n(behavior step\n  (oops")
        errors = client.wait_diagnostics(
            uri(self.policy), lambda d: any(x["message"] == "reader: unclosed list" for x in d))
        error = [x for x in errors if x["source"] == "lizp"][0]
        # The innermost unclosed list, "(oops", is reported.
        self.assertEqual(error["range"]["start"], {"line": 2, "character": 2})

        # A broken unsaved trait buffer is checked on save and reported in the trait.
        bad_trait = self.trait.read_text(encoding="utf-8").replace(
            ":result u32", ":result u32 :bogus 1")
        client.change(self.policy, self.policy.read_text(encoding="utf-8"), version=3)
        client.open(self.trait, bad_trait)
        client.save(self.policy)
        trait_errors = client.wait_diagnostics(
            uri(self.trait), lambda d: any(x["source"] == "lizpc" and x["severity"] == 1 for x in d))
        self.assertIn("bogus", [x for x in trait_errors if x["source"] == "lizpc"][0]["message"])
        client.wait_diagnostics(uri(self.policy), lambda d: d == [])

        # Closing clears the file's diagnostics.
        client.notify("textDocument/didClose", {"textDocument": {"uri": uri(self.trait)}})
        client.wait_diagnostics(uri(self.trait), lambda d: d == [])

    def test_macro_trace_is_related_information(self):
        text = ("(import zephyr as z)\n(defmacro pause (x) `(z.msleep ,x))\n"
                "(behavior step :requires sleepy :input n :package-version 2\n"
                "  (app.remaining (pause (app.duration n)))\n  n)\n")
        commands = self.app / "build/lizp_commands.json"
        data = json.loads(commands.read_text(encoding="utf-8"))
        data["commands"][0]["arguments"] += ["--tier", "templates"]
        commands.write_text(json.dumps(data), encoding="utf-8")
        self.client.open(self.policy, text)
        warning, = self.client.wait_diagnostics(
            uri(self.policy), lambda d: codes(d) == ["W_ZEPHYR_MSLEEP"])
        related = warning["relatedInformation"]
        self.assertTrue(related)
        self.assertTrue(all(item["location"]["uri"] == uri(self.policy) for item in related))

    def test_file_without_build_context(self):
        lone = self.root / "lone.lizp"
        lone.write_text("(behavior lone)\n", encoding="utf-8")
        self.client.open(lone)
        notice, = self.client.wait_diagnostics(uri(lone), lambda d: codes(d) == ["no-build-context"])
        self.assertEqual(notice["severity"], 3)

    def test_syntax_requests(self):
        text = "(behavior b\n  (defvar x 0 :type u32)\n  (defentry-default ()\n    (😀 x.y)))\n"
        lone = self.root / "syntax.lizp"
        lone.write_text(text, encoding="utf-8")
        self.client.open(lone)
        document = {"textDocument": {"uri": uri(lone)}}
        tokens = self.client.request("textDocument/semanticTokens/full", document)["data"]
        legend = self.client.initialized["capabilities"]["semanticTokensProvider"]["legend"]
        decoded, line, column = [], 0, 0
        for index in range(0, len(tokens), 5):
            delta_line, delta_column, length, kind, _ = tokens[index:index + 5]
            line, column = line + delta_line, (column + delta_column if delta_line == 0 else delta_column)
            decoded.append((line, column, length, legend["tokenTypes"][kind]))
        # The emoji is two UTF-16 units, so x.y starts at character 8, not 7.
        self.assertIn((3, 8, 3, "function"), decoded)
        self.assertIn((1, 20, 3, "type"), decoded)
        folds = self.client.request("textDocument/foldingRange", document)
        self.assertEqual(sorted((f["startLine"], f["endLine"]) for f in folds), [(0, 3), (2, 3)])
        behavior, = self.client.request("textDocument/documentSymbol", document)
        self.assertEqual((behavior["name"], behavior["kind"]), ("b", 5))
        self.assertEqual([child["name"] for child in behavior["children"]], ["x", "default"])


@unittest.skipUnless(importlib.util.find_spec("pygls"), "pygls is not installed")
class EncodingTest(unittest.TestCase):
    def test_utf32_when_the_client_prefers_it(self):
        client = Client(encodings=["utf-32", "utf-16"])
        self.addCleanup(client.process.kill)
        try:
            self.assertEqual(client.initialized["capabilities"]["positionEncoding"], "utf-32")
            with tempfile.TemporaryDirectory() as directory:
                path = Path(os.path.realpath(directory)) / "e.lizp"
                path.write_text("(😀 x.y)", encoding="utf-8")
                client.open(path)
                data = client.request("textDocument/semanticTokens/full",
                                      {"textDocument": {"uri": uri(path)}})["data"]
                self.assertEqual(data[:3], [0, 3, 3])
        finally:
            client.close()


if __name__ == "__main__":
    if importlib.util.find_spec("pygls") is None:
        print("SKIP: pygls is not installed for", sys.executable)
        raise SystemExit(77)
    unittest.main()
