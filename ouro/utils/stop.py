"""
Stopping work that is under way.

Commands run through run() so that they can be ended together with every
program they started: when they take too long, or when the user presses Ctrl+C.
Work in other threads can't be interrupted from outside, so it compares
stops() with the number it saw when it started, and ends once that has changed.

Waiting for the network can't be interrupted on Windows at all, so background()
waits in another thread and leaves this one free to notice Ctrl+C.
"""
import locale
import os
import queue
import signal
import subprocess
import threading
import time
from typing import Any, Callable, Generator, Optional

POLL = 0.2      # seconds; on Windows, Ctrl+C is only noticed between short waits

_lock = threading.Lock()
_running = set()
_stops = 0


class Stopped(BaseException):
    """
    The user stopped the request this work belongs to.

    Like KeyboardInterrupt, it is not an Exception, so error handling and
    retries along the way don't hold it up.
    """


def stops() -> int:
    """How many times work has been stopped so far."""
    return _stops


def stop_all() -> None:
    """End every running command and tell work in other threads to end."""
    global _stops
    with _lock:
        _stops += 1
        running = list(_running)
    for process in running:
        _end(process)


def _end(process: subprocess.Popen) -> None:
    """End a process and everything it started."""
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    if process.poll() is None:
        process.kill()


def _decode(data: Optional[bytes]) -> str:
    try:
        text = (data or b"").decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode(locale.getpreferredencoding(False), errors="replace")
    return text.replace("\r\n", "\n")


def run(command, timeout: float, input: Optional[bytes] = None, **options) -> subprocess.CompletedProcess:
    """
    Run a command and return its output as text.

    Without `input` it gets none, so a program that asks a question fails at once instead
    of waiting for an answer. Raises subprocess.TimeoutExpired after `timeout`
    seconds and Stopped when stop_all() ended it.
    """
    with _lock:
        started_at = _stops
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL if input is None else subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=os.name != "nt", **options,
        )
        _running.add(process)
    # Another thread collects the output. Waiting for it here with
    # communicate(timeout=...) can hang: on Windows, Python 3.10 may wait for
    # the whole command when Ctrl+C arrives just as the timeout runs out.
    output: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: output.put(process.communicate(input)), daemon=True).start()
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                out, err = output.get(timeout=POLL)
                break
            except queue.Empty:
                if _stops != started_at:
                    raise Stopped("Stopped by the user.") from None
                if time.monotonic() > deadline:
                    raise subprocess.TimeoutExpired(command, timeout) from None
        if _stops != started_at:
            raise Stopped("Stopped by the user.")
        return subprocess.CompletedProcess(command, process.returncode, _decode(out), _decode(err))
    finally:
        _end(process)
        with _lock:
            _running.discard(process)


def background(work: Callable[[], Generator]) -> Generator[Any, None, Any]:
    """
    Run a generator in another thread; yield what it yields and return what it
    returns. If this side is interrupted, the work is left to end by itself.
    """
    started_at = _stops
    items: queue.Queue = queue.Queue()
    abandoned = threading.Event()

    def target():
        try:
            generator = work()
            while not abandoned.is_set():
                try:
                    items.put(("item", next(generator)))
                except StopIteration as done:
                    items.put(("done", done.value))
                    return
            generator.close()
        except BaseException as e:
            items.put(("error", e))

    threading.Thread(target=target, daemon=True).start()
    try:
        while True:
            try:
                kind, value = items.get(timeout=POLL)
            except queue.Empty:
                if _stops != started_at:
                    raise Stopped("Stopped by the user.") from None
                continue
            if kind == "done":
                return value
            if kind == "error":
                raise value
            yield value
    finally:
        abandoned.set()


def wait_for(function: Callable[[], Any]) -> Any:
    """Call a function that waits for the network, and return its result."""
    def work():
        return function()
        yield       # makes this a generator

    try:
        next(background(work))
    except StopIteration as done:
        return done.value
