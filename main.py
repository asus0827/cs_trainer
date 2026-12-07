"""CS Trainer 程序入口。"""

from __future__ import annotations
from pathlib import Path
from src.app import CSTrainerApp


def main() -> None:
    root = Path(__file__).resolve().parent
    app = CSTrainerApp(root_dir=root)
    app.run()


if __name__ == "__main__":
    main()
