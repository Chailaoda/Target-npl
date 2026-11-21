"""Regression: the committed release manifest must validate in any checkout.

instance_binding used to hash state_root / database absolute paths. A manifest
generated on one machine then failed --preflight on every clone, which made a
source-distribution repository unable to verify its own release identity.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_committed_manifest_verifies_in_a_foreign_checkout(self):
        manifest = json.loads((ROOT / "integration_manifest.json").read_text(encoding="utf-8"))
        deployment = json.loads((ROOT / "deployment.json").read_text(encoding="utf-8"))
        deployment["test_isolated"] = True
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_bytes((ROOT / "pyproject.toml").read_bytes())
            (root / "integration_manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            ctx = RuntimeContext(root / "deployment.json", root, root, deployment)
            # release_payload walks the real source tree; substitute only that
            # part so this test isolates the identity/binding comparison.
            with patch.object(runtime_context, "build_digest",
                              return_value=(manifest["build_digest"], manifest["file_count"])):
                result = runtime_context.verify_release(ctx)
        self.assertEqual(result["build_digest"], manifest["build_digest"])
        self.assertEqual(result["file_count"], manifest["file_count"])


if __name__ == "__main__":
    unittest.main()
