"""极简暗色电竞风配色、字体缓存与轻量化 UI 控件。"""

from __future__ import annotations
import os
from typing import Dict, Optional, Tuple
import pygame


# 暗色专业工具配色
BG_DARK = (16, 19, 24)
BG_PANEL = (24, 29, 37)
BG_CARD = (30, 36, 46)
BG_CARD_HOVER = (39, 48, 62)
BORDER_SUBTLE = (50, 60, 76)
BORDER_ACTIVE = (66, 200, 255)

TEXT_PRIMARY = (238, 242, 248)
TEXT_SECONDARY = (158, 170, 188)
TEXT_MUTED = (108, 120, 138)

ACCENT_CYAN = (56, 205, 255)
ACCENT_GREEN = (52, 224, 142)
ACCENT_YELLOW = (250, 196, 62)
ACCENT_ORANGE = (255, 145, 66)
ACCENT_RED = (248, 86, 96)
ACCENT_PURPLE = (168, 118, 255)

TARGET_COLORS: Dict[str, Tuple[int, int, int]] = {
    "cyan": (48, 232, 255),
    "green": (58, 242, 138),
    "magenta": (244, 78, 226),
    "red": (255, 76, 86),
    "yellow": (255, 222, 62),
}

WALL_THEMES: Dict[str, Dict[str, Tuple[int, int, int]]] = {
    "grid_dark": {
        "sky": (18, 22, 28),
        "wall": (27, 32, 40),
        "floor": (20, 24, 30),
        "grid": (42, 50, 62),
        "cover": (46, 55, 68),
        "cover_edge": (74, 88, 108),
    },
    "concrete": {
        "sky": (34, 38, 44),
        "wall": (56, 60, 66),
        "floor": (44, 48, 54),
        "grid": (74, 80, 88),
        "cover": (78, 82, 88),
        "cover_edge": (110, 116, 124),
    },
    "warm_sand": {
        "sky": (36, 34, 31),
        "wall": (66, 60, 52),
        "floor": (50, 45, 39),
        "grid": (84, 76, 66),
        "cover": (94, 82, 68),
        "cover_edge": (128, 112, 92),
    },
}


class FontManager:
    """缓存微软雅黑与等宽字体，确保中文与数字渲染清晰锐利。"""

    def __init__(self) -> None:
        self._cache: Dict[Tuple[str, int, bool], pygame.font.Font] = {}
        self._cn_path = self._find_first(["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"])
        self._cn_bold_path = self._find_first(["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"])
        self._mono_path = self._find_first(["C:/Windows/Fonts/consola.ttf", "C:/Windows/Fonts/msyh.ttc"])

    @staticmethod
    def _find_first(paths: list[str]) -> Optional[str]:
        for p in paths:
            if os.path.exists(p):
                return p
        return None

    def get(self, size: int, bold: bool = False, mono: bool = False) -> pygame.font.Font:
        key = ("mono" if mono else "cn", size, bold)
        f = self._cache.get(key)
        if f is not None:
            return f
        path = self._mono_path if mono else (self._cn_bold_path if bold else self._cn_path)
        if path:
            f = pygame.font.Font(path, size)
        else:
            f = pygame.font.SysFont("microsoftyahei,simhei,arial", size, bold=bold)
        self._cache[key] = f
        return f


def draw_rect_panel(
    surface: pygame.Surface,
    rect: pygame.Rect,
    bg: Tuple[int, int, int] = BG_PANEL,
    border: Optional[Tuple[int, int, int]] = BORDER_SUBTLE,
    radius: int = 8,
    border_width: int = 1,
) -> None:
    pygame.draw.rect(surface, bg, rect, border_radius=radius)
    if border is not None and border_width > 0:
        pygame.draw.rect(surface, border, rect, width=border_width, border_radius=radius)


def draw_button(
    surface: pygame.Surface,
    rect: pygame.Rect,
    label: str,
    font: pygame.font.Font,
    mouse_pos: Tuple[int, int],
    primary: bool = False,
    active: bool = False,
    danger: bool = False,
    radius: int = 7,
) -> bool:
    """绘制扁平按钮并返回鼠标是否悬停。"""
    hovered = rect.collidepoint(mouse_pos)
    if primary:
        bg = (40, 175, 228) if hovered else (30, 148, 200)
        fg = (12, 16, 22)
        border = (96, 222, 255)
    elif danger:
        bg = (210, 62, 74) if hovered else (168, 48, 58)
        fg = TEXT_PRIMARY
        border = ACCENT_RED
    elif active:
        bg = (42, 62, 82) if hovered else (34, 52, 70)
        fg = ACCENT_CYAN
        border = ACCENT_CYAN
    else:
        bg = BG_CARD_HOVER if hovered else BG_CARD
        fg = TEXT_PRIMARY
        border = BORDER_ACTIVE if hovered else BORDER_SUBTLE

    draw_rect_panel(surface, rect, bg=bg, border=border, radius=radius, border_width=1)
    txt = font.render(label, True, fg)
    surface.blit(txt, txt.get_rect(center=rect.center))
    return hovered


def draw_text_wrapped(
    surface: pygame.Surface,
    text: str,
    font: pygame.font.Font,
    color: Tuple[int, int, int],
    x: int,
    y: int,
    max_width: int,
    line_height: Optional[int] = None,
) -> int:
    """按像素宽度自动换行渲染中英文混合文本，返回绘制后的底部 Y 坐标。"""
    lh = line_height or (font.get_height() + 4)
    cur = ""
    cy = y
    for ch in text:
        if ch == "\n":
            surf = font.render(cur, True, color)
            surface.blit(surf, (x, cy))
            cy += lh
            cur = ""
            continue
        test = cur + ch
        if font.size(test)[0] > max_width and cur:
            surf = font.render(cur, True, color)
            surface.blit(surf, (x, cy))
            cy += lh
            cur = ch
        else:
            cur = test
    if cur:
        surf = font.render(cur, True, color)
        surface.blit(surf, (x, cy))
        cy += lh
    return cy
