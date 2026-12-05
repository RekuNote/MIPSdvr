"""Short-lived, ordered viewer input; never replay keys across firmware restarts."""
from collections import deque
from dataclasses import dataclass
import queue
import threading
import time


@dataclass(frozen=True)
class Button:
    key: str
    queued_at: float
    generation: int
    repeated: bool


class RemoteInput:
    def __init__(self, max_pending=32, max_age=.5, clock=time.monotonic):
        self.max_pending, self.max_age, self.clock = max_pending, max_age, clock
        self.pending = deque()
        self.condition = threading.Condition()
        self.generation = 0

    def _expire(self):
        oldest = self.clock() - self.max_age
        while self.pending and self.pending[0].queued_at < oldest:
            self.pending.popleft()

    def put(self, key, repeated=False):
        with self.condition:
            self._expire()
            if repeated and any(button.key == key for button in self.pending):
                return False
            if len(self.pending) >= self.max_pending:
                return False
            self.pending.append(Button(key, self.clock(), self.generation, repeated))
            self.condition.notify()
            return True

    def get(self, timeout=.1):
        deadline = time.monotonic() + timeout
        with self.condition:
            while True:
                self._expire()
                if self.pending:
                    return self.pending.popleft()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise queue.Empty
                self.condition.wait(remaining)

    def current(self, button):
        with self.condition:
            return (button.generation == self.generation and
                    self.clock() - button.queued_at <= self.max_age)

    def reset(self):
        with self.condition:
            self.generation += 1
            self.pending.clear()
            self.condition.notify_all()
