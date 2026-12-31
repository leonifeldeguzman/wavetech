import click
import pandas as pd
from datetime import datetime
from flask.cli import with_appcontext

from app.extensions import db
from app.models.historical_water_level import HistoricalWaterLevel
from app.models.lake_station import LakeStation
from app.services.activity_log_service import log_action


def _to_date(label, year):
    """'Jan 01' + 2024 -> date(2024, 1, 1).

    Returns None for anything that isn't a real calendar day:
    blank rows, the Average/Maximum/Minimum rows, and Feb 29
    in non-leap years.
    """
    if pd.isna(label):
        return None

    try:
        return datetime.strptime(
            f"{str(label).strip()} {year}", "%b %d %Y"
        ).date()
    except ValueError:
        return None


@click.command("import-historical-levels")
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
@click.option("--dry-run", is_flag=True, help="Show what would happen, write nothing.")
@with_appcontext
def import_historical_levels(path, dry_run):
    """Import the LLDA daily lake-level workbook (wide format) into
    historical_water_levels. Safe to re-run: existing dates are skipped."""

    df = pd.read_excel(path, sheet_name=0)
    label_col = df.columns[0]
    year_cols = [c for c in df.columns[1:] if str(c).strip().isdigit()]

    rows = []

    for _, r in df.iterrows():
        for yc in year_cols:
            value = r[yc]

            if pd.isna(value):
                continue

            d = _to_date(r[label_col], int(str(yc).strip()))

            if d is None:
                continue

            rows.append((d, float(value)))

    click.echo(f"Valid readings found in file: {len(rows)}")

    for yc in year_cols:
        n = sum(1 for d, _ in rows if d.year == int(str(yc).strip()))
        click.echo(f"  {yc}: {n} days")

    if rows:
        click.echo(
            f"  Level range: "
            f"{min(v for _, v in rows):.3f} to "
            f"{max(v for _, v in rows):.3f}"
        )

    existing = {
        d: lvl
        for d, lvl in db.session.query(
            HistoricalWaterLevel.date,
            HistoricalWaterLevel.level_m
        )
    }

    new_rows = [(d, v) for d, v in rows if d not in existing]

    conflicts = [
        (d, v, existing[d])
        for d, v in rows
        if d in existing and abs(existing[d] - v) > 1e-9
    ]

    click.echo(f"Already in database (skipped): {len(rows) - len(new_rows)}")
    click.echo(f"To insert: {len(new_rows)}")

    if conflicts:
        click.echo(
            f"WARNING: {len(conflicts)} existing dates have a different level "
            f"in the file (not changed). First: {conflicts[0]}"
        )

    if dry_run:
        click.echo("Dry run: nothing written.")
        return

    db.session.add_all(
        HistoricalWaterLevel(
            date=d,
            level_m=v,
            unit="m",
            source="LLDA historical"
        )
        for d, v in new_rows
    )

    db.session.commit()

    click.echo(f"Inserted {len(new_rows)} rows.")


# ==========================================
# LAKE STATIONS
# ==========================================

STATIONS = [
    ("I",    "West Bay",         14.41701, 121.17404),
    ("IV",   "Central Bay",      14.38580, 121.28019),
    ("VIII", "South Bay",        14.23827, 121.23266),
    ("XVII", "Sanctuary",        14.29127, 121.26970),
    ("XX",   "GEMS-Diablo Pass", 14.42220, 121.22297),
    ("XXI",  "Cardona",          14.34247, 121.28668),
    ("XXII", "Jala-jala",        14.25513, 121.27119),
]


@click.command("seed-lake-stations")
@with_appcontext
def seed_lake_stations():
    """Insert the 7 LLDA stations. Safe to re-run: existing station numbers are skipped."""

    existing = {
        s for (s,) in db.session.query(LakeStation.station_no)
    }

    added = 0

    for no, name, lat, lon in STATIONS:
        if no in existing:
            continue

        db.session.add(
            LakeStation(
                station_no=no,
                name=name,
                latitude=lat,
                longitude=lon
            )
        )

        added += 1

    db.session.commit()

    click.echo(
        f"Inserted {added} stations "
        f"({len(STATIONS) - added} already present)."
    )


# ==========================================
# CREATE COAST GUARD ACCOUNT
# ==========================================

@click.command("create-coast-guard")
@click.argument("account_id")
@click.argument("full_name")
@click.password_option()
@with_appcontext
def create_coast_guard(account_id, full_name, password):
    """Create a read-only Coast Guard account."""

    from app.models.user import User
    from app.utils.security import hash_password

    if User.query.filter_by(admin_id=account_id).first():
        raise click.ClickException("That account ID already exists.")

    if len(password) < 8:
        raise click.ClickException("Password must be at least 8 characters.")

    user = User(
        admin_id=account_id,
        full_name=full_name,
        role="CoastGuard",
        password_hash=hash_password(password)
    )

    db.session.add(user)

    # Generate the user ID before recording the audit log
    db.session.flush()

    # Record account creation in Activity/Audit Records
    log_action(
        user_id=user.id,
        admin_name=full_name,
        action="Account Created",
        details=f"Coast Guard account {account_id}"
    )

    db.session.commit()

    click.echo("Coast Guard account created.")


# ==========================================
# CREATE OPERATOR ACCOUNT
# ==========================================

@click.command("create-operator")
@click.argument("account_id")
@click.argument("full_name")
@click.password_option()
@with_appcontext
def create_operator(account_id, full_name, password):
    """Create an Operator account."""

    from app.models.user import User
    from app.utils.security import hash_password

    if User.query.filter_by(admin_id=account_id).first():
        raise click.ClickException("That account ID already exists.")

    if len(password) < 8:
        raise click.ClickException("Password must be at least 8 characters.")

    user = User(
        admin_id=account_id,
        full_name=full_name,
        role="Operator",
        password_hash=hash_password(password)
    )

    db.session.add(user)
    db.session.commit()

    click.echo("Operator account created.")


# ==========================================
# REGISTER CLI COMMANDS
# ==========================================

def register_cli(app):
    app.cli.add_command(create_operator)
    app.cli.add_command(create_coast_guard)
    app.cli.add_command(import_historical_levels)
    app.cli.add_command(seed_lake_stations)


def register_create_admin(app):
    import click

    from app.extensions import db
    from app.models.user import User
    from app.services import activity_log_service
    from app.utils.security import hash_password

    @app.cli.command("create-admin")
    @click.option("--login-id", prompt="Login ID")
    @click.option("--name", prompt="Full name")
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    def create_admin(login_id, name, password):
        """Create an Administrator account."""
        login_id, name = login_id.strip(), name.strip()
        if not login_id or not name or len(login_id) > 50 or len(name) > 100:
            raise click.ClickException("Login ID (max 50) and full name (max 100) are required.")
        if len(password) < 8:
            raise click.ClickException("Password must be at least 8 characters.")
        if User.query.filter_by(admin_id=login_id).first():
            raise click.ClickException("That login ID is already used.")
        user = User(admin_id=login_id, full_name=name, role="Admin",
                    password_hash=hash_password(password))
        db.session.add(user)
        db.session.commit()
        activity_log_service.log_action(
            user_id=user.id, admin_name=name,
            action="Account created", details=f"{login_id} (Admin) from the command line")
        click.echo(f"Admin account {login_id} created.")

