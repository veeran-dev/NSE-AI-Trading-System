"""Sector for each symbol, from NSE's index constituent CSV.

Download the Nifty 500 list from niftyindices.com and save it as
config/sectors.csv. Only its "Symbol" and "Industry" columns are used, so a
hand-made file with those two columns works too.
"""
import csv
from pathlib import Path


def load_sectors(path="config/sectors.csv", required=()):
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        sectors = {
            row["Symbol"].strip().upper(): row["Industry"].strip()
            for row in csv.DictReader(handle)
            if row["Symbol"].strip() and row["Industry"].strip()
        }
    missing = sorted(set(required) - set(sectors))
    if missing:
        raise ValueError("add a sector for: {}".format(", ".join(missing)))
    return sectors
