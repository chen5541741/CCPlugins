"""Public hook/CLI contract tests. HTTP is replaced at the curl process boundary."""
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1]


def find_bash():
    if os.name != "nt":
        return shutil.which("bash")
    override = os.environ.get("KOOK_GIT_BASH")
    git = shutil.which("git")
    choices = [override, str(Path(git).parent.parent / "bin/bash.exe") if git else None,
               r"C:\Program Files\Git\bin\bash.exe"]
    return next((p for p in choices if p and Path(p).is_file()), None)


BASH = find_bash()


class HookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kook test ")
        self.root = Path(self.temp.name)
        self.plugin = self.root / "插件 copy"
        shutil.copytree(PLUGIN / "scripts", self.plugin / "scripts")
        self.home = self.root / "home"
        self.home.mkdir()
        self.project = self.root / "项目 with spaces"
        self.project.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.output = self.root / "messages.jsonl"
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("KOOK_", "CLAUDE_", "PLUGIN_", "ANTIGRAVITY_"))}
        self.env.update(HOME=self.home.as_posix(), KOOK_STATE_DIR=(self.root / "state").as_posix(),
                        KOOK_BOT_TOKEN="fake-test-token", KOOK_TARGET_TYPE="channel",
                        KOOK_TARGET_ID="123", TEST_NOW="1000", TEST_OUTPUT=self.output.as_posix(), LC_ALL="C.UTF-8")
        self.write_script("curl", '#!/usr/bin/env bash\ncat >> "$TEST_OUTPUT"\nprintf "\\n" >> "$TEST_OUTPUT"\n'
                          '[ "${TEST_CURL_FAIL:-0}" = 1 ] && exit 28\n'
                          'printf \'%s\\n\' \'{"code":0,"data":{"msg_id":"fake-id"}}\'\n')
        self.write_script("date", '#!/usr/bin/env bash\nprintf "%s\\n" "$TEST_NOW"\n')
        # Pass Unix-style PATH only to Bash; do not alter the parent process PATH.
        original = subprocess.check_output([BASH, "-c", 'printf "%s" "$PATH"'], env=self.env).decode()
        posix_bin = subprocess.check_output([BASH, "-c", 'cd "$1" && pwd', "--", self.bin.as_posix()], env=self.env).decode().strip()
        # Git Bash prepends its own directories at startup on Windows. BASH_ENV
        # installs the fake boundary after startup, also for nested push.sh.
        bash_env = self.root / "bash-env"
        bash_env.write_text('export PATH="' + posix_bin + ':$PATH"\n', encoding="utf-8")
        self.env["BASH_ENV"] = bash_env.as_posix()
        check = subprocess.check_output([BASH, "-c", "command -v curl"], env=self.env).decode().strip()
        self.assertEqual(check, posix_bin + "/curl", "Refusing test without fake curl")

    def tearDown(self):
        self.temp.cleanup()

    def write_script(self, name, content):
        script = self.bin / name
        script.write_text(content, encoding="utf-8", newline="\n")
        script.chmod(0o755)

    def call(self, event, now=1000, platform="codex", **fields):
        payload = {"hook_event_name": event, "session_id": "session-123", "turn_id": "turn-1",
                   "cwd": str(self.project), **fields}
        env = {**self.env, "TEST_NOW": str(now)}
        result = subprocess.run([BASH, (self.plugin / "scripts/on-event.sh").as_posix(), platform],
                                input=json.dumps(payload, ensure_ascii=False).encode(),
                                env=env, cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertEqual(result.stdout, b"")
        self.assertNotIn(b"fake-test-token", result.stderr)
        return result

    def call_agy(self, event, now=1000, **fields):
        payload = {"hookEventName": event, "conversationId": "conv-12345678",
                   "rootConversationId": "conv-12345678", "cwd": str(self.project), **fields}
        env = {**self.env, "TEST_NOW": str(now)}
        result = subprocess.run([BASH, (self.plugin / "scripts/on-event.sh").as_posix(), "antigravity"],
                                input=json.dumps(payload, ensure_ascii=False).encode(),
                                env=env, cwd=self.plugin, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertEqual(result.stdout.strip(), b"{}")
        self.assertNotIn(b"fake-test-token", result.stderr)
        return result

    def messages(self):
        return [json.loads(line) for line in self.output.read_text(encoding="utf-8").splitlines() if line.strip()] if self.output.exists() else []

    def test_threshold_and_dedup(self):
        self.call("UserPromptSubmit")
        self.call("Stop", 1059)
        self.assertEqual(self.messages(), [])
        self.call("UserPromptSubmit", turn_id="turn-2")
        self.call("Stop", 1060, turn_id="turn-2")
        self.call("Stop", 1061, turn_id="turn-2")
        self.assertEqual(len(self.messages()), 1)
        self.assertIn("Codex 本轮结束 · 1m0s", self.messages()[0]["content"])
        self.assertIn("项目 with spaces", self.messages()[0]["content"])

    def test_prompt_replay_does_not_reset_codex_clock(self):
        self.call("UserPromptSubmit")
        self.call("UserPromptSubmit", 1050)
        self.call("Stop", 1060)
        self.assertEqual(len(self.messages()), 1)

    def test_permission_immediate_private_and_dedup(self):
        for _ in range(2):
            self.call("PermissionRequest", tool_name="Bash", tool_input={"command": "secret-command"})
        self.assertEqual(len(self.messages()), 1)
        self.assertIn("需要权限审批 · Bash", self.messages()[0]["content"])
        self.assertNotIn("secret-command", self.messages()[0]["content"])
        self.call("PostToolUse", tool_name="Bash", tool_use_id="one")
        self.call("PermissionRequest", tool_name="Bash", tool_input={"command": "secret-command"})
        self.assertEqual(len(self.messages()), 2)

    def test_structured_questions_are_per_call(self):
        for request in ["q1", "q1", "q2"]:
            self.call("PreToolUse", tool_name="request_user_input", tool_use_id=request,
                      tool_input={"questions": [{"question": "secret question"}]})
        self.assertEqual(len(self.messages()), 2)
        self.assertNotIn("secret question", self.messages()[0]["content"])

    def test_new_permission_attempt_after_decline_is_not_duplicate(self):
        for call_id in ["call-1", "call-2"]:
            self.call("PreToolUse", tool_name="Bash", tool_use_id=call_id, tool_input={"command": "echo test"})
            for _ in range(2):
                self.call("PermissionRequest", tool_name="Bash", tool_input={"command": "echo test"})
            # A declined operation has no PostToolUse in the verified runtime.
        self.assertEqual(len(self.messages()), 2)

    def test_answer_then_normal_completion(self):
        self.call("UserPromptSubmit")
        self.call("PreToolUse", tool_name="request_user_input", tool_use_id="q1")
        self.call("PostToolUse", tool_name="request_user_input", tool_use_id="q1")
        self.call("Stop", 1100, last_assistant_message="Implemented and tested.")
        self.assertEqual(len(self.messages()), 2)
        self.assertIn("本轮结束", self.messages()[1]["content"])

    def test_text_question_short_and_long_no_double_notice(self):
        for number, end in enumerate([1001, 1100]):
            turn = str(number)
            self.call("UserPromptSubmit", turn_id=turn)
            self.call("Stop", end, turn_id=turn, last_assistant_message="请选择方案 A 或 B，我等你确认后继续。")
        self.assertEqual(len(self.messages()), 2)
        self.assertTrue(all("可能需要你回答" in m["content"] for m in self.messages()))

    def test_question_examples(self):
        positive = ["Please confirm which deployment to use.", "Which option do you prefer?", "请补充目标目录。"]
        negative = ["如何安装？执行下面的命令即可。", "Tests passed.", "> 请选择方案 A。",
                    "```text\nPlease choose A or B\n```", "~~~\n请确认\n~~~", "    Please confirm."]
        for i, text in enumerate(positive + negative):
            before = len(self.messages())
            self.call("Stop", turn_id=str(i), last_assistant_message=text)
            self.assertEqual(len(self.messages()) - before, int(i < len(positive)), text)

    def test_off_interrupt_and_missing_start(self):
        self.call("Stop", 1100)
        self.call("UserPromptSubmit")
        self.call("Interrupt", 1005)
        self.call("Stop", 1100, last_assistant_message="请确认。")
        self.env["KOOK_NOTIFY"] = "0"
        self.call("PermissionRequest", turn_id="another", tool_name="Bash")
        self.assertEqual(self.messages(), [])

    def test_parallel_duplicate_wait(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda _: self.call("PreToolUse", tool_name="request_user_input", tool_use_id="q1"), range(3)))
        self.assertEqual(len(self.messages()), 1)

    def test_state_isolated_by_host_session_turn(self):
        self.call("UserPromptSubmit")
        self.call("Stop", 1100, session_id="other")
        self.call("Stop", 1100, turn_id="other")
        self.call("Stop", 1100, platform="claude")
        self.assertEqual(self.messages(), [])
        self.call("Stop", 1100)
        self.assertEqual(len(self.messages()), 1)

    def test_failures_do_not_block_or_leak(self):
        self.env["TEST_CURL_FAIL"] = "1"
        result = self.call("PermissionRequest", tool_name="Bash")
        self.assertIn(b"delivery failed", result.stderr)
        self.call("PermissionRequest", tool_name="Bash")
        self.assertEqual(len(self.messages()), 1)

    def test_config_precedence_crlf_and_literal_values(self):
        del self.env["KOOK_TARGET_TYPE"]
        global_config = self.home / ".config/kook-notify/.env"
        global_config.parent.mkdir(parents=True)
        global_config.write_text("KOOK_TARGET_TYPE=dm\nKOOK_NOTIFY_DIY=global\n")
        (self.project / ".env").write_bytes(b'KOOK_TARGET_TYPE=channel # comment\r\nKOOK_NOTIFY_DIY="$(touch bad) # literal"\r\nPATH=/bad\r\n')
        self.call("PermissionRequest", tool_name="Bash")
        self.assertIn("$(touch bad) # literal", self.messages()[0]["content"])
        self.assertFalse((self.root / "bad").exists())
        explicit = self.root / "explicit.env"
        explicit.write_text("KOOK_NOTIFY_DIY=explicit\n")
        self.env["KOOK_DOTENV"] = explicit.as_posix()
        self.call("PermissionRequest", turn_id="2", tool_name="Bash")
        self.assertTrue(self.messages()[1]["content"].startswith("[explicit]"))
        self.env["KOOK_NOTIFY_DIY"] = "environment"
        self.call("PermissionRequest", turn_id="3", tool_name="Bash")
        self.assertTrue(self.messages()[2]["content"].startswith("[environment]"))

    def test_claude_turns(self):
        for _ in range(2):
            self.call("UserPromptSubmit", platform="claude", turn_id="")
            self.call("Stop", 1060, platform="claude", turn_id="")
        self.assertEqual(len(self.messages()), 2)
        self.assertIn("Claude Code 本轮结束", self.messages()[0]["content"])

    def test_claude_idle_after_stop_and_repeated_notifications(self):
        self.call("UserPromptSubmit", platform="claude", turn_id="")
        self.call("Stop", 1001, platform="claude", turn_id="")
        for _ in range(2):
            self.call("Notification", platform="claude", turn_id="", notification_type="idle_prompt", message="Waiting")
        self.assertEqual(len(self.messages()), 2)

    @unittest.skipUnless(os.name == "nt", "Windows launcher only")
    def test_windows_launcher_and_interrupt_budget(self):
        import time
        self.call("UserPromptSubmit")
        payload = {"hook_event_name": "Interrupt", "session_id": "session-123", "turn_id": "turn-1"}
        started = time.monotonic()
        result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                 str(self.plugin / "scripts/on-event.ps1")], env=self.env,
                                input=json.dumps(payload).encode(), capture_output=True, timeout=3)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        self.assertLess(time.monotonic() - started, 3)
        self.call("Stop", 1100, last_assistant_message="Please confirm.")
        self.assertEqual(self.messages(), [])

    @unittest.skipUnless(os.name == "nt", "Windows launcher only")
    def test_windows_launcher_unicode_notification(self):
        payload = {"hook_event_name": "PreToolUse", "session_id": "session-123", "turn_id": "turn-1",
                   "tool_name": "request_user_input", "tool_use_id": "q1", "cwd": str(self.project)}
        env = dict(self.env)
        env.pop("LC_ALL", None)
        result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                 str(self.plugin / "scripts/on-event.ps1")], env=env,
                                input=json.dumps(payload, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        self.assertEqual(len(self.messages()), 1)
        self.assertIn("项目 with spaces", self.messages()[0]["content"])

    def test_bad_threshold(self):
        self.env["KOOK_NOTIFY_THRESHOLD"] = "not-a-number"
        self.call("UserPromptSubmit")
        result = self.call("Stop", 1060)
        self.assertIn(b"nonnegative integer", result.stderr)
        self.assertEqual(self.messages(), [])

    def test_zero_threshold_and_invalid_threshold_does_not_hide_questions(self):
        self.env["KOOK_NOTIFY_THRESHOLD"] = "0"
        self.call("UserPromptSubmit")
        self.call("Stop")
        self.assertEqual(len(self.messages()), 1)
        self.env["KOOK_NOTIFY_THRESHOLD"] = "bad"
        self.call("Stop", turn_id="question", last_assistant_message="Please confirm.")
        self.assertEqual(len(self.messages()), 2)

    def test_missing_turn_and_malformed_input_fail_open(self):
        self.call("PermissionRequest", turn_id="", tool_name="Bash")
        result = subprocess.run([BASH, (self.plugin / "scripts/on-event.sh").as_posix(), "codex"],
                                input=b'{bad', env=self.env, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(self.messages(), [])

    def test_sender_contract_and_http_failure(self):
        cmd = [BASH, (self.plugin / "scripts/push.sh").as_posix(), "--type", "dm", "--target", "456", "hello"]
        result = subprocess.run(cmd, env=self.env, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), b"fake-id")
        self.assertEqual(self.messages()[0], {"type": 1, "target_id": "456", "content": "hello"})
        self.env["TEST_CURL_FAIL"] = "1"
        result = subprocess.run(cmd, env=self.env, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 1)

    def test_claude_title_in_unicode_path(self):
        transcript = self.project / "会话.jsonl"
        transcript.write_text('{"type":"ai-title","aiTitle":"Existing title"}\n', encoding="utf-8")
        self.call("Notification", platform="claude", turn_id="", transcript_path=transcript.as_posix())
        self.assertIn("Existing title", self.messages()[0]["content"])

    def test_antigravity_turn_threshold_and_invocation_num(self):
        self.call_agy("PreInvocation", now=1000, invocationNum=0)
        self.call_agy("PreInvocation", now=1050, invocationNum=1)
        self.call_agy("Stop", now=1059, terminationReason="NO_TOOL_CALL", executionNum=0, fullyIdle=True)
        self.assertEqual(self.messages(), [])
        # Protojson may omit zero-valued invocationNum; treat missing as 0.
        self.call_agy("PreInvocation", now=2000)
        self.call_agy("PreInvocation", now=2050, invocationNum=2)
        self.call_agy("Stop", now=2060, terminationReason="NO_TOOL_CALL", executionNum=0, fullyIdle=True)
        self.call_agy("Stop", now=2061, terminationReason="NO_TOOL_CALL", executionNum=0, fullyIdle=True)
        self.assertEqual(len(self.messages()), 1)
        self.assertIn("Antigravity 本轮结束 · 1m0s · 会话 conv-123", self.messages()[0]["content"])
        self.assertIn("项目 with spaces", self.messages()[0]["content"])

    def test_antigravity_ask_question_dedup_and_non_question_ignored(self):
        self.call_agy("PreInvocation", now=1000, invocationNum=0)
        for tool_id in ["q1", "q1", "q2"]:
            self.call_agy("PreToolUse", now=1005, toolCall={"id": tool_id, "name": "ask_question",
                          "args": {"questions": [{"question": "secret question"}]}})
        self.call_agy("PostToolUse", now=1010, toolCall={"id": "q2", "name": "ask_question", "args": {}})
        self.call_agy("PreToolUse", now=1012, toolCall={"id": "cmd1", "name": "run_command",
                      "args": {"CommandLine": "ls"}})
        self.assertEqual(len(self.messages()), 2)
        self.assertIn("Antigravity 需要你回答", self.messages()[0]["content"])
        self.assertNotIn("secret question", self.messages()[0]["content"])

    def test_antigravity_abnormal_termination_and_user_canceled(self):
        self.call_agy("PreInvocation", now=1000, invocationNum=0)
        self.call_agy("Stop", now=1200, terminationReason="USER_CANCELED", executionNum=0, fullyIdle=True)
        self.assertEqual(self.messages(), [])
        expected = [
            ("ERROR", "异常中断 · 执行出错"),
            ("MAX_INVOCATIONS", "异常中断 · 达到最大调用次数"),
            ("MAX_TOKEN_BUDGET_EXCEEDED", "异常中断 · 超出 Token 预算"),
            ("TERMINAL_CUSTOM_HOOK", "异常中断 · 被 Hook 终止"),
        ]
        for idx, (reason, text) in enumerate(expected, start=1):
            self.call_agy("PreInvocation", now=1000 * idx, invocationNum=0)
            self.call_agy("Stop", now=1000 * idx + 5, terminationReason=reason, executionNum=0, fullyIdle=True)
            self.assertEqual(len(self.messages()), idx)
            self.assertIn(text, self.messages()[-1]["content"])

    def test_antigravity_transcript_question_and_full_preference(self):
        logs = self.root / "logs"
        logs.mkdir()
        compact = logs / "transcript.jsonl"
        full = logs / "transcript_full.jsonl"
        compact.write_text(
            json.dumps({"type": "USER_INPUT", "content": "Help me"}) + "\n"
            + json.dumps({"type": "PLANNER_RESPONSE", "content": "Long summary truncated...",
                          "truncated_fields": ["content"]}) + "\n",
            encoding="utf-8",
        )
        full.write_text(
            json.dumps({"type": "USER_INPUT", "content": "Help me"}) + "\n"
            + json.dumps({"type": "PLANNER_RESPONSE", "content": "Long summary...\n请选择方案 A 或 B，等待你的确认。"}) + "\n",
            encoding="utf-8",
        )
        self.call_agy("PreInvocation", now=1000, invocationNum=0)
        self.call_agy("Stop", now=1005, terminationReason="NO_TOOL_CALL", transcriptPath=compact.as_posix())
        self.assertEqual(len(self.messages()), 1)
        self.assertIn("可能需要你回答", self.messages()[0]["content"])
        # Subsequent turn with a new USER_INPUT must not re-match the old question.
        with full.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "USER_INPUT", "content": "Option A"}) + "\n")
            fh.write(json.dumps({"type": "PLANNER_RESPONSE", "content": "Implemented and verified."}) + "\n")
        self.call_agy("PreInvocation", now=2000, invocationNum=0)
        self.call_agy("Stop", now=2005, terminationReason="NO_TOOL_CALL", transcriptPath=compact.as_posix())
        self.assertEqual(len(self.messages()), 1)
        # KOOK_NOTIFY_QUESTIONS=0 disables heuristic detection.
        self.env["KOOK_NOTIFY_QUESTIONS"] = "0"
        compact_only = logs / "single.jsonl"
        compact_only.write_text(json.dumps({"type": "PLANNER_RESPONSE", "content": "Please confirm."}) + "\n", encoding="utf-8")
        self.call_agy("PreInvocation", now=3000, invocationNum=0)
        self.call_agy("Stop", now=3005, terminationReason="NO_TOOL_CALL", transcriptPath=compact_only.as_posix())
        self.assertEqual(len(self.messages()), 1)

    def test_antigravity_fully_idle_wait_wakeup_no_workspace_and_continuation(self):
        # Main session waiting for subagents/background tasks (fullyIdle=False) must not push
        # premature completion, and must preserve start time across wakeup for the same prompt.
        self.call_agy("PreInvocation", now=1000, invocationNum=0, lastUserInput="Build feature X")
        self.call_agy("Stop", now=1015, executionNum=0, fullyIdle=False, terminationReason="NO_TOOL_CALL")
        self.assertEqual(self.messages(), [])
        # Wakeup after subagent finishes: same lastUserInput keeps original start=1000.
        self.call_agy("PreInvocation", now=1070, invocationNum=0, lastUserInput="Build feature X")
        self.call_agy("Stop", now=1080, executionNum=0, fullyIdle=True, terminationReason="NO_TOOL_CALL")
        self.assertEqual(len(self.messages()), 1)
        self.assertIn("Antigravity 本轮结束 · 1m20s", self.messages()[0]["content"])
        self.assertNotIn("[Subagent", self.messages()[0]["content"])
        # Continuation Stop after an earlier short Stop notifies once when threshold is met,
        # and empty cwd omits project bracket instead of using plugin directory name.
        self.call_agy("PreInvocation", now=2000, invocationNum=0, cwd="", workspacePaths=[], lastUserInput="Second task")
        self.call_agy("Stop", now=2010, executionNum=0, continuationActive=False, fullyIdle=True, terminationReason="NO_TOOL_CALL", cwd="", workspacePaths=[])
        self.assertEqual(len(self.messages()), 1)
        self.call_agy("Stop", now=2070, executionNum=1, continuationActive=True, fullyIdle=True, terminationReason="NO_TOOL_CALL", cwd="", workspacePaths=[])
        self.call_agy("Stop", now=2075, executionNum=1, continuationActive=True, fullyIdle=True, terminationReason="NO_TOOL_CALL", cwd="", workspacePaths=[])
        self.assertEqual(len(self.messages()), 2)
        content = self.messages()[1]["content"]
        self.assertTrue(content.startswith("Antigravity 本轮结束 · 1m10s"), content)
        self.assertNotIn(self.plugin.name, content)

    def test_antigravity_subagent_modes_and_env_fallback(self):
        # Default skip mode: suppress normal subagent Stop, keep abnormal Stop & ask_question with [Subagent].
        self.call_agy("PreInvocation", now=1000, conversationId="sub-1111", rootConversationId="conv-12345678", invocationNum=0)
        self.call_agy("Stop", now=1200, conversationId="sub-1111", rootConversationId="conv-12345678", terminationReason="NO_TOOL_CALL")
        self.assertEqual(self.messages(), [])
        self.call_agy("Stop", now=1205, conversationId="sub-1111", rootConversationId="conv-12345678", terminationReason="ERROR")
        self.call_agy("PreToolUse", now=1206, conversationId="sub-2222", rootConversationId="conv-12345678",
                      toolCall={"id": "sq1", "name": "ask_question", "args": {}})
        self.assertEqual(len(self.messages()), 2)
        self.assertIn("Antigravity [Subagent] 异常中断 · 执行出错", self.messages()[0]["content"])
        self.assertIn("Antigravity [Subagent] 需要你回答", self.messages()[1]["content"])
        # Env fallback when rootConversationId is omitted from payload.
        self.env["ANTIGRAVITY_ROOT_CONVERSATION_ID"] = "conv-12345678"
        self.call_agy("PreInvocation", now=1300, conversationId="sub-3333", rootConversationId="", invocationNum=0)
        self.call_agy("Stop", now=1500, conversationId="sub-3333", rootConversationId="", terminationReason="NO_TOOL_CALL")
        del self.env["ANTIGRAVITY_ROOT_CONVERSATION_ID"]
        self.assertEqual(len(self.messages()), 2)
        # tag mode: push subagent normal completion with [Subagent] label.
        self.env["KOOK_NOTIFY_SUBAGENT"] = "tag"
        self.call_agy("PreInvocation", now=2000, conversationId="sub-4444", rootConversationId="conv-12345678", invocationNum=0)
        self.call_agy("Stop", now=2070, conversationId="sub-4444", rootConversationId="conv-12345678", terminationReason="NO_TOOL_CALL")
        self.assertEqual(len(self.messages()), 3)
        self.assertIn("Antigravity [Subagent] 本轮结束 · 1m10s", self.messages()[2]["content"])
        # off mode: suppress all subagent notifications including errors and questions.
        self.env["KOOK_NOTIFY_SUBAGENT"] = "off"
        self.call_agy("Stop", now=2080, conversationId="sub-5555", rootConversationId="conv-12345678", terminationReason="ERROR")
        self.call_agy("PreToolUse", now=2081, conversationId="sub-5555", rootConversationId="conv-12345678",
                      toolCall={"id": "sq2", "name": "ask_question", "args": {}})
        self.assertEqual(len(self.messages()), 3)

    def test_codex_subagent_detection_and_modes(self):
        sub_rollout = self.root / "subagent.jsonl"
        sub_rollout.write_text(json.dumps({
            "type": "session_meta",
            "payload": {
                "id": "sub-codex-1",
                "parent_thread_id": "main-codex-1",
                "agent_nickname": "Tesla",
                "agent_path": "/root/review_spec",
                "source": {"subagent": {"thread_spawn": {"parent_thread_id": "main-codex-1", "depth": 1, "agent_nickname": "Tesla"}}},
            },
        }) + "\n", encoding="utf-8")
        main_rollout = self.root / "main.jsonl"
        main_rollout.write_text(json.dumps({
            "type": "session_meta",
            "payload": {"id": "main-codex-1", "source": "cli"},
        }) + "\n", encoding="utf-8")
        # Default skip mode: subagent normal Stop & text question skipped, PermissionRequest pushed with [Subagent: Tesla].
        self.call("UserPromptSubmit", now=1000, session_id="sub-codex-1", turn_id="t1", transcript_path=sub_rollout.as_posix())
        self.call("Stop", now=1200, session_id="sub-codex-1", turn_id="t1", transcript_path=sub_rollout.as_posix(),
                  last_assistant_message="Please confirm A or B.")
        self.assertEqual(self.messages(), [])
        self.call("PermissionRequest", now=1005, session_id="sub-codex-1", turn_id="t2", tool_name="Bash",
                  transcript_path=sub_rollout.as_posix())
        self.assertEqual(len(self.messages()), 1)
        self.assertIn("Codex [Subagent: Tesla] 需要权限审批 · Bash", self.messages()[0]["content"])
        # Main session with rollout still pushes normally without [Subagent].
        self.call("UserPromptSubmit", now=1000, session_id="main-codex-1", turn_id="tm1", transcript_path=main_rollout.as_posix())
        self.call("Stop", now=1070, session_id="main-codex-1", turn_id="tm1", transcript_path=main_rollout.as_posix())
        self.assertEqual(len(self.messages()), 2)
        self.assertIn("Codex 本轮结束 · 1m10s", self.messages()[1]["content"])
        self.assertNotIn("[Subagent", self.messages()[1]["content"])
        # tag mode: subagent Stop pushes with [Subagent: Tesla].
        self.env["KOOK_NOTIFY_SUBAGENT"] = "tag"
        self.call("UserPromptSubmit", now=2000, session_id="sub-codex-1", turn_id="t3", transcript_path=sub_rollout.as_posix())
        self.call("Stop", now=2070, session_id="sub-codex-1", turn_id="t3", transcript_path=sub_rollout.as_posix())
        self.assertEqual(len(self.messages()), 3)
        self.assertIn("Codex [Subagent: Tesla] 本轮结束 · 1m10s", self.messages()[2]["content"])
        # off mode: subagent PermissionRequest suppressed.
        self.env["KOOK_NOTIFY_SUBAGENT"] = "off"
        self.call("PermissionRequest", now=2080, session_id="sub-codex-1", turn_id="t4", tool_name="Bash",
                  transcript_path=sub_rollout.as_posix())
        self.assertEqual(len(self.messages()), 3)

    def test_claude_subagent_detection_and_modes(self):
        # Default skip mode: subagent Stop skipped, subagent Notification pushed with [Subagent: Explore].
        self.call("UserPromptSubmit", now=1000, platform="claude", turn_id="", agent_id="ag1", agent_type="Explore")
        self.call("Stop", now=1200, platform="claude", turn_id="", agent_id="ag1", agent_type="Explore")
        self.assertEqual(self.messages(), [])
        self.call("Notification", now=1205, platform="claude", turn_id="", agent_id="ag1", agent_type="Explore",
                  notification_type="permission_prompt")
        self.assertEqual(len(self.messages()), 1)
        self.assertIn("Claude Code [Subagent: Explore] 需要你的注意", self.messages()[0]["content"])
        self.env["KOOK_NOTIFY_SUBAGENT"] = "off"
        self.call("Notification", now=1210, platform="claude", turn_id="", agent_id="ag1", agent_type="Explore")
        self.assertEqual(len(self.messages()), 1)

    def test_antigravity_invalid_json_emits_empty_object(self):
        result = subprocess.run([BASH, (self.plugin / "scripts/on-event.sh").as_posix(), "antigravity"],
                                input=b"{bad", env=self.env, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), b"{}")
        self.assertEqual(self.messages(), [])


if __name__ == "__main__":
    if not BASH:
        raise SystemExit("Git Bash/Bash is required; set KOOK_GIT_BASH on Windows")
    unittest.main()
