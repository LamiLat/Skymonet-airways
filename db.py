"""Database schema, connection management, and parameterized query helpers."""

from __future__ import annotations

import os
import secrets
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

BUSINESS_ROWS = (1, 2, 3)
SEAT_COLUMNS = ("A", "B", "C", "D", "E", "F")
SEATS_PER_ROW = len(SEAT_COLUMNS)
MEAL_OPTIONS = ("Standard", "Vegetarian", "Vegan", "Halal", "Gluten-free")

# Unambiguous uppercase alphanumeric alphabet (excludes 0/O, 1/I/L)
_REF_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def get_database_path() -> str:
    """Return the configured SQLite database file path from the environment."""
    return os.environ.get("DATABASE_PATH") or "./skymonet.db"


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    """Open a SQLite connection configured with WAL mode and foreign keys."""
    target = db_path or get_database_path()
    parent = Path(target).parent
    if str(parent) and str(parent) != ".":
        parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """Create database tables and indexes if they do not exist."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS flights (
            flight_no TEXT PRIMARY KEY,
            origin TEXT NOT NULL,
            origin_city TEXT NOT NULL,
            destination TEXT NOT NULL,
            destination_city TEXT NOT NULL,
            depart_time TEXT NOT NULL,
            arrive_time TEXT NOT NULL,
            duration_min INTEGER NOT NULL,
            days TEXT NOT NULL,
            aircraft TEXT NOT NULL,
            economy_fare_usd INTEGER NOT NULL,
            business_fare_usd INTEGER NOT NULL,
            seats_total INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS flight_instances (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            flight_no TEXT NOT NULL,
            flight_date TEXT NOT NULL,
            FOREIGN KEY (flight_no) REFERENCES flights(flight_no),
            UNIQUE (flight_no, flight_date)
        );

        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reference TEXT NOT NULL UNIQUE,
            flight_id INTEGER NOT NULL,
            flight_no TEXT NOT NULL,
            flight_date TEXT NOT NULL,
            contact_email TEXT NOT NULL,
            total_fare_usd INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'CONFIRMED'
                CHECK (status IN ('CONFIRMED', 'CANCELLED')),
            created_at TEXT NOT NULL,
            cancelled_at TEXT,
            FOREIGN KEY (flight_id) REFERENCES flight_instances(id),
            FOREIGN KEY (flight_no) REFERENCES flights(flight_no)
        );

        CREATE TABLE IF NOT EXISTS booking_passengers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_id INTEGER NOT NULL,
            flight_id INTEGER NOT NULL,
            first_name TEXT NOT NULL,
            last_name TEXT NOT NULL,
            seat TEXT NOT NULL,
            cabin TEXT NOT NULL CHECK (cabin IN ('BUSINESS', 'ECONOMY')),
            meal TEXT NOT NULL,
            fare_usd INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'CONFIRMED'
                CHECK (status IN ('CONFIRMED', 'CANCELLED')),
            FOREIGN KEY (booking_id) REFERENCES bookings(id),
            FOREIGN KEY (flight_id) REFERENCES flight_instances(id)
        );

        CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_active_seat
        ON booking_passengers (flight_id, seat)
        WHERE status = 'CONFIRMED';

        CREATE INDEX IF NOT EXISTS idx_bookings_reference
        ON bookings (reference);
        """
    )


def flight_operates_on(days_spec: str, flight_date: date) -> bool:
    """Return True if a flight's schedule string covers the given date's weekday."""
    weekday = flight_date.weekday()  # 0=Mon ... 6=Sun
    spec = days_spec.strip()
    if spec == "Daily":
        return True
    if spec == "Mon-Fri":
        return 0 <= weekday <= 4
    if spec == "Fri-Sun":
        return weekday in (4, 5, 6)
    return False


def max_rows_for_flight(seats_total: int) -> int:
    """Compute the number of 6-seat rows for an aircraft (e.g. 20 or 30)."""
    return max(1, seats_total // SEATS_PER_ROW)


def seat_cabin_and_fare(seat: str, economy_fare: int, business_fare: int) -> tuple[str, int]:
    """Return (cabin_name, fare_usd) for a validated seat string such as '2A' or '12C'."""
    row_num = int(seat[:-1])
    if row_num in BUSINESS_ROWS:
        return "BUSINESS", int(business_fare)
    return "ECONOMY", int(economy_fare)


def get_airports(conn: sqlite3.Connection) -> list[dict[str, str]]:
    """Return sorted distinct airports present in the flights table."""
    rows = conn.execute(
        """
        SELECT code, city FROM (
            SELECT origin AS code, origin_city AS city FROM flights
            UNION
            SELECT destination AS code, destination_city AS city FROM flights
        )
        ORDER BY CASE WHEN code = 'ATL' THEN 0 ELSE 1 END, city ASC, code ASC
        """
    ).fetchall()
    return [{"code": r["code"], "city": r["city"]} for r in rows]


def airport_exists(conn: sqlite3.Connection, code: str) -> bool:
    """Check whether a 3-letter airport code exists in the flights table."""
    row = conn.execute(
        """
        SELECT 1 FROM flights
        WHERE origin = ? OR destination = ?
        LIMIT 1
        """,
        (code, code),
    ).fetchone()
    return row is not None


def get_flight(conn: sqlite3.Connection, flight_no: str) -> sqlite3.Row | None:
    """Fetch a single flight record by flight_no."""
    return conn.execute(
        """
        SELECT flight_no, origin, origin_city, destination, destination_city,
               depart_time, arrive_time, duration_min, days, aircraft,
               economy_fare_usd, business_fare_usd, seats_total
        FROM flights
        WHERE flight_no = ?
        """,
        (flight_no,),
    ).fetchone()


def search_flights(
    conn: sqlite3.Connection,
    origin: str,
    destination: str,
    flight_date: date,
    passengers: int,
    max_price: int | None = None,
    depart_before: str | None = None,
) -> list[dict[str, Any]]:
    """Search flights matching route, operating day, filters, and seat availability."""
    date_iso = flight_date.isoformat()
    query = """
        SELECT f.flight_no, f.origin, f.origin_city, f.destination, f.destination_city,
               f.depart_time, f.arrive_time, f.duration_min, f.days, f.aircraft,
               f.economy_fare_usd, f.business_fare_usd, f.seats_total,
               COALESCE((
                   SELECT COUNT(*)
                   FROM booking_passengers bp
                   JOIN flight_instances fi ON fi.id = bp.flight_id
                   WHERE fi.flight_no = f.flight_no
                     AND fi.flight_date = ?
                     AND bp.status = 'CONFIRMED'
               ), 0) AS booked_seats
        FROM flights f
        WHERE f.origin = ?
          AND f.destination = ?
    """
    params: list[Any] = [date_iso, origin, destination]

    if max_price is not None:
        query += " AND f.economy_fare_usd <= ?"
        params.append(max_price)

    if depart_before is not None:
        query += " AND f.depart_time <= ?"
        params.append(depart_before)

    query += " ORDER BY f.depart_time ASC"

    rows = conn.execute(query, params).fetchall()
    results: list[dict[str, Any]] = []
    for row in rows:
        if not flight_operates_on(row["days"], flight_date):
            continue
        seats_left = max(0, int(row["seats_total"]) - int(row["booked_seats"]))
        if seats_left < passengers:
            continue
        item = dict(row)
        item["seats_left"] = seats_left
        item["max_rows"] = max_rows_for_flight(int(row["seats_total"]))
        results.append(item)
    return results


def get_booked_seats(
    conn: sqlite3.Connection, flight_no: str, flight_date_iso: str
) -> set[str]:
    """Return the set of currently confirmed seats for a flight on a given date."""
    rows = conn.execute(
        """
        SELECT bp.seat
        FROM booking_passengers bp
        JOIN flight_instances fi ON fi.id = bp.flight_id
        WHERE fi.flight_no = ?
          AND fi.flight_date = ?
          AND bp.status = 'CONFIRMED'
        """,
        (flight_no, flight_date_iso),
    ).fetchall()
    return {r["seat"] for r in rows}


def _generate_unique_reference(conn: sqlite3.Connection) -> str:
    """Generate a unique 6-character booking reference."""
    for _ in range(25):
        candidate = "".join(secrets.choice(_REF_ALPHABET) for _ in range(6))
        existing = conn.execute(
            "SELECT 1 FROM bookings WHERE reference = ? LIMIT 1",
            (candidate,),
        ).fetchone()
        if existing is None:
            return candidate
    raise RuntimeError("Failed to generate a unique booking reference")


def create_booking(
    conn: sqlite3.Connection,
    flight_no: str,
    flight_date_iso: str,
    contact_email: str,
    passenger_records: list[dict[str, str]],
) -> str:
    """Atomically reserve seats and persist a confirmed booking, returning its reference.

    Raises ValueError if the flight does not exist/operate or a seat is unavailable.
    """
    flight = get_flight(conn, flight_no)
    if flight is None:
        raise ValueError("Selected flight was not found.")

    parsed_date = date.fromisoformat(flight_date_iso)
    if not flight_operates_on(flight["days"], parsed_date):
        raise ValueError("Selected flight does not operate on the chosen date.")

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO flight_instances (flight_no, flight_date)
            VALUES (?, ?)
            """,
            (flight_no, flight_date_iso),
        )
        instance_row = conn.execute(
            """
            SELECT id FROM flight_instances
            WHERE flight_no = ? AND flight_date = ?
            """,
            (flight_no, flight_date_iso),
        ).fetchone()
        if instance_row is None:
            raise ValueError("Unable to lock flight instance.")
        flight_id = int(instance_row["id"])

        total_fare = 0
        enriched_passengers: list[dict[str, Any]] = []
        for pax in passenger_records:
            cabin, fare = seat_cabin_and_fare(
                pax["seat"],
                int(flight["economy_fare_usd"]),
                int(flight["business_fare_usd"]),
            )
            total_fare += fare
            enriched_passengers.append(
                {
                    "first_name": pax["first_name"],
                    "last_name": pax["last_name"],
                    "seat": pax["seat"],
                    "cabin": cabin,
                    "meal": pax["meal"],
                    "fare_usd": fare,
                }
            )

        reference = _generate_unique_reference(conn)
        created_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        cursor = conn.execute(
            """
            INSERT INTO bookings (
                reference, flight_id, flight_no, flight_date,
                contact_email, total_fare_usd, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'CONFIRMED', ?)
            """,
            (
                reference,
                flight_id,
                flight_no,
                flight_date_iso,
                contact_email,
                total_fare,
                created_at,
            ),
        )
        booking_id = cursor.lastrowid

        for pax in enriched_passengers:
            conn.execute(
                """
                INSERT INTO booking_passengers (
                    booking_id, flight_id, first_name, last_name,
                    seat, cabin, meal, fare_usd, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'CONFIRMED')
                """,
                (
                    booking_id,
                    flight_id,
                    pax["first_name"],
                    pax["last_name"],
                    pax["seat"],
                    pax["cabin"],
                    pax["meal"],
                    pax["fare_usd"],
                ),
            )

        conn.execute("COMMIT")
        return reference
    except sqlite3.IntegrityError as exc:
        conn.execute("ROLLBACK")
        raise ValueError(
            "One or more selected seats were just booked by another passenger. Please choose different seats."
        ) from exc
    except Exception:
        conn.execute("ROLLBACK")
        raise


def get_booking_by_reference(
    conn: sqlite3.Connection, reference: str
) -> dict[str, Any] | None:
    """Fetch a booking joined with flight metadata and its passengers."""
    booking = conn.execute(
        """
        SELECT b.id, b.reference, b.flight_id, b.flight_no, b.flight_date,
               b.contact_email, b.total_fare_usd, b.status, b.created_at, b.cancelled_at,
               f.origin, f.origin_city, f.destination, f.destination_city,
               f.depart_time, f.arrive_time, f.duration_min, f.aircraft
        FROM bookings b
        JOIN flights f ON f.flight_no = b.flight_no
        WHERE b.reference = ?
        """,
        (reference.upper(),),
    ).fetchone()
    if booking is None:
        return None

    passengers = conn.execute(
        """
        SELECT id, first_name, last_name, seat, cabin, meal, fare_usd, status
        FROM booking_passengers
        WHERE booking_id = ?
        ORDER BY id ASC
        """,
        (booking["id"],),
    ).fetchall()

    result = dict(booking)
    result["passengers"] = [dict(p) for p in passengers]
    return result


def lookup_booking_by_ref_and_lastname(
    conn: sqlite3.Connection, reference: str, last_name: str
) -> dict[str, Any] | None:
    """Verify booking reference and matching passenger last name (case-insensitive)."""
    booking = get_booking_by_reference(conn, reference.strip().upper())
    if booking is None:
        return None
    target_last = last_name.strip().casefold()
    if any(p["last_name"].strip().casefold() == target_last for p in booking["passengers"]):
        return booking
    return None


def cancel_booking(conn: sqlite3.Connection, reference: str) -> bool:
    """Cancel a confirmed booking and release its seats. Returns True if cancelled."""
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT id, status FROM bookings WHERE reference = ?",
            (reference.upper(),),
        ).fetchone()
        if row is None or row["status"] != "CONFIRMED":
            conn.execute("ROLLBACK")
            return False

        conn.execute(
            """
            UPDATE bookings
            SET status = 'CANCELLED', cancelled_at = ?
            WHERE id = ?
            """,
            (now_utc, row["id"]),
        )
        conn.execute(
            """
            UPDATE booking_passengers
            SET status = 'CANCELLED'
            WHERE booking_id = ?
            """,
            (row["id"],),
        )
        conn.execute("COMMIT")
        return True
    except Exception:
        conn.execute("ROLLBACK")
        raise
