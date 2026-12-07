"""低延迟多通道程序化音效引擎（启动预加载常驻内存，零外部音频文件依赖）。"""

from __future__ import annotations
import numpy as np
import pygame
from typing import Dict, Optional
from src.core.models import UserProfile


class AudioEngine:
    """使用 NumPy 合成干净、低听觉疲劳的电竞音效，支持多声道并发混音与独立音量控制。"""

    SAMPLE_RATE = 44100

    def __init__(self) -> None:
        self.enabled: bool = False
        self._sounds: Dict[str, pygame.mixer.Sound] = {}
        self.master_volume: float = 0.65
        self.gun_volume: float = 0.45
        self.hit_volume: float = 0.85
        self.cue_volume: float = 0.70
        self.soft_gun: bool = True

        try:
            if not pygame.mixer.get_init():
                pygame.mixer.pre_init(self.SAMPLE_RATE, -16, 2, 256)
                pygame.mixer.init(self.SAMPLE_RATE, -16, 2, 256)
            pygame.mixer.set_num_channels(24)
            self.enabled = True
            self._build_all_sounds()
        except Exception:
            self.enabled = False

    def apply_profile(self, profile: UserProfile) -> None:
        self.master_volume = profile.master_volume
        self.gun_volume = profile.gun_volume
        self.hit_volume = profile.hit_volume
        self.cue_volume = profile.cue_volume
        self.soft_gun = profile.soft_gun_sound

    def _make_sound(self, mono_wave: np.ndarray) -> pygame.mixer.Sound:
        clipped = np.clip(mono_wave, -0.95, 0.95)
        pcm = (clipped * 32767.0).astype(np.int16)
        stereo = np.column_stack((pcm, pcm))
        return pygame.sndarray.make_sound(stereo)

    def _build_all_sounds(self) -> None:
        sr = self.SAMPLE_RATE
        rng = np.random.default_rng(42)

        # 1. 柔和步枪枪声（低频冲击 + 短滤波噪音，久练不刺耳）
        t = np.linspace(0, 0.085, int(sr * 0.085), endpoint=False)
        noise = rng.normal(0, 1, t.shape)
        # 简单一阶低通让噪音更厚实柔和
        for _ in range(3):
            noise = 0.5 * (noise + np.roll(noise, 1))
        thump = np.sin(2 * np.pi * (170 * np.exp(-t * 28.0)) * t) * np.exp(-t * 36.0)
        rifle_soft = (0.55 * thump + 0.50 * noise * np.exp(-t * 42.0)) * 0.75
        self._sounds["gun_rifle_soft"] = self._make_sound(rifle_soft)

        # 2. 拟真清脆步枪声
        rifle_sharp = (0.50 * thump + 0.85 * rng.normal(0, 1, t.shape) * np.exp(-t * 34.0)) * 0.80
        self._sounds["gun_rifle_sharp"] = self._make_sound(rifle_sharp)

        # 3. 手枪消音/清脆声（USP-S / Deagle）
        t_p = np.linspace(0, 0.065, int(sr * 0.065), endpoint=False)
        pistol = (
            0.45 * np.sin(2 * np.pi * 420 * np.exp(-t_p * 30.0) * t_p) * np.exp(-t_p * 48.0)
            + 0.45 * rng.normal(0, 1, t_p.shape) * np.exp(-t_p * 60.0)
        ) * 0.65
        self._sounds["gun_pistol"] = self._make_sound(pistol)

        # 4. AWP 重低音狙击声
        t_a = np.linspace(0, 0.22, int(sr * 0.22), endpoint=False)
        awp_n = rng.normal(0, 1, t_a.shape)
        for _ in range(2):
            awp_n = 0.5 * (awp_n + np.roll(awp_n, 1))
        awp = (
            0.75 * np.sin(2 * np.pi * (120 * np.exp(-t_a * 14.0)) * t_a) * np.exp(-t_a * 14.0)
            + 0.65 * awp_n * np.exp(-t_a * 18.0)
        ) * 0.85
        self._sounds["gun_awp"] = self._make_sound(awp)

        # 5. 清脆爆头“叮”（CS 经典高频谐波金属头盔感）
        t_h = np.linspace(0, 0.11, int(sr * 0.11), endpoint=False)
        hs = (
            0.55 * np.sin(2 * np.pi * 1680 * t_h)
            + 0.35 * np.sin(2 * np.pi * 2520 * t_h)
            + 0.20 * np.sin(2 * np.pi * 3360 * t_h)
        ) * np.exp(-t_h * 34.0)
        self._sounds["hit_head"] = self._make_sound(hs)

        # 6. 身体命中反馈（短促沉稳中频）
        t_b = np.linspace(0, 0.055, int(sr * 0.055), endpoint=False)
        body = (0.65 * np.sin(2 * np.pi * 620 * t_b) + 0.25 * np.sin(2 * np.pi * 310 * t_b)) * np.exp(-t_b * 52.0)
        self._sounds["hit_body"] = self._make_sound(body)

        # 7. 空枪/失误低沉提示
        t_m = np.linspace(0, 0.05, int(sr * 0.05), endpoint=False)
        miss = 0.35 * np.sin(2 * np.pi * 210 * t_m) * np.exp(-t_m * 55.0)
        self._sounds["miss"] = self._make_sound(miss)

        # 8. 急停信号触发 Beep（清晰高辨识）
        t_s = np.linspace(0, 0.075, int(sr * 0.075), endpoint=False)
        sig = 0.55 * np.sin(2 * np.pi * 980 * t_s) * np.exp(-t_s * 24.0)
        self._sounds["signal_beep"] = self._make_sound(sig)

        # 9. 急停进入精准窗口微音（柔和短滴）
        t_c = np.linspace(0, 0.035, int(sr * 0.035), endpoint=False)
        cue = 0.32 * np.sin(2 * np.pi * 1320 * t_c) * np.exp(-t_c * 65.0)
        self._sounds["strafe_ready"] = self._make_sound(cue)

        # 10. 倒计时滴答
        t_t = np.linspace(0, 0.05, int(sr * 0.05), endpoint=False)
        tick = 0.40 * np.sin(2 * np.pi * 740 * t_t) * np.exp(-t_t * 40.0)
        self._sounds["countdown"] = self._make_sound(tick)

        # 11. 移动超速开火警告（轻微低双音）
        t_w = np.linspace(0, 0.08, int(sr * 0.08), endpoint=False)
        warn = 0.45 * np.sin(2 * np.pi * 290 * t_w) * np.exp(-t_w * 28.0)
        self._sounds["move_fire_warn"] = self._make_sound(warn)

    def _play(self, key: str, category_vol: float) -> None:
        if not self.enabled:
            return
        snd = self._sounds.get(key)
        if snd is None:
            return
        vol = max(0.0, min(1.0, self.master_volume * category_vol))
        if vol <= 0.005:
            return
        ch = pygame.mixer.find_channel(True)
        if ch is not None:
            ch.set_volume(vol)
            ch.play(snd)

    def play_gun(self, weapon_category: str) -> None:
        if weapon_category == "sniper":
            self._play("gun_awp", self.gun_volume)
        elif weapon_category == "pistol":
            self._play("gun_pistol", self.gun_volume)
        else:
            key = "gun_rifle_soft" if self.soft_gun else "gun_rifle_sharp"
            self._play(key, self.gun_volume)

    def play_hit(self, headshot: bool) -> None:
        self._play("hit_head" if headshot else "hit_body", self.hit_volume)

    def play_miss(self) -> None:
        self._play("miss", self.hit_volume * 0.45)

    def play_signal(self) -> None:
        self._play("signal_beep", self.cue_volume)

    def play_strafe_ready(self) -> None:
        self._play("strafe_ready", self.cue_volume * 0.55)

    def play_countdown(self) -> None:
        self._play("countdown", self.cue_volume * 0.7)

    def play_move_fire_warn(self) -> None:
        self._play("move_fire_warn", self.cue_volume * 0.8)
