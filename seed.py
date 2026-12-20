"""Seed the SQLite database from flights.csv (idempotent)."""

from __future__ import annotations

import csv
from pathlib import Path

from dotenv import load_dotenv

from db import get_connection, get_database_path, init_schema

DEFAULT_CSV_PATH = Path(__file__).resolve().parent / "flights.csv"


def seed_database(
    db_path: str | None = None,
    csv_path: str | Path | None = None,
) -> int:
    """Create schema if needed and upsert all flights from flights.csv.

    Returns the number of flight rows loaded.
    """
    source_path = Path(csv_path) if csv_path is not None else DEFAULT_CSV_PATH
    if not source_path.is_file():
        raise FileNotFoundError(f"Flight dataset not found: {source_path}")

    conn = get_connection(db_path)
    try:
        init_schema(conn)
        count = 0
        with source_path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            conn.execute("BEGIN IMMEDIATE")
            try:
                for row in reader:
                    conn.execute(
                        """
                        INSERT INTO flights (
                            flight_no, origin, origin_city, destination, destination_city,
                            depart_time, arrive_time, duration_min, days, aircraft,
                            economy_fare_usd, business_fare_usd, seats_total
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(flight_no) DO UPDATE SET
                            origin = excluded.origin,
                            origin_city = excluded.origin_city,
                            destination = excluded.destination,
                            destination_city = excluded.destination_city,
                            depart_time = excluded.depart_time,
                            arrive_time = excluded.arrive_time,
                            duration_min = excluded.duration_min,
                            days = excluded.days,
                            aircraft = excluded.aircraft,
                            economy_fare_usd = excluded.economy_fare_usd,
                            business_fare_usd = excluded.business_fare_usd,
                            seats_total = excluded.seats_total
                        """,
                        (
                            row["flight_no"].strip(),
                            row["origin"].strip().upper(),
                            row["origin_city"].strip(),
                            row["destination"].strip().upper(),
                            row["destination_city"].strip(),
                            row["depart_time"].strip(),
                            row["arrive_time"].strip(),
                            int(row["duration_min"]),
                            row["days"].strip(),
                            row["aircraft"].strip(),
                            int(row["economy_fare_usd"]),
                            int(row["business_fare_usd"]),
                            int(row["seats_total"]),
                        ),
                    )
                    count += 1
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return count
    finally:
        conn.close()


if __name__ == "__main__":
    load_dotenv()
    target_db = get_database_path()
    loaded = seed_database(db_path=target_db)
    print(f"Seeded {loaded} flights into {target_db}")
