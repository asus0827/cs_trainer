"""组件 1：原始输入与微秒级事件时间轴采集器（InputManager）。"""

from __future__ import annotations
from collections import deque
from typing import Deque, Dict, List, Optional, Tuple
from src.core.clock import MonotonicClock
from src.core.models import InputEvent, KeySpan


TRACKED_KEYS = ("W", "A", "S", "D", "FIRE", "SCOPE")


class InputManager:
    """管理键鼠实时状态与微秒级按键时间轴，用于物理模拟、急停分析和瀑布图渲染。"""

    def __init__(self, clock: Optional[MonotonicClock] = None, history_sec: float = 6.0) -> None:
        self.clock = clock or MonotonicClock()
        self.history_us = int(history_sec * 1_000_000)

        self.keys_down: Dict[str, bool] = {k: False for k in TRACKED_KEYS}
        self._active_spans: Dict[str, Optional[KeySpan]] = {k: None for k in TRACKED_KEYS}
        self._spans: Dict[str, Deque[KeySpan]] = {k: deque(maxlen=256) for k in TRACKED_KEYS}
        self.events: Deque[InputEvent] = deque(maxlen=4096)

        # 开火事件标点（timestamp_us, is_accurate, speed）用于瀑布图竖线标注
        self.fire_markers: Deque[Tuple[int, bool, float]] = deque(maxlen=256)

        # 本帧累积的鼠标原始位移增量
        self._mouse_dx: float = 0.0
        self._mouse_dy: float = 0.0

    def reset(self) -> None:
        """热重置：清空所有输入历史与当前按键状态。"""
        for k in TRACKED_KEYS:
            self.keys_down[k] = False
            self._active_spans[k] = None
            self._spans[k].clear()
        self.events.clear()
        self.fire_markers.clear()
        self._mouse_dx = 0.0
        self._mouse_dy = 0.0

    def on_key(self, key: str, is_down: bool, timestamp_us: Optional[int] = None) -> None:
        """记录键盘/鼠标按键状态变化（自动去重系统按键自动连发）。"""
        k = key.upper()
        if k not in self.keys_down:
            return
        if self.keys_down[k] == is_down:
            return

        now_us = self.clock.now_us() if timestamp_us is None else int(timestamp_us)
        self.keys_down[k] = is_down

        device = "mouse_btn" if k in ("FIRE", "SCOPE") else "keyboard"
        self.events.append(InputEvent(timestamp_us=now_us, device=device, key_code=k, state=1 if is_down else 0))

        if is_down:
            span = KeySpan(key=k, start_us=now_us, end_us=None)
            self._active_spans[k] = span
            self._spans[k].append(span)
        else:
            active = self._active_spans[k]
            if active is not None and active.end_us is None:
                active.end_us = now_us
            self._active_spans[k] = None

    def on_mouse_move(self, dx: float, dy: float, timestamp_us: Optional[int] = None) -> None:
        """记录原始鼠标位移 delta。"""
        if dx == 0.0 and dy == 0.0:
            return
        now_us = self.clock.now_us() if timestamp_us is None else int(timestamp_us)
        self._mouse_dx += dx
        self._mouse_dy += dy
        self.events.append(InputEvent(timestamp_us=now_us, device="mouse_move", key_code="MOVE", state=2, dx=dx, dy=dy))

    def consume_mouse_delta(self) -> Tuple[float, float]:
        """取出并清零当前累积的鼠标位移增量。"""
        dx, dy = self._mouse_dx, self._mouse_dy
        self._mouse_dx = 0.0
        self._mouse_dy = 0.0
        return dx, dy

    def record_fire_marker(self, is_accurate: bool, speed: float, timestamp_us: Optional[int] = None) -> None:
        now_us = self.clock.now_us() if timestamp_us is None else int(timestamp_us)
        self.fire_markers.append((now_us, is_accurate, speed))

    def get_wish_axes(self) -> Tuple[float, float]:
        """
        返回期望移动方向 (right, forward)，范围 [-1, 1]。
        AD 同时按下时水平抵消为 0（对齐 CS 行为）。
        """
        right = (1.0 if self.keys_down["D"] else 0.0) - (1.0 if self.keys_down["A"] else 0.0)
        forward = (1.0 if self.keys_down["W"] else 0.0) - (1.0 if self.keys_down["S"] else 0.0)
        return right, forward

    def is_overlapping_ad(self) -> bool:
        return self.keys_down["A"] and self.keys_down["D"]

    def is_overlapping_ws(self) -> bool:
        return self.keys_down["W"] and self.keys_down["S"]

    def get_recent_spans(self, key: str, window_us: int, now_us: Optional[int] = None) -> List[Tuple[int, int]]:
        """获取指定按键在 [now_us - window_us, now_us] 窗口内的有效持续区间列表。"""
        now = self.clock.now_us() if now_us is None else now_us
        start_limit = now - window_us
        result: List[Tuple[int, int]] = []
        for sp in self._spans.get(key, ()):
            end_t = sp.end_us if sp.end_us is not None else now
            if end_t < start_limit:
                continue
            s = max(sp.start_us, start_limit)
            e = min(end_t, now)
            if e >= s:
                result.append((s, e))
        return result

    def get_pair_overlaps_and_gaps(
        self, key_a: str, key_b: str, window_us: int, now_us: Optional[int] = None
    ) -> Tuple[List[Tuple[int, int]], List[Tuple[int, int]]]:
        """
        计算一对相反方向键（如 A/D 或 W/S）在时间窗口内的：
        - overlaps: 两键同时按下的区间 [(s, e), ...]
        - gaps: 切换方向时的空窗区间 [(s, e), ...]（仅统计 1ms ~ 180ms 的换向空窗）
        """
        now = self.clock.now_us() if now_us is None else now_us
        spans_a = self.get_recent_spans(key_a, window_us, now)
        spans_b = self.get_recent_spans(key_b, window_us, now)

        overlaps: List[Tuple[int, int]] = []
        for sa, ea in spans_a:
            for sb, eb in spans_b:
                os_ = max(sa, sb)
                oe_ = min(ea, eb)
                if oe_ > os_:
                    overlaps.append((os_, oe_))

        # 合并所有 span 按起始时间排序，找相邻不同键的空窗
        tagged = [(s, e, key_a) for s, e in spans_a] + [(s, e, key_b) for s, e in spans_b]
        tagged.sort(key=lambda x: x[0])
        gaps: List[Tuple[int, int]] = []
        for i in range(len(tagged) - 1):
            s1, e1, k1 = tagged[i]
            s2, e2, k2 = tagged[i + 1]
            if k1 != k2 and s2 > e1:
                gap_us = s2 - e1
                if 2_000 <= gap_us <= 180_000:
                    gaps.append((e1, s2))

        return overlaps, gaps

    def snapshot_timeline(self, window_us: int = 3_500_000, now_us: Optional[int] = None) -> Dict[str, object]:
        """导出供复盘/瀑布图渲染的轻量化时间轴快照。"""
        now = self.clock.now_us() if now_us is None else now_us
        start_limit = now - window_us
        spans_by_key = {k: self.get_recent_spans(k, window_us, now) for k in ("W", "A", "S", "D", "FIRE")}
        ad_ov, ad_gap = self.get_pair_overlaps_and_gaps("A", "D", window_us, now)
        ws_ov, ws_gap = self.get_pair_overlaps_and_gaps("W", "S", window_us, now)
        fires = [(t, acc, spd) for (t, acc, spd) in self.fire_markers if t >= start_limit]
        return {
            "now_us": now,
            "window_us": window_us,
            "spans": spans_by_key,
            "ad_overlaps": ad_ov,
            "ad_gaps": ad_gap,
            "ws_overlaps": ws_ov,
            "ws_gaps": ws_gap,
            "fires": fires,
        }
