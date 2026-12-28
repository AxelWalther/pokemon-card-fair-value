"""Runs the whole project on invented data, without any key, and opens the dashboard.

    python -m demo                 about two minutes
    python -m demo --no-dashboard  only the calculations
"""

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1] / "demo_data"


def main() -> None:
    os.environ["CARD_DATA"] = str(FOLDER)  # read by src/settings.py: real data is never touched
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # five times faster for small tables
    from demo import invent
    from src import settings
    from src.backtest import follow_list, reversion, track_record
    from src.collect import run
    from src.models import buy_list, graded_value

    for old in FOLDER.rglob("*.*"):  # empty folders may stay
        if old.is_file():
            old.unlink()
    print("Inventing a card market ...")
    invent.market(FOLDER, datetime.now(UTC).date())
    (FOLDER / "DEMO.txt").write_text("Everything in this folder is invented.\n", encoding="utf-8")
    run.graded_now(settings.load())
    graded_value.main(compare=False)
    buy_list.main()
    reversion.main()
    follow_list.main()
    track_record.main()
    if "--no-dashboard" not in sys.argv:
        subprocess.run([sys.executable, "-m", "streamlit", "run", "app/dashboard.py"],
                       cwd=FOLDER.parent, check=False)


if __name__ == "__main__":
    main()
