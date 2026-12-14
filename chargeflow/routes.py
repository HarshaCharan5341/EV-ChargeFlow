import csv
import html
import io
import json
import math
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import urlparse

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from database import get_db, transaction

from .services.engine import run_engine
from .services.map_service import parse_map_viewport, stations_in_viewport
from .services.trip_planner import ensure_google_maps_directions, plan_trip
from .vehicle_catalog import MODEL_OPTIONS

bp = Blueprint("main", __name__)


def login_required(role=None):
    def deco(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if not session.get("user_id"):
                return redirect(url_for("main.login"))
            account = (
                get_db()
                .execute(
                    "SELECT role, is_active FROM users WHERE id=?",
                    (session["user_id"],),
                )
                .fetchone()
            )
            if not account or not account["is_active"]:
                session.clear()
                return redirect(url_for("main.login"))
            # Do not rely on a possibly stale role value retained in the signed cookie.
            session["role"] = account["role"]
            if role and account["role"] != role:
                abort(403)
            return fn(*args, **kwargs)

        return wrapped

    return deco


@bp.before_app_request
def csrf_check():
    if request.method == "POST":
        token = request.form.get("csrf_token", "")
        if not token or token != session.get("csrf"):
            abort(400, "Form expired. Reload and try again.")


@bp.get("/")
def index():
    return redirect(
        url_for("main.dashboard" if session.get("user_id") else "main.login")
    )


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name, email, password = (
            request.form.get("username", "").strip(),
            request.form.get("email", "").strip().lower(),
            request.form.get("password", ""),
        )
        if (
            len(name) < 3
            or len(name) > 40
            or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
            or len(password) < 10
        ):
            flash(
                "Use a username of 3–40 characters, a valid email, and a password of at least 10 characters.",
                "error",
            )
        else:
            try:
                db = get_db()
                db.execute(
                    "INSERT INTO users(username,email,password_hash,role) VALUES(?,?,?,'driver')",
                    (name, email, generate_password_hash(password)),
                )
                user_id = db.execute(
                    "SELECT id FROM users WHERE username=?", (name,)
                ).fetchone()["id"]
                session.update(user_id=user_id, username=name, role="driver")
                return redirect(url_for("main.dashboard"))
            except sqlite3.IntegrityError:
                flash("That username or email is already registered.", "error")
    return render_template("register.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        row = (
            get_db()
            .execute(
                "SELECT * FROM users WHERE username=?",
                (request.form.get("username", "").strip(),),
            )
            .fetchone()
        )
        if (
            row
            and row["is_active"]
            and check_password_hash(
                row["password_hash"], request.form.get("password", "")
            )
        ):
            session.clear()
            session.update(
                user_id=row["id"], username=row["username"], role=row["role"]
            )
            return redirect(url_for("main.dashboard"))
        flash("Invalid username or password.", "error")
    return render_template("login.html")


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("main.login"))


@bp.get("/dashboard")
@login_required()
def dashboard():
    if session["role"] == "admin":
        return redirect(url_for("main.admin"))
    db, uid = get_db(), session["user_id"]
    vehicles = db.execute(
        "SELECT * FROM vehicles WHERE owner_id=? ORDER BY id", (uid,)
    ).fetchall()
    map_count = db.execute("SELECT COUNT(*) n FROM map_stations").fetchone()["n"]
    state_count = db.execute(
        "SELECT COUNT(DISTINCT state) n FROM map_stations WHERE state IS NOT NULL"
    ).fetchone()["n"]
    return render_template(
        "dashboard.html",
        vehicles=vehicles,
        map_count=map_count,
        state_count=state_count,
    )


@bp.route("/vehicles", methods=["GET", "POST"])
@login_required("driver")
def vehicles():
    if request.method == "POST":
        try:
            brand, model = _vehicle_name_fields(request.form)
            values = (
                session["user_id"],
                brand,
                model,
                float(request.form["battery_kwh"]),
                float(request.form["battery_percent"]),
                float(request.form["target_percent"]),
                float(request.form["max_power_kw"]),
                request.form["connector"],
                float(request.form["real_world_wh_per_km"]),
                float(request.form.get("battery_health_pct", 100)),
                _optional_number(request.form.get("city_wh_per_km")),
                _optional_number(request.form.get("highway_wh_per_km")),
            )
            if (
                not values[2]
                or not math.isfinite(values[3])
                or not math.isfinite(values[4])
                or not math.isfinite(values[5])
                or not math.isfinite(values[6])
                or not math.isfinite(values[8])
                or not math.isfinite(values[9])
                or not 0 < values[3] <= 250
                or not 0 <= values[4] <= values[5] <= 100
                or not 0 < values[6] <= 500
                or values[7] not in ("CCS", "Type 2", "CHAdeMO")
                or not 50 <= values[8] <= 1000
                or not 50 <= values[9] <= 100
                or any(
                    v is not None and (not math.isfinite(v) or not 50 <= v <= 1000)
                    for v in values[10:]
                )
            ):
                raise ValueError
            get_db().execute(
                "INSERT INTO vehicles(owner_id,brand,model,battery_kwh,battery_percent,target_percent,max_power_kw,connector,real_world_wh_per_km,battery_health_pct,city_wh_per_km,highway_wh_per_km) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                values,
            )
            flash("Vehicle saved.", "success")
        except (ValueError, KeyError):
            flash("Check the vehicle details and battery percentages.", "error")
    rows = (
        get_db()
        .execute(
            "SELECT * FROM vehicles WHERE owner_id=? ORDER BY id", (session["user_id"],)
        )
        .fetchall()
    )
    return render_template(
        "vehicles.html", vehicles=rows, vehicle_catalog=MODEL_OPTIONS
    )


@bp.post("/vehicles/<int:vehicle_id>/delete")
@login_required("driver")
def delete_vehicle(vehicle_id):
    db = get_db()
    if not db.execute(
        "SELECT 1 FROM vehicles WHERE id=? AND owner_id=?",
        (vehicle_id, session["user_id"]),
    ).fetchone():
        abort(404)
    # Keep any historical reservation/session records intact. The transaction
    # also prevents a concurrent booking write from racing this check.
    with transaction(db):
        has_booking = db.execute(
            "SELECT 1 FROM bookings WHERE vehicle_id=? LIMIT 1", (vehicle_id,)
        ).fetchone()
        if not has_booking:
            db.execute(
                "DELETE FROM vehicles WHERE id=? AND owner_id=?",
                (vehicle_id, session["user_id"]),
            )
    if has_booking:
        flash(
            "This vehicle has booking history and cannot be removed. Settle or retain its records first.",
            "error",
        )
    else:
        flash(
            "Vehicle removed from your garage. Saved trip plans are unchanged.",
            "success",
        )
    return redirect(url_for("main.vehicles"))


def _vehicle_name_fields(form):
    selected_brand = form.get("brand", "").strip()
    selected_model = form.get("model", "").strip()
    if (
        selected_brand in MODEL_OPTIONS
        and selected_brand != "Other / not listed"
        and selected_model != "Other / enter manually"
        and selected_model not in MODEL_OPTIONS[selected_brand]
    ):
        raise ValueError
    brand = selected_brand
    model = selected_model
    if brand == "Other / not listed":
        brand = form.get("brand_custom", "").strip()
        model = form.get("model_custom", "").strip()
    elif model == "Other / enter manually":
        model = form.get("model_custom", "").strip()
    if not brand or not model:
        raise ValueError
    return brand[:60], model[:80]


def _optional_number(value):
    return float(value) if value is not None and value.strip() else None


def _station_ids(value):
    raw = [item.strip() for item in value.replace(";", ",").split(",") if item.strip()]
    if len(raw) > 10 or any(not item.isdigit() for item in raw):
        raise ValueError("Enter up to ten comma-separated station IDs.")
    return {int(item) for item in raw}


def _spreadsheet_safe(value):
    if isinstance(value, str) and value.lstrip(" \t\r\n").startswith(
        ("=", "+", "-", "@")
    ):
        return "'" + value
    return value


@bp.post("/vehicles/<int:vehicle_id>/update")
@login_required("driver")
def update_vehicle(vehicle_id):
    try:
        brand, model = _vehicle_name_fields(request.form)
        values = (
            brand,
            model,
            float(request.form["battery_kwh"]),
            float(request.form["battery_percent"]),
            float(request.form["target_percent"]),
            float(request.form["max_power_kw"]),
            request.form["connector"],
            float(request.form["real_world_wh_per_km"]),
            float(request.form.get("battery_health_pct", 100)),
            _optional_number(request.form.get("city_wh_per_km")),
            _optional_number(request.form.get("highway_wh_per_km")),
        )
        if (
            not values[1]
            or not math.isfinite(values[2])
            or not math.isfinite(values[3])
            or not math.isfinite(values[4])
            or not math.isfinite(values[5])
            or not math.isfinite(values[7])
            or not math.isfinite(values[8])
            or not 0 < values[2] <= 250
            or not 0 <= values[3] <= values[4] <= 100
            or not 0 < values[5] <= 500
            or not 50 <= values[7] <= 1000
            or not 50 <= values[8] <= 100
            or any(
                v is not None and (not math.isfinite(v) or not 50 <= v <= 1000)
                for v in values[9:]
            )
            or values[6] not in ("CCS", "Type 2", "CHAdeMO")
        ):
            raise ValueError
        db = get_db()
        if not db.execute(
            "SELECT 1 FROM vehicles WHERE id=? AND owner_id=?",
            (vehicle_id, session["user_id"]),
        ).fetchone():
            abort(404)
        db.execute(
            "UPDATE vehicles SET brand=?,model=?,battery_kwh=?,battery_percent=?,target_percent=?,max_power_kw=?,connector=?,real_world_wh_per_km=?,battery_health_pct=?,city_wh_per_km=?,highway_wh_per_km=? WHERE id=? AND owner_id=?",
            (*values, vehicle_id, session["user_id"]),
        )
        flash("Vehicle profile updated.", "success")
    except (ValueError, KeyError):
        flash("Check the vehicle, battery and real-world consumption values.", "error")
    return redirect(url_for("main.vehicles"))


@bp.route("/recommendations", methods=["GET", "POST"])
@login_required("driver")
def recommendations():
    db = get_db()
    vehicles = db.execute(
        "SELECT * FROM vehicles WHERE owner_id=? ORDER BY id", (session["user_id"],)
    ).fetchall()
    trip = None
    trip_id = None
    if request.method == "POST":
        try:
            vehicle = db.execute(
                "SELECT * FROM vehicles WHERE id=? AND owner_id=?",
                (int(request.form["vehicle_id"]), session["user_id"]),
            ).fetchone()
            if not vehicle:
                raise ValueError
            start = float(request.form["start_percent"])
            reserve = float(request.form["reserve_percent"])
            detour = float(request.form["max_detour_km"])
            if not (
                math.isfinite(start)
                and math.isfinite(reserve)
                and math.isfinite(detour)
                and 0 <= reserve < start <= 100
                and 1 <= detour <= 80
            ):
                raise ValueError(
                    "Starting charge must be greater than reserve (0-100%), and corridor width must be 1-80 km."
                )
            required = _station_ids(request.form.get("required_station_ids", ""))
            avoided = _station_ids(request.form.get("avoided_station_ids", ""))
            if required & avoided:
                raise ValueError("A station cannot be both required and avoided.")
            trip = plan_trip(
                db,
                request.form["origin_address"],
                request.form["destination_address"],
                vehicle,
                start,
                reserve,
                detour,
                current_app.config.get("GEOCODER_URL"),
                current_app.config.get("ROUTE_ENGINE_URL"),
                request.form.get("waypoints", "").splitlines(),
                request.form.get("round_trip") == "1",
                request.form.get("objective", "fastest"),
                request.form.get("avoid_tolls") == "1",
                request.form.get("consumption_mode", "mixed"),
                float(request.form.get("extra_consumption_pct") or 0),
                required,
                avoided,
                float(request.form.get("return_start_percent") or 90),
            )
            trip["round_trip"] = request.form.get("round_trip") == "1"
            ensure_google_maps_directions(trip)
            departure = request.form.get("departure_local", "").strip()
            if departure:
                # India uses a fixed UTC+05:30 offset and has no daylight saving time.
                when = datetime.fromisoformat(departure).replace(
                    tzinfo=timezone(timedelta(hours=5, minutes=30))
                )
                trip["departure_local"] = when.strftime("%d %b %Y, %I:%M %p")
                trip["arrival_local"] = (
                    when + timedelta(minutes=trip["total_min"])
                ).strftime("%d %b %Y, %I:%M %p")
            cursor = db.execute(
                "INSERT INTO trip_plans(user_id,origin,destination,plan_json) VALUES(?,?,?,?)",
                (
                    session["user_id"],
                    trip["origin"]["label"],
                    trip["destination"]["label"],
                    json.dumps(trip, ensure_ascii=False),
                ),
            )
            trip_id = cursor.lastrowid
        except (ValueError, KeyError) as exc:
            message = str(exc).strip() or "Invalid trip details."
            if isinstance(exc, KeyError):
                message = f"Missing trip field: {exc.args[0]}"
            flash(message, "error")
        except RuntimeError as exc:
            flash(str(exc), "error")
        except TypeError:
            current_app.logger.exception("Trip planner returned an invalid result")
            flash(
                "The trip could not be processed. Check the addresses and saved vehicle profile.",
                "error",
            )
    return render_template(
        "recommendations.html", vehicles=vehicles, trip=trip, trip_id=trip_id
    )


@bp.get("/trips")
@login_required("driver")
def trip_history():
    rows = (
        get_db()
        .execute(
            "SELECT id,origin,destination,created_at,share_token,plan_json FROM trip_plans WHERE user_id=? ORDER BY id DESC LIMIT 100",
            (session["user_id"],),
        )
        .fetchall()
    )
    trips = []
    for row in rows:
        item = dict(row)
        item["summary"] = json.loads(item["plan_json"])
        trips.append(item)
    return render_template("trip_history.html", trips=trips)


@bp.get("/trips/<int:trip_id>")
@login_required("driver")
def saved_trip(trip_id):
    row = (
        get_db()
        .execute(
            "SELECT * FROM trip_plans WHERE id=? AND user_id=?",
            (trip_id, session["user_id"]),
        )
        .fetchone()
    )
    if not row:
        abort(404)
    trip = json.loads(row["plan_json"])
    trip["round_trip"] = bool(trip.get("return_leg"))
    ensure_google_maps_directions(trip)
    return render_template("trip_saved.html", trip=trip, trip_id=trip_id)


@bp.post("/trips/<int:trip_id>/share")
@login_required("driver")
def share_trip(trip_id):
    db = get_db()
    token = secrets.token_urlsafe(24)
    result = db.execute(
        "UPDATE trip_plans SET share_token=? WHERE id=? AND user_id=?",
        (token, trip_id, session["user_id"]),
    )
    if result.rowcount != 1:
        abort(404)
    flash("Share link created. Anyone with the link can see this trip plan.", "success")
    return redirect(url_for("main.trip_history"))


@bp.get("/shared-trip/<token>")
def public_shared_trip(token):
    row = (
        get_db()
        .execute("SELECT plan_json FROM trip_plans WHERE share_token=?", (token,))
        .fetchone()
    )
    if not row:
        abort(404)
    trip = json.loads(row["plan_json"])
    trip["round_trip"] = bool(trip.get("return_leg"))
    ensure_google_maps_directions(trip)
    return render_template("trip_saved.html", trip=trip, trip_id=None)


@bp.get("/trips/<int:trip_id>/export.gpx")
@login_required("driver")
def export_trip_gpx(trip_id):
    row = (
        get_db()
        .execute(
            "SELECT origin,destination,plan_json FROM trip_plans WHERE id=? AND user_id=?",
            (trip_id, session["user_id"]),
        )
        .fetchone()
    )
    if not row:
        abort(404)
    trip = json.loads(row["plan_json"])
    points = trip.get("direction_points") or trip.get("route_coordinates") or []
    body = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="EV ChargeFlow" xmlns="http://www.topografix.com/GPX/1/1"><rte>',
    ]
    clean_origin = re.sub(r"[^\w ,.-]", "", row["origin"])
    clean_destination = re.sub(r"[^\w ,.-]", "", row["destination"])
    body.append(
        f"<name>{html.escape(clean_origin)} to {html.escape(clean_destination)}</name>"
    )
    for lon, lat in points:
        body.append(f'<rtept lat="{float(lat):.6f}" lon="{float(lon):.6f}"/>')
    body.append("</rte></gpx>")
    response = make_response("".join(body))
    response.headers["Content-Type"] = "application/gpx+xml; charset=utf-8"
    response.headers["Content-Disposition"] = (
        f"attachment; filename=chargeflow-trip-{trip_id}.gpx"
    )
    return response


@bp.route("/book/<int:station_id>", methods=["GET", "POST"])
@login_required("driver")
def book(station_id):
    abort(
        410,
        "ChargeFlow cannot reserve a charger without an operator integration. Open a real station's operator hand-off instead.",
    )


@bp.route("/bookings")
@login_required("driver")
def bookings():
    abort(
        410,
        "ChargeFlow does not hold operator-confirmed reservations. Use the operator hand-off on a real station listing.",
    )


@bp.post("/bookings/<int:booking_id>/cancel")
@login_required("driver")
def cancel_booking(booking_id):
    abort(410, "Cancel reservations through the charging operator that confirmed them.")


@bp.route("/stations")
@login_required()
def stations():
    q = request.args.get("q", "").strip()
    return redirect(url_for("main.india_map", q=q))


@bp.get("/stations/<int:station_id>")
@login_required()
def station_detail(station_id):
    db = get_db()
    station = db.execute("SELECT * FROM stations WHERE id=?", (station_id,)).fetchone()
    if not station:
        abort(404)
    ports = db.execute(
        "SELECT p.*,COUNT(CASE WHEN b.status IN ('confirmed','active') AND b.end_utc>? THEN b.id END) busy FROM charging_ports p LEFT JOIN bookings b ON b.port_id=p.id WHERE p.station_id=? GROUP BY p.id",
        (datetime.now(timezone.utc).isoformat(), station_id),
    ).fetchall()
    return render_template("station_details.html", station=station, ports=ports)


@bp.get("/india-stations/<int:station_id>")
@login_required()
def india_station_detail(station_id):
    station = (
        get_db()
        .execute("SELECT * FROM map_stations WHERE id=?", (station_id,))
        .fetchone()
    )
    if not station:
        abort(404)
    station = dict(station)
    parsed = urlparse(station.get("source_url") or "")
    operator_url = (
        station["source_url"]
        if parsed.scheme in ("https", "http") and parsed.netloc
        else None
    )
    osm_url = f"https://www.openstreetmap.org/?mlat={station['latitude']}&mlon={station['longitude']}#map=17/{station['latitude']}/{station['longitude']}"
    return render_template(
        "india_station_details.html",
        station=station,
        operator_url=operator_url,
        osm_url=osm_url,
    )


@bp.post("/india-stations/<int:station_id>/report")
@login_required("driver")
def report_india_station(station_id):
    db = get_db()
    station = db.execute(
        "SELECT id FROM map_stations WHERE id=?", (station_id,)
    ).fetchone()
    if not station:
        abort(404)
    try:
        power = request.form.get("power_kw", "").strip()
        report = {
            "connectors_text": request.form.get("connectors_text", "").strip()[:160],
            "max_power_kw": float(power) if power else None,
            "address": request.form.get("address", "").strip()[:250],
            "accessibility_notes": request.form.get("accessibility_notes", "").strip()[
                :500
            ],
            "status_note": request.form.get("status_note", "").strip()[:200],
        }
        if (
            report["max_power_kw"] is not None
            and not 0 < report["max_power_kw"] <= 1000
        ):
            raise ValueError
        note = request.form.get("note", "").strip()[:500]
        if not note and not any(report.values()):
            raise ValueError
        db.execute(
            "INSERT INTO station_reports(station_id,reporter_id,report_json,note) VALUES(?,?,?,?)",
            (
                station_id,
                session["user_id"],
                json.dumps(report, ensure_ascii=False),
                note or "Driver submitted a station correction.",
            ),
        )
        flash("Thanks. Your station correction is queued for admin review.", "success")
    except (ValueError, TypeError):
        flash("Check the reported charger details and try again.", "error")
    return redirect(url_for("main.india_station_detail", station_id=station_id))


@bp.post("/stations/<int:station_id>/favorite")
@login_required("driver")
def toggle_favorite(station_id):
    db = get_db()
    if not db.execute(
        "SELECT 1 FROM map_stations WHERE id=?", (station_id,)
    ).fetchone():
        abort(404)
    key = (session["user_id"], station_id)
    if db.execute(
        "SELECT 1 FROM station_favorites WHERE user_id=? AND station_id=?", key
    ).fetchone():
        db.execute(
            "DELETE FROM station_favorites WHERE user_id=? AND station_id=?", key
        )
        flash("Station removed from favorites.", "success")
    else:
        db.execute("INSERT INTO station_favorites(user_id,station_id) VALUES(?,?)", key)
        flash("Station saved to favorites.", "success")
    if request.form.get("next") == "favorites":
        return redirect(url_for("main.favorites"))
    return redirect(url_for("main.india_map"))


@bp.get("/favorites")
@login_required("driver")
def favorites():
    rows = (
        get_db()
        .execute(
            "SELECT m.* FROM map_stations m JOIN station_favorites f ON f.station_id=m.id WHERE f.user_id=? ORDER BY f.created_at DESC",
            (session["user_id"],),
        )
        .fetchall()
    )
    return render_template("favorites.html", stations=rows)


@bp.get("/india-map")
@login_required()
def india_map():
    db = get_db()
    q = request.args.get("q", "").strip()[:80]
    state = request.args.get("state", "").strip()[:80]
    connector = request.args.get("connector", "").strip()[:30]
    favorite = request.args.get("favorite") == "1"
    try:
        min_power = float(request.args.get("min_power") or 0)
        if not math.isfinite(min_power):
            min_power = 0
        min_power = max(0, min(500, min_power))
    except ValueError:
        min_power = 0
    if float(min_power).is_integer():
        min_power = int(min_power)
    where = [
        "(?='' OR state=?)",
        "(?='' OR city LIKE ? OR district LIKE ? OR operator LIKE ? OR name LIKE ?)",
        "(?='' OR connectors_text LIKE ?)",
        "(COALESCE(max_power_kw,0)>=?)",
    ]
    params = [
        state,
        state,
        q,
        f"%{q}%",
        f"%{q}%",
        f"%{q}%",
        f"%{q}%",
        connector,
        f"%{connector}%",
        min_power,
    ]
    if favorite:
        where.append("id IN (SELECT station_id FROM station_favorites WHERE user_id=?)")
        params.append(session["user_id"])
    total = db.execute(
        "SELECT COUNT(*) n FROM map_stations WHERE " + " AND ".join(where), params
    ).fetchone()["n"]
    pages = max(1, (total + 49) // 50)
    try:
        page = max(1, min(pages, int(request.args.get("page", 1))))
    except ValueError:
        page = 1
    rows = db.execute(
        "SELECT *,id IN (SELECT station_id FROM station_favorites WHERE user_id=?) AS is_favorite FROM map_stations WHERE "
        + " AND ".join(where)
        + " ORDER BY state,city,name LIMIT 50 OFFSET ?",
        (session["user_id"], *params, (page - 1) * 50),
    ).fetchall()
    states = db.execute(
        "SELECT DISTINCT state FROM map_stations WHERE state IS NOT NULL ORDER BY state"
    ).fetchall()
    return render_template(
        "india_map.html",
        stations=rows,
        states=states,
        state=state,
        q=q,
        connector=connector,
        min_power=min_power,
        favorite=favorite,
        page=page,
        total=total,
        pages=pages,
    )


@bp.get("/india-map/stations")
@login_required()
def india_map_stations():
    try:
        viewport = parse_map_viewport(request.args)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    result = stations_in_viewport(get_db(), viewport, session["user_id"])
    return jsonify(result)


@bp.get("/india-map/export.csv")
@login_required()
def export_india_stations():
    db = get_db()
    state = request.args.get("state", "").strip()[:80]
    q = request.args.get("q", "").strip()[:80]
    connector = request.args.get("connector", "").strip()[:30]
    where = [
        "(?='' OR state=?)",
        "(?='' OR city LIKE ? OR district LIKE ? OR operator LIKE ? OR name LIKE ?)",
        "(?='' OR connectors_text LIKE ?)",
    ]
    params = [
        state,
        state,
        q,
        f"%{q}%",
        f"%{q}%",
        f"%{q}%",
        f"%{q}%",
        connector,
        f"%{connector}%",
    ]
    try:
        min_power = float(request.args.get("min_power") or 0)
        if not math.isfinite(min_power):
            min_power = 0
        min_power = max(0, min(500, min_power))
    except ValueError:
        min_power = 0
    if float(min_power).is_integer():
        min_power = int(min_power)
    where.append("COALESCE(max_power_kw,0)>=?")
    params.append(min_power)
    if request.args.get("favorite") == "1" and session.get("role") == "driver":
        where.append("id IN (SELECT station_id FROM station_favorites WHERE user_id=?)")
        params.append(session["user_id"])
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "name",
            "operator",
            "state",
            "city",
            "address",
            "latitude",
            "longitude",
            "connectors",
            "power_kw",
            "pricing",
            "source_updated_at",
            "source_url",
        ]
    )
    rows = db.execute(
        "SELECT name,operator,state,city,address,latitude,longitude,connectors_text,max_power_kw,pricing,source_updated_at,source_url FROM map_stations WHERE "
        + " AND ".join(where)
        + " ORDER BY state,city,name LIMIT 100000",
        params,
    )
    writer.writerows(tuple(_spreadsheet_safe(value) for value in row) for row in rows)
    response = make_response(output.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = (
        "attachment; filename=india-ev-stations.csv"
    )
    return response


@bp.get("/admin")
@login_required("admin")
def admin():
    db = get_db()
    stats = {
        "stations": db.execute("SELECT COUNT(*) n FROM map_stations").fetchone()["n"],
        "states": db.execute(
            "SELECT COUNT(DISTINCT state) n FROM map_stations WHERE state IS NOT NULL"
        ).fetchone()["n"],
        "private_stations": db.execute("SELECT COUNT(*) n FROM stations").fetchone()[
            "n"
        ],
        "operators": db.execute(
            "SELECT COUNT(DISTINCT operator) n FROM map_stations WHERE operator IS NOT NULL"
        ).fetchone()["n"],
        "pending_reports": db.execute(
            "SELECT COUNT(*) n FROM station_reports WHERE status='pending'"
        ).fetchone()["n"],
        "stale_stations": db.execute(
            "SELECT COUNT(*) n FROM map_stations WHERE source_updated_at IS NULL OR date(source_updated_at)<date('now','-180 days')"
        ).fetchone()["n"],
        "last_import": db.execute(
            "SELECT imported_at FROM station_import_runs ORDER BY id DESC LIMIT 1"
        ).fetchone(),
    }
    return render_template("admin_dashboard.html", stats=stats)


@bp.get("/admin/users")
@login_required("admin")
def admin_users():
    db = get_db()
    search = request.args.get("q", "").strip()[:100]
    try:
        page = max(1, int(request.args.get("page", "1")))
    except (TypeError, ValueError):
        page = 1
    try:
        per_page = int(request.args.get("per_page", "10"))
    except (TypeError, ValueError):
        per_page = 10
    if per_page not in (10, 20):
        per_page = 10

    user_stats = db.execute(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN is_active=1 THEN 1 ELSE 0 END) AS active,
                  SUM(CASE WHEN created_at >= date('now')
                                AND created_at < date('now', '+1 day')
                                AND created_at <= datetime('now')
                           THEN 1 ELSE 0 END) AS today,
                  SUM(CASE WHEN created_at >= datetime('now', '-7 days')
                                AND created_at <= datetime('now')
                           THEN 1 ELSE 0 END) AS last_7_days
           FROM users"""
    ).fetchone()

    where = ""
    params = []
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where = " WHERE u.username LIKE ? ESCAPE '\\' OR u.email LIKE ? ESCAPE '\\'"
        params.extend((f"%{escaped}%", f"%{escaped}%"))

    matching = db.execute(
        "SELECT COUNT(*) AS total FROM users u" + where, params
    ).fetchone()["total"]
    pages = max(1, (matching + per_page - 1) // per_page)
    page = min(page, pages)
    users = db.execute(
        """SELECT u.id, u.username, u.email, u.created_at, u.is_active,
                  NOT EXISTS (
                      SELECT 1
                      FROM bookings b
                      LEFT JOIN vehicles v ON v.id=b.vehicle_id
                      WHERE b.user_id=u.id OR v.owner_id=u.id
                  ) AS can_delete
           FROM users u"""
        + where
        + " ORDER BY u.id DESC LIMIT ? OFFSET ?",
        (*params, per_page, (page - 1) * per_page),
    ).fetchall()
    return render_template(
        "admin_users.html",
        stats=user_stats,
        users=users,
        search=search,
        page=page,
        per_page=per_page,
        pages=pages,
        matching=matching,
    )


def _user_has_booking_history(db, user_id):
    return (
        db.execute(
            """SELECT 1
           FROM bookings b
           LEFT JOIN vehicles v ON v.id=b.vehicle_id
           WHERE b.user_id=? OR v.owner_id=?
           LIMIT 1""",
            (user_id, user_id),
        ).fetchone()
        is not None
    )


def _change_user_active_status(user_id, is_active):
    admin_id = session["user_id"]
    if user_id == admin_id:
        flash("You cannot change your own account status.", "error")
        return redirect(url_for("main.admin_users"))

    with transaction() as db:
        account = db.execute(
            "SELECT is_active FROM users WHERE id=?", (user_id,)
        ).fetchone()
        if not account:
            abort(404)
        changed = account["is_active"] != int(is_active)
        if changed:
            db.execute(
                "UPDATE users SET is_active=? WHERE id=?",
                (int(is_active), user_id),
            )

    if changed:
        action = "activated" if is_active else "deactivated"
        current_app.logger.info(
            "Admin account status changed: action=%s admin_id=%s target_user_id=%s",
            action,
            admin_id,
            user_id,
        )
        flash(f"Account {action}.", "success")
    else:
        state = "active" if is_active else "deactivated"
        flash(f"Account is already {state}.", "success")
    return redirect(url_for("main.admin_users"))


@bp.post("/admin/users/<int:user_id>/activate")
@login_required("admin")
def activate_user(user_id):
    return _change_user_active_status(user_id, True)


@bp.post("/admin/users/<int:user_id>/deactivate")
@login_required("admin")
def deactivate_user(user_id):
    return _change_user_active_status(user_id, False)


@bp.get("/admin/users/<int:user_id>/delete")
@login_required("admin")
def confirm_delete_user(user_id):
    if user_id == session["user_id"]:
        flash("You cannot delete your own account.", "error")
        return redirect(url_for("main.admin_users"))

    account = (
        get_db()
        .execute("SELECT id, username, email FROM users WHERE id=?", (user_id,))
        .fetchone()
    )
    if not account:
        abort(404)
    if _user_has_booking_history(get_db(), user_id):
        flash(
            "This account has booking history that must be retained. Deactivate it instead.",
            "error",
        )
        return redirect(url_for("main.admin_users"))
    return render_template("admin_user_delete.html", user=account)


@bp.post("/admin/users/<int:user_id>/delete")
@login_required("admin")
def delete_user(user_id):
    admin_id = session["user_id"]
    if user_id == admin_id:
        flash("You cannot delete your own account.", "error")
        return redirect(url_for("main.admin_users"))

    try:
        with transaction() as db:
            account = db.execute(
                "SELECT id FROM users WHERE id=?", (user_id,)
            ).fetchone()
            if not account:
                abort(404)
            if _user_has_booking_history(db, user_id):
                has_booking_history = True
            else:
                has_booking_history = False
                db.execute("DELETE FROM users WHERE id=?", (user_id,))
    except sqlite3.IntegrityError:
        current_app.logger.warning(
            "Admin account deletion blocked by related records: admin_id=%s target_user_id=%s",
            admin_id,
            user_id,
        )
        flash(
            "The account could not be deleted because related historical records must be retained.",
            "error",
        )
        return redirect(url_for("main.admin_users"))

    if has_booking_history:
        flash(
            "This account has booking history that must be retained. Deactivate it instead.",
            "error",
        )
        return redirect(url_for("main.admin_users"))

    current_app.logger.info(
        "Admin deleted user account: admin_id=%s target_user_id=%s",
        admin_id,
        user_id,
    )
    flash("User account and private data deleted.", "success")
    return redirect(url_for("main.admin_users"))


@bp.route("/admin/station-reports", methods=["GET", "POST"])
@login_required("admin")
def admin_station_reports():
    db = get_db()
    if request.method == "POST":
        try:
            report_id = int(request.form["report_id"])
            decision = request.form["decision"]
            report = db.execute(
                "SELECT * FROM station_reports WHERE id=? AND status='pending'",
                (report_id,),
            ).fetchone()
            if not report or decision not in ("approved", "rejected"):
                raise ValueError
            changes = json.loads(report["report_json"])
            with transaction(db):
                if decision == "approved":
                    db.execute(
                        "UPDATE map_stations SET connectors_text=COALESCE(NULLIF(?,''),connectors_text),max_power_kw=COALESCE(?,max_power_kw),address=COALESCE(NULLIF(?,''),address),accessibility_notes=COALESCE(NULLIF(?,''),accessibility_notes) WHERE id=?",
                        (
                            changes.get("connectors_text", ""),
                            changes.get("max_power_kw"),
                            changes.get("address", ""),
                            changes.get("accessibility_notes", ""),
                            report["station_id"],
                        ),
                    )
                db.execute(
                    "UPDATE station_reports SET status=?,reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
                    (decision, session["user_id"], report_id),
                )
            flash(f"Station report {decision}.", "success")
        except (ValueError, KeyError, json.JSONDecodeError):
            flash("Could not review that report.", "error")
    rows = db.execute(
        "SELECT r.*,m.name station_name,m.city,m.state,u.username reporter FROM station_reports r JOIN map_stations m ON m.id=r.station_id LEFT JOIN users u ON u.id=r.reporter_id ORDER BY CASE r.status WHEN 'pending' THEN 0 ELSE 1 END,r.submitted_at DESC LIMIT 200"
    ).fetchall()
    reports = []
    for row in rows:
        item = dict(row)
        item["changes"] = json.loads(item["report_json"])
        reports.append(item)
    imports = db.execute(
        "SELECT * FROM station_import_runs ORDER BY id DESC LIMIT 10"
    ).fetchall()
    return render_template(
        "admin_station_reports.html", reports=reports, imports=imports
    )


@bp.route("/admin/stations", methods=["GET", "POST"])
@login_required("admin")
def admin_stations():
    db = get_db()
    if request.method == "POST":
        try:
            data = (
                request.form["name"].strip(),
                request.form["location"].strip(),
                int(request.form["node_id"]),
                float(request.form["x"]),
                float(request.form["y"]),
                float(request.form["power_kw"]),
                float(request.form["price_kwh"]),
                request.form["connector"],
                int(request.form["ports"]),
            )
            if (
                not data[0]
                or not data[1]
                or data[7] not in ("CCS", "Type 2", "CHAdeMO")
                or not all(math.isfinite(v) for v in (data[3], data[4], data[5], data[6]))
                or data[5] <= 0
                or data[6] < 0
                or not 1 <= data[8] <= 40
            ):
                raise ValueError
            with transaction(db):
                db.execute(
                    "INSERT INTO stations(name,location,node_id,x,y,power_kw,price_kwh,connectors) VALUES(?,?,?,?,?,?,?,?)",
                    data[:8],
                )
                sid = db.execute("SELECT last_insert_rowid() id").fetchone()["id"]
                for n in range(1, data[8] + 1):
                    db.execute(
                        "INSERT INTO charging_ports(station_id,port_number,power_kw,connector) VALUES(?,?,?,?)",
                        (sid, n, data[5], data[7]),
                    )
            flash("Station and ports created.", "success")
        except (ValueError, KeyError, sqlite3.IntegrityError):
            flash("Check station details and use a valid network node.", "error")
    rows = db.execute(
        "SELECT s.*,COUNT(p.id) ports FROM stations s LEFT JOIN charging_ports p ON p.station_id=s.id GROUP BY s.id ORDER BY s.name"
    ).fetchall()
    nodes = db.execute("SELECT id FROM road_nodes").fetchall()
    return render_template("admin_stations.html", stations=rows, nodes=nodes)


@bp.post("/admin/stations/<int:sid>/update")
@login_required("admin")
def update_station(sid):
    try:
        db = get_db()
        name = request.form["name"].strip()
        location = request.form["location"].strip()
        connector = request.form["connector"]
        price = float(request.form["price_kwh"])
        power = float(request.form["power_kw"])
        status = request.form["status"]
        if (
            status not in ("active", "maintenance", "inactive")
            or connector not in ("CCS", "Type 2", "CHAdeMO")
            or not name
            or not location
            or not math.isfinite(price)
            or not math.isfinite(power)
            or price < 0
            or power <= 0
        ):
            raise ValueError
        with transaction(db):
            updated = db.execute(
                "UPDATE stations SET name=?,location=?,connectors=?,price_kwh=?,power_kw=?,status=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (name, location, connector, price, power, status, sid),
            )
            if updated.rowcount != 1:
                abort(404)
            db.execute(
                "UPDATE charging_ports SET power_kw=?,connector=? WHERE station_id=?",
                (power, connector, sid),
            )
        flash("Station updated.", "success")
    except (ValueError, KeyError, sqlite3.IntegrityError):
        flash("Invalid station values.", "error")
    return redirect(url_for("main.admin_stations"))


@bp.post("/admin/stations/<int:sid>/delete")
@login_required("admin")
def delete_station(sid):
    db = get_db()
    if not db.execute("SELECT 1 FROM stations WHERE id=?", (sid,)).fetchone():
        abort(404)
    if db.execute(
        "SELECT 1 FROM bookings WHERE station_id=? AND status IN ('confirmed','active')",
        (sid,),
    ).fetchone():
        flash("Resolve active reservations before deleting this station.", "error")
    elif db.execute("SELECT 1 FROM bookings WHERE station_id=?", (sid,)).fetchone():
        flash(
            "This station has booking history. Set it inactive to preserve referential history.",
            "error",
        )
    else:
        db.execute("DELETE FROM stations WHERE id=?", (sid,))
        flash("Station deleted.", "success")
    return redirect(url_for("main.admin_stations"))


@bp.route("/admin/optimization", methods=["GET", "POST"])
@login_required("admin")
def optimization():
    result = None
    if request.method == "POST":
        db = get_db()
        stations = db.execute(
            "SELECT s.id,s.price_kwh,COUNT(p.id) cap FROM stations s JOIN charging_ports p ON p.station_id=s.id WHERE s.status='active' GROUP BY s.id"
        ).fetchall()
        vehicles = db.execute(
            "SELECT v.*,u.id uid FROM vehicles v JOIN users u ON u.id=v.owner_id WHERE u.username='network-simulation' ORDER BY v.id LIMIT 100"
        ).fetchall()
        connectors = {
            s["id"]: db.execute(
                "SELECT connectors FROM stations WHERE id=?", (s["id"],)
            ).fetchone()["connectors"]
            for s in stations
        }
        payload = {
            "algorithm": "min_cost_flow",
            "stations": [{"id": s["id"], "capacity": s["cap"]} for s in stations],
            "demands": [
                {
                    "id": v["id"],
                    "energy": max(
                        0.1,
                        v["battery_kwh"]
                        * (v["target_percent"] - v["battery_percent"])
                        / 100,
                    ),
                    "costs": [s["price_kwh"] for s in stations],
                    "compatible": [
                        v["connector"] == connectors[s["id"]] for s in stations
                    ],
                }
                for v in vehicles
            ],
        }
        try:
            result = run_engine(payload)
            db.execute(
                "INSERT INTO optimization_runs(algorithm,input_json,result_json,elapsed_ms) VALUES(?,?,?,?)",
                (
                    "min_cost_flow",
                    json.dumps(payload),
                    json.dumps(result),
                    result.get("elapsed_ms", 0),
                ),
            )
        except (RuntimeError, ValueError) as exc:
            flash(str(exc), "error")
    previous = (
        get_db()
        .execute("SELECT * FROM optimization_runs ORDER BY id DESC LIMIT 5")
        .fetchall()
    )
    return render_template("optimization.html", result=result, previous=previous)


@bp.get("/admin/benchmarks")
@login_required("admin")
def benchmarks():
    outcomes = []
    try:
        db = get_db()
        nodes = [
            dict(id=r["id"], x=r["x"], y=r["y"])
            for r in db.execute("SELECT * FROM road_nodes")
        ]
        edges = [
            {"from": r["from_node"], "to": r["to_node"], "weight": r["distance"]}
            for r in db.execute("SELECT * FROM road_edges")
        ]
        if len(nodes) < 2:
            flash("Seed the synthetic road network first to run path benchmarks.", "error")
        else:
            for algorithm in ("dijkstra", "astar"):
                outcomes.append(
                    run_engine(
                        {
                            "algorithm": algorithm,
                            "source": nodes[0]["id"],
                            "destination": nodes[-1]["id"],
                            "nodes": nodes,
                            "edges": edges,
                        }
                    )
                )
    except (RuntimeError, IndexError) as exc:
        flash(str(exc), "error")
    return render_template("benchmarks.html", outcomes=outcomes)


@bp.route("/admin/energy", methods=["GET", "POST"])
@login_required("admin")
def energy_schedule():
    result = None
    if request.method == "POST":
        db = get_db()
        demand = db.execute(
            "SELECT v.* FROM vehicles v JOIN users u ON u.id=v.owner_id WHERE u.username='network-simulation' ORDER BY v.id"
        ).fetchall()
        capacities = (
            db.execute(
                "SELECT SUM(cp.power_kw) kw FROM charging_ports cp JOIN stations s ON s.id=cp.station_id WHERE s.status='active'"
            ).fetchone()["kw"]
            or 0
        )
        tariff = db.execute(
            "SELECT CAST(substr(starts_utc,12,2) AS INTEGER) hour,AVG(price_kwh) price FROM electricity_prices GROUP BY hour ORDER BY hour"
        ).fetchall()
        prices = {r["hour"]: r["price"] for r in tariff}
        if not prices:
            prices = {
                h: db.execute(
                    "SELECT AVG(price_kwh) FROM stations WHERE status='active'"
                ).fetchone()[0]
                or 0
                for h in range(24)
            }
        slots = [
            {
                "id": h,
                "capacity": capacities,
                "price": prices.get(h, sum(prices.values()) / len(prices)),
            }
            for h in range(24)
        ]
        vehicles = [
            {
                "id": v["id"],
                "energy": max(
                    0.1,
                    v["battery_kwh"]
                    * (v["target_percent"] - v["battery_percent"])
                    / 100,
                ),
                "deadline_slot": 23,
                "max_power": v["max_power_kw"],
            }
            for v in demand
        ]
        try:
            result = run_engine(
                {"algorithm": "energy_schedule", "slots": slots, "vehicles": vehicles}
            )
            db.execute(
                "INSERT INTO optimization_runs(algorithm,input_json,result_json,elapsed_ms) VALUES(?,?,?,?)",
                (
                    "energy_schedule",
                    json.dumps({"slots": slots, "vehicles": vehicles}),
                    json.dumps(result),
                    result.get("elapsed_ms", 0),
                ),
            )
        except (RuntimeError, ValueError) as exc:
            flash(str(exc), "error")
    return render_template("energy.html", result=result)
