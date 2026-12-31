"""Dual-signature departure contract. The only source of signing status."""
import base64
import hashlib
import hmac
import io

from flask import current_app
from PIL import Image

from app.models.audit import DepartureSignature
from app.models.contract import ContractSignature
from app.models.trip import Trip
from app.services import trip_state_service

VERSION = "1.0"
OPERATOR, COAST_GUARD = "Operator", "CoastGuard"
# PLACEHOLDER WORDING: replace with the approved contract, then raise VERSION.
TERMS = (
    "The passenger manifest for this trip is complete and accurate.",
    "The boat is seaworthy, carries the required safety equipment and will not exceed its capacity.",
    "The boat will depart only if conditions allow and will follow Coast Guard instructions.",
)
CLEARED = ("Both parties have successfully signed the contract. "
           "The boat is cleared for departure.")
RESTRICTED = ("Boat departure is currently restricted. Both the Boat Operator "
              "and Coast Guard must sign the contract before departure.")


def contract_id(trip):
    """Changes when the signed trip details change, so old signatures stop counting."""
    parts = (VERSION, TERMS, trip.id, trip.boat_id, trip.operator_name,
             trip.crew_name, trip.departure_time, trip.new_departure_time,
             trip.route_origin, trip.route_destination)
    digest = hashlib.sha256(repr(parts).encode()).hexdigest()[:12]
    return f"CTR-{trip.id:06d}-{digest}"


def seal(row):
    text = repr((row.contract_id, row.contract_version, row.trip_id, row.boat_id,
                 row.signer_role, row.user_id, row.signer_name, row.signer_account,
                 row.signature_image, row.agreed,
                 row.signed_at.replace(microsecond=0)))
    key = current_app.config["SECRET_KEY"].encode()
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def status(trip):
    rows = ContractSignature.query.filter_by(contract_id=contract_id(trip)).all()
    found = {r.signer_role: r for r in rows
             if r.agreed and hmac.compare_digest(r.seal, seal(r))}
    missing = [label for role, label in
               ((OPERATOR, "Boat Operator"), (COAST_GUARD, "Coast Guard"))
               if role not in found]
    return {"id": contract_id(trip), "operator": found.get(OPERATOR),
            "coast_guard": found.get(COAST_GUARD), "missing": missing,
            "cleared": not missing,
            "message": CLEARED if not missing else RESTRICTED}


def valid_image(data):
    """A reasonably sized PNG data URL with something actually drawn on it."""
    prefix = "data:image/png;base64,"
    if not isinstance(data, str) or not data.startswith(prefix) or len(data) > 300_000:
        return False
    try:
        img = Image.open(io.BytesIO(base64.b64decode(data[len(prefix):], validate=True)))
        if img.format != "PNG" or img.width > 2000 or img.height > 1000:
            return False
        alpha = img.convert("RGBA").getchannel("A")
        return sum(alpha.histogram()[1:]) > 100
    except Exception:
        return False


def signature_records(trip_id=None, limit=50):
    """Contract signatures plus older departure confirmations, newest first."""
    rows = []
    for model in (ContractSignature, DepartureSignature):
        query = model.query
        if trip_id:
            query = query.filter_by(trip_id=trip_id)
        rows += query.order_by(model.signed_at.desc()).limit(limit).all()
    return sorted(rows, key=lambda r: r.signed_at, reverse=True)[:limit]


def pending_coast_guard():
    """Open trips still missing the Coast Guard signature, ready ones first."""
    trips = (Trip.query.filter(Trip.status.in_(trip_state_service.LIVE_STATUSES),
                               Trip.boat_id.isnot(None),
                               Trip.operator_name.isnot(None))
             .order_by(Trip.departure_time).all())
    pending = []
    for trip in trips:
        if trip_state_service.is_read_only(trip):
            continue
        state = status(trip)
        if not state["coast_guard"]:
            pending.append((trip, state["operator"] is not None))
    return sorted(pending, key=lambda item: not item[1])