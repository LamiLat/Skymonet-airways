"""Server-side validation helpers and Flask-WTF form definitions."""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from typing import Any

from email_validator import EmailNotValidError, validate_email
from flask_wtf import FlaskForm
from wtforms import FieldList, FormField, HiddenField, SelectField, StringField
from wtforms.validators import DataRequired, Length, ValidationError

from db import MEAL_OPTIONS, airport_exists, max_rows_for_flight

AIRPORT_RE = re.compile(r"^[A-Z]{3}$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_24H_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
SEAT_RE = re.compile(r"^([1-9]|[12][0-9]|30)[A-F]$")
REFERENCE_RE = re.compile(r"^[A-Z0-9]{6}$")
FLIGHT_NO_RE = re.compile(r"^[A-Z0-9]{2,8}$")


def validate_passenger_name(raw: str, label: str = "Name") -> str:
    """Validate passenger name: letters, spaces, hyphens, apostrophes only, 2-50 chars."""
    value = (raw or "").strip()
    if len(value) < 2 or len(value) > 50:
        raise ValueError(f"{label} must be between 2 and 50 characters.")
    if not all(ch.isalpha() or ch in (" ", "-", "'") for ch in value):
        raise ValueError(
            f"{label} may contain letters, spaces, hyphens, and apostrophes only."
        )
    if not (value[0].isalpha() and value[-1].isalpha()):
        raise ValueError(f"{label} must begin and end with a letter.")
    return value


def validate_email_address(raw: str) -> str:
    """Validate email format and enforce max length of 254 characters."""
    value = (raw or "").strip()
    if not value or len(value) > 254:
        raise ValueError("Please enter a valid email address (max 254 characters).")
    try:
        info = validate_email(value, check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValueError("Please enter a valid email address.") from exc
    normalized = info.normalized
    if len(normalized) > 254:
        raise ValueError("Email address must not exceed 254 characters.")
    return normalized


def validate_airport_code(conn: sqlite3.Connection, raw: str, label: str) -> str:
    """Validate a 3-letter uppercase airport code that exists in the flights table."""
    code = (raw or "").strip()
    if not AIRPORT_RE.match(code):
        raise ValueError(f"{label} must be a 3-letter uppercase airport code.")
    if not airport_exists(conn, code):
        raise ValueError(f"{label} '{code}' is not served by SkyMonét Airways.")
    return code


def validate_iso_date(raw: str) -> date:
    """Validate an ISO YYYY-MM-DD date string that is not in the past."""
    value = (raw or "").strip()
    if not ISO_DATE_RE.match(value):
        raise ValueError("Departure date must be a valid date (YYYY-MM-DD).")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Departure date is not a valid calendar date.") from exc
    if parsed < date.today():
        raise ValueError("Departure date cannot be in the past.")
    return parsed


def validate_passenger_count(raw: str | int) -> int:
    """Validate passenger count as an integer from 1 to 9."""
    try:
        count = int(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("Passenger count must be a whole number between 1 and 9.") from exc
    if count < 1 or count > 9:
        raise ValueError("Passenger count must be between 1 and 9.")
    return count


def validate_search_params(
    conn: sqlite3.Connection, args: dict[str, str]
) -> tuple[dict[str, Any], list[str]]:
    """Validate flight search query parameters on the server side."""
    errors: list[str] = []
    cleaned: dict[str, Any] = {}

    try:
        cleaned["origin"] = validate_airport_code(
            conn, args.get("origin", ""), "Origin airport"
        )
    except ValueError as exc:
        errors.append(str(exc))

    try:
        cleaned["destination"] = validate_airport_code(
            conn, args.get("destination", ""), "Destination airport"
        )
    except ValueError as exc:
        errors.append(str(exc))

    if (
        "origin" in cleaned
        and "destination" in cleaned
        and cleaned["origin"] == cleaned["destination"]
    ):
        errors.append("Origin and destination airports must be different.")

    try:
        cleaned["date"] = validate_iso_date(args.get("date", ""))
    except ValueError as exc:
        errors.append(str(exc))

    try:
        cleaned["passengers"] = validate_passenger_count(args.get("passengers", ""))
    except ValueError as exc:
        errors.append(str(exc))

    raw_max_price = (args.get("max_price") or "").strip()
    if raw_max_price:
        try:
            max_price = int(raw_max_price)
            if max_price < 1 or max_price > 10000:
                raise ValueError
            cleaned["max_price"] = max_price
        except ValueError:
            errors.append("Max price must be a whole dollar amount between 1 and 10000.")
    else:
        cleaned["max_price"] = None

    raw_depart_before = (args.get("depart_before") or "").strip()
    if raw_depart_before:
        if not TIME_24H_RE.match(raw_depart_before):
            errors.append("Depart before time must be in 24-hour HH:MM format.")
        else:
            cleaned["depart_before"] = raw_depart_before
    else:
        cleaned["depart_before"] = None

    return cleaned, errors


def validate_selected_seats(
    raw_seats: list[str],
    expected_count: int,
    seats_total: int,
    booked_seats: set[str],
) -> list[str]:
    """Validate selected seats against pattern, aircraft row limit, uniqueness, and availability."""
    seats = [s.strip().upper() for s in raw_seats if s and s.strip()]
    if len(seats) != expected_count:
        raise ValueError(
            f"Please select exactly {expected_count} seat(s) to continue."
        )

    if len(set(seats)) != len(seats):
        raise ValueError("Each passenger must be assigned a distinct seat.")

    max_rows = max_rows_for_flight(seats_total)
    for seat in seats:
        match = SEAT_RE.match(seat)
        if not match:
            raise ValueError(f"Invalid seat format: '{seat}'.")
        row_num = int(match.group(1))
        if row_num < 1 or row_num > max_rows:
            raise ValueError(
                f"Seat '{seat}' does not exist on this aircraft (rows 1–{max_rows})."
            )
        if seat in booked_seats:
            raise ValueError(f"Seat '{seat}' is already occupied.")

    return seats


def _wtforms_name_validator(label: str):
    def _validate(_form: FlaskForm, field: StringField) -> None:
        try:
            field.data = validate_passenger_name(field.data or "", label=label)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    return _validate


def _wtforms_email_validator(_form: FlaskForm, field: StringField) -> None:
    try:
        field.data = validate_email_address(field.data or "")
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


class SeatSelectionForm(FlaskForm):
    """CSRF-protected form for step 2 seat selection."""

    flight_no = HiddenField("Flight Number", validators=[DataRequired()])
    flight_date = HiddenField("Flight Date", validators=[DataRequired()])
    passengers = HiddenField("Passengers", validators=[DataRequired()])
    selected_seats = HiddenField("Selected Seats", validators=[DataRequired()])


class MealSelectionForm(FlaskForm):
    """CSRF-protected form for step 3 meal preferences."""

    meals = FieldList(
        SelectField(
            "Meal Preference",
            choices=[(m, m) for m in MEAL_OPTIONS],
            validators=[DataRequired()],
        ),
        min_entries=1,
        max_entries=9,
    )


class SinglePassengerForm(FlaskForm):
    """Subform for one passenger's first and last name."""

    class Meta:
        csrf = False

    first_name = StringField(
        "First Name",
        validators=[
            DataRequired(message="First name is required."),
            Length(min=2, max=50),
            _wtforms_name_validator("First name"),
        ],
    )
    last_name = StringField(
        "Last Name",
        validators=[
            DataRequired(message="Last name is required."),
            Length(min=2, max=50),
            _wtforms_name_validator("Last name"),
        ],
    )


class PassengerDetailsForm(FlaskForm):
    """CSRF-protected form for step 4 passenger details and contact email."""

    contact_email = StringField(
        "Contact Email",
        validators=[
            DataRequired(message="Contact email is required."),
            Length(max=254),
            _wtforms_email_validator,
        ],
    )
    passengers = FieldList(
        FormField(SinglePassengerForm),
        min_entries=1,
        max_entries=9,
    )


class ManageLookupForm(FlaskForm):
    """CSRF-protected form to look up an existing booking by reference and last name."""

    reference = StringField(
        "Booking Reference",
        validators=[DataRequired(message="Booking reference is required.")],
    )
    last_name = StringField(
        "Last Name",
        validators=[
            DataRequired(message="Last name is required."),
            Length(min=2, max=50),
            _wtforms_name_validator("Last name"),
        ],
    )

    def validate_reference(self, field: StringField) -> None:
        code = (field.data or "").strip().upper()
        if not REFERENCE_RE.match(code):
            raise ValidationError(
                "Booking reference must be 6 alphanumeric characters (e.g. SKM4Q7)."
            )
        field.data = code


class CancelBookingForm(FlaskForm):
    """CSRF-protected form to cancel an authorized booking."""

    reference = HiddenField("Booking Reference", validators=[DataRequired()])
