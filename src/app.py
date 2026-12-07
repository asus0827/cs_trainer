"""主应用控制器：管理 SDL Raw Input 窗口、固定步长物理循环与多视图状态路由。"""

from __future__ import annotations
import os
from pathlib import Path
from typing import Dict, Optional
import pygame

from src.core.clock import MonotonicClock
from src.game.audio import AudioEngine
from src.game.camera.fps_camera import FPSCameraController
from src.game.session.drill_session import DrillSessionController
from src.storage.persistence import PersistenceService, load_drills, load_playlists, load_weapons
from src.ui.hud.hud_renderer import HUDRenderer
from src.ui.menu_view import MenuView
from src.ui.renderer_3d import ArenaRenderer3D
from src.ui.replay.replay_views import HistoryView, SummaryView
from src.ui.settings.settings_view import PauseOverlayView, SettingsView
from src.ui.theme import FontManager


KEY_MAP = {
    pygame.K_w: "W",
    pygame.K_a: "A",
    pygame.K_s: "S",
    pygame.K_d: "D",
}

WEAPON_HOTKEYS = {
    pygame.K_1: "ak47",
    pygame.K_2: "m4a4",
    pygame.K_3: "m4a1s",
    pygame.K_4: "awp",
    pygame.K_5: "deagle",
    pygame.K_6: "usps",
}


class CSTrainerApp:
    """独立可视化 CS 急停与瞄准训练器主应用。"""

    def __init__(self, root_dir: Path, width: int = 1366, height: int = 768) -> None:
        self.root_dir = Path(root_dir)
        self.config_dir = self.root_dir / "config"
        self.data_dir = self.root_dir / "data"

        # 启用 SDL2 原始相对鼠标输入（绕过 Windows 指针加速与缩放）
        os.environ.setdefault("SDL_MOUSE_RELATIVE_MODE_WARP", "0")
        os.environ.setdefault("SDL_MOUSE_RELATIVE_SYSTEM_SCALE", "0")
        os.environ.setdefault("SDL_HINT_MOUSE_RELATIVE_SCALING", "0")

        pygame.init()
        pygame.display.set_caption("CS Trainer · 独立可视化急停与瞄准训练器")

        self.fullscreen = False
        self.windowed_size = (width, height)
        self.screen = pygame.display.set_mode((width, height), pygame.RESIZABLE)

        self.clock_mono = MonotonicClock()
        self.pg_clock = pygame.time.Clock()

        # 加载外置配置与本地持久化服务
        self.weapons = load_weapons(self.config_dir)
        self.drills = load_drills(self.config_dir)
        self.playlists = load_playlists(self.config_dir)
        self.playlists_by_id = {p.id: p for p in self.playlists}
        self.storage = PersistenceService(self.data_dir)
        self.profile = self.storage.load_profile()

        # 初始化引擎核心组件
        self.audio = AudioEngine()
        self.audio.apply_profile(self.profile)
        self.camera = FPSCameraController(width, height)
        self.camera.apply_profile(self.profile)

        self.session = DrillSessionController(
            weapons=self.weapons,
            drills=self.drills,
            profile=self.profile,
            camera=self.camera,
            audio=self.audio,
            clock=self.clock_mono,
        )

        # 初始化渲染器与全部页面视图
        self.fonts = FontManager()
        self.renderer_3d = ArenaRenderer3D()
        self.hud = HUDRenderer(self.fonts)
        self.menu_view = MenuView(self.fonts, self.drills, self.playlists, self.weapons)
        self.summary_view = SummaryView(self.fonts)
        self.history_view = HistoryView(self.fonts, self.drills)
        self.settings_view = SettingsView(self.fonts)
        self.pause_view = PauseOverlayView(self.fonts)

        self.page: str = "MENU"  # MENU / DRILL / SUMMARY / HISTORY / SETTINGS
        self.running: bool = True
        self._mouse_locked: bool = False
        self._saved_summary_id: Optional[str] = None
        self._cached_benchmarks: Dict[str, float] = {}
        self._physics_accum: float = 0.0

    def _set_mouse_locked(self, locked: bool) -> None:
        if locked == self._mouse_locked:
            return
        self._mouse_locked = locked
        pygame.event.set_grab(locked)
        pygame.mouse.set_visible(not locked)
        if locked:
            # 丢弃进入捕获瞬间的残余相对位移，避免准星瞬间跳飞
            pygame.mouse.get_rel()

    def _toggle_fullscreen(self) -> None:
        self.fullscreen = not self.fullscreen
        if self.fullscreen:
            self.windowed_size = self.screen.get_size()
            self.screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
        else:
            self.screen = pygame.display.set_mode(self.windowed_size, pygame.RESIZABLE)
        w, h = self.screen.get_size()
        self.camera.set_viewport(w, h)

    def _enter_drill(self, drill_id: str) -> None:
        self._saved_summary_id = None
        self.session.start_drill(drill_id, weapon_override=self.menu_view.selected_weapon_override)
        self.page = "DRILL"
        self._set_mouse_locked(True)

    def _enter_playlist(self, playlist_id: str) -> None:
        pl = self.playlists_by_id.get(playlist_id)
        if pl is None:
            return
        self._saved_summary_id = None
        self.session.start_playlist(pl)
        self.page = "DRILL"
        self._set_mouse_locked(True)

    def _on_session_finished(self) -> None:
        summary = self.session.last_summary
        if summary is None:
            return
        if self._saved_summary_id != summary.session_id:
            self._cached_benchmarks = self.storage.get_drill_benchmarks(summary.drill_id, exclude_session_id=summary.session_id)
            self.storage.save_session_async(summary)
            self._saved_summary_id = summary.session_id
        self.page = "SUMMARY"
        self._set_mouse_locked(False)

    def _handle_events(self) -> None:
        now_us = self.clock_mono.now_us()
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False
                return

            if event.type == pygame.VIDEORESIZE and not self.fullscreen:
                w = max(960, event.w)
                h = max(620, event.h)
                self.screen = pygame.display.set_mode((w, h), pygame.RESIZABLE)
                self.camera.set_viewport(w, h)
                continue

            if event.type == pygame.WINDOWFOCUSLOST:
                if self.page == "DRILL" and self.session.state in ("RUNNING", "COUNTDOWN"):
                    self.session.pause()
                    self._set_mouse_locked(False)
                continue

            if event.type == pygame.KEYDOWN and event.key == pygame.K_F11:
                self._toggle_fullscreen()
                continue

            # 分页面分发事件
            if self.page == "DRILL":
                self._handle_drill_event(event, now_us)
            elif self.page == "MENU":
                self._handle_menu_event(event)
            elif self.page == "SUMMARY":
                self._handle_summary_event(event)
            elif self.page == "HISTORY":
                self._handle_history_event(event)
            elif self.page == "SETTINGS":
                self._handle_settings_event(event)

    def _handle_menu_event(self, event: pygame.event.Event) -> None:
        if event.type == pygame.MOUSEWHEEL:
            self.menu_view.handle_scroll(event.y)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            res = self.menu_view.handle_click(event.pos)
            if res is None:
                return
            action, payload = res
            if action == "start_drill":
                self._enter_drill(payload)
            elif action == "start_playlist":
                self._enter_playlist(payload)
            elif action == "open_history":
                self.page = "HISTORY"
            elif action == "open_settings":
                self.page = "SETTINGS"

    def _handle_drill_event(self, event: pygame.event.Event, now_us: int) -> None:
        # 暂停浮层交互
        if self.session.state == "PAUSED":
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    self.session.resume()
                    self._set_mouse_locked(True)
                elif event.key == pygame.K_r:
                    self._saved_summary_id = None
                    self.session.restart_drill_fast()
                    self._set_mouse_locked(True)
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                act = self.pause_view.handle_click(event.pos, self.profile, self.storage)
                if act == "resume":
                    self.session.resume()
                    self._set_mouse_locked(True)
                elif act == "restart":
                    self._saved_summary_id = None
                    self.session.restart_drill_fast()
                    self._set_mouse_locked(True)
                elif act == "finish":
                    self.session.finish_session()
                    self._on_session_finished()
                elif act == "menu":
                    self.session.stop_to_menu()
                    self.page = "MENU"
                    self._set_mouse_locked(False)
                elif act == "updated":
                    self.camera.apply_profile(self.profile)
                    self.audio.apply_profile(self.profile)
            return

        # 套餐组间放松阶段
        if self.session.state == "REST":
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_SPACE:
                    self._saved_summary_id = None
                    self.session.skip_rest()
                    self._set_mouse_locked(True)
                elif event.key == pygame.K_ESCAPE:
                    self.session.stop_to_menu()
                    self.page = "MENU"
                    self._set_mouse_locked(False)
            return

        # 正常训练中 / 倒计时中的低延迟输入采集
        if event.type == pygame.MOUSEMOTION and self._mouse_locked:
            dx, dy = event.rel
            self.session.input_mgr.on_mouse_move(float(dx), float(dy), now_us)
        elif event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 1:
                self.session.input_mgr.on_key("FIRE", True, now_us)
            elif event.button == 3:
                self.session.input_mgr.on_key("SCOPE", True, now_us)
                if self.session.state == "RUNNING":
                    lvl = self.session.weapon_sys.cycle_scope()
                    wp = self.session.weapon_sys.preset
                    self.camera.set_scope(lvl, wp.scope_fov_1, wp.scope_fov_2)
        elif event.type == pygame.MOUSEBUTTONUP:
            if event.button == 1:
                self.session.input_mgr.on_key("FIRE", False, now_us)
            elif event.button == 3:
                self.session.input_mgr.on_key("SCOPE", False, now_us)
        elif event.type == pygame.KEYDOWN:
            if event.key in KEY_MAP:
                self.session.input_mgr.on_key(KEY_MAP[event.key], True, now_us)
            elif event.key == pygame.K_ESCAPE:
                self.session.pause()
                self._set_mouse_locked(False)
            elif event.key == pygame.K_r:
                self._saved_summary_id = None
                self.session.restart_drill_fast()
                self._set_mouse_locked(True)
            elif event.key == pygame.K_g and self.session.drill:
                if self.session.drill.drill_type in ("spray_control", "burst_8"):
                    self.session.cycle_spray_assist()
                elif self.session.drill.drill_type == "headshot_line":
                    self.session.toggle_head_guide()
                elif self.session.drill.drill_type == "cs_repeat":
                    self.session.toggle_cs_repeat_fire_mode()
                elif self.session.drill.drill_type == "micro_adjust":
                    self.session.toggle_micro_sub_mode()
                elif self.session.drill.drill_type == "mouse_control":
                    self.session.cycle_mouse_control_pattern()
            elif event.key in WEAPON_HOTKEYS:
                self.session.switch_weapon_in_session(WEAPON_HOTKEYS[event.key])
        elif event.type == pygame.KEYUP:
            if event.key in KEY_MAP:
                self.session.input_mgr.on_key(KEY_MAP[event.key], False, now_us)

    def _handle_summary_event(self, event: pygame.event.Event) -> None:
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_r:
                self._saved_summary_id = None
                self.session.restart_drill_fast()
                self.page = "DRILL"
                self._set_mouse_locked(True)
            elif event.key == pygame.K_ESCAPE:
                self.session.stop_to_menu()
                self.page = "MENU"
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            act = self.summary_view.handle_click(event.pos)
            if act == "retry":
                self._saved_summary_id = None
                self.session.restart_drill_fast()
                self.page = "DRILL"
                self._set_mouse_locked(True)
            elif act == "next_playlist":
                self._saved_summary_id = None
                self.session.enter_playlist_rest()
                self.page = "DRILL"
                self._set_mouse_locked(False)
            elif act == "menu":
                self.session.stop_to_menu()
                self.page = "MENU"

    def _handle_history_event(self, event: pygame.event.Event) -> None:
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.page = "MENU"
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            act = self.history_view.handle_click(event.pos, self.storage)
            if act == "back":
                self.page = "MENU"

    def _handle_settings_event(self, event: pygame.event.Event) -> None:
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.page = "MENU"
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            act = self.settings_view.handle_click(event.pos, self.profile, self.storage)
            if act == "back":
                self.page = "MENU"
            elif act == "updated":
                self.camera.apply_profile(self.profile)
                self.audio.apply_profile(self.profile)

    def step_frame(self, frame_dt: float) -> None:
        """执行单帧的固定步长物理更新与渲染（也便于自动化冒烟测试直接单步驱动）。"""
        if self.page == "DRILL":
            fixed_dt = 1.0 / float(max(64, self.profile.tickrate))
            clamped = min(0.05, max(0.0, frame_dt))
            self._physics_accum += clamped
            steps = 0
            while self._physics_accum >= fixed_dt and steps < 8:
                self.session.step_physics(fixed_dt)
                self._physics_accum -= fixed_dt
                steps += 1
                if self.session.state == "SUMMARY":
                    self._on_session_finished()
                    break

        mouse_pos = pygame.mouse.get_pos()
        fps = self.pg_clock.get_fps()

        if self.page == "MENU":
            self.menu_view.render(self.screen, self.profile, mouse_pos)
        elif self.page == "DRILL":
            self.renderer_3d.render(self.screen, self.session)
            self.hud.render(self.screen, self.session, fps)
            if self.session.state == "PAUSED":
                self.pause_view.render(self.screen, self.profile, mouse_pos)
        elif self.page == "SUMMARY" and self.session.last_summary is not None:
            self.summary_view.render(self.screen, self.session, self.session.last_summary, self._cached_benchmarks, mouse_pos)
        elif self.page == "HISTORY":
            self.history_view.render(self.screen, self.storage, mouse_pos)
        elif self.page == "SETTINGS":
            self.settings_view.render(self.screen, self.profile, mouse_pos)

        pygame.display.flip()

    def run(self) -> None:
        try:
            prev_t = self.clock_mono.now_sec()
            while self.running:
                now_t = self.clock_mono.now_sec()
                frame_dt = now_t - prev_t
                prev_t = now_t

                self._handle_events()
                if not self.running:
                    break

                self.step_frame(frame_dt)
                cap = self.profile.fps_cap if self.page == "DRILL" else 120
                self.pg_clock.tick(cap)
        finally:
            self._set_mouse_locked(False)
            self.storage.close()
            pygame.quit()
