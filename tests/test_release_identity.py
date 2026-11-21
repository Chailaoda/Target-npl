"""Regression: the committed release manifest must validate in any checkout.

Two cross-platform traps are covered here, both of which previously made a
clean Linux/macOS clone fail --preflight:

* instance_binding hashed state_root / database absolute paths;
* build_digest hashed raw bytes of CRLF source files and of locally built
  control-web/dist assets, neither of which is reproducible across OSes.

These tests exercise the REAL build_digest (no mocks).
"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from content_screening import runtime_context
from content_screening.runtime_context import RuntimeContext

ROOT = Path(__file__).resolve().parents[1]

BASE_DEPLOYMENT = {
    "service": "target-npl-rule-control",
    "protocol_version": 2,
    "backend_package": "content_screening",
    "environment": "production",
    "instance_id": "portable-test-instance",
    "host": "127.0.0.1",
    "port": 8766,
    "app_root": ".",
    "state_root": ".",
    "database": {"relative_path": "data/festival.sqlite3"},
    "policy": {
        "allow_external_collection": True,
        "allow_external_model": True,
        "allow_external_login": True,
        "allow_external_network": True,
    },
    "base_commit": "a" * 40,
    "features": {"wp4": True},
    "test_isolated": True,
}


def context_at(root):
    root = Path(root)
    (root / "pyproject.toml").write_text("[project]\nname = 'target-npl'\n", encoding="utf-8")
    (root / "data").mkdir(exist_ok=True)
    return RuntimeContext(root / "deployment.json", root, root, dict(BASE_DEPLOYMENT))


def materialize_lf_checkout(dest):
    """Copy the declared release payload into dest with LF-only text bytes.

    This is what a Linux clone with core.autocrlf=false / eol=lf looks like,
    regardless of the CRLF bytes that happen to be in this Windows tree.
    The frontend entry is fabricated so the fixture also works before any
    ``npm run build`` has been executed.
    """
    dest = Path(dest)
    source, _ = runtime_context._release_source(ROOT)
    for path in runtime_context._iter_release_files(ROOT):
        relative = path.relative_to(source).as_posix()
        if "/dist/" in relative:
            continue
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    for name in ("deployment.json", "pyproject.toml", "integration_manifest.json"):
        shutil.copyfile(ROOT / name, dest / name)
    # Normalize every text file to LF, exactly like .gitattributes does on a
    # Linux checkout. Binary assets are left verbatim.
    for path in dest.rglob("*"):
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if b"\0" not in raw[:1024]:
            path.write_bytes(raw.replace(b"\r\n", b"\n"))
    dist = dest / "control-web/dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text(
        "<html><script src='bundle.js'></script></html>", encoding="utf-8")
    (dist / "bundle.js").write_text("/* fixture */", encoding="utf-8")
    (dest / "data").mkdir(exist_ok=True)
    return dest


class PortableReleaseIdentityTests(unittest.TestCase):
    def test_instance_binding_is_independent_of_checkout_path(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            a = context_at(first).identity()
            b = context_at(second).identity()
        self.assertEqual(a["instance_binding"], b["instance_binding"])
        # Path-derived values are still reported, just not baked into the
        # committed release identity.
        self.assertNotEqual(a["state_binding"], b["state_binding"])
        self.assertNotEqual(a["db_binding"], b["db_binding"])

    def test_deployment_changes_still_change_the_binding(self):
        """Reverse control: portability did not turn the check into a no-op."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = context_at(root)
            original = ctx.identity()["instance_binding"]
            changed = dict(BASE_DEPLOYMENT)
            changed["instance_id"] = "a-different-instance"
            other = RuntimeContext(root / "deployment.json", root, root, changed)
        self.assertNotEqual(original, other.identity()["instance_binding"])

    def test_payload_hash_is_line_ending_independent(self):
        """CRLF and LF copies of the same text must hash identically."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lf = root / "a.py"
            crlf = root / "b.py"
            lf.write_bytes(b"x = 1\ny = 2\n")
            crlf.write_bytes(b"x = 1\r\ny = 2\r\n")
            self.assertEqual(runtime_context._payload_bytes(lf),
                             runtime_context._payload_bytes(crlf))
            binary = root / "icon.bin"
            binary.write_bytes(b"\x00\r\n\x01")
            self.assertEqual(runtime_context._payload_bytes(binary),
                             b"\x00\r\n\x01", "binary must stay verbatim")

    def test_frontend_assets_are_not_locked_into_the_build_digest(self):
        """vite output is not byte-reproducible across OSes: never hash it."""
        with tempfile.TemporaryDirectory() as tmp:
            root = materialize_lf_checkout(Path(tmp) / "app")
            ctx = RuntimeContext.load(root / "deployment.json")
            first, count = runtime_context.build_digest(ctx)
            dist = root / "control-web/dist"
            # Replace a built asset with different bytes: simulates a rebuild
            # on another platform producing a different bundle.
            (dist / "rebuilt-elsewhere.js").write_text("/* rebuilt elsewhere */", encoding="utf-8")
            (dist / "index.html").write_text(
                "<html><script src='rebuilt-elsewhere.js'></script></html>", encoding="utf-8")
            second, count2 = runtime_context.build_digest(ctx)
        self.assertEqual(first, second)
        self.assertEqual(count, count2)

    def test_committed_manifest_verifies_in_a_lf_checkout_without_mocks(self):
        """The exact failure from the cross-platform review: real build_digest."""
        manifest = json.loads((ROOT / "integration_manifest.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            root = materialize_lf_checkout(Path(tmp) / "clone")
            ctx = RuntimeContext.load(root / "deployment.json")
            result = runtime_context.verify_release(ctx)
        self.assertEqual(result["build_digest"], manifest["build_digest"])
        self.assertEqual(result["manifest_digest"], manifest["manifest_digest"])
        self.assertEqual(result["file_count"], manifest["file_count"])

    def test_frontend_build_missing_is_not_swallowed(self):
        """verify_release must keep the actionable FRONTEND_BUILD_MISSING code."""
        with tempfile.TemporaryDirectory() as tmp:
            root = materialize_lf_checkout(Path(tmp) / "clone")
            shutil.rmtree(root / "control-web/dist")
            ctx = RuntimeContext.load(root / "deployment.json")
            with self.assertRaises(runtime_context.RuntimeErrorBase) as error:
                runtime_context.verify_release(ctx)
        self.assertEqual(error.exception.code, "FRONTEND_BUILD_MISSING")
        self.assertIn("npm", str(error.exception))

    def test_missing_payload_still_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = materialize_lf_checkout(Path(tmp) / "clone")
            shutil.rmtree(root / "content_screening")
            ctx = RuntimeContext.load(root / "deployment.json")
            with self.assertRaises(runtime_context.RuntimeErrorBase) as error:
                runtime_context.build_digest(ctx)
        self.assertEqual(error.exception.code, "RELEASE_PAYLOAD_EMPTY")


if __name__ == "__main__":
    unittest.main()
