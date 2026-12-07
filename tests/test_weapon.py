"""武器配置、30 发弹道、移动扩散与 3D Hitscan 射线命中单元测试。"""

from __future__ import annotations
from pathlib import Path
import random
import unittest

from src.core.weapon.weapon_system import (
    HitTargetDesc,
    WeaponSystem,
    angles_to_dir,
    raycast_targets,
)
from src.storage.persistence import load_weapons


ROOT = Path(__file__).resolve().parent.parent


class TestWeaponSystem(unittest.TestCase):
    def setUp(self) -> None:
        self.weapons = load_weapons(ROOT / "config")

    def test_all_weapons_loaded(self) -> None:
        for wid in ("ak47", "m4a4", "m4a1s", "awp", "deagle", "usps"):
            self.assertIn(wid, self.weapons)
        self.assertEqual(len(self.weapons["ak47"].recoil_pattern), 30)
        self.assertEqual(len(self.weapons["m4a4"].recoil_pattern), 30)

    def test_recoil_progression_and_reset(self) -> None:
        ws = WeaponSystem(self.weapons["ak47"], rng=random.Random(1))
        now_us = 1_000_000
        pitches = []
        for _ in range(8):
            res = ws.try_fire(now_us, True, 0.0, 0.0, player_speed=0.0)
            self.assertTrue(res.fired)
            pitches.append(res.recoil_pitch)
            now_us += 105_000  # 105ms > 100ms 射速间隔
            ws.update(0.105, now_us, True)

        # 前 8 发垂直弹道应显著抬升
        self.assertGreater(pitches[-1], 4.5)
        self.assertEqual(ws.ammo, 22)

        # 停火 0.5 秒后弹道应完全重置回 0
        for _ in range(50):
            now_us += 10_000
            ws.update(0.01, now_us, False)
        self.assertAlmostEqual(ws.shots_in_spray, 0.0, delta=0.1)

    def test_move_inaccuracy_penalty(self) -> None:
        ws = WeaponSystem(self.weapons["ak47"], rng=random.Random(2))
        spread_still, acc_still = ws.compute_spread_deg(player_speed=20.0)
        spread_run, acc_run = ws.compute_spread_deg(player_speed=215.0)
        self.assertTrue(acc_still)
        self.assertFalse(acc_run)
        self.assertGreater(spread_run, spread_still * 10.0)

    def test_raycast_sphere_and_humanoid(self) -> None:
        origin = (0.0, 64.0, 0.0)
        sphere = HitTargetDesc(target_id=1, shape="sphere", x=0.0, y=64.0, z=-900.0, radius=15.0)
        hit = raycast_targets(origin, angles_to_dir(0.0, 0.0), [sphere])
        self.assertTrue(hit.hit)
        self.assertEqual(hit.target_id, 1)

        miss = raycast_targets(origin, angles_to_dir(10.0, 0.0), [sphere])
        self.assertFalse(miss.hit)

        human = HitTargetDesc(target_id=2, shape="humanoid", x=0.0, y=0.0, z=-900.0, radius=6.8, head_y_offset=65.0)
        hs = raycast_targets(origin, angles_to_dir(0.0, 0.06), [human])
        self.assertTrue(hs.hit)
        self.assertTrue(hs.headshot)

        body = raycast_targets(origin, angles_to_dir(0.0, -2.0), [human])
        self.assertTrue(body.hit)
        self.assertFalse(body.headshot)


if __name__ == "__main__":
    unittest.main()
