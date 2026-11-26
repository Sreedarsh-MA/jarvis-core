import os
import shutil
import subprocess
import sys
import tempfile

# Paths
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SANDBOX_DIR = os.path.join(BASE_DIR, "JARVIS_SANDBOX")
os.makedirs(SANDBOX_DIR, exist_ok=True)

def execute_and_test(code, test_code):
    """
    Runs generated code and its test suite in a sandbox.
    Returns (Success, Output/Error).
    """
    # A fresh directory per run prevents stale __pycache__ from masking changes.
    workdir = tempfile.mkdtemp(prefix="jarvis_test_", dir=SANDBOX_DIR)
    file_path = os.path.join(workdir, "temp_tool.py")
    test_path = os.path.join(workdir, "temp_test.py")

    try:
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(code)
        with open(test_path, "w", encoding="utf-8") as f:
            f.write(test_code)

        # Run test with the same interpreter that runs JARVIS
        res = subprocess.run(
            [sys.executable, test_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, cwd=workdir
        )

        if res.returncode == 0:
            return True, res.stdout
        else:
            return False, res.stderr
    except Exception as e:
        return False, str(e)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

def test_code(code, test_code):
    """Run code plus its test suite in the sandbox and return a readable verdict."""
    success, output = execute_and_test(code, test_code)
    body = (output or "").strip() or "(no output)"
    if len(body) > 1600:
        body = body[:800] + "\n... [truncated] ...\n" + body[-800:]
    return f"[{'PASS' if success else 'FAIL'}]\n{body}"


def self_correct_loop(initial_code, test_code, max_retries=3, fixer=None):
    """Test -> (optional) fix -> retest. Retrying unchanged code is pointless,
    so without a `fixer` callable this runs exactly once."""
    current_code = initial_code
    last_error = ""
    attempt = 0
    for attempt in range(1, max_retries + 1):
        success, output = execute_and_test(current_code, test_code)
        if success:
            return True, current_code
        last_error = output
        if fixer is None:
            break
        current_code = fixer(current_code, output)
    return False, f"Attempt {attempt} failed:\n{last_error}"
