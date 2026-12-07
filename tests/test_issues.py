"""针对 issue 修复与新增功能的专项测试：M4A1-S 压枪、科学遇敌急停、精准微调、鼠标控制力。"""

from __future__ import annotations
import math
import os
from pathlib import Path
import random
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from src.core.clock import MockClock
from src.core.models import UserProfile
from src.game.audio import AudioEngine
from src.game.camera.fps_camera import FPSCameraController
from src.game.session.drill_session import DrillSessionController
from src.storage.persistence import load_drills, load_weapons


ROOT = Path(__file__).resolve().parent.parent


class TestIssueFixesAndNewDrills(unittest.TestCase):
    def _make_session(self) -> tuple[DrillSessionController, MockClock]:
        weapons = load_weapons(ROOT / "config")
        drills = load_drills(ROOT / "config")
        profile = UserProfile(countdown_sec=0)
        cam = FPSCameraController(1280, 720)
        cam.apply_profile(profile)
        audio = AudioEngine()
        audio.enabled = False
        clock = MockClock(1_000_000)
        sess = DrillSessionController(
            weapons=weapons,
            drills=drills,
            profile=profile,
            camera=cam,
            audio=audio,
            clock=clock,
            rng=random.Random(42),
        )
        return sess, clock

    def test_bug1_m4a1s_spray_control_full_rounds_and_switch(self) -> None:
        """Bug 1 回归测试：M4A1-S (20发弹匣) 在压枪训练中应能完整连射多轮且不卡弹。"""
        sess, clock = self._make_session()
        sess.start_drill("aim_03_full_spray", weapon_override="m4a1s")
        self.assertEqual(sess.state, "RUNNING")
        self.assertEqual(sess.weapon_sys.preset.id, "m4a1s")
        self.assertEqual(sess.spray_round_limit, 20)
        self.assertEqual(sess.weapon_sys.ammo, 20)

        dt = 1.0 / 128.0
        dt_us = int(round(dt * 1_000_000))
        sess.input_mgr.on_key("FIRE", True, clock.now_us())

        # 持续按住开火约 5.5 秒，应顺利打完至少 2 整轮（40 发），绝不卡死在 20 发
        for _ in range(int(5.5 / dt)):
            sess.step_physics(dt)
            clock.advance_us(dt_us)

        self.assertGreaterEqual(sess.reps_done, 2)
        self.assertGreaterEqual(len(sess.metrics.shots), 40)

        # 测试中途切枪：从 AK-47 切到 M4A1-S 同样立刻适配 20 发并可正常开火
        sess.start_drill("aim_03_full_spray", weapon_override="ak47")
        self.assertEqual(sess.spray_round_limit, 30)
        sess.switch_weapon_in_session("m4a1s")
        self.assertEqual(sess.spray_round_limit, 20)
        self.assertEqual(sess.weapon_sys.ammo, 20)
        sess.input_mgr.on_key("FIRE", True, clock.now_us())
        for _ in range(int(2.6 / dt)):
            sess.step_physics(dt)
            clock.advance_us(dt_us)
        self.assertGreaterEqual(sess.reps_done, 1)
        self.assertGreaterEqual(len(sess.metrics.shots), 20)

    def test_suggest2_scientific_cs_repeat_encounter_stop_shoot(self) -> None:
        """Suggest 2 测试：基础急停训练升级为遇敌刷靶 + 急停同步开火闭环。"""
        sess, clock = self._make_session()
        sess.start_drill("cs_repeat_ad")
        self.assertTrue(sess.cs_repeat_require_fire)
        self.assertEqual(len(sess.targets.active_targets()), 0)

        dt = 1.0 / 128.0
        dt_us = int(round(dt * 1_000_000))

        # 按住提示方向键加速移动，直到遇敌信号触发并刷新人形靶
        move_key = sess.repeat_dir
        opp_key = "D" if move_key == "A" else "A"
        sess.input_mgr.on_key(move_key, True, clock.now_us())

        triggered = False
        for _ in range(300):
            sess.step_physics(dt)
            clock.advance_us(dt_us)
            if sess.repeat_phase == "stop_signal":
                triggered = True
                break
        self.assertTrue(triggered, "应在合理短持键时间内触发遇敌急停信号")
        self.assertEqual(len(sess.targets.active_targets()), 1, "遇敌信号应刷新实战靶标")

        # 执行标准急停并在进入精准窗口瞬间同步开火
        sess.input_mgr.on_key(move_key, False, clock.now_us())
        sess.input_mgr.on_key(opp_key, True, clock.now_us())
        fired = False
        for _ in range(80):
            sess.step_physics(dt)
            if sess.physics.is_accurate and not fired:
                sess.input_mgr.on_key(opp_key, False, clock.now_us())
                # 将准星对准刷出的遇敌靶头并同步开火
                tgt = sess.targets.active_targets()[0]
                cx, cy, cz = tgt.aim_center()
                ty, tp = sess.camera.world_point_to_angles(cx, cy, cz)
                sess.camera.reset_angles(ty, tp)
                sess.input_mgr.on_key("FIRE", True, clock.now_us())
                fired = True
            elif fired:
                sess.input_mgr.on_key("FIRE", False, clock.now_us())
            clock.advance_us(dt_us)
            if sess.reps_done >= 1:
                break

        self.assertGreaterEqual(sess.reps_done, 1)
        self.assertEqual(len(sess.cs_analyzer.events), 1)
        ev = sess.cs_analyzer.events[0]
        self.assertIn(ev.grade, ("S", "A"))
        self.assertIn("同步", ev.feedback)

        # 验证 G 键切换纯按键急停模式
        new_mode = sess.toggle_cs_repeat_fire_mode()
        self.assertFalse(new_mode)

    def test_suggest1_micro_adjust_drill(self) -> None:
        """Suggest 1 测试：精准微调训练始终在当前准星紧邻小角度刷靶并正确统计指标。"""
        sess, clock = self._make_session()
        sess.start_drill("aim_11_micro_adjust")
        self.assertEqual(sess.state, "RUNNING")
        self.assertEqual(len(sess.targets.active_targets()), 1)

        dt = 1.0 / 128.0
        dt_us = int(round(dt * 1_000_000))

        # 连续完成 5 次微调击杀，验证每次生成距离均在紧凑微调区间
        for _ in range(5):
            tgt = sess.targets.active_targets()[0]
            cx, cy, cz = tgt.aim_center()
            ty, tp = sess.camera.world_point_to_angles(cx, cy, cz)
            ang = math.hypot(ty - sess.camera.yaw, tp - sess.camera.pitch)
            self.assertGreaterEqual(ang, 1.0)
            self.assertLessEqual(ang, 6.2)

            # 模拟平滑小幅微调到靶心并点射
            sess.camera.reset_angles(ty, tp)
            sess.input_mgr.on_key("FIRE", True, clock.now_us())
            sess.step_physics(dt)
            clock.advance_us(dt_us)
            sess.input_mgr.on_key("FIRE", False, clock.now_us())
            for _ in range(25):
                sess.step_physics(dt)
                clock.advance_us(dt_us)

        self.assertEqual(sess.kills, 5)
        self.assertEqual(sess.toggle_micro_sub_mode(), "head_horizontal")
        summary = sess.finish_session()
        self.assertGreater(summary.details["avg_micro_dist_deg"], 1.0)
        self.assertAlmostEqual(summary.details["micro_first_hit_pct"], 100.0, delta=0.1)

    def test_suggest4_mouse_control_drill(self) -> None:
        """Suggest 4 测试：鼠标控制力平滑跟枪轨迹、锁心统计与诊断结算。"""
        sess, clock = self._make_session()
        sess.start_drill("aim_12_mouse_control")
        self.assertEqual(sess.state, "RUNNING")
        self.assertEqual(len(sess.targets.active_targets()), 1)

        dt = 1.0 / 128.0
        dt_us = int(round(dt * 1_000_000))

        # 模拟玩家平滑锁定靶球核心运行 2 秒
        for _ in range(int(2.0 / dt)):
            tgt = sess.targets.active_targets()[0]
            cx, cy, cz = tgt.aim_center()
            ty, tp = sess.camera.world_point_to_angles(cx, cy, cz)
            sess.camera.reset_angles(ty, tp)
            sess.step_physics(dt)
            clock.advance_us(dt_us)

        # 验证轨迹切换
        self.assertEqual(sess.cycle_mouse_control_pattern(), "horizontal")
        self.assertEqual(sess.cycle_mouse_control_pattern(), "figure8")
        self.assertEqual(sess.cycle_mouse_control_pattern(), "arc")

        summary = sess.finish_session()
        self.assertGreater(summary.details["time_on_target_pct"], 85.0)
        self.assertGreater(summary.details["mc_core_lock_pct"], 80.0)
        self.assertGreater(summary.details["mc_smoothness_score"], 75.0)
        self.assertGreaterEqual(len(sess.metrics.mc_timeline), 6)
        self.assertGreater(summary.overall_score, 75.0)


if __name__ == "__main__":
    unittest.main()
