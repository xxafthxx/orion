"""Cooperative task cancellation and ownership of worker process trees.

Only processes started for a job are terminated. User applications and the shared
Ollama service are never killed. Windows workers start suspended inside a Job Object
so even grandchildren are contained before any agent code can run.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import threading
import time
import uuid


class Cancelled(Exception):
    """A requested stop, never a provider failure or a reason to retry."""


class Interrupted(Cancelled):
    """A pause or revised brief; the owner retains the transaction for a later attempt."""


class ProcessCleanupError(RuntimeError):
    """Do not restore files while a worker might still be writing them."""


class Token:
    def __init__(self, event=None):
        self.event = event if event is not None else threading.Event()
        self.lock = threading.RLock()
        self.sealed = False
        self.reason = "cancel"

    def cancel(self):
        with self.lock:
            if self.sealed:
                return False
            self.reason = "cancel"
            self.event.set()
            return True

    def interrupt(self, reason="pause"):
        with self.lock:
            if self.sealed or (self.event.is_set() and self.reason == "cancel"):
                return False
            self.reason = reason
            self.event.set()
            return True

    def reset_interruption(self):
        """Only the owning job calls this, after all worker processes have exited."""
        with self.lock:
            if self.event.is_set() and self.reason == "cancel":
                self.check()
            self.event.clear()

    def commit(self, action):
        """The final restart handoff is atomic with respect to a stop request."""
        with self.lock:
            self.check()
            action()
            self.sealed = True

    def check(self):
        if self.event.is_set():
            if self.reason != "cancel":
                raise Interrupted(self.reason)
            raise Cancelled("Cancellation requested.")

    def wait(self, seconds):
        if self.event.wait(seconds):
            self.check()


_local = threading.local()


def current():
    return getattr(_local, "token", None)


@contextlib.contextmanager
def use(token):
    previous = current()
    _local.token = token
    try:
        yield
    finally:
        _local.token = previous


def check():
    if current():
        current().check()


def sleep(seconds):
    if current():
        current().wait(seconds)
    else:
        time.sleep(seconds)


class _Tree:
    def __init__(self, args, kwargs):
        self.job = None
        self.proc = None
        self.lock = threading.Lock()
        if os.name == "nt":
            import win32job
            self.job = win32job.CreateJobObject(None, "ORION-worker-" + uuid.uuid4().hex)
            info = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, info)
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | 0x08000000 | 0x00000004  # hidden, suspended
        else:
            kwargs["start_new_session"] = True
        try:
            self.proc = subprocess.Popen(args, **kwargs)
            if self.job is not None:
                import psutil
                win32job.AssignProcessToJobObject(self.job, self.proc._handle)
                psutil.Process(self.proc.pid).resume()
        except BaseException:
            if self.proc is not None:
                self.proc.kill()
                self.proc.wait(timeout=5)
            if self.job is not None:
                self.job.Close()
            raise

    def stop(self):
        with self.lock:
            if self.job is not None:
                import win32job
                win32job.TerminateJobObject(self.job, 1)
                deadline = time.monotonic() + 10
                while win32job.QueryInformationJobObject(
                        self.job, win32job.JobObjectBasicAccountingInformation)["ActiveProcesses"]:
                    if time.monotonic() >= deadline:
                        raise ProcessCleanupError("Worker processes did not exit; rollback was not attempted.")
                    time.sleep(0.02)
            elif os.name != "nt":
                import signal
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            self.proc.wait(timeout=10)

    def close(self):
        if self.job is not None:
            self.job.Close()
        for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass


@contextlib.contextmanager
def process(args, *, timeout=None, **kwargs):
    """Interrupt even a silent worker; reap its entire tree before returning or raising."""
    token = current()
    check()
    tree = _Tree(args, kwargs)
    finished = threading.Event()
    expired = threading.Event()
    errors = []
    deadline = time.monotonic() + timeout if timeout is not None else None

    def watch():
        while not finished.wait(0.05):
            timed_out = deadline is not None and time.monotonic() >= deadline
            if timed_out or (token and token.event.is_set()):
                if timed_out:
                    expired.set()
                try:
                    tree.stop()
                except Exception as e:
                    errors.append(e)
                return

    watcher = threading.Thread(target=watch, daemon=True, name="orion-worker-control")
    watcher.start()
    failure = None
    try:
        try:
            yield tree.proc
        except BaseException as e:
            failure = e
        finally:
            finished.set()
            watcher.join(timeout=12)
            if watcher.is_alive() or errors:
                raise ProcessCleanupError("Could not confirm worker termination; files were not rolled back.")
            tree.stop()  # also reap children left behind after the parent exits normally
    finally:
        tree.close()
    if token:
        token.check()
    if expired.is_set():
        raise TimeoutError(f"Worker exceeded its {timeout:g} second limit and was stopped.")
    if failure is not None:
        raise failure


def run(args, *, input=None, timeout=None, capture_output=False, **kwargs):
    """The cancellable subset of subprocess.run used for tests and helper commands."""
    if capture_output:
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if input is not None:
        kwargs["stdin"] = subprocess.PIPE
    with process(args, timeout=timeout, **kwargs) as proc:
        stdout, stderr = proc.communicate(input)
        return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)
