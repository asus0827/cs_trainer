"""CS 物理校准测试（对齐文档 9.2 节验收标准）与急停四态分析器单元测试。"""

from __future__ import annotations
import unittest

from src.core.clock import MockClock
from src.core.input.input_manager import InputManager
from src.core.models import UserProfile
from src.core.physics.counter_strafe import CounterStrafeAnalyzer
from src.core.physics.movement import MovementPhysics
from src.game.camera.fps_camera import FPSCameraController


class TestCSPhysicsAndCounterStrafe(unittest.TestCase):
    def test_ak47_natural_stop_vs_counter_strafe_timing(self) -> None:
        """
        验证 AK-47 (MaxSpeed=215 u/s, 34% 精准阈值=73.1 u/s) 在 128Hz 下：
        - 自然松键滑停跌破 73.1 u/s 耗时约 195~225ms
        - 完美反按急停跌破 73.1 u/s 耗时约 65~95ms（对齐 CS 实测 ~75-85ms）
        """
        dt = 1.0 / 128.0
        # 1. 自然滑停
        p1 = MovementPhysics(max_speed=215.0, accurate_ratio=0.34)
        t_us = 0
        # 先按住 D 加速到满速
        for _ in range(128):
            p1.step(1.0, 0.0, 0.0, dt, t_us, clamp_arena=False)
            t_us += int(dt * 1_000_000)
        self.assertAlmostEqual(p1.speed, 215.0, delta=0.5)

        start_us = t_us
        natural_ms = None
        for _ in range(100):
            p1.step(0.0, 0.0, 0.0, dt, t_us, clamp_arena=False)
            t_us += int(dt * 1_000_000)
            if p1.is_accurate:
                natural_ms = (t_us - start_us) / 1000.0
                break
        self.assertIsNotNone(natural_ms)
        self.assertGreaterEqual(natural_ms, 185.0)
        self.assertLessEqual(natural_ms, 230.0)

        # 2. 完美反按急停（松 D 瞬间立刻按 A）
        p2 = MovementPhysics(max_speed=215.0, accurate_ratio=0.34)
        t_us = 0
        for _ in range(128):
            p2.step(1.0, 0.0, 0.0, dt, t_us, clamp_arena=False)
            t_us += int(dt * 1_000_000)
        start_us = t_us
        cs_ms = None
        for _ in range(64):
            p2.step(-1.0, 0.0, 0.0, dt, t_us, clamp_arena=False)
            t_us += int(dt * 1_000_000)
            if p2.is_accurate:
                cs_ms = (t_us - start_us) / 1000.0
                break
        self.assertIsNotNone(cs_ms)
        self.assertGreaterEqual(cs_ms, 60.0)
        self.assertLessEqual(cs_ms, 95.0)
        self.assertLess(cs_ms, natural_ms * 0.5)

    def test_camera_360_sensitivity_calibration(self) -> None:
        """验证鼠标转角公式 360° 误差严格 < 0.5%（对齐文档 9.2 节）。"""
        profile = UserProfile(dpi=800, sensitivity=1.25, m_yaw=0.022, aspect_mode="16:9")
        cam = FPSCameraController(1920, 1080)
        cam.apply_profile(profile)

        counts_for_360 = 360.0 / (profile.sensitivity * profile.m_yaw)
        total_yaw = 0.0
        steps = 100
        per_step = counts_for_360 / steps
        for _ in range(steps):
            dyaw, _ = cam.apply_mouse_delta(per_step, 0.0)
            total_yaw += dyaw

        err_pct = abs(total_yaw - 360.0) / 360.0 * 100.0
        self.assertLess(err_pct, 0.5)
        # 验证 16:9 Hor+ HFOV ≈ 106.26°
        self.assertAlmostEqual(cam.hfov_deg, 106.26, delta=0.1)

        # 验证 AWP 开镜后 FOV 与灵敏度缩放
        cam.set_scope(1, 40.0, 15.0)
        dyaw_scoped, _ = cam.apply_mouse_delta(100.0, 0.0)
        cam.set_scope(0)
        dyaw_unscoped, _ = cam.apply_mouse_delta(100.0, 0.0)
        self.assertLess(dyaw_scoped, dyaw_unscoped * 0.5)

    def test_counter_strafe_four_states(self) -> None:
        """验证急停分析器精准识别：完美急停 / 重叠 Overlap / 空窗 Gap / 反滑 Over-strafe。"""
        dt = 1.0 / 128.0
        dt_us = int(round(dt * 1_000_000))

        def run_scenario(release_orig_ms: float, press_opp_ms: float, hold_opp_ms: float):
            clock = MockClock(0)
            inp = InputManager(clock=clock)
            phys = MovementPhysics(max_speed=215.0, accurate_ratio=0.34)
            ana = CounterStrafeAnalyzer(accurate_threshold=phys.accurate_threshold)

            # 按住 A 跑 0.8s 达到满速
            inp.on_key("A", True, clock.now_us())
            for _ in range(100):
                wr, wf = inp.get_wish_axes()
                phys.step(wr, wf, 0.0, dt, clock.now_us(), clamp_arena=False)
                clock.advance_us(dt_us)

            sig_us = clock.now_us()
            ana.begin_repeat_trial("A", sig_us, phys.vx, phys.vz, stable_hold_ms=80.0)

            ev = None
            for step_i in range(180):
                el_ms = (clock.now_us() - sig_us) / 1000.0
                if el_ms >= release_orig_ms and inp.keys_down["A"]:
                    inp.on_key("A", False, clock.now_us())
                if el_ms >= press_opp_ms and el_ms < press_opp_ms + hold_opp_ms:
                    inp.on_key("D", True, clock.now_us())
                elif el_ms >= press_opp_ms + hold_opp_ms:
                    inp.on_key("D", False, clock.now_us())

                wr, wf = inp.get_wish_axes()
                spd = phys.step(wr, wf, 0.0, dt, clock.now_us(), clamp_arena=False)
                ev = ana.update_repeat_trial(inp.keys_down, phys.vx, phys.vz, spd, clock.now_us())
                if ev is not None:
                    break
                clock.advance_us(dt_us)
            return ev

        ev_perfect = run_scenario(release_orig_ms=150.0, press_opp_ms=156.0, hold_opp_ms=105.0)
        self.assertIsNotNone(ev_perfect)
        self.assertEqual(ev_perfect.state, "perfect")
        self.assertIn(ev_perfect.grade, ("S", "A"))

        ev_overlap = run_scenario(release_orig_ms=185.0, press_opp_ms=145.0, hold_opp_ms=110.0)
        self.assertIsNotNone(ev_overlap)
        self.assertEqual(ev_overlap.state, "overlap")
        self.assertLess(ev_overlap.switch_gap_ms, -15.0)

        ev_gap = run_scenario(release_orig_ms=140.0, press_opp_ms=200.0, hold_opp_ms=80.0)
        self.assertIsNotNone(ev_gap)
        self.assertEqual(ev_gap.state, "gap")
        self.assertGreater(ev_gap.switch_gap_ms, 30.0)

        ev_over = run_scenario(release_orig_ms=140.0, press_opp_ms=148.0, hold_opp_ms=260.0)
        self.assertIsNotNone(ev_over)
        self.assertEqual(ev_over.state, "over_strafe")
        self.assertGreater(ev_over.overshoot_speed, 32.0)


if __name__ == "__main__":
    unittest.main()
