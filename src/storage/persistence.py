"""组件 8B：用户配置热存储（JSON + 自动备份）、SQLite 异步历史存档与 CSV 导出（PersistenceService）。"""

from __future__ import annotations
import csv
from datetime import datetime
import json
from pathlib import Path
import queue
import shutil
import sqlite3
import threading
from typing import Any, Dict, List, Optional, Tuple
from src.core.models import (
    DrillConfig,
    PlaylistConfig,
    SessionSummary,
    UserProfile,
    WeaponPreset,
)


def load_weapons(config_dir: Path) -> Dict[str, WeaponPreset]:
    path = config_dir / "weapons.json"
    with path.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    return {k: WeaponPreset.from_dict(v) for k, v in raw.items()}


def load_drills(config_dir: Path) -> List[DrillConfig]:
    path = config_dir / "drills.json"
    with path.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    return [DrillConfig.from_dict(item) for item in raw]


def load_playlists(config_dir: Path) -> List[PlaylistConfig]:
    path = config_dir / "playlists.json"
    with path.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    return [PlaylistConfig.from_dict(item) for item in raw]


class PersistenceService:
    """
    管理：
    1) UserProfile JSON 热读写与损坏容错备份。
    2) SQLite 历史会话存档（后台独立线程异步写盘，零阻塞渲染帧）。
    3) 个人最佳（PB）、近 7 次均值、长期趋势、每日打卡统计与 CSV 导出。
    """

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.profile_path = self.data_dir / "user_profile.json"
        self.profile_backup_path = self.data_dir / "user_profile.backup.json"
        self.db_path = self.data_dir / "cs_trainer.db"

        self._init_db()
        self._write_queue: "queue.Queue[Optional[SessionSummary]]" = queue.Queue()
        self._closed = False
        self._worker = threading.Thread(target=self._writer_loop, name="cs-trainer-db-writer", daemon=True)
        self._worker.start()

    def _init_db(self) -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    timestamp_iso TEXT NOT NULL,
                    date_str TEXT NOT NULL,
                    drill_id TEXT NOT NULL,
                    drill_name TEXT NOT NULL,
                    module TEXT NOT NULL,
                    weapon_id TEXT NOT NULL,
                    duration_sec REAL NOT NULL,
                    overall_score REAL NOT NULL,
                    cleanliness_score REAL NOT NULL,
                    reaction_score REAL NOT NULL,
                    efficiency_score REAL NOT NULL,
                    coordination_score REAL NOT NULL,
                    kills INTEGER NOT NULL,
                    shots_fired INTEGER NOT NULL,
                    hits INTEGER NOT NULL,
                    headshots INTEGER NOT NULL,
                    accuracy_pct REAL NOT NULL,
                    headshot_pct REAL NOT NULL,
                    avg_rt_ms REAL NOT NULL,
                    kpm REAL NOT NULL,
                    details_json TEXT NOT NULL,
                    diagnostics_json TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_drill_ts ON sessions(drill_id, timestamp_iso DESC);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_date ON sessions(date_str);")
            conn.commit()
        finally:
            conn.close()

    def _writer_loop(self) -> None:
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            while True:
                item = self._write_queue.get()
                if item is None:
                    self._write_queue.task_done()
                    break
                try:
                    self._insert_summary_sync(conn, item)
                except Exception:
                    pass
                finally:
                    self._write_queue.task_done()
        finally:
            conn.close()

    @staticmethod
    def _insert_summary_sync(conn: sqlite3.Connection, s: SessionSummary) -> None:
        date_str = s.timestamp_iso[:10] if len(s.timestamp_iso) >= 10 else datetime.now().strftime("%Y-%m-%d")
        conn.execute(
            """
            INSERT OR REPLACE INTO sessions (
                session_id, timestamp_iso, date_str, drill_id, drill_name, module, weapon_id,
                duration_sec, overall_score, cleanliness_score, reaction_score, efficiency_score,
                coordination_score, kills, shots_fired, hits, headshots, accuracy_pct,
                headshot_pct, avg_rt_ms, kpm, details_json, diagnostics_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                s.session_id,
                s.timestamp_iso,
                date_str,
                s.drill_id,
                s.drill_name,
                s.module,
                s.weapon_id,
                s.duration_sec,
                s.overall_score,
                s.cleanliness_score,
                s.reaction_score,
                s.efficiency_score,
                s.coordination_score,
                s.kills,
                s.shots_fired,
                s.hits,
                s.headshots,
                s.accuracy_pct,
                s.headshot_pct,
                s.avg_rt_ms,
                s.kpm,
                json.dumps(s.details, ensure_ascii=False),
                json.dumps(s.diagnostics, ensure_ascii=False),
            ),
        )
        conn.commit()

    def load_profile(self) -> UserProfile:
        for path in (self.profile_path, self.profile_backup_path):
            if path.exists():
                try:
                    with path.open("r", encoding="utf-8") as f:
                        return UserProfile.from_dict(json.load(f))
                except Exception:
                    continue
        profile = UserProfile()
        self.save_profile(profile)
        return profile

    def save_profile(self, profile: UserProfile) -> None:
        tmp = self.data_dir / "user_profile.tmp.json"
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(profile.to_dict(), f, ensure_ascii=False, indent=2)
        if self.profile_path.exists():
            shutil.copy2(self.profile_path, self.profile_backup_path)
        tmp.replace(self.profile_path)

    def save_session_async(self, summary: SessionSummary) -> None:
        """异步入队写入 SQLite，不阻塞游戏主线程。"""
        if not self._closed:
            self._write_queue.put(summary)

    def flush(self) -> None:
        """等待队列中的全部异步写盘完成。"""
        self._write_queue.join()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._write_queue.put(None)
            self._worker.join(timeout=2.0)

    def get_drill_benchmarks(self, drill_id: str, exclude_session_id: Optional[str] = None) -> Dict[str, float]:
        """查询指定训练项目的个人历史最佳（PB）与最近 7 次均值。"""
        self.flush()
        conn = sqlite3.connect(str(self.db_path))
        try:
            if exclude_session_id:
                rows = conn.execute(
                    "SELECT overall_score, cleanliness_score, accuracy_pct, avg_rt_ms "
                    "FROM sessions WHERE drill_id = ? AND session_id != ? ORDER BY timestamp_iso DESC",
                    (drill_id, exclude_session_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT overall_score, cleanliness_score, accuracy_pct, avg_rt_ms "
                    "FROM sessions WHERE drill_id = ? ORDER BY timestamp_iso DESC",
                    (drill_id,),
                ).fetchall()
        finally:
            conn.close()

        if not rows:
            return {"count": 0, "pb_score": 0.0, "recent7_score": 0.0, "recent7_clean": 0.0, "recent7_acc": 0.0}

        pb = max(r[0] for r in rows)
        top7 = rows[:7]
        return {
            "count": len(rows),
            "pb_score": round(pb, 1),
            "recent7_score": round(sum(r[0] for r in top7) / len(top7), 1),
            "recent7_clean": round(sum(r[1] for r in top7) / len(top7), 1),
            "recent7_acc": round(sum(r[2] for r in top7) / len(top7), 1),
        }

    def get_recent_sessions(self, limit: int = 50, drill_id: Optional[str] = None) -> List[Dict[str, Any]]:
        self.flush()
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            if drill_id:
                rows = conn.execute(
                    "SELECT * FROM sessions WHERE drill_id = ? ORDER BY timestamp_iso DESC LIMIT ?",
                    (drill_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM sessions ORDER BY timestamp_iso DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        finally:
            conn.close()
        return [dict(r) for r in rows]

    def get_daily_activity(self, days: int = 28) -> List[Tuple[str, int, float]]:
        """返回每日训练次数与总时长（秒），用于热身日历展示。"""
        self.flush()
        conn = sqlite3.connect(str(self.db_path))
        try:
            rows = conn.execute(
                "SELECT date_str, COUNT(*), SUM(duration_sec) FROM sessions "
                "GROUP BY date_str ORDER BY date_str DESC LIMIT ?",
                (days,),
            ).fetchall()
        finally:
            conn.close()
        return [(str(r[0]), int(r[1]), float(r[2] or 0.0)) for r in rows]

    def export_csv(self, output_path: Optional[Path] = None) -> Path:
        """导出全部历史记录为 UTF-8 BOM CSV（Excel 直接打开无乱码）。"""
        self.flush()
        if output_path is None:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_path = self.data_dir / f"cs_trainer_export_{ts}.csv"

        rows = self.get_recent_sessions(limit=5000)
        headers = [
            "session_id", "timestamp_iso", "drill_id", "drill_name", "module", "weapon_id",
            "duration_sec", "overall_score", "cleanliness_score", "reaction_score",
            "efficiency_score", "coordination_score", "kills", "shots_fired", "hits",
            "headshots", "accuracy_pct", "headshot_pct", "avg_rt_ms", "kpm",
        ]
        with output_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
            writer.writeheader()
            for r in rows:
                writer.writerow(r)
        return output_path
