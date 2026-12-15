"""Bars keep their details (phone included) through the store, and older databases get new columns."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from crawlr.models import Bar, BBox, City  # noqa: E402
from crawlr.store import Store  # noqa: E402

CITY = City(id="c", name="C", display_name="C", bbox=BBox(south=0, west=0, north=1, east=1), center_lat=0.5, center_lon=0.5)


def test_bar_details_round_trip(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    bar = Bar(id="ovt:1", name="The Pint", lat=0.5, lon=0.5, kind="pub", address="1 King St",
              website="https://pint.example", opening_hours="Mo-Su 16:00-02:00", phone="+1 416 555 0100")
    s.save_city_with_bars(CITY, [bar])
    assert s.bars_for_city("c") == [bar]


def test_old_database_gets_phone_column(tmp_path):
    path = tmp_path / "old.sqlite"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE bars (id TEXT NOT NULL, city_id TEXT NOT NULL, name TEXT NOT NULL, lat REAL NOT NULL,
            lon REAL NOT NULL, kind TEXT, address TEXT, website TEXT, opening_hours TEXT, source TEXT,
            confidence REAL, PRIMARY KEY (city_id, id));
        INSERT INTO bars VALUES ('ovt:1', 'c', 'Old Bar', 0.5, 0.5, 'pub', NULL, NULL, NULL, 'x', NULL);
    """)
    con.commit()
    con.close()
    s = Store(path)
    [bar] = s.bars_for_city("c")
    assert bar.name == "Old Bar" and bar.phone is None
