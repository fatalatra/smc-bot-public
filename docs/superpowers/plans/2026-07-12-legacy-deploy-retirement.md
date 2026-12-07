# Legacy Deploy Retirement Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Retire the credential-bearing legacy deploy entrypoint, remove its local bytecode copy, and prove that imports cannot deploy anything.

**Architecture:** A dependency-free tombstone `deploy.py` is committed in the canonical repository and covered by behavioral and AST policy tests. The exact tested file is then mirrored into the untracked April snapshot, its credential-bearing bytecode is deleted, and scoped security/live invariants are verified without changing production.

**Tech Stack:** Python 3 standard library, `unittest`, PowerShell, Git, SSH read-only checks.

## Global Constraints

- Do not modify trading logic, runtime `.env`, databases, logs, positions, risk settings, systemd units, or the live `/root/smc-bot` tree.
- Do not deploy the canonical checkout to live; GitHub is older than the live working tree.
- Do not accept changed SSH host keys without an independently verified fingerprint.
- Do not print, log, commit, or copy the credential value into tests or reports.
- Exact-secret scans report paths and counts only.
- Direct execution of retired `deploy.py` must fail closed with exit status 2.
- Importing retired `deploy.py` must have no network, subprocess, package-install, or filesystem-write effects.

---

### Task 1: Canonical Retired Entrypoint

**Files:**
- Create: `deploy.py`
- Create: `tests/test_deploy_retired.py`

**Interfaces:**
- Consumes: Python standard library only.
- Produces: `RETIRED_MESSAGE: str` and `main(argv: Sequence[str] | None = None) -> int`.

- [ ] **Step 1: Write the leak-safe failing regression suite**

Create `tests/test_deploy_retired.py` with the complete module below. `setUpClass` must validate and cache the complete canonical source before any behavioral test. Import and CLI checks execute only that cached immutable source, never the path.

```python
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
```

- [ ] **Step 2: Verify safe RED against the vulnerable legacy source**

Run the stale override with output captured in memory. Parse the legacy credential only to assert that captured output does not contain it; print only `secret_in_output=False` and output after replacement with `<REDACTED>`. `setUpClass` performs static validation and stops the behavioral class before import or CLI execution.

```powershell
$legacy='C:\Users\Win11\smc-bot\deploy.py'
$text=[IO.File]::ReadAllText($legacy)
$match=[regex]::Match($text,'(?i)password\s*=\s*(["''])(?<v>.*?)\1')
if(-not $match.Success){ throw 'credential parse failed' }
$secret=$match.Groups['v'].Value
$env:SMC_DEPLOY_MODULE=$legacy
try {
  $output=(& python -B -m unittest tests.test_deploy_retired -v 2>&1 | Out-String)
  $code=$LASTEXITCODE
} finally {
  Remove-Item Env:SMC_DEPLOY_MODULE -ErrorAction SilentlyContinue
}
"secret_in_output=$($output.Contains($secret))"
$output.Replace($secret,'<REDACTED>')
if($code -eq 0 -or $output.Contains($secret)){ exit 1 }
```

Expected: nonzero status from fixed-message static validation in `setUpClass`, `secret_in_output=False`, and no legacy import, CLI, network, subprocess, or filesystem execution.

- [ ] **Step 3: Verify canonical RED before the entrypoint exists**

```powershell
python -B -m unittest tests.test_deploy_retired -v
```

Expected: FAIL because canonical `deploy.py` does not exist. The review regression tests must also fail before validated-source helpers exist.

- [ ] **Step 4: Implement the minimal retired entrypoint**

Create `deploy.py` exactly as follows:

```python
"""Fail-closed marker for the retired legacy deployment entrypoint."""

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
```

- [ ] **Step 5: Verify GREEN and the repository baseline**

```powershell
python -B -m unittest tests.test_deploy_retired -v
python -m compileall -q .
git diff --check
```

Expected: 8 tests pass, compileall exits 0, and `git diff --check` is clean.

- [ ] **Step 6: Commit the canonical implementation and audit hardening**

```powershell
git add -- deploy.py tests/test_deploy_retired.py docs/superpowers/plans/2026-07-12-legacy-deploy-retirement.md
git commit -m "test: validate deploy source before execution"
```

Expected: tracked files contain the tombstone, leak-safe exact-AST policy, validation-before-execution for import and CLI, cached-source TOCTOU protection, sentinel verification, and this corrected plan.

---

### Task 2: Stale Snapshot Cleanup

**Files:**
- Modify: `C:\Users\Win11\smc-bot\deploy.py`
- Delete: `C:\Users\Win11\smc-bot\__pycache__\deploy.*.pyc`

**Interfaces:**
- Consumes: the committed canonical `deploy.py` from Task 1.
- Produces: a byte-identical fail-closed stale entrypoint and zero stale deploy bytecode files.

- [ ] **Step 1: Capture non-secret pre-cleanup evidence**

Run a PowerShell check that reports only the vulnerable file SHA-256, exact-hit count, and bytecode paths. Parse the password into process memory but never print it. Keep the same PowerShell process alive for the post-cleanup exact scan, or store it only in a temporary user-DPAPI encrypted file under `.superpowers/sdd/` and remove that file in a `finally` block.

Use this DPAPI capture script before replacement:

```powershell
$legacy='C:\Users\Win11\smc-bot\deploy.py'
$token='.superpowers\sdd\legacy-secret.dpapi'
New-Item -ItemType Directory -Force -Path (Split-Path $token) | Out-Null
$text=[IO.File]::ReadAllText($legacy)
$match=[regex]::Match(
  $text,
  '(?i)password\s*=\s*(["''])(?<value>.*?)\1'
)
if(-not $match.Success){ throw 'Legacy credential was not found' }
$secret=$match.Groups['value'].Value
ConvertTo-SecureString $secret -AsPlainText -Force |
  ConvertFrom-SecureString |
  Set-Content -LiteralPath $token -Encoding ascii
$secret=$null
"legacy_sha256=$((Get-FileHash $legacy -Algorithm SHA256).Hash)"
Get-ChildItem 'C:\Users\Win11\smc-bot\__pycache__' -File `
  -Filter 'deploy.*.pyc' | ForEach-Object { "bytecode=$($_.FullName)" }
```

Expected precondition: two scoped exact hits, source plus one bytecode file.

- [ ] **Step 2: Replace the stale source without preserving plaintext**

Use `apply_patch` to delete the vulnerable `C:\Users\Win11\smc-bot\deploy.py`, then use `apply_patch` again to add the exact Task 1 tombstone content. Do not create a backup of the vulnerable source.

- [ ] **Step 3: Verify the stale file before bytecode deletion**

Run:

```powershell
$canonical='C:\Users\Win11\.codex\worktrees\smc-bot\retire-legacy-deploy\deploy.py'
$stale='C:\Users\Win11\smc-bot\deploy.py'
(Get-FileHash $canonical -Algorithm SHA256).Hash
(Get-FileHash $stale -Algorithm SHA256).Hash
$env:SMC_DEPLOY_MODULE=$stale
python -m unittest tests.test_deploy_retired -v
Remove-Item Env:SMC_DEPLOY_MODULE
```

Expected: hashes are equal, four policy tests pass, the canonical behavioral
class is skipped for the external path, and the command exits 0.

- [ ] **Step 4: Remove credential-bearing deploy bytecode safely**

Resolve every target and assert it is a file beneath
`C:\Users\Win11\smc-bot\__pycache__` before calling `Remove-Item -LiteralPath`.
Delete only files matching `deploy.*.pyc`; do not recursively delete the cache
directory.

Expected: no matching bytecode remains.

- [ ] **Step 5: Verify local eradication**

Using the still-available in-process or DPAPI-protected value from Step 1, scan
`C:\Users\Win11\fatalatra-repos\smc-bot`, `C:\Users\Win11\smc-bot`, and
`C:\Users\Win11\signal-platform`. Report path/count only, then destroy the
temporary DPAPI artifact.

Expected: zero exact hits and zero `deploy.*.pyc` files. Also run:

```powershell
$token='.superpowers\sdd\legacy-secret.dpapi'
$secure=Get-Content -Raw -LiteralPath $token | ConvertTo-SecureString
$ptr=[Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {
  $secret=[Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
  $roots=@(
    'C:\Users\Win11\fatalatra-repos\smc-bot',
    'C:\Users\Win11\smc-bot',
    'C:\Users\Win11\signal-platform'
  )
  $hits=@()
  foreach($root in $roots){
    Get-ChildItem -LiteralPath $root -File -Recurse -Force `
      -ErrorAction SilentlyContinue |
      Where-Object { $_.FullName -notmatch '\\.git\\' -and $_.Length -lt 5MB } |
      ForEach-Object {
        try {
          $candidate=[Text.Encoding]::UTF8.GetString(
            [IO.File]::ReadAllBytes($_.FullName)
          )
          if($candidate.Contains($secret)){ $hits += $_.FullName }
        } catch {}
      }
  }
  "exact_hits=$($hits.Count)"
  $hits | ForEach-Object { "hit=$_" }
} finally {
  if($ptr -ne [IntPtr]::Zero){
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
  }
  $secret=$null
  Remove-Item -LiteralPath $token -Force
}
```

Then run:

```powershell
rg -n -i 'password\s*=|AutoAddPolicy|SSHClient|open_sftp|exec_command' `
  'C:\Users\Win11\smc-bot\deploy.py' `
  'C:\Users\Win11\.codex\worktrees\smc-bot\retire-legacy-deploy\deploy.py'
```

Expected: no matches.

---

### Task 3: Remote Invalidation And Live Invariants

**Files:**
- Create: `.superpowers/sdd/credential-invalidation.md`

**Interfaces:**
- Consumes: verified key-based access or authenticated provider evidence.
- Produces: a non-secret audit record of verified invalidation or an explicit external blocker.

- [ ] **Step 1: Recheck only verified access paths**

Try direct key-only SSH and the known `nl-vps` jump with strict host-key checking and 8-10 second timeouts. Check TCP 22, 80, and 443 without using the exposed password.

Expected from current evidence: all paths time out. A changed host key must stop the check, not be accepted.

- [ ] **Step 2: Invalidate if and only if authenticated control exists**

If verified key or provider-console access exists, first prove a second key-only
session works. Then disable root password SSH login with a minimal sshd drop-in,
run `sshd -t`, reload rather than restart sshd, prove a fresh key-only session,
and prove password authentication is rejected without placing the old password
on a command line. Roll back the drop-in from the first session if the fresh key
session fails.

If no authenticated control exists, make no remote change and record the blocker.

- [ ] **Step 3: Record non-secret evidence**

Write `.superpowers/sdd/credential-invalidation.md` with timestamps, attempted
verified paths, timeout/error classes, whether invalidation was verified, and the
next required authenticated control path. Never include the credential, host-key
fingerprints, `.env` values, or private-key paths.

- [ ] **Step 4: Verify production was untouched**

Run on `nl-vps`:

```bash
systemctl is-active smc-bot.service
test ! -f /root/smc-bot/deploy.py
git -C /root/smc-bot status --short
sha256sum /root/smc-bot/main.py /root/smc-bot/config.py
```

Expected: service remains active, no live `deploy.py` appears, and the pre/post
hashes for live files are identical.

---

### Task 4: Final Audit Gate

**Files:**
- Create: `.superpowers/sdd/review-final.md`
- Create: `.superpowers/sdd/final-judge.md`

**Interfaces:**
- Consumes: design, plan, complete branch diff, tests, cleanup evidence, remote record, and live invariants.
- Produces: reviewer findings and an independent `Ready` or `Not Ready` judgment.

- [ ] **Step 1: Run fresh full verification**

```powershell
$base=git merge-base main HEAD
python -m unittest discover -s tests -v
python -m compileall -q .
git diff --check $base HEAD
git status --short
```

Expected: all tests pass, compileall exits 0, diff check is clean, and only
intentional audit artifacts are untracked.

- [ ] **Step 2: Dispatch independent reviewer**

Give the reviewer the original goal, design, plan, merge-base diff, all test
output, exact-hit counts, stale hash parity, bytecode cleanup, remote record, and
live invariants. Require severity-ranked findings and write the report to
`.superpowers/sdd/review-final.md`.

- [ ] **Step 3: Fix and re-review every finding**

Fix all confirmed findings of every severity, rerun affected and full checks, and
repeat review until no findings remain.

- [ ] **Step 4: Dispatch independent judge**

Give a different judge the same evidence plus reviewer/fix history. Require
`Critical`, `Important`, and `Minor` counts and a final `Ready: Yes/No`. Write the
report to `.superpowers/sdd/final-judge.md`.

- [ ] **Step 5: Repeat until clean**

Any judge finding returns to fix, verification, reviewer, and judge. Completion
requires `Ready: Yes` with zero open findings. A remote invalidation blocker must
remain explicit and prevents claiming that the remote password was rotated.
