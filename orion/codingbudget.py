"""Cumulative active coding time. Pauses do not spend it; revisions cannot reset it."""
from contextlib import contextmanager
import math
import threading
import time
from . import control


class Budget:
    def __init__(self, seconds):
        self.limit = float(seconds)
        if not math.isfinite(self.limit) or not 0 < self.limit <= 43200:
            raise ValueError('Coding budget must be positive and at most 12 hours.')
        self.used = 0.0
        self.started = None
        self.expired = False
        self.generation = 0
        self.lock = threading.RLock()

    def snapshot(self):
        with self.lock:
            used = self.used + (time.monotonic()-self.started if self.started is not None else 0)
            return {'limit_seconds':self.limit,'used_seconds':round(used,2),
                    'remaining_seconds':round(max(0,self.limit-used),2),'exhausted':self.expired}

    @contextmanager
    def active(self, token):
        with self.lock:
            remaining = self.limit-self.used
            if remaining <= 0 or self.expired:
                self.expired = True
                token.cancel()
                raise control.Cancelled('Coding time budget exhausted. Start a new task explicitly to continue.')
            self.started = time.monotonic()
            self.generation += 1
            generation = self.generation
        def expire():
            with self.lock:
                if self.generation == generation and token.cancel():
                    self.expired = True
        timer = threading.Timer(remaining, expire)
        timer.daemon = True
        timer.start()
        try:
            yield
        except control.Cancelled as exc:
            if self.expired:
                raise control.Cancelled('Coding time budget exhausted; worker stop requested. Start a new task explicitly to continue.') from exc
            raise
        finally:
            with self.lock:
                self.generation += 1
                timer.cancel()
                self.used += time.monotonic()-self.started
                self.started = None
            timer.join()
