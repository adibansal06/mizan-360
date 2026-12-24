"""Creates the demo organisation and one user per role. Safe to run again.

Run with: uv run python -m mizan.seed
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from mizan import audit
from mizan.config import Settings, get_settings
from mizan.db import make_engine
from mizan.models import Org, User
from mizan.policy import Role
from mizan.security import hash_password

ORG_NAME = "Northline Industrial Supplies"  # fictional
DISPLAY_NAMES = {
    Role.ADMIN: "Demo Admin",
    Role.CLERK: "Demo AP Executive",
    Role.MANAGER: "Demo Finance Manager",
}


def seed(settings: Settings) -> list[str]:
    """Returns the usernames it created. Existing users are left unchanged."""
    if settings.demo_password is None:
        raise SystemExit("Set DEMO_PASSWORD (at least 12 characters) in .env first")
    engine = make_engine(settings)
    created = []
    with Session(engine) as db, db.begin():
        org = db.scalar(select(Org).where(Org.name == ORG_NAME))
        if org is None:
            org = Org(name=ORG_NAME)
            db.add(org)
            db.flush()
        for role, display_name in DISPLAY_NAMES.items():
            if db.scalar(select(User).where(User.username == role.value)):
                continue
            user = User(
                org_id=org.id,
                username=role.value,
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
                after={"username": role.value, "role": role.value},
            )
            created.append(role.value)
    engine.dispose()
    return created


if __name__ == "__main__":
    print("Created users:", ", ".join(seed(get_settings())) or "none (they already exist)")
