"""组件 6：训练会话状态机、热重置与全项目规则调度引擎（DrillSessionController）。"""

from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
import math
import random
from typing import Any, Dict, List, Optional, Tuple
import uuid

from src.core.analytics.diagnostics import generate_diagnostics
from src.core.analytics.metrics import MetricsAnalyzer
from src.core.clock import MonotonicClock
from src.core.input.input_manager import InputManager
from src.core.models import (
    CounterStrafeEvent,
    DrillConfig,
    FlickRecord,
    PlaylistConfig,
    SessionSummary,
    ShotRecord,
    UserProfile,
    WeaponPreset,
)
from src.core.physics.counter_strafe import CounterStrafeAnalyzer, opposite_combo
from src.core.physics.movement import MovementPhysics
from src.core.weapon.weapon_system import WeaponSystem, angles_to_dir, raycast_targets
from src.game.audio import AudioEngine
from src.game.camera.fps_camera import FPSCameraController
from src.game.target.target_manager import TargetEntity, TargetManager


@dataclass
class FloatingBanner:
    text: str
    color: Tuple[int, int, int]
    created_us: int
    duration_ms: float = 1400.0


class DrillSessionController:
    """
    管理一次训练或整套训练套餐的完整生命周期：
    - 状态：IDLE / COUNTDOWN / RUNNING / PAUSED / REST / SUMMARY
    - 统一调度急停模块与瞄准 1~10 全部项目的规则、刷靶、计分与结算。
    """

    def __init__(
        self,
        weapons: Dict[str, WeaponPreset],
        drills: List[DrillConfig],
        profile: UserProfile,
        camera: FPSCameraController,
        audio: AudioEngine,
        clock: Optional[MonotonicClock] = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        self.weapons = weapons
        self.drills_by_id: Dict[str, DrillConfig] = {d.id: d for d in drills}
        self.profile = profile
        self.camera = camera
        self.audio = audio
        self.clock = clock or MonotonicClock()
        self.rng = rng or random.Random()

        self.input_mgr = InputManager(clock=self.clock)
        self.physics = MovementPhysics()
        self.cs_analyzer = CounterStrafeAnalyzer()
        self.weapon_sys = WeaponSystem(self.weapons["ak47"], rng=self.rng)
        self.targets = TargetManager(pool_size=16, rng=self.rng)
        self.metrics = MetricsAnalyzer()

        self.state: str = "IDLE"  # IDLE, COUNTDOWN, RUNNING, PAUSED, REST, SUMMARY
        self.drill: Optional[DrillConfig] = None
        self.active_playlist: Optional[PlaylistConfig] = None
        self.playlist_index: int = 0
        self.override_duration_sec: Optional[int] = None

        self.countdown_left: float = 0.0
        self._last_countdown_int: int = 0
        self.rest_left: float = 0.0
        self.elapsed_sec: float = 0.0
        self.session_duration_limit: float = 45.0
        self.kills: int = 0
        self.reps_done: int = 0
        self.banner: Optional[FloatingBanner] = None

        # 急停重复训练专用状态
        self.repeat_phase: str = "wait_move"  # "wait_move" -> "holding" -> "stop_signal" -> "cooldown"
        self.repeat_dir: str = "A"
        self.repeat_hold_target: float = 0.6
        self.repeat_hold_elapsed: float = 0.0
        self.repeat_cooldown: float = 0.0
        self.repeat_signal_active: bool = False
        self.repeat_fired_in_trial: bool = False
        self.cs_repeat_require_fire: bool = True

        # 精准微调与鼠标控制力专用状态
        self.micro_sub_mode: str = "omni"     # "omni" | "head_horizontal"
        self.mc_pattern_mode: str = "mixed"   # "mixed" | "horizontal" | "figure8" | "arc"
        self.mc_active_pattern: str = "horizontal"
        self.mc_last_cycle_idx: int = 0
        self._mc_prev_cam_angles: Optional[Tuple[float, float]] = None
        self._mc_prev_tgt_angles: Optional[Tuple[float, float]] = None
        self._mc_last_tick_audio_us: int = 0

        # 压枪 / 前八发专用状态
        self.spray_assist_level: int = 1      # 1=引导点+曲线, 2=仅落点, 3=盲压
        self.spray_round_shots: int = 0
        self.spray_round_limit: int = 30
        self.spray_round_pause: float = 0.0
        self.spray_anchor_yaw: float = 0.0
        self.spray_anchor_pitch: float = 0.0
        self.spray_trace_ideal: List[Tuple[float, float]] = []
        self.spray_trace_actual: List[Tuple[float, float]] = []

        # AWP 架枪状态
        self.awp_wait_timer: float = 1.0
        self.awp_fired_on_bait: bool = False

        # 急停综合模式：静止超时监测
        self.stationary_timer: float = 0.0
        self.stationary_warning: bool = False

        # 爆头线开关与理想高度
        self.show_head_guide: bool = True
        self.ideal_head_pitch: float = 0.0

        # 耐力模式子阶段切换
        self.endurance_sub_mode: str = "dots"
        self.endurance_last_seg: int = 0

        # 结算摘要与回放快照
        self.last_summary: Optional[SessionSummary] = None
        self.last_timeline_snapshot: Dict[str, Any] = {}
        self.last_vel_snapshot: List[Tuple[float, float, bool]] = []
        self.prev_was_accurate: bool = True

    # ------------------------------------------------------------------
    # 启动单个训练或训练套餐
    # ------------------------------------------------------------------
    def start_drill(
        self,
        drill_id: str,
        duration_override: Optional[int] = None,
        weapon_override: Optional[str] = None,
        from_playlist: bool = False,
    ) -> None:
        if not from_playlist:
            self.active_playlist = None
            self.playlist_index = 0
        drill = self.drills_by_id[drill_id]
        self.drill = drill
        self.override_duration_sec = duration_override
        self.session_duration_limit = float(duration_override or drill.duration_sec)

        wid = weapon_override or drill.weapon_id
        if wid not in self.weapons:
            wid = "ak47"
        self.weapon_sys.set_weapon(self.weapons[wid])
        self.restart_drill_fast()

    def start_playlist(self, playlist: PlaylistConfig) -> None:
        if not playlist.items:
            return
        self.active_playlist = playlist
        self.playlist_index = 0
        first = playlist.items[0]
        self.start_drill(first.drill_id, duration_override=first.duration_sec, from_playlist=True)

    def advance_playlist_next(self) -> bool:
        """推进到套餐中的下一项；如果全部完成返回 False。"""
        if self.active_playlist is None:
            return False
        self.playlist_index += 1
        if self.playlist_index >= len(self.active_playlist.items):
            self.active_playlist = None
            return False
        nxt = self.active_playlist.items[self.playlist_index]
        self.start_drill(nxt.drill_id, duration_override=nxt.duration_sec, from_playlist=True)
        return True

    def enter_playlist_rest(self) -> None:
        if self.active_playlist is None:
            return
        self.state = "REST"
        self.rest_left = float(self.active_playlist.rest_between_sec)

    def skip_rest(self) -> None:
        if self.state == "REST":
            self.advance_playlist_next()

    def pause(self) -> None:
        if self.state in ("RUNNING", "COUNTDOWN"):
            self._prev_state_before_pause = self.state
            self.state = "PAUSED"
            self.input_mgr.reset()

    def resume(self) -> None:
        if self.state == "PAUSED":
            self.state = getattr(self, "_prev_state_before_pause", "RUNNING")
            self.camera.apply_profile(self.profile)
            self.audio.apply_profile(self.profile)

    def stop_to_menu(self) -> None:
        self.state = "IDLE"
        self.active_playlist = None
        self.input_mgr.reset()
        self.targets.reset()
        self.camera.set_scope(0)

    def _resolve_spray_round_limit(self) -> int:
        """压枪每轮发数自动适配当前武器弹匣容量（解决 M4A1-S 20 发等弹匣小于 30 发时卡弹问题）。"""
        mag = max(1, self.weapon_sys.preset.magazine_size)
        if self.drill is None:
            return mag
        default_limit = 30 if self.drill.drill_type == "spray_control" else 8
        cfg_limit = int(self.drill.params.get("shots_per_round", default_limit))
        return max(1, min(cfg_limit, mag))

    def switch_weapon_in_session(self, weapon_id: str) -> None:
        if weapon_id not in self.weapons:
            return
        self.weapon_sys.set_weapon(self.weapons[weapon_id])
        self.physics.set_weapon_speed(self.weapon_sys.current_max_speed(), self.weapon_sys.preset.accurate_speed_ratio)
        self.cs_analyzer.set_accurate_threshold(self.weapon_sys.current_accurate_threshold())
        self.camera.set_scope(0)
        if self.drill and self.drill.drill_type in ("spray_control", "burst_8"):
            self.spray_round_limit = self._resolve_spray_round_limit()
            self.spray_round_shots = 0
            self.spray_round_pause = 0.0
            self.spray_trace_ideal.clear()
            self.spray_trace_actual.clear()
            self._spawn_spray_target(self.clock.now_us())
            self.push_banner(
                f"已切换 {self.weapon_sys.preset.name}（本轮 {self.spray_round_limit} 发）",
                (90, 210, 255),
                1100.0,
            )

    def cycle_spray_assist(self) -> int:
        self.spray_assist_level = (self.spray_assist_level % 3) + 1
        labels = {1: "压枪辅助：引导点 + 弹道线", 2: "压枪辅助：仅实时弹孔", 3: "压枪辅助：纯实战盲压"}
        self.push_banner(labels[self.spray_assist_level], (90, 210, 255), 1200.0)
        return self.spray_assist_level

    def toggle_head_guide(self) -> bool:
        self.show_head_guide = not self.show_head_guide
        self.push_banner("爆头参考线：开启" if self.show_head_guide else "爆头参考线：关闭（盲练）", (90, 210, 255), 1100.0)
        return self.show_head_guide

    def toggle_cs_repeat_fire_mode(self) -> bool:
        self.cs_repeat_require_fire = not self.cs_repeat_require_fire
        msg = "急停模式：遇敌急停 + 同步开火（推荐）" if self.cs_repeat_require_fire else "急停模式：纯按键节奏急停（免开火）"
        self.push_banner(msg, (90, 210, 255), 1200.0)
        return self.cs_repeat_require_fire

    def toggle_micro_sub_mode(self) -> str:
        self.micro_sub_mode = "head_horizontal" if self.micro_sub_mode == "omni" else "omni"
        msg = "微调模式：爆头线水平微调（人形靶）" if self.micro_sub_mode == "head_horizontal" else "微调模式：360° 全方向精密微调"
        self.push_banner(msg, (90, 210, 255), 1200.0)
        self._spawn_micro_target(self.clock.now_us())
        return self.micro_sub_mode

    def cycle_mouse_control_pattern(self) -> str:
        order = ("mixed", "horizontal", "figure8", "arc")
        idx = (order.index(self.mc_pattern_mode) + 1) % len(order) if self.mc_pattern_mode in order else 0
        self.mc_pattern_mode = order[idx]
        self.mc_active_pattern = "horizontal" if self.mc_pattern_mode == "mixed" else self.mc_pattern_mode
        active = self.targets.active_targets()
        if active:
            active[0].control_pattern = self.mc_active_pattern
            active[0].control_trail.clear()
        labels = {
            "mixed": "控制力轨迹：综合循环（15s 轮换）",
            "horizontal": "控制力轨迹：水平匀速折返",
            "figure8": "控制力轨迹：8 字李萨如曲线",
            "arc": "控制力轨迹：复合变速平滑弧线",
        }
        self.push_banner(labels[self.mc_pattern_mode], (90, 210, 255), 1200.0)
        return self.mc_pattern_mode

    def push_banner(self, text: str, color: Tuple[int, int, int], duration_ms: float = 1400.0) -> None:
        self.banner = FloatingBanner(text=text, color=color, created_us=self.clock.now_us(), duration_ms=duration_ms)

    # ------------------------------------------------------------------
    # R 键毫秒级热重置（< 50ms，零资源重载）
    # ------------------------------------------------------------------
    def restart_drill_fast(self) -> None:
        if self.drill is None:
            return
        now_us = self.clock.now_us()
        self.input_mgr.reset()
        self.physics.reset(0.0, 0.0)
        self.physics.set_weapon_speed(self.weapon_sys.preset.max_speed, self.weapon_sys.preset.accurate_speed_ratio)
        self.cs_analyzer.reset()
        self.cs_analyzer.set_accurate_threshold(self.weapon_sys.preset.accurate_speed_threshold)
        self.weapon_sys.reset()
        self.targets.reset()
        seg_sec = float(self.drill.params.get("segment_sec", 30.0))
        self.metrics.reset(segment_sec=seg_sec)

        self.camera.apply_profile(self.profile)
        self.camera.x, self.camera.y, self.camera.z = 0.0, 64.0, 0.0
        self.camera.reset_angles(0.0, 0.0)
        self.camera.set_scope(0)
        self.audio.apply_profile(self.profile)

        self.elapsed_sec = 0.0
        self.kills = 0
        self.reps_done = 0
        self.banner = None
        self.prev_was_accurate = True
        self.stationary_timer = 0.0
        self.stationary_warning = False
        self.spray_trace_ideal.clear()
        self.spray_trace_actual.clear()
        self.spray_round_shots = 0
        self.spray_round_pause = 0.0
        self.endurance_sub_mode = "dots"
        self.endurance_last_seg = 0
        self._mc_prev_cam_angles = None
        self._mc_prev_tgt_angles = None
        self._mc_last_tick_audio_us = 0
        self.mc_last_cycle_idx = 0

        self._setup_drill_scene(now_us)

        if self.profile.countdown_sec > 0:
            self.state = "COUNTDOWN"
            self.countdown_left = float(self.profile.countdown_sec)
            self._last_countdown_int = self.profile.countdown_sec + 1
        else:
            self.state = "RUNNING"
            self._on_running_started(now_us)

    def _setup_drill_scene(self, now_us: int) -> None:
        assert self.drill is not None
        dtp = self.drill.drill_type
        p = self.drill.params

        if dtp == "cs_repeat":
            self.cs_repeat_require_fire = bool(p.get("require_fire", True))
            self.repeat_phase = "wait_move"
            self.repeat_signal_active = False
            self._pick_next_repeat_dir()
            # 遇敌前不在场上放干扰靶，等信号瞬间于准星前方刷出遇敌目标（眼睛全程锁定准星）
            self.targets.clear_targets_only()

        elif dtp == "cs_continuous":
            dist = float(p.get("target_distance", 850.0))
            self.targets.spawn_humanoid(0.0, -dist, now_us, hp=9999, behavior="static")

        elif dtp == "static_dots":
            cnt = int(p.get("target_count", 3))
            for _ in range(cnt):
                self.targets.spawn_static_sphere(
                    distance=float(p.get("distance", 900.0)),
                    radius=float(p.get("target_radius", 22.0)),
                    yaw_span_deg=float(p.get("yaw_span_deg", 28.0)),
                    pitch_span_deg=float(p.get("pitch_span_deg", 16.0)),
                    now_us=now_us,
                )

        elif dtp == "headshot_line":
            dist = float(p.get("distance", 950.0))
            self.show_head_guide = bool(p.get("show_guide_line", True))
            self.targets.setup_headshot_line_scene(dist)
            # 理想头部高度 65u vs 眼睛 64u，计算俯仰角基准
            _, self.ideal_head_pitch = self.camera.world_point_to_angles(0.0, 65.0, -dist)
            self._spawn_headshot_target(now_us)

        elif dtp in ("spray_control", "burst_8"):
            self.spray_assist_level = int(p.get("assist_level", 1))
            self.spray_round_limit = self._resolve_spray_round_limit()
            self._spawn_spray_target(now_us)

        elif dtp == "awp_hold":
            dist = float(p.get("distance", 1150.0))
            gap = float(p.get("gap_width", 95.0))
            self.targets.setup_awp_door_gap(dist, gap)
            self.awp_wait_timer = self.rng.uniform(0.6, 1.4)
            self.awp_fired_on_bait = False

        elif dtp == "strafe_shoot":
            self.targets.setup_peek_cover_scene()
            self._spawn_strafe_shoot_target(now_us)

        elif dtp == "cleanliness_drill":
            self._spawn_cleanliness_target(now_us)

        elif dtp == "endurance":
            for _ in range(3):
                self.targets.spawn_static_sphere(
                    distance=float(p.get("distance", 950.0)),
                    radius=float(p.get("target_radius", 16.0)),
                    yaw_span_deg=26.0,
                    pitch_span_deg=14.0,
                    now_us=now_us,
                )

        elif dtp == "tracking":
            dist = float(p.get("distance", 850.0))
            self.targets.spawn_humanoid(
                x=0.0,
                z=-dist,
                now_us=now_us,
                hp=99999,
                behavior="strafe_ad",
                move_speed=float(p.get("target_speed", 220.0)),
                min_x=-260.0,
                max_x=260.0,
                strafe_min=float(p.get("strafe_change_min", 0.28)),
                strafe_max=float(p.get("strafe_change_max", 0.95)),
            )

        elif dtp == "target_switch":
            self._spawn_switch_cluster(now_us)

        elif dtp == "micro_adjust":
            self.micro_sub_mode = str(p.get("sub_mode", "omni"))
            self._spawn_micro_target(now_us)

        elif dtp == "mouse_control":
            self.mc_pattern_mode = str(p.get("pattern", "mixed"))
            self.mc_active_pattern = "horizontal" if self.mc_pattern_mode == "mixed" else self.mc_pattern_mode
            self.targets.spawn_control_orb(
                distance=float(p.get("distance", 850.0)),
                radius=float(p.get("target_radius", 16.0)),
                now_us=now_us,
                pattern=self.mc_active_pattern,
                base_speed=float(p.get("base_speed", 175.0)),
                core_ratio=float(p.get("core_ratio", 0.48)),
            )

    def _on_running_started(self, now_us: int) -> None:
        self._arm_flick_for_nearest_target(now_us)

    # ------------------------------------------------------------------
    # 各模式靶标刷新辅助
    # ------------------------------------------------------------------
    def _pick_next_repeat_dir(self) -> None:
        assert self.drill is not None
        dirs = str(self.drill.params.get("directions", "AD"))
        if dirs == "AD":
            if self.physics.x < -120.0:
                pool = ["D"]
            elif self.physics.x > 120.0:
                pool = ["A"]
            else:
                pool = ["A", "D"]
        elif dirs == "WS":
            if self.physics.z < -90.0:
                pool = ["S"]
            elif self.physics.z > 90.0:
                pool = ["W"]
            else:
                pool = ["W", "S"]
        else:
            # 四向/斜向综合：偏向把玩家带回中心区域，避免撞空气墙
            pool = ["A", "D", "W", "S", "WA", "WD", "SA", "SD"]
            filtered = []
            for d in pool:
                if "A" in d and self.physics.x < -140.0:
                    continue
                if "D" in d and self.physics.x > 140.0:
                    continue
                if "W" in d and self.physics.z < -100.0:
                    continue
                if "S" in d and self.physics.z > 100.0:
                    continue
                filtered.append(d)
            pool = filtered or ["A", "D"]

        choices = [d for d in pool if d != self.repeat_dir] or pool
        self.repeat_dir = self.rng.choice(choices)
        min_h = float(self.drill.params.get("min_hold_sec", 0.30))
        max_h = float(self.drill.params.get("max_hold_sec", 0.90))
        self.repeat_hold_target = self.rng.uniform(min_h, max_h)
        self.repeat_hold_elapsed = 0.0
        self.repeat_signal_active = False
        self.repeat_fired_in_trial = False

    def _spawn_cs_repeat_encounter(self, now_us: int) -> None:
        """急停遇敌瞬间在玩家视野前方偏小角度刷新敌方人形靶，构建真实“看到敌人->急停->开枪”闭环。"""
        self.targets.clear_targets_only()
        dist = 880.0
        # 让目标出现在当前朝向的小幅自然偏移处（±3.5°），既保持准星在中心区域，又训练微对枪
        yaw_off = self.rng.uniform(-3.5, 3.5)
        aim_yaw = self.camera.yaw + yaw_off
        tx = self.physics.x + math.tan(math.radians(aim_yaw)) * dist
        tx = max(-340.0, min(340.0, tx))
        tz = self.physics.z - dist
        self.targets.spawn_humanoid(
            x=tx,
            z=tz,
            now_us=now_us,
            hp=100,
            head_radius=7.4,
            behavior="static",
        )
        self._arm_flick_for_nearest_target(now_us)

    def _spawn_micro_target(self, now_us: int) -> None:
        assert self.drill is not None
        p = self.drill.params
        self.targets.clear_targets_only()
        tgt = self.targets.spawn_micro_target(
            cam_x=self.camera.x,
            cam_y=self.camera.y,
            cam_z=self.camera.z,
            cam_yaw=self.camera.yaw,
            cam_pitch=self.camera.pitch,
            distance=float(p.get("distance", 950.0)),
            radius=float(p.get("target_radius", 7.0)),
            min_angle_deg=float(p.get("min_angle_deg", 1.6)),
            max_angle_deg=float(p.get("max_angle_deg", 5.0)),
            now_us=now_us,
            sub_mode=self.micro_sub_mode,
        )
        if tgt is not None:
            cx, cy, cz = tgt.aim_center()
            ty, tp = self.camera.world_point_to_angles(cx, cy, cz)
            ang_dist = math.hypot(ty - self.camera.yaw, tp - self.camera.pitch)
            self.metrics.mark_micro_target_spawned(ang_dist)
            self._arm_flick_for_nearest_target(now_us)

    def _spawn_headshot_target(self, now_us: int) -> None:
        assert self.drill is not None
        p = self.drill.params
        dist = float(p.get("distance", 950.0))
        max_x = math.tan(math.radians(float(p.get("yaw_span_deg", 32.0)) * 0.5)) * dist
        x = self.rng.uniform(-max_x, max_x)
        moving = bool(p.get("moving_targets", True)) and self.rng.random() < 0.55
        self.targets.spawn_humanoid(
            x=x,
            z=-dist,
            now_us=now_us,
            hp=100,
            head_radius=6.8,
            behavior="head_patrol" if moving else "static",
            move_speed=145.0,
            min_x=-max_x,
            max_x=max_x,
        )
        self._arm_flick_for_nearest_target(now_us)

    def _spawn_spray_target(self, now_us: int) -> None:
        assert self.drill is not None
        p = self.drill.params
        dist = float(p.get("distance", 850.0))
        self.targets.clear_targets_only()
        self.weapon_sys.refill_magazine()
        self.spray_round_shots = 0

        if self.drill.drill_type == "spray_control":
            tgt = self.targets.spawn_bullseye(0.0, 65.0, -dist, radius=24.0, now_us=now_us, hp=9999)
        else:
            max_x = math.tan(math.radians(float(p.get("yaw_span_deg", 26.0)) * 0.5)) * dist
            x = self.rng.uniform(-max_x, max_x)
            tgt = self.targets.spawn_humanoid(x=x, z=-dist, now_us=now_us, hp=100, head_radius=7.0, behavior="static")

        if tgt is not None:
            cx, cy, cz = tgt.aim_center()
            self.spray_anchor_yaw, self.spray_anchor_pitch = self.camera.world_point_to_angles(cx, cy, cz)
            self._arm_flick_for_nearest_target(now_us)

    def _spawn_strafe_shoot_target(self, now_us: int) -> None:
        assert self.drill is not None
        p = self.drill.params
        dist = float(p.get("distance", 950.0))
        max_x = math.tan(math.radians(float(p.get("yaw_span_deg", 28.0)) * 0.5)) * dist
        x = self.rng.uniform(-max_x, max_x)
        self.targets.spawn_humanoid(x=x, z=-dist, now_us=now_us, hp=100, head_radius=7.0, behavior="static")
        self._arm_flick_for_nearest_target(now_us)

    def _spawn_cleanliness_target(self, now_us: int) -> None:
        assert self.drill is not None
        p = self.drill.params
        self.targets.clear_targets_only()
        self.targets.spawn_static_sphere(
            distance=float(p.get("distance", 950.0)),
            radius=float(p.get("target_radius", 14.0)),
            yaw_span_deg=float(p.get("yaw_span_deg", 28.0)),
            pitch_span_deg=float(p.get("pitch_span_deg", 14.0)),
            now_us=now_us,
        )
        self._arm_flick_for_nearest_target(now_us)

    def _spawn_switch_cluster(self, now_us: int) -> None:
        assert self.drill is not None
        p = self.drill.params
        dist = float(p.get("distance", 900.0))
        cnt = int(p.get("cluster_size", 3))
        max_x = math.tan(math.radians(float(p.get("yaw_span_deg", 32.0)) * 0.5)) * dist
        xs: List[float] = []
        for _ in range(cnt):
            cx = 0.0
            for _ in range(20):
                cand = self.rng.uniform(-max_x, max_x)
                if all(abs(cand - ox) >= 65.0 for ox in xs):
                    cx = cand
                    break
            xs.append(cx)
            self.targets.spawn_humanoid(x=cx, z=-dist, now_us=now_us, hp=100, head_radius=7.2, behavior="static")
        self._arm_flick_for_nearest_target(now_us)

    def _arm_flick_for_nearest_target(self, now_us: int) -> None:
        active = self.targets.active_targets()
        if not active:
            return
        # 选取离当前准星角距离最近的活跃靶作为下一段拉枪追踪对象
        best_t = None
        best_ang = 1e9
        best_angles = (0.0, 0.0)
        for t in active:
            cx, cy, cz = t.aim_center()
            ty, tp = self.camera.world_point_to_angles(cx, cy, cz)
            ang = math.hypot(ty - self.camera.yaw, tp - self.camera.pitch)
            if ang < best_ang:
                best_ang = ang
                best_t = t
                best_angles = (ty, tp)
        if best_t is not None:
            cx, cy, cz = best_t.aim_center()
            r_ang = self.camera.angular_radius_of(best_t.radius, cx, cy, cz)
            self.metrics.start_flick_tracking(
                target_id=best_t.target_id,
                now_us=now_us,
                cam_yaw=self.camera.yaw,
                cam_pitch=self.camera.pitch,
                target_yaw=best_angles[0],
                target_pitch=best_angles[1],
                target_ang_radius=r_ang,
            )

    # ------------------------------------------------------------------
    # 固定物理步更新（推荐 128Hz 调用）
    # ------------------------------------------------------------------
    def step_physics(self, dt: float) -> None:
        now_us = self.clock.now_us()

        if self.state == "REST":
            self.rest_left -= dt
            if self.rest_left <= 0.0:
                self.advance_playlist_next()
            return

        if self.state == "COUNTDOWN":
            self.countdown_left -= dt
            cur_int = int(math.ceil(max(0.0, self.countdown_left)))
            if cur_int < self._last_countdown_int and cur_int > 0:
                self._last_countdown_int = cur_int
                self.audio.play_countdown()
            if self.countdown_left <= 0.0:
                self.state = "RUNNING"
                self._on_running_started(now_us)
            return

        if self.state != "RUNNING" or self.drill is None:
            return

        self.elapsed_sec += dt

        # 1. 消费鼠标原始输入更新第一人称视角
        dx, dy = self.input_mgr.consume_mouse_delta()
        if dx != 0.0 or dy != 0.0:
            self.camera.apply_mouse_delta(dx, dy)
        self.metrics.record_aim_sample(now_us, self.camera.yaw, self.camera.pitch)

        # 2. 更新武器状态并同步当前武器最大移速（如 AWP 开镜移速减半）
        fire_held = self.input_mgr.keys_down["FIRE"]
        self.weapon_sys.update(dt, now_us, fire_held)
        self.camera.view_punch_yaw = self.weapon_sys.view_punch_yaw
        self.camera.view_punch_pitch = self.weapon_sys.view_punch_pitch
        self.physics.set_weapon_speed(self.weapon_sys.current_max_speed(), self.weapon_sys.preset.accurate_speed_ratio)
        self.cs_analyzer.set_accurate_threshold(self.weapon_sys.current_accurate_threshold())

        # 3. 物理移动步进（仅在允许移动的模式或所有模式皆可自由走动，但点小球/AWP默认也允许小幅急停）
        allow_move = self.drill.drill_type in (
            "cs_repeat", "cs_continuous", "strafe_shoot", "headshot_line", "awp_hold", "endurance", "tracking", "target_switch"
        )
        if allow_move:
            w_right, w_fwd = self.input_mgr.get_wish_axes()
        else:
            w_right, w_fwd = 0.0, 0.0

        spd = self.physics.step(w_right, w_fwd, self.camera.yaw, dt, now_us)
        self.camera.x, self.camera.y, self.camera.z = self.physics.x, self.physics.y, self.physics.z

        # 进入精准急停窗口微音提示（可选）
        now_acc = self.physics.is_accurate
        if now_acc and not self.prev_was_accurate and self.profile.strafe_sound_cue:
            if self.drill.drill_type in ("cs_repeat", "cs_continuous", "strafe_shoot"):
                self.audio.play_strafe_ready()
        self.prev_was_accurate = now_acc

        # 4. 靶标行为更新
        finished_targets = self.targets.update(dt)
        for t, reason in finished_targets:
            if self.drill.drill_type == "awp_hold":
                if reason == "bait_done":
                    resisted = not self.awp_fired_on_bait
                    self.metrics.record_bait_result(resisted)
                    if resisted:
                        self.push_banner("稳住防骗成功！（敌方肩探假晃）", (60, 230, 140), 1200.0)
                    else:
                        self.push_banner("被假晃骗枪了！注意确认过点再击发", (255, 110, 90), 1300.0)
                elif reason == "escaped":
                    self.push_banner("目标已穿过门缝逃脱", (245, 190, 70), 1000.0)
                self.reps_done += 1
                self.awp_wait_timer = self.rng.uniform(
                    float(self.drill.params.get("min_delay_sec", 0.7)),
                    float(self.drill.params.get("max_delay_sec", 2.3)),
                )
                self.awp_fired_on_bait = False

        # 5. 模式专属逐帧逻辑
        self._step_mode_logic(dt, now_us, spd)

        # 6. 开火逻辑
        self._handle_shooting(now_us, fire_held, spd)

        # 7. 检查训练结束条件
        target_reps = self.drill.target_reps
        reps_reached = target_reps > 0 and self.reps_done >= target_reps
        time_reached = self.elapsed_sec >= self.session_duration_limit
        if reps_reached or time_reached:
            self.finish_session()

    def _step_mode_logic(self, dt: float, now_us: int, spd: float) -> None:
        assert self.drill is not None
        dtp = self.drill.drill_type
        p = self.drill.params

        if dtp == "cs_repeat":
            self._step_cs_repeat(dt, now_us, spd)

        elif dtp in ("cs_continuous", "strafe_shoot"):
            ev = self.cs_analyzer.update_continuous(
                self.input_mgr.keys_down, self.physics.vx, self.physics.vz, spd, now_us
            )
            if ev is not None:
                color = (60, 235, 145) if ev.grade in ("S", "A") else ((255, 200, 70) if ev.grade == "B" else (255, 95, 95))
                if self.profile.show_strafe_hints:
                    self.push_banner(f"[{ev.grade}] {ev.feedback}", color, 1300.0)

            if dtp == "cs_continuous":
                # 连续横移时记录准星对基准靶心锚定误差
                active = self.targets.active_targets()
                if active:
                    cx, cy, cz = active[0].aim_center()
                    ty, tp = self.camera.world_point_to_angles(cx, cy, cz)
                    err = math.hypot(ty - self.camera.yaw, tp - self.camera.pitch)
                    self.metrics.record_tracking_sample(err, err <= 1.8)
            else:
                # 急停综合训练：检测是否持续移动，防止原地站桩
                if spd < 35.0:
                    self.stationary_timer += dt
                    self.stationary_warning = self.stationary_timer >= float(p.get("max_stationary_sec", 0.75))
                else:
                    self.stationary_timer = 0.0
                    self.stationary_warning = False

        elif dtp == "headshot_line":
            self.metrics.record_head_line_sample(self.camera.pitch, self.ideal_head_pitch, band_deg=1.25)

        elif dtp in ("spray_control", "burst_8"):
            if self.spray_round_pause > 0.0:
                self.spray_round_pause -= dt
                if self.spray_round_pause <= 0.0:
                    self._spawn_spray_target(now_us)

        elif dtp == "awp_hold":
            if not self.targets.active_targets():
                self.awp_wait_timer -= dt
                if self.awp_wait_timer <= 0.0:
                    t = self.targets.spawn_awp_runner(
                        distance=float(p.get("distance", 1150.0)),
                        gap_width=float(p.get("gap_width", 95.0)),
                        now_us=now_us,
                        bait_chance=float(p.get("bait_chance", 0.25)),
                    )
                    if t is not None and not t.is_bait:
                        self._arm_flick_for_nearest_target(now_us)

        elif dtp == "cleanliness_drill":
            # 检测限时滞留惩罚
            max_hes = float(p.get("max_hesitation_ms", 220.0)) + 260.0
            active = self.targets.active_targets()
            if active:
                tgt = active[0]
                cx, cy, cz = tgt.aim_center()
                ty, tp = self.camera.world_point_to_angles(cx, cy, cz)
                r_ang = self.camera.angular_radius_of(tgt.radius, cx, cy, cz)
                dist_ang = math.hypot(ty - self.camera.yaw, tp - self.camera.pitch)
                if dist_ang <= max(1.5, r_ang * 1.9):
                    if tgt.hesitation_start_us is None:
                        tgt.hesitation_start_us = now_us
                    elif (now_us - tgt.hesitation_start_us) / 1000.0 > max_hes:
                        self.push_banner("微调犹豫超时！请果断一镜到位", (255, 110, 90), 1100.0)
                        self.audio.play_miss()
                        self._spawn_cleanliness_target(now_us)

        elif dtp == "tracking":
            active = self.targets.active_targets()
            if active:
                tgt = active[0]
                cx, cy, cz = tgt.aim_center()
                ty, tp = self.camera.world_point_to_angles(cx, cy, cz)
                r_ang = self.camera.angular_radius_of(tgt.radius * 1.4, cx, cy, cz)
                err = math.hypot(ty - self.camera.yaw, tp - self.camera.pitch)
                self.metrics.record_tracking_sample(err, err <= r_ang)

        elif dtp == "mouse_control":
            active = self.targets.active_targets()
            if active:
                tgt = active[0]
                if self.mc_pattern_mode == "mixed":
                    cycle_order = ("horizontal", "figure8", "arc")
                    c_idx = int(self.elapsed_sec // 15.0)
                    if c_idx != self.mc_last_cycle_idx:
                        self.mc_last_cycle_idx = c_idx
                        self.mc_active_pattern = cycle_order[c_idx % len(cycle_order)]
                        tgt.control_pattern = self.mc_active_pattern
                        tgt.control_trail.clear()
                        pat_names = {"horizontal": "水平匀速折返", "figure8": "8 字李萨如曲线", "arc": "复合变速平滑弧线"}
                        self.push_banner(f"切换控制力轨迹：{pat_names[self.mc_active_pattern]}", (90, 210, 255), 1300.0)

                cx, cy, cz = tgt.aim_center()
                ty, tp = self.camera.world_point_to_angles(cx, cy, cz)
                r_ang = self.camera.angular_radius_of(tgt.radius, cx, cy, cz)
                core_r_ang = r_ang * tgt.control_core_ratio
                err = math.hypot(ty - self.camera.yaw, tp - self.camera.pitch)
                on_target = err <= r_ang
                in_core = err <= core_r_ang
                tgt.control_lock_state = 2 if in_core else (1 if on_target else 0)

                if self._mc_prev_cam_angles is not None and self._mc_prev_tgt_angles is not None and dt > 1e-4:
                    cam_vy = (self.camera.yaw - self._mc_prev_cam_angles[0]) / dt
                    cam_vp = (self.camera.pitch - self._mc_prev_cam_angles[1]) / dt
                    tgt_vy = (ty - self._mc_prev_tgt_angles[0]) / dt
                    tgt_vp = (tp - self._mc_prev_tgt_angles[1]) / dt
                    self.metrics.record_mouse_control_sample(
                        elapsed_sec=self.elapsed_sec,
                        dt=dt,
                        ang_err_deg=err,
                        on_target=on_target,
                        in_core=in_core,
                        cam_vyaw=cam_vy,
                        cam_vpitch=cam_vp,
                        tgt_vyaw=tgt_vy,
                        tgt_vpitch=tgt_vp,
                    )
                self._mc_prev_cam_angles = (self.camera.yaw, self.camera.pitch)
                self._mc_prev_tgt_angles = (ty, tp)

                # 可选触觉反馈：按住左键且准星在靶上时，每 100ms 播放柔和的锁定滴答音
                if self.input_mgr.keys_down["FIRE"] and on_target and (now_us - self._mc_last_tick_audio_us) >= 100_000:
                    self._mc_last_tick_audio_us = now_us
                    self.audio.play_hit(in_core)

        elif dtp == "endurance":
            seg = int(self.elapsed_sec // float(p.get("segment_sec", 30.0)))
            if seg != self.endurance_last_seg:
                self.endurance_last_seg = seg
                cycle = ["dots", "tracking", "dots"]
                self.endurance_sub_mode = cycle[seg % len(cycle)]
                self.targets.clear_targets_only()
                if self.endurance_sub_mode == "tracking":
                    self.targets.spawn_humanoid(0.0, -900.0, now_us, hp=99999, behavior="strafe_ad", move_speed=195.0)
                    self.push_banner(f"第 {seg + 1} 阶段：持续平滑跟枪追踪", (90, 210, 255), 1400.0)
                else:
                    for _ in range(3):
                        self.targets.spawn_static_sphere(950.0, 16.0, 26.0, 14.0, now_us)
                    self.push_banner(f"第 {seg + 1} 阶段：稳态持续点球", (90, 210, 255), 1400.0)
                self._arm_flick_for_nearest_target(now_us)

            if self.endurance_sub_mode == "tracking":
                active = self.targets.active_targets()
                if active:
                    cx, cy, cz = active[0].aim_center()
                    ty, tp = self.camera.world_point_to_angles(cx, cy, cz)
                    err = math.hypot(ty - self.camera.yaw, tp - self.camera.pitch)
                    self.metrics.record_tracking_sample(err, err <= 1.8)

    def _step_cs_repeat(self, dt: float, now_us: int, spd: float) -> None:
        assert self.drill is not None
        req_keys = tuple(self.repeat_dir)
        all_req_down = all(self.input_mgr.keys_down.get(k, False) for k in req_keys)
        opp_keys = opposite_combo(self.repeat_dir)
        any_opp_down = any(self.input_mgr.keys_down.get(k, False) for k in opp_keys)

        if self.repeat_phase == "wait_move":
            if all_req_down and not any_opp_down and spd > self.physics.accurate_threshold * 1.1:
                self.repeat_phase = "holding"
                self.repeat_hold_elapsed = 0.0

        elif self.repeat_phase == "holding":
            if not all_req_down:
                # 提前松手了，回到等待重新按住
                self.repeat_phase = "wait_move"
                self.repeat_hold_elapsed = 0.0
                return
            self.repeat_hold_elapsed += dt
            if self.repeat_hold_elapsed >= self.repeat_hold_target:
                self.repeat_phase = "stop_signal"
                self.repeat_signal_active = True
                self.repeat_fired_in_trial = False
                self.audio.play_signal()
                self._spawn_cs_repeat_encounter(now_us)
                self.cs_analyzer.begin_repeat_trial(
                    moving_dir=self.repeat_dir,
                    signal_us=now_us,
                    vx=self.physics.vx,
                    vz=self.physics.vz,
                    stable_hold_ms=float(self.drill.params.get("stable_hold_ms", 65.0)),
                    require_fire=self.cs_repeat_require_fire,
                )

        elif self.repeat_phase == "stop_signal":
            ev = self.cs_analyzer.update_repeat_trial(
                self.input_mgr.keys_down, self.physics.vx, self.physics.vz, spd, now_us
            )
            if ev is not None:
                self.repeat_signal_active = False
                self.targets.clear_targets_only()
                self.repeat_phase = "cooldown"
                self.repeat_cooldown = 0.28
                self.reps_done += 1
                color = (60, 235, 145) if ev.grade in ("S", "A") else ((255, 200, 70) if ev.grade == "B" else (255, 95, 95))
                self.push_banner(f"[{ev.grade}] {ev.feedback}", color, 1500.0)

        elif self.repeat_phase == "cooldown":
            self.repeat_cooldown -= dt
            if self.repeat_cooldown <= 0.0:
                self._pick_next_repeat_dir()
                self.repeat_phase = "wait_move"

    def _handle_shooting(self, now_us: int, fire_held: bool, spd: float) -> None:
        assert self.drill is not None
        dtp = self.drill.drill_type
        p = self.drill.params

        # 鼠标控制力模式专注连续平滑跟球，无需开枪产生弹道/后坐力干扰
        if dtp == "mouse_control":
            return

        if dtp in ("spray_control", "burst_8") and self.spray_round_pause > 0.0:
            return

        infinite_ammo = dtp not in ("spray_control", "burst_8")
        disable_recoil = dtp in ("static_dots", "cleanliness_drill", "headshot_line", "tracking", "endurance", "micro_adjust")

        fire_res = self.weapon_sys.try_fire(
            now_us=now_us,
            fire_held=fire_held,
            cam_yaw=self.camera.yaw,
            cam_pitch=self.camera.pitch,
            player_speed=spd,
            infinite_ammo=infinite_ammo,
            disable_recoil=disable_recoil,
        )
        if not fire_res.fired:
            return

        self.audio.play_gun(self.weapon_sys.preset.category)
        self.input_mgr.record_fire_marker(fire_res.is_accurate, spd, now_us)

        # 超速滑步开枪警告
        if not fire_res.is_accurate and dtp in ("strafe_shoot", "cs_continuous", "cs_repeat", "awp_hold"):
            self.audio.play_move_fire_warn()
            self.push_banner(f"滑步开火！移速 {spd:.0f} u/s > {self.physics.accurate_threshold:.0f} 阈值", (255, 85, 85), 1100.0)

        # 3D 射线命中检测
        origin = (self.camera.x, self.camera.y, self.camera.z)
        direction = angles_to_dir(fire_res.shot_yaw, fire_res.shot_pitch)
        hit_res = raycast_targets(origin, direction, self.targets.get_hit_descs())

        # 检查射线是否被门缝墙/掩体阻挡
        if hit_res.hit and self.targets.ray_blocked_by_cover(origin, direction, hit_res.distance):
            hit_res.hit = False

        # 放置 3D 弹孔（命中放靶面，脱靶投射到前方靶墙 z=-900 处）
        if hit_res.hit:
            hx, hy, hz = hit_res.hit_point
            self.targets.add_bullet_hole(hx, hy, hz, now_us, hit_target=True, headshot=hit_res.headshot)
        else:
            dx, dy, dz = direction
            if dz < -1e-4:
                wall_z = -float(p.get("distance", 900.0))
                t_wall = (wall_z - origin[2]) / dz
                if 10.0 < t_wall < 4000.0:
                    self.targets.add_bullet_hole(origin[0] + dx * t_wall, origin[1] + dy * t_wall, wall_z, now_us, False, False)

        # 记录单发 ShotRecord（压枪模式记录实际鼠标抵消曲线 vs 理想曲线）
        sync_ms = self.physics.get_sync_delta_ms(now_us)
        ideal_yaw, ideal_pitch = (-fire_res.recoil_yaw, -fire_res.recoil_pitch)
        actual_yaw = self.camera.yaw - self.spray_anchor_yaw
        actual_pitch = self.camera.pitch - self.spray_anchor_pitch

        shot_rec = ShotRecord(
            timestamp_us=now_us,
            weapon_id=self.weapon_sys.preset.id,
            speed_at_shot=round(spd, 1),
            accurate_threshold=round(self.physics.accurate_threshold, 1),
            is_accurate_window=fire_res.is_accurate,
            sync_delta_ms=round(sync_ms, 1) if sync_ms is not None else None,
            shot_index_in_spray=fire_res.shot_index,
            hit=hit_res.hit,
            headshot=hit_res.headshot,
            hit_offset_yaw=round(actual_yaw, 2),
            hit_offset_pitch=round(actual_pitch, 2),
            ideal_offset_yaw=round(ideal_yaw, 2),
            ideal_offset_pitch=round(ideal_pitch, 2),
        )
        self.metrics.record_shot(shot_rec, self.elapsed_sec)

        if dtp == "cs_repeat" and self.repeat_phase == "stop_signal":
            self.repeat_fired_in_trial = True
            self.cs_analyzer.record_repeat_fire(now_us, fire_res.is_accurate, sync_ms, hit=hit_res.hit)

        if dtp == "micro_adjust":
            self.metrics.record_micro_shot(hit_res.hit)

        if dtp in ("spray_control", "burst_8"):
            self.spray_round_shots += 1
            if self.reps_done == 0 or len(self.spray_trace_actual) < self.spray_round_limit:
                self.spray_trace_ideal.append((ideal_yaw, ideal_pitch))
                self.spray_trace_actual.append((actual_yaw, actual_pitch))

        # 处理命中与击杀结算
        if hit_res.hit:
            self.audio.play_hit(hit_res.headshot)
            tgt = self.targets.get_by_id(hit_res.target_id)
            if tgt is not None:
                tgt.hit_flash = 0.14
                dmg = self.weapon_sys.preset.head_damage if hit_res.headshot else self.weapon_sys.preset.body_damage
                if dtp in ("static_dots", "cleanliness_drill", "micro_adjust") or p.get("one_shot_kill"):
                    dmg = tgt.hp
                if dtp == "cs_repeat" and fire_res.is_accurate:
                    dmg = tgt.hp  # 急停精准命中即击倒遇敌目标
                if dtp == "headshot_line" and p.get("head_only_score") and not hit_res.headshot:
                    dmg = 25  # 打躯干提示抬高准星到爆头线
                    self.push_banner("命中躯干！请微抬准星保持爆头线", (255, 195, 70), 900.0)

                tgt.hp -= dmg
                if tgt.hp <= 0:
                    self._on_target_killed(tgt, hit_res.headshot, now_us)
        else:
            self.audio.play_miss()
            # AWP 假晃防骗枪判定：场上有 bait 目标时开空枪直接记被骗
            if dtp == "awp_hold":
                for t in self.targets.active_targets():
                    if t.is_bait:
                        self.awp_fired_on_bait = True
            # 干净利落度专项单发约束：开空枪即记 Dirty 换新靶
            if dtp == "cleanliness_drill" and p.get("one_tap_only"):
                self.metrics.finish_flick(now_us, self.camera.yaw, self.camera.pitch, False, False, self.elapsed_sec)
                self.push_banner("空枪！单发模式已切下一目标", (255, 100, 100), 900.0)
                self._spawn_cleanliness_target(now_us)

        # 压枪/前八发单轮发射数达到上限或当前武器弹匣打空 -> 切下一轮（彻底避免 M4A1-S 20 发等卡死，并防止第 8 发击杀重复计数）
        if (
            dtp in ("spray_control", "burst_8")
            and self.spray_round_pause <= 0.0
            and (self.spray_round_shots >= self.spray_round_limit or self.weapon_sys.ammo <= 0)
        ):
            self.reps_done += 1
            self.spray_round_pause = 0.65
            self.push_banner(
                f"第 {self.reps_done} 轮压枪完成 ({self.spray_round_shots}/{self.spray_round_limit} 发)，准备下一轮...",
                (90, 210, 255),
                650.0,
            )

    def _on_target_killed(self, tgt: TargetEntity, headshot: bool, now_us: int) -> None:
        assert self.drill is not None
        dtp = self.drill.drill_type
        p = self.drill.params

        cx, cy, cz = tgt.aim_center()
        ty, tp = self.camera.world_point_to_angles(cx, cy, cz)
        flick = self.metrics.finish_flick(
            now_us=now_us,
            cam_yaw=self.camera.yaw,
            cam_pitch=self.camera.pitch,
            hit=True,
            headshot=headshot,
            elapsed_sec=self.elapsed_sec,
            target_yaw=ty,
            target_pitch=tp,
            clean_path_threshold=float(p.get("clean_path_threshold", 0.85)),
            max_hesitation_ms=float(p.get("max_hesitation_ms", 220.0)),
        )

        tgt.active = False
        self.kills += 1

        if dtp == "cleanliness_drill" and flick is not None:
            if flick.is_clean_kill:
                self.push_banner(
                    f"CLEAN! 干净度 {flick.cleanliness_score:.0f} · 路径 {flick.path_efficiency*100:.0f}%",
                    (60, 235, 150),
                    1100.0,
                )
            else:
                reason = "甩过头" if flick.overshoot else ("路径弯曲" if flick.path_efficiency < 0.85 else "微调冗余")
                self.push_banner(
                    f"DIRTY ({reason}) · 干净度 {flick.cleanliness_score:.0f}",
                    (255, 165, 65),
                    1100.0,
                )
            self._spawn_cleanliness_target(now_us)

        elif dtp == "static_dots" or (dtp == "endurance" and self.endurance_sub_mode == "dots"):
            self.targets.spawn_static_sphere(
                distance=float(p.get("distance", 900.0)),
                radius=float(p.get("target_radius", 22.0)),
                yaw_span_deg=float(p.get("yaw_span_deg", 28.0)),
                pitch_span_deg=float(p.get("pitch_span_deg", 16.0)),
                now_us=now_us,
            )
            self._arm_flick_for_nearest_target(now_us)

        elif dtp == "headshot_line":
            self._spawn_headshot_target(now_us)

        elif dtp == "burst_8":
            self.reps_done += 1
            self.spray_round_pause = 0.45
            self.push_banner(f"前 {self.spray_round_shots} 发速杀成功！", (60, 235, 150), 700.0)

        elif dtp == "awp_hold":
            self.reps_done += 1
            self.awp_wait_timer = self.rng.uniform(
                float(p.get("min_delay_sec", 0.7)),
                float(p.get("max_delay_sec", 2.3)),
            )
            rt_txt = f"{flick.total_rt_ms:.0f}ms" if flick else ""
            self.push_banner(f"精准狙杀! 反应 {rt_txt}", (60, 235, 150), 1000.0)

        elif dtp == "strafe_shoot":
            self._spawn_strafe_shoot_target(now_us)

        elif dtp == "target_switch":
            if not self.targets.active_targets():
                self._spawn_switch_cluster(now_us)
            else:
                self._arm_flick_for_nearest_target(now_us)

        elif dtp == "micro_adjust":
            if flick is not None:
                last_dist = self.metrics.micro_distances_deg[-1] if self.metrics.micro_distances_deg else 0.0
                if flick.overshoot:
                    self.push_banner(
                        f"微调过冲 {flick.overshoot_deg:.2f}° · {flick.total_rt_ms:.0f}ms（请轻推稳停）",
                        (255, 175, 70),
                        900.0,
                    )
                elif flick.is_clean_kill:
                    self.push_banner(
                        f"干净微调! {last_dist:.1f}° · {flick.total_rt_ms:.0f}ms",
                        (60, 235, 150),
                        850.0,
                    )
            self._spawn_micro_target(now_us)

    # ------------------------------------------------------------------
    # 结束会话并生成复盘 SessionSummary
    # ------------------------------------------------------------------
    def finish_session(self) -> SessionSummary:
        assert self.drill is not None
        self.state = "SUMMARY"
        self.camera.set_scope(0)
        now_us = self.clock.now_us()

        self.last_timeline_snapshot = self.input_mgr.snapshot_timeline(window_us=4_000_000, now_us=now_us)
        self.last_vel_snapshot = [
            ((s.timestamp_us - now_us) / 1000.0, s.speed, s.accurate) for s in self.physics.velocity_history
        ]

        dur = max(1.0, self.elapsed_sec)
        stats = self.metrics.summarize(self.drill.drill_type, dur, self.kills, self.cs_analyzer.events)
        diags = generate_diagnostics(self.drill.drill_type, stats)

        summary = SessionSummary(
            session_id=str(uuid.uuid4())[:12],
            timestamp_iso=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            drill_id=self.drill.id,
            drill_name=self.drill.name,
            module=self.drill.module,
            weapon_id=self.weapon_sys.preset.id,
            duration_sec=round(dur, 1),
            overall_score=stats["overall_score"],
            cleanliness_score=stats["cleanliness_score"],
            reaction_score=stats["reaction_score"],
            efficiency_score=stats["efficiency_score"],
            coordination_score=stats["coordination_score"],
            kills=stats["kills"],
            shots_fired=stats["shots_fired"],
            hits=stats["hits"],
            headshots=stats["headshots"],
            accuracy_pct=stats["accuracy_pct"],
            headshot_pct=stats["headshot_pct"],
            avg_rt_ms=stats["avg_rt_ms"],
            kpm=stats["kpm"],
            details=stats["details"],
            diagnostics=diags,
        )
        self.last_summary = summary
        self.input_mgr.reset()
        return summary
