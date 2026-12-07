"""瞄准干净利落度、三段反应时间、疲劳检测、诊断引擎与 CS 准星解析单元测试。"""

from __future__ import annotations
import unittest

from src.core.analytics.diagnostics import generate_diagnostics
from src.core.analytics.metrics import MetricsAnalyzer
from src.core.models import CrosshairConfig, ShotRecord


class TestAnalyticsAndCrosshair(unittest.TestCase):
    def test_clean_vs_dirty_flick(self) -> None:
        ana = MetricsAnalyzer()

        # 1. 干净利落一镜到位：从 (0, 0) 直线拉到 (10, 0)，稳停开火
        t0 = 1_000_000
        ana.start_flick_tracking(1, t0, 0.0, 0.0, 10.0, 0.0, target_ang_radius=1.2)
        # 180ms 视觉反应启动，随后 120ms 直线匀速到 10.0，最后 40ms 稳停
        for i in range(1, 18):
            ana.record_aim_sample(t0 + i * 10_000, 0.0, 0.0)
        for i in range(1, 13):
            ana.record_aim_sample(t0 + (18 + i) * 10_000, 10.0 * (i / 12.0), 0.0)
        for i in range(1, 5):
            ana.record_aim_sample(t0 + (30 + i) * 10_000, 10.0, 0.0)

        clean_rec = ana.finish_flick(t0 + 350_000, 10.0, 0.0, hit=True, headshot=True, elapsed_sec=1.0)
        self.assertIsNotNone(clean_rec)
        self.assertGreater(clean_rec.path_efficiency, 0.95)
        self.assertFalse(clean_rec.overshoot)
        self.assertGreater(clean_rec.cleanliness_score, 85.0)
        self.assertTrue(clean_rec.is_clean_kill)
        self.assertAlmostEqual(
            clean_rec.irt_ms + clean_rec.ttt_ms + clean_rec.confirm_ms,
            clean_rec.total_rt_ms,
            delta=0.5,
        )

        # 2. 脏枪：拉到 14.5° 明显甩过头再折返微调多次
        t1 = 2_000_000
        ana.start_flick_tracking(2, t1, 0.0, 0.0, 10.0, 0.0, target_ang_radius=1.2)
        path_pts = [0.0, 0.0, 4.0, 9.0, 13.5, 14.5, 12.0, 8.8, 11.2, 9.6, 10.2, 10.0]
        for idx, yv in enumerate(path_pts):
            ana.record_aim_sample(t1 + (idx + 1) * 35_000, yv, 1.5 if idx == 4 else 0.0)
        dirty_rec = ana.finish_flick(t1 + 500_000, 10.0, 0.0, hit=True, headshot=True, elapsed_sec=2.0)
        self.assertIsNotNone(dirty_rec)
        self.assertTrue(dirty_rec.overshoot)
        self.assertGreater(dirty_rec.overshoot_deg, 3.0)
        self.assertGreaterEqual(dirty_rec.micro_corrections, 1)
        self.assertLess(dirty_rec.cleanliness_score, clean_rec.cleanliness_score - 25.0)
        self.assertFalse(dirty_rec.is_clean_kill)

    def test_diagnostics_rules(self) -> None:
        fake_summary = {
            "overall_score": 58.0,
            "shots_fired": 25,
            "details": {
                "cs_total": 10,
                "cs_overlap_pct": 40.0,
                "cs_gap_pct": 10.0,
                "cs_overstrafe_pct": 10.0,
                "cs_perfect_pct": 40.0,
                "accurate_shot_pct": 60.0,
                "avg_sync_delta_ms": -35.0,
                "overshoot_rate_pct": 45.0,
                "avg_overshoot_deg": 1.8,
                "path_efficiency_pct": 74.0,
                "avg_micro_time_ms": 210.0,
                "avg_irt_ms": 210.0,
                "avg_confirm_ms": 180.0,
            },
        }
        tips = generate_diagnostics("strafe_shoot", fake_summary)
        self.assertGreaterEqual(len(tips), 2)
        joined = " ".join(tips)
        self.assertIn("重叠", joined)
        self.assertIn("滑步", joined)

    def test_cs_crosshair_console_parser(self) -> None:
        ch = CrosshairConfig()
        cmd = "cl_crosshairsize 2.5; cl_crosshairthickness 1; cl_crosshairgap -3; cl_crosshairdot 1; cl_crosshair_t 1; cl_crosshaircolor 4;"
        cnt = ch.apply_cs_console_string(cmd)
        self.assertEqual(cnt, 6)
        self.assertEqual(ch.size, 2.5)
        self.assertEqual(ch.gap, -3.0)
        self.assertTrue(ch.dot)
        self.assertTrue(ch.t_style)
        self.assertEqual((ch.color_r, ch.color_g, ch.color_b), (0, 240, 255))


if __name__ == "__main__":
    unittest.main()
