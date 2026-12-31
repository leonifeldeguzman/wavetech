from sqlalchemy import event

from app.extensions import db
from app.models.audit import _immutable
from app.utils.timezone import utc_now_naive


class ContractSignature(db.Model):
    """One permanent row per signer, per version of the trip's contract."""
    __tablename__ = "contract_signatures"
    __table_args__ = (db.UniqueConstraint("contract_id", "signer_role"),)
    id = db.Column(db.Integer, primary_key=True)
    contract_id = db.Column(db.String(40), nullable=False)
    contract_version = db.Column(db.String(20), nullable=False)
    trip_id = db.Column(db.Integer, db.ForeignKey("trips.id"), nullable=False, index=True)
    boat_id = db.Column(db.Integer, db.ForeignKey("boats.id"), nullable=False)
    signer_role = db.Column(db.String(20), nullable=False)  # Operator | CoastGuard
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    signer_name = db.Column(db.String(100), nullable=False)
    signer_account = db.Column(db.String(50), nullable=False)
    signature_image = db.Column(db.Text, nullable=False)
    agreed = db.Column(db.Boolean, nullable=False)
    signed_at = db.Column(db.DateTime, nullable=False, default=utc_now_naive)
    seal = db.Column(db.String(64), nullable=False)  # HMAC of the row


class SavedSignature(db.Model):
    __tablename__ = "saved_signatures"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), primary_key=True)
    signature_image = db.Column(db.Text, nullable=False)


event.listen(ContractSignature, "before_update", _immutable)
event.listen(ContractSignature, "before_delete", _immutable)
