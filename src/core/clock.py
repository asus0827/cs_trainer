"""微秒级高精度单调时钟抽象，支持单元测试注入可控时钟。"""

from __future__ import annotations
import time


class MonotonicClock:
    """基于系统高精度单调计时器的微秒时钟（Windows 下对应 QueryPerformanceCounter）。"""

    def now_us(self) -> int:
        return time.perf_counter_ns() // 1000

    def now_ms(self) -> float:
        return time.perf_counter_ns() / 1_000_000.0

    def now_sec(self) -> float:
        return time.perf_counter_ns() / 1_000_000_000.0


class MockClock(MonotonicClock):
    """用于自动化单元测试的可控虚拟时钟。"""

    def __init__(self, start_us: int = 0) -> None:
        self._us = int(start_us)

    def set_us(self, us: int) -> None:
        self._us = int(us)

    def advance_us(self, delta_us: int) -> None:
        self._us += int(delta_us)

    def advance_ms(self, delta_ms: float) -> None:
        self._us += int(round(delta_ms * 1000.0))

    def advance_sec(self, delta_sec: float) -> None:
        self._us += int(round(delta_sec * 1_000_000.0))

    def now_us(self) -> int:
        return self._us

    def now_ms(self) -> float:
        return self._us / 1000.0

    def now_sec(self) -> float:
        return self._us / 1_000_000.0
