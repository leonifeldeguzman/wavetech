from sqlalchemy import event

from app.extensions import db
from app.utils.timezone import utc_now_naive


class DepartureSignature(db.Model):
    """One permanent signed confirmation per departed trip."""
    __tablename__ = "departure_signatures"
    id = db.Column(db.Integer, primary_key=True)
    trip_id = db.Column(db.Integer, db.ForeignKey("trips.id"), nullable=False, unique=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    signer_name = db.Column(db.String(100), nullable=False)
    signer_account = db.Column(db.String(50), nullable=False)
    signer_role = db.Column(db.String(20), nullable=False)
    signature_image = db.Column(db.Text, nullable=False)  # PNG data URL
    departed_at = db.Column(db.DateTime, nullable=True)
    signed_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)


class OverrideLog(db.Model):
    __tablename__ = "override_logs"
    id = db.Column(db.Integer, primary_key=True)
    trip_id = db.Column(db.Integer, db.ForeignKey("trips.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    user_name = db.Column(db.String(100), nullable=False)
    user_account = db.Column(db.String(50), nullable=False)
    user_role = db.Column(db.String(20), nullable=False)
    recommendation = db.Column(db.String(20), nullable=False)  # system generated
    decision = db.Column(db.String(40), nullable=False)  # human
    reason = db.Column(db.String(500), nullable=False)
    conditions = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)

    @property
    def reference(self):
        return f"OVR-{self.id:06d}"


def _immutable(*_):
    raise ValueError("Audit records are permanent and cannot be changed.")


for _model in (DepartureSignature, OverrideLog):
    event.listen(_model, "before_update", _immutable)
    event.listen(_model, "before_delete", _immutable)
