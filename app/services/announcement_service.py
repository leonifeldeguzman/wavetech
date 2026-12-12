"""Notice Management (Safety Alert / Delay / Cancellation / General Notice)
— business logic.

User-facing terminology is "Notice"; module, model and table names keep
their original "announcement" names to avoid a risky rename migration.

This is the single place Announcement rows are created/validated/updated,
mirroring how app/services/settings_service.py centralizes Admin Settings
and app/services/activity_log_service.py centralizes audit logging.

Automatic scheduled publishing (task requirement 9): `publish_due_
announcements()` is the single source of truth for "which Scheduled
announcements are due" and for actually publishing them. It is invoked
from two places, both safe to call repeatedly (idempotent, cheap query):

  1. A background scheduler thread (`start_background_scheduler`, below),
     started once from app/__init__.py, that calls it on a fixed interval
     (Config.ANNOUNCEMENT_SCHEDULER_INTERVAL_SECONDS) for as long as the
     process is running. This is what makes a Scheduled announcement go
     live at its scheduled time even if nobody has any WaveTech page open
     — no admin/operator page load or refresh is required.
  2. The admin Announcement Management page and the passenger-facing
     announcements page (see app/blueprints/announcements/routes.py),
     kept as a fallback so an announcement is never more than one page
     load stale even in the (very short) window before the background
     scheduler's next tick.

This project has no Celery/Redis/cron; the background scheduler is a
single daemon thread using only the standard library (`threading`), which
is enough for WaveTech's current single-process deployment.
"""




import threading
from datetime import datetime, time as dt_time, timedelta, timezone
from app.utils.ph_clock import ph_today

from flask import current_app
from sqlalchemy import update

from app.extensions import db
from app.models.announcement import Announcement
from app.models.pending_registration import PendingRegistration
from app.models.trip import Trip
from app.services import unisms_service
from app.services.activity_log_service import log_action
from app.utils.timezone import utc_now_naive, PH_TZ

VALID_TYPES = set(Announcement.ALL_TYPES)
VALID_STATUSES = {Announcement.STATUS_ACTIVE, Announcement.STATUS_INACTIVE}

SCHEDULE_DATETIME_FORMAT = "%Y-%m-%dT%H:%M"  # matches <input type="datetime-local">

TITLE_MAX_LENGTH = 200

DEFAULT_SCHEDULER_INTERVAL_SECONDS = 30

ACTION_ANNOUNCEMENT_SMS_SENT = "Notice SMS Sent"

# Sentinel: "the caller did not submit an expiry field at all" (as opposed
# to submitting an empty one, which means "no expiry").
UNSET = object()


class AnnouncementValidationError(ValueError):
    """Raised when create/update input fails validation."""


# ---------------------------------------------------------------------------
# Field validation helpers
# ---------------------------------------------------------------------------

def _clean_title(raw) -> str:
    title = (raw or "").strip()
    if not title:
        raise AnnouncementValidationError("Notice title is required.")
    if len(title) > TITLE_MAX_LENGTH:
        raise AnnouncementValidationError(
            f"Title must be {TITLE_MAX_LENGTH} characters or fewer."
        )
    return title


def _clean_content(raw) -> str:
    content = (raw or "").strip()
    if not content:
        raise AnnouncementValidationError("Notice message is required.")
    return content


def _clean_type(raw) -> str:
    value = (raw or "").strip()
    if value == Announcement.LEGACY_TYPE_ANNOUNCEMENT:
        value = Announcement.TYPE_GENERAL
    if value not in VALID_TYPES:
        raise AnnouncementValidationError(
            "Notice type must be one of: "
            + ", ".join(Announcement.ALL_TYPES)
            + "."
        )
    return value


def _parse_schedule_datetime(raw) -> datetime:
    raw = (raw or "").strip()

    if not raw:
        raise AnnouncementValidationError(
            "A scheduled date/time is required."
        )

    try:
        # datetime-local input is entered in Philippine Time.
        ph_datetime = datetime.strptime(
            raw,
            SCHEDULE_DATETIME_FORMAT
        )
    except ValueError:
        raise AnnouncementValidationError(
            "Scheduled date/time is invalid."
        )

    # Treat the admin's input as Asia/Manila time.
    ph_datetime = ph_datetime.replace(tzinfo=PH_TZ)

    # Convert PHT → UTC, then remove tzinfo for DB storage.
    scheduled_at = (
        ph_datetime
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )

    if scheduled_at <= utc_now_naive():
        raise AnnouncementValidationError(
            "Scheduled date/time must be in the future."
        )

    return scheduled_at


def _parse_expiry_datetime(raw, *, after: datetime | None = None) -> datetime | None:
    """Parse the optional Expiry Date & Time field.

    Returns None when the field is blank (no expiry). Otherwise returns a
    naive UTC datetime. The admin enters Philippine Time, same convention
    as the schedule field. Raises AnnouncementValidationError if the value
    is malformed, already in the past, or not after `after` (the scheduled
    publish time, when there is one).
    """
    raw = (raw or "").strip()
    if not raw:
        return None

    try:
        ph_datetime = datetime.strptime(raw, SCHEDULE_DATETIME_FORMAT)
    except ValueError:
        raise AnnouncementValidationError("Expiry date/time is invalid.")

    expires_at = (
        ph_datetime.replace(tzinfo=PH_TZ)
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )

    if expires_at <= utc_now_naive():
        raise AnnouncementValidationError(
            "Expiry date/time must be in the future."
        )

    if after is not None and expires_at <= after:
        raise AnnouncementValidationError(
            "Expiry date/time must be after the scheduled publish time."
        )

    return expires_at


def _is_expired_now(announcement: Announcement) -> bool:
    return (
        announcement.expires_at is not None
        and announcement.expires_at <= utc_now_naive()
    )


# ---------------------------------------------------------------------------
# Automatic scheduled publishing
# ---------------------------------------------------------------------------

def publish_due_announcements() -> int:
    """Activate any Scheduled announcement whose time has arrived.

    Safe to call on every request that touches announcements — it's a
    cheap, idempotent query. Returns the number of announcements that were
    just published, mostly useful for tests.

    This is the ONLY place that performs the actual publish (status ->
    Active, published_at -> now) — both the background scheduler and the
    route-level fallback calls below invoke this same function rather than
    duplicating its query/update logic.
    """
    now = utc_now_naive()
    due = Announcement.query.filter(
        Announcement.status == Announcement.STATUS_INACTIVE,
        Announcement.scheduled_at.isnot(None),
        Announcement.scheduled_at <= now,
        Announcement.published_at.is_(None),
    ).all()

    for announcement in due:
        announcement.status = Announcement.STATUS_ACTIVE
        announcement.published_at = now

    if due:
        due_ids = [a.id for a in due]
        db.session.commit()
        for announcement in due:
            # A notice whose expiry already passed (e.g. the server was
            # down past both times) is published for the record but never
            # texted out: it is Expired the moment it goes live.
            if not _is_expired_now(announcement):
                dispatch_announcement_sms(announcement.id)

    return len(due)


# ---------------------------------------------------------------------------
# Background scheduler
#
# A single daemon thread per process that calls publish_due_announcements()
# on a fixed interval, so Scheduled announcements go live automatically —
# no admin/operator needs to open or refresh any page. Started once from
# app/__init__.py; module-level state below guards against a second
# instance ever running in the same process (e.g. if start_background_
# scheduler were accidentally called twice, or the Flask debug reloader's
# watcher process also imports this module).
# ---------------------------------------------------------------------------

_scheduler_thread: threading.Thread | None = None
_scheduler_stop_event: threading.Event | None = None
_scheduler_lock = threading.Lock()


def start_background_scheduler(app, interval_seconds: int | None = None) -> bool:
    """Start the background scheduler thread for `app`, if it isn't
    already running in this process.

    Returns True if a new thread was started, False if one was already
    running (in which case this call is a safe no-op — it never creates a
    second, conflicting scheduler instance).
    """
    global _scheduler_thread, _scheduler_stop_event

    if interval_seconds is None:
        interval_seconds = app.config.get(
            "ANNOUNCEMENT_SCHEDULER_INTERVAL_SECONDS",
            DEFAULT_SCHEDULER_INTERVAL_SECONDS,
        )

    with _scheduler_lock:
        if _scheduler_thread is not None and _scheduler_thread.is_alive():
            return False

        stop_event = threading.Event()

        def _run():
            # stop_event.wait(...) doubles as our sleep: it returns True
            # (and the loop exits) the moment stop_event is set, or False
            # after interval_seconds with nothing having happened.
            while not stop_event.wait(interval_seconds):
                try:
                    with app.app_context():
                        publish_due_announcements()
                except Exception:
                    app.logger.exception(
                        "Background announcement publishing failed"
                    )

        thread = threading.Thread(
            target=_run,
            name="announcement-scheduler",
            daemon=True,
        )
        _scheduler_thread = thread
        _scheduler_stop_event = stop_event
        thread.start()
        return True


def stop_background_scheduler(timeout: float = 2) -> None:
    """Stop the background scheduler thread, if one is running.

    The thread is a daemon thread, so it would never block process exit
    even if this is never called — this exists mainly so tests can start
    a scheduler against a short-lived test app without leaking a thread
    (and its now-invalid app context) into later tests.
    """
    global _scheduler_thread, _scheduler_stop_event

    with _scheduler_lock:
        if _scheduler_stop_event is not None:
            _scheduler_stop_event.set()
        thread, _scheduler_thread = _scheduler_thread, None
        _scheduler_stop_event = None

    if thread is not None:
        thread.join(timeout=timeout)
# ---------------------------------------------------------------------------
# SMS broadcast (Phase 6C)
#
# Every publish texts all APPROVED passengers on live trips, regardless of
# announcement.trip_id (which is now only an optional display tag).
# ---------------------------------------------------------------------------

BROADCAST_TRIP_STATUSES = ("Open", "Boarding", "Full", "Delayed")
SMS_MAX_LEN = 300


def _get_broadcast_numbers() -> list[str]:
    today_start = datetime.combine(ph_today(), dt_time.min)
    today_end = today_start + timedelta(days=1)
    rows = (
        db.session.query(PendingRegistration.contact_number)
        .join(Trip, PendingRegistration.trip_id == Trip.id)
        .filter(
            PendingRegistration.status == "approved",
            Trip.status.in_(BROADCAST_TRIP_STATUSES),
            Trip.departure_time >= today_start,
            Trip.departure_time < today_end,
            PendingRegistration.contact_number.isnot(None),
        )
        .distinct()
        .all()
    )
    seen, numbers = set(), []
    for (num,) in rows:
        num = (num or "").strip()
        if num and num not in seen:
            seen.add(num)
            numbers.append(num)
    return numbers


def _build_sms_text(announcement: Announcement) -> str:
    label = (
        announcement.type
        if announcement.type
        in (
            Announcement.TYPE_SAFETY_ALERT,
            Announcement.TYPE_DELAY,
            Announcement.TYPE_CANCELLATION,
        )
        else "Notice"
    )
    text = f"Talim Ferry {label}: {announcement.title} - {announcement.content}"
    text = " ".join(text.split())
    if len(text) > SMS_MAX_LEN:
        text = text[: SMS_MAX_LEN - 3] + "..."
    return text


def _claim_sms_dispatch(announcement_id: int) -> bool:
    """Atomic claim: only one caller (scheduler thread, request, or
    manual activate) ever sends for a given announcement."""
    result = db.session.execute(
        update(Announcement)
        .where(
            Announcement.id == announcement_id,
            Announcement.sms_dispatched_at.is_(None),
        )
        .values(sms_dispatched_at=utc_now_naive())
    )
    db.session.commit()
    return result.rowcount == 1


def send_announcement_sms(announcement_id: int) -> None:
    """Synchronous worker. Never raises."""
    try:
        if not _claim_sms_dispatch(announcement_id):
            return

        announcement = db.session.get(Announcement, announcement_id)
        if announcement is None:
            return

        numbers = _get_broadcast_numbers()
        if not numbers:
            return

        message = _build_sms_text(announcement)
        sent = failed = skipped = 0
        for number in numbers:
            result = unisms_service.send_sms(number, message)
            if result.status == "sent":
                sent += 1
            elif result.status == "skipped_no_config":
                skipped += 1
            elif result.status != "skipped_no_number":
                failed += 1

        log_action(
            user_id=None,
            admin_name="System",
            action=ACTION_ANNOUNCEMENT_SMS_SENT,
            details=(
                f"Announcement #{announcement.id} ('{announcement.title}'): "
                f"sent={sent}, failed={failed}, skipped_no_config={skipped}, "
                f"recipients={len(numbers)}"
            ),
        )
    except Exception:
        db.session.rollback()
        current_app.logger.warning(
            "Announcement SMS broadcast failed for announcement #%s",
            announcement_id,
            exc_info=True,
        )


def dispatch_announcement_sms(announcement_id: int) -> None:
    """Call AFTER the publish commit. Runs in a background thread so an
    admin click or passenger page load never waits on N SMS calls."""
    if current_app.config.get("SMS_DISPATCH_ASYNC", True):
        app = current_app._get_current_object()

        def _run():
            with app.app_context():
                send_announcement_sms(announcement_id)

        threading.Thread(target=_run, name="announcement-sms", daemon=True).start()
    else:
        send_announcement_sms(announcement_id)

# ---------------------------------------------------------------------------
# Create / Publish Now / Schedule
# ---------------------------------------------------------------------------

def create_announcement(
    *,
    title,
    content,
    type_,
    publish_now: bool,
    scheduled_at_raw=None,
    expires_at_raw=None,
    save_draft: bool = False,
    created_by_user_id=None,
    trip_id=None,
    send_sms: bool = True,
) -> Announcement:
    """Validate and create a new notice.

    Exactly one publishing mode applies: `publish_now`, `save_draft`, or
    (neither) schedule for `scheduled_at_raw`.

    Raises AnnouncementValidationError on any invalid input; nothing is
    written to the database in that case.

    ``trip_id`` tags the notice with the trip it is about. ``send_sms=False``
    skips the all-passengers SMS broadcast (used by Delay/Cancel Trip, which
    text only the affected trip's passengers); the notice is marked as
    already dispatched so a later re-publish cannot broadcast it either.
    """
    clean_title = _clean_title(title)
    clean_content = _clean_content(content)
    clean_type = _clean_type(type_)

    announcement = Announcement(
        title=clean_title,
        content=clean_content,
        type=clean_type,
        created_by_user_id=created_by_user_id,
        trip_id=trip_id,
    )
    if not send_sms:
        announcement.sms_dispatched_at = utc_now_naive()

    if publish_now:
        announcement.expires_at = _parse_expiry_datetime(expires_at_raw)
        announcement.status = Announcement.STATUS_ACTIVE
        announcement.published_at = utc_now_naive()
        announcement.scheduled_at = None
    elif save_draft:
        announcement.expires_at = _parse_expiry_datetime(expires_at_raw)
        announcement.status = Announcement.STATUS_INACTIVE
        announcement.published_at = None
        announcement.scheduled_at = None
    else:
        scheduled_at = _parse_schedule_datetime(scheduled_at_raw)
        announcement.expires_at = _parse_expiry_datetime(
            expires_at_raw, after=scheduled_at
        )
        announcement.scheduled_at = scheduled_at
        announcement.status = Announcement.STATUS_INACTIVE
        announcement.published_at = None

    db.session.add(announcement)
    db.session.commit()

    if publish_now and send_sms:
        dispatch_announcement_sms(announcement.id)

    return announcement


# ---------------------------------------------------------------------------
# Edit
# ---------------------------------------------------------------------------

def update_announcement(
    announcement: Announcement,
    *,
    title,
    content,
    type_,
    scheduled_at_raw=None,
    expires_at_raw=UNSET,
) -> Announcement:
    """Update title/content/type/expiry. If the notice hasn't published yet
    (Draft or Scheduled) and a new scheduled_at_raw is supplied, it is
    re-validated and updated too. Already-published notices keep their
    original scheduled_at/published_at as history.

    `expires_at_raw` left as UNSET means "don't touch the expiry". An empty
    string clears it. A changed, non-empty value must be in the future (an
    unchanged value is accepted as-is so an already-expired notice can
    still have its text corrected).
    """
    clean_title = _clean_title(title)
    clean_content = _clean_content(content)
    clean_type = _clean_type(type_)

    new_scheduled_at = announcement.scheduled_at
    if announcement.published_at is None and scheduled_at_raw:
        new_scheduled_at = _parse_schedule_datetime(scheduled_at_raw)

    new_expires_at = announcement.expires_at
    if expires_at_raw is not UNSET:
        raw = (expires_at_raw or "").strip()
        if not raw:
            new_expires_at = None
        else:
            # Same minute as what is already stored -> unchanged; skip the
            # "must be in the future" check.
            current = announcement.expires_at
            unchanged = False
            if current is not None:
                current_ph = current.replace(tzinfo=timezone.utc).astimezone(PH_TZ)
                unchanged = current_ph.strftime(SCHEDULE_DATETIME_FORMAT) == raw
            if not unchanged:
                new_expires_at = _parse_expiry_datetime(
                    raw,
                    after=(
                        new_scheduled_at
                        if announcement.published_at is None
                        else None
                    ),
                )

    # A (re)scheduled time must still land before an existing expiry.
    if (
        announcement.published_at is None
        and new_scheduled_at is not None
        and new_expires_at is not None
        and new_expires_at <= new_scheduled_at
    ):
        raise AnnouncementValidationError(
            "Expiry date/time must be after the scheduled publish time."
        )

    announcement.title = clean_title
    announcement.content = clean_content
    announcement.type = clean_type
    announcement.scheduled_at = new_scheduled_at
    announcement.expires_at = new_expires_at

    db.session.commit()
    return announcement


# ---------------------------------------------------------------------------
# Activate / Deactivate / Delete
# ---------------------------------------------------------------------------

def unpublish_announcement(announcement: Announcement) -> Announcement:
    """Unpublish a Published notice, or cancel a still-Scheduled one.

    - Published -> Unpublished: status flips to Inactive; published_at and
      scheduled_at are kept so the row's history is preserved.
    - Scheduled (never published) -> Draft: the schedule is cleared so the
      background publisher can no longer pick it up.
    """
    announcement.status = Announcement.STATUS_INACTIVE
    if announcement.published_at is None:
        announcement.scheduled_at = None
    db.session.commit()
    return announcement


# Backwards-compatible name (older callers/tests).
deactivate_announcement = unpublish_announcement


def publish_announcement(announcement: Announcement) -> Announcement:
    """Manually publish a Draft / Unpublished notice (or re-publish).

    Refuses to publish a notice whose expiry has already passed: the admin
    must first set a new expiry (or clear it) via Edit.
    """
    if _is_expired_now(announcement):
        raise AnnouncementValidationError(
            "This notice's expiry date/time has already passed. "
            "Update the expiry before publishing it."
        )

    announcement.status = Announcement.STATUS_ACTIVE
    if announcement.published_at is None:
        announcement.published_at = utc_now_naive()
    # A manually published notice is live now; drop any pending schedule.
    announcement.scheduled_at = None
    db.session.commit()
    dispatch_announcement_sms(announcement.id)
    return announcement


# Backwards-compatible name (older callers/tests).
activate_announcement = publish_announcement


def delete_announcement(announcement: Announcement) -> None:
    db.session.delete(announcement)
    db.session.commit()


# ---------------------------------------------------------------------------
# Queries used by the admin management page and the passenger-facing page
# ---------------------------------------------------------------------------

def _not_expired_clause():
    """SQL clause: no expiry set, or the expiry is still in the future.

    This is the backend enforcement of expiry: every query that feeds the
    passenger side goes through it, so an expired notice can never be
    returned as an active/public notice regardless of the UI.
    """
    return db.or_(
        Announcement.expires_at.is_(None),
        Announcement.expires_at > utc_now_naive(),
    )


def get_published_announcements(limit: int | None = None):
    """Currently live notices: Active AND not expired, newest first."""
    query = (
        Announcement.query.filter(
            Announcement.status == Announcement.STATUS_ACTIVE,
            _not_expired_clause(),
        )
        .order_by(Announcement.published_at.desc())
    )
    if limit is not None:
        query = query.limit(limit)
    return query.all()


def get_scheduled_announcements():
    """Notices waiting for their scheduled time (not yet published)."""
    return (
        Announcement.query.filter(
            Announcement.status == Announcement.STATUS_INACTIVE,
            Announcement.scheduled_at.isnot(None),
            Announcement.published_at.is_(None),
        )
        .order_by(Announcement.scheduled_at.asc())
        .all()
    )


def get_draft_announcements():
    """Notices saved as Draft: never published and not scheduled."""
    return (
        Announcement.query.filter(
            Announcement.status == Announcement.STATUS_INACTIVE,
            Announcement.scheduled_at.is_(None),
            Announcement.published_at.is_(None),
        )
        .order_by(Announcement.updated_at.desc())
        .all()
    )


def get_inactive_announcements():
    """Previously-published notices an admin has since unpublished
    (Inactive with published_at already set)."""
    return (
        Announcement.query.filter(
            Announcement.status == Announcement.STATUS_INACTIVE,
            Announcement.published_at.isnot(None),
        )
        .order_by(Announcement.updated_at.desc())
        .all()
    )


get_unpublished_announcements = get_inactive_announcements


def get_expired_announcements():
    """Notices that went live and whose expiry has since passed. Kept for
    Admin history; never shown to passengers."""
    return (
        Announcement.query.filter(
            Announcement.status == Announcement.STATUS_ACTIVE,
            Announcement.expires_at.isnot(None),
            Announcement.expires_at <= utc_now_naive(),
        )
        .order_by(Announcement.expires_at.desc())
        .all()
    )


def get_active_announcements_for_passengers(limit: int | None = None):
    """What passengers should see: only Published, non-expired notices.
    Publishes any due Scheduled notices first, so a passenger never misses
    one just because no admin happened to open the management page."""
    publish_due_announcements()
    return get_published_announcements(limit=limit)