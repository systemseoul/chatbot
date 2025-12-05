from sqlalchemy.orm import DeclarativeBase

class Base(DeclarativeBase):
    pass

# Import all models here so that Base.metadata has them
# available for Alembic migrations.
from app.models import user, chat_session, facility, match, match_member