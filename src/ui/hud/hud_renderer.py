"""组件 8A：训练内实时可视化 HUD（CS 准星、按键瀑布图、速度曲线、急停信号与纠错浮窗）。"""

from __future__ import annotations
import math
from typing import Tuple
import pygame

from src.core.models import CrosshairConfig
from src.core.physics.counter_strafe import opposite_combo
from src.game.session.drill_session import DrillSessionController
from src.ui.theme import (
    ACCENT_CYAN,
    ACCENT_GREEN,
    ACCENT_ORANGE,
    ACCENT_RED,
    ACCENT_YELLOW,
    BG_DARK,
    BG_PANEL,
    BORDER_SUBTLE,
    FontManager,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    draw_rect_panel,
)


def draw_cs_crosshair(
    surface: pygame.Surface,
    cx: int,
    cy: int,
    ch: CrosshairConfig,
    dynamic_spread_px: float = 0.0,
    accurate_highlight: bool = False,
) -> None:
    """绘制 CS 风格十字准星（支持长度、粗细、间隙、轮廓、中心点、T字与动态速度扩散）。"""
    color = (60, 255, 150) if accurate_highlight else (ch.color_r, ch.color_g, ch.color_b)
    size = max(1, int(round(ch.size * 2.0)))
    thick = max(1, int(round(ch.thickness)))
    gap = int(round(4.0 + ch.gap + (dynamic_spread_px if ch.dynamic else 0.0)))
    gap = max(0, min(60, gap))
    out = int(round(ch.outline))

    rects = [
        pygame.Rect(cx - gap - size, cy - thick // 2, size, thick),  # 左
        pygame.Rect(cx + gap, cy - thick // 2, size, thick),         # 右
        pygame.Rect(cx - thick // 2, cy + gap, thick, size),         # 下
    ]
    if not ch.t_style:
        rects.append(pygame.Rect(cx - thick // 2, cy - gap - size, thick, size))  # 上

    if out > 0:
        for r in rects:
            pygame.draw.rect(surface, (0, 0, 0), r.inflate(out * 2, out * 2))
    for r in rects:
        pygame.draw.rect(surface, color, r)

    if ch.dot:
        dot_r = pygame.Rect(cx - thick // 2, cy - thick // 2, thick, thick)
        if out > 0:
            pygame.draw.rect(surface, (0, 0, 0), dot_r.inflate(out * 2, out * 2))
        pygame.draw.rect(surface, color, dot_r)


class HUDRenderer:
    """渲染训练界面所有 2D HUD、实时图表与状态覆盖层。"""

    def __init__(self, fonts: FontManager) -> None:
        self.fonts = fonts

    def render(self, surface: pygame.Surface, session: DrillSessionController, fps: float) -> None:
        w, h = surface.get_size()
        cam = session.camera

        # 1. 动态/静态 CS 准星（AWP 开镜时隐藏普通准星）
        if not (session.weapon_sys.preset.has_scope and session.weapon_sys.scope_level > 0):
            cx = cam.view_x + cam.view_w // 2
            cy = cam.view_y + cam.view_h // 2
            spd_ratio = session.physics.speed / max(1.0, session.physics.max_speed)
            dyn_px = spd_ratio * 18.0 + session.weapon_sys.shots_in_spray * 0.45
            acc_hl = (
                session.profile.show_strafe_hints
                and session.drill is not None
                and session.drill.drill_type in ("cs_repeat", "cs_continuous", "strafe_shoot")
                and session.physics.is_accurate
            )
            draw_cs_crosshair(surface, cx, cy, session.profile.crosshair, dyn_px, accurate_highlight=acc_hl)

        # 2. 顶部核心状态栏
        self._draw_top_bar(surface, session, fps)

        # 3. 急停重复训练中心信号与方向指示
        if session.drill and session.drill.drill_type == "cs_repeat" and session.state == "RUNNING":
            self._draw_cs_repeat_widget(surface, session)

        # 4. 静止站桩警告（急停综合模式）
        if session.stationary_warning and session.state == "RUNNING":
            f = self.fonts.get(18, bold=True)
            txt = f.render("请保持持续移动！切勿站桩输出", True, ACCENT_RED)
            surface.blit(txt, txt.get_rect(center=(w // 2, 92)))

        # 5. 手部耐力疲劳保护提醒横幅
        if session.metrics.fatigue_warning_active and session.state == "RUNNING":
            bar = pygame.Rect(w // 2 - 330, 68, 660, 34)
            draw_rect_panel(surface, bar, bg=(58, 28, 22), border=ACCENT_ORANGE, radius=6)
            f = self.fonts.get(14, bold=True)
            t = f.render(session.metrics.fatigue_message, True, (255, 220, 175))
            surface.blit(t, t.get_rect(center=bar.center))

        # 6. 即时纠错/反馈浮窗
        if session.banner is not None:
            age_ms = (session.clock.now_us() - session.banner.created_us) / 1000.0
            if age_ms <= session.banner.duration_ms:
                f = self.fonts.get(17, bold=True)
                surf = f.render(session.banner.text, True, session.banner.color)
                box = surf.get_rect(center=(w // 2, int(h * 0.23))).inflate(28, 12)
                draw_rect_panel(surface, box, bg=(18, 22, 30), border=session.banner.color, radius=6)
                surface.blit(surf, surf.get_rect(center=box.center))

        # 7. 底部实时可视化图表（按键时序瀑布图 + 实时速度曲线）
        show_tl = session.profile.show_input_timeline
        show_vel = session.profile.show_velocity_graph
        if show_tl or show_vel:
            self._draw_bottom_telemetry(surface, session, show_tl, show_vel)

        # 8. 右下角武器/弹药与模式快捷键提示
        self._draw_weapon_and_hints(surface, session)

        # 9. 倒计时 / 套餐休息覆盖层
        if session.state == "COUNTDOWN":
            self._draw_center_overlay(
                surface,
                f"{int(math.ceil(max(0.1, session.countdown_left)))}",
                f"准备开始：{session.drill.name if session.drill else ''}",
                "按 R 随时重开 · 按 Esc 暂停/调参",
            )
        elif session.state == "REST":
            nxt_name = ""
            if session.active_playlist and session.playlist_index + 1 < len(session.active_playlist.items):
                nid = session.active_playlist.items[session.playlist_index + 1].drill_id
                if nid in session.drills_by_id:
                    nxt_name = session.drills_by_id[nid].short_name
            self._draw_center_overlay(
                surface,
                f"{int(math.ceil(max(0.1, session.rest_left)))}s",
                "组间放松休息 —— 轻晃手腕与手指，巩固肌肉记忆",
                f"下一项：{nxt_name}   （按 空格键 立即跳过休息）",
            )

    def _draw_top_bar(self, surface: pygame.Surface, session: DrillSessionController, fps: float) -> None:
        w = surface.get_width()
        bar = pygame.Rect(16, 12, w - 32, 42)
        draw_rect_panel(surface, bar, bg=(18, 22, 30), border=BORDER_SUBTLE, radius=8)

        f_title = self.fonts.get(15, bold=True)
        f_mono = self.fonts.get(15, mono=True)
        f_small = self.fonts.get(12)

        # 左侧：项目名称（若在套餐中显示进度）
        title = session.drill.short_name if session.drill else ""
        if session.active_playlist:
            title = f"[套餐 {session.playlist_index + 1}/{len(session.active_playlist.items)}] {title}"
        surface.blit(f_title.render(title, True, TEXT_PRIMARY), (bar.x + 14, bar.y + 10))

        # 中央：剩余时间 + 击杀/完成进度 + 命中率
        left_sec = max(0.0, session.session_duration_limit - session.elapsed_sec)
        mins, secs = divmod(int(math.ceil(left_sec)), 60)
        time_str = f"{mins:02d}:{secs:02d}"

        shots = len(session.metrics.shots)
        hits = sum(1 for s in session.metrics.shots if s.hit)
        acc = (hits / shots * 100.0) if shots > 0 else 0.0

        if session.drill and session.drill.drill_type == "mouse_control":
            tot, core, smooth = session.metrics.current_mc_stats
            pat_map = {"horizontal": "水平匀速", "figure8": "8字曲线", "arc": "平滑弧线"}
            pat_lbl = pat_map.get(session.mc_active_pattern, "综合")
            mid_txt = f"剩余 {time_str}   |   在靶 {tot:.0f}%   |   锁心 {core:.0f}%   |   平滑度 {smooth:.0f}   |   {pat_lbl}"
        elif session.drill and session.drill.target_reps > 0:
            mid_txt = f"剩余 {time_str}   |   进度 {session.reps_done}/{session.drill.target_reps}   |   击杀 {session.kills}   |   命中 {acc:.0f}%"
        else:
            mid_txt = f"剩余 {time_str}   |   击杀 {session.kills}   |   命中 {acc:.0f}%"

        mid_surf = f_mono.render(mid_txt, True, ACCENT_CYAN)
        surface.blit(mid_surf, mid_surf.get_rect(center=(bar.centerx, bar.centery)))

        # 右侧：实时 FPS 与物理 tickrate
        right_txt = f"{int(fps)} FPS · {session.profile.tickrate}Hz"
        rs = f_small.render(right_txt, True, TEXT_SECONDARY)
        surface.blit(rs, (bar.right - rs.get_width() - 14, bar.y + 13))

    def _draw_cs_repeat_widget(self, surface: pygame.Surface, session: DrillSessionController) -> None:
        w, h = surface.get_size()
        cam = session.camera
        cx = cam.view_x + cam.view_w // 2
        cy = cam.view_y + cam.view_h // 2
        opp = "+".join(opposite_combo(session.repeat_dir))
        req_fire = session.cs_repeat_require_fire

        # 1. 顶部轻量模式状态条（不抢视觉焦点）
        mode_lbl = "遇敌急停 + 同步开火" if req_fire else "纯按键急停（免开火）"
        bar = pygame.Rect(w // 2 - 190, 62, 380, 28)
        draw_rect_panel(surface, bar, bg=(18, 24, 32), border=BORDER_SUBTLE, radius=6)
        st_txt = f"{mode_lbl}   |   当前方向: {session.repeat_dir} → 反按 {opp}"
        st_s = self.fonts.get(12, bold=True).render(st_txt, True, TEXT_SECONDARY)
        surface.blit(st_s, st_s.get_rect(center=bar.center))

        # 2. 准星邻域方向指示（眼睛全程无需离开准星与靶道）
        f_dir = self.fonts.get(16, bold=True, mono=True)
        if session.repeat_phase == "stop_signal":
            ring_col = ACCENT_GREEN if session.physics.is_accurate else ACCENT_RED
            pygame.draw.circle(surface, ring_col, (cx, cy), 24, 2)
            cue_txt = f"反按 {opp} + 开火!" if req_fire else f"反按 {opp} 急停!"
            cs = f_dir.render(cue_txt, True, ring_col)
            surface.blit(cs, cs.get_rect(center=(cx, cy - 38)))
        elif session.repeat_phase in ("wait_move", "holding"):
            d_col = ACCENT_GREEN if session.repeat_phase == "holding" else ACCENT_CYAN
            dx_off = -56 if "A" in session.repeat_dir else (56 if "D" in session.repeat_dir else 0)
            dy_off = -42 if "W" in session.repeat_dir else (42 if "S" in session.repeat_dir else 0)
            if dx_off == 0 and dy_off == 0:
                dy_off = -42
            arrow = {
                "A": "◀ A", "D": "D ▶", "W": "▲ W", "S": "▼ S",
                "WA": "↖ WA", "WD": "↗ WD", "SA": "↙ SA", "SD": "↘ SD",
            }.get(session.repeat_dir, session.repeat_dir)
            ds = f_dir.render(arrow, True, d_col)
            surface.blit(ds, ds.get_rect(center=(cx + dx_off, cy + dy_off)))

        # 3. 准星正下方紧凑精准速度条（绿区 = <34% 精准开火窗口）
        bar_w = 136
        bar_h = 6
        bx = cx - bar_w // 2
        by = cy + 32
        max_spd = max(100.0, session.physics.max_speed)
        spd_ratio = min(1.0, session.physics.speed / max_spd)
        acc_ratio = min(1.0, session.physics.accurate_threshold / max_spd)

        pygame.draw.rect(surface, (18, 22, 28), (bx - 1, by - 1, bar_w + 2, bar_h + 2), border_radius=3)
        # 绿色精准窗口底色
        acc_w = int(bar_w * acc_ratio)
        pygame.draw.rect(surface, (24, 66, 46), (bx, by, acc_w, bar_h), border_radius=2)
        # 当前速度填充条
        fill_col = ACCENT_GREEN if session.physics.is_accurate else ACCENT_ORANGE
        fill_w = max(2, int(bar_w * spd_ratio)) if session.physics.speed > 2.0 else 0
        if fill_w > 0:
            pygame.draw.rect(surface, fill_col, (bx, by, fill_w, bar_h), border_radius=2)
        # 34% 精准阈值刻度线
        pygame.draw.line(surface, ACCENT_GREEN, (bx + acc_w, by - 2), (bx + acc_w, by + bar_h + 2), 1)

    def _draw_bottom_telemetry(
        self, surface: pygame.Surface, session: DrillSessionController, show_tl: bool, show_vel: bool
    ) -> None:
        w, h = surface.get_size()
        panel_h = 118
        y = h - panel_h - 14

        if show_tl and show_vel:
            tl_w = min(440, int(w * 0.36))
            vel_w = min(340, int(w * 0.28))
            gap = 14
            start_x = (w - (tl_w + vel_w + gap)) // 2
            self._draw_input_timeline(surface, pygame.Rect(start_x, y, tl_w, panel_h), session)
            self._draw_velocity_graph(surface, pygame.Rect(start_x + tl_w + gap, y, vel_w, panel_h), session)
        elif show_tl:
            tl_w = min(500, int(w * 0.44))
            self._draw_input_timeline(surface, pygame.Rect((w - tl_w) // 2, y, tl_w, panel_h), session)
        elif show_vel:
            vel_w = min(400, int(w * 0.36))
            self._draw_velocity_graph(surface, pygame.Rect((w - vel_w) // 2, y, vel_w, panel_h), session)

    def _draw_input_timeline(
        self, surface: pygame.Surface, rect: pygame.Rect, session: DrillSessionController
    ) -> None:
        draw_rect_panel(surface, rect, bg=(16, 20, 27), border=BORDER_SUBTLE, radius=8)
        f_hdr = self.fonts.get(12, bold=True)
        f_key = self.fonts.get(12, mono=True)

        surface.blit(f_hdr.render("按键时序瀑布图 (3.2s)", True, TEXT_PRIMARY), (rect.x + 10, rect.y + 6))
        legend = self.fonts.get(11).render("红=重叠  黄=空窗  绿/红线=开火", True, TEXT_MUTED)
        surface.blit(legend, (rect.right - legend.get_width() - 10, rect.y + 7))

        window_us = 3_200_000
        now_us = session.clock.now_us()
        start_us = now_us - window_us
        snap = session.input_mgr.snapshot_timeline(window_us=window_us, now_us=now_us)

        chart_x = rect.x + 48
        chart_w = rect.width - 58
        chart_y = rect.y + 26
        keys = ("W", "A", "S", "D", "FIRE")
        row_h = 16

        def t_to_x(t_us: int) -> int:
            ratio = (t_us - start_us) / window_us
            return chart_x + int(max(0.0, min(1.0, ratio)) * chart_w)

        # 绘制轨道背景与按键持续条
        for idx, k in enumerate(keys):
            ry = chart_y + idx * row_h
            active = session.input_mgr.keys_down.get(k, False)
            lbl_col = ACCENT_CYAN if active else TEXT_SECONDARY
            surface.blit(f_key.render(k, True, lbl_col), (rect.x + 10, ry))
            pygame.draw.rect(surface, (24, 29, 38), (chart_x, ry + 2, chart_w, row_h - 4), border_radius=2)

            bar_col = (240, 180, 62) if k == "FIRE" else (62, 168, 232)
            for s_us, e_us in snap["spans"][k]:
                x1, x2 = t_to_x(s_us), t_to_x(e_us)
                bw = max(2, x2 - x1)
                pygame.draw.rect(surface, bar_col, (x1, ry + 2, bw, row_h - 4), border_radius=2)

        # 高亮 AD 与 WS 重叠区（红）与空窗区（黄）
        for ov_list, y_top, h_band in (
            (snap["ad_overlaps"], chart_y + 1 * row_h + 2, row_h * 3 - 4),
            (snap["ws_overlaps"], chart_y + 0 * row_h + 2, row_h * 3 - 4),
        ):
            for s_us, e_us in ov_list:
                x1, x2 = t_to_x(s_us), t_to_x(e_us)
                pygame.draw.rect(surface, ACCENT_RED, (x1, y_top, max(2, x2 - x1), 4))

        for gap_list, y_line in (
            (snap["ad_gaps"], chart_y + 3 * row_h + 1),
            (snap["ws_gaps"], chart_y + 2 * row_h + 1),
        ):
            for s_us, e_us in gap_list:
                x1, x2 = t_to_x(s_us), t_to_x(e_us)
                pygame.draw.rect(surface, ACCENT_YELLOW, (x1, y_line, max(2, x2 - x1), 3))

        # 竖贯开火标记线
        for t_us, is_acc, _ in snap["fires"]:
            fx = t_to_x(t_us)
            col = ACCENT_GREEN if is_acc else ACCENT_RED
            pygame.draw.line(surface, col, (fx, chart_y), (fx, chart_y + len(keys) * row_h), 2)

    def _draw_velocity_graph(
        self, surface: pygame.Surface, rect: pygame.Rect, session: DrillSessionController
    ) -> None:
        draw_rect_panel(surface, rect, bg=(16, 20, 27), border=BORDER_SUBTLE, radius=8)
        f_hdr = self.fonts.get(12, bold=True)
        f_num = self.fonts.get(15, bold=True, mono=True)
        f_small = self.fonts.get(11, mono=True)

        spd = session.physics.speed
        max_spd = max(100.0, session.physics.max_speed)
        thresh = session.physics.accurate_threshold
        is_acc = session.physics.is_accurate

        surface.blit(f_hdr.render("移速曲线 & 急停精准窗", True, TEXT_PRIMARY), (rect.x + 10, rect.y + 6))
        spd_col = ACCENT_GREEN if is_acc else ACCENT_ORANGE
        spd_txt = f_num.render(f"{spd:5.1f} u/s", True, spd_col)
        surface.blit(spd_txt, (rect.right - spd_txt.get_width() - 10, rect.y + 4))

        gx = rect.x + 10
        gy = rect.y + 28
        gw = rect.width - 20
        gh = rect.height - 38
        pygame.draw.rect(surface, (22, 27, 35), (gx, gy, gw, gh), border_radius=4)

        # 精准阈值带（底部 0 ~ 34% 涂淡淡绿底）
        thresh_ratio = min(1.0, thresh / max_spd)
        acc_h = int(gh * thresh_ratio)
        acc_y = gy + gh - acc_h
        pygame.draw.rect(surface, (20, 52, 38), (gx, acc_y, gw, acc_h))
        pygame.draw.line(surface, ACCENT_GREEN, (gx, acc_y), (gx + gw, acc_y), 1)
        surface.blit(f_small.render(f"精准<{thresh:.0f}", True, ACCENT_GREEN), (gx + 4, acc_y - 13))

        # 绘制过去 3.2 秒速度折线
        window_us = 3_200_000
        now_us = session.clock.now_us()
        start_us = now_us - window_us
        pts = []
        for s in session.physics.velocity_history:
            if s.timestamp_us < start_us:
                continue
            rx = (s.timestamp_us - start_us) / window_us
            ry = min(1.0, s.speed / max_spd)
            px = gx + int(rx * gw)
            py = gy + gh - int(ry * gh)
            pts.append((px, py))

        if len(pts) >= 2:
            pygame.draw.lines(surface, ACCENT_CYAN, False, pts, 2)

    def _draw_weapon_and_hints(self, surface: pygame.Surface, session: DrillSessionController) -> None:
        w, h = surface.get_size()
        f_wep = self.fonts.get(15, bold=True)
        f_hint = self.fonts.get(12)

        wp = session.weapon_sys.preset
        if session.drill and session.drill.drill_type in ("spray_control", "burst_8"):
            ammo_txt = f"{wp.name}   弹药 {session.weapon_sys.ammo}/{wp.magazine_size} · 本轮 {session.spray_round_shots}/{session.spray_round_limit}"
        elif session.drill and session.drill.drill_type == "mouse_control":
            ammo_txt = "平滑控枪模式（按住左键可开启锁定节拍音）"
        else:
            ammo_txt = f"{wp.name}   弹药 {session.weapon_sys.ammo}/{wp.magazine_size}"
        s_wep = f_wep.render(ammo_txt, True, TEXT_PRIMARY)
        surface.blit(s_wep, (w - s_wep.get_width() - 20, h - 46))

        extra = ""
        if session.drill:
            if session.drill.drill_type in ("spray_control", "burst_8"):
                extra = "G 切辅助档位 · "
            elif session.drill.drill_type == "headshot_line":
                extra = "G 开关爆头线 · "
            elif session.drill.drill_type == "cs_repeat":
                extra = "G 切开火/纯按键 · "
            elif session.drill.drill_type == "micro_adjust":
                extra = "G 切全向/爆头微调 · "
            elif session.drill.drill_type == "mouse_control":
                extra = "G 切轨迹模式 · "
            elif wp.has_scope:
                extra = "右键 单/双倍开镜 · "
        hint_str = f"{extra}1-6 切枪 · R 重开 · Esc 暂停"
        s_hint = f_hint.render(hint_str, True, TEXT_MUTED)
        surface.blit(s_hint, (w - s_hint.get_width() - 20, h - 24))

    def _draw_center_overlay(self, surface: pygame.Surface, big_text: str, sub_text: str, foot_text: str) -> None:
        w, h = surface.get_size()
        veil = pygame.Surface((w, h), pygame.SRCALPHA)
        veil.fill((10, 12, 16, 155))
        surface.blit(veil, (0, 0))

        box = pygame.Rect(w // 2 - 280, h // 2 - 110, 560, 220)
        draw_rect_panel(surface, box, bg=BG_DARK, border=ACCENT_CYAN, radius=12, border_width=2)

        t_big = self.fonts.get(54, bold=True, mono=True).render(big_text, True, ACCENT_CYAN)
        t_sub = self.fonts.get(18, bold=True).render(sub_text, True, TEXT_PRIMARY)
        t_foot = self.fonts.get(13).render(foot_text, True, TEXT_SECONDARY)

        surface.blit(t_big, t_big.get_rect(center=(box.centerx, box.y + 72)))
        surface.blit(t_sub, t_sub.get_rect(center=(box.centerx, box.y + 140)))
        surface.blit(t_foot, t_foot.get_rect(center=(box.centerx, box.y + 182)))
