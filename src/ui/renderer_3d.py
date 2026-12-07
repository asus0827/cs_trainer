"""轻量高帧率 3D 第一人称靶场透视渲染器。"""

from __future__ import annotations
import math
from typing import List, Optional, Tuple
import pygame

from src.game.camera.fps_camera import FPSCameraController
from src.game.session.drill_session import DrillSessionController
from src.game.target.target_manager import CoverBox, TargetEntity
from src.ui.theme import (
    ACCENT_CYAN,
    ACCENT_GREEN,
    ACCENT_RED,
    ACCENT_YELLOW,
    TARGET_COLORS,
    WALL_THEMES,
)


class ArenaRenderer3D:
    """将 3D 靶场、掩体、人形/球体靶标、弹孔、压枪引导点与轨迹投影渲染到屏幕。"""

    def __init__(self) -> None:
        self._scope_cache_key: Optional[Tuple[int, int]] = None
        self._scope_overlay: Optional[pygame.Surface] = None

    def render(self, surface: pygame.Surface, session: DrillSessionController) -> None:
        cam = session.camera
        theme = WALL_THEMES.get(session.profile.wall_theme, WALL_THEMES["grid_dark"])
        tgt_color = TARGET_COLORS.get(session.profile.target_color_name, TARGET_COLORS["cyan"])

        # 清屏并设置视口裁剪（支持 4:3 黑边）
        surface.fill((8, 10, 13))
        vp = pygame.Rect(cam.view_x, cam.view_y, cam.view_w, cam.view_h)
        surface.set_clip(vp)

        self._draw_sky_and_floor(surface, cam, theme)
        self._draw_arena_grid(surface, cam, theme)

        # 爆头线参考线（投影在目标深度 y=65u）
        if session.drill and session.drill.drill_type == "headshot_line" and session.show_head_guide:
            self._draw_head_guide_line(surface, cam, float(session.drill.params.get("distance", 950.0)))

        # 按深度由远及近绘制掩体与靶标（确保 AWP 门缝墙体真实遮挡后方敌人）
        draw_items: List[Tuple[float, str, object]] = []
        for c in session.targets.covers:
            cz = 0.5 * (c.min_z + c.max_z)
            cx = 0.5 * (c.min_x + c.max_x)
            dist = math.hypot(cx - cam.x, cz - cam.z)
            draw_items.append((dist, "cover", c))
        for t in session.targets.active_targets():
            dist = math.hypot(t.x - cam.x, t.z - cam.z)
            draw_items.append((dist, "target", t))

        draw_items.sort(key=lambda item: item[0], reverse=True)
        for _, kind, obj in draw_items:
            if kind == "cover":
                self._draw_cover_box(surface, cam, obj, theme)  # type: ignore[arg-type]
            else:
                self._draw_target(surface, cam, obj, tgt_color)  # type: ignore[arg-type]

        # 3D 弹孔
        self._draw_bullet_holes(surface, cam, session)

        # 压枪/前八发引导点（Ghost Dot）与反向弹道轨迹
        if session.drill and session.drill.drill_type in ("spray_control", "burst_8") and session.spray_assist_level == 1:
            self._draw_spray_guide(surface, cam, session)

        # 干净利落度/瞄准实时彩色轨迹淡出线
        if session.profile.show_trajectory_overlay and session.drill and session.drill.module == "aim":
            self._draw_recent_trajectories(surface, cam, session)

        # AWP 狙击开镜遮罩与精细十字刻度线
        if session.weapon_sys.preset.has_scope and session.weapon_sys.scope_level > 0:
            self._draw_awp_scope(surface, cam, session)

        surface.set_clip(None)

    def _draw_sky_and_floor(self, surface: pygame.Surface, cam: FPSCameraController, theme: dict) -> None:
        # 根据当前 pitch 精确计算地平线屏幕 Y
        horizon_y = cam.view_y + cam.view_h * 0.5 + math.tan(math.radians(cam.render_pitch)) * cam.fy
        hy = max(cam.view_y, min(cam.view_y + cam.view_h, int(round(horizon_y))))
        if hy > cam.view_y:
            pygame.draw.rect(surface, theme["sky"], (cam.view_x, cam.view_y, cam.view_w, hy - cam.view_y))
        if hy < cam.view_y + cam.view_h:
            pygame.draw.rect(surface, theme["floor"], (cam.view_x, hy, cam.view_w, cam.view_y + cam.view_h - hy))

        # 绘制远端主靶墙（z = -1300，x ∈ [-900, 900]，y ∈ [0, 300]）
        wall_corners = [
            cam.project(-950.0, 0.0, -1350.0),
            cam.project(950.0, 0.0, -1350.0),
            cam.project(950.0, 320.0, -1350.0),
            cam.project(-950.0, 320.0, -1350.0),
        ]
        if all(p is not None for p in wall_corners):
            pts = [(int(p[0]), int(p[1])) for p in wall_corners if p is not None]
            pygame.draw.polygon(surface, theme["wall"], pts)
            pygame.draw.lines(surface, theme["grid"], True, pts, 1)

    def _draw_arena_grid(self, surface: pygame.Surface, cam: FPSCameraController, theme: dict) -> None:
        gcol = theme["grid"]
        # 地板纵向线（x 每隔 120u）
        for x in range(-720, 721, 120):
            p1 = cam.project(float(x), 0.0, 180.0)
            p2 = cam.project(float(x), 0.0, -1350.0)
            if p1 is not None and p2 is not None:
                pygame.draw.line(surface, gcol, (int(p1[0]), int(p1[1])), (int(p2[0]), int(p2[1])), 1)

        # 地板横向距离线（z 每隔 150u）
        for z in range(-150, -1351, -150):
            p1 = cam.project(-720.0, 0.0, float(z))
            p2 = cam.project(720.0, 0.0, float(z))
            if p1 is not None and p2 is not None:
                pygame.draw.line(surface, gcol, (int(p1[0]), int(p1[1])), (int(p2[0]), int(p2[1])), 1)

        # 远端靶墙网格线（y=65u 爆头线高度做细微横条参照）
        for y in (65, 130, 210):
            p1 = cam.project(-950.0, float(y), -1350.0)
            p2 = cam.project(950.0, float(y), -1350.0)
            if p1 is not None and p2 is not None:
                c = (gcol[0] + 10, gcol[1] + 12, gcol[2] + 14) if y == 65 else gcol
                pygame.draw.line(surface, c, (int(p1[0]), int(p1[1])), (int(p2[0]), int(p2[1])), 1)

        for x in range(-750, 751, 150):
            p1 = cam.project(float(x), 0.0, -1350.0)
            p2 = cam.project(float(x), 320.0, -1350.0)
            if p1 is not None and p2 is not None:
                pygame.draw.line(surface, gcol, (int(p1[0]), int(p1[1])), (int(p2[0]), int(p2[1])), 1)

    def _draw_head_guide_line(self, surface: pygame.Surface, cam: FPSCameraController, dist: float) -> None:
        p1 = cam.project(-650.0, 65.0, -dist)
        p2 = cam.project(650.0, 65.0, -dist)
        if p1 is not None and p2 is not None:
            pygame.draw.line(surface, (52, 224, 142), (int(p1[0]), int(p1[1])), (int(p2[0]), int(p2[1])), 1)

    def _draw_cover_box(self, surface: pygame.Surface, cam: FPSCameraController, box: CoverBox, theme: dict) -> None:
        # 绘制朝向玩家的正面 + 顶面（简洁稳健、零穿透）
        front_z = box.max_z
        front = [
            cam.project(box.min_x, box.min_y, front_z),
            cam.project(box.max_x, box.min_y, front_z),
            cam.project(box.max_x, box.max_y, front_z),
            cam.project(box.min_x, box.max_y, front_z),
        ]
        if all(p is not None for p in front):
            pts = [(int(p[0]), int(p[1])) for p in front if p is not None]
            pygame.draw.polygon(surface, theme["cover"], pts)
            pygame.draw.lines(surface, theme["cover_edge"], True, pts, 2)

        # 如果箱体高度低于眼睛高度，补画顶面增强 3D 立体感
        if box.max_y < cam.y:
            top = [
                cam.project(box.min_x, box.max_y, box.max_z),
                cam.project(box.max_x, box.max_y, box.max_z),
                cam.project(box.max_x, box.max_y, box.min_z),
                cam.project(box.min_x, box.max_y, box.min_z),
            ]
            if all(p is not None for p in top):
                pts = [(int(p[0]), int(p[1])) for p in top if p is not None]
                top_col = (min(255, theme["cover"][0] + 14), min(255, theme["cover"][1] + 16), min(255, theme["cover"][2] + 18))
                pygame.draw.polygon(surface, top_col, pts)
                pygame.draw.lines(surface, theme["cover_edge"], True, pts, 1)

    def _draw_target(
        self,
        surface: pygame.Surface,
        cam: FPSCameraController,
        tgt: TargetEntity,
        base_color: Tuple[int, int, int],
    ) -> None:
        col = (255, 255, 255) if tgt.hit_flash > 0.0 else base_color

        if tgt.shape == "sphere":
            proj = cam.project(tgt.x, tgt.y, tgt.z)
            if proj is None:
                return
            sx, sy, depth = proj
            r_px = max(3, int(round(cam.project_radius(tgt.radius, depth))))
            cx, cy = int(round(sx)), int(round(sy))
            # 外圈柔和阴影 + 亮色本体 + 高光点
            pygame.draw.circle(surface, (14, 18, 24), (cx, cy), r_px + 2)
            pygame.draw.circle(surface, col, (cx, cy), r_px)
            pygame.draw.circle(surface, (245, 252, 255), (cx, cy), r_px, 1)
            if r_px >= 7:
                pygame.draw.circle(surface, (230, 250, 255), (cx - r_px // 3, cy - r_px // 3), max(2, r_px // 4))

        elif tgt.shape == "control_orb":
            # 先绘制淡雅 3D 平滑轨迹尾迹
            if len(tgt.control_trail) >= 2:
                trail_pts = []
                for px_w, py_w, pz_w in tgt.control_trail:
                    tp = cam.project(px_w, py_w, pz_w)
                    if tp is not None:
                        trail_pts.append((int(tp[0]), int(tp[1])))
                if len(trail_pts) >= 2:
                    pygame.draw.lines(surface, (48, 92, 118), False, trail_pts, 2)

            proj = cam.project(tgt.x, tgt.y, tgt.z)
            if proj is None:
                return
            sx, sy, depth = proj
            r_px = max(8, int(round(cam.project_radius(tgt.radius, depth))))
            core_px = max(3, int(round(r_px * tgt.control_core_ratio)))
            cx, cy = int(round(sx)), int(round(sy))

            if tgt.control_lock_state == 2:
                outer_col = ACCENT_GREEN
                inner_col = (180, 255, 220)
            elif tgt.control_lock_state == 1:
                outer_col = ACCENT_CYAN
                inner_col = (210, 245, 255)
            else:
                outer_col = (245, 130, 70)
                inner_col = (255, 210, 175)

            pygame.draw.circle(surface, (14, 18, 24), (cx, cy), r_px + 3)
            pygame.draw.circle(surface, (28, 36, 48), (cx, cy), r_px)
            pygame.draw.circle(surface, outer_col, (cx, cy), r_px, 3)
            pygame.draw.circle(surface, outer_col, (cx, cy), core_px)
            pygame.draw.circle(surface, inner_col, (cx, cy), max(2, core_px // 2))

        elif tgt.shape == "bullseye":
            proj = cam.project(tgt.x, tgt.y, tgt.z)
            if proj is None:
                return
            sx, sy, depth = proj
            r_outer = max(8, int(round(cam.project_radius(tgt.radius * 1.9, depth))))
            r_mid = max(5, int(round(cam.project_radius(tgt.radius, depth))))
            r_in = max(3, int(round(cam.project_radius(tgt.radius * 0.4, depth))))
            cx, cy = int(round(sx)), int(round(sy))
            pygame.draw.circle(surface, (42, 48, 58), (cx, cy), r_outer)
            pygame.draw.circle(surface, (140, 155, 175), (cx, cy), r_outer, 2)
            pygame.draw.circle(surface, (34, 42, 54), (cx, cy), r_mid)
            pygame.draw.circle(surface, col, (cx, cy), r_mid, 2)
            pygame.draw.circle(surface, col, (cx, cy), r_in)
            pygame.draw.line(surface, (18, 22, 28), (cx - r_in, cy), (cx + r_in, cy), 1)
            pygame.draw.line(surface, (18, 22, 28), (cx, cy - r_in), (cx, cy + r_in), 1)

        else:
            # CS 标准比例人形靶：躯干 + 高亮头部 + 脚底投影
            p_bl = cam.project(tgt.x - tgt.body_half_w, tgt.y, tgt.z)
            p_br = cam.project(tgt.x + tgt.body_half_w, tgt.y, tgt.z)
            p_tl = cam.project(tgt.x - tgt.body_half_w, tgt.y + tgt.body_height, tgt.z)
            p_tr = cam.project(tgt.x + tgt.body_half_w, tgt.y + tgt.body_height, tgt.z)
            p_head = cam.project(tgt.x, tgt.y + tgt.head_y_offset, tgt.z)

            if p_bl and p_br and p_tl and p_tr:
                body_pts = [
                    (int(p_bl[0]), int(p_bl[1])),
                    (int(p_br[0]), int(p_br[1])),
                    (int(p_tr[0]), int(p_tr[1])),
                    (int(p_tl[0]), int(p_tl[1])),
                ]
                body_col = (255, 220, 220) if tgt.hit_flash > 0.0 else (
                    int(col[0] * 0.42 + 28),
                    int(col[1] * 0.42 + 32),
                    int(col[2] * 0.42 + 40),
                )
                pygame.draw.polygon(surface, body_col, body_pts)
                pygame.draw.lines(surface, col, True, body_pts, 2)

            if p_head:
                hx, hy, depth = p_head
                hr = max(3, int(round(cam.project_radius(tgt.radius, depth))))
                hxi, hyi = int(round(hx)), int(round(hy))
                pygame.draw.circle(surface, (15, 18, 24), (hxi, hyi), hr + 2)
                pygame.draw.circle(surface, col, (hxi, hyi), hr)
                pygame.draw.circle(surface, (245, 252, 255), (hxi, hyi), hr, 1)

                # 残血时在头顶绘制微型血条
                if tgt.hp < tgt.max_hp < 5000:
                    bw = max(20, hr * 3)
                    bx = hxi - bw // 2
                    by = hyi - hr - 10
                    ratio = max(0.0, tgt.hp / max(1, tgt.max_hp))
                    pygame.draw.rect(surface, (20, 24, 30), (bx, by, bw, 4))
                    pygame.draw.rect(surface, ACCENT_RED, (bx, by, int(bw * ratio), 4))

    def _draw_bullet_holes(
        self, surface: pygame.Surface, cam: FPSCameraController, session: DrillSessionController
    ) -> None:
        now_us = session.clock.now_us()
        for bh in session.targets.bullet_holes:
            age_s = (now_us - bh.created_us) / 1_000_000.0
            if age_s > 6.5:
                continue
            proj = cam.project(bh.x, bh.y, bh.z)
            if proj is None:
                continue
            sx, sy, _ = proj
            col = ACCENT_GREEN if bh.headshot else (ACCENT_YELLOW if bh.hit_target else (140, 148, 160))
            pygame.draw.circle(surface, (12, 14, 18), (int(sx), int(sy)), 3)
            pygame.draw.circle(surface, col, (int(sx), int(sy)), 2)

    def _draw_spray_guide(
        self, surface: pygame.Surface, cam: FPSCameraController, session: DrillSessionController
    ) -> None:
        """在压枪/前八发模式显示完整反向抵消轨迹线及实时移动的理想引导点（Ghost Dot）。"""
        pat = session.weapon_sys.preset.recoil_pattern
        if not pat:
            return
        limit = min(len(pat), session.spray_round_limit)
        pts = []
        for i in range(limit):
            # 理想压枪需要把准星放到 anchor + (-pat_yaw, -pat_pitch)
            dyaw = (session.spray_anchor_yaw - pat[i][0]) - cam.yaw
            dpitch = (session.spray_anchor_pitch - pat[i][1]) - cam.pitch
            sx, sy = cam.angle_offset_to_screen(dyaw, dpitch)
            pts.append((int(sx), int(sy)))

        if len(pts) >= 2:
            pygame.draw.lines(surface, (70, 125, 160), False, pts, 2)

        idx = min(limit - 1, int(round(session.weapon_sys.shots_in_spray)))
        gx, gy = pts[idx]
        pygame.draw.circle(surface, (16, 20, 26), (gx, gy), 9)
        pygame.draw.circle(surface, ACCENT_GREEN, (gx, gy), 7, 2)
        pygame.draw.circle(surface, ACCENT_GREEN, (gx, gy), 3)

    def _draw_recent_trajectories(
        self, surface: pygame.Surface, cam: FPSCameraController, session: DrillSessionController
    ) -> None:
        """在屏幕淡留过去 1.8 秒内的拉枪轨迹（蓝=直飞、红=过冲、黄=微调）。"""
        now_us = session.clock.now_us()
        phase_colors = {
            "flick": (56, 205, 255),
            "overshoot": (248, 86, 96),
            "micro": (250, 196, 62),
        }
        for ts, flick in session.metrics.recent_overlay_flicks:
            if now_us - ts > 1_800_000:
                continue
            if len(flick.samples) < 2:
                continue
            for i in range(len(flick.samples) - 1):
                s1 = flick.samples[i]
                s2 = flick.samples[i + 1]
                p1 = cam.angle_offset_to_screen(s1.yaw - cam.render_yaw, s1.pitch - cam.render_pitch)
                p2 = cam.angle_offset_to_screen(s2.yaw - cam.render_yaw, s2.pitch - cam.render_pitch)
                col = phase_colors.get(s2.phase, ACCENT_CYAN)
                pygame.draw.line(surface, col, (int(p1[0]), int(p1[1])), (int(p2[0]), int(p2[1])), 2)

    def _draw_awp_scope(
        self, surface: pygame.Surface, cam: FPSCameraController, session: DrillSessionController
    ) -> None:
        cx = cam.view_x + cam.view_w // 2
        cy = cam.view_y + cam.view_h // 2
        radius = int(min(cam.view_w, cam.view_h) * 0.45)

        # 缓存全黑四边圆环狙击镜遮罩，避免高帧率下每帧分配大 Surface
        cache_key = (cam.view_w, cam.view_h)
        if self._scope_cache_key != cache_key or self._scope_overlay is None:
            overlay = pygame.Surface((cam.view_w, cam.view_h), pygame.SRCALPHA)
            overlay.fill((0, 0, 0, 255))
            pygame.draw.circle(overlay, (0, 0, 0, 0), (cam.view_w // 2, cam.view_h // 2), radius)
            self._scope_overlay = overlay
            self._scope_cache_key = cache_key
        surface.blit(self._scope_overlay, (cam.view_x, cam.view_y))
        pygame.draw.circle(surface, (18, 22, 26), (cx, cy), radius, 3)

        # 十字线（移动超速时变厚模糊提示未停稳）
        line_w = 1 if session.physics.is_accurate else 3
        line_col = (14, 14, 14) if session.physics.is_accurate else (90, 30, 30)
        pygame.draw.line(surface, line_col, (cx - radius, cy), (cx + radius, cy), line_w)
        pygame.draw.line(surface, line_col, (cx, cy - radius), (cx, cy + radius), line_w)
        for step in (30, 60, 90, 120):
            pygame.draw.line(surface, line_col, (cx - 5, cy + step), (cx + 5, cy + step), 1)
            pygame.draw.line(surface, line_col, (cx - 5, cy - step), (cx + 5, cy - step), 1)
            pygame.draw.line(surface, line_col, (cx + step, cy - 5), (cx + step, cy + 5), 1)
            pygame.draw.line(surface, line_col, (cx - step, cy - 5), (cx - step, cy + 5), 1)
