"""Row locks that serialize concurrent writers on the same records."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, scoped_session


def lock_rows(session: Session | scoped_session[Any], *targets: tuple[Any, Any]) -> None:
    """SELECT ... FOR NO KEY UPDATE each (primary key column, value), in the order given.

    Held until the transaction ends. Callers must always pass rows in one global
    order, or two transactions can deadlock. None values are skipped. NO KEY keeps
    inserts that only reference these rows by foreign key unblocked.
    """
    for column, value in targets:
        if value is not None:
            session.execute(select(column).where(column == value).with_for_update(key_share=True))
