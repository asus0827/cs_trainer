"""单局复盘结算看板（雷达图/轨迹回放/压枪对比/急停分布/中文诊断）与历史成长档案页。"""

from __future__ import annotations
import math
from typing import Any, Dict, List, Optional, Tuple
import pygame

from src.core.models import DrillConfig, FlickRecord, SessionSummary
from src.game.session.drill_session import DrillSessionController
from src.storage.persistence import PersistenceService
from src.ui.theme import (
    ACCENT_CYAN,
    ACCENT_GREEN,
    ACCENT_ORANGE,
    ACCENT_PURPLE,
    ACCENT_RED,
    ACCENT_YELLOW,
    BG_CARD,
    BG_DARK,
    BG_PANEL,
    BORDER_SUBTLE,
    FontManager,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    draw_button,
    draw_rect_panel,
    draw_text_wrapped,
)


class SummaryView:
    """单局结算与深度复盘界面。"""

    def __init__(self, fonts: FontManager) -> None:
        self.fonts = fonts
        self.flick_filter: str = "worst3"  # "worst3" | "best3" | "all"
        self._btn_rects: Dict[str, pygame.Rect] = {}

    def handle_click(self, pos: Tuple[int, int]) -> Optional[str]:
        for name, rect in self._btn_rects.items():
            if rect.collidepoint(pos):
                if name in ("filter_worst", "filter_best", "filter_all"):
                    self.flick_filter = {"filter_worst": "worst3", "filter_best": "best3", "filter_all": "all"}[name]
                    return None
                return name
        return None

    def render(
        self,
        surface: pygame.Surface,
        session: DrillSessionController,
        summary: SessionSummary,
        benchmarks: Dict[str, float],
        mouse_pos: Tuple[int, int],
    ) -> None:
        w, h = surface.get_size()
        surface.fill(BG_DARK)
        self._btn_rects.clear()

        pad = 20
        # 顶部标题条
        hdr = pygame.Rect(pad, 14, w - pad * 2, 54)
        draw_rect_panel(surface, hdr, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)
        surface.blit(
            self.fonts.get(20, bold=True).render(f"训练复盘 · {summary.drill_name}", True, TEXT_PRIMARY),
            (hdr.x + 18, hdr.y + 13),
        )
        meta = f"武器: {summary.weapon_id.upper()}   时长: {summary.duration_sec:.1f}s   时间: {summary.timestamp_iso}"
        ms = self.fonts.get(13).render(meta, True, TEXT_SECONDARY)
        surface.blit(ms, (hdr.right - ms.get_width() - 18, hdr.y + 19))

        # 主体左右两栏
        body_y = hdr.bottom + 14
        footer_h = 148
        body_h = h - body_y - footer_h - 14
        left_w = int((w - pad * 3) * 0.42)
        right_w = w - pad * 3 - left_w

        left_rect = pygame.Rect(pad, body_y, left_w, body_h)
        right_rect = pygame.Rect(left_rect.right + pad, body_y, right_w, body_h)

        self._draw_left_overview(surface, left_rect, summary, benchmarks)
        self._draw_right_visual(surface, right_rect, session, summary, mouse_pos)

        # 底部：中文错因诊断建议 + 快捷操作按钮
        foot_rect = pygame.Rect(pad, left_rect.bottom + 12, w - pad * 2, footer_h - 12)
        self._draw_footer(surface, foot_rect, session, summary, mouse_pos)

    def _draw_left_overview(
        self,
        surface: pygame.Surface,
        rect: pygame.Rect,
        summary: SessionSummary,
        benchmarks: Dict[str, float],
    ) -> None:
        draw_rect_panel(surface, rect, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)

        # 总分与环比徽章
        score_col = ACCENT_GREEN if summary.overall_score >= 80 else (ACCENT_CYAN if summary.overall_score >= 60 else ACCENT_ORANGE)
        surface.blit(self.fonts.get(13).render("综合评估总分", True, TEXT_SECONDARY), (rect.x + 18, rect.y + 14))
        surface.blit(
            self.fonts.get(46, bold=True, mono=True).render(f"{summary.overall_score:.1f}", True, score_col),
            (rect.x + 18, rect.y + 34),
        )

        # PB 与近 7 次对比
        bx = rect.x + 175
        cnt = int(benchmarks.get("count", 0))
        pb = benchmarks.get("pb_score", 0.0)
        r7 = benchmarks.get("recent7_score", 0.0)
        if cnt == 0:
            surface.blit(self.fonts.get(13, bold=True).render("首次记录 · 已建档", True, ACCENT_CYAN), (bx, rect.y + 42))
        else:
            is_pb = summary.overall_score > pb
            delta = summary.overall_score - r7
            pb_txt = "★ 刷新个人最佳 (NEW PB!)" if is_pb else f"历史最佳 PB: {pb:.1f}"
            pb_col = ACCENT_YELLOW if is_pb else TEXT_SECONDARY
            surface.blit(self.fonts.get(13, bold=True).render(pb_txt, True, pb_col), (bx, rect.y + 40))
            d_col = ACCENT_GREEN if delta >= 0 else ACCENT_RED
            surface.blit(
                self.fonts.get(13, mono=True).render(f"较近 7 次均值 ({r7:.1f}): {delta:+.1f}", True, d_col),
                (bx, rect.y + 64),
            )

        # 四维能力雷达图
        radar_cy = rect.y + 195
        radar_r = min(82, max(54, rect.height // 5))
        self._draw_radar_chart(
            surface,
            center=(rect.x + rect.width // 2, radar_cy),
            radius=radar_r,
            values=[
                ("干净利落", summary.cleanliness_score),
                ("反应速度", summary.reaction_score),
                ("击杀效率", summary.efficiency_score),
                ("键鼠协调", summary.coordination_score),
            ],
        )

        # 关键数字指标 2x3 网格卡
        cards_y = radar_cy + radar_r + 36
        d = summary.details
        items = [
            ("击杀 / KPM", f"{summary.kills} / {summary.kpm:.1f}"),
            ("命中 / 爆头率", f"{summary.accuracy_pct:.0f}% / {summary.headshot_pct:.0f}%"),
            ("平均反应耗时", f"{summary.avg_rt_ms:.0f} ms"),
            ("路径效率", f"{d.get('path_efficiency_pct', 0):.0f}%"),
            ("精准窗口开火", f"{d.get('accurate_shot_pct', 100):.0f}%"),
            ("急停同步差", f"{d.get('avg_sync_delta_ms', 0):+.0f} ms"),
        ]
        if summary.module == "counter_strafe":
            items = [
                ("急停总次数", f"{d.get('cs_total', 0)} 次"),
                ("完美急停率", f"{d.get('cs_perfect_pct', 0):.0f}%"),
                ("平均进窗耗时", f"{d.get('cs_avg_stop_ms', 0):.0f} ms"),
                ("平均切键时差", f"{d.get('cs_avg_switch_ms', 0):+.0f} ms"),
                ("重叠 / 空窗率", f"{d.get('cs_overlap_pct', 0):.0f}% / {d.get('cs_gap_pct', 0):.0f}%"),
                ("精准开火占比", f"{d.get('accurate_shot_pct', 100):.0f}%"),
            ]
        elif summary.drill_id == "aim_12_mouse_control" or d.get("mc_smoothness_score", 0) > 0:
            items = [
                ("整体在靶率", f"{d.get('time_on_target_pct', 0):.1f}%"),
                ("核心锁心率", f"{d.get('mc_core_lock_pct', 0):.1f}%"),
                ("速度平滑度", f"{d.get('mc_smoothness_score', 0):.1f}"),
                ("手部稳度分", f"{d.get('mc_stability_score', 0):.1f}"),
                ("平均角误差", f"{d.get('mc_avg_err_deg', 0):.2f}°"),
                ("手部抖动指数", f"{d.get('mc_jitter_deg_s', 0):.2f}"),
            ]
        elif summary.drill_id == "aim_11_micro_adjust" or d.get("avg_micro_dist_deg", 0) > 0:
            items = [
                ("微调击杀 / KPM", f"{summary.kills} / {summary.kpm:.1f}"),
                ("首发微调命中", f"{d.get('micro_first_hit_pct', 0):.0f}%"),
                ("平均微调幅度", f"{d.get('avg_micro_dist_deg', 0):.2f}°"),
                ("平均微调耗时", f"{summary.avg_rt_ms:.0f} ms"),
                ("微调过冲率", f"{d.get('overshoot_rate_pct', 0):.0f}%"),
                ("路径效率", f"{d.get('path_efficiency_pct', 0):.0f}%"),
            ]

        cw = (rect.width - 48) // 2
        ch = 44
        for idx, (lbl, val) in enumerate(items):
            col_i = idx % 2
            row_i = idx // 2
            cy = cards_y + row_i * (ch + 8)
            if cy + ch > rect.bottom - 10:
                break
            cr = pygame.Rect(rect.x + 18 + col_i * (cw + 12), cy, cw, ch)
            draw_rect_panel(surface, cr, bg=BG_CARD, border=BORDER_SUBTLE, radius=6)
            surface.blit(self.fonts.get(11).render(lbl, True, TEXT_MUTED), (cr.x + 10, cr.y + 5))
            surface.blit(self.fonts.get(15, bold=True, mono=True).render(val, True, TEXT_PRIMARY), (cr.x + 10, cr.y + 21))

    def _draw_radar_chart(
        self,
        surface: pygame.Surface,
        center: Tuple[int, int],
        radius: int,
        values: List[Tuple[str, float]],
    ) -> None:
        cx, cy = center
        n = len(values)
        angles = [-math.pi / 2 + i * (2 * math.pi / n) for i in range(n)]

        # 绘制同心蛛网
        for frac in (0.33, 0.66, 1.0):
            ring = [(cx + int(math.cos(a) * radius * frac), cy + int(math.sin(a) * radius * frac)) for a in angles]
            pygame.draw.polygon(surface, (44, 54, 68), ring, 1)
        for a in angles:
            pygame.draw.line(surface, (44, 54, 68), (cx, cy), (cx + int(math.cos(a) * radius), cy + int(math.sin(a) * radius)), 1)

        # 数据多边形
        poly = []
        for a, (_, v) in zip(angles, values):
            r = radius * max(0.08, min(1.0, v / 100.0))
            poly.append((cx + int(math.cos(a) * r), cy + int(math.sin(a) * r)))
        overlay = pygame.Surface((radius * 2 + 4, radius * 2 + 4), pygame.SRCALPHA)
        shifted = [(px - (cx - radius - 2), py - (cy - radius - 2)) for px, py in poly]
        pygame.draw.polygon(overlay, (56, 205, 255, 72), shifted)
        surface.blit(overlay, (cx - radius - 2, cy - radius - 2))
        pygame.draw.polygon(surface, ACCENT_CYAN, poly, 2)
        for p in poly:
            pygame.draw.circle(surface, ACCENT_CYAN, p, 4)

        # 轴标签与分值
        f_lbl = self.fonts.get(12, bold=True)
        for a, (name, v) in zip(angles, values):
            lx = cx + int(math.cos(a) * (radius + 26))
            ly = cy + int(math.sin(a) * (radius + 20))
            surf = f_lbl.render(f"{name} {v:.0f}", True, TEXT_PRIMARY)
            surface.blit(surf, surf.get_rect(center=(lx, ly)))

    def _draw_right_visual(
        self,
        surface: pygame.Surface,
        rect: pygame.Rect,
        session: DrillSessionController,
        summary: SessionSummary,
        mouse_pos: Tuple[int, int],
    ) -> None:
        draw_rect_panel(surface, rect, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)
        dtp = session.drill.drill_type if session.drill else ""

        if dtp in ("cs_repeat", "cs_continuous"):
            self._draw_cs_replay_panel(surface, rect, session, summary)
        elif dtp in ("spray_control", "burst_8"):
            self._draw_spray_replay_panel(surface, rect, session, summary)
        elif dtp == "endurance":
            self._draw_endurance_panel(surface, rect, summary)
        elif dtp == "mouse_control":
            self._draw_mouse_control_panel(surface, rect, session, summary)
        else:
            self._draw_flick_replay_panel(surface, rect, session, summary, mouse_pos)

    def _draw_flick_replay_panel(
        self,
        surface: pygame.Surface,
        rect: pygame.Rect,
        session: DrillSessionController,
        summary: SessionSummary,
        mouse_pos: Tuple[int, int],
    ) -> None:
        surface.blit(self.fonts.get(16, bold=True).render("拉枪轨迹复盘（干净利落度分析）", True, TEXT_PRIMARY), (rect.x + 18, rect.y + 14))

        # 筛选按钮
        f_btn = self.fonts.get(12)
        bx = rect.right - 270
        for key, lbl, val in (("filter_worst", "最脏 3 枪", "worst3"), ("filter_best", "最干净 3 枪", "best3"), ("filter_all", "全部轨迹", "all")):
            r = pygame.Rect(bx, rect.y + 12, 82, 26)
            draw_button(surface, r, lbl, f_btn, mouse_pos, active=(self.flick_filter == val), radius=5)
            self._btn_rects[key] = r
            bx += 88

        # 图例
        surface.blit(
            self.fonts.get(12).render("蓝线=高效直飞   红线=过冲折返   黄线=微调滞留   绿圈=靶区   白点=起点", True, TEXT_MUTED),
            (rect.x + 18, rect.y + 44),
        )

        # 轨迹画布
        canvas = pygame.Rect(rect.x + 18, rect.y + 68, rect.width - 36, rect.height - 168)
        draw_rect_panel(surface, canvas, bg=(14, 17, 23), border=BORDER_SUBTLE, radius=8)

        flicks = session.metrics.flicks
        if not flicks:
            t = self.fonts.get(14).render("本次训练暂无可回放的拉枪轨迹样本", True, TEXT_MUTED)
            surface.blit(t, t.get_rect(center=canvas.center))
        else:
            if self.flick_filter == "worst3":
                chosen = sorted(flicks, key=lambda f: f.cleanliness_score)[:3]
            elif self.flick_filter == "best3":
                chosen = sorted(flicks, key=lambda f: f.cleanliness_score, reverse=True)[:3]
            else:
                chosen = flicks[-15:]

            # 统一将所有选中轨迹按“靶心在画布中央、相对视角角度”映射绘制，直观比较直飞与过冲！
            all_dx = [s.yaw - f.target_yaw for f in chosen for s in f.samples] + [f.start_yaw - f.target_yaw for f in chosen]
            all_dy = [s.pitch - f.target_pitch for f in chosen for s in f.samples] + [f.start_pitch - f.target_pitch for f in chosen]
            span = max(6.0, max((abs(v) for v in all_dx + all_dy), default=6.0) * 1.25)
            scale = min(canvas.width * 0.44, canvas.height * 0.44) / span
            cx, cy = canvas.centerx, canvas.centery

            # 画十字参考轴与目标圈
            pygame.draw.line(surface, (30, 38, 48), (canvas.x + 8, cy), (canvas.right - 8, cy), 1)
            pygame.draw.line(surface, (30, 38, 48), (cx, canvas.y + 8), (cx, canvas.bottom - 8), 1)
            avg_r = sum(f.target_ang_radius for f in chosen) / len(chosen)
            pygame.draw.circle(surface, ACCENT_GREEN, (cx, cy), max(6, int(avg_r * scale)), 2)

            phase_col = {"flick": ACCENT_CYAN, "overshoot": ACCENT_RED, "micro": ACCENT_YELLOW}
            for f in chosen:
                if len(f.samples) < 2:
                    continue
                for i in range(len(f.samples) - 1):
                    s1, s2 = f.samples[i], f.samples[i + 1]
                    p1 = (cx + int((s1.yaw - f.target_yaw) * scale), cy - int((s1.pitch - f.target_pitch) * scale))
                    p2 = (cx + int((s2.yaw - f.target_yaw) * scale), cy - int((s2.pitch - f.target_pitch) * scale))
                    pygame.draw.line(surface, phase_col.get(s2.phase, ACCENT_CYAN), p1, p2, 2)
                # 起点白圆 & 终点星标
                sp = (cx + int((f.start_yaw - f.target_yaw) * scale), cy - int((f.start_pitch - f.target_pitch) * scale))
                ep = (cx + int((f.samples[-1].yaw - f.target_yaw) * scale), cy - int((f.samples[-1].pitch - f.target_pitch) * scale))
                pygame.draw.circle(surface, TEXT_PRIMARY, sp, 4)
                pygame.draw.circle(surface, ACCENT_GREEN if f.hit else ACCENT_RED, ep, 5)

        # 下方：三段反应时间拆解堆叠条（IRT / TTT / Confirmation）
        d = summary.details
        irt = d.get("avg_irt_ms", 0.0)
        ttt = d.get("avg_ttt_ms", 0.0)
        conf = d.get("avg_confirm_ms", 0.0)
        tot = max(1.0, irt + ttt + conf)

        bar_y = canvas.bottom + 14
        surface.blit(
            self.fonts.get(13, bold=True).render(
                f"三段反应耗时拆解（总计 {irt + ttt + conf:.0f} ms）", True, TEXT_PRIMARY
            ),
            (rect.x + 18, bar_y),
        )
        bar_rect = pygame.Rect(rect.x + 18, bar_y + 24, rect.width - 36, 22)
        pygame.draw.rect(surface, BG_CARD, bar_rect, border_radius=5)

        w1 = int(bar_rect.width * (irt / tot))
        w2 = int(bar_rect.width * (ttt / tot))
        w3 = max(0, bar_rect.width - w1 - w2)
        pygame.draw.rect(surface, ACCENT_PURPLE, (bar_rect.x, bar_rect.y, w1, bar_rect.height), border_radius=4)
        pygame.draw.rect(surface, ACCENT_CYAN, (bar_rect.x + w1, bar_rect.y, w2, bar_rect.height))
        pygame.draw.rect(surface, ACCENT_YELLOW, (bar_rect.x + w1 + w2, bar_rect.y, w3, bar_rect.height), border_radius=4)

        leg = f"视觉启动 IRT: {irt:.0f}ms     拉枪到达 TTT: {ttt:.0f}ms     确认开火 Confirm: {conf:.0f}ms     过冲率: {d.get('overshoot_rate_pct', 0):.0f}%"
        surface.blit(self.fonts.get(12, mono=True).render(leg, True, TEXT_SECONDARY), (rect.x + 18, bar_rect.bottom + 8))

    def _draw_spray_replay_panel(
        self,
        surface: pygame.Surface,
        rect: pygame.Rect,
        session: DrillSessionController,
        summary: SessionSummary,
    ) -> None:
        surface.blit(self.fonts.get(16, bold=True).render("压枪弹道复盘（理想抵消 vs 实际下拉曲线）", True, TEXT_PRIMARY), (rect.x + 18, rect.y + 14))
        surface.blit(self.fonts.get(12).render("绿线=标准理想鼠标抵消轨迹    青线=你的实际鼠标轨迹", True, TEXT_MUTED), (rect.x + 18, rect.y + 40))

        canvas = pygame.Rect(rect.x + 18, rect.y + 64, rect.width - 36, rect.height - 156)
        draw_rect_panel(surface, canvas, bg=(14, 17, 23), border=BORDER_SUBTLE, radius=8)

        ideal = session.spray_trace_ideal
        actual = session.spray_trace_actual
        if len(ideal) >= 2:
            all_x = [p[0] for p in ideal + actual]
            all_y = [p[1] for p in ideal + actual]
            span_x = max(3.5, max((abs(v) for v in all_x), default=3.5) * 1.25)
            min_y = min(all_y + [-8.0])
            max_y = max(all_y + [1.0])
            span_y = max(5.0, (max_y - min_y) * 1.2)
            ox = canvas.centerx
            oy = canvas.y + 28
            sx = (canvas.width * 0.42) / span_x
            sy = (canvas.height - 56) / span_y

            ipts = [(ox + int(p[0] * sx), oy - int((p[1] - max_y) * sy)) for p in ideal]
            apts = [(ox + int(p[0] * sx), oy - int((p[1] - max_y) * sy)) for p in actual]
            pygame.draw.lines(surface, ACCENT_GREEN, False, ipts, 2)
            if len(apts) >= 2:
                pygame.draw.lines(surface, ACCENT_CYAN, False, apts, 2)
            for p in apts:
                pygame.draw.circle(surface, ACCENT_CYAN, p, 3)
        else:
            t = self.fonts.get(14).render("请完整扫射以生成弹道轨迹对比曲线", True, TEXT_MUTED)
            surface.blit(t, t.get_rect(center=canvas.center))

        # 分段精度条（1-8 / 9-18 / 19-30）
        segs = summary.details.get("spray_segments", {})
        sy_bar = canvas.bottom + 16
        surface.blit(self.fonts.get(13, bold=True).render("分段压枪命中率统计", True, TEXT_PRIMARY), (rect.x + 18, sy_bar))
        bw = (rect.width - 60) // 3
        for idx, k in enumerate(("1-8", "9-18", "19-30")):
            val = segs.get(k, 0.0)
            br = pygame.Rect(rect.x + 18 + idx * (bw + 12), sy_bar + 24, bw, 42)
            draw_rect_panel(surface, br, bg=BG_CARD, border=BORDER_SUBTLE, radius=6)
            surface.blit(self.fonts.get(12).render(f"第 {k} 发", True, TEXT_SECONDARY), (br.x + 10, br.y + 5))
            col = ACCENT_GREEN if val >= 65 else (ACCENT_YELLOW if val >= 40 else ACCENT_RED)
            surface.blit(self.fonts.get(16, bold=True, mono=True).render(f"{val:.0f}%", True, col), (br.x + 10, br.y + 20))

    def _draw_cs_replay_panel(
        self,
        surface: pygame.Surface,
        rect: pygame.Rect,
        session: DrillSessionController,
        summary: SessionSummary,
    ) -> None:
        surface.blit(self.fonts.get(16, bold=True).render("急停四态分布与明细复盘", True, TEXT_PRIMARY), (rect.x + 18, rect.y + 14))
        d = summary.details
        # 四态占比进度条
        bars = [
            ("完美急停 Perfect", d.get("cs_perfect_pct", 0.0), ACCENT_GREEN),
            ("按键重叠 Overlap", d.get("cs_overlap_pct", 0.0), ACCENT_RED),
            ("切键空窗 Gap", d.get("cs_gap_pct", 0.0), ACCENT_YELLOW),
            ("反按滑出 Over-strafe", d.get("cs_overstrafe_pct", 0.0), ACCENT_ORANGE),
        ]
        y = rect.y + 48
        for lbl, pct, col in bars:
            surface.blit(self.fonts.get(12).render(f"{lbl}: {pct:.0f}%", True, TEXT_PRIMARY), (rect.x + 18, y))
            track = pygame.Rect(rect.x + 185, y + 3, rect.width - 208, 12)
            pygame.draw.rect(surface, BG_CARD, track, border_radius=4)
            fw = int(track.width * max(0.0, min(1.0, pct / 100.0)))
            if fw > 0:
                pygame.draw.rect(surface, col, (track.x, track.y, fw, track.height), border_radius=4)
            y += 24

        # 急停逐次明细（重点标出问题急停）
        y += 10
        surface.blit(self.fonts.get(13, bold=True).render("最近急停记录明细（含具体错因）", True, TEXT_PRIMARY), (rect.x + 18, y))
        y += 24
        box = pygame.Rect(rect.x + 18, y, rect.width - 36, rect.bottom - y - 14)
        draw_rect_panel(surface, box, bg=(14, 17, 23), border=BORDER_SUBTLE, radius=8)

        events = session.cs_analyzer.events[-9:]
        ey = box.y + 10
        f_row = self.fonts.get(12, mono=True)
        for ev in reversed(events):
            if ey + 20 > box.bottom - 6:
                break
            col = ACCENT_GREEN if ev.grade in ("S", "A") else (ACCENT_YELLOW if ev.grade == "B" else ACCENT_RED)
            line = f"[{ev.grade}] {ev.from_dir:<2} | 进窗 {ev.stop_time_ms:4.0f}ms | {ev.feedback}"
            surface.blit(f_row.render(line, True, col), (box.x + 12, ey))
            ey += 22

    def _draw_endurance_panel(self, surface: pygame.Surface, rect: pygame.Rect, summary: SessionSummary) -> None:
        surface.blit(self.fonts.get(16, bold=True).render("手部耐力分段衰减曲线（每 30 秒切片）", True, TEXT_PRIMARY), (rect.x + 18, rect.y + 14))
        ret = summary.details.get("endurance_retention_pct", 100.0)
        surface.blit(
            self.fonts.get(13).render(f"后半程稳态留存率：{ret:.1f}%   （青线=干净度  绿线=命中率）", True, ACCENT_CYAN),
            (rect.x + 18, rect.y + 42),
        )

        canvas = pygame.Rect(rect.x + 18, rect.y + 70, rect.width - 36, rect.height - 130)
        draw_rect_panel(surface, canvas, bg=(14, 17, 23), border=BORDER_SUBTLE, radius=8)
        segs = summary.details.get("endurance_segments", [])
        if len(segs) >= 2:
            step_x = (canvas.width - 40) / max(1, len(segs) - 1)
            pts_c, pts_a = [], []
            for i, seg in enumerate(segs):
                px = canvas.x + 20 + int(i * step_x)
                pyc = canvas.bottom - 24 - int(min(100.0, seg["clean"]) / 100.0 * (canvas.height - 48))
                pya = canvas.bottom - 24 - int(min(100.0, seg["acc"]) / 100.0 * (canvas.height - 48))
                pts_c.append((px, pyc))
                pts_a.append((px, pya))
                surface.blit(self.fonts.get(11, mono=True).render(f"S{seg['seg']}", True, TEXT_MUTED), (px - 8, canvas.bottom - 18))
            pygame.draw.lines(surface, ACCENT_CYAN, False, pts_c, 2)
            pygame.draw.lines(surface, ACCENT_GREEN, False, pts_a, 2)
        else:
            t = self.fonts.get(14).render("需要完成 2 个以上 30 秒时间片以绘制衰减曲线", True, TEXT_MUTED)
            surface.blit(t, t.get_rect(center=canvas.center))

        note = "放松提示：训练后请轻甩双手、顺逆时针慢转手腕各 10 圈，缓解前臂屈肌紧张。"
        surface.blit(self.fonts.get(13).render(note, True, ACCENT_GREEN), (rect.x + 18, canvas.bottom + 14))

    def _draw_mouse_control_panel(
        self,
        surface: pygame.Surface,
        rect: pygame.Rect,
        session: DrillSessionController,
        summary: SessionSummary,
    ) -> None:
        surface.blit(
            self.fonts.get(16, bold=True).render("鼠标控制力全程平滑度与角误差曲线", True, TEXT_PRIMARY),
            (rect.x + 18, rect.y + 14),
        )
        surface.blit(
            self.fonts.get(12).render("青线=实时速度平滑度 (0~100)    橙线=追踪角误差 (越低越稳)    绿底点=在靶锁定", True, TEXT_MUTED),
            (rect.x + 18, rect.y + 42),
        )

        canvas = pygame.Rect(rect.x + 18, rect.y + 68, rect.width - 36, rect.height - 158)
        draw_rect_panel(surface, canvas, bg=(14, 17, 23), border=BORDER_SUBTLE, radius=8)

        tl = session.metrics.mc_timeline
        if len(tl) >= 2:
            # 水平参考线
            for frac in (0.25, 0.5, 0.75):
                gy = canvas.bottom - int(frac * (canvas.height - 24)) - 12
                pygame.draw.line(surface, (28, 35, 45), (canvas.x + 8, gy), (canvas.right - 8, gy), 1)

            step_x = (canvas.width - 28) / max(1, len(tl) - 1)
            pts_smooth = []
            pts_err = []
            for i, (_, err_deg, smooth_v, on_tgt) in enumerate(tl):
                px = canvas.x + 14 + int(i * step_x)
                py_s = canvas.bottom - 14 - int(max(0.0, min(100.0, smooth_v)) / 100.0 * (canvas.height - 28))
                py_e = canvas.bottom - 14 - int(min(1.0, err_deg / 6.0) * (canvas.height - 28))
                pts_smooth.append((px, py_s))
                pts_err.append((px, py_e))
                if on_tgt:
                    pygame.draw.circle(surface, ACCENT_GREEN, (px, canvas.bottom - 8), 2)

            pygame.draw.lines(surface, ACCENT_CYAN, False, pts_smooth, 2)
            pygame.draw.lines(surface, ACCENT_ORANGE, False, pts_err, 2)
        else:
            t = self.fonts.get(14).render("完成连续跟球后自动生成平滑度与误差曲线", True, TEXT_MUTED)
            surface.blit(t, t.get_rect(center=canvas.center))

        # 底部控制力分项进度条
        d = summary.details
        by = canvas.bottom + 14
        bw = (rect.width - 60) // 3
        cards = [
            ("在靶 / 锁心率", f"{d.get('time_on_target_pct', 0):.0f}% / {d.get('mc_core_lock_pct', 0):.0f}%", ACCENT_GREEN),
            ("速度平滑匹配", f"{d.get('mc_smoothness_score', 0):.1f} 分", ACCENT_CYAN),
            ("手部抖动控制", f"{d.get('mc_stability_score', 0):.1f} 分", ACCENT_YELLOW),
        ]
        for idx, (lbl, val, col) in enumerate(cards):
            br = pygame.Rect(rect.x + 18 + idx * (bw + 12), by, bw, 50)
            draw_rect_panel(surface, br, bg=BG_CARD, border=BORDER_SUBTLE, radius=6)
            surface.blit(self.fonts.get(12).render(lbl, True, TEXT_SECONDARY), (br.x + 10, br.y + 6))
            surface.blit(self.fonts.get(16, bold=True, mono=True).render(val, True, col), (br.x + 10, br.y + 24))

    def _draw_footer(
        self,
        surface: pygame.Surface,
        rect: pygame.Rect,
        session: DrillSessionController,
        summary: SessionSummary,
        mouse_pos: Tuple[int, int],
    ) -> None:
        draw_rect_panel(surface, rect, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)
        surface.blit(self.fonts.get(14, bold=True).render("智能错因诊断与改进建议", True, ACCENT_CYAN), (rect.x + 18, rect.y + 10))

        diag_w = rect.width - 330
        ty = rect.y + 34
        f_tip = self.fonts.get(13)
        for i, tip in enumerate(summary.diagnostics[:3]):
            ty = draw_text_wrapped(surface, f"• {tip}", f_tip, TEXT_PRIMARY, rect.x + 18, ty, diag_w, line_height=20)
            ty += 2

        # 右侧按钮列
        bx = rect.right - 290
        f_btn = self.fonts.get(14, bold=True)
        has_next = (
            session.active_playlist is not None
            and session.playlist_index + 1 < len(session.active_playlist.items)
        )
        if has_next:
            r_next = pygame.Rect(bx, rect.y + 18, 270, 38)
            draw_button(surface, r_next, "下一项（含组间放松） →", f_btn, mouse_pos, primary=True)
            self._btn_rects["next_playlist"] = r_next
            r_retry = pygame.Rect(bx, rect.y + 66, 130, 36)
            r_menu = pygame.Rect(bx + 140, rect.y + 66, 130, 36)
        else:
            r_retry = pygame.Rect(bx, rect.y + 22, 270, 40)
            r_menu = pygame.Rect(bx, rect.y + 72, 270, 36)

        draw_button(surface, r_retry, "再来一局 (R)", f_btn, mouse_pos, primary=(not has_next))
        draw_button(surface, r_menu, "返回主菜单", f_btn, mouse_pos)
        self._btn_rects["retry"] = r_retry
        self._btn_rects["menu"] = r_menu


class HistoryView:
    """长期个人成长档案页（趋势图、28 天热身日历、记录列表与 CSV 导出）。"""

    def __init__(self, fonts: FontManager, drills: List[DrillConfig]) -> None:
        self.fonts = fonts
        self.drills = drills
        self.selected_drill_id: Optional[str] = None
        self.export_notice: str = ""
        self._btn_rects: Dict[str, pygame.Rect] = {}

    def handle_click(self, pos: Tuple[int, int], storage: PersistenceService) -> Optional[str]:
        for key, rect in self._btn_rects.items():
            if rect.collidepoint(pos):
                if key == "back":
                    return "back"
                if key == "export_csv":
                    out = storage.export_csv()
                    self.export_notice = f"已导出 CSV：{out.name}"
                    return None
                if key == "filter_all":
                    self.selected_drill_id = None
                    return None
                if key.startswith("filter:"):
                    self.selected_drill_id = key.split(":", 1)[1]
                    return None
        return None

    def render(
        self,
        surface: pygame.Surface,
        storage: PersistenceService,
        mouse_pos: Tuple[int, int],
    ) -> None:
        w, h = surface.get_size()
        surface.fill(BG_DARK)
        self._btn_rects.clear()
        pad = 20

        # 顶栏
        hdr = pygame.Rect(pad, 14, w - pad * 2, 52)
        draw_rect_panel(surface, hdr, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)
        r_back = pygame.Rect(hdr.x + 12, hdr.y + 10, 96, 32)
        draw_button(surface, r_back, "← 返回", self.fonts.get(13, bold=True), mouse_pos)
        self._btn_rects["back"] = r_back

        surface.blit(self.fonts.get(19, bold=True).render("个人成长档案与历史趋势", True, TEXT_PRIMARY), (r_back.right + 18, hdr.y + 13))

        r_csv = pygame.Rect(hdr.right - 142, hdr.y + 10, 128, 32)
        draw_button(surface, r_csv, "导出 CSV 数据", self.fonts.get(13, bold=True), mouse_pos, primary=True)
        self._btn_rects["export_csv"] = r_csv

        if self.export_notice:
            ns = self.fonts.get(12).render(self.export_notice, True, ACCENT_GREEN)
            surface.blit(ns, (r_csv.x - ns.get_width() - 16, hdr.y + 18))

        # 项目筛选芯片栏
        fy = hdr.bottom + 10
        fx = pad
        f_chip = self.fonts.get(12)
        r_all = pygame.Rect(fx, fy, 64, 26)
        draw_button(surface, r_all, "全部", f_chip, mouse_pos, active=(self.selected_drill_id is None), radius=5)
        self._btn_rects["filter_all"] = r_all
        fx += 70

        for d in self.drills:
            tw = max(72, f_chip.size(d.short_name)[0] + 18)
            if fx + tw > w - pad:
                fx = pad
                fy += 32
            rc = pygame.Rect(fx, fy, tw, 26)
            draw_button(surface, rc, d.short_name, f_chip, mouse_pos, active=(self.selected_drill_id == d.id), radius=5)
            self._btn_rects[f"filter:{d.id}"] = rc
            fx += tw + 6

        sessions = storage.get_recent_sessions(limit=40, drill_id=self.selected_drill_id)
        activity = storage.get_daily_activity(days=28)

        # 中部：左趋势折线图 + 右 28 天热身打卡格
        mid_y = fy + 38
        mid_h = 225
        chart_w = int((w - pad * 3) * 0.65)
        cal_w = w - pad * 3 - chart_w
        chart_rect = pygame.Rect(pad, mid_y, chart_w, mid_h)
        cal_rect = pygame.Rect(chart_rect.right + pad, mid_y, cal_w, mid_h)

        self._draw_trend_chart(surface, chart_rect, list(reversed(sessions)))
        self._draw_calendar_card(surface, cal_rect, activity)

        # 下部：近期训练列表
        tbl_rect = pygame.Rect(pad, mid_y + mid_h + 14, w - pad * 2, h - (mid_y + mid_h + 30))
        self._draw_sessions_table(surface, tbl_rect, sessions)

    def _draw_trend_chart(self, surface: pygame.Surface, rect: pygame.Rect, sessions_asc: List[Dict[str, Any]]) -> None:
        draw_rect_panel(surface, rect, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)
        surface.blit(self.fonts.get(14, bold=True).render("历史成绩趋势（青=综合分  绿=干净利落度）", True, TEXT_PRIMARY), (rect.x + 14, rect.y + 10))
        plot = pygame.Rect(rect.x + 42, rect.y + 38, rect.width - 58, rect.height - 58)
        pygame.draw.rect(surface, (14, 17, 23), plot, border_radius=6)

        for v in (0, 50, 100):
            gy = plot.bottom - int((v / 100.0) * plot.height)
            pygame.draw.line(surface, (34, 42, 54), (plot.x, gy), (plot.right, gy), 1)
            surface.blit(self.fonts.get(11, mono=True).render(str(v), True, TEXT_MUTED), (rect.x + 12, gy - 6))

        if len(sessions_asc) < 2:
            t = self.fonts.get(13).render("完成 2 次及以上训练后自动绘制成长曲线", True, TEXT_MUTED)
            surface.blit(t, t.get_rect(center=plot.center))
            return

        step = plot.width / max(1, len(sessions_asc) - 1)
        pts_o, pts_c = [], []
        for i, s in enumerate(sessions_asc):
            px = plot.x + int(i * step)
            po = plot.bottom - int(max(0.0, min(100.0, s["overall_score"])) / 100.0 * plot.height)
            pc = plot.bottom - int(max(0.0, min(100.0, s["cleanliness_score"])) / 100.0 * plot.height)
            pts_o.append((px, po))
            pts_c.append((px, pc))

        pygame.draw.lines(surface, ACCENT_CYAN, False, pts_o, 2)
        pygame.draw.lines(surface, ACCENT_GREEN, False, pts_c, 2)
        for p in pts_o:
            pygame.draw.circle(surface, ACCENT_CYAN, p, 3)

    def _draw_calendar_card(self, surface: pygame.Surface, rect: pygame.Rect, activity: List[Tuple[str, int, float]]) -> None:
        draw_rect_panel(surface, rect, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)
        surface.blit(self.fonts.get(14, bold=True).render("近期训练打卡热力", True, TEXT_PRIMARY), (rect.x + 14, rect.y + 10))
        total_runs = sum(a[1] for a in activity)
        total_min = sum(a[2] for a in activity) / 60.0
        surface.blit(
            self.fonts.get(12).render(f"近 28 天共训练 {total_runs} 组 · 累计 {total_min:.1f} 分钟", True, ACCENT_GREEN),
            (rect.x + 14, rect.y + 34),
        )

        # 4 行 x 7 列热力格
        act_map = {d: cnt for d, cnt, _ in activity}
        from datetime import datetime, timedelta
        today = datetime.now().date()
        gx0 = rect.x + 18
        gy0 = rect.y + 64
        cell = min(28, (rect.width - 56) // 7)
        for i in range(28):
            day = today - timedelta(days=27 - i)
            cnt = act_map.get(day.strftime("%Y-%m-%d"), 0)
            col = (26, 32, 42) if cnt == 0 else ((28, 92, 68) if cnt <= 2 else ((38, 156, 102) if cnt <= 5 else ACCENT_GREEN))
            r = pygame.Rect(gx0 + (i % 7) * (cell + 6), gy0 + (i // 7) * (cell + 6), cell, cell)
            pygame.draw.rect(surface, col, r, border_radius=4)

    def _draw_sessions_table(self, surface: pygame.Surface, rect: pygame.Rect, sessions: List[Dict[str, Any]]) -> None:
        draw_rect_panel(surface, rect, bg=BG_PANEL, border=BORDER_SUBTLE, radius=10)
        f_hdr = self.fonts.get(12, bold=True)
        f_row = self.fonts.get(12, mono=True)
        cols = [
            ("时间", 16),
            ("训练项目", 170),
            ("武器", 420),
            ("总分", 500),
            ("干净度", 580),
            ("命中率", 665),
            ("反应耗时", 755),
            ("击杀", 855),
        ]
        for lbl, ox in cols:
            if rect.x + ox < rect.right - 40:
                surface.blit(f_hdr.render(lbl, True, TEXT_SECONDARY), (rect.x + ox, rect.y + 10))
        pygame.draw.line(surface, BORDER_SUBTLE, (rect.x + 12, rect.y + 32), (rect.right - 12, rect.y + 32), 1)

        ry = rect.y + 40
        for s in sessions:
            if ry + 22 > rect.bottom - 8:
                break
            vals = [
                s["timestamp_iso"][5:16],
                s["drill_name"][:18],
                s["weapon_id"].upper(),
                f"{s['overall_score']:.1f}",
                f"{s['cleanliness_score']:.1f}",
                f"{s['accuracy_pct']:.0f}%",
                f"{s['avg_rt_ms']:.0f}ms",
                str(s["kills"]),
            ]
            for val, (_, ox) in zip(vals, cols):
                if rect.x + ox < rect.right - 40:
                    surface.blit(f_row.render(val, True, TEXT_PRIMARY), (rect.x + ox, ry))
            ry += 24
