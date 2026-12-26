from app.extensions import db
from app.utils.ph_clock import ph_now


class ManifestEntry(db.Model):
    __tablename__ = "manifest_entries"

    id = db.Column(db.Integer, primary_key=True)

    trip_id = db.Column(
        db.Integer,
        db.ForeignKey("trips.id"),
        nullable=False
    )

    full_name = db.Column(db.String(100), nullable=False)
    age = db.Column(db.Integer, nullable=False)
    address = db.Column(db.String(255), nullable=True)
    contact_number = db.Column(db.String(20), nullable=True)
    emergency_contact_name = db.Column(db.String(100), nullable=True)
    emergency_contact_number = db.Column(db.String(20), nullable=True)

    passenger_type = db.Column(
        db.String(20),
        nullable=False,
        default="Regular"
    )

    check_in_time = db.Column(
        db.DateTime,
        default=ph_now,
        server_default=db.func.now()
    )

    source = db.Column(
        db.String(10),
        nullable=False,
        default="walkin"
    )

    # Set only for entries created by approving an online registration, so
    # the manifest can show when that registration was approved. NULL for
    # walk-ins and for entries approved before this column existed.
    registration_id = db.Column(
        db.Integer,
        db.ForeignKey("registrations.id"),
        nullable=True,
        index=True
    )

    trip = db.relationship(
        "Trip",
        backref="manifest_entries"
    )

    registration = db.relationship("Registration")

    def __repr__(self):
        return f"<ManifestEntry {self.full_name}>"