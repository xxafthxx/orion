"""Local coding coordinator regressions; no model calls or package downloads."""
import json
import io
import contextlib
from pathlib import Path
import tempfile
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

from orion import control, engineers, localcoding, localworker, selection
from types import SimpleNamespace


class LocalCodingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.ctx = Mock()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_only_changed_project_is_built(self):
        self.write("other/package.json", "{}")
        self.write("site/package.json", "{}")
        self.write("site/src/App.jsx", "hello")
        self.assertEqual(localcoding.targets(self.root, {"site/src/App.jsx"}), [self.root / "site"])

    def test_static_project_is_checked(self):
        self.write("site/index.html", "hello")
        self.assertEqual(localcoding.targets(self.root, {"site/index.html"}), [self.root / "site"])

    def test_source_inventory_skips_runtime_and_secrets(self):
        self.write("site/src/app.js", "a")
        self.write("site/node_modules/a/index.js", "b")
        self.write("data/log.json", "c")
        self.write(".private.json", "secret")
        self.assertEqual(set(localcoding.inventory(self.root)), {str(Path("site/src/app.js"))})

    def test_control_tokens_are_a_failure(self):
        self.write("index.html", "<|channel>thought")
        with self.assertRaisesRegex(RuntimeError, "tokens"):
            localcoding.verify(self.ctx, self.root, {"index.html"})

    def test_install_build_then_browser(self):
        self.write("package.json", json.dumps({"scripts": {"build": "vite build", "typecheck": "tsc"}}))
        self.write("dist/index.html", "valid")
        with patch.object(localcoding, "npm_command", return_value=["node", "npm-cli.js"]), \
                patch.object(localcoding, "command", return_value="browser passed") as command:
            result = localcoding.verify(self.ctx, self.root, {"package.json"})
        self.assertEqual([c.args[1] for c in command.call_args_list], ["installing dependencies", "building project",
                         "running typecheck", "checking desktop and mobile"])
        self.assertIn("npm run build passed", ";".join(result))

    def test_new_npm_project_requires_run_documentation(self):
        calls = []
        def worker(ctx, task, cwd, access, key, fresh):
            calls.append(task)
            if access == "read":
                return "1. Create runnable project.", []
            if len(calls) == 2:
                self.write("package.json", '{"scripts":{"build":"vite build"}}')
            else:
                self.assertIn("missing README.md", task)
                self.write("README.md", "Run npm install, npm run dev and npm run build.")
            return "Written", []
        with patch.object(localcoding, "verify", return_value=["build passed"]) as verify:
            localcoding.run(self.ctx, "Build a project", str(self.root), "edit", "id", True, worker)
        self.assertEqual(len(calls), 3)
        verify.assert_called_once()

    def test_failed_install_does_not_claim_build_success(self):
        self.write("package.json", '{"scripts":{"build":"vite build"}}')
        with patch.object(localcoding, "npm_command", return_value=["npm"]), \
                patch.object(localcoding, "command", side_effect=RuntimeError("offline")) as command:
            with self.assertRaisesRegex(RuntimeError, "offline"):
                localcoding.verify(self.ctx, self.root, {"package.json"})
        self.assertEqual(command.call_count, 1)

    def test_numbered_plan_runs_as_small_fresh_work_units(self):
        worker = Mock(side_effect=[("Here is the plan:\n1. Build scaffold.\n2. Add interface.", []),
                                   ("Scaffold written", ["package.json"]), ("UI written", ["app.jsx"])])
        with patch.object(localcoding, "verify", return_value=["build passed"]):
            answer, files = localcoding.run(self.ctx, "Use blue; correction: green", str(self.root),
                                           "edit", "id", True, worker)
        self.assertEqual(worker.call_count, 3)
        first = worker.call_args_list[1].args
        second = worker.call_args_list[2].args
        self.assertIn("CURRENT WORK UNIT 1/2", first[1])
        self.assertIn("CURRENT WORK UNIT 2/2", second[1])
        self.assertIn("Scaffold written", second[1])
        self.assertIn("correction: green", second[1])
        self.assertTrue(first[-1] and second[-1])
        self.assertEqual(files, ["app.jsx", "package.json"])

    def test_repairs_keep_full_user_brief_and_same_worker(self):
        worker = Mock(side_effect=[("plan", []), ("initial", ["a"]), ("fixed", ["b"])])
        with patch.object(localcoding, "verify", side_effect=[RuntimeError("missing entry"), ["build passed"]]):
            answer, files = localcoding.run(self.ctx, "Keep blue. Correction: use green.", str(self.root),
                                            "edit", "id", True, worker)
        self.assertEqual(worker.call_args_list[0].args[3], "read")
        self.assertIn("Correction: use green.", worker.call_args_list[-1].args[1])
        self.assertIn("missing entry", worker.call_args_list[-1].args[1])
        self.assertEqual(files, ["a", "b"])
        self.assertIn("Verified by ORION", answer)

    def test_failed_repairs_raise_instead_of_finished(self):
        worker = Mock(return_value=("done", []))
        with patch.object(localcoding, "verify", side_effect=RuntimeError("broken build")):
            with self.assertRaisesRegex(RuntimeError, "two repair"):
                localcoding.run(self.ctx, "task", str(self.root), "edit", "id", True, worker)
        self.assertEqual(worker.call_count, 4)  # one read-only plan, three edit passes

    def test_distinct_stages_get_repairs_with_a_total_cap(self):
        worker = Mock(return_value=("done", []))
        stages = [localcoding.CheckFailed("build", "build issue"),
                  localcoding.CheckFailed("build", "second build issue"),
                  localcoding.CheckFailed("browser", "mobile overflow"), ["passed"]]
        with patch.object(localcoding, "verify", side_effect=stages):
            answer, _ = localcoding.run(self.ctx, "task", str(self.root), "edit", "id", True, worker)
        self.assertIn("Verified", answer)
        self.assertEqual(worker.call_count, 5)
        worker.reset_mock()
        stages = [localcoding.CheckFailed(str(i), "failure") for i in range(5)]
        with patch.object(localcoding, "verify", side_effect=stages):
            with self.assertRaisesRegex(RuntimeError, "four total repair"):
                localcoding.run(self.ctx, "task", str(self.root), "edit", "id", True, worker)
        self.assertEqual(worker.call_count, 6)

    def test_cancel_pause_and_cleanup_failure_never_retry(self):
        for error in (control.Cancelled(), control.Interrupted(), control.ProcessCleanupError("owned worker")):
            with self.subTest(error=type(error).__name__):
                worker = Mock(return_value=("done", []))
                with patch.object(localcoding, "verify", side_effect=error):
                    with self.assertRaises(type(error)):
                        localcoding.run(self.ctx, "task", str(self.root), "edit", "id", True, worker)
                self.assertEqual(worker.call_count, 2)

    def test_self_development_keeps_existing_test_transaction(self):
        with patch.object(localcoding, "verify") as verify:
            answer, _ = localcoding.run(self.ctx, "task", str(self.root), "full", "id", True,
                                        Mock(return_value=("done", [])))
        verify.assert_not_called()
        self.assertIn("self-development tests follow", answer)

    def test_owned_command_stops_on_pause(self):
        token = control.Token()
        errors = []
        marker = self.root / "started.txt"
        ctx = Mock()
        ctx.check.side_effect = token.check
        code = "from pathlib import Path; import time; Path('started.txt').write_text('yes'); time.sleep(30)"
        def execute():
            try:
                with control.use(token):
                    localcoding.command(ctx, "build", [sys.executable, "-c", code], self.root, 40)
            except BaseException as exc:
                errors.append(exc)
        with patch.object(localcoding.config, "DATA", self.root):
            thread = threading.Thread(target=execute)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(marker.exists())
            finally:
                token.interrupt("pause")
                thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], control.Interrupted)

    def test_opencode_pins_auxiliary_models_and_cleans_config(self):
        captured = {}
        process = Mock()
        process.stdout = io.StringIO('{"type":"text","part":{"text":"Plan complete"}}\n')
        process.returncode = 0
        @contextlib.contextmanager
        def fake(args, **kwargs):
            path = Path(kwargs["env"]["OPENCODE_CONFIG"])
            captured["path"] = path
            captured["config"] = json.loads(path.read_text(encoding="utf-8"))
            yield process
        with patch.object(engineers, "opencode_path", return_value="opencode.exe"), \
                patch.object(engineers, "selected_model", return_value="chosen-model"), \
                patch.object(engineers.config, "DATA", self.root), patch.object(control, "process", fake):
            engineers._local_worker(self.ctx, "task", str(self.root), "read", "id", True)
        cfg = captured["config"]
        self.assertEqual(cfg["model"], "ollama/chosen-model")
        self.assertEqual(cfg["small_model"], cfg["model"])
        self.assertEqual(cfg["enabled_providers"], ["ollama"])
        self.assertEqual(cfg["permission"]["task"], "deny")
        self.assertEqual(cfg["permission"]["edit"], "deny")
        self.assertFalse(captured["path"].exists())

    def test_total_budget_expires_before_spawning_a_check(self):
        budget = localcoding._DEADLINE.set(0)
        try:
            with patch.object(control, "run") as process, patch.object(localcoding.config, "DATA", self.root):
                with self.assertRaisesRegex(TimeoutError, "total time budget"):
                    localcoding.command(self.ctx, "build", ["unused"], self.root)
            process.assert_not_called()
        finally:
            localcoding._DEADLINE.reset(budget)

    def test_native_rejects_escape_secret_and_malformed_paths(self):
        for name in ("../outside.txt", ".env", ".ENV", ".Git/config", "data/private.json", "src/App.jsx`)\n", "C:/outside.txt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                localworker.resolve(self.root, name)

    def test_native_requires_read_and_writes_atomically(self):
        path = self.write("app.js", "old source")
        seen, touched = set(), set()
        request = {"action": "write", "path": "app.js", "content": "new source"}
        with self.assertRaisesRegex(ValueError, "Read"):
            localworker.action(self.root, request, "edit", seen, touched)
        self.assertEqual(path.read_text(), "old source")
        localworker.action(self.root, {"action": "read", "path": "app.js"}, "edit", seen, touched)
        localworker.action(self.root, request, "edit", seen, touched)
        self.assertEqual(path.read_text(), "new source")
        self.assertEqual(touched, {"app.js"})
        self.assertEqual(list(self.root.glob(".orion-write-*")), [])

    def test_native_read_only_and_source_markers(self):
        request = {"action": "write", "path": "app.js", "content": "actual code"}
        with self.assertRaisesRegex(ValueError, "read-only"):
            localworker.action(self.root, request, "read", set(), set())
        for content in ("```js\ncode", "<|channel>thought"):
            with self.assertRaisesRegex(ValueError, "source code"):
                localworker.action(self.root, {**request, "content": content}, "edit", set(), set())
        self.assertFalse((self.root / "app.js").exists())

    def test_native_exact_replace_preserves_rest_of_file(self):
        path = self.write("app.js", "prefix\nold\nsuffix")
        seen = {path}
        localworker.action(self.root, {"action": "replace", "path": "app.js", "old": "old",
                                      "content": "new"}, "edit", seen, set())
        self.assertEqual(path.read_text(), "prefix\nnew\nsuffix")
        with self.assertRaisesRegex(ValueError, "exactly one"):
            localworker.action(self.root, {"action": "replace", "path": "app.js", "old": "absent",
                                          "content": "new"}, "edit", seen, set())

    def test_native_executes_actions_using_only_selected_model(self):
        def reply(action):
            return SimpleNamespace(message=SimpleNamespace(content=json.dumps(action)))
        responses = [reply({"action": "write", "path": "app.js", "content": "console.log('ok')"}),
                     reply({"action": "done", "summary": "Wrote the app"})]
        with patch.object(localworker.llm, "chat", side_effect=responses) as chat, \
                patch.object(engineers, "selected_model", return_value="chosen-local-model"):
            answer, files = localworker.run(self.ctx, "full brief", str(self.root), "edit", "id", True)
        self.assertEqual(files, ["app.js"])
        self.assertEqual(answer, "Wrote the app")
        self.assertTrue(all(call.kwargs["model"] == "chosen-local-model" for call in chat.call_args_list))
        self.assertIs(chat.call_args.kwargs["format"], localworker.SCHEMA)
        self.assertEqual([m["role"] for m in chat.call_args_list[1].kwargs["messages"]],
                         ["system", "user", "assistant", "user"])
        sent = "\n".join(m["content"] for m in chat.call_args_list[1].kwargs["messages"])
        self.assertIn("console.log('ok')", sent)
        self.assertLessEqual(chat.call_args.kwargs["request_timeout_s"], 180)

    def test_native_stop_after_inference_prevents_file_write(self):
        token = control.Token()
        def reply(**kwargs):
            token.cancel()
            return SimpleNamespace(message=SimpleNamespace(content=json.dumps(
                {"action": "write", "path": "app.js", "content": "should not appear"})))
        with control.use(token), patch.object(localworker.llm, "chat", side_effect=reply), \
                patch.object(engineers, "selected_model", return_value="local"):
            with self.assertRaises(control.Cancelled):
                localworker.run(self.ctx, "task", str(self.root), "edit", "id", True)
        self.assertFalse((self.root / "app.js").exists())

    def test_native_append_supports_repeated_valid_chunks(self):
        path = self.write("style.css", "@media screen {\n .box {\n")
        request = {"action": "append", "path": "style.css", "content": "}\n"}
        seen = {path}
        localworker.action(self.root, request, "edit", seen, set())
        localworker.action(self.root, request, "edit", seen, set())
        self.assertTrue(path.read_text().endswith("}\n}\n"))

    def test_native_git_inspection_is_fixed_read_only_command(self):
        result = SimpleNamespace(returncode=0, stdout=" M app.js", stderr="")
        with patch.object(control, "run", return_value=result) as command:
            localworker.action(self.root, {"action": "git_diff", "path": "app.js"}, "read", set(), set())
        args = command.call_args.args[0]
        self.assertIn("--no-ext-diff", args)
        self.assertIn(":(exclude)**/.env*", args)
        self.assertNotIn("shell", command.call_args.kwargs)

    def test_native_large_existing_file_requires_targeted_edit(self):
        path = self.write("large.js", "line\n" * 170)
        with self.assertRaisesRegex(ValueError, "exact replace"):
            localworker.action(self.root, {"action": "write", "path": "large.js", "content": "short"},
                               "edit", {path}, set())
        self.assertEqual(path.read_text(), "line\n" * 170)

    def test_native_dispatch_pause_never_starts_cli_or_falls_back(self):
        token = control.Token()
        self.ctx.task = None
        fallback = Mock()
        def inference(**kwargs):
            token.interrupt("pause")
            token.check()
        with control.use(token), patch.dict(localcoding.config.CFG["engineers"], {"local_backend": "native"}), \
                patch.object(engineers, "cooldown", return_value=None), \
                patch.object(engineers, "RUNNERS", {"local": engineers._local, "claude": fallback}), \
                patch.object(localworker.llm, "chat", side_effect=inference), patch.object(control, "process") as cli:
            with self.assertRaises(control.Interrupted):
                engineers.run(self.ctx, "task", str(self.root), prefer="local")
        cli.assert_not_called()
        fallback.assert_not_called()
        self.assertIsNone(localcoding._DEADLINE.get())

    def test_native_readonly_schema_excludes_writes_and_skips_verification(self):
        reply = SimpleNamespace(message=SimpleNamespace(content=json.dumps({"action": "done", "summary": "Answer"})))
        with patch.dict(localcoding.config.CFG["engineers"], {"local_backend": "native"}), \
                patch.object(localworker.llm, "chat", return_value=reply) as chat, \
                patch.object(engineers, "selected_model", return_value="local"), patch.object(localcoding, "verify") as verify:
            answer, _ = engineers._local(self.ctx, "Explain code", str(self.root), "read", "id", True)
        self.assertEqual(answer, "Answer")
        self.assertNotIn("write", chat.call_args.kwargs["format"]["properties"]["action"]["enum"])
        verify.assert_not_called()

    def test_native_context_keeps_latest_read_result(self):
        self.write("source.txt", "IMPORTANT_SOURCE_VALUE " + "x" * 5000)
        replies = [SimpleNamespace(message=SimpleNamespace(content=json.dumps({"action": "read", "path": "source.txt"}))),
                   SimpleNamespace(message=SimpleNamespace(content=json.dumps({"action": "done", "summary": "Read"})))]
        with patch.object(localworker.llm, "chat", side_effect=replies) as chat, \
                patch.object(engineers, "selected_model", return_value="local"):
            localworker.run(self.ctx, "Task context " * 1200, str(self.root), "read", "id", True)
        messages = chat.call_args_list[1].kwargs["messages"]
        self.assertIn("IMPORTANT_SOURCE_VALUE", "\n".join(m["content"] for m in messages))

    def test_native_read_pagination_explicitly_ends(self):
        self.write("source.js", "line\n" * 200)
        first = localworker.action(self.root, {"action": "read", "path": "source.js"}, "read", set(), set())
        self.assertTrue(first["has_more"])
        self.assertEqual(first["next_line"], 161)
        last = localworker.action(self.root, {"action": "read", "path": "source.js", "line": 161}, "read", set(), set())
        self.assertFalse(last["has_more"])
        self.assertIsNone(last["next_line"])
        past = localworker.action(self.root, {"action": "read", "path": "source.js", "line": 201}, "read", set(), set())
        self.assertFalse(past["has_more"])
        self.assertIsNone(past["next_line"])

    def test_coordinator_skips_redundant_inspection_only_units(self):
        worker = Mock(side_effect=[("1. Inspect existing files.\n2. Update the interface.\n3. Verify the build.", []),
                                   ("Updated", ["app.jsx"])])
        with patch.object(localcoding, "verify", return_value=["build passed"]):
            localcoding.run(self.ctx, "task", str(self.root), "edit", "id", True, worker)
        self.assertEqual(worker.call_count, 2)
        self.assertIn("CURRENT WORK UNIT 1/1", worker.call_args.args[1])

    def test_native_global_replace_requires_explicit_flag(self):
        path = self.write("styles.css", "padding: 1200px; padding: 1200px;")
        request = {"action": "replace", "path": "styles.css", "old": "1200px", "content": "2rem"}
        with self.assertRaisesRegex(ValueError, "2 locations"):
            localworker.action(self.root, request, "edit", {path}, set())
        self.assertIn("1200px", path.read_text())
        localworker.action(self.root, {**request, "replace_all": True}, "edit", {path}, set())
        self.assertEqual(path.read_text(), "padding: 2rem; padding: 2rem;")

    def test_missing_native_model_requests_choice_without_fallback(self):
        self.ctx.task = None
        fallback = Mock()
        with patch.dict(localcoding.config.CFG["engineers"], {"local_backend": "native"}), \
                patch.object(engineers, "cooldown", return_value=None), \
                patch.object(engineers, "RUNNERS", {"local": engineers._local, "claude": fallback}), \
                patch.object(localworker.llm, "chat", side_effect=localworker.llm.ollama.ResponseError("model not found", 404)) as chat:
            with self.assertRaises(selection.ChoiceRequired):
                engineers.run(self.ctx, "task", str(self.root), prefer="local")
        self.assertEqual(chat.call_count, 1)
        fallback.assert_not_called()

    def test_native_full_read_allows_large_rewrite_and_detects_external_change(self):
        path = self.write("large.js", "line\n" * 200)
        seen = localworker.ReadState()
        localworker.action(self.root, {"action": "read", "path": "large.js"}, "edit", seen, set())
        request = {"action": "write", "path": "large.js", "content": "new source"}
        with self.assertRaisesRegex(ValueError, "ALL pages"):
            localworker.action(self.root, request, "edit", seen, set())
        localworker.action(self.root, {"action": "read", "path": "large.js", "line": 161}, "edit", seen, set())
        localworker.action(self.root, request, "edit", seen, set())
        self.assertEqual(path.read_text(), "new source")
        path.write_text("external edit")
        with self.assertRaisesRegex(ValueError, "changed since"):
            localworker.action(self.root, request, "edit", seen, set())
        self.assertEqual(path.read_text(), "external edit")

    def test_native_does_not_accept_shell_actions(self):
        with self.assertRaisesRegex(ValueError, "Unknown action"):
            localworker.action(self.root, {"action": "shell", "path": "", "content": "any command"},
                               "edit", set(), set())

    def test_read_only_requests_do_not_run_installs(self):
        with patch.dict(localcoding.config.CFG["engineers"], {"local_backend": "opencode"}), patch.object(engineers, "_local_worker", return_value=("answer", [])) as worker, \
                patch.object(localcoding, "run") as pipeline:
            engineers._local(self.ctx, "explain", str(self.root), "read", "id", True)
        worker.assert_called_once()
        pipeline.assert_not_called()


def run_checks():
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(LocalCodingTests).run(result)
    if not result.wasSuccessful():
        raise AssertionError("\n".join(detail for _, detail in result.failures + result.errors))
    return f"{result.testsRun} local coding checks passed"


if __name__ == "__main__":
    print(run_checks())
