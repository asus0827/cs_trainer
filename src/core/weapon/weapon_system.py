"""组件 4：武器弹道、移动扩散与 3D Hitscan 射线检测系统（WeaponSystem）。"""

from __future__ import annotations
from dataclasses import dataclass
import math
import random
from typing import List, Optional, Tuple
from src.core.models import WeaponPreset


@dataclass
class HitTargetDesc:
    """供射线检测使用的通用靶标几何描述（零渲染依赖）。"""

    target_id: int
    shape: str                  # "sphere" 或 "humanoid"
    x: float
    y: float                    # sphere: 球心 y；humanoid: 脚底 y
    z: float
    radius: float               # sphere: 半径；humanoid: 头部半径
    head_y_offset: float = 65.0 # humanoid 头部中心相对脚底高度（CS 人物站姿约 65u，蹲姿 48u）
    body_half_w: float = 13.5   # humanoid 躯干半宽
    body_height: float = 56.0   # humanoid 躯干高度
    active: bool = True


@dataclass
class RayHitResult:
    hit: bool
    target_id: int = -1
    headshot: bool = False
    distance: float = 1e9
    hit_point: Tuple[float, float, float] = (0.0, 0.0, 0.0)


@dataclass
class FireResult:
    fired: bool
    shot_index: int = 0
    shot_yaw: float = 0.0
    shot_pitch: float = 0.0
    recoil_yaw: float = 0.0
    recoil_pitch: float = 0.0
    spread_deg: float = 0.0
    is_accurate: bool = True
    ammo_left: int = 0


def angles_to_dir(yaw_deg: float, pitch_deg: float) -> Tuple[float, float, float]:
    """将视角 (yaw, pitch) 转为单位方向向量（yaw=0 朝向 -Z，+X 向右，+Y 向上）。"""
    yr = math.radians(yaw_deg)
    pr = math.radians(pitch_deg)
    cp = math.cos(pr)
    dx = math.sin(yr) * cp
    dy = math.sin(pr)
    dz = -math.cos(yr) * cp
    return dx, dy, dz


def ray_intersect_sphere(
    ox: float, oy: float, oz: float,
    dx: float, dy: float, dz: float,
    cx: float, cy: float, cz: float,
    radius: float,
) -> Optional[float]:
    """射线与球体求交，返回最近正距离 t；未相交返回 None。"""
    lx = ox - cx
    ly = oy - cy
    lz = oz - cz
    b = lx * dx + ly * dy + lz * dz
    c = lx * lx + ly * ly + lz * lz - radius * radius
    disc = b * b - c
    if disc < 0.0:
        return None
    sqrt_d = math.sqrt(disc)
    t1 = -b - sqrt_d
    if t1 > 1e-3:
        return t1
    t2 = -b + sqrt_d
    if t2 > 1e-3:
        return t2
    return None


def ray_intersect_aabb(
    ox: float, oy: float, oz: float,
    dx: float, dy: float, dz: float,
    min_x: float, min_y: float, min_z: float,
    max_x: float, max_y: float, max_z: float,
) -> Optional[float]:
    """射线与轴对齐包围盒（AABB）求交（Slab 算法）。"""
    tmin = -1e9
    tmax = 1e9
    for o, d, mn, mx in (
        (ox, dx, min_x, max_x),
        (oy, dy, min_y, max_y),
        (oz, dz, min_z, max_z),
    ):
        if abs(d) < 1e-8:
            if o < mn or o > mx:
                return None
        else:
            inv_d = 1.0 / d
            t1 = (mn - o) * inv_d
            t2 = (mx - o) * inv_d
            if t1 > t2:
                t1, t2 = t2, t1
            if t1 > tmin:
                tmin = t1
            if t2 < tmax:
                tmax = t2
            if tmin > tmax:
                return None
    if tmax < 1e-3:
        return None
    return tmin if tmin > 1e-3 else tmax


def raycast_targets(
    origin: Tuple[float, float, float],
    direction: Tuple[float, float, float],
    targets: List[HitTargetDesc],
) -> RayHitResult:
    """对所有活跃靶标执行 3D 精确射线求交（优先判头，取最近命中点）。"""
    ox, oy, oz = origin
    dx, dy, dz = direction
    best = RayHitResult(hit=False)

    for tgt in targets:
        if not tgt.active:
            continue
        if tgt.shape == "sphere":
            t = ray_intersect_sphere(ox, oy, oz, dx, dy, dz, tgt.x, tgt.y, tgt.z, tgt.radius)
            if t is not None and t < best.distance:
                best = RayHitResult(
                    hit=True,
                    target_id=tgt.target_id,
                    headshot=True,
                    distance=t,
                    hit_point=(ox + dx * t, oy + dy * t, oz + dz * t),
                )
        else:
            # 人形靶：头部球体 + 躯干 AABB，头部略优先避免边缘被胸口遮挡
            head_y = tgt.y + tgt.head_y_offset
            t_head = ray_intersect_sphere(ox, oy, oz, dx, dy, dz, tgt.x, head_y, tgt.z, tgt.radius)
            if t_head is not None and t_head < best.distance:
                best = RayHitResult(
                    hit=True,
                    target_id=tgt.target_id,
                    headshot=True,
                    distance=t_head,
                    hit_point=(ox + dx * t_head, oy + dy * t_head, oz + dz * t_head),
                )
                continue

            t_body = ray_intersect_aabb(
                ox, oy, oz, dx, dy, dz,
                tgt.x - tgt.body_half_w, tgt.y, tgt.z - 10.0,
                tgt.x + tgt.body_half_w, tgt.y + tgt.body_height, tgt.z + 10.0,
            )
            if t_body is not None and t_body < best.distance:
                best = RayHitResult(
                    hit=True,
                    target_id=tgt.target_id,
                    headshot=False,
                    distance=t_body,
                    hit_point=(ox + dx * t_body, oy + dy * t_body, oz + dz * t_body),
                )
    return best


class WeaponSystem:
    """管理当前武器状态、30 发弹道、后坐力自然恢复、开镜状态与扩散计算。"""

    def __init__(self, preset: WeaponPreset, rng: Optional[random.Random] = None) -> None:
        self.preset = preset
        self.rng = rng or random.Random()
        self.ammo: int = preset.magazine_size
        self.shots_in_spray: float = 0.0
        self.last_fire_us: int = -10_000_000
        self.scope_level: int = 0          # 0=未开镜, 1=单倍镜, 2=双倍镜
        self.view_punch_yaw: float = 0.0
        self.view_punch_pitch: float = 0.0
        self._trigger_released: bool = True

    def set_weapon(self, preset: WeaponPreset) -> None:
        self.preset = preset
        self.reset()

    def reset(self) -> None:
        self.ammo = self.preset.magazine_size
        self.shots_in_spray = 0.0
        self.last_fire_us = -10_000_000
        self.scope_level = 0
        self.view_punch_yaw = 0.0
        self.view_punch_pitch = 0.0
        self._trigger_released = True

    def refill_magazine(self) -> None:
        self.ammo = self.preset.magazine_size
        self.shots_in_spray = 0.0
        self.view_punch_yaw = 0.0
        self.view_punch_pitch = 0.0

    def cycle_scope(self) -> int:
        if not self.preset.has_scope:
            self.scope_level = 0
            return 0
        self.scope_level = (self.scope_level + 1) % 3
        return self.scope_level

    def current_max_speed(self) -> float:
        if self.preset.has_scope and self.scope_level > 0:
            return self.preset.scoped_max_speed
        return self.preset.max_speed

    def current_accurate_threshold(self) -> float:
        return self.current_max_speed() * self.preset.accurate_speed_ratio

    def update(self, dt: float, now_us: int, fire_held: bool) -> None:
        """每物理帧更新后坐力自然回弹与半自动扳机释放状态。"""
        if not fire_held:
            self._trigger_released = True

        ms_since_fire = (now_us - self.last_fire_us) / 1000.0
        # 停火超过单发间隔后开始平滑回落弹道索引
        if ms_since_fire > self.preset.fire_interval_ms * 1.15 and self.shots_in_spray > 0.0:
            decay_rate = max(1.0, self.preset.magazine_size) / max(0.15, self.preset.recoil_reset_ms / 1000.0)
            self.shots_in_spray = max(0.0, self.shots_in_spray - decay_rate * dt)

        # 视角后坐力视觉回弹平滑衰减
        recover = math.exp(-11.0 * dt)
        self.view_punch_yaw *= recover
        self.view_punch_pitch *= recover
        if abs(self.view_punch_yaw) < 1e-3:
            self.view_punch_yaw = 0.0
        if abs(self.view_punch_pitch) < 1e-3:
            self.view_punch_pitch = 0.0

    def get_pattern_offset(self, shot_idx: int) -> Tuple[float, float]:
        """获取第 shot_idx 发（0-based）的弹道偏移角 (yaw_deg, pitch_deg)。"""
        pat = self.preset.recoil_pattern
        if not pat:
            return 0.0, 0.0
        idx = max(0, min(len(pat) - 1, int(shot_idx)))
        return pat[idx]

    def get_next_ideal_compensation(self) -> Tuple[float, float]:
        """返回下一发子弹需要鼠标抵消的方向 (-pat_yaw, -pat_pitch)，用于压枪引导点 Ghost Dot。"""
        idx = int(round(self.shots_in_spray))
        py, pp = self.get_pattern_offset(idx)
        return -py, -pp

    def compute_spread_deg(self, player_speed: float) -> Tuple[float, bool]:
        """计算当前瞬时的扩散角（度）及是否处于急停精准窗口内。"""
        threshold = self.current_accurate_threshold()
        max_spd = max(1.0, self.current_max_speed())
        is_accurate = player_speed <= threshold

        spread = self.preset.base_inaccuracy_deg
        if self.preset.has_scope and self.scope_level == 0:
            spread += self.preset.unscoped_inaccuracy_deg

        if not is_accurate:
            # 超过 34% 阈值后，移动扩散按超速比例迅速攀升
            ratio = min(1.0, (player_speed - threshold) / max(1.0, max_spd - threshold))
            spread += self.preset.move_inaccuracy_max_deg * (0.35 + 0.65 * ratio)

        return spread, is_accurate

    def try_fire(
        self,
        now_us: int,
        fire_held: bool,
        cam_yaw: float,
        cam_pitch: float,
        player_speed: float,
        infinite_ammo: bool = False,
        disable_recoil: bool = False,
    ) -> FireResult:
        """尝试开火一发，返回实际射出角与弹道信息。"""
        if not fire_held:
            return FireResult(fired=False, ammo_left=self.ammo)

        if not self.preset.automatic and not self._trigger_released:
            return FireResult(fired=False, ammo_left=self.ammo)

        ms_since = (now_us - self.last_fire_us) / 1000.0
        if ms_since < self.preset.fire_interval_ms:
            return FireResult(fired=False, ammo_left=self.ammo)

        if self.ammo <= 0 and not infinite_ammo:
            return FireResult(fired=False, ammo_left=0)

        shot_idx = int(round(self.shots_in_spray))
        rec_yaw, rec_pitch = (0.0, 0.0) if disable_recoil else self.get_pattern_offset(shot_idx)
        spread_deg, is_accurate = self.compute_spread_deg(player_speed)

        # 高斯/圆盘随机扩散
        angle = self.rng.uniform(0.0, 2.0 * math.pi)
        mag = spread_deg * math.sqrt(self.rng.random())
        sp_yaw = math.cos(angle) * mag
        sp_pitch = math.sin(angle) * mag

        shot_yaw = cam_yaw + rec_yaw + sp_yaw
        shot_pitch = cam_pitch + rec_pitch + sp_pitch

        self.last_fire_us = now_us
        self._trigger_released = False
        if not infinite_ammo:
            self.ammo = max(0, self.ammo - 1)
        if not disable_recoil:
            self.shots_in_spray = min(float(self.preset.magazine_size - 1), shot_idx + 1.0)
            # 视觉画面轻微上跳（CS 视角回弹手感）
            self.view_punch_yaw = rec_yaw * 0.25
            self.view_punch_pitch = min(2.4, rec_pitch * 0.28 + 0.32)

        # AWP 开枪后自动关镜模拟拉栓
        if self.preset.has_scope and self.scope_level > 0:
            self.scope_level = 0

        return FireResult(
            fired=True,
            shot_index=shot_idx,
            shot_yaw=shot_yaw,
            shot_pitch=shot_pitch,
            recoil_yaw=rec_yaw,
            recoil_pitch=rec_pitch,
            spread_deg=spread_deg,
            is_accurate=is_accurate,
            ammo_left=self.ammo,
        )
