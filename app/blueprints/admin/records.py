"""Read-only passenger and trip records for Admins."""
from datetime import datetime, timedelta
from io import BytesIO

from flask import render_template, request, send_file
from openpyxl import Workbook

from app.blueprints.manifests.routes import _confirmed_counts_by_trip, _is_expired
from app.extensions import db
from app.services import contract_service
from app.models.manifest_entry import ManifestEntry
from app.models.pending_registration import PendingRegistration
from app.models.trip import Trip
from app.services import manifest_service
from app.utils.timezone import format_ph_time

from . import admin_bp, admin_required


def _dates(query, column):
    for key, op, shift in (("from", column.__ge__, 0), ("to", column.__lt__, 1)):
        try:
            day = datetime.strptime(request.args.get(key, ""), "%Y-%m-%d")
        except ValueError:
            continue
        query = query.filter(op(day + timedelta(days=shift)))
    return query


def _text(value, fmt="%b %d, %Y %I:%M %p"):
    return value.strftime(fmt) if value else ""


def _trip_states(trips):
    """The same status labels the operator's timetable shows."""
    counts = _confirmed_counts_by_trip([t.id for t in trips])
    return {t.id: "Expired" if _is_expired(t)
            else manifest_service.effective_status(t, counts[t.id]) for t in trips}


def _export(name, headers, rows):
    book = Workbook()
    sheet = book.active
    for line in [headers, *rows]:
        sheet.append(line)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"  # typed names are never run as formulas
    stream = BytesIO()
    book.save(stream)
    stream.seek(0)
    return send_file(stream, as_attachment=True, download_name=f"{name}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@admin_bp.route("/passengers")
@admin_required
def passengers():
    args = request.args
    checked_in = args.get("view") == "manifest"
    model = ManifestEntry if checked_in else PendingRegistration
    stamp = model.check_in_time if checked_in else model.submitted_at
    query = model.query.outerjoin(Trip, model.trip_id == Trip.id)
    if args.get("q"):
        query = query.filter(model.full_name.ilike(f"%{args['q']}%"))
    if args.get("type"):
        query = query.filter(model.passenger_type == args["type"])
    if args.get("status") and not checked_in:
        query = query.filter(model.status == args["status"])
    query = _dates(query, stamp).order_by(stamp.desc())

    headers = ["Name", "Age", "Type", "Contact", "Address",
               "Checked in" if checked_in else "Submitted",
               "Source" if checked_in else "Status", "Trip departure", "Route", "Boat"]

    def row(p):
        t = p.trip
        return [p.full_name, p.age, p.passenger_type, p.contact_number or "", p.address or "",
                _text(p.check_in_time if checked_in else p.submitted_at),
                p.source if checked_in else p.status,
                _text(t.departure_time) if t else "",
                f"{t.route_origin} to {t.route_destination}" if t else "",
                t.boat.name if t and t.boat else ""]

    if args.get("export"):
        return _export("passenger_records", headers, [row(p) for p in query])
    page = query.paginate(page=args.get("page", 1, type=int), per_page=50, error_out=False)
    distinct = lambda col: sorted(v for (v,) in db.session.query(col).distinct() if v)
    selects = [("view", "Pre-registrations", [("manifest", "Checked-in and walk-in")]),
               ("type", "All types", [(v, v) for v in distinct(model.passenger_type)])]
    if not checked_in:
        selects.append(("status", "All statuses", [(v, v.title()) for v in distinct(model.status)]))
    return render_template("admin/records.html", title="Passenger Records", headers=headers,
                           rows=[(row(p), None) for p in page.items], page=page, selects=selects,
                           search="Passenger name", active_page="passengers")


@admin_bp.route("/trips")
@admin_required
def trips():
    args = request.args
    query = Trip.query
    if args.get("q"):
        like = f"%{args['q']}%"
        query = query.filter(db.or_(Trip.route_origin.ilike(like), Trip.route_destination.ilike(like),
                                    Trip.operator_name.ilike(like), Trip.crew_name.ilike(like)))
    query = _dates(query, Trip.departure_time)
    states = _trip_states(query.all())
    if args.get("status"):
        query = query.filter(Trip.id.in_([i for i, s in states.items() if s == args["status"]]))
    query = query.order_by(Trip.departure_time.desc())

    headers = ["Departure", "Route", "Boat", "Status", "Passengers", "Capacity",
               "Operator", "Operator signed", "Coast Guard signed", "Delay or cancel reason"]

    def row(t):
        signed = contract_service.status(t)
        names = [s.signer_name if s else "" for s in (signed["operator"], signed["coast_guard"])]
        return [_text(t.departure_time), f"{t.route_origin} to {t.route_destination}",
                t.boat.name if t.boat else "", states[t.id],
                ManifestEntry.query.filter_by(trip_id=t.id).count(),
                t.boat.capacity if t.boat else "", t.operator_name or "",
                *names,
                t.cancel_reason or t.delay_reason or ""]

    if args.get("export"):
        return _export("trip_records", headers, [row(t) for t in query])
    page = query.paginate(page=args.get("page", 1, type=int), per_page=50, error_out=False)
    statuses = sorted(set(_trip_states(Trip.query.all()).values()))
    return render_template("admin/records.html", title="Trip Records", headers=headers,
                           rows=[(row(t), t.id) for t in page.items], page=page,
                           selects=[("status", "All statuses", [(v, v) for v in statuses])],
                           search="Route, operator or crew", active_page="trips")


@admin_bp.route("/trips/<int:trip_id>")
@admin_required
def trip_detail(trip_id):
    trip = db.get_or_404(Trip, trip_id)
    return render_template(
        "admin/trip.html", trip=trip, state=_trip_states([trip])[trip.id], ph=format_ph_time, active_page="trips",
        entries=ManifestEntry.query.filter_by(trip_id=trip.id).order_by(ManifestEntry.full_name).all(),
        signatures=contract_service.signature_records(trip.id),
        contract_id=contract_service.contract_id(trip))