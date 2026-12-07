"""组件 3B：急停四态在线分析器（完美 / 重叠 Overlap / 空窗 Gap / 反滑 Over-strafe）。"""

from __future__ import annotations
import math
from typing import Dict, List, Optional, Tuple
from src.core.models import CounterStrafeEvent


OPPOSITE_KEY: Dict[str, str] = {
    "A": "D",
    "D": "A",
    "W": "S",
    "S": "W",
}


def opposite_combo(direction: str) -> Tuple[str, ...]:
    """返回指定移动方向（如 'A', 'W', 'WD'）对应的反方向按键集合。"""
    return tuple(OPPOSITE_KEY[ch] for ch in direction if ch in OPPOSITE_KEY)


def direction_axis(direction: str) -> str:
    if len(direction) > 1:
        return "DIAG"
    return "AD" if direction in ("A", "D") else "WS"


class CounterStrafeAnalyzer:
    """
    在线追踪急停动作并判定四态：
    1) 重复训练模式：由外部在信号发出时调用 begin_repeat_trial(...)，逐 tick 调用 update(...) 完成精准判定。
    2) 自由/连续模式：在玩家持续移动并执行反向换向急停时自动侦测并记录每次急停事件。
    """

    def __init__(self, accurate_threshold: float = 73.1) -> None:
        self.accurate_threshold = accurate_threshold
        self.events: List[CounterStrafeEvent] = []
        self.last_event: Optional[CounterStrafeEvent] = None

        # 重复训练单次 trial 状态
        self._trial_active: bool = False
        self._trial_dir: str = "A"
        self._trial_opp: Tuple[str, ...] = ("D",)
        self._trial_signal_us: int = 0
        self._trial_orig_vel_vec: Tuple[float, float] = (-1.0, 0.0)
        self._release_orig_us: Optional[int] = None
        self._press_opp_us: Optional[int] = None
        self._release_opp_us: Optional[int] = None
        self._enter_acc_us: Optional[int] = None
        self._stable_since_us: Optional[int] = None
        self._overshoot_peak: float = 0.0
        self._prev_orig_down: bool = True
        self._prev_opp_down: bool = False
        self._stable_hold_ms: float = 100.0
        self._require_fire: bool = False
        self._fire_us: Optional[int] = None
        self._fire_accurate: Optional[bool] = None
        self._fire_sync_ms: Optional[float] = None
        self._fire_hit: bool = False

        # 连续/自由模式自动侦测状态
        self._auto_moving_key: Optional[str] = None
        self._auto_move_start_us: int = 0
        self._auto_release_orig_us: Optional[int] = None
        self._auto_press_opp_us: Optional[int] = None
        self._auto_release_opp_us: Optional[int] = None
        self._auto_enter_acc_us: Optional[int] = None
        self._auto_opp_key: Optional[str] = None
        self._auto_orig_dir_sign: float = 0.0
        self._auto_overshoot_peak: float = 0.0
        self._auto_watching_stop: bool = False

    def reset(self) -> None:
        self.events.clear()
        self.last_event = None
        self._trial_active = False
        self._auto_moving_key = None
        self._auto_watching_stop = False

    def set_accurate_threshold(self, threshold: float) -> None:
        self.accurate_threshold = threshold

    # ------------------------------------------------------------------
    # 重复训练精准 Trial 追踪
    # ------------------------------------------------------------------
    def begin_repeat_trial(
        self,
        moving_dir: str,
        signal_us: int,
        vx: float,
        vz: float,
        stable_hold_ms: float = 100.0,
        require_fire: bool = False,
    ) -> None:
        self._trial_active = True
        self._trial_dir = moving_dir
        self._trial_opp = opposite_combo(moving_dir)
        self._trial_signal_us = signal_us
        spd = math.hypot(vx, vz)
        if spd > 1e-3:
            self._trial_orig_vel_vec = (vx / spd, vz / spd)
        else:
            self._trial_orig_vel_vec = (-1.0, 0.0)
        self._release_orig_us = None
        self._press_opp_us = None
        self._release_opp_us = None
        self._enter_acc_us = None
        self._stable_since_us = None
        self._overshoot_peak = 0.0
        self._prev_orig_down = True
        self._prev_opp_down = False
        self._stable_hold_ms = stable_hold_ms
        self._require_fire = require_fire
        self._fire_us = None
        self._fire_accurate = None
        self._fire_sync_ms = None
        self._fire_hit = False

    def record_repeat_fire(
        self,
        now_us: int,
        is_accurate: bool,
        sync_delta_ms: Optional[float],
        hit: bool = False,
    ) -> None:
        """记录重复急停遇敌信号后的首发射击状态（用于判定急停-开火同步质量）。"""
        if not self._trial_active:
            return
        if self._fire_us is None:
            self._fire_us = now_us
            self._fire_accurate = is_accurate
            self._fire_sync_ms = sync_delta_ms
            self._fire_hit = hit
        elif hit and not self._fire_hit:
            self._fire_hit = True

    def update_repeat_trial(
        self,
        keys_down: Dict[str, bool],
        vx: float,
        vz: float,
        speed: float,
        now_us: int,
    ) -> Optional[CounterStrafeEvent]:
        """在重复训练信号发出后逐 tick 更新，完成或超时时返回 CounterStrafeEvent。"""
        if not self._trial_active:
            return None

        orig_keys = tuple(self._trial_dir)
        opp_keys = self._trial_opp

        orig_any_down = any(keys_down.get(k, False) for k in orig_keys)
        opp_any_down = any(keys_down.get(k, False) for k in opp_keys)

        # 记录原键完全松开时间
        if self._release_orig_us is None and not orig_any_down:
            self._release_orig_us = now_us

        # 记录反键首次按下时间
        if self._press_opp_us is None and opp_any_down:
            self._press_opp_us = now_us

        # 记录反键松开时间
        if self._press_opp_us is not None and self._release_opp_us is None and not opp_any_down:
            self._release_opp_us = now_us

        # 计算沿原移动反方向的速度投影，用于捕捉“反按过久导致反向滑出”
        proj = vx * self._trial_orig_vel_vec[0] + vz * self._trial_orig_vel_vec[1]
        if proj < 0.0:
            rev_spd = -proj
            if rev_spd > self._overshoot_peak:
                self._overshoot_peak = rev_spd

        # 记录首次跌入精准窗口
        is_acc = speed <= self.accurate_threshold
        if is_acc and self._enter_acc_us is None and (self._release_orig_us is not None or self._press_opp_us is not None):
            self._enter_acc_us = now_us

        # 检测是否停稳（速度落入精准阈值且方向键都已松开维持一定时间，或超过 1.2s 超时结算）
        if is_acc and not orig_any_down and not opp_any_down:
            if self._stable_since_us is None:
                self._stable_since_us = now_us
        else:
            self._stable_since_us = None

        elapsed_ms = (now_us - self._trial_signal_us) / 1000.0
        if self._require_fire:
            # 科学遇敌急停+开火闭环：
            # 1) 进入精准窗并已开火 -> 立即结算（无需僵硬原地干等 100ms）
            # 2) 已开火但属滑步早枪 -> 待进入精准窗或开火后 260ms 结算，完整保留按键四态与早枪诊断
            # 3) 停稳超过 650ms 仍未开火或总超时 1400ms -> 超时结算
            fired_and_accurate = self._fire_us is not None and self._enter_acc_us is not None and bool(self._fire_accurate)
            fired_early_done = (
                self._fire_us is not None
                and not bool(self._fire_accurate)
                and (
                    (self._enter_acc_us is not None and (now_us - self._enter_acc_us) / 1000.0 >= 45.0)
                    or (now_us - self._fire_us) / 1000.0 >= 280.0
                )
            )
            no_fire_wait_done = (
                self._fire_us is None
                and self._stable_since_us is not None
                and (now_us - self._stable_since_us) / 1000.0 >= 650.0
            )
            stable_ok = fired_and_accurate or fired_early_done or no_fire_wait_done
            over_failed = self._overshoot_peak >= 95.0 and elapsed_ms > 220.0
            timed_out = elapsed_ms >= 1400.0
        else:
            stable_ok = (
                self._stable_since_us is not None
                and (now_us - self._stable_since_us) / 1000.0 >= self._stable_hold_ms
                and self._enter_acc_us is not None
            )
            # 若反向过冲严重（超过 95 u/s）或超过 1.2 秒，立刻结算本次失误
            over_failed = self._overshoot_peak >= 95.0 and elapsed_ms > 220.0
            timed_out = elapsed_ms >= 1200.0

        if stable_ok or over_failed or timed_out:
            ev = self._finalize_event(
                axis=direction_axis(self._trial_dir),
                from_dir=self._trial_dir,
                signal_us=self._trial_signal_us,
                release_orig_us=self._release_orig_us or now_us,
                press_opp_us=self._press_opp_us,
                release_opp_us=self._release_opp_us or (now_us if self._press_opp_us else None),
                enter_acc_us=self._enter_acc_us,
                overshoot_speed=self._overshoot_peak,
                now_us=now_us,
            )
            if self._require_fire:
                ev = self._apply_fire_sync_feedback(ev)
            self._trial_active = False
            self.events.append(ev)
            self.last_event = ev
            return ev
        return None

    def _apply_fire_sync_feedback(self, ev: CounterStrafeEvent) -> CounterStrafeEvent:
        """在遇敌急停开火模式下，将开火同步质量融合进急停反馈与评级。"""
        grade_order = ["S", "A", "B", "C", "F"]

        def cap_grade(cur: str, max_g: str) -> str:
            if cur not in grade_order or max_g not in grade_order:
                return cur
            return grade_order[max(grade_order.index(cur), grade_order.index(max_g))]

        if self._fire_us is None:
            ev.grade = cap_grade(ev.grade, "C")
            ev.feedback = f"{ev.feedback} · 未同步开火"
            return ev

        sync_ms = self._fire_sync_ms
        if not self._fire_accurate:
            ev.grade = cap_grade(ev.grade, "C")
            delta_txt = f"{sync_ms:+.0f}ms" if sync_ms is not None else "超速"
            ev.feedback = f"滑步早枪({delta_txt})! {ev.feedback}"
            return ev

        if self._enter_acc_us is not None:
            actual_sync = max(0.0, (self._fire_us - self._enter_acc_us) / 1000.0)
        else:
            actual_sync = max(0.0, sync_ms or 0.0)

        hit_tag = "命中" if self._fire_hit else "空枪"
        if actual_sync <= 55.0:
            ev.feedback = f"{ev.feedback} · 黄金同步+{actual_sync:.0f}ms({hit_tag})"
        elif actual_sync <= 130.0:
            ev.feedback = f"{ev.feedback} · 同步+{actual_sync:.0f}ms({hit_tag})"
        else:
            ev.grade = cap_grade(ev.grade, "B")
            ev.feedback = f"{ev.feedback} · 出枪偏慢+{actual_sync:.0f}ms({hit_tag})"
        return ev

    # ------------------------------------------------------------------
    # 连续 / 自由移动急停自动侦测（主要监测 AD 换向急停）
    # ------------------------------------------------------------------
    def update_continuous(
        self,
        keys_down: Dict[str, bool],
        vx: float,
        vz: float,
        speed: float,
        now_us: int,
    ) -> Optional[CounterStrafeEvent]:
        """在连续训练和综合实战中自动检测每一次 AD 急停与换向动作。"""
        a_down = keys_down.get("A", False)
        d_down = keys_down.get("D", False)

        # 阶段 1：检测稳定的单向横移（速度超过精准阈值的 1.35 倍）
        if not self._auto_watching_stop:
            if a_down and not d_down and vx < -self.accurate_threshold * 1.35:
                if self._auto_moving_key != "A":
                    self._auto_moving_key = "A"
                    self._auto_move_start_us = now_us
            elif d_down and not a_down and vx > self.accurate_threshold * 1.35:
                if self._auto_moving_key != "D":
                    self._auto_moving_key = "D"
                    self._auto_move_start_us = now_us
            elif self._auto_moving_key is not None:
                # 原键松开或反键提前按下（开始急停）
                orig = self._auto_moving_key
                opp = OPPOSITE_KEY[orig]
                orig_now = keys_down.get(orig, False)
                opp_now = keys_down.get(opp, False)
                if (not orig_now) or opp_now:
                    self._auto_watching_stop = True
                    self._auto_opp_key = opp
                    self._auto_orig_dir_sign = -1.0 if orig == "A" else 1.0
                    self._auto_release_orig_us = None if orig_now else now_us
                    self._auto_press_opp_us = now_us if opp_now else None
                    self._auto_release_opp_us = None
                    self._auto_enter_acc_us = None
                    self._auto_overshoot_peak = 0.0
                    self._auto_signal_us = now_us
            return None

        # 阶段 2：追踪本次急停结束
        orig = self._auto_moving_key or "A"
        opp = self._auto_opp_key or "D"
        orig_now = keys_down.get(orig, False)
        opp_now = keys_down.get(opp, False)

        if self._auto_release_orig_us is None and not orig_now:
            self._auto_release_orig_us = now_us
        if self._auto_press_opp_us is None and opp_now:
            self._auto_press_opp_us = now_us
        if self._auto_press_opp_us is not None and self._auto_release_opp_us is None and not opp_now:
            self._auto_release_opp_us = now_us

        is_acc = abs(vx) <= self.accurate_threshold
        if is_acc and self._auto_enter_acc_us is None:
            self._auto_enter_acc_us = now_us

        # 反向速度监测
        rev_vx = -vx * self._auto_orig_dir_sign
        if rev_vx > self._auto_overshoot_peak:
            self._auto_overshoot_peak = rev_vx

        elapsed_ms = (now_us - self._auto_signal_us) / 1000.0
        # 结束条件：进入精准窗并完成反键抬起，或进入反向高速移动（连续换向），或超时 450ms
        finished = (
            (self._auto_enter_acc_us is not None and not opp_now and elapsed_ms >= 60.0)
            or (rev_vx > self.accurate_threshold * 1.15 and elapsed_ms >= 90.0)
            or elapsed_ms >= 450.0
        )

        if finished:
            # 连续换向时，反方向主动加速不算“失误反滑”，只看切键重叠/空窗与进入精准窗口速度
            ev = self._finalize_event(
                axis="AD",
                from_dir=orig,
                signal_us=self._auto_signal_us,
                release_orig_us=self._auto_release_orig_us or now_us,
                press_opp_us=self._auto_press_opp_us,
                release_opp_us=self._auto_release_opp_us or (now_us if self._auto_press_opp_us else None),
                enter_acc_us=self._auto_enter_acc_us,
                overshoot_speed=0.0 if (opp_now and rev_vx > self.accurate_threshold) else self._auto_overshoot_peak,
                now_us=now_us,
                continuous_mode=True,
            )
            self._auto_watching_stop = False
            self._auto_moving_key = opp if (opp_now and rev_vx > self.accurate_threshold) else None
            self.events.append(ev)
            self.last_event = ev
            return ev
        return None

    # ------------------------------------------------------------------
    # 四态判定与评级打分
    # ------------------------------------------------------------------
    def _finalize_event(
        self,
        axis: str,
        from_dir: str,
        signal_us: int,
        release_orig_us: int,
        press_opp_us: Optional[int],
        release_opp_us: Optional[int],
        enter_acc_us: Optional[int],
        overshoot_speed: float,
        now_us: int,
        continuous_mode: bool = False,
    ) -> CounterStrafeEvent:
        reaction_ms = max(0.0, (release_orig_us - signal_us) / 1000.0)
        stop_time_ms = ((enter_acc_us - signal_us) / 1000.0) if enter_acc_us is not None else ((now_us - signal_us) / 1000.0)
        opp_str = "+".join(opposite_combo(from_dir))

        if press_opp_us is None:
            # 没按反方向键，纯自然滑停
            return CounterStrafeEvent(
                timestamp_us=now_us,
                axis=axis,
                from_dir=from_dir,
                signal_us=signal_us,
                release_orig_us=release_orig_us,
                press_opp_us=None,
                release_opp_us=None,
                enter_accurate_us=enter_acc_us,
                reaction_ms=round(reaction_ms, 1),
                switch_gap_ms=999.0,
                opp_hold_ms=0.0,
                stop_time_ms=round(stop_time_ms, 1),
                overshoot_speed=0.0,
                state="natural_stop",
                grade="C",
                feedback=f"未按反键 {opp_str}，纯滑停耗时 {stop_time_ms:.0f}ms（请迅速点按 {opp_str} 急停）",
            )

        switch_gap_ms = (press_opp_us - release_orig_us) / 1000.0
        opp_hold_ms = max(0.0, ((release_opp_us or now_us) - press_opp_us) / 1000.0)

        # 按四态模型分类
        if switch_gap_ms < -15.0:
            state = "overlap"
            ov_ms = abs(switch_gap_ms)
            grade = "B" if ov_ms <= 30.0 else ("C" if ov_ms <= 55.0 else "F")
            feedback = f"{from_dir}/{opp_str} 按键重叠 {ov_ms:.0f}ms，请更早松开 {from_dir}"
        elif switch_gap_ms > 30.0:
            state = "gap"
            grade = "B" if switch_gap_ms <= 55.0 else ("C" if switch_gap_ms <= 95.0 else "F")
            feedback = f"切键空窗 {switch_gap_ms:.0f}ms，松开 {from_dir} 后请更快按 {opp_str}"
        elif (not continuous_mode) and overshoot_speed > 32.0:
            state = "over_strafe"
            grade = "B" if overshoot_speed <= 55.0 else ("C" if overshoot_speed <= 85.0 else "F")
            feedback = f"反键 {opp_str} 按久了（{opp_hold_ms:.0f}ms），反向滑出 {overshoot_speed:.0f} u/s"
        else:
            state = "perfect"
            if abs(switch_gap_ms) <= 12.0 and overshoot_speed <= 18.0:
                grade = "S"
                feedback = f"完美急停! 切键 {switch_gap_ms:+.0f}ms · 进窗 {stop_time_ms:.0f}ms"
            else:
                grade = "A"
                feedback = f"优秀急停! 切键 {switch_gap_ms:+.0f}ms · 进窗 {stop_time_ms:.0f}ms"

        return CounterStrafeEvent(
            timestamp_us=now_us,
            axis=axis,
            from_dir=from_dir,
            signal_us=signal_us,
            release_orig_us=release_orig_us,
            press_opp_us=press_opp_us,
            release_opp_us=release_opp_us,
            enter_accurate_us=enter_acc_us,
            reaction_ms=round(reaction_ms, 1),
            switch_gap_ms=round(switch_gap_ms, 1),
            opp_hold_ms=round(opp_hold_ms, 1),
            stop_time_ms=round(stop_time_ms, 1),
            overshoot_speed=round(overshoot_speed, 1),
            state=state,
            grade=grade,
            feedback=feedback,
        )
