"""核心数据实体定义（对齐设计文档 7.3 节）。"""

from __future__ import annotations
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple
import re


@dataclass
class CrosshairConfig:
    """CS 风格准星配置，支持直接解析 cl_crosshair* 控制台指令。"""

    size: float = 4.0
    thickness: float = 1.5
    gap: float = -1.0
    outline: float = 1.0
    dot: bool = False
    t_style: bool = False
    dynamic: bool = True
    color_r: int = 0
    color_g: int = 255
    color_b: int = 160
    alpha: int = 240

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CrosshairConfig":
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)

    def apply_cs_console_string(self, text: str) -> int:
        """解析 CS 控制台准星参数字符串（例如 cl_crosshairsize 3; cl_crosshairgap -2 ...），返回生效参数数量。"""
        applied = 0
        pattern = re.compile(r"(cl_crosshair\w+)\s+([-+]?\d*\.?\d+)", re.IGNORECASE)
        color_presets = {
            0: (255, 50, 50),
            1: (0, 255, 100),
            2: (255, 230, 50),
            3: (60, 140, 255),
            4: (0, 240, 255),
        }
        for key, raw_val in pattern.findall(text):
            k = key.lower()
            val = float(raw_val)
            if k == "cl_crosshairsize":
                self.size = max(0.5, min(20.0, val))
                applied += 1
            elif k == "cl_crosshairthickness":
                self.thickness = max(0.5, min(6.0, val))
                applied += 1
            elif k == "cl_crosshairgap":
                self.gap = max(-10.0, min(15.0, val))
                applied += 1
            elif k == "cl_crosshair_outlinethickness":
                self.outline = max(0.0, min(3.0, val))
                applied += 1
            elif k == "cl_crosshair_drawoutline":
                if val <= 0:
                    self.outline = 0.0
                elif self.outline <= 0:
                    self.outline = 1.0
                applied += 1
            elif k == "cl_crosshairdot":
                self.dot = val >= 1.0
                applied += 1
            elif k == "cl_crosshair_t":
                self.t_style = val >= 1.0
                applied += 1
            elif k == "cl_crosshairstyle":
                self.dynamic = int(val) in (0, 2, 3, 5)
                applied += 1
            elif k == "cl_crosshaircolor":
                c = int(val)
                if c in color_presets:
                    self.color_r, self.color_g, self.color_b = color_presets[c]
                    applied += 1
            elif k == "cl_crosshaircolor_r":
                self.color_r = max(0, min(255, int(val)))
                applied += 1
            elif k == "cl_crosshaircolor_g":
                self.color_g = max(0, min(255, int(val)))
                applied += 1
            elif k == "cl_crosshaircolor_b":
                self.color_b = max(0, min(255, int(val)))
                applied += 1
            elif k == "cl_crosshairalpha":
                self.alpha = max(30, min(255, int(val)))
                applied += 1
        return applied


@dataclass
class UserProfile:
    """用户配置：灵敏度、FOV、准星、音频与 HUD 偏好。"""

    dpi: int = 800
    sensitivity: float = 1.0
    m_yaw: float = 0.022
    m_pitch: float = 0.022
    zoom_sensitivity_ratio: float = 1.0
    aspect_mode: str = "16:9"  # "16:9", "16:10", "4:3_blackbars", "4:3_stretched"
    tickrate: int = 128        # 64 或 128
    fps_cap: int = 240         # 0 表示不限制
    target_color_name: str = "cyan"  # cyan / green / magenta / red / yellow
    wall_theme: str = "grid_dark"    # grid_dark / concrete / warm_sand
    show_input_timeline: bool = True
    show_velocity_graph: bool = True
    show_strafe_hints: bool = True
    show_trajectory_overlay: bool = True
    strafe_sound_cue: bool = True
    soft_gun_sound: bool = True
    master_volume: float = 0.65
    gun_volume: float = 0.45
    hit_volume: float = 0.85
    cue_volume: float = 0.70
    countdown_sec: int = 2
    crosshair: CrosshairConfig = field(default_factory=CrosshairConfig)

    @property
    def edpi(self) -> float:
        return round(self.dpi * self.sensitivity, 1)

    @property
    def cm_per_360(self) -> float:
        counts_per_360 = 360.0 / max(1e-6, self.sensitivity * self.m_yaw)
        inches = counts_per_360 / max(1, self.dpi)
        return round(inches * 2.54, 2)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["crosshair"] = self.crosshair.to_dict()
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UserProfile":
        copy_data = dict(data)
        ch_raw = copy_data.pop("crosshair", None)
        valid = {k: v for k, v in copy_data.items() if k in cls.__dataclass_fields__}
        profile = cls(**valid)
        if isinstance(ch_raw, dict):
            profile.crosshair = CrosshairConfig.from_dict(ch_raw)
        return profile


@dataclass
class WeaponPreset:
    """武器物理与弹道预设。"""

    id: str
    name: str
    category: str
    max_speed: float
    accurate_speed_ratio: float
    fire_interval_ms: float
    magazine_size: int
    reload_time_ms: float
    recoil_reset_ms: float
    base_inaccuracy_deg: float
    move_inaccuracy_max_deg: float
    head_damage: int
    body_damage: int
    automatic: bool
    has_scope: bool = False
    scoped_max_speed: float = 100.0
    unscoped_inaccuracy_deg: float = 0.0
    scope_fov_1: float = 40.0
    scope_fov_2: float = 15.0
    recoil_pattern: List[Tuple[float, float]] = field(default_factory=list)

    @property
    def accurate_speed_threshold(self) -> float:
        return self.max_speed * self.accurate_speed_ratio

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WeaponPreset":
        pat = [(float(p[0]), float(p[1])) for p in data.get("recoil_pattern", [[0.0, 0.0]])]
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            category=str(data.get("category", "rifle")),
            max_speed=float(data["max_speed"]),
            accurate_speed_ratio=float(data.get("accurate_speed_ratio", 0.34)),
            fire_interval_ms=float(data["fire_interval_ms"]),
            magazine_size=int(data["magazine_size"]),
            reload_time_ms=float(data.get("reload_time_ms", 2400.0)),
            recoil_reset_ms=float(data.get("recoil_reset_ms", 350.0)),
            base_inaccuracy_deg=float(data.get("base_inaccuracy_deg", 0.06)),
            move_inaccuracy_max_deg=float(data.get("move_inaccuracy_max_deg", 3.5)),
            head_damage=int(data.get("head_damage", 100)),
            body_damage=int(data.get("body_damage", 30)),
            automatic=bool(data.get("automatic", True)),
            has_scope=bool(data.get("has_scope", False)),
            scoped_max_speed=float(data.get("scoped_max_speed", data["max_speed"] * 0.5)),
            unscoped_inaccuracy_deg=float(data.get("unscoped_inaccuracy_deg", 0.0)),
            scope_fov_1=float(data.get("scope_fov_1", 40.0)),
            scope_fov_2=float(data.get("scope_fov_2", 15.0)),
            recoil_pattern=pat,
        )


@dataclass
class DrillConfig:
    """单个训练项目的配置定义。"""

    id: str
    module: str       # "counter_strafe" 或 "aim"
    drill_type: str
    name: str
    short_name: str
    description: str
    weapon_id: str
    duration_sec: int
    target_reps: int = 0
    params: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DrillConfig":
        return cls(
            id=str(data["id"]),
            module=str(data["module"]),
            drill_type=str(data["drill_type"]),
            name=str(data["name"]),
            short_name=str(data.get("short_name", data["name"])),
            description=str(data.get("description", "")),
            weapon_id=str(data.get("weapon_id", "ak47")),
            duration_sec=int(data.get("duration_sec", 45)),
            target_reps=int(data.get("target_reps", 0)),
            params=dict(data.get("params", {})),
        )


@dataclass
class PlaylistItem:
    drill_id: str
    duration_sec: Optional[int] = None


@dataclass
class PlaylistConfig:
    id: str
    name: str
    description: str
    rest_between_sec: int
    items: List[PlaylistItem]

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PlaylistConfig":
        items = [
            PlaylistItem(drill_id=str(it["drill_id"]), duration_sec=it.get("duration_sec"))
            for it in data.get("items", [])
        ]
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            description=str(data.get("description", "")),
            rest_between_sec=int(data.get("rest_between_sec", 15)),
            items=items,
        )


@dataclass
class InputEvent:
    """微秒级原始输入事件。"""

    timestamp_us: int
    device: str        # "keyboard" / "mouse_btn" / "mouse_move"
    key_code: str      # "W", "A", "S", "D", "FIRE", "SCOPE", "MOVE"
    state: int         # 1=down, 0=up, 2=move
    dx: float = 0.0
    dy: float = 0.0


@dataclass
class KeySpan:
    """按键按下到松开的持续区间，用于绘制毫秒级按键时序瀑布图。"""

    key: str
    start_us: int
    end_us: Optional[int] = None


@dataclass
class VelocitySample:
    """用于实时速度曲线图的速度采样点。"""

    timestamp_us: int
    speed: float
    accurate: bool
    vx: float = 0.0
    vz: float = 0.0


@dataclass
class CounterStrafeEvent:
    """单次急停解析结果。"""

    timestamp_us: int
    axis: str                  # "AD", "WS", "DIAG"
    from_dir: str              # e.g. "A", "D", "W", "S", "WD"
    signal_us: int
    release_orig_us: int
    press_opp_us: Optional[int]
    release_opp_us: Optional[int]
    enter_accurate_us: Optional[int]
    reaction_ms: float         # signal -> release_orig
    switch_gap_ms: float       # press_opp - release_orig; 负值=重叠Overlap, 正值=空窗Gap
    opp_hold_ms: float         # 反方向键按压时长
    stop_time_ms: float        # signal -> 进入精准窗口总耗时
    overshoot_speed: float     # 反向过冲峰值速度 u/s
    state: str                 # "perfect", "overlap", "gap", "over_strafe", "natural_stop"
    grade: str                 # "S", "A", "B", "C", "F"
    feedback: str              # 中文即时纠错提示


@dataclass
class TrajectorySample:
    """单次拉枪过程的角度采样点（以当前视角相对起点/目标的角度记录）。"""

    t_ms: float
    yaw: float
    pitch: float
    speed_deg_s: float
    phase: str = "flick"       # "flick", "overshoot", "micro"


@dataclass
class FlickRecord:
    """单次目标定位与击杀的轨迹分析记录。"""

    target_id: int
    spawn_us: int
    fire_us: int
    hit: bool
    headshot: bool
    start_yaw: float
    start_pitch: float
    target_yaw: float
    target_pitch: float
    target_ang_radius: float
    path_efficiency: float     # 0.0 ~ 1.0
    overshoot: bool
    overshoot_deg: float
    micro_corrections: int
    micro_time_ms: float
    stopping_jitter: float     # 开火前 50ms 角速度波动
    cleanliness_score: float   # 0 ~ 100
    is_clean_kill: bool
    irt_ms: float              # 视觉启动延迟
    ttt_ms: float              # 到达目标耗时
    confirm_ms: float          # 确认开火耗时
    total_rt_ms: float
    samples: List[TrajectorySample] = field(default_factory=list)


@dataclass
class ShotRecord:
    """单发开火切片。"""

    timestamp_us: int
    weapon_id: str
    speed_at_shot: float
    accurate_threshold: float
    is_accurate_window: bool
    sync_delta_ms: Optional[float]  # T_fire - T_enter_accurate（负=滑步早枪，0~35ms=黄金）
    shot_index_in_spray: int
    hit: bool
    headshot: bool
    hit_offset_yaw: float = 0.0     # 相对靶心偏移角（压枪分析用）
    hit_offset_pitch: float = 0.0
    ideal_offset_yaw: float = 0.0
    ideal_offset_pitch: float = 0.0


@dataclass
class SessionSummary:
    """单局训练结算摘要（同时用于复盘界面与 SQLite 持久化）。"""

    session_id: str
    timestamp_iso: str
    drill_id: str
    drill_name: str
    module: str
    weapon_id: str
    duration_sec: float
    overall_score: float
    cleanliness_score: float
    reaction_score: float
    efficiency_score: float
    coordination_score: float
    kills: int
    shots_fired: int
    hits: int
    headshots: int
    accuracy_pct: float
    headshot_pct: float
    avg_rt_ms: float
    kpm: float
    details: Dict[str, Any] = field(default_factory=dict)
    diagnostics: List[str] = field(default_factory=list)
