"""组件 2：CS 1:1 第一人称视角与 3D 透视投影相机（FPSCameraController）。"""

from __future__ import annotations
import math
from typing import Optional, Tuple
from src.core.models import UserProfile


# CS / Source 引擎标准垂直 FOV：在 4:3 (1.3333) 下对应水平 FOV 90.0°
CS_BASE_VFOV_DEG = math.degrees(2.0 * math.atan(math.tan(math.radians(45.0)) * (3.0 / 4.0)))  # ≈ 73.739795°


class FPSCameraController:
    """
    严格对齐 CS 鼠标转角与 Hor+ FOV 透视投影：
    - ΔYaw = ΔX * sensitivity * m_yaw
    - ΔPitch = -ΔY * sensitivity * m_pitch（钳位到 [-89°, +89°]）
    - 支持 16:9 / 16:10 / 4:3 黑边 / 4:3 拉伸及 AWP 单/双倍开镜 FOV 与开镜灵敏度缩放。
    """

    def __init__(self, width: int = 1280, height: int = 720) -> None:
        self.screen_w: int = width
        self.screen_h: int = height
        self.view_x: int = 0
        self.view_y: int = 0
        self.view_w: int = width
        self.view_h: int = height

        self.x: float = 0.0
        self.y: float = 64.0
        self.z: float = 0.0
        self.yaw: float = 0.0      # 0° 面向 -Z，顺时针向右增大
        self.pitch: float = 0.0    # 0° 水平，向上为正

        self.view_punch_yaw: float = 0.0
        self.view_punch_pitch: float = 0.0

        self.sensitivity: float = 1.0
        self.m_yaw: float = 0.022
        self.m_pitch: float = 0.022
        self.zoom_sensitivity_ratio: float = 1.0
        self.aspect_mode: str = "16:9"

        self.scope_level: int = 0
        self.scope_fov_1: float = 40.0
        self.scope_fov_2: float = 15.0

        self.hfov_deg: float = 106.26
        self.vfov_deg: float = CS_BASE_VFOV_DEG
        self.fx: float = 600.0
        self.fy: float = 600.0
        self._recompute_projection()

    def apply_profile(self, profile: UserProfile) -> None:
        self.sensitivity = profile.sensitivity
        self.m_yaw = profile.m_yaw
        self.m_pitch = profile.m_pitch
        self.zoom_sensitivity_ratio = profile.zoom_sensitivity_ratio
        self.aspect_mode = profile.aspect_mode
        self._recompute_projection()

    def set_viewport(self, width: int, height: int) -> None:
        self.screen_w = width
        self.screen_h = height
        self._recompute_projection()

    def set_scope(self, level: int, fov1: float = 40.0, fov2: float = 15.0) -> None:
        self.scope_level = level
        self.scope_fov_1 = fov1
        self.scope_fov_2 = fov2
        self._recompute_projection()

    def reset_angles(self, yaw: float = 0.0, pitch: float = 0.0) -> None:
        self.yaw = yaw
        self.pitch = pitch
        self.view_punch_yaw = 0.0
        self.view_punch_pitch = 0.0

    def _base_43_fov(self) -> float:
        if self.scope_level == 1:
            return self.scope_fov_1
        if self.scope_level == 2:
            return self.scope_fov_2
        return 90.0

    def _recompute_projection(self) -> None:
        base_43 = self._base_43_fov()
        tan_half_v = math.tan(math.radians(base_43) * 0.5) * (3.0 / 4.0)
        self.vfov_deg = math.degrees(2.0 * math.atan(tan_half_v))

        if self.aspect_mode == "4:3_blackbars":
            target_w = int(round(self.screen_h * (4.0 / 3.0)))
            self.view_w = min(self.screen_w, target_w)
            self.view_h = self.screen_h
            self.view_x = (self.screen_w - self.view_w) // 2
            self.view_y = 0
            logical_aspect = 4.0 / 3.0
        elif self.aspect_mode == "4:3_stretched":
            self.view_x = 0
            self.view_y = 0
            self.view_w = self.screen_w
            self.view_h = self.screen_h
            # 4:3 拉伸：渲染水平视角保持 4:3 的 90° 但铺满全屏宽，人物横向拉宽
            logical_aspect = 4.0 / 3.0
        elif self.aspect_mode == "16:10":
            self.view_x = 0
            self.view_y = 0
            self.view_w = self.screen_w
            self.view_h = self.screen_h
            logical_aspect = 16.0 / 10.0
        else:
            self.view_x = 0
            self.view_y = 0
            self.view_w = self.screen_w
            self.view_h = self.screen_h
            logical_aspect = self.view_w / max(1.0, float(self.view_h))

        tan_half_h = tan_half_v * logical_aspect
        self.hfov_deg = math.degrees(2.0 * math.atan(tan_half_h))
        self.fx = (self.view_w * 0.5) / max(1e-5, tan_half_h)
        self.fy = (self.view_h * 0.5) / max(1e-5, tan_half_v)

    def apply_mouse_delta(self, dx: float, dy: float) -> Tuple[float, float]:
        """根据 CS 原始输入公式更新 yaw 和 pitch，返回本次角度增量 (dyaw, dpitch)。"""
        if dx == 0.0 and dy == 0.0:
            return 0.0, 0.0

        zoom_scale = 1.0
        if self.scope_level > 0:
            base_tan = math.tan(math.radians(90.0 * 0.5))
            cur_tan = math.tan(math.radians(self._base_43_fov() * 0.5))
            zoom_scale = (cur_tan / base_tan) * self.zoom_sensitivity_ratio

        d_yaw = dx * self.sensitivity * self.m_yaw * zoom_scale
        d_pitch = -dy * self.sensitivity * self.m_pitch * zoom_scale

        self.yaw += d_yaw
        # 规范化 yaw 到 [-180, 180) 或保留连续角避免跨 180 跳变（靶场面向 -Z，范围多在 ±90°）
        if self.yaw > 180.0:
            self.yaw -= 360.0
        elif self.yaw < -180.0:
            self.yaw += 360.0
        self.pitch = max(-89.0, min(89.0, self.pitch + d_pitch))
        return d_yaw, d_pitch

    @property
    def render_yaw(self) -> float:
        return self.yaw + self.view_punch_yaw

    @property
    def render_pitch(self) -> float:
        return max(-89.0, min(89.0, self.pitch + self.view_punch_pitch))

    def world_to_camera(self, wx: float, wy: float, wz: float) -> Tuple[float, float, float]:
        """将世界坐标转换到相机局部空间（+X 右，+Y 上，-Z 前）。"""
        dx = wx - self.x
        dy = wy - self.y
        dz = wz - self.z

        yr = math.radians(self.render_yaw)
        pr = math.radians(self.render_pitch)
        cy, sy = math.cos(yr), math.sin(yr)
        cp, sp = math.cos(pr), math.sin(pr)

        # 绕 Y 轴反向旋转 -yaw
        rx = dx * cy + dz * sy
        rz = -dx * sy + dz * cy
        # 绕 X 轴反向旋转 -pitch（使前向沿 -Z）
        cy_cam = dy * cp + rz * sp
        cz_cam = -dy * sp + rz * cp
        return rx, cy_cam, cz_cam

    def project(self, wx: float, wy: float, wz: float) -> Optional[Tuple[float, float, float]]:
        """
        透视投影世界坐标到屏幕坐标，返回 (sx, sy, depth_forward)。
        若点位于近裁剪面后方（depth <= 1.0），返回 None。
        """
        cx, cy, cz = self.world_to_camera(wx, wy, wz)
        depth = -cz
        if depth <= 1.0:
            return None
        sx = self.view_x + self.view_w * 0.5 + (cx / depth) * self.fx
        sy = self.view_y + self.view_h * 0.5 - (cy / depth) * self.fy
        return sx, sy, depth

    def project_radius(self, world_radius: float, depth: float) -> float:
        if depth <= 1.0:
            return 0.0
        return (world_radius / depth) * self.fy

    def world_point_to_angles(self, wx: float, wy: float, wz: float) -> Tuple[float, float]:
        """计算从当前相机位置指向世界点的精确 (yaw_deg, pitch_deg)。"""
        dx = wx - self.x
        dy = wy - self.y
        dz = wz - self.z
        horiz = math.hypot(dx, dz)
        yaw = math.degrees(math.atan2(dx, -dz))
        pitch = math.degrees(math.atan2(dy, max(1e-5, horiz)))
        return yaw, pitch

    def angular_radius_of(self, world_radius: float, wx: float, wy: float, wz: float) -> float:
        dist = math.sqrt((wx - self.x) ** 2 + (wy - self.y) ** 2 + (wz - self.z) ** 2)
        if dist <= world_radius:
            return 45.0
        return math.degrees(math.asin(world_radius / dist))

    def angle_offset_to_screen(self, dyaw_deg: float, dpitch_deg: float) -> Tuple[float, float]:
        """将相对当前准星中心的角度偏移投影到屏幕像素偏移（用于压枪引导点与轨迹可视化）。"""
        ox = math.tan(math.radians(dyaw_deg)) * self.fx
        oy = -math.tan(math.radians(dpitch_deg)) * self.fy
        cx = self.view_x + self.view_w * 0.5
        cy = self.view_y + self.view_h * 0.5
        return cx + ox, cy + oy
