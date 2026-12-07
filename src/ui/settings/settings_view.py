"""系统设置面板（CS 灵敏度/FOV/准星实时预览与控制台指令导入）与训练暂停原地调参层。"""

from __future__ import annotations
from typing import Dict, Optional, Tuple
import pygame

from src.core.models import UserProfile
from src.storage.persistence import PersistenceService
from src.ui.hud.hud_renderer import draw_cs_crosshair
from src.ui.theme import (
    ACCENT_CYAN,
    ACCENT_GREEN,
    ACCENT_RED,
    ACCENT_YELLOW,
    BG_CARD,
    BG_DARK,
    BG_PANEL,
    BORDER_SUBTLE,
    FontManager,
    TARGET_COLORS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    draw_button,
    draw_rect_panel,
)


def _read_clipboard_text() -> str:
    try:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        txt = r.clipboard_get()
        r.destroy()
        return str(txt)
    except Exception:
        return ""


class SettingsView:
    """全屏系统设置页：所有修改即时热保存并同步到相机/音频。"""

    def __init__(self, fonts: FontManager) -> None:
        self.fonts = fonts
        self._btns: Dict[str, pygame.Rect] = {}
        self.notice: str = ""

    def handle_click(self, pos: Tuple[int, int], profile: UserProfile, storage: PersistenceService) -> Optional[str]:
        changed = False
        for key, rect in self._btns.items():
            if not rect.collidepoint(pos):
                continue
            if key == "back":
                return "back"

            # 鼠标与视角设置
            if key == "dpi_dec":
                profile.dpi = max(200, profile.dpi - 100); changed = True
            elif key == "dpi_inc":
                profile.dpi = min(6400, profile.dpi + 100); changed = True
            elif key == "sens_dec2":
                profile.sensitivity = round(max(0.1, profile.sensitivity - 0.10), 2); changed = True
            elif key == "sens_dec":
                profile.sensitivity = round(max(0.1, profile.sensitivity - 0.02), 2); changed = True
            elif key == "sens_inc":
                profile.sensitivity = round(min(10.0, profile.sensitivity + 0.02), 2); changed = True
            elif key == "sens_inc2":
                profile.sensitivity = round(min(10.0, profile.sensitivity + 0.10), 2); changed = True
            elif key == "zoom_dec":
                profile.zoom_sensitivity_ratio = round(max(0.2, profile.zoom_sensitivity_ratio - 0.05), 2); changed = True
            elif key == "zoom_inc":
                profile.zoom_sensitivity_ratio = round(min(2.0, profile.zoom_sensitivity_ratio + 0.05), 2); changed = True
            elif key.startswith("aspect:"):
                profile.aspect_mode = key.split(":", 1)[1]; changed = True
            elif key.startswith("tick:"):
                profile.tickrate = int(key.split(":", 1)[1]); changed = True
            elif key.startswith("fps:"):
                profile.fps_cap = int(key.split(":", 1)[1]); changed = True

            # 视觉与 HUD 开关
            elif key.startswith("tcol:"):
                profile.target_color_name = key.split(":", 1)[1]; changed = True
            elif key.startswith("wall:"):
                profile.wall_theme = key.split(":", 1)[1]; changed = True
            elif key == "tog_timeline":
                profile.show_input_timeline = not profile.show_input_timeline; changed = True
            elif key == "tog_vel":
                profile.show_velocity_graph = not profile.show_velocity_graph; changed = True
            elif key == "tog_hints":
                profile.show_strafe_hints = not profile.show_strafe_hints; changed = True
            elif key == "tog_traj":
                profile.show_trajectory_overlay = not profile.show_trajectory_overlay; changed = True
            elif key == "tog_cue":
                profile.strafe_sound_cue = not profile.strafe_sound_cue; changed = True
            elif key == "tog_softgun":
                profile.soft_gun_sound = not profile.soft_gun_sound; changed = True
            elif key == "vol_dec":
                profile.master_volume = round(max(0.0, profile.master_volume - 0.1), 2); changed = True
            elif key == "vol_inc":
                profile.master_volume = round(min(1.0, profile.master_volume + 0.1), 2); changed = True
            elif key == "cd_dec":
                profile.countdown_sec = max(0, profile.countdown_sec - 1); changed = True
            elif key == "cd_inc":
                profile.countdown_sec = min(5, profile.countdown_sec + 1); changed = True

            # 准星定制
            elif key == "ch_size_dec":
                profile.crosshair.size = round(max(0.5, profile.crosshair.size - 0.5), 1); changed = True
            elif key == "ch_size_inc":
                profile.crosshair.size = round(min(14.0, profile.crosshair.size + 0.5), 1); changed = True
            elif key == "ch_thick_dec":
                profile.crosshair.thickness = round(max(1.0, profile.crosshair.thickness - 0.5), 1); changed = True
            elif key == "ch_thick_inc":
                profile.crosshair.thickness = round(min(5.0, profile.crosshair.thickness + 0.5), 1); changed = True
            elif key == "ch_gap_dec":
                profile.crosshair.gap = round(max(-6.0, profile.crosshair.gap - 1.0), 1); changed = True
            elif key == "ch_gap_inc":
                profile.crosshair.gap = round(min(10.0, profile.crosshair.gap + 1.0), 1); changed = True
            elif key == "ch_out_tog":
                profile.crosshair.outline = 0.0 if profile.crosshair.outline > 0 else 1.0; changed = True
            elif key == "ch_dot_tog":
                profile.crosshair.dot = not profile.crosshair.dot; changed = True
            elif key == "ch_t_tog":
                profile.crosshair.t_style = not profile.crosshair.t_style; changed = True
            elif key == "ch_dyn_tog":
                profile.crosshair.dynamic = not profile.crosshair.dynamic; changed = True
            elif key.startswith("chcol:"):
                cname = key.split(":", 1)[1]
                r, g, b = TARGET_COLORS[cname]
                profile.crosshair.color_r, profile.crosshair.color_g, profile.crosshair.color_b = r, g, b
                changed = True
            elif key == "ch_import":
                clip = _read_clipboard_text()
                cnt = profile.crosshair.apply_cs_console_string(clip)
                if cnt > 0:
                    self.notice = f"成功导入 {cnt} 项 CS 准星参数！"
                    changed = True
                else:
                    self.notice = "剪贴板未检测到 cl_crosshair* 指令，请复制 CS 准星控制台参数后再试"

        if changed:
            storage.save_profile(profile)
            return "updated"
        return None

    def render(self, surface: pygame.Surface, profile: UserProfile, mouse_pos: Tuple[int, int]) -> None:
        w, h = surface.get_size()
        surface.fill(BG_DARK)
        self._btns.clear()
        pad = 20

        # 顶栏
        hdr = pygame.Rect(pad, 14, w - pad * 2, 52)
        draw_rect_panel(surface, hdr, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)
        rb = pygame.Rect(hdr.x + 12, hdr.y + 10, 96, 32)
        draw_button(surface, rb, "← 返回", self.fonts.get(13, bold=True), mouse_pos)
        self._btns["back"] = rb
        surface.blit(self.fonts.get(19, bold=True).render("系统设置 · CS 手感与准星校准", True, TEXT_PRIMARY), (rb.right + 18, hdr.y + 13))

        edpi_str = f"当前 eDPI: {profile.edpi:.0f}   |   360° 移动距离: {profile.cm_per_360:.2f} cm   |   m_yaw: {profile.m_yaw}"
        es = self.fonts.get(13, mono=True).render(edpi_str, True, ACCENT_CYAN)
        surface.blit(es, (hdr.right - es.get_width() - 18, hdr.y + 18))

        # 左右两栏面板
        col_y = hdr.bottom + 14
        col_h = h - col_y - 20
        left_w = int((w - pad * 3) * 0.54)
        right_w = w - pad * 3 - left_w

        left = pygame.Rect(pad, col_y, left_w, col_h)
        right = pygame.Rect(left.right + pad, col_y, right_w, col_h)

        self._draw_left_core_settings(surface, left, profile, mouse_pos)
        self._draw_right_crosshair_settings(surface, right, profile, mouse_pos)

    def _draw_stepper_row(
        self,
        surface: pygame.Surface,
        x: int,
        y: int,
        label: str,
        value_str: str,
        dec_key: str,
        inc_key: str,
        mouse_pos: Tuple[int, int],
        extra_dec: Optional[Tuple[str, str]] = None,
        extra_inc: Optional[Tuple[str, str]] = None,
    ) -> None:
        f_lbl = self.fonts.get(14)
        f_val = self.fonts.get(14, bold=True, mono=True)
        f_btn = self.fonts.get(13, bold=True)

        surface.blit(f_lbl.render(label, True, TEXT_PRIMARY), (x, y + 5))
        bx = x + 190
        if extra_dec:
            r = pygame.Rect(bx, y, 42, 28)
            draw_button(surface, r, extra_dec[1], f_btn, mouse_pos, radius=5)
            self._btns[extra_dec[0]] = r
            bx += 46

        rd = pygame.Rect(bx, y, 36, 28)
        draw_button(surface, rd, "-", f_btn, mouse_pos, radius=5)
        self._btns[dec_key] = rd
        bx += 42

        val_r = pygame.Rect(bx, y, 86, 28)
        draw_rect_panel(surface, val_r, bg=BG_CARD, border=BORDER_SUBTLE, radius=5)
        vt = f_val.render(value_str, True, ACCENT_CYAN)
        surface.blit(vt, vt.get_rect(center=val_r.center))
        bx += 92

        ri = pygame.Rect(bx, y, 36, 28)
        draw_button(surface, ri, "+", f_btn, mouse_pos, radius=5)
        self._btns[inc_key] = ri
        bx += 42

        if extra_inc:
            r = pygame.Rect(bx, y, 42, 28)
            draw_button(surface, r, extra_inc[1], f_btn, mouse_pos, radius=5)
            self._btns[extra_inc[0]] = r

    def _draw_left_core_settings(
        self, surface: pygame.Surface, rect: pygame.Rect, profile: UserProfile, mouse_pos: Tuple[int, int]
    ) -> None:
        draw_rect_panel(surface, rect, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)
        x = rect.x + 18
        y = rect.y + 16
        f_sec = self.fonts.get(15, bold=True)
        f_btn = self.fonts.get(12)

        surface.blit(f_sec.render("一、鼠标灵敏度与 CS 视角物理", True, ACCENT_CYAN), (x, y))
        y += 32

        self._draw_stepper_row(surface, x, y, "鼠标 DPI", str(profile.dpi), "dpi_dec", "dpi_inc", mouse_pos)
        y += 38
        self._draw_stepper_row(
            surface, x, y, "CS 游戏内灵敏度", f"{profile.sensitivity:.2f}",
            "sens_dec", "sens_inc", mouse_pos,
            extra_dec=("sens_dec2", "-0.1"), extra_inc=("sens_inc2", "+0.1"),
        )
        y += 38
        self._draw_stepper_row(
            surface, x, y, "AWP 开镜灵敏度倍率", f"{profile.zoom_sensitivity_ratio:.2f}",
            "zoom_dec", "zoom_inc", mouse_pos,
        )
        y += 42

        # 纵横比 / FOV
        surface.blit(self.fonts.get(14).render("纵横比与 FOV 模式", True, TEXT_PRIMARY), (x, y + 4))
        ax = x + 190
        for code, lbl in (("16:9", "16:9"), ("16:10", "16:10"), ("4:3_stretched", "4:3拉伸"), ("4:3_blackbars", "4:3黑边")):
            r = pygame.Rect(ax, y, 74, 28)
            draw_button(surface, r, lbl, f_btn, mouse_pos, active=(profile.aspect_mode == code), radius=5)
            self._btns[f"aspect:{code}"] = r
            ax += 80
        y += 40

        # Tickrate & FPS
        surface.blit(self.fonts.get(14).render("物理 Tick / 帧率上限", True, TEXT_PRIMARY), (x, y + 4))
        tx = x + 190
        for tk_v in (64, 128):
            r = pygame.Rect(tx, y, 56, 28)
            draw_button(surface, r, f"{tk_v}Hz", f_btn, mouse_pos, active=(profile.tickrate == tk_v), radius=5)
            self._btns[f"tick:{tk_v}"] = r
            tx += 62
        tx += 8
        for fv, fl in ((144, "144"), (240, "240"), (360, "360"), (0, "无上限")):
            r = pygame.Rect(tx, y, 52, 28)
            draw_button(surface, r, fl, f_btn, mouse_pos, active=(profile.fps_cap == fv), radius=5)
            self._btns[f"fps:{fv}"] = r
            tx += 57

        y += 50
        surface.blit(f_sec.render("二、靶场视觉、HUD 与音效偏好", True, ACCENT_CYAN), (x, y))
        y += 32

        # 靶标配色
        surface.blit(self.fonts.get(14).render("高对比度靶标颜色", True, TEXT_PRIMARY), (x, y + 4))
        cx = x + 190
        for cname, lbl in (("cyan", "亮青"), ("green", "荧光绿"), ("magenta", "洋红"), ("red", "纯红"), ("yellow", "亮黄")):
            r = pygame.Rect(cx, y, 58, 28)
            draw_button(surface, r, lbl, f_btn, mouse_pos, active=(profile.target_color_name == cname), radius=5)
            self._btns[f"tcol:{cname}"] = r
            cx += 64
        y += 38

        # 墙面主题
        surface.blit(self.fonts.get(14).render("靶场环境墙面主题", True, TEXT_PRIMARY), (x, y + 4))
        wx = x + 190
        for wcode, wlbl in (("grid_dark", "极简暗网格"), ("concrete", "浅灰水泥"), ("warm_sand", "沙色质感")):
            r = pygame.Rect(wx, y, 94, 28)
            draw_button(surface, r, wlbl, f_btn, mouse_pos, active=(profile.wall_theme == wcode), radius=5)
            self._btns[f"wall:{wcode}"] = r
            wx += 100
        y += 42

        # HUD 开关 2x3
        toggles = [
            ("tog_timeline", "按键时序瀑布图", profile.show_input_timeline),
            ("tog_vel", "实时速度阈值曲线", profile.show_velocity_graph),
            ("tog_hints", "急停纠错提示与变色", profile.show_strafe_hints),
            ("tog_traj", "实时淡出拉枪轨迹", profile.show_trajectory_overlay),
            ("tog_cue", "进入精准窗微提示音", profile.strafe_sound_cue),
            ("tog_softgun", "柔和防疲劳枪声", profile.soft_gun_sound),
        ]
        tw = (rect.width - 52) // 2
        for idx, (k, lbl, val) in enumerate(toggles):
            rx = x + (idx % 2) * (tw + 14)
            ry = y + (idx // 2) * 34
            r = pygame.Rect(rx, ry, tw, 28)
            draw_button(surface, r, f"{lbl}：{'开' if val else '关'}", f_btn, mouse_pos, active=val, radius=5)
            self._btns[k] = r
        y += 112

        self._draw_stepper_row(surface, x, y, "主音量", f"{int(profile.master_volume * 100)}%", "vol_dec", "vol_inc", mouse_pos)
        y += 36
        self._draw_stepper_row(surface, x, y, "开始前倒计时", f"{profile.countdown_sec} 秒", "cd_dec", "cd_inc", mouse_pos)

    def _draw_right_crosshair_settings(
        self, surface: pygame.Surface, rect: pygame.Rect, profile: UserProfile, mouse_pos: Tuple[int, int]
    ) -> None:
        draw_rect_panel(surface, rect, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)
        x = rect.x + 18
        y = rect.y + 16
        ch = profile.crosshair

        surface.blit(self.fonts.get(15, bold=True).render("三、CS 准星全兼容定制与实时预览", True, ACCENT_CYAN), (x, y))
        y += 32

        # 准星预览窗口
        preview = pygame.Rect(x, y, rect.width - 36, 130)
        draw_rect_panel(surface, preview, bg=(34, 40, 48), border=BORDER_SUBTLE, radius=8)
        # 背景小参考网格
        for gx in range(preview.x + 20, preview.right, 24):
            pygame.draw.line(surface, (42, 48, 58), (gx, preview.y + 2), (gx, preview.bottom - 2), 1)
        for gy in range(preview.y + 20, preview.bottom, 24):
            pygame.draw.line(surface, (42, 48, 58), (preview.x + 2, gy), (preview.right - 2, gy), 1)
        draw_cs_crosshair(surface, preview.centerx, preview.centery, ch, dynamic_spread_px=0.0)
        surface.blit(self.fonts.get(11).render("实时预览（1:1 像素渲染）", True, TEXT_MUTED), (preview.x + 10, preview.y + 8))

        y = preview.bottom + 16
        self._draw_stepper_row(surface, x, y, "准星长度 (size)", f"{ch.size:.1f}", "ch_size_dec", "ch_size_inc", mouse_pos)
        y += 36
        self._draw_stepper_row(surface, x, y, "准星粗细 (thickness)", f"{ch.thickness:.1f}", "ch_thick_dec", "ch_thick_inc", mouse_pos)
        y += 36
        self._draw_stepper_row(surface, x, y, "中心间隙 (gap)", f"{ch.gap:.1f}", "ch_gap_dec", "ch_gap_inc", mouse_pos)
        y += 42

        f_btn = self.fonts.get(12)
        toggles = [
            ("ch_out_tog", f"外轮廓：{'开' if ch.outline > 0 else '关'}", ch.outline > 0),
            ("ch_dot_tog", f"中心点：{'开' if ch.dot else '关'}", ch.dot),
            ("ch_t_tog", f"T 字准星：{'开' if ch.t_style else '关'}", ch.t_style),
            ("ch_dyn_tog", f"动态扩散：{'开' if ch.dynamic else '关'}", ch.dynamic),
        ]
        tw = (rect.width - 52) // 2
        for idx, (k, lbl, val) in enumerate(toggles):
            r = pygame.Rect(x + (idx % 2) * (tw + 14), y + (idx // 2) * 34, tw, 28)
            draw_button(surface, r, lbl, f_btn, mouse_pos, active=val, radius=5)
            self._btns[k] = r
        y += 78

        surface.blit(self.fonts.get(13).render("准星预设配色", True, TEXT_SECONDARY), (x, y + 4))
        cx = x + 110
        for cname, lbl in (("green", "经典绿"), ("cyan", "青色"), ("yellow", "亮黄"), ("red", "纯红"), ("magenta", "洋红")):
            r = pygame.Rect(cx, y, 60, 28)
            draw_button(surface, r, lbl, f_btn, mouse_pos, radius=5)
            self._btns[f"chcol:{cname}"] = r
            cx += 65
        y += 44

        # 一键从剪贴板导入 CS 准星参数
        r_imp = pygame.Rect(x, y, rect.width - 36, 36)
        draw_button(surface, r_imp, "从剪贴板导入 CS 准星控制台参数 (cl_crosshair*)", self.fonts.get(13, bold=True), mouse_pos, primary=True)
        self._btns["ch_import"] = r_imp

        if self.notice:
            y += 44
            surface.blit(self.fonts.get(12).render(self.notice, True, ACCENT_GREEN if "成功" in self.notice else ACCENT_YELLOW), (x, y))


class PauseOverlayView:
    """训练中按 Esc 弹出的半透明暂停与原地微调浮层。"""

    def __init__(self, fonts: FontManager) -> None:
        self.fonts = fonts
        self._btns: Dict[str, pygame.Rect] = {}

    def handle_click(self, pos: Tuple[int, int], profile: UserProfile, storage: PersistenceService) -> Optional[str]:
        for k, r in self._btns.items():
            if not r.collidepoint(pos):
                continue
            if k in ("resume", "restart", "finish", "menu"):
                return k
            if k == "sens_dec":
                profile.sensitivity = round(max(0.1, profile.sensitivity - 0.05), 2)
                storage.save_profile(profile)
                return "updated"
            if k == "sens_inc":
                profile.sensitivity = round(min(10.0, profile.sensitivity + 0.05), 2)
                storage.save_profile(profile)
                return "updated"
            if k == "tog_tl":
                profile.show_input_timeline = not profile.show_input_timeline
                storage.save_profile(profile)
                return "updated"
            if k == "tog_vel":
                profile.show_velocity_graph = not profile.show_velocity_graph
                storage.save_profile(profile)
                return "updated"
        return None

    def render(self, surface: pygame.Surface, profile: UserProfile, mouse_pos: Tuple[int, int]) -> None:
        w, h = surface.get_size()
        self._btns.clear()

        veil = pygame.Surface((w, h), pygame.SRCALPHA)
        veil.fill((8, 10, 14, 175))
        surface.blit(veil, (0, 0))

        box = pygame.Rect(w // 2 - 210, h // 2 - 185, 420, 370)
        draw_rect_panel(surface, box, bg=BG_PANEL, border=ACCENT_CYAN, radius=12, border_width=2)

        t = self.fonts.get(22, bold=True).render("训练已暂停", True, TEXT_PRIMARY)
        surface.blit(t, t.get_rect(center=(box.centerx, box.y + 34)))

        # 原地快调灵敏度与 HUD
        y = box.y + 68
        f_sm = self.fonts.get(13)
        surface.blit(f_sm.render(f"灵敏度 ({profile.sensitivity:.2f} · eDPI {profile.edpi:.0f})", True, TEXT_SECONDARY), (box.x + 26, y + 6))
        r_sd = pygame.Rect(box.right - 122, y, 44, 28)
        r_si = pygame.Rect(box.right - 70, y, 44, 28)
        draw_button(surface, r_sd, "-0.05", self.fonts.get(12), mouse_pos, radius=5)
        draw_button(surface, r_si, "+0.05", self.fonts.get(12), mouse_pos, radius=5)
        self._btns["sens_dec"] = r_sd
        self._btns["sens_inc"] = r_si

        y += 40
        r_tl = pygame.Rect(box.x + 26, y, 178, 30)
        r_vl = pygame.Rect(box.x + 216, y, 178, 30)
        draw_button(surface, r_tl, f"瀑布图：{'开' if profile.show_input_timeline else '关'}", self.fonts.get(12), mouse_pos, active=profile.show_input_timeline, radius=5)
        draw_button(surface, r_vl, f"速度曲线：{'开' if profile.show_velocity_graph else '关'}", self.fonts.get(12), mouse_pos, active=profile.show_velocity_graph, radius=5)
        self._btns["tog_tl"] = r_tl
        self._btns["tog_vel"] = r_vl

        # 主操作按钮
        f_btn = self.fonts.get(15, bold=True)
        y += 52
        for k, lbl, prim, dng in (
            ("resume", "继续训练 (Esc)", True, False),
            ("restart", "瞬间重开本组 (R)", False, False),
            ("finish", "提前结算查看复盘", False, False),
            ("menu", "放弃并返回主菜单", False, True),
        ):
            r = pygame.Rect(box.x + 26, y, box.width - 52, 38)
            draw_button(surface, r, lbl, f_btn, mouse_pos, primary=prim, danger=dng)
            self._btns[k] = r
            y += 46
