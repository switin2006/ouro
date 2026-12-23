"""
Docker plumbing for the runner: images, the isolated network, the model proxy
and task containers.

    task container --(internal network, no internet)--> proxy --> model provider
"""
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
IMAGE = "ouro-eval-python"
RUNTIME = "ouro-eval-runtime"           # volume with a standalone Python and Ouro's dependencies
RUNTIME_PYTHON = "/rt/venv/bin/python"

# The only files of this repository a task container gets. Never eval/ or .env.
AGENT_SOURCE = ("__init__.py", "main.py", "tool_registry.py", "permissions.py", "agents", "tools", "utils")
PACKAGE = "ouro"

# Web access would allow looking up the fix, questions have nobody to answer
# them, and workers or code_exec would escape the accounting or the task's Python.
# prove_fix is newer than the published results, which are from the plain loop.
DISABLED_TOOLS = "web_search,fetch_url,question_tool,spawn_agent,code_exec,prove_fix"


def docker(*args, check=True, timeout=None, data=None):
    """Run a docker command. Returns CompletedProcess with bytes output."""
    proc = subprocess.run(["docker", *args], capture_output=True, input=data, timeout=timeout)
    if check and proc.returncode != 0:
        raise RuntimeError(f"docker {args[0]} failed: {proc.stderr.decode('utf-8', 'replace').strip()[:500]}")
    return proc


def text(proc):
    return proc.stdout.decode("utf-8", "replace")


def ensure_image():
    if docker("image", "inspect", IMAGE, check=False).returncode != 0:
        print("building the task image (first run only)...")
        docker("build", "-t", IMAGE, str(HERE))


def ensure_runtime():
    """
    Build the runtime volume. SWE-bench images have old Pythons that can't run
    Ouro, so Ouro brings its own, which also works in those images.
    """
    ready = docker("run", "--rm", "-v", f"{RUNTIME}:/rt", IMAGE, "test", "-f", "/rt/ready", check=False)
    if ready.returncode == 0:
        return
    print("preparing Ouro's Python for the containers (first run only)...")
    script = (
        "set -e; export UV_PYTHON_INSTALL_DIR=/rt/python UV_CACHE_DIR=/tmp/uv UV_LINK_MODE=copy; "
        "uv venv -q --managed-python --python 3.12 /rt/venv; "
        "uv pip install -q --python /rt/venv/bin/python -r /pyproject.toml; touch /rt/ready"
    )
    docker("run", "--rm", "-v", f"{RUNTIME}:/rt", "-v", f"{(ROOT / 'pyproject.toml').as_posix()}:/pyproject.toml:ro",
           IMAGE, "bash", "-c", script)


def stage_agent(dest, variant="v001"):
    """Copy the agent's source and one prompt variant, and nothing else, to a folder that gets mounted read-only."""
    dest.mkdir(parents=True, exist_ok=True)
    (dest / PACKAGE).mkdir(exist_ok=True)
    for name in AGENT_SOURCE:
        src = ROOT / PACKAGE / name
        if src.is_dir():
            shutil.copytree(src, dest / PACKAGE / name, ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
        else:
            shutil.copy(src, dest / PACKAGE / name)
    prompts = Path(PACKAGE) / "variants" / variant / "prompts.json"
    (dest / prompts).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / prompts, dest / prompts)
    shutil.copy(HERE / "agent_entry.py", dest / "agent_entry.py")


def agent_changed(staged, variant="v001"):
    """Whether Ouro's code differs from the copy an earlier part of a run used."""
    def contents(root):
        files = {}
        for name in (*AGENT_SOURCE, f"variants/{variant}/prompts.json"):
            top = root / PACKAGE / name
            for f in (top.rglob("*.py") if top.is_dir() else [top] if top.exists() else []):
                files[f.relative_to(root).as_posix()] = f.read_bytes().replace(b"\r\n", b"\n")
        return files

    return staged.exists() and contents(staged) != contents(ROOT)


class Proxy:
    """The model proxy container and the internal network, removed on exit."""

    def __init__(self, upstream="", api_key="", model="fake", cost_cap=0.0, providers=(), spacing=0.0, fake_dir=None):
        self.name = f"ouro-eval-proxy-{uuid.uuid4().hex[:8]}"
        self.network = f"ouro-eval-net-{uuid.uuid4().hex[:8]}"
        self.env = {"UPSTREAM": upstream, "MODEL_API_KEY": api_key, "MODEL": model,
                    "COST_CAP": str(cost_cap), "PROVIDER_ORDER": ",".join(providers), "SPACING": str(spacing)}
        self.mounts = ["-v", f"{(HERE / 'proxy.py').as_posix()}:/proxy.py:ro"]
        if fake_dir:
            self.env["FAKE_DIR"] = "/fake"
            self.mounts += ["-v", f"{Path(fake_dir).as_posix()}:/fake:ro"]

    def __enter__(self):
        try:
            docker("network", "create", "--internal", self.network)
            # Pass values through the environment so the key is never on a command line.
            names = [a for k in self.env for a in ("-e", k)]
            proc = subprocess.run(
                ["docker", "run", "-d", "--name", self.name, "--memory", "256m", *names, *self.mounts,
                 IMAGE, "python", "/proxy.py"],
                env={**os.environ, **self.env}, capture_output=True,
            )
            if proc.returncode != 0:
                raise RuntimeError("could not start the model proxy: " + proc.stderr.decode("utf-8", "replace")[:300])
            docker("network", "connect", "--alias", "proxy", self.network, self.name)
            for _ in range(30):
                if self._get("/health") is not None:
                    return self
                time.sleep(0.5)
            raise RuntimeError("the model proxy did not start")
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *exc):
        docker("rm", "-f", self.name, check=False)
        docker("network", "rm", self.network, check=False)

    def _get(self, path):
        code = f"import urllib.request as u; print(u.urlopen('http://localhost:8080{path}', timeout=10).read().decode())"
        proc = docker("exec", self.name, "python", "-c", code, check=False)
        return json.loads(text(proc)) if proc.returncode == 0 else None

    def usage(self, attempt):
        return self._get(f"/t/{attempt}/usage") or {}


class Container:
    """A task container, removed on exit."""

    def __init__(self, image, network="none", mounts=(), env=None):
        args = ["run", "-d", "--network", network, "--memory", "3g", "--cpus", "2", "--pids-limit", "1024",
                "--security-opt", "no-new-privileges"]
        for m in mounts:
            args += ["-v", m]
        for k, v in (env or {}).items():
            args += ["-e", f"{k}={v}"]
        self.id = text(docker(*args, "--entrypoint", "sleep", image, "infinity")).strip()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        docker("rm", "-f", self.id, check=False)

    def exec(self, *cmd, workdir=None, check=False, timeout=None, data=None):
        args = ["exec"]
        if data is not None:
            args.append("-i")
        if workdir:
            args += ["-w", workdir]
        return docker(*args, self.id, *cmd, check=check, timeout=timeout, data=data)

    def copy_in(self, src, dest):
        docker("cp", f"{Path(src).as_posix()}/.", f"{self.id}:{dest}")
