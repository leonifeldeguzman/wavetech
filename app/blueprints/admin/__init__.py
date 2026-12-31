import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import Response, Blueprint, abort, flash, redirect, render_template, request, session, url_for

from app.extensions import db
from app.models.activity_log import ActivityLog
from app.models.user import User
from app.services import activity_log_service, audit_service, permission_service
from app.utils.security import hash_password
from app.utils.timezone import format_ph_time, ph_to_naive_utc

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")
from app.services import profile_picture_service

ROLES = ("Admin", "Operator", "CoastGuard")
# Pages not listed here (User Management) are for Administrators only.
PAGE_KEYS = {"admin.audit_logs": "audit_logs", "admin.passengers": "passenger_records",
             "admin.trips": "trip_records", "admin.trip_detail": "trip_records"}


ERROR_FIELDS = {
    "That login ID is already used.": "admin_id",
    "Enter a username.": "admin_id",
    "Enter the full name.": "full_name",
    "Choose a valid role.": "role",
    "That email is already used.": "email",
    "Enter a valid email address.": "email",
    "Password must be at least 8 characters.": "password",
    "You cannot remove or deactivate the last active Administrator.": "is_active",
}


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("auth.login"))
        key = PAGE_KEYS.get(request.endpoint)
        allowed = (permission_service.can(key) if key
                   else audit_service.is_admin(audit_service.current_user()))
        if not allowed:
            abort(403)
        session.setdefault("admin_csrf", secrets.token_hex(16))
        if request.method == "POST" and request.form.get("csrf") != session["admin_csrf"]:
            abort(400)
        return f(*args, **kwargs)
    return wrapper


def _log(action, details):
    activity_log_service.log_action(
        user_id=session["user_id"], admin_name=session.get("full_name", "Unknown"),
        action=action, details=details)


def _save(user):
    """Create (user is None) or update an account. Returns an error or None."""
    f = request.form
    name = f.get("full_name", "").strip()
    email = f.get("email", "").strip().lower() or None
    phone = f.get("phone", "").strip() or None
    role = f.get("role")
    password = f.get("password", "")
    login_id = user.admin_id if user else f.get("admin_id", "").strip()
    active = f.get("is_active", "1") == "1"
    if not login_id or not name or role not in ROLES:
        return ("Enter a username." if not login_id else
                "Enter the full name." if not name else "Choose a valid role.")
    if len(login_id) > 50 or len(name) > 100 or len(phone or "") > 30 or len(email or "") > 120:
        return "One of the fields is too long."
    if email and "@" not in email:
        return "Enter a valid email address."
    if (not user or password) and len(password) < 8:
        return "Password must be at least 8 characters."
    if not user and User.query.filter_by(admin_id=login_id).first():
        return "That login ID is already used."
    if email and User.query.filter(User.email == email, User.id != (user.id if user else 0)).first():
        return "That email is already used."
    if user and user.role == "Admin" and user.is_active and (role != "Admin" or not active):
        # Row lock stops two requests from removing the last two Admins at once.
        admins = User.query.filter_by(role="Admin", is_active=True).with_for_update().all()
        if len(admins) <= 1:
            return "You cannot remove or deactivate the last active Administrator."
    if user and user.id == session["user_id"] and (role != user.role or not active):
        return "You cannot change your own role or status."
    upload = request.files.get("photo")
    picture = None
    if upload and upload.filename:
        try:
            picture = profile_picture_service.read_and_validate(upload)
        except profile_picture_service.ProfilePictureError as exc:
            return str(exc)
    new = user is None
    if new:
        user = User(admin_id=login_id)
        db.session.add(user)
    values = dict(full_name=name, email=email, phone=phone, role=role, is_active=active)
    changes = [] if new else [f"{k}: {getattr(user, k)!r} -> {v!r}"
                              for k, v in values.items() if getattr(user, k) != v]
    # A role change goes back to that role's defaults.
    if not new and f.get("has_permissions"):
        chosen = None
        if role == user.role:
            chosen = [k for k in permission_service.grantable(role) if k in f.getlist("perm")]
        before = {k for k in permission_service.PERMISSIONS if permission_service.has(user, k)}
        user.permissions = chosen
    else:
        before = None
        if not new and role != user.role:
            user.permissions = None
    for k, v in values.items():
        setattr(user, k, v)
    if password:
        user.password_hash = hash_password(password)
        if not new:
            changes.append("password reset")
    if before is not None:
        after = {k for k in permission_service.PERMISSIONS if permission_service.has(user, k)}
        changes += [f"access added: {k}" for k in sorted(after - before)]
        changes += [f"access removed: {k}" for k in sorted(before - after)]
    if picture:
        db.session.flush()
        profile_picture_service.save_picture(user.id, *picture)
        changes.append("profile picture changed")
    elif not new and f.get("remove_photo") and profile_picture_service.delete_picture(user.id):
        changes.append("profile picture removed")
    db.session.commit()
    if new:
        _log("Account created", f"{login_id} ({role})")
    elif changes:
        _log("Account updated", f"{login_id}: " + "; ".join(changes))


@admin_bp.route("/users", methods=["GET", "POST"])
@admin_bp.route("/users/<int:user_id>", methods=["GET", "POST"])
@admin_required
def users(user_id=None):
    edit = db.get_or_404(User, user_id) if user_id else None
    error = None
    if request.method == "POST":
        error = _save(edit)
        if not error:
            flash("Account saved.")
            return redirect(url_for("admin.users"))
    q = request.args.get("q", "").strip()
    role = request.args.get("role", "")
    status = request.args.get("status", "")
    query = User.query
    if q:
        query = query.filter(db.or_(*[c.ilike(f"%{q}%") for c in
                                      (User.full_name, User.admin_id, User.email, User.phone)]))
    if role in ROLES:
        query = query.filter_by(role=role)
    if status in ("active", "inactive"):
        query = query.filter_by(is_active=status == "active")
    page = query.order_by(User.full_name, User.id).paginate(
        page=request.args.get("page", 1, type=int), per_page=10, error_out=False)
    last = dict(db.session.query(ActivityLog.user_id, db.func.max(ActivityLog.created_at))
                .filter(ActivityLog.user_id.in_([u.id for u in page.items] + ([edit.id] if edit else [])),
                        ActivityLog.action != activity_log_service.ACTION_ADMIN_LOGIN_FAILED,
                        ActivityLog.action != activity_log_service.ACTION_ADMIN_LOGIN_LOCKED)
                .group_by(ActivityLog.user_id).all())
    ids = [u.id for u in page.items] + ([edit.id] if edit else [])
    photos = {i: profile_picture_service.get_picture_version(i) for i in ids}
    return render_template("admin/users.html", photos=photos, page=page, last=last, total=User.query.count(),
                           edit=edit, error=error, error_field=ERROR_FIELDS.get(error),
                           roles=ROLES, perms=permission_service, q=q, role=role,
                           status=status, ph=format_ph_time, active_page="users")


@admin_bp.route("/users/<int:user_id>/photo")
@admin_required
def user_photo(user_id):
    picture = profile_picture_service.get_picture(user_id)
    if picture is None:
        abort(404)
    return Response(picture.image_data, mimetype=picture.content_type,
                    headers={"X-Content-Type-Options": "nosniff",
                             "Cache-Control": "private, max-age=86400"})


@admin_bp.route("/users/bulk", methods=["POST"])
@admin_required
def bulk_users():
    activate = request.form.get("action") == "activate"
    ids = set(request.form.getlist("ids", type=int))
    ids.discard(session["user_id"])  # never your own account
    chosen = [u for u in User.query.filter(User.id.in_(ids)) if u.is_active != activate]
    admins = User.query.filter_by(role="Admin", is_active=True).with_for_update().all()
    if not activate and admins and all(a in chosen for a in admins):
        flash("At least one Administrator must stay active.")
        return redirect(url_for("admin.users"))
    for u in chosen:
        u.is_active = activate
    db.session.commit()
    for u in chosen:
        _log("Account activated" if activate else "Account deactivated", u.admin_id)
    flash(f"{len(chosen)} account(s) {'activated' if activate else 'deactivated'}.")
    return redirect(url_for("admin.users"))


@admin_bp.route("/audit-logs")
@admin_required
def audit_logs():
    args = request.args
    query = ActivityLog.query
    if args.get("user"):
        query = query.filter(ActivityLog.admin_name.ilike(f"%{args['user']}%"))
    if args.get("action"):
        query = query.filter_by(action=args["action"])
    try:
        day = datetime.strptime(args.get("date", ""), "%Y-%m-%d")
        query = query.filter(ActivityLog.created_at >= ph_to_naive_utc(day),
                             ActivityLog.created_at < ph_to_naive_utc(day + timedelta(days=1)))
    except ValueError:
        pass
    page = query.order_by(ActivityLog.id.desc()).paginate(
        page=args.get("page", 1, type=int), per_page=50, error_out=False)
    actions = [a for (a,) in db.session.query(ActivityLog.action).distinct().order_by(ActivityLog.action)]
    return render_template("admin/audit.html", page=page, actions=actions, args=args,
                           ph=format_ph_time, active_page="audit")


from . import policy, records  # noqa: E402,F401