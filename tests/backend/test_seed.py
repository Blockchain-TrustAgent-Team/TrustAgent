from sqlalchemy import select

from backend.app.core.passwords import verify_password
from backend.app.models import Agent, Organization, User
from database.seeds.demo import seed


def test_seed_is_repeatable(database):
    seed("temporary-password", catalog=True)
    seed("different-password", catalog=True)
    with database.connect() as db:
        assert len(db.execute(select(Organization)).all()) == 4
        assert len(db.execute(select(Agent)).all()) == 5
        hashes = db.scalars(select(User.password_hash)).all()
        assert len(set(hashes)) == len(hashes) == 5
        assert verify_password("temporary-password", hashes[0])
        assert not verify_password("different-password", hashes[0])
