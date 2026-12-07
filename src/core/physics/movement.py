"""组件 3A：CS 移动与急停物理模型（严格对齐 Source / Source 2 地面摩擦与加速算法）。"""

from __future__ import annotations
from collections import deque
import math
from typing import Deque, Optional, Tuple
from src.core.models import VelocitySample


class MovementPhysics:
    """
    实现 Source 引擎标准地面移动物理：
    - sv_accelerate = 5.5
    - sv_friction = 5.2
    - sv_stopspeed = 80.0 u/s
    - 精准开火速度阈值 = 34% * MaxSpeed
    """

    def __init__(
        self,
        max_speed: float = 215.0,
        accurate_ratio: float = 0.34,
        sv_accelerate: float = 5.5,
        sv_friction: float = 5.2,
        sv_stopspeed: float = 80.0,
        arena_half_x: float = 380.0,
        arena_min_z: float = -240.0,
        arena_max_z: float = 240.0,
    ) -> None:
        self.max_speed = max_speed
        self.accurate_ratio = accurate_ratio
        self.sv_accelerate = sv_accelerate
        self.sv_friction = sv_friction
        self.sv_stopspeed = sv_stopspeed
        self.arena_half_x = arena_half_x
        self.arena_min_z = arena_min_z
        self.arena_max_z = arena_max_z

        self.x: float = 0.0
        self.y: float = 64.0   # CS 站姿眼睛高度 64u（角色身高 72u）
        self.z: float = 0.0
        self.vx: float = 0.0
        self.vz: float = 0.0

        self.was_accurate: bool = True
        self.last_enter_accurate_us: Optional[int] = None
        self.last_exit_accurate_us: Optional[int] = None
        self.velocity_history: Deque[VelocitySample] = deque(maxlen=600)

    @property
    def accurate_threshold(self) -> float:
        return self.max_speed * self.accurate_ratio

    @property
    def speed(self) -> float:
        return math.hypot(self.vx, self.vz)

    @property
    def is_accurate(self) -> bool:
        return self.speed <= self.accurate_threshold

    def set_weapon_speed(self, max_speed: float, accurate_ratio: float = 0.34) -> None:
        self.max_speed = max_speed
        self.accurate_ratio = accurate_ratio

    def reset(self, x: float = 0.0, z: float = 0.0) -> None:
        self.x = x
        self.y = 64.0
        self.z = z
        self.vx = 0.0
        self.vz = 0.0
        self.was_accurate = True
        self.last_enter_accurate_us = None
        self.last_exit_accurate_us = None
        self.velocity_history.clear()

    def _apply_friction(self, dt: float) -> None:
        spd = math.hypot(self.vx, self.vz)
        if spd < 0.1:
            self.vx = 0.0
            self.vz = 0.0
            return
        control = self.sv_stopspeed if spd < self.sv_stopspeed else spd
        drop = control * self.sv_friction * dt
        new_spd = max(0.0, spd - drop)
        if new_spd != spd:
            scale = new_spd / spd
            self.vx *= scale
            self.vz *= scale

    def _apply_accelerate(self, wish_x: float, wish_z: float, wish_speed: float, dt: float) -> None:
        if wish_speed <= 0.0:
            return
        current_speed = self.vx * wish_x + self.vz * wish_z
        add_speed = wish_speed - current_speed
        if add_speed <= 0.0:
            return
        accel_speed = self.sv_accelerate * dt * wish_speed
        if accel_speed > add_speed:
            accel_speed = add_speed
        self.vx += accel_speed * wish_x
        self.vz += accel_speed * wish_z

    def step(
        self,
        wish_right: float,
        wish_forward: float,
        yaw_deg: float,
        dt: float,
        timestamp_us: int,
        clamp_arena: bool = True,
    ) -> float:
        """
        推进一个固定物理 tick。
        wish_right: -1(A) ~ +1(D)
        wish_forward: -1(S) ~ +1(W)
        """
        self._apply_friction(dt)

        # 将局部输入映射到世界水平方向（yaw=0 朝向 -Z，+X 为右）
        yaw_rad = math.radians(yaw_deg)
        sin_y = math.sin(yaw_rad)
        cos_y = math.cos(yaw_rad)

        fwd_x, fwd_z = sin_y, -cos_y
        right_x, right_z = cos_y, sin_y

        wx = right_x * wish_right + fwd_x * wish_forward
        wz = right_z * wish_right + fwd_z * wish_forward
        wlen = math.hypot(wx, wz)
        if wlen > 1e-6:
            wx /= wlen
            wz /= wlen
            self._apply_accelerate(wx, wz, self.max_speed, dt)

        # 限制水平极速不超过 max_speed（防止浮点微超）
        cur_spd = math.hypot(self.vx, self.vz)
        if cur_spd > self.max_speed:
            scale = self.max_speed / cur_spd
            self.vx *= scale
            self.vz *= scale
            cur_spd = self.max_speed

        self.x += self.vx * dt
        self.z += self.vz * dt

        if clamp_arena:
            if self.x < -self.arena_half_x:
                self.x = -self.arena_half_x
                if self.vx < 0:
                    self.vx = 0.0
            elif self.x > self.arena_half_x:
                self.x = self.arena_half_x
                if self.vx > 0:
                    self.vx = 0.0
            if self.z < self.arena_min_z:
                self.z = self.arena_min_z
                if self.vz < 0:
                    self.vz = 0.0
            elif self.z > self.arena_max_z:
                self.z = self.arena_max_z
                if self.vz > 0:
                    self.vz = 0.0

        cur_spd = math.hypot(self.vx, self.vz)
        now_acc = cur_spd <= self.accurate_threshold

        # 记录精准窗口切换时间戳（用于计算急停-开火同步差）
        if now_acc and not self.was_accurate:
            self.last_enter_accurate_us = timestamp_us
        elif (not now_acc) and self.was_accurate:
            self.last_exit_accurate_us = timestamp_us
        self.was_accurate = now_acc

        self.velocity_history.append(
            VelocitySample(timestamp_us=timestamp_us, speed=cur_spd, accurate=now_acc, vx=self.vx, vz=self.vz)
        )
        return cur_spd

    def get_sync_delta_ms(self, fire_us: int) -> Optional[float]:
        """
        计算急停-开火同步差 (ms)：
        - 若开火时仍在精准窗口内且之前经历过移动停稳：返回正值 (T_fire - T_enter_accurate)
        - 若开火时超速移动中：返回估算负值（还需多久急停才达标，例如按超速比例映射为负 ms）
        """
        if self.is_accurate:
            if self.last_enter_accurate_us is None:
                return 0.0
            delta = (fire_us - self.last_enter_accurate_us) / 1000.0
            return min(delta, 500.0)
        # 超速滑步开火：估算离精准阈值还差多少毫秒的急停刹车（近似每 1800 u/s^2 急停减速率）
        excess = max(1.0, self.speed - self.accurate_threshold)
        return -round(min(250.0, (excess / 1800.0) * 1000.0), 1)
