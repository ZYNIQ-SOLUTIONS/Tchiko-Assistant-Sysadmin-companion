"""Unit and integration tests for Tchiko RC Cloudflare Tunnel support."""

from __future__ import annotations

import base64
import os
import socket
import stat
import tempfile
import textwrap
import unittest
from pathlib import Path

from tchiko.agent_engine import TchikoAgentEngine
from tchiko.config_manager import ConfigManager
from tchiko.remote.server import RemoteHttpWsServer
from tchiko.remote.service import RemoteControlService
from tchiko.remote.tunnel import CloudflareTunnelManager, normalize_tunnel_token
from tchiko.system_tools import LinuxSystemToolkit


def _write_executable(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    return path


class TestCloudflareTunnelManager(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmp_dir.name)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_quick_tunnel_lifecycle_and_url_detection(self) -> None:
        args_file = self.tmp / "args.txt"
        fake_cf = _write_executable(
            self.tmp / "cloudflared",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import signal, sys, time
                from pathlib import Path
                Path({str(args_file)!r}).write_text(" ".join(sys.argv[1:]), encoding="utf-8")
                signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
                print("INF +------------------------------------------------------------+", flush=True)
                print("INF |  Your quick Tunnel has been created! Visit it at:          |", flush=True)
                print("INF |  https://tchiko-test-abc123.trycloudflare.com              |", flush=True)
                print("INF +------------------------------------------------------------+", flush=True)
                while True:
                    time.sleep(0.2)
                """
            ),
        )

        states: list[str] = []
        mgr = CloudflareTunnelManager(
            on_state_change=lambda snap: states.append(snap["state"]),
            binary_path=str(fake_cf),
            auto_restart=False,
        )
        self.assertTrue(mgr.is_installed())

        snap = mgr.start("https://127.0.0.1:8765", mode="quick", no_tls_verify=True, wait_timeout=5.0)
        try:
            self.assertEqual(snap["state"], "running")
            self.assertEqual(snap["mode"], "quick")
            self.assertEqual(snap["public_url"], "https://tchiko-test-abc123.trycloudflare.com")
            self.assertTrue(snap["enabled"])
            self.assertIsNotNone(snap["pid"])

            recorded_args = args_file.read_text(encoding="utf-8")
            self.assertIn("--url https://127.0.0.1:8765", recorded_args)
            self.assertIn("--no-tls-verify", recorded_args)
            self.assertIn("starting", states)
            self.assertIn("running", states)
        finally:
            mgr.stop()

        self.assertEqual(mgr.state, "stopped")
        self.assertEqual(mgr.public_url, "")
        self.assertIn("stopped", states)

    def test_named_tunnel_passes_token_via_env_only_and_scrubs_logs(self) -> None:
        args_file = self.tmp / "named_args.txt"
        env_file = self.tmp / "named_env.txt"
        secret_tok = "eyJhIjoiU0VDUkVUX1RPS0VOX1ZBTFVFIiwidiI6MX0="
        fake_cf = _write_executable(
            self.tmp / "cloudflared",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import os, signal, sys, time
                from pathlib import Path
                Path({str(args_file)!r}).write_text(" ".join(sys.argv[1:]), encoding="utf-8")
                Path({str(env_file)!r}).write_text(os.environ.get("TUNNEL_TOKEN", ""), encoding="utf-8")
                signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
                print("INF Starting tunnel with token " + os.environ.get("TUNNEL_TOKEN", ""), flush=True)
                print("INF Registered tunnel connection connIndex=0 location=fra01", flush=True)
                while True:
                    time.sleep(0.2)
                """
            ),
        )

        mgr = CloudflareTunnelManager(binary_path=str(fake_cf), auto_restart=False)
        snap = mgr.start(
            "https://127.0.0.1:8765",
            mode="named",
            token=secret_tok,
            public_url="https://rc.example.com/",
            wait_timeout=5.0,
        )
        try:
            self.assertEqual(snap["state"], "running")
            self.assertEqual(snap["mode"], "named")
            self.assertEqual(snap["public_url"], "https://rc.example.com")

            # Token must NEVER appear in command-line args; must be passed via TUNNEL_TOKEN env var.
            self.assertNotIn(secret_tok, args_file.read_text(encoding="utf-8"))
            self.assertEqual(env_file.read_text(encoding="utf-8"), secret_tok)

            # Token must be scrubbed from recent_logs.
            joined_logs = "\n".join(mgr.recent_logs())
            self.assertNotIn(secret_tok, joined_logs)
            self.assertIn("***", joined_logs)
        finally:
            mgr.stop()

    def test_named_tunnel_without_token_reports_error(self) -> None:
        fake_cf = _write_executable(self.tmp / "cloudflared", "#!/bin/sh\nexit 0\n")
        mgr = CloudflareTunnelManager(binary_path=str(fake_cf), auto_restart=False)
        # Ensure env vars don't leak in from host environment during test.
        old_env = {k: os.environ.pop(k, None) for k in ("CLOUDFLARE_TUNNEL_TOKEN", "TCHIKO_CF_TUNNEL_TOKEN", "TUNNEL_TOKEN")}
        try:
            snap = mgr.start("https://127.0.0.1:8765", mode="named", token="")
            self.assertEqual(snap["state"], "error")
            self.assertIn("token", snap["error"].lower())
        finally:
            for k, v in old_env.items():
                if v is not None:
                    os.environ[k] = v


class TestServerProxyAndOriginSecurity(unittest.TestCase):
    def test_origin_allowed_normalizes_ports_and_supports_tunnel_origin(self) -> None:
        # Exact host match
        self.assertTrue(
            RemoteHttpWsServer._origin_allowed(
                {"origin": "https://192.168.1.5:8765", "host": "192.168.1.5:8765"}
            )
        )
        # Default HTTPS port normalization
        self.assertTrue(
            RemoteHttpWsServer._origin_allowed(
                {"origin": "https://abc.trycloudflare.com", "host": "abc.trycloudflare.com:443"}
            )
        )
        # Extra allowed tunnel origin even if proxy rewrites Host to loopback
        self.assertTrue(
            RemoteHttpWsServer._origin_allowed(
                {"origin": "https://abc.trycloudflare.com", "host": "127.0.0.1:8765"},
                extra_origins=["https://abc.trycloudflare.com"],
            )
        )
        # Cross-site origin must be rejected
        self.assertFalse(
            RemoteHttpWsServer._origin_allowed(
                {"origin": "https://evil.attacker.test", "host": "abc.trycloudflare.com"},
                extra_origins=["https://abc.trycloudflare.com"],
            )
        )

    def test_resolve_client_peer_trusts_cf_header_only_from_loopback(self) -> None:
        peer, via_proxy = RemoteHttpWsServer._resolve_client_peer(
            ("127.0.0.1", 54321),
            {"cf-connecting-ip": "203.0.113.42", "x-forwarded-for": "198.51.100.1"},
        )
        self.assertEqual(peer, ("203.0.113.42", 54321))
        self.assertTrue(via_proxy)

        # Spoofed CF-Connecting-IP from non-loopback LAN peer must be ignored!
        peer2, via_proxy2 = RemoteHttpWsServer._resolve_client_peer(
            ("192.168.1.99", 54321),
            {"cf-connecting-ip": "203.0.113.42"},
        )
        self.assertEqual(peer2, ("192.168.1.99", 54321))
        self.assertFalse(via_proxy2)

        # Invalid IP header must be ignored
        peer3, via_proxy3 = RemoteHttpWsServer._resolve_client_peer(
            ("127.0.0.1", 54321),
            {"cf-connecting-ip": "not-an-ip"},
        )
        self.assertEqual(peer3, ("127.0.0.1", 54321))
        self.assertFalse(via_proxy3)


class TestRemoteServiceTunnelIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmp_dir.name)
        self.cfg_path = self.tmp / "settings.json"
        self.pair_path = self.tmp / "rc_pair.json"
        self.cert_dir = self.tmp / "certs"
        self.config = ConfigManager(config_path=self.cfg_path)
        self.toolkit = LinuxSystemToolkit(self.config)
        self.engine = TchikoAgentEngine(self.config, self.toolkit)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_service_prioritizes_tunnel_url_redacts_token_and_allows_tunnel_ws_origin(self) -> None:
        fake_cf = _write_executable(
            self.tmp / "cloudflared",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import signal, sys, time
                signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
                print("INF https://tchiko-live-999.trycloudflare.com", flush=True)
                while True:
                    time.sleep(0.2)
                """
            ),
        )
        # Set a dummy token in config to confirm _public_config never leaks it
        self.config.data["remote"]["cloudflare_tunnel"]["tunnel_token"] = "super-secret-token"
        self.config.save(notify=False)
        self.assertEqual(self.config.validate_config(), [])

        mgr = CloudflareTunnelManager(binary_path=str(fake_cf), auto_restart=False)
        service = RemoteControlService(
            config=self.config,
            toolkit=self.toolkit,
            engine=self.engine,
            host="127.0.0.1",
            port=0,
            use_tls=False,
            pair_store_path=self.pair_path,
            cert_dir=self.cert_dir,
            tunnel_manager=mgr,
        )
        port = service.start()
        try:
            snap = service.start_tunnel(mode="quick", wait_timeout=5.0)
            self.assertEqual(snap["state"], "running")
            self.assertEqual(service.primary_url(), "https://tchiko-live-999.trycloudflare.com")
            self.assertEqual(service.urls()[0], "https://tchiko-live-999.trycloudflare.com")

            # Public config must never expose tunnel_token
            pub_cfg = service._public_config(self.config.data)
            cf_pub = pub_cfg["remote"]["cloudflare_tunnel"]
            self.assertNotIn("tunnel_token", cf_pub)
            self.assertTrue(cf_pub["has_token"])

            # Live WebSocket upgrade with Cloudflare Tunnel Origin + CF-Connecting-IP succeeds (101)
            ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
            req_ok = (
                f"GET /ws HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n"
                f"Origin: https://tchiko-live-999.trycloudflare.com\r\n"
                f"CF-Connecting-IP: 203.0.113.55\r\n\r\n"
            ).encode("ascii")
            with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                sock.sendall(req_ok)
                head = sock.recv(1024).decode("iso-8859-1")
                self.assertIn("101 Switching Protocols", head)

            # Live WebSocket upgrade with unauthorized Origin is rejected (403)
            req_bad = (
                f"GET /ws HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n"
                f"Origin: https://evil.example.org\r\n\r\n"
            ).encode("ascii")
            with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                sock.sendall(req_bad)
                head = sock.recv(1024).decode("iso-8859-1")
                self.assertIn("403 Forbidden", head)
        finally:
            service.stop()

        self.assertEqual(mgr.state, "stopped")

    def test_config_validation_rejects_invalid_tunnel_settings(self) -> None:
        self.config.data["remote"]["cloudflare_tunnel"]["mode"] = "invalid_mode"
        self.config.data["remote"]["cloudflare_tunnel"]["protocol"] = "ftp"
        self.config.data["remote"]["cloudflare_tunnel"]["public_url"] = "not-a-url"
        errs = self.config.validate_config()
        self.assertEqual(len(errs), 3)

    def test_normalize_tunnel_token_extracts_from_cli_commands(self) -> None:
        tok = "eyJhIjoiYWJjMTIzIiwidCI6IjQ1NiIsInMiOiI3ODkifQ=="
        self.assertEqual(normalize_tunnel_token(tok), tok)
        self.assertEqual(normalize_tunnel_token(f"sudo cloudflared service install {tok}"), tok)
        self.assertEqual(normalize_tunnel_token(f"cloudflared tunnel run --token {tok}"), tok)
        self.assertEqual(normalize_tunnel_token(f"cloudflared tunnel run --token={tok}"), tok)
        self.assertEqual(normalize_tunnel_token("   "), "")

    def test_auto_tunnel_when_token_present_and_local_link_when_absent(self) -> None:
        import time

        fake_cf = _write_executable(
            self.tmp / "cloudflared",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import os, signal, sys, time
                signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
                if not os.environ.get("TUNNEL_TOKEN"):
                    sys.exit(2)
                print("INF Registered tunnel connection connIndex=0 location=fra01", flush=True)
                while True:
                    time.sleep(0.1)
                """
            ),
        )
        old_env = {k: os.environ.pop(k, None) for k in ("CLOUDFLARE_TUNNEL_TOKEN", "TCHIKO_CF_TUNNEL_TOKEN", "TUNNEL_TOKEN")}
        try:
            # 1. No token -> service starts with local link only (tunnel stopped)
            mgr = CloudflareTunnelManager(binary_path=str(fake_cf), auto_restart=False)
            service = RemoteControlService(
                config=self.config,
                toolkit=self.toolkit,
                engine=self.engine,
                host="127.0.0.1",
                port=0,
                use_tls=False,
                pair_store_path=self.pair_path,
                cert_dir=self.cert_dir,
                tunnel_manager=mgr,
            )
            service.start()
            try:
                self.assertEqual(service.tunnel_status()["state"], "stopped")
                self.assertTrue(service.primary_url().startswith("http://"))

                # 2. User pastes token + public URL in Settings -> tunnel starts automatically!
                cf = self.config.data["remote"]["cloudflare_tunnel"]
                cf["tunnel_token"] = "eyJhIjoiTElWRV9UT0tFTiJ9"
                cf["public_url"] = "https://rc.userdomain.example"
                cf["enabled"] = True
                cf["mode"] = "named"
                self.config.save(notify=True)

                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and service.tunnel_status()["state"] != "running":
                    time.sleep(0.05)

                snap = service.tunnel_status()
                self.assertEqual(snap["state"], "running")
                self.assertEqual(snap["mode"], "named")
                self.assertEqual(service.primary_url(), "https://rc.userdomain.example")

                # 3. User clears token in Settings -> tunnel stops and reverts to local link!
                cf["tunnel_token"] = ""
                cf["public_url"] = ""
                cf["enabled"] = False
                cf["mode"] = "quick"
                self.config.save(notify=True)

                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and service.tunnel_status()["state"] != "stopped":
                    time.sleep(0.05)

                self.assertEqual(service.tunnel_status()["state"], "stopped")
                self.assertTrue(service.primary_url().startswith("http://"))
            finally:
                service.stop()

            # 4. Token already saved before Tchiko RC starts -> auto-starts named tunnel on start()
            cf = self.config.data["remote"]["cloudflare_tunnel"]
            cf["tunnel_token"] = "eyJhIjoiUFJFU0FWRURfVE9LRU4ifQ=="
            cf["public_url"] = "https://rc.saved.example"
            cf["enabled"] = False  # Even if enabled=False, presence of token triggers tunnel!
            self.config.save(notify=False)

            mgr2 = CloudflareTunnelManager(binary_path=str(fake_cf), auto_restart=False)
            service2 = RemoteControlService(
                config=self.config,
                toolkit=self.toolkit,
                engine=self.engine,
                host="127.0.0.1",
                port=0,
                use_tls=False,
                pair_store_path=self.pair_path,
                cert_dir=self.cert_dir,
                tunnel_manager=mgr2,
            )
            service2.start()
            try:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and service2.tunnel_status()["state"] != "running":
                    time.sleep(0.05)
                self.assertEqual(service2.tunnel_status()["state"], "running")
                self.assertEqual(service2.tunnel_status()["mode"], "named")
                self.assertEqual(service2.primary_url(), "https://rc.saved.example")
            finally:
                service2.stop()
        finally:
            for k, v in old_env.items():
                if v is not None:
                    os.environ[k] = v

    def test_tls_service_exposes_fixed_loopback_http_tunnel_bridge(self) -> None:
        import http.client

        self.config.data["remote"]["cloudflare_tunnel"]["public_url"] = "https://tchiko-rc.zyniq.cloud"
        self.config.save(notify=False)
        service = RemoteControlService(
            config=self.config,
            toolkit=self.toolkit,
            engine=self.engine,
            host="127.0.0.1",
            port=0,
            use_tls=True,
            pair_store_path=self.pair_path,
            cert_dir=self.cert_dir,
            tunnel_enabled=False,
        )
        https_port = service.start()
        try:
            http_port = service.bound_tunnel_port
            self.assertIsNotNone(http_port)
            self.assertNotEqual(http_port, https_port)
            self.assertEqual(service.tunnel_origin_url(), f"http://127.0.0.1:{http_port}")

            # Plain HTTP /health on loopback tunnel bridge works with zero TLS errors
            conn = http.client.HTTPConnection("127.0.0.1", http_port, timeout=5)
            conn.request("GET", "/health")
            resp = conn.getresponse()
            body = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn('"ok":true', body)
            conn.close()

            # WebSocket upgrade with custom Cloudflare domain Origin succeeds over loopback HTTP bridge
            ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
            req = (
                f"GET /ws HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{http_port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n"
                f"Origin: https://tchiko-rc.zyniq.cloud\r\n"
                f"CF-Connecting-IP: 198.51.100.77\r\n\r\n"
            ).encode("ascii")
            with socket.create_connection(("127.0.0.1", http_port), timeout=5) as sock:
                sock.sendall(req)
                head = sock.recv(1024).decode("iso-8859-1")
                self.assertIn("101 Switching Protocols", head)
        finally:
            service.stop()


if __name__ == "__main__":
    unittest.main()
