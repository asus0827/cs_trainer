"""主界面：急停模块、瞄准模块（1~10 项）、预设训练套餐、成长档案与系统设置入口。"""

from __future__ import annotations
from typing import Dict, List, Optional, Tuple
import pygame

from src.core.models import DrillConfig, PlaylistConfig, UserProfile, WeaponPreset
from src.ui.theme import (
    ACCENT_CYAN,
    ACCENT_GREEN,
    ACCENT_ORANGE,
    ACCENT_PURPLE,
    BG_CARD,
    BG_CARD_HOVER,
    BG_DARK,
    BG_PANEL,
    BORDER_ACTIVE,
    BORDER_SUBTLE,
    FontManager,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    draw_button,
    draw_rect_panel,
    draw_text_wrapped,
)


class MenuView:
    """现代化暗色专业主菜单，支持鼠标滚轮浏览全部训练项与快捷武器切换。"""

    def __init__(
        self,
        fonts: FontManager,
        drills: List[DrillConfig],
        playlists: List[PlaylistConfig],
        weapons: Dict[str, WeaponPreset],
    ) -> None:
        self.fonts = fonts
        self.drills = drills
        self.playlists = playlists
        self.weapons = weapons

        self.active_tab: str = "counter_strafe"  # "counter_strafe" | "aim" | "playlists"
        self.scroll_y: int = 0
        self.max_scroll: int = 800
        self.selected_weapon_override: Optional[str] = None  # None 表示使用项目默认武器
        self._btns: Dict[str, pygame.Rect] = {}
        self._cards: List[Tuple[pygame.Rect, str, str]] = []  # (rect, action_type, id)

    def handle_scroll(self, delta_y: int) -> None:
        self.scroll_y = max(0, min(self.max_scroll, self.scroll_y - delta_y * 36))

    def handle_click(self, pos: Tuple[int, int]) -> Optional[Tuple[str, str]]:
        """返回动作元组 (action, payload) 或 None。"""
        for k, r in self._btns.items():
            if not r.collidepoint(pos):
                continue
            if k.startswith("tab:"):
                self.active_tab = k.split(":", 1)[1]
                self.scroll_y = 0
                return None
            if k == "open_history":
                return ("open_history", "")
            if k == "open_settings":
                return ("open_settings", "")
            if k == "wep:default":
                self.selected_weapon_override = None
                return None
            if k.startswith("wep:"):
                self.selected_weapon_override = k.split(":", 1)[1]
                return None

        for r, action, target_id in self._cards:
            if r.collidepoint(pos):
                return (action, target_id)
        return None

    def render(self, surface: pygame.Surface, profile: UserProfile, mouse_pos: Tuple[int, int]) -> None:
        w, h = surface.get_size()
        surface.fill(BG_DARK)
        self._btns.clear()
        self._cards.clear()

        pad = 22
        # 顶栏：Logo + 模块标签页 + 成长档案 / 设置入口
        top = pygame.Rect(pad, 14, w - pad * 2, 62)
        draw_rect_panel(surface, top, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)

        surface.blit(self.fonts.get(22, bold=True).render("CS TRAINER", True, ACCENT_CYAN), (top.x + 18, top.y + 10))
        surface.blit(self.fonts.get(12).render("独立可视化急停与瞄准训练器", True, TEXT_MUTED), (top.x + 18, top.y + 38))

        # 模块 Tab
        f_tab = self.fonts.get(14, bold=True)
        aim_cnt = sum(1 for d in self.drills if d.module == "aim")
        tx = top.x + 230
        for code, lbl in (
            ("counter_strafe", "急停训练模块"),
            ("aim", f"瞄准训练模块 ({aim_cnt}项)"),
            ("playlists", "科学训练套餐"),
        ):
            tw = 176 if code == "aim" else 136
            r = pygame.Rect(tx, top.y + 13, tw, 36)
            draw_button(surface, r, lbl, f_tab, mouse_pos, active=(self.active_tab == code), radius=7)
            self._btns[f"tab:{code}"] = r
            tx += tw + 10

        # 右侧入口按钮
        r_set = pygame.Rect(top.right - 118, top.y + 13, 104, 36)
        r_his = pygame.Rect(r_set.x - 122, top.y + 13, 112, 36)
        draw_button(surface, r_his, "成长档案", f_tab, mouse_pos)
        draw_button(surface, r_set, "系统设置", f_tab, mouse_pos)
        self._btns["open_history"] = r_his
        self._btns["open_settings"] = r_set

        # 次级工具栏：当前 CS 灵敏度状态 + 快捷武器覆盖选择
        sub = pygame.Rect(pad, top.bottom + 10, w - pad * 2, 42)
        draw_rect_panel(surface, sub, bg=(20, 24, 31), border=BORDER_SUBTLE, radius=8)

        sens_txt = (
            f"CS 手感：{profile.dpi} DPI × {profile.sensitivity:.2f} = {profile.edpi:.0f} eDPI  "
            f"({profile.cm_per_360:.1f} cm/360° · {profile.aspect_mode} · {profile.tickrate}Hz)"
        )
        surface.blit(self.fonts.get(12, mono=True).render(sens_txt, True, TEXT_SECONDARY), (sub.x + 14, sub.y + 13))

        # 右侧武器快速选择
        f_w = self.fonts.get(12)
        wx = sub.right - 12
        wep_items = [("default", "默认武器")] + [(wid, wp.name) for wid, wp in self.weapons.items()]
        for wid, wname in reversed(wep_items):
            bw = max(56, f_w.size(wname)[0] + 16)
            wx -= bw
            r = pygame.Rect(wx, sub.y + 7, bw, 28)
            is_act = (self.selected_weapon_override is None and wid == "default") or (self.selected_weapon_override == wid)
            draw_button(surface, r, wname, f_w, mouse_pos, active=is_act, radius=5)
            self._btns[f"wep:{wid}"] = r
            wx -= 6
        lbl_w = self.fonts.get(12).render("训练武器:", True, TEXT_MUTED)
        surface.blit(lbl_w, (wx - lbl_w.get_width() - 6, sub.y + 13))

        # 内容滚动区域
        content_rect = pygame.Rect(pad, sub.bottom + 14, w - pad * 2, h - sub.bottom - 52)
        surface.set_clip(content_rect)

        if self.active_tab == "playlists":
            self._render_playlists(surface, content_rect, mouse_pos)
        else:
            filtered = [d for d in self.drills if d.module == self.active_tab]
            self._render_drill_cards(surface, content_rect, filtered, mouse_pos)

        surface.set_clip(None)

        # 底部操作提示条
        foot = "操作提示：点击卡片立即开始训练 · 滚轮翻页 · 训练中 W/A/S/D 移动 · 左键开火 · 右键开镜 · R 瞬间重开 · Esc 暂停调参"
        fs = self.fonts.get(12).render(foot, True, TEXT_MUTED)
        surface.blit(fs, (pad, h - 26))

    def _render_drill_cards(
        self,
        surface: pygame.Surface,
        area: pygame.Rect,
        drills: List[DrillConfig],
        mouse_pos: Tuple[int, int],
    ) -> None:
        cols = 3 if area.width >= 1080 else 2
        gap = 16
        cw = (area.width - gap * (cols - 1)) // cols
        ch = 152
        rows = (len(drills) + cols - 1) // cols
        total_h = rows * (ch + gap)
        self.max_scroll = max(0, total_h - area.height + 24)
        self.scroll_y = min(self.scroll_y, self.max_scroll)

        f_title = self.fonts.get(16, bold=True)
        f_desc = self.fonts.get(13)
        f_tag = self.fonts.get(12, mono=True)

        for idx, d in enumerate(drills):
            col = idx % cols
            row = idx // cols
            cx = area.x + col * (cw + gap)
            cy = area.y + row * (ch + gap) - self.scroll_y
            rect = pygame.Rect(cx, cy, cw, ch)
            if rect.bottom < area.y or rect.y > area.bottom:
                continue

            hovered = rect.collidepoint(mouse_pos) and area.collidepoint(mouse_pos)
            bg = BG_CARD_HOVER if hovered else BG_CARD
            border = BORDER_ACTIVE if hovered else BORDER_SUBTLE
            draw_rect_panel(surface, rect, bg=bg, border=border, radius=10, border_width=2 if hovered else 1)

            # 顶部模块徽章与时长
            accent = ACCENT_GREEN if d.module == "counter_strafe" else ACCENT_CYAN
            pygame.draw.rect(surface, accent, (rect.x + 14, rect.y + 14, 4, 20), border_radius=2)
            surface.blit(f_title.render(d.name, True, TEXT_PRIMARY), (rect.x + 26, rect.y + 12))

            draw_text_wrapped(surface, d.description, f_desc, TEXT_SECONDARY, rect.x + 16, rect.y + 44, rect.width - 32, line_height=20)

            # 底部元数据条
            wep_id = self.selected_weapon_override or d.weapon_id
            wep_name = self.weapons[wep_id].name if wep_id in self.weapons else wep_id.upper()
            meta = f"武器: {wep_name}   时长: {d.duration_sec}s"
            if d.target_reps > 0:
                meta += f" / {d.target_reps}组"
            surface.blit(f_tag.render(meta, True, TEXT_MUTED), (rect.x + 16, rect.bottom - 28))

            go_lbl = "点击开练 →" if hovered else "开始"
            gs = self.fonts.get(13, bold=True).render(go_lbl, True, accent if hovered else TEXT_SECONDARY)
            surface.blit(gs, (rect.right - gs.get_width() - 16, rect.bottom - 30))

            self._cards.append((rect, "start_drill", d.id))

    def _render_playlists(
        self,
        surface: pygame.Surface,
        area: pygame.Rect,
        mouse_pos: Tuple[int, int],
    ) -> None:
        gap = 16
        ch = 154
        drills_map = {d.id: d for d in self.drills}
        total_h = len(self.playlists) * (ch + gap)
        self.max_scroll = max(0, total_h - area.height + 24)
        self.scroll_y = min(self.scroll_y, self.max_scroll)

        for idx, pl in enumerate(self.playlists):
            cy = area.y + idx * (ch + gap) - self.scroll_y
            rect = pygame.Rect(area.x, cy, area.width, ch)
            if rect.bottom < area.y or rect.y > area.bottom:
                continue

            hovered = rect.collidepoint(mouse_pos) and area.collidepoint(mouse_pos)
            draw_rect_panel(
                surface,
                rect,
                bg=BG_CARD_HOVER if hovered else BG_CARD,
                border=ACCENT_PURPLE if hovered else BORDER_SUBTLE,
                radius=10,
                border_width=2 if hovered else 1,
            )

            pygame.draw.rect(surface, ACCENT_PURPLE, (rect.x + 16, rect.y + 16, 5, 24), border_radius=2)
            surface.blit(self.fonts.get(18, bold=True).render(pl.name, True, TEXT_PRIMARY), (rect.x + 30, rect.y + 14))

            total_sec = sum((it.duration_sec or drills_map[it.drill_id].duration_sec) for it in pl.items if it.drill_id in drills_map)
            badge = f"共 {len(pl.items)} 项 · 约 {total_sec // 60} 分钟 · 组间休息 {pl.rest_between_sec}s"
            bs = self.fonts.get(13, mono=True).render(badge, True, ACCENT_PURPLE)
            surface.blit(bs, (rect.right - bs.get_width() - 20, rect.y + 18))

            draw_text_wrapped(surface, pl.description, self.fonts.get(13), TEXT_SECONDARY, rect.x + 18, rect.y + 50, rect.width - 180, line_height=20)

            # 流程步骤链
            chain = "  →  ".join(
                f"{drills_map[it.drill_id].short_name}({it.duration_sec or drills_map[it.drill_id].duration_sec}s)"
                for it in pl.items
                if it.drill_id in drills_map
            )
            draw_text_wrapped(surface, chain, self.fonts.get(12, mono=True), ACCENT_CYAN, rect.x + 18, rect.y + 92, rect.width - 190, line_height=18)

            btn_r = pygame.Rect(rect.right - 148, rect.bottom - 52, 130, 36)
            draw_button(surface, btn_r, "一键开始套餐", self.fonts.get(13, bold=True), mouse_pos, primary=True)
            self._cards.append((rect, "start_playlist", pl.id))
