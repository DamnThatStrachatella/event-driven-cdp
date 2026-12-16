"""Run trusted project checks; this is a gate, NOT an OS sandbox."""

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

REQUIRED = {"quality", "tests", "security", "adversarial", "load"}
SAFE_ENV = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG"}


def load_config(path):
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if (
        not isinstance(config, dict)
        or type(config.get("version")) is not int
        or config["version"] != 1
    ):
        raise ValueError("unsupported configuration")
    stages = config.get("stages")
    if not isinstance(stages, list) or not stages:
        raise ValueError("stages are required")
    names = [s.get("name") for s in stages if isinstance(s, dict)]
    if (
        len(names) != len(stages)
        or any(not isinstance(n, str) for n in names)
        or len(set(names)) != len(names)
        or set(names) != REQUIRED
    ):
        raise ValueError("exactly one quality/tests/security/adversarial/load stage required")
    for stage in stages:
        command = stage.get("command")
        if (
            not isinstance(command, list)
            or not command
            or any(not isinstance(x, str) or not x.strip() for x in command)
        ):
            raise ValueError("commands must be nonempty argv arrays, never shell strings")
        timeout = stage.get("timeout_seconds", 120)
        if type(timeout) is not int or not 1 <= timeout <= 600:
            raise ValueError("timeout must be 1..600 seconds")
    return stages


def stop_tree(proc):
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                check=False,
                timeout=5,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
    except (OSError, subprocess.SubprocessError):
        return proc.poll() is not None
    return True


def run_stage(stage, root, logs):
    started = time.monotonic()
    log = logs / (stage["name"] + ".log")
    env = {k: v for k, v in os.environ.items() if k.upper() in SAFE_ENV}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", SUPPORT_DEMO_LLM="0", CI="true")
    error, code = None, None
    with log.open("wb") as stream:
        try:
            command = list(stage["command"])
            if command[0] == "python":
                command[0] = sys.executable
            proc = subprocess.Popen(
                command,
                cwd=root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
                start_new_session=os.name != "nt",
            )
            try:
                code = proc.wait(timeout=stage.get("timeout_seconds", 120))
            except subprocess.TimeoutExpired:
                error = "timeout" if stop_tree(proc) else "cleanup_failed"
        except OSError:
            error = "launch_failed"
    return {
        "name": stage["name"],
        "exit": code,
        "error": error,
        "passed": code == 0 and error is None,
        "seconds": round(time.monotonic() - started, 3),
        "log": log.name,
    }


def verify(root, config, output):
    root = root.resolve(strict=True)
    stages = load_config(config)
    if output.exists():
        raise ValueError("output directory already exists; use a new run directory")
    output.mkdir(parents=True)
    results = []
    cleanup_failed = False
    for stage in stages:
        if cleanup_failed:
            result = {
                "name": stage["name"],
                "exit": None,
                "passed": False,
                "error": "skipped_after_cleanup_failure",
                "seconds": 0,
                "log": None,
            }
        else:
            result = run_stage(stage, root, output)
        results.append(result)
        cleanup_failed = cleanup_failed or result["error"] == "cleanup_failed"
    report = {
        "version": 1,
        "passed": all(s["passed"] for s in results),
        "config_sha256": hashlib.sha256(config.read_bytes()).hexdigest(),
        "stages": results,
        "limits": [
            "trusted local commands, not an OS sandbox",
            "no independent agent review implied",
            "no deployment implied",
        ],
    }
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--allow-local-execution",
        action="store_true",
        help="acknowledge execution of trusted commands; no sandbox is provided",
    )
    args = parser.parse_args(argv)
    if not args.allow_local_execution:
        parser.error(
            "explicit --allow-local-execution required; use only reviewed project configuration"
        )
    try:
        report = verify(args.project, args.config, args.output)
    except (OSError, ValueError, TypeError) as error:
        print("release-gate: configuration/run error:", type(error).__name__)
        return 2
    for stage in report["stages"]:
        print(
            stage["name"],
            "PASS" if stage["passed"] else "FAIL",
            stage["exit"],
            stage["error"] or "",
        )
    print("LOCAL_CHECKS_PASSED" if report["passed"] else "BLOCKED")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
