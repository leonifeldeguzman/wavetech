"""Read-only data for the Dashboard overview. Every figure comes from the database."""
from collections import Counter
from datetime import date, datetime, timedelta

from flask import jsonify, request, session, url_for

from app.blueprints.admin.records import _trip_states
from app.blueprints.dashboard import dashboard_bp
from app.extensions import db
from app.models.activity_log import ActivityLog
from app.models.announcement import Announcement
from app.models.environmental_reading import EnvironmentalReading as Reading
from app.models.manifest_entry import ManifestEntry
from app.models.pending_registration import PendingRegistration as Pending
from app.models.registration import Registration
from app.models.trip import Trip
from app.services import announcement_service, monitoring_service, permission_service
from app.utils.decorators import login_required
from app.utils.ph_clock import PH_OFFSET, ph_now, ph_today
from app.utils.timezone import format_ph_time

LIMIT = 100  # newest rows offered in the Recent Records table


def _fmt(value):
    """For values already stored as Philippine time."""
    return value.strftime("%b %d, %Y %I:%M %p") if value else ""


def _submitted(p):
    if p.registration and p.registration.created_at:
        return p.registration.created_at
    return p.submitted_at + PH_OFFSET if p.submitted_at else None


def summary():
    confirmed = ManifestEntry.query.count()
    pending = Pending.query.filter_by(status="pending").count()
    status, label, _ = monitoring_service.get_current_safety()
    last = Reading.query.order_by(Reading.retrieved_at.desc()).first()
    return {
        "passengers": confirmed + pending, "confirmed": confirmed, "pending": pending,
        "trips": Trip.query.count(),
        "departed": Trip.query.filter_by(status="Departed").count(),
        "cancelled": Trip.query.filter_by(status="Cancelled").count(),
        "status": status, "label": label.title(),
        "last_reading": format_ph_time(last.retrieved_at) if last else None,
        "fresh": bool(last and (last.retrieved_at + PH_OFFSET).date() == ph_today()),
        "notices": len(announcement_service.get_published_announcements()),
    }


def analytics(mode, start_text, end_text):
    today = ph_today()
    if mode == "12m":
        months = today.year * 12 + today.month - 12
        start, end = date(months // 12, months % 12 + 1, 1), today
    elif mode == "years":
        first = db.session.query(db.func.min(Trip.departure_time)).scalar()
        start, end = date(first.year if first else today.year, 1, 1), today
    elif mode == "custom":
        start, end = date.fromisoformat(start_text), date.fromisoformat(end_text)
        if start > end or (end - start).days > 3660:
            raise ValueError
    else:
        start, end = today - timedelta(days=29), today

    span = (end - start).days
    fmt = "%Y" if mode == "years" else ("%b %d, %Y" if span <= 62 else "%b %Y")
    labels = list(dict.fromkeys(
        (start + timedelta(days=i)).strftime(fmt) for i in range(span + 1)))
    low = datetime.combine(start, datetime.min.time())
    high = datetime.combine(end, datetime.min.time()) + timedelta(days=1)

    def series(stamps):
        counts = Counter(s.strftime(fmt) for s in stamps if s and low <= s < high)
        return [counts[label] for label in labels]

    def column(col, *where):
        return (v for (v,) in db.session.query(col).filter(col >= low, col < high, *where))

    return {
        "labels": labels,
        "passengers": series(column(ManifestEntry.check_in_time)),
        "registrations": series(_submitted(p) for p in Pending.query.options(
            db.joinedload(Pending.registration))),
        # Future time slots are schedules, not activity yet.
        "trips": series(column(Trip.departure_time, Trip.departure_time <= ph_now(),
                               Trip.status != "Cancelled")),
    }


def lake(days):
    newest = Reading.query.order_by(Reading.retrieved_at.desc())
    current = []
    for label, field, unit in (
            ("Water level", "water_level_m", " m"), ("Wind speed", "wind_speed_kmh", " km/h"),
            ("Wind direction", "wind_direction", ""), ("Weather", "weather_condition", ""),
            ("Temperature", "temperature_c", " °C"), ("Observed water", "observed_condition", "")):
        r = newest.filter(getattr(Reading, field).isnot(None)).first()
        if r:
            value = getattr(r, field)
            current.append({"label": label, "value": f"{value}{unit}",
                            "note": f"{r.source.title()}, {format_ph_time(r.retrieved_at, '%b %d %I:%M %p')}"})

    since = datetime.combine(ph_today() - timedelta(days=days - 1), datetime.min.time()) - PH_OFFSET
    daily = {}
    for r in newest.filter(Reading.retrieved_at >= since).order_by(None).order_by(Reading.retrieved_at):
        day = daily.setdefault((r.retrieved_at + PH_OFFSET).date(), {"water": [], "wind": []})
        if r.water_level_m is not None:
            day["water"].append(r.water_level_m)
        if r.wind_speed_kmh is not None:
            day["wind"].append(r.wind_speed_kmh)

    def mean(values):
        return round(sum(values) / len(values), 2) if values else None

    updates = []
    for r in newest.limit(3):
        parts = [f"{r.water_level_m} m" if r.water_level_m is not None else "",
                 f"{r.wind_speed_kmh} km/h wind" if r.wind_speed_kmh is not None else "",
                 r.weather_condition or "", r.observer_comment or ""]
        updates.append({"title": ", ".join(p for p in parts if p) or "Reading recorded",
                        "note": f"{r.location_label}. {r.source.title()}, {format_ph_time(r.retrieved_at)}"})
    return {"current": current, "updates": updates,
            "history": {"labels": [d.strftime("%b %d") for d in daily],
                        "water": [mean(v["water"]) for v in daily.values()],
                        "wind": [mean(v["wind"]) for v in daily.values()]}}


def records():
    """None for a table the account is not allowed to see."""
    out = {"passengers": None, "trips": None}
    if permission_service.can("passenger_records"):
        rows = []
        for model, stamp in ((ManifestEntry, ManifestEntry.check_in_time), (Pending, Pending.submitted_at)):
            query = model.query
            if model is Pending:  # approved ones already appear as manifest entries
                query = query.filter(Pending.status != "approved")
            for p in query.order_by(stamp.desc(), model.id.desc()).limit(LIMIT):
                when = p.check_in_time if model is ManifestEntry else _submitted(p)
                rows.append({
                    "Name": p.full_name, "Type": p.passenger_type,
                    "Status": "Confirmed" if model is ManifestEntry else p.status.title(),
                    "Recorded": _fmt(when), "sort": when.isoformat() if when else "",
                    "details": {"Age": p.age, "Contact": p.contact_number, "Address": p.address,
                                "Emergency contact": p.emergency_contact_name,
                                "Emergency number": p.emergency_contact_number,
                                "Trip departure": _fmt(p.trip.departure_time) if p.trip else ""}})
        out["passengers"] = sorted(rows, key=lambda r: r["sort"], reverse=True)[:LIMIT]
    if permission_service.can("trip_records"):
        trips = Trip.query.order_by(Trip.departure_time.desc()).filter(
            Trip.departure_time < datetime.combine(ph_today(), datetime.min.time()) + timedelta(days=1)
        ).limit(LIMIT).all()
        states = _trip_states(trips)
        out["trips"] = [{
            "Departure": _fmt(t.departure_time), "sort": t.departure_time.isoformat(),
            "Boat": t.boat.name if t.boat else "Unassigned", "Status": states[t.id],
            "Route": f"{t.route_origin} to {t.route_destination}",
            "details": {"Trip number": t.id, "Operator": t.operator_name, "Crew": t.crew_name,
                        "Capacity": t.boat.capacity if t.boat else "",
                        "Delay or cancel reason": t.cancel_reason or t.delay_reason},
            "url": url_for("admin.trip_detail", trip_id=t.id)} for t in trips]
    return out


def notices():
    query = Announcement.query.filter(Announcement.published_at.isnot(None))
    return [{"title": a.title, "type": a.type, "status": a.display_status,
             "date": format_ph_time(a.published_at, "%b %d, %Y")}
            for a in query.order_by(Announcement.published_at.desc()).limit(5)]


def activity():
    items = []
    if permission_service.can("audit_logs"):
        for log in ActivityLog.query.order_by(ActivityLog.created_at.desc()).limit(10):
            items.append({"title": log.action, "who": log.admin_name,
                          "at": log.created_at + PH_OFFSET if log.created_at else None})
    if permission_service.can("passenger_records"):
        for reg in Registration.query.order_by(Registration.created_at.desc()).limit(5):
            items.append({"title": "New passenger registration",
                          "who": reg.reference_code, "at": reg.created_at})
    items.sort(key=lambda i: i["at"] or datetime.min, reverse=True)
    return [{"title": i["title"], "who": i["who"], "at": _fmt(i["at"])} for i in items[:10]]


@dashboard_bp.route("/dashboard/data/<part>")
@login_required
def data(part):
    if session.get("role") != "Admin":
        return jsonify({"error": "Administrators only."}), 403
    try:
        if part == "summary":
            payload = summary()
        elif part == "analytics":
            payload = analytics(request.args.get("range", "30d"),
                                request.args.get("from", ""), request.args.get("to", ""))
        elif part == "lake":
            payload = lake(min(max(request.args.get("days", 30, type=int), 1), 365))
        elif part == "records":
            payload = records()
        elif part == "feed":
            payload = {"notices": notices(), "activity": activity()}
        else:
            return jsonify({"error": "Unknown section."}), 404
    except ValueError:
        return jsonify({"error": "Choose a valid date range (start before end, up to 10 years)."}), 400
    response = jsonify(payload)
    response.headers["Cache-Control"] = "no-store"
    return response