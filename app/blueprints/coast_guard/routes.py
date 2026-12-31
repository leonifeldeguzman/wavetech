import calendar
from datetime import datetime, timedelta

from flask import abort, redirect, render_template, request, url_for
from sqlalchemy import func

from app.blueprints.coast_guard import coast_guard_bp
from app.blueprints.manifests.routes import _confirmed_counts_by_trip, _is_expired
from app.blueprints.passenger.routes import _build_lake_condition
from app.extensions import db
from app.models.activity_log import ActivityLog
from app.models.audit import OverrideLog
from app.models.manifest_entry import ManifestEntry
from app.models.pending_registration import PendingRegistration
from app.models.registration import Registration
from app.models.trip import Trip
from app.services import audit_service, contract_service, manifest_service, monitoring_service, scheduling_service
from app.utils.decorators import login_required
from app.utils.ph_clock import ph_now
from app.services import permission_service

SCHEDULED = ("Open", "Boarding", "Full", "Delayed")


def coast_guard_only(view):
    @login_required
    def wrapped(*args, **kwargs):
        user = audit_service.current_user()
        if request.endpoint == "coast_guard.records":
            if not permission_service.can("audit_records"):
                abort(403)
        elif not user or not (user.role == audit_service.COAST_GUARD
                              or audit_service.is_admin(user)):
            abort(403)
        return view(*args, **kwargs)
    wrapped.__name__ = view.__name__
    return wrapped


@coast_guard_bp.route("/coast-guard")
@coast_guard_only
def dashboard():
    return _page("dashboard")


@coast_guard_bp.route("/coast-guard/trips")
@coast_guard_only
def trips():
    """All trips, newest first; can be narrowed by day, month or year."""
    ref = request.args.get("ref", "").strip().upper()
    try:
        day = datetime.strptime(request.args.get("date", ""), "%Y-%m-%d").date()
    except ValueError:
        day = ph_now().date()
    view = request.args.get("view", "all")
    if view not in ("day", "month", "year", "all"):
        view = "all"
    # The month and year dropdowns send y (and m) instead of a date.
    year = request.args.get("y", type=int)
    if year and 2000 <= year <= 2100:
        month = request.args.get("m", 1, type=int)
        day = day.replace(year=year, month=month if 1 <= month <= 12 else 1, day=1)
    if view == "month":
        first = day.replace(day=1)
        end = (first + timedelta(days=32)).replace(day=1)
        prev_day, label = (first - timedelta(days=1)).replace(day=1), f"{first:%B %Y}"
    elif view == "year":
        first = day.replace(month=1, day=1)
        end = first.replace(year=first.year + 1)
        prev_day, label = first.replace(year=first.year - 1), str(first.year)
    else:
        first, end = day, day + timedelta(days=1)
        prev_day, label = day - timedelta(days=1), f"{day:%B %d, %Y}"
    if view == "all":
        label = "all dates"
    oldest, newest = db.session.query(func.min(Trip.departure_time),
                                      func.max(Trip.departure_time)).one()
    known = [day.year, ph_now().year] + [d.year for d in (oldest, newest) if d]
    q = Trip.query
    if ref:
        number = ref.removeprefix("TRIP-")
        if number.isdigit() and len(number) < 10:
            q = q.filter(Trip.id == int(number))
        else:
            q = q.filter(Trip.id.in_(db.session.query(Registration.trip_id)
                                     .filter(Registration.reference_code == ref)))
    elif view != "all":
        midnight = datetime.min.time()
        q = q.filter(Trip.departure_time >= datetime.combine(first, midnight),
                     Trip.departure_time < datetime.combine(end, midnight))
    slots = q.order_by(Trip.departure_time.desc()).all()
    return render_template(
        "coast_guard/trips.html", active_page="trips", slots=slots,
        states=_trip_states(slots), ref=ref, view=view, day=day.isoformat(),
        prev_date=prev_day.isoformat(), next_date=end.isoformat(),
        label=label, selected=day, years=range(min(known), max(known) + 1),
        months=list(enumerate(calendar.month_name))[1:],
        signing=_signing_states(slots))


def _signing_states(slots):
    """Per trip: what the Coast Guard still has to do, and their signature."""
    states, result = _trip_states(slots), {}
    for trip in slots:
        contract = contract_service.status(trip)
        if contract["coast_guard"]:
            key = "signed"
        elif states[trip.id] in ("Cancelled", "Departed", "Expired", "Unassigned"):
            key = "none"
        else:
            key = "needs" if contract["operator"] else "waiting"
        result[trip.id] = (key, contract["coast_guard"])
    return result


def _trip_states(slots):
    """The same status labels the operator's timetable shows."""
    counts = _confirmed_counts_by_trip([s.id for s in slots])
    return {s.id: "Expired" if _is_expired(s)
            else manifest_service.effective_status(s, counts[s.id]) for s in slots}


@coast_guard_bp.route("/coast-guard/records")
@coast_guard_only
def records():
    return _page("records")


def _lake_summary():
    """Same readings as the passenger page, same advisory as the operator's."""
    assessment = scheduling_service.get_assessment()
    water = monitoring_service.build_water_level_card(
        monitoring_service.get_latest_water_reading())
    lake = _build_lake_condition(
        assessment, monitoring_service.get_dss_weather_conditions(), water)
    status, label, reading = monitoring_service.get_current_safety(assessment=assessment)
    return {"items": lake["items"], "weather_source": lake["weather_source"], "status": status, "label": label, "reading": reading}


def _page(view):
    q = Trip.query
    day, status = request.args.get("date", ""), request.args.get("status", "")
    ref = request.args.get("ref", "").strip().upper()
    if day:
        try:
            start = datetime.strptime(day, "%Y-%m-%d")
            q = q.filter(Trip.departure_time >= start,
                         Trip.departure_time < start + timedelta(days=1))
        except ValueError:
            day = ""
    if status:
        q = q.filter(Trip.status == status)
    if ref:
        number = ref.removeprefix("TRIP-")
        if number.isdigit() and len(number) < 10:
            q = q.filter(Trip.id == int(number))
        else:
            q = q.filter(Trip.id.in_(db.session.query(Registration.trip_id)
                                     .filter(Registration.reference_code == ref)))
    page = q.order_by(Trip.departure_time.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=25, error_out=False)
    counts = {
        "Total trips": Trip.query.count(),
        "Scheduled": Trip.query.filter(Trip.status.in_(SCHEDULED)).count(),
        "Completed": Trip.query.filter_by(status="Departed").count(),
        "Cancelled / suspended": Trip.query.filter_by(status="Cancelled").count(),
    }
    logs = (ActivityLog.query.filter(~ActivityLog.action.ilike("%login%"),
                                     ~ActivityLog.action.ilike("%logout%"),
                                     ~ActivityLog.action.ilike("%password%"))
            .order_by(ActivityLog.created_at.desc()).limit(20).all())
    return render_template(
        f"coast_guard/{view}.html", active_page=view, page=page, counts=counts,
        day=day, status=status, ref=ref, logs=logs,
        statuses=sorted({s for (s,) in db.session.query(Trip.status).distinct()}),
        lake=_lake_summary() if view == "dashboard" else None,
        rec=audit_service.recommendation(),
        signatures=contract_service.signature_records(),
        pending_sign=contract_service.pending_coast_guard() if view == "dashboard" else [],
        overrides=OverrideLog.query.order_by(OverrideLog.id.desc()).limit(50).all())


@coast_guard_bp.route("/coast-guard/trips/<int:trip_id>")
@coast_guard_only
def trip_detail(trip_id):
    trip = Trip.query.get_or_404(trip_id)
    return render_template(
        "coast_guard/trip.html", trip=trip, state=_trip_states([trip])[trip.id],
        pending=PendingRegistration.query.filter_by(trip_id=trip_id, status="pending")
        .order_by(PendingRegistration.submitted_at).all(),
        active_page="trips",
        passengers=ManifestEntry.query.filter_by(trip_id=trip_id)
        .order_by(ManifestEntry.check_in_time).all(),
        signatures=contract_service.signature_records(trip_id),
        overrides=OverrideLog.query.filter_by(trip_id=trip_id).all())