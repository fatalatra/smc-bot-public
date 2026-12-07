import ast
import builtins
import importlib
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = Path(os.environ.get("SMC_DEPLOY_MODULE", ROOT / "deploy.py"))
IS_CANONICAL_MODULE = MODULE_PATH.resolve() == (ROOT / "deploy.py").resolve()
EXPECTED_MESSAGE = (
    "Legacy deployment is retired. This checkout must not deploy current "
    "SMC code; use the verified live-ops procedure."
)
EXPECTED_SOURCE = '''"""Fail-closed marker for the retired legacy deployment entrypoint."""

from __future__ import annotations

from collections.abc import Sequence
import sys


RETIRED_MESSAGE = (
    "Legacy deployment is retired. This checkout must not deploy current "
    "SMC code; use the verified live-ops procedure."
)


def main(argv: Sequence[str] | None = None) -> int:
    """Explain the retirement and reject every attempted invocation."""
    del argv
    print(RETIRED_MESSAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
'''
FORBIDDEN_MARKERS = (
    "paramiko",
    "password",
    ".env",
    "sshclient",
    "open_sftp",
    "exec_command",
    "autoaddpolicy",
    "socket",
    "subprocess",
    "importlib",
    "__import__",
    "eval(",
    "exec(",
    "compile(",
    "open(",
)
CLI_RUNNER = """import sys
source = sys.stdin.read()
namespace = {"__file__": "<validated-deploy>", "__name__": "__main__"}
exec(compile(source, "<validated-deploy>", "exec"), namespace, namespace)
"""


class DeployPolicyViolation(AssertionError):
    """A fixed-message rejection that never includes source-derived values."""


def validate_tombstone_source(source: str) -> None:
    """Require the complete fail-closed tombstone AST without echoing source."""
    folded = source.casefold()
    for marker in FORBIDDEN_MARKERS:
        if marker in folded:
            raise DeployPolicyViolation(
                f"deploy policy violation: forbidden-marker:{marker}"
            )

    try:
        actual = ast.parse(source)
    except SyntaxError:
        raise DeployPolicyViolation("deploy policy violation: syntax") from None

    expected = ast.parse(EXPECTED_SOURCE)
    if ast.dump(actual, include_attributes=False) != ast.dump(
        expected, include_attributes=False
    ):
        raise DeployPolicyViolation("deploy policy violation: structure")


def execute_validated_tombstone(source: str) -> dict[str, object]:
    """Validate first, then import only the exact accepted tombstone."""
    validate_tombstone_source(source)
    namespace: dict[str, object] = {
        "__file__": "<validated-deploy>",
        "__name__": "deploy_under_test",
    }
    code = compile(source, "<validated-deploy>", "exec")
    exec(code, namespace, namespace)
    return namespace


def run_validated_cli(source: str) -> subprocess.CompletedProcess[str]:
    """Validate first, then run only the immutable accepted source in a child."""
    validate_tombstone_source(source)
    return subprocess.run(
        [sys.executable, "-c", CLI_RUNNER],
        input=source,
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )


class PolicyRegressionTests(unittest.TestCase):
    def test_policy_failure_never_echoes_source_literal(self):
        synthetic_secret = "SYNTHETIC_CREDENTIAL_VALUE_DO_NOT_LOG"
        source = f"password = {synthetic_secret!r}\n"

        with self.assertRaises(DeployPolicyViolation) as caught:
            validate_tombstone_source(source)

        self.assertEqual(
            "deploy policy violation: forbidden-marker:password",
            str(caught.exception),
        )
        self.assertNotIn(synthetic_secret, str(caught.exception))

    def test_policy_rejects_extra_call_with_fixed_message(self):
        source = EXPECTED_SOURCE.replace(
            "    del argv\n",
            "    del argv\n    print('unexpected')\n",
        )

        with self.assertRaises(DeployPolicyViolation) as caught:
            validate_tombstone_source(source)

        self.assertEqual("deploy policy violation: structure", str(caught.exception))

    def test_unvalidated_source_is_rejected_before_import_execution(self):
        source = EXPECTED_SOURCE.replace(
            "    del argv\n",
            "    del argv\n    raise RuntimeError('executed')\n",
        )

        with self.assertRaisesRegex(DeployPolicyViolation, "structure"):
            execute_validated_tombstone(source)

    def test_unvalidated_source_is_rejected_before_cli_subprocess(self):
        source = EXPECTED_SOURCE.replace(
            "    del argv\n",
            "    del argv\n    raise RuntimeError('executed')\n",
        )

        with patch.object(subprocess, "run") as runner:
            with self.assertRaisesRegex(DeployPolicyViolation, "structure"):
                run_validated_cli(source)

        runner.assert_not_called()


class CanonicalRetiredDeployTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = MODULE_PATH.read_text(encoding="utf-8")
        validate_tombstone_source(source)
        if not IS_CANONICAL_MODULE:
            raise unittest.SkipTest(
                "External source passed static policy; canonical behavior only"
            )
        cls.validated_source = source

    def test_cached_source_still_matches_canonical_file(self):
        current = MODULE_PATH.read_text(encoding="utf-8")
        validate_tombstone_source(current)
        if current != self.validated_source:
            self.fail("canonical source changed after validation")

    def test_import_uses_only_cached_validated_source(self):
        namespace = execute_validated_tombstone(self.validated_source)
        self.assertTrue(callable(namespace["main"]))

    def test_validated_import_calls_no_deployment_capable_api(self):
        sentinels = (
            patch.object(builtins, "open"),
            patch.object(importlib, "import_module"),
            patch.object(runpy, "run_module"),
            patch.object(runpy, "run_path"),
            patch.object(socket, "create_connection"),
            patch.object(socket, "socket"),
            patch.object(subprocess, "Popen"),
            patch.object(subprocess, "run"),
            patch.object(os, "open"),
            patch.object(os, "system"),
            patch.object(Path, "write_text"),
            patch.object(Path, "write_bytes"),
            patch.object(shutil, "copyfile"),
        )
        mocks = []
        exits = []
        try:
            for sentinel in sentinels:
                mocked = sentinel.start()
                mocks.append(mocked)
                exits.append(sentinel)
            namespace = execute_validated_tombstone(self.validated_source)
        finally:
            for sentinel in reversed(exits):
                sentinel.stop()

        self.assertTrue(callable(namespace["main"]))
        for mocked in mocks:
            mocked.assert_not_called()

    def test_direct_execution_uses_cached_validated_source_and_fails_closed(self):
        result = run_validated_cli(self.validated_source)
        self.assertEqual(2, result.returncode)
        self.assertEqual("", result.stdout)
        self.assertEqual(EXPECTED_MESSAGE, result.stderr.strip())


if __name__ == "__main__":
    unittest.main()
