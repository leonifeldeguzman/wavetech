"""Per-account access. users.permissions is NULL until an Admin customizes it."""
from flask import session

from app.services import audit_service

# key: (label, roles that have it by default)
PERMISSIONS = {
    "manifests": ("Manage trips and manifests", ("Operator",)),
    "readings": ("Add lake and weather readings", ("Operator",)),
    "announcements": ("Manage notices", ("Admin", "Operator")),
    "audit_records": ("View departure audit records", ("Admin", "CoastGuard")),
    "audit_logs": ("View audit logs", ("Admin",)),
    "passenger_records": ("View passenger records", ("Admin",)),
    "trip_records": ("View trip records", ("Admin",)),
    "thresholds": ("Change safety thresholds and observation rules", ("Admin",)),
    "system_settings": ("Change refresh interval and session timeout", ("Admin",)),
}
# The Admin decides every box. User Management is not in this list: it is always
# open to Administrators, so access can never be locked out for good.
# MARK is saved with lists made since these boxes became editable. Older Admin
# lists never stored FORMERLY_LOCKED, so Admins keep those until re-saved.
MARK = "all_editable"
FORMERLY_LOCKED = {"audit_logs", "passenger_records", "trip_records", "thresholds", "system_settings"}


def grantable(role):
    return [*PERMISSIONS, MARK]


def has(user, key, role=None):
    role = user.role if user else role
    custom = user.permissions if user else None
    if custom is None:
        return role in PERMISSIONS[key][1]
    if role == "Admin" and key in FORMERLY_LOCKED and MARK not in custom:
        return True
    return key in custom


def can(key):
    return has(audit_service.current_user(), key, session.get("role"))