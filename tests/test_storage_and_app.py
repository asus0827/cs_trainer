"""持久化层、全部 15 项训练模式热重置与完整 UI 无头端到端冒烟测试。"""

from __future__ import annotations
import os
from pathlib import Path
import tempfile
import time
import unittest

# 在无显示器/测试环境下使用 SDL dummy 驱动验证完整渲染管线
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from src.app import CSTrainerApp
from src.core.models import SessionSummary, UserProfile
from src.storage.persistence import PersistenceService


ROOT = Path(__file__).resolve().parent.parent


class TestStorageAndEndToEndApp(unittest.TestCase):
    def test_persistence_sqlite_and_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc = PersistenceService(Path(tmp))
            try:
                prof = svc.load_profile()
                prof.sensitivity = 1.45
                prof.dpi = 1600
                svc.save_profile(prof)
                prof2 = svc.load_profile()
                self.assertAlmostEqual(prof2.sensitivity, 1.45)
                self.assertEqual(prof2.dpi, 1600)

                s1 = SessionSummary(
                    session_id="s_001",
                    timestamp_iso="2026-12-07 10:20:00",
                    drill_id="aim_01_gridshot",
                    drill_name="1. 点小球",
                    module="aim",
                    weapon_id="usps",
                    duration_sec=45.0,
                    overall_score=82.5,
                    cleanliness_score=86.0,
                    reaction_score=80.0,
                    efficiency_score=79.0,
                    coordination_score=90.0,
                    kills=52,
                    shots_fired=60,
                    hits=52,
                    headshots=52,
                    accuracy_pct=86.7,
                    headshot_pct=100.0,
                    avg_rt_ms=340.0,
                    kpm=69.3,
                    details={"path_efficiency_pct": 91.2},
                    diagnostics=["表现优秀"],
                )
                svc.save_session_async(s1)
                svc.flush()

                bm = svc.get_drill_benchmarks("aim_01_gridshot")
                self.assertEqual(bm["count"], 1)
                self.assertEqual(bm["pb_score"], 82.5)

                csv_path = svc.export_csv()
                self.assertTrue(csv_path.exists())
                content = csv_path.read_text(encoding="utf-8-sig")
                self.assertIn("aim_01_gridshot", content)
            finally:
                svc.close()

    def test_all_drills_and_ui_views_smoke(self) -> None:
        """端到端启动应用，遍历全部 15 个训练项目、热重开耗时 < 50ms 以及全视图渲染无报错。"""
        with tempfile.TemporaryDirectory() as tmp:
            app = CSTrainerApp(root_dir=ROOT, width=1280, height=720)
            app.storage.close()
            app.storage = PersistenceService(Path(tmp))
            app.profile.countdown_sec = 0  # 测试跳过倒计时直接进入 RUNNING

            try:
                # 1. 主菜单三个 Tab 渲染
                for tab in ("counter_strafe", "aim", "playlists"):
                    app.menu_view.active_tab = tab
                    app.page = "MENU"
                    app.step_frame(1.0 / 60.0)

                # 2. 设置页与成长档案页渲染
                app.page = "SETTINGS"
                app.step_frame(1.0 / 60.0)
                app.page = "HISTORY"
                app.step_frame(1.0 / 60.0)

                # 3. 遍历全部 15 个内置训练项目：启动 -> 模拟操作与渲染 -> 测 R 键热重置耗时 -> 暂停 -> 结算复盘渲染
                self.assertGreaterEqual(len(app.drills), 15)
                for drill in app.drills:
                    app._enter_drill(drill.id)
                    self.assertEqual(app.session.state, "RUNNING")

                    # 模拟移动 + 瞄准 + 开火运行几帧
                    app.session.input_mgr.on_key("A", True)
                    app.session.input_mgr.on_mouse_move(12.0, -3.0)
                    app.session.input_mgr.on_key("FIRE", True)
                    for _ in range(4):
                        app.step_frame(1.0 / 60.0)
                    app.session.input_mgr.on_key("A", False)
                    app.session.input_mgr.on_key("D", True)
                    app.session.input_mgr.on_key("FIRE", False)
                    for _ in range(4):
                        app.step_frame(1.0 / 60.0)

                    # 验收文档 9.1 节：单局 R 键热重开耗时 <= 50ms
                    t_start = time.perf_counter()
                    app.session.restart_drill_fast()
                    reset_ms = (time.perf_counter() - t_start) * 1000.0
                    self.assertLess(reset_ms, 50.0, f"{drill.id} 热重开过慢: {reset_ms:.2f}ms")

                    # 暂停浮层渲染
                    app.session.pause()
                    app.step_frame(1.0 / 60.0)
                    app.session.resume()

                    # 提前结算并渲染复盘页
                    app.session.finish_session()
                    app._on_session_finished()
                    self.assertEqual(app.page, "SUMMARY")
                    app.step_frame(1.0 / 60.0)

                # 4. 套餐队列启动与组间休息阶段验证
                app._enter_playlist("warmup_10m")
                self.assertIsNotNone(app.session.active_playlist)
                app.session.enter_playlist_rest()
                self.assertEqual(app.session.state, "REST")
                app.step_frame(1.0 / 60.0)
                app.session.skip_rest()
                self.assertEqual(app.session.playlist_index, 1)
            finally:
                app.storage.close()
                import pygame
                pygame.quit()


if __name__ == "__main__":
    unittest.main()
