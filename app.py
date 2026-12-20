"""SkyMonét Airways — Flask web application."""

from __future__ import annotations

import os
import sqlite3
from datetime import date, timedelta
from typing import Any

from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_wtf.csrf import CSRFError, CSRFProtect

from db import (
    BUSINESS_ROWS,
    MEAL_OPTIONS,
    SEAT_COLUMNS,
    cancel_booking,
    create_booking,
    flight_operates_on,
    get_airports,
    get_booked_seats,
    get_booking_by_reference,
    get_connection,
    get_database_path,
    get_flight,
    init_schema,
    lookup_booking_by_ref_and_lastname,
    max_rows_for_flight,
    seat_cabin_and_fare,
    search_flights,
)
from seed import seed_database
from validators import (
    FLIGHT_NO_RE,
    REFERENCE_RE,
    CancelBookingForm,
    ManageLookupForm,
    MealSelectionForm,
    PassengerDetailsForm,
    SeatSelectionForm,
    validate_iso_date,
    validate_passenger_count,
    validate_search_params,
    validate_selected_seats,
)

PLACEHOLDER_SECRET = "replace-with-a-random-64-char-hex-secret-key"

csrf = CSRFProtect()


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Application factory for SkyMonét Airways."""
    load_dotenv()

    secret_key = (
        (test_config or {}).get("SECRET_KEY")
        or os.environ.get("FLASK_SECRET_KEY", "").strip()
    )
    if not secret_key or secret_key == PLACEHOLDER_SECRET:
        raise RuntimeError(
            "FLASK_SECRET_KEY is missing or still set to the placeholder value. "
            "Set a strong random FLASK_SECRET_KEY in your environment before starting."
        )

    app = Flask(__name__)
    db_path = (test_config or {}).get("DATABASE_PATH") or get_database_path()
    debug_flag = os.environ.get("FLASK_DEBUG", "0") == "1"

    app.config.update(
        SECRET_KEY=secret_key,
        DATABASE_PATH=db_path,
        DEBUG=debug_flag,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0") == "1",
        WTF_CSRF_TIME_LIMIT=3600,
    )
    if test_config:
        app.config.update(test_config)

    csrf.init_app(app)

    # Ensure schema exists and flights are seeded on first run.
    init_conn = get_connection(app.config["DATABASE_PATH"])
    try:
        init_schema(init_conn)
        row = init_conn.execute("SELECT COUNT(*) AS cnt FROM flights").fetchone()
        if row is not None and int(row["cnt"]) == 0:
            init_conn.close()
            seed_database(db_path=app.config["DATABASE_PATH"])
            init_conn = get_connection(app.config["DATABASE_PATH"])
    finally:
        init_conn.close()

    def get_db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = get_connection(app.config["DATABASE_PATH"])
        return g.db

    @app.teardown_appcontext
    def close_db(_exc: BaseException | None = None) -> None:
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "style-src 'self' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "script-src 'self'; "
            "img-src 'self' data:; "
            "form-action 'self'; "
            "frame-ancestors 'none'"
        )
        return response

    @app.template_filter("format_duration")
    def format_duration_filter(minutes: int) -> str:
        hours, mins = divmod(int(minutes), 60)
        return f"{hours}h {mins:02d}m"

    def _authorize_reference(reference: str) -> None:
        refs: list[str] = list(session.get("authorized_refs", []))
        if reference not in refs:
            refs.append(reference)
        session["authorized_refs"] = refs[-10:]

    def _get_validated_flight_context(
        flight_no_raw: str, date_raw: str, pax_raw: str | int
    ) -> tuple[dict[str, Any], date, int] | None:
        flight_no = (flight_no_raw or "").strip().upper()
        if not FLIGHT_NO_RE.match(flight_no):
            return None
        flight = get_flight(get_db(), flight_no)
        if flight is None:
            return None
        try:
            flight_date = validate_iso_date(date_raw)
            passengers = validate_passenger_count(pax_raw)
        except ValueError:
            return None
        if not flight_operates_on(flight["days"], flight_date):
            return None
        return dict(flight), flight_date, passengers

    @app.route("/", methods=["GET"])
    def index():
        db = get_db()
        airports = get_airports(db)
        default_date = (date.today() + timedelta(days=1)).isoformat()
        featured_routes = db.execute(
            """
            SELECT flight_no, origin, origin_city, destination, destination_city,
                   depart_time, arrive_time, duration_min, aircraft,
                   economy_fare_usd, business_fare_usd
            FROM flights
            WHERE origin = 'ATL'
            GROUP BY destination
            ORDER BY economy_fare_usd ASC
            LIMIT 6
            """
        ).fetchall()
        return render_template(
            "index.html",
            airports=airports,
            default_date=default_date,
            min_date=date.today().isoformat(),
            featured_routes=[dict(r) for r in featured_routes],
        )

    @app.route("/search", methods=["GET"])
    def search():
        db = get_db()
        airports = get_airports(db)
        cleaned, errors = validate_search_params(db, request.args)
        flights_list: list[dict[str, Any]] = []

        if not errors:
            flights_list = search_flights(
                db,
                origin=cleaned["origin"],
                destination=cleaned["destination"],
                flight_date=cleaned["date"],
                passengers=cleaned["passengers"],
                max_price=cleaned["max_price"],
                depart_before=cleaned["depart_before"],
            )

        return render_template(
            "results.html",
            airports=airports,
            flights=flights_list,
            errors=errors,
            min_date=date.today().isoformat(),
            query={
                "origin": request.args.get("origin", "ATL"),
                "destination": request.args.get("destination", ""),
                "date": request.args.get(
                    "date", (date.today() + timedelta(days=1)).isoformat()
                ),
                "passengers": request.args.get("passengers", "1"),
                "max_price": request.args.get("max_price", ""),
                "depart_before": request.args.get("depart_before", ""),
            },
        )

    @app.route("/book/seats", methods=["GET", "POST"])
    def book_seats():
        db = get_db()
        form = SeatSelectionForm()

        if request.method == "GET":
            flight_no_raw = request.args.get("flight_no", "")
            date_raw = request.args.get("date", "")
            pax_raw = request.args.get("passengers", "")
        else:
            flight_no_raw = form.flight_no.data or ""
            date_raw = form.flight_date.data or ""
            pax_raw = form.passengers.data or ""

        ctx = _get_validated_flight_context(flight_no_raw, date_raw, pax_raw)
        if ctx is None:
            flash("Invalid flight selection or travel date. Please search again.", "error")
            return redirect(url_for("index"))

        flight, flight_date, passengers = ctx
        date_iso = flight_date.isoformat()
        booked_seats = get_booked_seats(db, flight["flight_no"], date_iso)
        max_rows = max_rows_for_flight(int(flight["seats_total"]))
        seats_left = max(0, int(flight["seats_total"]) - len(booked_seats))

        if seats_left < passengers:
            flash(
                f"Only {seats_left} seat(s) remain on {flight['flight_no']} for {date_iso}.",
                "error",
            )
            return redirect(
                url_for(
                    "search",
                    origin=flight["origin"],
                    destination=flight["destination"],
                    date=date_iso,
                    passengers=passengers,
                )
            )

        preselected: list[str] = []
        draft = session.get("booking_draft")
        if (
            isinstance(draft, dict)
            and draft.get("flight_no") == flight["flight_no"]
            and draft.get("flight_date") == date_iso
            and draft.get("passengers") == passengers
        ):
            preselected = [
                s for s in draft.get("seats", []) if s not in booked_seats
            ]

        if request.method == "POST":
            if not form.validate_on_submit():
                flash("Please select your seats and resubmit the form.", "error")
            else:
                raw_csv = form.selected_seats.data or ""
                chosen = [s.strip().upper() for s in raw_csv.split(",") if s.strip()]
                try:
                    validated_seats = validate_selected_seats(
                        chosen,
                        expected_count=passengers,
                        seats_total=int(flight["seats_total"]),
                        booked_seats=booked_seats,
                    )
                except ValueError as exc:
                    flash(str(exc), "error")
                    preselected = [s for s in chosen if s not in booked_seats]
                else:
                    session["booking_draft"] = {
                        "flight_no": flight["flight_no"],
                        "flight_date": date_iso,
                        "passengers": passengers,
                        "seats": validated_seats,
                        "meals": ["Standard"] * passengers,
                    }
                    return redirect(url_for("book_meals"))

        form.flight_no.data = flight["flight_no"]
        form.flight_date.data = date_iso
        form.passengers.data = str(passengers)
        form.selected_seats.data = ",".join(preselected)

        return render_template(
            "seats.html",
            form=form,
            flight=flight,
            flight_date=date_iso,
            passengers=passengers,
            max_rows=max_rows,
            business_rows=BUSINESS_ROWS,
            seat_columns=SEAT_COLUMNS,
            booked_seats=booked_seats,
            preselected=preselected,
        )

    @app.route("/book/meals", methods=["GET", "POST"])
    def book_meals():
        draft = session.get("booking_draft")
        if not isinstance(draft, dict) or not draft.get("seats"):
            flash("Please select a flight and seats first.", "error")
            return redirect(url_for("index"))

        db = get_db()
        flight = get_flight(db, draft["flight_no"])
        if flight is None:
            session.pop("booking_draft", None)
            flash("Selected flight is no longer available.", "error")
            return redirect(url_for("index"))

        seats: list[str] = list(draft["seats"])
        passengers_count = len(seats)
        existing_meals: list[str] = list(draft.get("meals", []))
        if len(existing_meals) != passengers_count:
            existing_meals = ["Standard"] * passengers_count

        if request.method == "GET":
            form = MealSelectionForm(
                data={"meals": existing_meals}
            )
        else:
            form = MealSelectionForm()
            if form.validate_on_submit():
                chosen_meals = [entry.data for entry in form.meals.entries]
                if len(chosen_meals) != passengers_count or any(
                    m not in MEAL_OPTIONS for m in chosen_meals
                ):
                    flash("Please choose a valid meal option for each passenger.", "error")
                else:
                    draft["meals"] = chosen_meals
                    session["booking_draft"] = draft
                    return redirect(url_for("book_details"))
            else:
                flash("Please choose a valid meal preference for each passenger.", "error")

        seat_summaries = []
        total_fare = 0
        for idx, seat in enumerate(seats):
            cabin, fare = seat_cabin_and_fare(
                seat, int(flight["economy_fare_usd"]), int(flight["business_fare_usd"])
            )
            total_fare += fare
            seat_summaries.append(
                {
                    "index": idx + 1,
                    "seat": seat,
                    "cabin": cabin.title(),
                    "fare_usd": fare,
                }
            )

        return render_template(
            "meals.html",
            form=form,
            flight=dict(flight),
            flight_date=draft["flight_date"],
            seat_summaries=seat_summaries,
            meal_options=MEAL_OPTIONS,
            total_fare=total_fare,
        )

    @app.route("/book/details", methods=["GET", "POST"])
    def book_details():
        draft = session.get("booking_draft")
        if (
            not isinstance(draft, dict)
            or not draft.get("seats")
            or len(draft.get("meals", [])) != len(draft.get("seats", []))
        ):
            flash("Please complete seat and meal selection first.", "error")
            return redirect(url_for("index"))

        db = get_db()
        flight = get_flight(db, draft["flight_no"])
        if flight is None:
            session.pop("booking_draft", None)
            flash("Selected flight is no longer available.", "error")
            return redirect(url_for("index"))

        seats: list[str] = list(draft["seats"])
        meals: list[str] = list(draft["meals"])
        passengers_count = len(seats)

        if request.method == "GET":
            form = PassengerDetailsForm(
                data={"passengers": [{} for _ in range(passengers_count)]}
            )
        else:
            form = PassengerDetailsForm()
            if form.validate_on_submit():
                if len(form.passengers.entries) != passengers_count:
                    flash("Passenger count mismatch. Please try again.", "error")
                else:
                    pax_records: list[dict[str, str]] = []
                    for idx, pax_form in enumerate(form.passengers.entries):
                        pax_records.append(
                            {
                                "first_name": pax_form.first_name.data,
                                "last_name": pax_form.last_name.data,
                                "seat": seats[idx],
                                "meal": meals[idx],
                            }
                        )
                    try:
                        reference = create_booking(
                            db,
                            flight_no=draft["flight_no"],
                            flight_date_iso=draft["flight_date"],
                            contact_email=form.contact_email.data,
                            passenger_records=pax_records,
                        )
                    except ValueError as exc:
                        flash(str(exc), "error")
                        return redirect(
                            url_for(
                                "book_seats",
                                flight_no=draft["flight_no"],
                                date=draft["flight_date"],
                                passengers=passengers_count,
                            )
                        )

                    session.pop("booking_draft", None)
                    _authorize_reference(reference)
                    session["last_confirmed_ref"] = reference
                    return redirect(url_for("confirmation"))

        passenger_items = []
        total_fare = 0
        for idx, seat in enumerate(seats):
            cabin, fare = seat_cabin_and_fare(
                seat, int(flight["economy_fare_usd"]), int(flight["business_fare_usd"])
            )
            total_fare += fare
            passenger_items.append(
                {
                    "index": idx + 1,
                    "seat": seat,
                    "cabin": cabin.title(),
                    "meal": meals[idx],
                    "fare_usd": fare,
                }
            )

        return render_template(
            "details.html",
            form=form,
            flight=dict(flight),
            flight_date=draft["flight_date"],
            passenger_items=passenger_items,
            total_fare=total_fare,
        )

    @app.route("/confirmation", methods=["GET"])
    def confirmation():
        ref = (
            request.args.get("ref") or session.get("last_confirmed_ref") or ""
        ).strip().upper()
        authorized = session.get("authorized_refs", [])
        if not ref or not REFERENCE_RE.match(ref) or ref not in authorized:
            flash("Please look up your booking using your reference and last name.", "error")
            return redirect(url_for("manage"))

        booking = get_booking_by_reference(get_db(), ref)
        if booking is None:
            flash("Booking record could not be found.", "error")
            return redirect(url_for("manage"))

        return render_template("confirmation.html", booking=booking)

    @app.route("/manage", methods=["GET", "POST"])
    def manage():
        db = get_db()
        if request.args.get("clear") == "1":
            session.pop("managed_ref", None)
            return redirect(url_for("manage"))

        form = ManageLookupForm()
        cancel_form = CancelBookingForm()
        booking: dict[str, Any] | None = None

        if request.method == "POST":
            if form.validate_on_submit():
                found = lookup_booking_by_ref_and_lastname(
                    db, form.reference.data, form.last_name.data
                )
                if found is None:
                    flash(
                        "No booking matched that reference and last name.",
                        "error",
                    )
                else:
                    _authorize_reference(found["reference"])
                    session["managed_ref"] = found["reference"]
                    return redirect(url_for("manage"))
        else:
            managed_ref = session.get("managed_ref")
            if managed_ref and managed_ref in session.get("authorized_refs", []):
                booking = get_booking_by_reference(db, managed_ref)
                if booking is not None:
                    cancel_form.reference.data = booking["reference"]

        return render_template(
            "manage.html",
            form=form,
            cancel_form=cancel_form,
            booking=booking,
        )

    @app.route("/manage/cancel", methods=["POST"])
    def manage_cancel():
        form = CancelBookingForm()
        if not form.validate_on_submit():
            flash("Invalid cancellation request.", "error")
            return redirect(url_for("manage"))

        ref = (form.reference.data or "").strip().upper()
        authorized = session.get("authorized_refs", [])
        if (
            not REFERENCE_RE.match(ref)
            or ref not in authorized
            or ref != session.get("managed_ref")
        ):
            flash("You are not authorized to cancel that booking.", "error")
            return redirect(url_for("manage"))

        if cancel_booking(get_db(), ref):
            flash(
                f"Booking {ref} has been cancelled and your seats have been released.",
                "success",
            )
        else:
            flash("This booking is already cancelled or could not be found.", "error")
        return redirect(url_for("manage"))

    @app.route("/health", methods=["GET"])
    def health():
        get_db().execute("SELECT 1").fetchone()
        return jsonify({"status": "ok"}), 200

    @app.errorhandler(CSRFError)
    def handle_csrf_error(_err):
        return (
            render_template(
                "error.html",
                code=400,
                title="Session Expired or Invalid Request",
                message="Your form security token was missing or expired. Please refresh and try again.",
            ),
            400,
        )

    @app.errorhandler(400)
    def handle_400(_err):
        return (
            render_template(
                "error.html",
                code=400,
                title="Bad Request",
                message="The submitted request could not be processed.",
            ),
            400,
        )

    @app.errorhandler(403)
    def handle_403(_err):
        return (
            render_template(
                "error.html",
                code=403,
                title="Access Denied",
                message="You do not have permission to view this resource.",
            ),
            403,
        )

    @app.errorhandler(404)
    def handle_404(_err):
        return (
            render_template(
                "error.html",
                code=404,
                title="Page Not Found",
                message="The page or itinerary you requested does not exist.",
            ),
            404,
        )

    @app.errorhandler(500)
    def handle_500(_err):
        return (
            render_template(
                "error.html",
                code=500,
                title="Service Unavailable",
                message="An unexpected error occurred while processing your request.",
            ),
            500,
        )

    return app


if __name__ == "__main__":
    application = create_app()
    host = os.environ.get("FLASK_HOST", "127.0.0.1")
    port = int(os.environ.get("FLASK_PORT", "5000"))
    application.run(
        host=host,
        port=port,
        debug=application.config["DEBUG"],
    )
