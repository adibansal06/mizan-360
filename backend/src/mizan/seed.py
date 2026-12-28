"""Creates two fictional clients and their demo users. Safe to run again.

Run with: uv run python -m mizan.seed
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from mizan import audit
from mizan.config import Settings, get_settings
from mizan.db import make_engine, scope_to_org
from mizan.models import Org, User
from mizan.policy import Role
from mizan.policy_config import add_default_policy
from mizan.security import hash_password

# Client -> (username, display name, role). Usernames are unique across all clients. The second
# client is there to show that neither can see the other's data.
CLIENTS = {
    "Northline Industrial Supplies": [
        ("admin", "Demo Admin", Role.ADMIN),
        ("clerk", "Demo AP Executive", Role.CLERK),
        ("manager", "Demo Finance Manager", Role.MANAGER),
        # Whoever corrects an invoice may not approve it, so one manager isn't enough.
        ("manager2", "Demo Finance Manager 2", Role.MANAGER),
    ],
    "Riverbend Traders": [("riverbend", "Riverbend Finance Manager", Role.MANAGER)],
}


def seed(settings: Settings) -> list[str]:
    """Returns the usernames it created. Existing users are left unchanged."""
    if settings.demo_password is None:
        raise SystemExit("Set DEMO_PASSWORD (at least 12 characters) in .env first")
    engine = make_engine(settings)
    created = []
    for org_name, users in CLIENTS.items():
        with Session(engine) as db, db.begin():  # a session belongs to one client
            org = db.scalar(select(Org).where(Org.name == org_name))
            if org is None:
                org = Org(name=org_name)
                db.add(org)
                db.flush()
            scope_to_org(db, org.id)
            add_default_policy(db)
            for username, display_name, role in users:
                if db.scalar(select(User).where(User.username == username)):
                    continue
                user = User(
                    org_id=org.id,
                    username=username,
                    display_name=display_name,
                    role=role.value,
                    password_hash=hash_password(settings.demo_password.get_secret_value()),
                )
                db.add(user)
                db.flush()
                audit.record(
                    db,
                    "user.created",
                    entity_type="user",
                    entity_id=user.id,
                    org_id=org.id,
                    after={"username": username, "role": role.value},
                )
                created.append(username)
    engine.dispose()
    return created


if __name__ == "__main__":
    print("Created users:", ", ".join(seed(get_settings())) or "none (they already exist)")
