"""组件 5：靶标预分配对象池、行为脚本驱动与 3D 场景掩体管理（TargetManager）。"""

from __future__ import annotations
from collections import deque
from dataclasses import dataclass, field
import math
import random
from typing import Deque, List, Optional, Tuple
from src.core.weapon.weapon_system import HitTargetDesc


@dataclass
class CoverBox:
    """场景中的 3D 掩体/墙壁（用于 AWP 门缝、爆头线转角、急停闪身掩体）。"""

    min_x: float
    min_y: float
    min_z: float
    max_x: float
    max_y: float
    max_z: float
    style: str = "wall"  # "wall", "crate", "platform"


@dataclass
class BulletHole:
    """3D 空间弹孔标记（压枪与射击落点可视化）。"""

    x: float
    y: float
    z: float
    created_us: int
    hit_target: bool = False
    headshot: bool = False


@dataclass
class TargetEntity:
    """靶标对象池元素，避免训练循环中频繁创建/销毁对象。"""

    slot_index: int
    target_id: int = 0
    active: bool = False
    shape: str = "sphere"        # "sphere" | "humanoid" | "bullseye"
    x: float = 0.0
    y: float = 64.0
    z: float = -900.0
    vx: float = 0.0
    vy: float = 0.0
    vz: float = 0.0
    radius: float = 18.0
    head_y_offset: float = 65.0
    body_half_w: float = 14.0
    body_height: float = 56.0
    hp: int = 100
    max_hp: int = 100
    crouching: bool = False
    behavior: str = "static"     # "static" | "strafe_ad" | "awp_swing" | "awp_bait" | "awp_jump" | "head_patrol"
    min_x: float = -320.0
    max_x: float = 320.0
    move_speed: float = 215.0
    change_timer: float = 0.5
    strafe_min: float = 0.3
    strafe_max: float = 0.9
    is_bait: bool = False
    bait_peek_x: float = 0.0
    bait_retreating: bool = False
    bait_start_x: float = 0.0
    spawn_us: int = 0
    hit_flash: float = 0.0
    hesitation_start_us: Optional[int] = None
    # 鼠标控制力平滑路径参数
    control_pattern: str = "horizontal"  # "horizontal" | "figure8" | "arc"
    control_time: float = 0.0
    control_amp_x: float = 230.0
    control_amp_y: float = 56.0
    control_freq: float = 0.85
    control_center_y: float = 68.0
    control_core_ratio: float = 0.48
    control_lock_state: int = 0          # 0=未锁, 1=在靶, 2=核心锁心
    control_trail: List[Tuple[float, float, float]] = field(default_factory=list)

    def aim_center(self) -> Tuple[float, float, float]:
        """返回用于瞄准分析的理想靶心（球心或人形头部中心）。"""
        if self.shape == "humanoid":
            return self.x, self.y + self.head_y_offset, self.z
        return self.x, self.y, self.z

    def to_hit_desc(self) -> HitTargetDesc:
        return HitTargetDesc(
            target_id=self.target_id,
            shape="humanoid" if self.shape == "humanoid" else "sphere",
            x=self.x,
            y=self.y,
            z=self.z,
            radius=self.radius,
            head_y_offset=self.head_y_offset,
            body_half_w=self.body_half_w,
            body_height=self.body_height,
            active=self.active,
        )


class TargetManager:
    """预分配对象池管理全部靶标、场景掩体和弹孔。"""

    def __init__(self, pool_size: int = 16, rng: Optional[random.Random] = None) -> None:
        self.rng = rng or random.Random()
        self.pool: List[TargetEntity] = [TargetEntity(slot_index=i) for i in range(pool_size)]
        self.covers: List[CoverBox] = []
        self.bullet_holes: Deque[BulletHole] = deque(maxlen=96)
        self._next_id: int = 1

    def reset(self) -> None:
        for t in self.pool:
            t.active = False
            t.hit_flash = 0.0
            t.hesitation_start_us = None
        self.covers.clear()
        self.bullet_holes.clear()

    def clear_targets_only(self) -> None:
        for t in self.pool:
            t.active = False
            t.hit_flash = 0.0
            t.hesitation_start_us = None

    def active_targets(self) -> List[TargetEntity]:
        return [t for t in self.pool if t.active]

    def get_hit_descs(self) -> List[HitTargetDesc]:
        return [t.to_hit_desc() for t in self.pool if t.active]

    def get_by_id(self, target_id: int) -> Optional[TargetEntity]:
        for t in self.pool:
            if t.active and t.target_id == target_id:
                return t
        return None

    def add_bullet_hole(
        self, x: float, y: float, z: float, now_us: int, hit_target: bool = False, headshot: bool = False
    ) -> None:
        self.bullet_holes.append(BulletHole(x=x, y=y, z=z, created_us=now_us, hit_target=hit_target, headshot=headshot))

    def _acquire(self) -> Optional[TargetEntity]:
        for t in self.pool:
            if not t.active:
                t.active = True
                t.target_id = self._next_id
                self._next_id += 1
                t.vx = t.vy = t.vz = 0.0
                t.crouching = False
                t.is_bait = False
                t.bait_retreating = False
                t.hit_flash = 0.0
                t.hesitation_start_us = None
                t.control_lock_state = 0
                t.control_trail.clear()
                return t
        return None

    # ------------------------------------------------------------------
    # 场景掩体搭建
    # ------------------------------------------------------------------
    def setup_awp_door_gap(self, distance: float = 1150.0, gap_width: float = 95.0) -> None:
        """搭建类似 Dust2 中门的双墙窄缝。"""
        self.covers.clear()
        half = gap_width * 0.5
        wall_z = -distance + 45.0  # 墙略微在敌人前方，形成真实门缝遮挡
        self.covers.append(CoverBox(-750.0, 0.0, wall_z - 18.0, -half, 180.0, wall_z + 18.0, style="wall"))
        self.covers.append(CoverBox(half, 0.0, wall_z - 18.0, 750.0, 180.0, wall_z + 18.0, style="wall"))

    def setup_headshot_line_scene(self, distance: float = 950.0) -> None:
        """搭建左右低矮掩体箱作为爆头线环境参照物。"""
        self.covers.clear()
        z = -distance + 70.0
        self.covers.append(CoverBox(-310.0, 0.0, z - 28.0, -220.0, 50.0, z + 28.0, style="crate"))
        self.covers.append(CoverBox(220.0, 0.0, z - 28.0, 310.0, 50.0, z + 28.0, style="crate"))

    def setup_peek_cover_scene(self) -> None:
        """急停闪身对枪：在玩家左前方放置一块掩体。"""
        self.covers.clear()
        self.covers.append(CoverBox(-260.0, 0.0, -340.0, -90.0, 125.0, -300.0, style="crate"))

    # ------------------------------------------------------------------
    # 各模式靶标生成器
    # ------------------------------------------------------------------
    def spawn_static_sphere(
        self,
        distance: float,
        radius: float,
        yaw_span_deg: float,
        pitch_span_deg: float,
        now_us: int,
        min_sep_factor: float = 2.6,
    ) -> Optional[TargetEntity]:
        t = self._acquire()
        if t is None:
            return None

        max_x = math.tan(math.radians(yaw_span_deg * 0.5)) * distance
        max_y_off = math.tan(math.radians(pitch_span_deg * 0.5)) * distance
        base_y = 64.0

        chosen_x, chosen_y = 0.0, base_y
        others = [o for o in self.pool if o.active and o is not t]
        for _ in range(25):
            cx = self.rng.uniform(-max_x, max_x)
            cy = base_y + self.rng.uniform(-max_y_off * 0.7, max_y_off)
            cy = max(radius + 16.0, cy)
            if all(math.hypot(cx - o.x, cy - o.y) >= (radius + o.radius) * min_sep_factor for o in others):
                chosen_x, chosen_y = cx, cy
                break

        t.shape = "sphere"
        t.x = chosen_x
        t.y = chosen_y
        t.z = -distance
        t.radius = radius
        t.hp = t.max_hp = 1
        t.behavior = "static"
        t.spawn_us = now_us
        return t

    def spawn_humanoid(
        self,
        x: float,
        z: float,
        now_us: int,
        y_ground: float = 0.0,
        hp: int = 100,
        head_radius: float = 6.8,
        behavior: str = "static",
        move_speed: float = 215.0,
        min_x: float = -300.0,
        max_x: float = 300.0,
        crouching: bool = False,
        strafe_min: float = 0.30,
        strafe_max: float = 0.90,
    ) -> Optional[TargetEntity]:
        t = self._acquire()
        if t is None:
            return None
        t.shape = "humanoid"
        t.x = x
        t.y = y_ground
        t.z = z
        t.radius = head_radius
        t.crouching = crouching
        t.head_y_offset = 48.0 if crouching else 65.0
        t.body_height = 40.0 if crouching else 56.0
        t.body_half_w = 14.5
        t.hp = t.max_hp = hp
        t.behavior = behavior
        t.move_speed = move_speed
        t.min_x = min_x
        t.max_x = max_x
        t.strafe_min = strafe_min
        t.strafe_max = strafe_max
        t.change_timer = self.rng.uniform(strafe_min, strafe_max)
        if behavior in ("strafe_ad", "head_patrol"):
            t.vx = move_speed * self.rng.choice([-1.0, 1.0])
        t.spawn_us = now_us
        return t

    def spawn_bullseye(self, x: float, y: float, z: float, radius: float, now_us: int, hp: int = 9999) -> Optional[TargetEntity]:
        t = self._acquire()
        if t is None:
            return None
        t.shape = "bullseye"
        t.x = x
        t.y = y
        t.z = z
        t.radius = radius
        t.hp = t.max_hp = hp
        t.behavior = "static"
        t.spawn_us = now_us
        return t

    def spawn_micro_target(
        self,
        cam_x: float,
        cam_y: float,
        cam_z: float,
        cam_yaw: float,
        cam_pitch: float,
        distance: float,
        radius: float,
        min_angle_deg: float,
        max_angle_deg: float,
        now_us: int,
        sub_mode: str = "omni",
    ) -> Optional[TargetEntity]:
        """在当前准星 [min_angle_deg, max_angle_deg] 紧邻角度区间生成精准微调靶标。"""
        # 将新靶限制在安全中心视域内，避免连续微调把视角拖到极端边缘
        max_yaw_bound = 20.0
        max_pitch_bound = 9.0
        min_pitch_bound = -6.0

        chosen_yaw = 0.0
        chosen_pitch = 0.0
        for _ in range(32):
            dist_ang = self.rng.uniform(min_angle_deg, max_angle_deg)
            if sub_mode == "head_horizontal":
                # 爆头微调：以水平微小位移为主，垂直仅 ±0.35° 细微起伏
                sign = self.rng.choice([-1.0, 1.0])
                cand_yaw = cam_yaw + sign * dist_ang
                cand_pitch = self.rng.uniform(-0.35, 0.55)
            else:
                theta = self.rng.uniform(0.0, 2.0 * math.pi)
                cand_yaw = cam_yaw + math.cos(theta) * dist_ang
                cand_pitch = cam_pitch + math.sin(theta) * dist_ang * 0.72

            if -max_yaw_bound <= cand_yaw <= max_yaw_bound and min_pitch_bound <= cand_pitch <= max_pitch_bound:
                chosen_yaw, chosen_pitch = cand_yaw, cand_pitch
                break
        else:
            # 若当前准星靠近边界，则强制朝视域中心方向生成微调目标
            dir_y = -1.0 if cam_yaw > 0.0 else 1.0
            dir_p = -1.0 if cam_pitch > 0.0 else 1.0
            dist_ang = self.rng.uniform(min_angle_deg, max_angle_deg)
            chosen_yaw = max(-max_yaw_bound, min(max_yaw_bound, cam_yaw + dir_y * dist_ang * 0.85))
            chosen_pitch = 0.1 if sub_mode == "head_horizontal" else max(min_pitch_bound, min(max_pitch_bound, cam_pitch + dir_p * dist_ang * 0.45))

        yr = math.radians(chosen_yaw)
        pr = math.radians(chosen_pitch)
        target_z = cam_z - distance
        horiz = distance / max(0.2, math.cos(yr))
        tx = cam_x + math.tan(yr) * distance
        ty = max(radius + 14.0, cam_y + math.tan(pr) * horiz)

        if sub_mode == "head_horizontal":
            return self.spawn_humanoid(
                x=tx,
                z=target_z,
                now_us=now_us,
                y_ground=0.0,
                hp=1,
                head_radius=max(5.5, radius),
                behavior="static",
            )

        t = self._acquire()
        if t is None:
            return None
        t.shape = "sphere"
        t.x = tx
        t.y = ty
        t.z = target_z
        t.radius = radius
        t.hp = t.max_hp = 1
        t.behavior = "static"
        t.spawn_us = now_us
        return t

    def spawn_control_orb(
        self,
        distance: float,
        radius: float,
        now_us: int,
        pattern: str = "horizontal",
        base_speed: float = 175.0,
        core_ratio: float = 0.48,
    ) -> Optional[TargetEntity]:
        """生成鼠标控制力平滑轨迹靶球。"""
        t = self._acquire()
        if t is None:
            return None
        t.shape = "control_orb"
        t.x = 0.0
        t.y = 68.0
        t.z = -distance
        t.radius = radius
        t.hp = t.max_hp = 999999
        t.behavior = "control_path"
        t.control_pattern = pattern
        t.control_time = 0.0
        t.control_amp_x = 240.0
        t.control_amp_y = 58.0
        t.control_freq = max(0.45, base_speed / max(100.0, t.control_amp_x))
        t.control_center_y = 68.0
        t.control_core_ratio = core_ratio
        t.control_lock_state = 0
        t.control_trail = [(t.x, t.y, t.z)]
        t.spawn_us = now_us
        return t

    @staticmethod
    def _eval_control_pos(t: TargetEntity, phase_time: float) -> Tuple[float, float]:
        w = t.control_freq
        ax = t.control_amp_x
        ay = t.control_amp_y
        cy = t.control_center_y
        if t.control_pattern == "figure8":
            # 顺滑李萨如 8 字曲线：锻炼 X/Y 联合平滑控鼠
            x = ax * 0.92 * math.sin(w * phase_time)
            y = cy + ay * math.sin(2.0 * w * phase_time)
        elif t.control_pattern == "arc":
            # 复合平滑弧线与缓变速：锻炼手臂-手腕平滑过渡
            x = ax * 0.72 * math.sin(w * phase_time) + ax * 0.28 * math.sin(1.65 * w * phase_time + 0.6)
            y = cy + ay * 0.85 * math.cos(1.25 * w * phase_time)
        else:
            # 水平匀速平滑折返（sin 与 3 次谐波混合，中段更接近恒定线速度、两端顺滑减速）
            x = ax * (0.88 * math.sin(w * phase_time) + 0.12 * math.sin(3.0 * w * phase_time) * 0.35)
            y = cy
        return x, max(24.0, y)

    def spawn_awp_runner(
        self,
        distance: float,
        gap_width: float,
        now_us: int,
        bait_chance: float = 0.25,
    ) -> Optional[TargetEntity]:
        """在门缝一侧墙后生成 AWP 过点目标（常规横拉 / 大拉 / 蹲拉 / 跳拉 / 肩探假晃）。"""
        side = self.rng.choice([-1.0, 1.0])  # -1 从左侧出来向右跑，+1 从右侧向左跑
        half = gap_width * 0.5
        start_x = side * (half + 42.0)
        is_bait = self.rng.random() < bait_chance

        if is_bait:
            t = self.spawn_humanoid(
                x=start_x,
                z=-distance,
                now_us=now_us,
                hp=100,
                behavior="awp_bait",
                move_speed=235.0,
            )
            if t is None:
                return None
            t.is_bait = True
            t.bait_start_x = start_x
            # 肩探：仅仅探出掩体边缘约 10u 就立刻折返
            t.bait_peek_x = side * (half - 10.0)
            t.vx = -side * 235.0
            return t

        style = self.rng.choices(["normal", "wide", "crouch", "jump"], weights=[0.40, 0.30, 0.15, 0.15])[0]
        spd = 215.0 if style == "normal" else (245.0 if style == "wide" else (115.0 if style == "crouch" else 235.0))
        t = self.spawn_humanoid(
            x=start_x,
            z=-distance,
            now_us=now_us,
            hp=100,
            behavior="awp_jump" if style == "jump" else "awp_swing",
            move_speed=spd,
            crouching=(style == "crouch"),
        )
        if t is None:
            return None
        t.vx = -side * spd
        t.min_x = -(half + 65.0)
        t.max_x = half + 65.0
        if style == "jump":
            t.vy = 220.0
        return t

    # ------------------------------------------------------------------
    # 每物理步更新靶标运动，返回“已自然结束/逃脱/完成假晃”的目标列表
    # ------------------------------------------------------------------
    def update(self, dt: float) -> List[Tuple[TargetEntity, str]]:
        finished: List[Tuple[TargetEntity, str]] = []
        for t in self.pool:
            if not t.active:
                continue
            if t.hit_flash > 0.0:
                t.hit_flash = max(0.0, t.hit_flash - dt)

            if t.behavior == "strafe_ad":
                t.change_timer -= dt
                if t.change_timer <= 0.0:
                    t.change_timer = self.rng.uniform(t.strafe_min, t.strafe_max)
                    # 有小概率短暂停顿模拟急停，其余快速反向
                    if self.rng.random() < 0.18:
                        t.vx = 0.0
                    else:
                        sign = -1.0 if t.vx >= 0 else 1.0
                        t.vx = sign * t.move_speed * self.rng.uniform(0.85, 1.12)
                t.x += t.vx * dt
                if t.x < t.min_x:
                    t.x = t.min_x
                    t.vx = abs(t.move_speed)
                elif t.x > t.max_x:
                    t.x = t.max_x
                    t.vx = -abs(t.move_speed)

            elif t.behavior == "head_patrol":
                t.x += t.vx * dt
                if t.x < t.min_x:
                    t.x = t.min_x
                    t.vx = abs(t.move_speed)
                elif t.x > t.max_x:
                    t.x = t.max_x
                    t.vx = -abs(t.move_speed)

            elif t.behavior in ("awp_swing", "awp_jump"):
                t.x += t.vx * dt
                if t.behavior == "awp_jump":
                    t.y += t.vy * dt
                    t.vy -= 760.0 * dt
                    if t.y < 0.0:
                        t.y = 0.0
                        t.vy = 0.0
                # 跑到对侧墙后算逃脱
                if (t.vx > 0 and t.x > t.max_x) or (t.vx < 0 and t.x < t.min_x):
                    t.active = False
                    finished.append((t, "escaped"))

            elif t.behavior == "awp_bait":
                t.x += t.vx * dt
                if not t.bait_retreating:
                    reached = (t.vx < 0 and t.x <= t.bait_peek_x) or (t.vx > 0 and t.x >= t.bait_peek_x)
                    if reached:
                        t.bait_retreating = True
                        t.vx = -t.vx
                else:
                    back = (t.vx > 0 and t.x >= t.bait_start_x) or (t.vx < 0 and t.x <= t.bait_start_x)
                    if back:
                        t.active = False
                        finished.append((t, "bait_done"))

            elif t.behavior == "control_path":
                prev_x, prev_y = t.x, t.y
                t.control_time += dt
                nx, ny = self._eval_control_pos(t, t.control_time)
                # 切轨迹模式时采用平滑指数过渡，绝不突跳闪现
                blend = min(1.0, dt * 8.0)
                if math.hypot(nx - prev_x, ny - prev_y) > 22.0:
                    t.x = prev_x + (nx - prev_x) * blend
                    t.y = prev_y + (ny - prev_y) * blend
                else:
                    t.x = nx
                    t.y = ny
                if dt > 1e-5:
                    t.vx = (t.x - prev_x) / dt
                    t.vy = (t.y - prev_y) / dt
                if not t.control_trail or math.hypot(t.x - t.control_trail[-1][0], t.y - t.control_trail[-1][1]) >= 8.0:
                    t.control_trail.append((t.x, t.y, t.z))
                    if len(t.control_trail) > 48:
                        t.control_trail.pop(0)

        return finished

    def ray_blocked_by_cover(
        self,
        origin: Tuple[float, float, float],
        direction: Tuple[float, float, float],
        max_dist: float,
    ) -> bool:
        """检查射线是否在到达目标之前被门缝墙体/掩体遮挡。"""
        from src.core.weapon.weapon_system import ray_intersect_aabb

        ox, oy, oz = origin
        dx, dy, dz = direction
        for c in self.covers:
            t = ray_intersect_aabb(ox, oy, oz, dx, dy, dz, c.min_x, c.min_y, c.min_z, c.max_x, c.max_y, c.max_z)
            if t is not None and t < max_dist:
                return True
        return False
