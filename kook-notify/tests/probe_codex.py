"""Isolated Codex hook probe using a loopback fake model; no account or KOOK access.

Python is a development-only dependency. The installed plugin uses Bash/curl/jq.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import queue
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def main():
    root = Path(tempfile.mkdtemp(prefix="kook-codex-probe-"))
    home = root / "home"
    work = root / "work"
    home.mkdir()
    work.mkdir()
    events = root / "events.jsonl"
    recorder = root / "record.py"
    recorder.write_text(
        "import json,sys\nfrom pathlib import Path\n"
        "e=json.load(sys.stdin)\n"
        "e={k:e.get(k) for k in ['hook_event_name','tool_name','tool_use_id','turn_id','session_id']}\n"
        f"with Path({str(events)!r}).open('a',encoding='utf-8') as f: f.write(json.dumps(e)+'\\n')\n",
        encoding="utf-8",
    )
    command = f'"{Path(sys.executable).as_posix()}" "{recorder.as_posix()}"'
    hooks = {e: [{"hooks": [{"type": "command", "command": command,
                             "commandWindows": "& " + command, "timeout": 5}]}]
             for e in ["UserPromptSubmit", "PreToolUse", "PermissionRequest", "PostToolUse", "Stop"]}
    (home / "hooks.json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")
    calls = []
    approval_mode = "--approval" in sys.argv

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            # Requests may be compressed. The response sequence does not depend on prompts.
            calls.append(self.path)
            if len(calls) == 1 and approval_mode:
                item = {"type": "function_call", "id": "fc_probe", "call_id": "call_probe",
                        "name": "exec_command", "arguments": json.dumps({"cmd": "echo synthetic-probe",
                         "sandbox_permissions": "require_escalated", "justification": "Synthetic approval probe"})}
            elif len(calls) == 1:
                item = {"type": "function_call", "id": "fc_probe", "call_id": "call_probe",
                        "name": "request_user_input", "arguments": json.dumps({"questions": [
                            {"id": "probe", "header": "Probe", "question": "Choose A or B?",
                             "options": [{"label": "A", "description": "A"},
                                         {"label": "B", "description": "B"}]}]})}
            else:
                item = {"type": "message", "id": "msg_probe", "role": "assistant",
                        "status": "completed", "content": [{"type": "output_text", "text": "Probe done."}]}
            chunks = [
                {"type": "response.created", "response": {"id": f"resp_{len(calls)}"}},
                {"type": "response.output_item.done", "output_index": 0, "item": item},
                {"type": "response.completed", "response": {"id": f"resp_{len(calls)}",
                 "status": "completed", "output": [item], "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}},
            ]
            data = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (home / "config.toml").write_text(
        'model_provider = "probe"\nmodel = "gpt-5.4"\nweb_search = "disabled"\n'
        'cli_auth_credentials_store = "file"\n[features]\nhooks = true\nplugins = true\n'
        '[model_providers.probe]\nname = "Loopback probe"\nwire_api = "responses"\n'
        f'base_url = "http://127.0.0.1:{server.server_port}/v1"\n'
        'requires_openai_auth = false\nrequest_max_retries = 0\nstream_max_retries = 0\n',
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("OPENAI_", "KOOK_", "CODEX_"))}
    env["CODEX_HOME"] = str(home)
    plugin_mode = "--plugin" in sys.argv
    if plugin_mode:
        from test_hooks import HookTests
        fixture = HookTests()
        fixture.setUp()
        env.update({k: v for k, v in fixture.env.items() if k.startswith(("KOOK_", "TEST_")) or k in ("BASH_ENV", "HOME", "LC_ALL")})
        env["KOOK_NOTIFY_THRESHOLD"] = "0"
        repository = Path(__file__).resolve().parents[2]
        stage = root / "marketplace"
        shutil.copytree(repository / "kook-notify", stage / "kook-notify", ignore=shutil.ignore_patterns(".env", "__pycache__", "tests"))
        catalog = stage / ".agents/plugins/marketplace.json"
        catalog.parent.mkdir(parents=True)
        shutil.copyfile(repository / ".agents/plugins/marketplace.json", catalog)
        for args in [["marketplace", "add", str(stage)], ["add", "kook-notify@MSPlugins"]]:
            subprocess.run([shutil.which("codex"), "plugin", *args], env=env, cwd=root, capture_output=True, check=True, timeout=30)
    # This bypass is limited to generated recording hooks in the isolated test home.
    cmd = [shutil.which("codex"), "exec", "--skip-git-repo-check", "--ephemeral",
           "--dangerously-bypass-hook-trust", "--json", "-C", str(work), "Synthetic hook probe"]
    print("Probe directory:", root, flush=True)
    try:
        if "--plan" in sys.argv:
            proc = subprocess.Popen([shutil.which("codex"), "app-server", "--stdio"], env=env,
                                    cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            inbox = queue.Queue()
            def reader():
                for line in proc.stdout:
                    inbox.put(json.loads(line))
            threading.Thread(target=reader, daemon=True).start()
            def send(msg):
                proc.stdin.write((json.dumps(msg) + "\n").encode())
                proc.stdin.flush()
            send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "kook_probe", "version": "1"}, "capabilities": {"experimentalApi": True}}})
            deadline = time.monotonic() + 55
            completed = False
            try:
                while time.monotonic() < deadline:
                    msg = inbox.get(timeout=10)
                    method = msg.get("method", "")
                    if msg.get("id") == 1 and "result" in msg:
                        send({"method": "initialized"})
                        send({"id": 20, "method": "plugin/list", "params": {"cwds": [str(work)], "marketplaceKinds": ["local"]}})
                    elif msg.get("id") == 20:
                        assert not msg["result"]["marketplaceLoadErrors"], msg
                        send({"id": 2, "method": "hooks/list", "params": {"cwds": [str(work)]}})
                    elif msg.get("id") == 2:
                        found = msg["result"]["data"][0]
                        assert not found["errors"], found["errors"]
                        print("Discovered hook handlers:", len(found["hooks"]), flush=True)
                        send({"id": 3, "method": "thread/start", "params": {"cwd": str(work), "model": "gpt-5.4", "modelProvider": "probe", "approvalPolicy": "on-request" if approval_mode else "never", "ephemeral": True, "config": {"bypass_hook_trust": True}}})
                    elif msg.get("id") == 3 and "result" in msg:
                        tid = msg["result"]["thread"]["id"]
                        send({"id": 4, "method": "turn/start", "params": {"threadId": tid,
                              "input": [{"type": "text", "text": "Synthetic hook probe"}],
                              "collaborationMode": {"mode": "plan", "settings": {"model": "gpt-5.4", "reasoning_effort": "low", "developer_instructions": None}}}})
                    elif method == "item/commandExecution/requestApproval":
                        print("APPROVAL REQUEST (declined by probe)", flush=True)
                        if plugin_mode:
                            assert len(fixture.messages()) == 1, "Must notify before approval"
                        send({"id": msg["id"], "result": {"decision": "decline"}})
                    elif method == "item/tool/requestUserInput":
                        print("STRUCTURED INPUT REQUEST", flush=True)
                        if plugin_mode:
                            assert len(fixture.messages()) == 1, "Must notify before user answers"
                        send({"id": msg["id"], "result": {"answers": {"probe": {"answers": ["A"]}}}})
                    elif "requestUserInput" in method:
                        print("INPUT:", json.dumps(msg), flush=True)
                        send({"id": msg["id"], "result": {"answers": {"probe": {"answers": ["A"]}}}})
                    elif method.startswith("hook/"):
                        if method == "hook/completed":
                            run = msg["params"]["run"]
                            if run.get("source") == "plugin":
                                print("Plugin hook:", run["eventName"], run["status"], flush=True)
                            assert run["status"] == "completed", run
                    elif method == "turn/completed":
                        assert msg["params"]["turn"]["status"] == "completed", msg
                        completed = True
                        break
                    elif "error" in msg:
                        raise RuntimeError(msg)
                assert completed, "Probe did not finish"
                observed = [json.loads(line) for line in events.read_text().splitlines()]
                names = [e["hook_event_name"] for e in observed]
                if approval_mode:
                    assert "PermissionRequest" in names and names[-1] == "Stop", observed
                else:
                    assert names == ["UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"], observed
                    assert observed[1]["tool_name"] == "request_user_input", observed
                if plugin_mode:
                    assert len(fixture.messages()) == 2, fixture.messages()
                    fixture.tearDown()
                print("PASS: real Codex runtime hook sequence", names, flush=True)
                return 0
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                print(proc.stderr.read().decode(errors="replace")[-5000:])
        result = subprocess.run(cmd, env=env, capture_output=True, timeout=55)
        print(result.stdout.decode("utf-8", errors="replace"))
        print(result.stderr.decode("utf-8", errors="replace")[-6000:])
        print("Model requests:", len(calls))
        print("Hook events:", events.read_text() if events.exists() else "NONE")
        return result.returncode
    finally:
        server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
