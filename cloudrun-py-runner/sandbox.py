# Run user Python code in a restricted subprocess (stdlib only)
try:
    import resource
except ImportError:
    resource = None
import shutil
import subprocess
import sys
import tempfile
import time

MAX_CODE = 32 * 1024
MAX_OUTPUT = 16 * 1024
TIMEOUT = 3
MAX_AS = 512 * 1024 * 1024
MAX_CPU = 3
MAX_FSIZE = 1024 * 1024
MAX_NPROC = 64

INPUT_HINT = "Tip: fill the simulated input box on mobile before running input() code.\n"

def _bootstrap_code(code):
    # Apply limits inside the child process to avoid preexec_fn deadlock in threaded workers.
    limits = ""
    if resource is not None:
        limits = (
            "import resource\n"
            f"resource.setrlimit(resource.RLIMIT_AS, ({MAX_AS}, {MAX_AS}))\n"
            f"resource.setrlimit(resource.RLIMIT_CPU, ({MAX_CPU}, {MAX_CPU + 1}))\n"
            f"resource.setrlimit(resource.RLIMIT_FSIZE, ({MAX_FSIZE}, {MAX_FSIZE}))\n"
            f"resource.setrlimit(resource.RLIMIT_NPROC, ({MAX_NPROC}, {MAX_NPROC}))\n"
        )
    return limits + f"_user_code = {code!r}\nexec(compile(_user_code, '<string>', 'exec'))\n"

def _clip(raw):
    text = raw.decode("utf-8", "replace")
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + "\n... (output truncated, max 16KB)"
    return text

def run_code(code, stdin_text=""):
    started = time.monotonic()
    workdir = tempfile.mkdtemp(prefix="py_")
    stdin_arg = stdin_text.encode("utf-8") if stdin_text else subprocess.DEVNULL
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": workdir,
        "TMPDIR": workdir,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LC_ALL": "C.UTF-8",
    }
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-c", _bootstrap_code(code)],
            cwd=workdir,
            env=env,
            **({"input": stdin_arg} if stdin_text else {"stdin": subprocess.DEVNULL}),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=TIMEOUT,
            check=False,
        )
        stdout = _clip(proc.stdout)
        stderr = _clip(proc.stderr)
        if "EOF when reading a line" in stderr:
            stderr += INPUT_HINT
        if proc.returncode < 0 and "timeout" not in stderr.lower():
            stderr += "Process killed by system resource limit\n"
        return {
            "ok": True,
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": proc.returncode,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
    except subprocess.TimeoutExpired as exc:
        stdout = _clip(exc.stdout or b"")
        stderr = _clip(exc.stderr or b"")
        return {
            "ok": True,
            "stdout": stdout,
            "stderr": (stderr + "Timeout: over 3 seconds, check for infinite loops\n")[:MAX_OUTPUT],
            "exit_code": 124,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
    except (OSError, ValueError) as exc:
        return {
            "ok": False,
            "error": "SANDBOX_ERROR",
            "message": "Sandbox start failed: " + str(exc),
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
