import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from content_screening.connectors import (
    ARK_HOSTS,
    DOUYIN_HOSTS,
    HUOSHAN_HOSTS,
    LOCAL_MODEL_HOSTS,
    ark_evaluator,
    fetch_huoshan,
    fetch_public_video,
    load_connection,
    validate_ark_route,
)
from content_screening.network import NetworkError, RestrictedRedirect, check_url, make_opener
from content_screening.pipeline import load_profile


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.config = load_connection(root / "config/connection.json")
        self.profile = load_profile(root / "profiles/legacy.json")

    def test_data_direct_ignores_all_proxy_discovery(self):
        fake = {"HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1", "ALL_PROXY": "socks5://127.0.0.1:1"}
        with patch.dict(os.environ, fake), patch("urllib.request.getproxies", side_effect=AssertionError("must not discover proxy")):
            opener = make_opener("direct", HUOSHAN_HOSTS)
            self.assertTrue(opener)
            self.assertEqual(os.environ["HTTPS_PROXY"], fake["HTTPS_PROXY"])

    def test_local_model_gateway_allows_loopback_http_and_blocks_public_http(self):
        check_url("http://127.0.0.1:18080/v1/chat/completions", LOCAL_MODEL_HOSTS, allow_local_http=True)
        check_url("http://localhost:18080/v1/chat/completions", LOCAL_MODEL_HOSTS, allow_local_http=True)
        with self.assertRaises(NetworkError):
            check_url("http://127.0.0.1:18080/v1/chat/completions", LOCAL_MODEL_HOSTS, allow_local_http=False)
        with self.assertRaises(NetworkError):
            check_url("http://evil.test:18080/v1/chat/completions", frozenset({"evil.test"}), allow_local_http=True)
        with self.assertRaises(NetworkError):
            check_url("http://127.0.0.1/v1/chat/completions", LOCAL_MODEL_HOSTS, allow_local_http=True)

    def test_external_http_and_credential_redirects_rejected(self):
        import urllib.request
        for url in ["http://www.huoshan.com/", "https://evil.test/", "https://www.huoshan.com@evil.test/", "https://www.huoshan.com:444/"]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                check_url(url, HUOSHAN_HOSTS)
        req = urllib.request.Request("http://127.0.0.1:18080/v1/chat/completions", headers={"Authorization": "Bearer magpie"})
        with self.assertRaises(NetworkError):
            RestrictedRedirect(ARK_HOSTS, allow_local_http=True).redirect_request(
                req, None, 302, "", {}, "http://127.0.0.1:18080/elsewhere")

    def test_app_shell_is_not_imported_as_a_post(self):
        with patch("content_screening.connectors.request", return_value=(b'<meta property="og:type" content="website">', {})):
            with self.assertRaises(ValueError):
                fetch_huoshan("https://www.huoshan.com/", "unused-output")

    def test_model_response_is_bound_to_text_and_model_via_magpie(self):
        self.config["ark"]["base_url"] = "http://127.0.0.1:18080/v1"
        self.config["ark"]["model"] = "our-free-model/stepfun-ai/step-5-preview"
        self.config["ark"]["proxy_mode"] = "direct"
        envelope = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"label": "positive_interest", "evidence_quote": "我喜欢示例活动", "reason": "明确自述"}, ensure_ascii=False)}}], "usage": {"total_tokens": 100}}
        with patch("content_screening.connectors.request", return_value=(json.dumps(envelope).encode(), {})) as transport:
            evaluate = ark_evaluator(self.config, self.profile)
            result = evaluate({"text": "我喜欢示例活动"}, self.profile)
            self.assertTrue(result["accepted"])
            self.assertEqual(result["engine"], "magpie")
            self.assertEqual(result["usage"]["total_tokens"], 100)
            self.assertEqual(transport.call_args.args[0], "http://127.0.0.1:18080/v1/chat/completions")
            self.assertEqual(transport.call_args.kwargs["mode"], "direct")
            self.assertTrue(transport.call_args.kwargs["allow_local_http"])
            self.assertEqual(transport.call_args.kwargs["payload"]["model"], "our-free-model/stepfun-ai/step-5-preview")
            self.assertNotIn("reasoning_effort", transport.call_args.kwargs["payload"])
            with self.assertRaises(ValueError):
                evaluate({"text": "这只是新闻报道"}, self.profile)

    def test_non_loopback_or_proxied_model_routes_are_rejected(self):
        for bad in (
            {"base_url": "http://192.168.1.10:18080/v1", "model": "our-free-model/demo", "proxy_mode": "direct"},
            {"base_url": "http://127.0.0.1:18080/v1", "model": "our-free-model/demo", "proxy_mode": "system"},
            {"base_url": "http://127.0.0.1:18080/api", "model": "our-free-model/demo", "proxy_mode": "direct"},
            {"base_url": "http://127.0.0.1:18080/prefix/v1", "model": "our-free-model/demo", "proxy_mode": "direct"},
            {"base_url": "http://127.0.0.1:18080/v1", "model": "", "proxy_mode": "direct"},
            {"base_url": "https://127.0.0.1/v1", "model": "demo", "api_key": "sk-test", "proxy_mode": "direct"},
            {"base_url": "https://10.0.0.1/v1", "model": "demo", "api_key": "sk-test", "proxy_mode": "direct"},
            {"base_url": "https://service.local/v1", "model": "demo", "api_key": "sk-test", "proxy_mode": "direct"},
            {"base_url": "https://api.example.com/v1", "model": "demo", "api_key": "", "proxy_mode": "direct"},
            {"base_url": "https://api.example.com/v1/../admin", "model": "demo", "api_key": "sk-test", "proxy_mode": "direct"},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_ark_route(bad)
        with patch("urllib.request.getproxies", side_effect=AssertionError("must not discover proxy")):
            with self.assertRaises(NetworkError):
                make_opener("system", LOCAL_MODEL_HOSTS, allow_local_http=True)

    def test_external_https_openai_compatible_route_and_preset_management(self):
        import io
        import socket
        import tempfile
        import threading
        import urllib.error
        import urllib.request
        from content_screening.connectors import get_model_config, model_request_options, save_model_config
        from content_screening.control_server import RuleStore, make_server
        from content_screening.network import request as net_request
        from content_screening.runtime_context import RuntimeContext, clear_context, set_context
        from scripts.init_local import _migrate_legacy_connection

        ext = {"base_url": "https://api.example.com/v1", "model": "demo-chat",
               "credential_target": "Target-npl/ModelPreset/0123456789ab/ext-1/abcdef012345", "proxy_mode": "direct"}
        with patch("content_screening.connectors.read_key", return_value="sk-1234567890abcd"):
            url, hosts, mode, allow_local, verify_public, key = model_request_options(ext)
        self.assertEqual(url, "https://api.example.com/v1/chat/completions")
        self.assertEqual(hosts, frozenset({"api.example.com"}))
        self.assertEqual(mode, "direct")
        self.assertFalse(allow_local)
        self.assertTrue(verify_public)
        self.assertEqual(key, "sk-1234567890abcd")

        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            state_root = Path(tmp)
            ctx = RuntimeContext(state_root / "deployment.json", root, state_root, {"test_isolated": True})
            set_context(ctx)
            self.addCleanup(clear_context)

            # P0-1: External HTTPS rejects system proxy AND blocks private DNS in connection layer.
            private_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
            with self.assertRaises(NetworkError):
                make_opener("system", frozenset({"api.example.com"}), verify_public_ip=True)
            with self.assertRaises(NetworkError):
                net_request("https://api.example.com/v1/chat/completions",
                            hosts=frozenset({"api.example.com"}), mode="system", key="sk-test", verify_public_ip=True)
            with patch("content_screening.network.socket.getaddrinfo", return_value=private_addr):
                with self.assertRaises(NetworkError):
                    net_request("https://api.example.com/v1/chat/completions",
                                hosts=frozenset({"api.example.com"}), mode="direct", key="sk-test", verify_public_ip=True)
                from content_screening.network import _PublicHTTPSConnection
                with self.assertRaises(NetworkError):
                    _PublicHTTPSConnection("api.example.com", 443).connect()

            # P0-3: Model HTTP error and planner validation failure must never leak remote text/secrets.
            public_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
            leaked_body = json.dumps({"error": {"code": "sk-leaked-secret-999"}}).encode()
            fake_http_err = urllib.error.HTTPError("https://api.example.com/v1/chat/completions", 401, "Unauthorized", {}, io.BytesIO(leaked_body))
            with patch("content_screening.network.socket.getaddrinfo", return_value=public_addr), \
                 patch("content_screening.network.make_opener") as opener_mock:
                opener_mock.return_value.open.side_effect = fake_http_err
                with self.assertRaises(NetworkError) as caught:
                    net_request("https://api.example.com/v1/chat/completions",
                                hosts=frozenset({"api.example.com"}), mode="direct", key="sk-leaked-secret-999", verify_public_ip=True)
            self.assertNotIn("sk-leaked-secret-999", str(caught.exception))
            self.assertEqual(getattr(caught.exception, "http_status", None), 401)

            from content_screening.task_planner import compile_goal
            bad_envelope = {"model": "sk-echoed-in-model", "usage": {"note": "sk-echoed-in-usage"},
                            "choices": [{"finish_reason": "stop", "message": {"content": "bad"}}]}
            audit_records = []
            with patch("content_screening.task_planner.load_connection", return_value={"ark": {
                    "base_url": "http://127.0.0.1:18080/v1", "model": "demo", "api_key": "magpie", "proxy_mode": "direct"}}), \
                 patch("content_screening.task_planner.request", return_value=(json.dumps(bad_envelope).encode(), {})), \
                 patch("content_screening.task_planner.atomic_json", side_effect=lambda _p, obj: audit_records.append(dict(obj))):
                with self.assertRaises(ValueError):
                    compile_goal("测试", {}, {})
            final_audit = json.dumps(audit_records[-1], ensure_ascii=False)
            self.assertNotIn("sk-echoed-in-model", final_audit)
            self.assertNotIn("sk-echoed-in-usage", final_audit)
            self.assertEqual(audit_records[-1]["status"], "failed")

            # RecursionError during tool argument parsing must also never persist remote fields.
            deep_envelope = {"model": "sk-echoed-deep", "usage": {"note": "sk-deep-usage"},
                             "choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
                                 {"function": {"name": "draft_screening_task", "arguments": "[" * 1500 + "]" * 1500}}
                             ]}}]}
            audit_records.clear()
            with patch("content_screening.task_planner.load_connection", return_value={"ark": {
                    "base_url": "http://127.0.0.1:18080/v1", "model": "demo", "api_key": "magpie", "proxy_mode": "direct"}}), \
                 patch("content_screening.task_planner.request", return_value=(json.dumps(deep_envelope).encode(), {})), \
                 patch("content_screening.task_planner.atomic_json", side_effect=lambda _p, obj: audit_records.append(dict(obj))):
                with self.assertRaises(ValueError):
                    compile_goal("测试", {}, {})
            deep_audit = json.dumps(audit_records[-1], ensure_ascii=False)
            self.assertNotIn("sk-echoed-deep", deep_audit)
            self.assertNotIn("sk-deep-usage", deep_audit)
            self.assertEqual(audit_records[-1]["status"], "failed")

            # Legacy un-scoped credential target and foreign-instance credential target must be rejected.
            with self.assertRaises(ValueError):
                validate_ark_route({"base_url": "https://api.example.com/v1", "model": "demo",
                                    "credential_target": "Target-npl/ModelPreset/ext-1", "proxy_mode": "direct"})
            with self.assertRaises(ValueError):
                validate_ark_route({"base_url": "https://api.example.com/v1", "model": "demo",
                                    "credential_target": "Target-npl/ModelPreset/0123456789ab/ext-1/abcdef012345",
                                    "proxy_mode": "direct"}, root_tag="fedcba987654")

            # P0-4: Legacy plaintext api_key on external HTTPS must be rejected.
            with self.assertRaises(ValueError):
                validate_ark_route({"base_url": "https://api.example.com/v1", "model": "demo",
                                    "api_key": "sk-plaintext-bad", "proxy_mode": "direct"})

            # P0-4: Tests use synthetic config; external HTTPS keys go to Credential Manager, never plaintext JSON.
            for rel in ("examples/collection.example.json", "examples/policy.example.json"):
                dst = state_root / ("config/collection.json" if "collection" in rel else "profiles/default.json")
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes((root / rel).read_bytes())
            synthetic_conn = {
                "source": {"platform": "douyin", "proxy_mode": "direct"},
                "ark": {
                    "id": "magpie-default", "name": "MagPie 本机默认", "provider": "magpie",
                    "base_url": "http://127.0.0.1:18080/v1", "model": "our-free-model/demo",
                    "api_key": "magpie", "proxy_mode": "direct",
                },
            }
            (state_root / "config/connection.json").write_text(json.dumps(synthetic_conn, ensure_ascii=False), encoding="utf-8")

            vault = {}
            def fake_save(target, value): vault[target] = value
            def fake_read(target): return vault[target]
            def fake_del(target): vault.pop(target, None)

            with patch("content_screening.connectors.save_key", side_effect=fake_save), \
                 patch("content_screening.connectors.read_key", side_effect=fake_read), \
                 patch("content_screening.connectors.delete_key", side_effect=fake_del):
                initial = get_model_config(state_root)
                self.assertEqual(initial["active_id"], "magpie-default")
                self.assertEqual(initial["supported_proxy_modes"], {"local": ["direct"], "https": ["direct"]})

                added = save_model_config(state_root, "upsert", preset={
                    "id": "ext-1", "name": "外部模型", "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                    "model": "demo-chat", "api_key": "sk-1234567890abcd", "proxy_mode": "direct",
                }, activate=True)
                self.assertEqual(added["active_id"], "ext-1")
                self.assertEqual(added["active"]["api_key_masked"], "sk-****abcd")
                self.assertNotIn("sk-1234567890abcd", json.dumps(added, ensure_ascii=False))
                raw_json = (state_root / "config/connection.json").read_text(encoding="utf-8")
                self.assertNotIn("sk-1234567890abcd", raw_json)
                orig_target = load_connection(state_root / "config/connection.json")["ark"]["credential_target"]
                self.assertEqual(vault[orig_target], "sk-1234567890abcd")

                # P0-2: Failed config write on endpoint change must roll back new credential and leave old untouched.
                with patch("content_screening.task_service.atomic_json", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError):
                        save_model_config(state_root, "upsert", preset={
                            "id": "ext-1", "name": "换地址失败", "base_url": "https://other.example.com/v1",
                            "model": "demo-chat", "api_key": "sk-new-secret-9999", "proxy_mode": "direct",
                        }, activate=True)
                self.assertEqual(list(vault.keys()), [orig_target])
                self.assertEqual(vault[orig_target], "sk-1234567890abcd")

                # P1-1: Re-running init_local must NOT overwrite a valid saved preset even on volces.com.
                self.assertFalse(_migrate_legacy_connection(state_root / "config/connection.json", root / "examples/connection.example.json"))

                # Updating same base_url without re-entering api_key preserves credential_target.
                updated = save_model_config(state_root, "upsert", preset={
                    "id": "ext-1", "name": "外部模型改名", "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                    "model": "demo-chat-v2", "api_key": "", "proxy_mode": "direct",
                }, activate=True)
                self.assertEqual(updated["active"]["model"], "demo-chat-v2")

                # P0-2: Changing base_url without re-entering api_key is rejected.
                with self.assertRaisesRegex(ValueError, "更换服务地址"):
                    save_model_config(state_root, "upsert", preset={
                        "id": "ext-1", "name": "换地址", "base_url": "https://other.example.com/v1",
                        "model": "demo-chat-v2", "api_key": "", "proxy_mode": "direct",
                    }, activate=True)

                # P1-2 & New P1: Strict param validation & name length <= 80 enforced on write.
                with self.assertRaises(ValueError):
                    save_model_config(state_root, "upsert", preset={
                        "id": "local-2", "name": "本地2", "base_url": "http://127.0.0.1:18080/v1",
                        "model": "demo", "proxy_mode": "direct",
                    }, activate="false")
                with self.assertRaises(ValueError):
                    save_model_config(state_root, "upsert", preset={
                        "id": "local-long", "name": "a" * 81, "base_url": "http://127.0.0.1:18080/v1",
                        "model": "demo", "proxy_mode": "direct",
                    }, activate=True)
                with self.assertRaises(ValueError):
                    save_model_config(state_root, "activate", preset={"bad": 1}, preset_id="magpie-default")
                with self.assertRaises(ValueError):
                    save_model_config(state_root, "delete", preset_id=None)

                with self.assertRaises(ValueError):
                    save_model_config(state_root, "delete", preset_id="ext-1")

                server = make_server(0, RuleStore(state_root), context=ctx)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                base = f"http://127.0.0.1:{server.server_port}"
                with opener.open(base + "/api/state") as resp:
                    token = json.load(resp)["token"]
                with opener.open(base + "/api/model-config") as resp:
                    got = json.load(resp)
                self.assertEqual(got["active_id"], "ext-1")
                self.assertIn("supported_proxy_modes", got)
                self.assertNotIn("sk-1234567890abcd", json.dumps(got, ensure_ascii=False))

                req = urllib.request.Request(
                    base + "/api/model-config",
                    data=json.dumps({"action": "activate", "preset_id": "magpie-default"}).encode(),
                    headers={"Origin": base, "Content-Type": "application/json", "X-Control-Token": token},
                )
                with opener.open(req) as resp:
                    switched = json.load(resp)
                self.assertEqual(switched["active_id"], "magpie-default")

                # Foreign workspace copying connection.json must be rejected and cannot delete original vault key.
                other_root = state_root / "other-wt"
                (other_root / "config").mkdir(parents=True, exist_ok=True)
                (other_root / "config/connection.json").write_bytes((state_root / "config/connection.json").read_bytes())
                with self.assertRaises(ValueError):
                    get_model_config(other_root)
                with self.assertRaises(ValueError):
                    save_model_config(other_root, "delete", preset_id="ext-1")
                self.assertIn(orig_target, vault)

                deleted = save_model_config(state_root, "delete", preset_id="ext-1")
                self.assertEqual([p["id"] for p in deleted["presets"]], ["magpie-default"])
                self.assertEqual(vault, {})

    def test_init_local_migrates_legacy_ark_connection_with_backup(self):
        import tempfile
        from scripts.init_local import _migrate_legacy_connection

        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            target = Path(tmp) / "connection.json"
            legacy = {
                "source": {"platform": "douyin", "proxy_mode": "direct"},
                "ark": {
                    "credential_kind": "coding_plan",
                    "base_url": "https://ark.cn-beijing.volces.com/api/coding/v3",
                    "model": "deepseek-v4.1-flash",
                    "proxy_mode": "system",
                    "credential_target": "Target-npl/VolcengineArk",
                },
            }
            target.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
            migrated = _migrate_legacy_connection(target, root / "examples/connection.example.json")
            self.assertTrue(migrated)
            backup = Path(tmp) / "connection.json.ark-backup"
            self.assertTrue(backup.is_file())
            self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), legacy)
            loaded = load_connection(target)
            self.assertEqual(loaded["ark"]["base_url"], "http://127.0.0.1:18080/v1")
            self.assertFalse(_migrate_legacy_connection(target, root / "examples/connection.example.json"))
            # Re-migrating when .ark-backup already exists must never overwrite it.
            legacy2 = {**legacy, "ark": {**legacy["ark"], "model": "ep-second"}}
            target.write_text(json.dumps(legacy2, ensure_ascii=False), encoding="utf-8")
            self.assertTrue(_migrate_legacy_connection(target, root / "examples/connection.example.json"))
            self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), legacy)
            backup2 = Path(tmp) / "connection.json.ark-backup.1"
            self.assertTrue(backup2.is_file())
            self.assertEqual(json.loads(backup2.read_text(encoding="utf-8")), legacy2)

    def test_hashtag_only_evidence_is_not_confirmed_intent(self):
        for text, quote in (("#示例活动搭子 #乙类示例活动", "#示例活动搭子 #乙类示例活动"), ("快乐周末 #示例活动搭子", "示例活动搭子")):
            with self.subTest(text=text):
                envelope = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"label": "seeking_company", "evidence_quote": quote, "reason": "模型误把标签视为邀请"}, ensure_ascii=False)}}]}
                with patch("content_screening.connectors.request", return_value=(json.dumps(envelope).encode(), {})):
                    result = ark_evaluator(self.config, self.profile)({"text": text}, self.profile)
                self.assertFalse(result["accepted"])
                self.assertEqual(result["label"], "mention_only")

    def test_selected_platform_is_douyin_and_requires_direct(self):
        self.assertEqual(self.config["source"], {"platform": "douyin", "proxy_mode": "direct"})
        check_url("https://www.douyin.com/search/test", DOUYIN_HOSTS)
        with self.assertRaises(ValueError):
            check_url("https://www.douyin.com/search/test", HUOSHAN_HOSTS)

    def test_douyin_shell_fails_without_output(self):
        with patch("content_screening.connectors.request", return_value=(b'<html><script>/* app shell */</script></html>', {})) as transport:
            with self.assertRaises(ValueError):
                fetch_public_video("https://www.douyin.com/search/test", "unused-output", "douyin")
            self.assertEqual(transport.call_args.kwargs["mode"], "direct")
