import secrets

from flask import Blueprint, abort, jsonify, request, session
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.contract import ContractSignature, SavedSignature
from app.models.trip import Trip
from app.services import activity_log_service, audit_service, contract_service as cs
from app.services import trip_state_service
from app.utils.decorators import login_required
from app.utils.timezone import utc_now_naive

contracts_bp = Blueprint("contracts", __name__)


def csrf_token():
    return session.setdefault("contract_csrf", secrets.token_hex(16))


def _signer():
    user = audit_service.current_user()
    if not user or not user.is_active or user.role not in (cs.OPERATOR, cs.COAST_GUARD):
        abort(403)
    if request.method != "GET" and not secrets.compare_digest(
            request.headers.get("X-CSRF", ""), csrf_token()):
        abort(403)
    return user


def _log(user, action, details):
    activity_log_service.log_action(
        user_id=user.id, admin_name=user.full_name, action=action, details=details)


@contracts_bp.route("/contracts/<int:trip_id>/sign", methods=["POST"])
@login_required
def sign(trip_id):
    user = _signer()
    trip = Trip.query.filter_by(id=trip_id).with_for_update().first_or_404()
    data = request.get_json(silent=True) or {}
    state = cs.status(trip)

    def reject(message, code=400):
        db.session.rollback()
        _log(user, "Contract signing rejected", f"{state['id']}: {message}")
        return jsonify(error=message), code

    if trip.status == "Cancelled" or trip_state_service.is_read_only(trip):
        return reject("This trip is closed and can no longer be signed.", 409)
    if not trip.boat_id or not trip.operator_name:
        return reject("Assign the boat and operator before signing.", 409)
    if data.get("contract_id") != state["id"]:
        return reject("Trip details changed. Reload and review the contract again.", 409)
    if user.role == cs.COAST_GUARD and not state["operator"]:
        return reject("The Boat Operator must sign first.", 409)
    if data.get("agreed") is not True:
        return reject("Please confirm that you agree to all terms before signing.")
    if not cs.valid_image(data.get("signature")):
        return reject("Draw your signature before signing.")

    row = ContractSignature(
        contract_id=state["id"], contract_version=cs.VERSION, trip_id=trip.id,
        boat_id=trip.boat_id, signer_role=user.role, user_id=user.id,
        signer_name=user.full_name, signer_account=user.admin_id,
        signature_image=data["signature"], agreed=True,
        signed_at=utc_now_naive().replace(microsecond=0))
    row.seal = cs.seal(row)
    db.session.add(row)
    try:
        db.session.commit()
    except IntegrityError:
        return reject("This contract already has a signature for your role.", 409)
    _log(user, "Contract signed", f"{state['id']} signed as {user.role}. "
         + activity_log_service.describe_trip(trip))
    return jsonify(ok=True)


@contracts_bp.route("/contracts/saved-signature", methods=["GET", "POST", "DELETE"])
@login_required
def saved_signature():
    user = _signer()
    row = db.session.get(SavedSignature, user.id)
    if request.method == "GET":
        return jsonify(signature=row.signature_image if row else None)
    if request.method == "DELETE":
        if row:
            db.session.delete(row)
    else:
        image = (request.get_json(silent=True) or {}).get("signature")
        if not cs.valid_image(image):
            return jsonify(error="Draw your signature before saving."), 400
        if row:
            row.signature_image = image
        else:
            db.session.add(SavedSignature(user_id=user.id, signature_image=image))
    db.session.commit()
    _log(user, "Saved signature " + ("removed" if request.method == "DELETE" else "updated"), "")
    return jsonify(ok=True)
