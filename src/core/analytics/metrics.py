"""组件 7A：瞄准干净利落度、反应速度、击杀效率、协调度与耐力衰减分析引擎（MetricsAnalyzer）。"""

from __future__ import annotations
from collections import deque
from dataclasses import dataclass, field
import math
from typing import Any, Deque, Dict, List, Optional, Tuple
from src.core.models import (
    CounterStrafeEvent,
    FlickRecord,
    ShotRecord,
    TrajectorySample,
)


@dataclass
class EnduranceSegment:
    segment_index: int
    shots: int = 0
    hits: int = 0
    cleanliness_sum: float = 0.0
    cleanliness_cnt: int = 0
    jitter_sum: float = 0.0
    jitter_cnt: int = 0

    @property
    def accuracy_pct(self) -> float:
        return (self.hits / self.shots * 100.0) if self.shots > 0 else 0.0

    @property
    def avg_cleanliness(self) -> float:
        return (self.cleanliness_sum / self.cleanliness_cnt) if self.cleanliness_cnt > 0 else 0.0

    @property
    def avg_jitter(self) -> float:
        return (self.jitter_sum / self.jitter_cnt) if self.jitter_cnt > 0 else 0.0


class MetricsAnalyzer:
    """流式采集拉枪轨迹、射击切片、跟枪状态、爆头线偏差与耐力分段数据，计算全套核心指标。"""

    def __init__(self) -> None:
        self.flicks: List[FlickRecord] = []
        self.shots: List[ShotRecord] = []

        # 当前正在追踪的拉枪轨迹缓冲区（预分配容量上限防内存增长）
        self._cur_target_id: int = -1
        self._cur_spawn_us: int = 0
        self._cur_start_yaw: float = 0.0
        self._cur_start_pitch: float = 0.0
        self._cur_target_yaw: float = 0.0
        self._cur_target_pitch: float = 0.0
        self._cur_target_ang_r: float = 1.5
        self._raw_samples: Deque[Tuple[int, float, float]] = deque(maxlen=600)

        # 爆头线追踪
        self.head_line_error_sum: float = 0.0
        self.head_line_in_band_cnt: int = 0
        self.head_line_total_cnt: int = 0

        # 动态追踪 / 准星锚定统计
        self.track_on_target_cnt: int = 0
        self.track_total_cnt: int = 0
        self.track_err_deg_sum: float = 0.0

        # AWP 假晃防骗枪统计
        self.bait_total: int = 0
        self.bait_resisted: int = 0

        # 耐力分段统计（每 30 秒一段）
        self.segment_sec: float = 30.0
        self.segments: Dict[int, EnduranceSegment] = {}
        self.fatigue_warning_active: bool = False
        self.fatigue_message: str = ""

        # 最近 2 秒用于在屏幕背景淡淡留存的实时轨迹线（干净利落度专项可视化）
        self.recent_overlay_flicks: Deque[Tuple[int, FlickRecord]] = deque(maxlen=4)

        # 多目标转火间隔统计
        self._last_kill_us: Optional[int] = None
        self.switch_times_ms: List[float] = []

        # 鼠标控制力专项指标
        self.mc_total_cnt: int = 0
        self.mc_on_target_cnt: int = 0
        self.mc_core_cnt: int = 0
        self.mc_err_sum: float = 0.0
        self.mc_vel_match_sum: float = 0.0
        self.mc_jitter_sum: float = 0.0
        self.mc_jitter_cnt: int = 0
        self._mc_prev_cam_vel: Optional[Tuple[float, float]] = None
        self._mc_last_timeline_sec: float = -1.0
        self.mc_timeline: List[Tuple[float, float, float, bool]] = []  # (elapsed_sec, err_deg, smoothness_inst, on_target)

        # 精准微调专项指标
        self.micro_distances_deg: List[float] = []
        self.micro_first_shot_attempts: int = 0
        self.micro_first_shot_hits: int = 0
        self._micro_cur_shot_used: bool = False

    def reset(self, segment_sec: float = 30.0) -> None:
        self.flicks.clear()
        self.shots.clear()
        self._cur_target_id = -1
        self._raw_samples.clear()
        self.head_line_error_sum = 0.0
        self.head_line_in_band_cnt = 0
        self.head_line_total_cnt = 0
        self.track_on_target_cnt = 0
        self.track_total_cnt = 0
        self.track_err_deg_sum = 0.0
        self.bait_total = 0
        self.bait_resisted = 0
        self.segment_sec = max(5.0, float(segment_sec))
        self.segments.clear()
        self.fatigue_warning_active = False
        self.fatigue_message = ""
        self.recent_overlay_flicks.clear()
        self._last_kill_us = None
        self.switch_times_ms.clear()
        self.mc_total_cnt = 0
        self.mc_on_target_cnt = 0
        self.mc_core_cnt = 0
        self.mc_err_sum = 0.0
        self.mc_vel_match_sum = 0.0
        self.mc_jitter_sum = 0.0
        self.mc_jitter_cnt = 0
        self._mc_prev_cam_vel = None
        self._mc_last_timeline_sec = -1.0
        self.mc_timeline.clear()
        self.micro_distances_deg.clear()
        self.micro_first_shot_attempts = 0
        self.micro_first_shot_hits = 0
        self._micro_cur_shot_used = False

    def start_flick_tracking(
        self,
        target_id: int,
        now_us: int,
        cam_yaw: float,
        cam_pitch: float,
        target_yaw: float,
        target_pitch: float,
        target_ang_radius: float,
    ) -> None:
        self._cur_target_id = target_id
        self._cur_spawn_us = now_us
        self._cur_start_yaw = cam_yaw
        self._cur_start_pitch = cam_pitch
        self._cur_target_yaw = target_yaw
        self._cur_target_pitch = target_pitch
        self._cur_target_ang_r = max(0.25, target_ang_radius)
        self._raw_samples.clear()
        self._raw_samples.append((now_us, cam_yaw, cam_pitch))

    def record_aim_sample(self, now_us: int, cam_yaw: float, cam_pitch: float) -> None:
        if self._cur_target_id < 0:
            return
        if self._raw_samples:
            last_t, ly, lp = self._raw_samples[-1]
            # 约每 4ms 采样一次，保持高分辨率又节省内存
            if now_us - last_t < 3500 and abs(cam_yaw - ly) < 1e-4 and abs(cam_pitch - lp) < 1e-4:
                return
        self._raw_samples.append((now_us, cam_yaw, cam_pitch))

    def record_head_line_sample(self, cam_pitch: float, ideal_head_pitch: float, band_deg: float = 1.2) -> None:
        err = abs(cam_pitch - ideal_head_pitch)
        self.head_line_error_sum += err
        self.head_line_total_cnt += 1
        if err <= band_deg:
            self.head_line_in_band_cnt += 1

    def record_tracking_sample(self, ang_err_deg: float, on_target: bool) -> None:
        self.track_total_cnt += 1
        self.track_err_deg_sum += ang_err_deg
        if on_target:
            self.track_on_target_cnt += 1

    def record_mouse_control_sample(
        self,
        elapsed_sec: float,
        dt: float,
        ang_err_deg: float,
        on_target: bool,
        in_core: bool,
        cam_vyaw: float,
        cam_vpitch: float,
        tgt_vyaw: float,
        tgt_vpitch: float,
    ) -> None:
        """逐物理步记录鼠标控制力：在靶、锁心、速度匹配度与手部抖动加速度。"""
        self.mc_total_cnt += 1
        self.mc_err_sum += ang_err_deg
        if on_target:
            self.mc_on_target_cnt += 1
        if in_core:
            self.mc_core_cnt += 1

        # 速度匹配度：比较准星角速度与靶标角速度的相对偏差（0~100）
        tgt_spd = math.hypot(tgt_vyaw, tgt_vpitch)
        vel_diff = math.hypot(cam_vyaw - tgt_vyaw, cam_vpitch - tgt_vpitch)
        denom = max(8.0, tgt_spd + 6.0)
        vel_match = max(0.0, min(100.0, (1.0 - vel_diff / (denom * 1.45)) * 100.0))
        self.mc_vel_match_sum += vel_match

        # 手部微颤/顿挫：测量准星角加速度跳变幅度（去除靶标平滑加速度后的高频波动）
        if self._mc_prev_cam_vel is not None and dt > 1e-4:
            dv = math.hypot(cam_vyaw - self._mc_prev_cam_vel[0], cam_vpitch - self._mc_prev_cam_vel[1])
            # 归一化为每 100ms 速度波动 (°/s)
            jitter_inst = dv * min(2.0, 0.015 / dt)
            self.mc_jitter_sum += jitter_inst
            self.mc_jitter_cnt += 1
        self._mc_prev_cam_vel = (cam_vyaw, cam_vpitch)

        # 每 0.25s 采样一次用于结算控制力曲线复盘
        if elapsed_sec - self._mc_last_timeline_sec >= 0.25:
            self._mc_last_timeline_sec = elapsed_sec
            self.mc_timeline.append((round(elapsed_sec, 2), round(ang_err_deg, 2), round(vel_match, 1), on_target))

    def mark_micro_target_spawned(self, dist_deg: float) -> None:
        self.micro_distances_deg.append(round(dist_deg, 2))
        self._micro_cur_shot_used = False

    def record_micro_shot(self, hit: bool) -> None:
        if not self._micro_cur_shot_used:
            self._micro_cur_shot_used = True
            self.micro_first_shot_attempts += 1
            if hit:
                self.micro_first_shot_hits += 1

    @property
    def current_mc_stats(self) -> Tuple[float, float, float]:
        """返回实时 (在靶率%, 核心锁心率%, 平滑度分)。"""
        if self.mc_total_cnt <= 0:
            return 0.0, 0.0, 0.0
        tot = self.mc_on_target_cnt / self.mc_total_cnt * 100.0
        core = self.mc_core_cnt / self.mc_total_cnt * 100.0
        smooth = self.mc_vel_match_sum / self.mc_total_cnt
        return tot, core, smooth

    def record_bait_result(self, resisted: bool) -> None:
        self.bait_total += 1
        if resisted:
            self.bait_resisted += 1

    def record_shot(self, shot: ShotRecord, elapsed_sec: float) -> None:
        self.shots.append(shot)
        seg_idx = int(max(0.0, elapsed_sec) // self.segment_sec)
        seg = self.segments.setdefault(seg_idx, EnduranceSegment(segment_index=seg_idx))
        seg.shots += 1
        if shot.hit:
            seg.hits += 1

    def finish_flick(
        self,
        now_us: int,
        cam_yaw: float,
        cam_pitch: float,
        hit: bool,
        headshot: bool,
        elapsed_sec: float,
        target_yaw: Optional[float] = None,
        target_pitch: Optional[float] = None,
        clean_path_threshold: float = 0.85,
        max_hesitation_ms: float = 220.0,
    ) -> Optional[FlickRecord]:
        """完成一次开火/击杀，计算瞄准干净利落度与三段反应时间。"""
        if self._cur_target_id < 0:
            return None

        self._raw_samples.append((now_us, cam_yaw, cam_pitch))
        ty = self._cur_target_yaw if target_yaw is None else target_yaw
        tp = self._cur_target_pitch if target_pitch is None else target_pitch
        sy, sp = self._cur_start_yaw, self._cur_start_pitch
        r_ang = self._cur_target_ang_r

        pts = list(self._raw_samples)
        t0 = self._cur_spawn_us

        # 1. 直线距离 & 实际路径长度
        dy_tot = ty - sy
        dp_tot = tp - sp
        l_straight = math.hypot(dy_tot, dp_tot)
        l_actual = 0.0
        speeds: List[Tuple[float, float, float, float]] = []  # (t_ms, yaw, pitch, speed_deg_s)

        for i, (ts, y, p) in enumerate(pts):
            t_ms = max(0.0, (ts - t0) / 1000.0)
            if i == 0:
                speeds.append((t_ms, y, p, 0.0))
            else:
                pts_prev = pts[i - 1]
                dt_s = max(1e-4, (ts - pts_prev[0]) / 1_000_000.0)
                seg_len = math.hypot(y - pts_prev[1], p - pts_prev[2])
                l_actual += seg_len
                speeds.append((t_ms, y, p, seg_len / dt_s))

        if l_straight < 0.25:
            path_eff = 1.0
        else:
            path_eff = min(1.0, l_straight / max(l_straight, l_actual))

        # 2. 过冲检测（沿 start->target 方向投影超出目标中心平面）
        ux = (dy_tot / l_straight) if l_straight > 1e-4 else 1.0
        uy = (dp_tot / l_straight) if l_straight > 1e-4 else 0.0
        max_proj = 0.0
        for _, y, p, _ in speeds:
            proj = (y - sy) * ux + (p - sp) * uy
            if proj > max_proj:
                max_proj = proj

        overshoot_deg = max(0.0, max_proj - l_straight)
        overshoot = l_straight >= 1.0 and overshoot_deg > max(0.35, r_ang * 0.45)

        # 3. 三段反应时间（IRT / TTT / Confirmation）与微调统计
        total_rt_ms = max(1.0, (now_us - t0) / 1000.0)
        irt_ms = total_rt_ms * 0.45
        first_move_idx = 0
        for i, (t_ms, y, p, spd) in enumerate(speeds):
            disp = math.hypot(y - sy, p - sp)
            if disp >= 0.28 or spd >= 22.0:
                irt_ms = t_ms
                first_move_idx = i
                break

        first_enter_target_ms = total_rt_ms
        near_radius = max(1.2, r_ang * 1.8)
        first_near_idx: Optional[int] = None

        for i, (t_ms, y, p, _) in enumerate(speeds):
            dist = math.hypot(y - ty, p - tp)
            if first_near_idx is None and dist <= near_radius:
                first_near_idx = i
            if dist <= r_ang * 1.15:
                first_enter_target_ms = t_ms
                break

        ttt_ms = max(0.0, first_enter_target_ms - irt_ms)
        confirm_ms = max(0.0, total_rt_ms - first_enter_target_ms)

        # 微调次数与耗时（首次进入目标邻域后的方向反转次数）
        micro_corrections = 0
        micro_time_ms = 0.0
        if first_near_idx is not None and first_near_idx < len(speeds) - 1:
            micro_time_ms = max(0.0, total_rt_ms - speeds[first_near_idx][0])
            prev_vx, prev_vy = 0.0, 0.0
            for i in range(first_near_idx + 1, len(speeds)):
                vx = speeds[i][1] - speeds[i - 1][1]
                vy = speeds[i][2] - speeds[i - 1][2]
                vmag = math.hypot(vx, vy)
                if vmag < 0.06:
                    continue
                if prev_vx != 0.0 or prev_vy != 0.0:
                    dot = vx * prev_vx + vy * prev_vy
                    if dot < -0.01:
                        micro_corrections += 1
                prev_vx, prev_vy = vx, vy

        # 4. 开火前 50ms 停顿稳定度（Stopping Jitter）
        win_start = total_rt_ms - 50.0
        tail_speeds = [spd for (t_ms, _, _, spd) in speeds if t_ms >= win_start]
        if len(tail_speeds) >= 2:
            mean_s = sum(tail_speeds) / len(tail_speeds)
            var_s = sum((x - mean_s) ** 2 for x in tail_speeds) / len(tail_speeds)
            stopping_jitter = math.sqrt(var_s)
        else:
            stopping_jitter = 0.0

        # 5. 生成带阶段标签（flick / overshoot / micro）的压缩采样轨迹用于复盘可视化
        samples: List[TrajectorySample] = []
        step = max(1, len(speeds) // 80)
        for i in range(0, len(speeds), step):
            t_ms, y, p, spd = speeds[i]
            proj = (y - sy) * ux + (p - sp) * uy
            if overshoot and proj > l_straight + r_ang * 0.35:
                phase = "overshoot"
            elif first_near_idx is not None and i >= first_near_idx:
                phase = "micro"
            else:
                phase = "flick"
            samples.append(TrajectorySample(t_ms=round(t_ms, 1), yaw=y, pitch=p, speed_deg_s=round(spd, 1), phase=phase))
        if speeds and (not samples or samples[-1].t_ms != round(speeds[-1][0], 1)):
            t_ms, y, p, spd = speeds[-1]
            samples.append(TrajectorySample(t_ms=round(t_ms, 1), yaw=y, pitch=p, speed_deg_s=round(spd, 1), phase="micro"))

        # 6. 计算综合“瞄准干净利落度”（0~100）
        path_score = max(0.0, min(100.0, (path_eff - 0.45) / 0.55 * 100.0))
        overshoot_score = max(0.0, 100.0 - overshoot_deg * 32.0) if overshoot else 100.0
        micro_score = max(0.0, 100.0 - micro_corrections * 22.0 - max(0.0, micro_time_ms - 75.0) * 0.18)
        jitter_score = max(0.0, 100.0 - max(0.0, stopping_jitter - 12.0) * 0.75)

        cleanliness = (
            0.30 * path_score
            + 0.25 * overshoot_score
            + 0.25 * micro_score
            + 0.20 * jitter_score
        )
        if not hit:
            cleanliness *= 0.65
        cleanliness = round(max(0.0, min(100.0, cleanliness)), 1)

        is_clean_kill = bool(
            hit
            and path_eff >= clean_path_threshold
            and (not overshoot or overshoot_deg <= 0.6)
            and micro_time_ms <= max_hesitation_ms
            and cleanliness >= 75.0
        )

        rec = FlickRecord(
            target_id=self._cur_target_id,
            spawn_us=t0,
            fire_us=now_us,
            hit=hit,
            headshot=headshot,
            start_yaw=sy,
            start_pitch=sp,
            target_yaw=ty,
            target_pitch=tp,
            target_ang_radius=r_ang,
            path_efficiency=round(path_eff, 4),
            overshoot=overshoot,
            overshoot_deg=round(overshoot_deg, 2),
            micro_corrections=micro_corrections,
            micro_time_ms=round(micro_time_ms, 1),
            stopping_jitter=round(stopping_jitter, 1),
            cleanliness_score=cleanliness,
            is_clean_kill=is_clean_kill,
            irt_ms=round(irt_ms, 1),
            ttt_ms=round(ttt_ms, 1),
            confirm_ms=round(confirm_ms, 1),
            total_rt_ms=round(total_rt_ms, 1),
            samples=samples,
        )
        self.flicks.append(rec)
        self.recent_overlay_flicks.append((now_us, rec))

        # 更新多目标转火间隔
        if hit:
            if self._last_kill_us is not None:
                sw = (now_us - self._last_kill_us) / 1000.0
                if 50.0 <= sw <= 3000.0:
                    self.switch_times_ms.append(round(sw, 1))
            self._last_kill_us = now_us

        # 更新耐力分段与疲劳监测
        seg_idx = int(max(0.0, elapsed_sec) // self.segment_sec)
        seg = self.segments.setdefault(seg_idx, EnduranceSegment(segment_index=seg_idx))
        seg.cleanliness_sum += cleanliness
        seg.cleanliness_cnt += 1
        seg.jitter_sum += stopping_jitter
        seg.jitter_cnt += 1
        self._check_fatigue(seg_idx)

        return rec

    def _check_fatigue(self, current_seg_idx: int, drop_threshold_pct: float = 15.0) -> None:
        if current_seg_idx < 2:
            return
        early_segs = [self.segments[i] for i in sorted(self.segments) if i < current_seg_idx and self.segments[i].cleanliness_cnt >= 3]
        cur = self.segments.get(current_seg_idx)
        if not early_segs or cur is None or cur.cleanliness_cnt < 4:
            return

        base_clean = sum(s.avg_cleanliness for s in early_segs) / len(early_segs)
        base_jitter = sum(s.avg_jitter for s in early_segs) / len(early_segs)
        if base_clean <= 10.0:
            return

        drop_pct = (base_clean - cur.avg_cleanliness) / base_clean * 100.0
        jitter_up = cur.avg_jitter > max(20.0, base_jitter * 1.35)
        if drop_pct >= drop_threshold_pct and (jitter_up or drop_pct >= drop_threshold_pct + 7.0):
            self.fatigue_warning_active = True
            self.fatigue_message = (
                f"检测到手部疲劳（干净度下降 {drop_pct:.0f}%，微颤上升），建议结束本组放松手腕，避免固化错误动作"
            )

    def summarize(
        self,
        drill_type: str,
        duration_sec: float,
        kills: int,
        cs_events: List[CounterStrafeEvent],
    ) -> Dict[str, Any]:
        """汇总四大核心指标分（0~100）及完整明细字典。"""
        shots_fired = len(self.shots)
        hits = sum(1 for s in self.shots if s.hit)
        headshots = sum(1 for s in self.shots if s.hit and s.headshot)
        acc_pct = (hits / shots_fired * 100.0) if shots_fired > 0 else 0.0
        hs_pct = (headshots / hits * 100.0) if hits > 0 else 0.0
        kpm = (kills / max(1.0, duration_sec)) * 60.0

        # 1. 干净利落度得分
        if self.flicks:
            cleanliness_score = sum(f.cleanliness_score for f in self.flicks) / len(self.flicks)
            avg_path_eff = sum(f.path_efficiency for f in self.flicks) / len(self.flicks) * 100.0
            overshoot_rate = sum(1 for f in self.flicks if f.overshoot) / len(self.flicks) * 100.0
            avg_overshoot_deg = sum(f.overshoot_deg for f in self.flicks) / len(self.flicks)
            avg_micro_cnt = sum(f.micro_corrections for f in self.flicks) / len(self.flicks)
            avg_micro_ms = sum(f.micro_time_ms for f in self.flicks) / len(self.flicks)
            clean_kill_pct = sum(1 for f in self.flicks if f.is_clean_kill) / len(self.flicks) * 100.0
            avg_irt = sum(f.irt_ms for f in self.flicks) / len(self.flicks)
            avg_ttt = sum(f.ttt_ms for f in self.flicks) / len(self.flicks)
            avg_confirm = sum(f.confirm_ms for f in self.flicks) / len(self.flicks)
            avg_rt = sum(f.total_rt_ms for f in self.flicks) / len(self.flicks)
        else:
            cleanliness_score = 0.0
            avg_path_eff = overshoot_rate = avg_overshoot_deg = avg_micro_cnt = avg_micro_ms = clean_kill_pct = 0.0
            avg_irt = avg_ttt = avg_confirm = avg_rt = 0.0

        # 鼠标控制力专项汇总指标
        mc_tot_pct = (self.mc_on_target_cnt / self.mc_total_cnt * 100.0) if self.mc_total_cnt > 0 else 0.0
        mc_core_pct = (self.mc_core_cnt / self.mc_total_cnt * 100.0) if self.mc_total_cnt > 0 else 0.0
        mc_avg_err = (self.mc_err_sum / self.mc_total_cnt) if self.mc_total_cnt > 0 else 0.0
        mc_smooth = (self.mc_vel_match_sum / self.mc_total_cnt) if self.mc_total_cnt > 0 else 0.0
        mc_jitter = (self.mc_jitter_sum / self.mc_jitter_cnt) if self.mc_jitter_cnt > 0 else 0.0
        mc_stability = max(0.0, min(100.0, 100.0 - max(0.0, mc_jitter - 1.5) * 6.5))

        avg_micro_dist = (sum(self.micro_distances_deg) / len(self.micro_distances_deg)) if self.micro_distances_deg else 0.0
        micro_first_hit_pct = (
            (self.micro_first_shot_hits / self.micro_first_shot_attempts * 100.0)
            if self.micro_first_shot_attempts > 0
            else acc_pct
        )

        # 2. 反应速度得分（对急停模式用急停反应/归零，瞄准模式用 RT，控制力模式用跟速响应）
        if drill_type == "cs_repeat" and cs_events:
            avg_rt = sum(e.reaction_ms for e in cs_events) / len(cs_events)
            reaction_score = max(0.0, min(100.0, 100.0 - max(0.0, avg_rt - 170.0) * 0.25))
        elif drill_type == "mouse_control":
            reaction_score = mc_smooth
            cleanliness_score = 0.55 * mc_smooth + 0.45 * mc_stability
        elif avg_rt > 0:
            # 260ms 以下趋近满分，850ms 以上趋近 20 分
            reaction_score = max(10.0, min(100.0, 100.0 - max(0.0, avg_rt - 260.0) * 0.13))
        else:
            reaction_score = 50.0 if shots_fired > 0 else 0.0

        # 3. 击杀效率得分
        if drill_type in ("cs_repeat", "cs_continuous"):
            if cs_events:
                good = sum(1 for e in cs_events if e.grade in ("S", "A"))
                efficiency_score = good / len(cs_events) * 100.0
            else:
                efficiency_score = 0.0
        elif drill_type in ("spray_control", "burst_8"):
            efficiency_score = min(100.0, acc_pct * 0.85 + hs_pct * 0.25)
        elif drill_type == "tracking":
            tot_pct = (self.track_on_target_cnt / self.track_total_cnt * 100.0) if self.track_total_cnt > 0 else 0.0
            efficiency_score = min(100.0, tot_pct * 0.7 + acc_pct * 0.3)
        elif drill_type == "mouse_control":
            efficiency_score = min(100.0, mc_tot_pct * 0.65 + mc_core_pct * 0.35)
        elif drill_type == "micro_adjust":
            eff_raw = kills * ((acc_pct / 100.0) ** 1.3)
            eff_per_min = eff_raw / max(1.0, duration_sec) * 60.0
            efficiency_score = max(0.0, min(100.0, eff_per_min * 1.45 * 0.65 + micro_first_hit_pct * 0.35))
        else:
            eff_raw = kills * ((acc_pct / 100.0) ** 1.35)
            # 折算到 60 秒等量 KPM 基准（60 有效击杀/分 ≈ 95 分）
            eff_per_min = eff_raw / max(1.0, duration_sec) * 60.0
            efficiency_score = max(0.0, min(100.0, eff_per_min * 1.65))

        # 4. 协调程度得分（急停四态 + 开火精准窗口 + 同步差 + 爆头线/跟枪同步）
        acc_shot_pct = (sum(1 for s in self.shots if s.is_accurate_window) / shots_fired * 100.0) if shots_fired > 0 else 100.0
        sync_vals = [s.sync_delta_ms for s in self.shots if s.sync_delta_ms is not None]
        avg_sync_ms = (sum(sync_vals) / len(sync_vals)) if sync_vals else 0.0

        cs_total = len(cs_events)
        cs_perfect_pct = (sum(1 for e in cs_events if e.state == "perfect") / cs_total * 100.0) if cs_total > 0 else 0.0
        cs_overlap_pct = (sum(1 for e in cs_events if e.state == "overlap") / cs_total * 100.0) if cs_total > 0 else 0.0
        cs_gap_pct = (sum(1 for e in cs_events if e.state == "gap") / cs_total * 100.0) if cs_total > 0 else 0.0
        cs_overstrafe_pct = (sum(1 for e in cs_events if e.state == "over_strafe") / cs_total * 100.0) if cs_total > 0 else 0.0
        cs_avg_stop_ms = (sum(e.stop_time_ms for e in cs_events) / cs_total) if cs_total > 0 else 0.0
        valid_gaps = [e.switch_gap_ms for e in cs_events if e.switch_gap_ms < 500.0]
        cs_avg_switch_ms = (sum(valid_gaps) / len(valid_gaps)) if valid_gaps else 0.0

        if drill_type in ("cs_repeat", "cs_continuous", "strafe_shoot"):
            grade_map = {"S": 100.0, "A": 86.0, "B": 68.0, "C": 48.0, "F": 20.0}
            cs_grade_score = (sum(grade_map.get(e.grade, 50.0) for e in cs_events) / cs_total) if cs_total > 0 else 0.0
            sync_penalty = min(40.0, abs(avg_sync_ms - 18.0) * 0.45) if sync_vals else 0.0
            if shots_fired > 0:
                coordination_score = max(0.0, min(100.0, cs_grade_score * 0.50 + acc_shot_pct * 0.35 + (100.0 - sync_penalty) * 0.15))
            else:
                coordination_score = cs_grade_score
            if drill_type == "cs_repeat":
                cleanliness_score = cs_grade_score
        elif drill_type == "headshot_line":
            hl_keep = (self.head_line_in_band_cnt / self.head_line_total_cnt * 100.0) if self.head_line_total_cnt > 0 else 0.0
            coordination_score = hl_keep
        elif drill_type == "tracking":
            coordination_score = (self.track_on_target_cnt / self.track_total_cnt * 100.0) if self.track_total_cnt > 0 else 0.0
        elif drill_type == "mouse_control":
            coordination_score = 0.55 * mc_tot_pct + 0.45 * mc_stability
        else:
            coordination_score = acc_shot_pct

        # 压枪分段精准度统计
        spray_seg_acc = self._compute_spray_segments()

        # 耐力留存率（后半程 / 前半程）
        endurance_retention_pct = self._compute_endurance_retention()

        # 综合总分按模块加权
        if drill_type in ("cs_repeat", "cs_continuous"):
            overall = 0.55 * coordination_score + 0.25 * reaction_score + 0.20 * efficiency_score
        elif drill_type == "cleanliness_drill":
            overall = 0.50 * cleanliness_score + 0.25 * efficiency_score + 0.15 * reaction_score + 0.10 * coordination_score
        elif drill_type == "micro_adjust":
            overall = 0.40 * cleanliness_score + 0.35 * efficiency_score + 0.15 * reaction_score + 0.10 * coordination_score
        elif drill_type == "mouse_control":
            overall = 0.35 * efficiency_score + 0.35 * cleanliness_score + 0.30 * coordination_score
        elif drill_type == "strafe_shoot":
            overall = 0.35 * coordination_score + 0.25 * efficiency_score + 0.20 * cleanliness_score + 0.20 * reaction_score
        else:
            overall = 0.30 * cleanliness_score + 0.30 * efficiency_score + 0.25 * reaction_score + 0.15 * coordination_score

        hl_avg_err = (self.head_line_error_sum / self.head_line_total_cnt) if self.head_line_total_cnt > 0 else 0.0
        hl_keep_pct = (self.head_line_in_band_cnt / self.head_line_total_cnt * 100.0) if self.head_line_total_cnt > 0 else 0.0
        tot_pct = (self.track_on_target_cnt / self.track_total_cnt * 100.0) if self.track_total_cnt > 0 else 0.0
        bait_resist_pct = (self.bait_resisted / self.bait_total * 100.0) if self.bait_total > 0 else 100.0
        avg_switch_ms = (sum(self.switch_times_ms) / len(self.switch_times_ms)) if self.switch_times_ms else 0.0

        return {
            "overall_score": round(overall, 1),
            "cleanliness_score": round(cleanliness_score, 1),
            "reaction_score": round(reaction_score, 1),
            "efficiency_score": round(efficiency_score, 1),
            "coordination_score": round(coordination_score, 1),
            "kills": kills,
            "shots_fired": shots_fired,
            "hits": hits,
            "headshots": headshots,
            "accuracy_pct": round(acc_pct, 1),
            "headshot_pct": round(hs_pct, 1),
            "avg_rt_ms": round(avg_rt, 1),
            "kpm": round(kpm, 1),
            "details": {
                "path_efficiency_pct": round(avg_path_eff, 1),
                "overshoot_rate_pct": round(overshoot_rate, 1),
                "avg_overshoot_deg": round(avg_overshoot_deg, 2),
                "avg_micro_corrections": round(avg_micro_cnt, 2),
                "avg_micro_time_ms": round(avg_micro_ms, 1),
                "clean_kill_pct": round(clean_kill_pct, 1),
                "avg_irt_ms": round(avg_irt, 1),
                "avg_ttt_ms": round(avg_ttt, 1),
                "avg_confirm_ms": round(avg_confirm, 1),
                "accurate_shot_pct": round(acc_shot_pct, 1),
                "avg_sync_delta_ms": round(avg_sync_ms, 1),
                "cs_total": cs_total,
                "cs_perfect_pct": round(cs_perfect_pct, 1),
                "cs_overlap_pct": round(cs_overlap_pct, 1),
                "cs_gap_pct": round(cs_gap_pct, 1),
                "cs_overstrafe_pct": round(cs_overstrafe_pct, 1),
                "cs_avg_stop_ms": round(cs_avg_stop_ms, 1),
                "cs_avg_switch_ms": round(cs_avg_switch_ms, 1),
                "head_line_avg_err_deg": round(hl_avg_err, 2),
                "head_line_keep_pct": round(hl_keep_pct, 1),
                "time_on_target_pct": round(mc_tot_pct if drill_type == "mouse_control" else tot_pct, 1),
                "mc_core_lock_pct": round(mc_core_pct, 1),
                "mc_smoothness_score": round(mc_smooth, 1),
                "mc_stability_score": round(mc_stability, 1),
                "mc_jitter_deg_s": round(mc_jitter, 2),
                "mc_avg_err_deg": round(mc_avg_err, 2),
                "avg_micro_dist_deg": round(avg_micro_dist, 2),
                "micro_first_hit_pct": round(micro_first_hit_pct, 1),
                "bait_total": self.bait_total,
                "bait_resist_pct": round(bait_resist_pct, 1),
                "avg_switch_ms": round(avg_switch_ms, 1),
                "spray_segments": spray_seg_acc,
                "endurance_retention_pct": round(endurance_retention_pct, 1),
                "fatigue_triggered": self.fatigue_warning_active,
                "endurance_segments": [
                    {
                        "seg": seg.segment_index + 1,
                        "acc": round(seg.accuracy_pct, 1),
                        "clean": round(seg.avg_cleanliness, 1),
                        "jitter": round(seg.avg_jitter, 1),
                    }
                    for _, seg in sorted(self.segments.items())
                ],
            },
        }

    def _compute_spray_segments(self) -> Dict[str, float]:
        buckets = {"1-8": [0, 0], "9-18": [0, 0], "19-30": [0, 0]}
        for s in self.shots:
            idx = s.shot_index_in_spray + 1
            key = "1-8" if idx <= 8 else ("9-18" if idx <= 18 else "19-30")
            buckets[key][1] += 1
            if s.hit:
                buckets[key][0] += 1
        return {k: round((v[0] / v[1] * 100.0) if v[1] > 0 else 0.0, 1) for k, v in buckets.items()}

    def _compute_endurance_retention(self) -> float:
        ordered = [seg for _, seg in sorted(self.segments.items()) if seg.cleanliness_cnt > 0 or seg.shots > 0]
        if len(ordered) < 2:
            return 100.0
        mid = len(ordered) // 2
        first_half = ordered[:mid]
        second_half = ordered[mid:]
        v1 = sum((s.avg_cleanliness if s.cleanliness_cnt > 0 else s.accuracy_pct) for s in first_half) / len(first_half)
        v2 = sum((s.avg_cleanliness if s.cleanliness_cnt > 0 else s.accuracy_pct) for s in second_half) / len(second_half)
        if v1 <= 1.0:
            return 100.0
        return max(0.0, min(120.0, v2 / v1 * 100.0))
