"""Break four guards in disposable source copies; each regression must detect it."""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MUTATIONS = [
    (
        "app_isolation",
        "crm_core/pipeline.py",
        "SELECT payload FROM events WHERE tenant=? AND app=? ORDER BY seq",
        "SELECT payload FROM events WHERE tenant=? AND ? IS NOT NULL ORDER BY seq",
        "tests.test_pipeline.PipelineTests.test_same_identifiers_are_isolated_by_app_and_tenant",
    ),
    (
        "consent_recheck",
        "crm_core/pipeline.py",
        "user in purchased or not self.permitted(scope, user)",
        "user in purchased",
        "tests.test_pipeline.PipelineTests.test_consent_revocation_after_queue_suppresses_send",
    ),
    (
        "attribution_window",
        "crm_core/pipeline.py",
        'purchase["at"] - click["at"] <= CHANNELS[click["channel"]]',
        'purchase["at"] - click["at"] >= CHANNELS[click["channel"]]',
        "tests.test_pipeline.PipelineTests.test_push_window_boundary_and_no_fallback_to_older_email",
    ),
    (
        "registration_code",
        "crm_core/operations.py",
        'if code == "UNREGISTERED":',
        'if isinstance(code, str) and "unregistered" in code.lower():',
        "tests.test_operations.OperationsTests.test_delivery_error_requires_exact_adapter_code",
    ),
]


def main():
    results = []
    for name, file, old, new, test in MUTATIONS:
        with tempfile.TemporaryDirectory(prefix="crm-mutation-") as temp:
            target = Path(temp)
            for directory in ("crm_core", "tests"):
                shutil.copytree(
                    ROOT / directory,
                    target / directory,
                    ignore=shutil.ignore_patterns("__pycache__"),
                )
            source = target / file
            text = source.read_text(encoding="utf-8")
            if text.count(old) != 1:
                raise RuntimeError(f"mutation anchor is not unique: {name}")
            source.write_text(text.replace(old, new), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", "-m", "unittest", test],
                cwd=target,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            output = result.stdout + result.stderr
            detected = result.returncode == 1 and "FAIL:" in output and "ERROR:" not in output
            print(json.dumps(dict(mutation=name, detected=detected)))
            if not detected:
                print(output)
            results.append(detected)
    if not all(results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
