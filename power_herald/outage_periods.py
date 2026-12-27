# src/outage_periods.py
import logging
from sqlalchemy.orm import sessionmaker
from sqlalchemy import create_engine
from power_herald.models import PowerSource, StateChange, Period, StateChangeType
from power_herald.config import get_config

config = get_config()
logger = logging.getLogger("outage")

engine = create_engine(config.db_url, **config.db_engine_options)
Session = sessionmaker(bind=engine)


def _period_duration(started_at, finished_at):
    if (started_at.tzinfo is None) != (finished_at.tzinfo is None):
        if started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=finished_at.tzinfo)
        else:
            finished_at = finished_at.replace(tzinfo=started_at.tzinfo)
    return finished_at - started_at


def record_outage_transition(session, source_id: int, state: StateChangeType, timestamp):
    if state not in (StateChangeType.ONLINE, StateChangeType.OFFLINE):
        return

    existing_period = session.query(Period).filter_by(
        source_id=source_id, started_at=timestamp, state=state
    ).first()
    if existing_period is not None:
        return

    open_period = session.query(Period).filter_by(
        source_id=source_id, finished_at=None
    ).order_by(Period.id.desc()).first()
    if open_period is not None and open_period.state == state:
        return

    new_started_at = timestamp
    if open_period is not None:
        open_period.finished_at = timestamp
        duration = _period_duration(open_period.started_at, timestamp)
        if duration.total_seconds() < config.state_processor_fake:
            previous_period = session.query(Period).filter(
                Period.source_id == source_id,
                Period.id < open_period.id,
            ).order_by(Period.id.desc()).first()
            if previous_period is not None and previous_period.state == state:
                previous_period.is_fake = True
                open_period.is_fake = True
                new_started_at = previous_period.started_at

    session.add(Period(
        source_id=source_id,
        started_at=new_started_at,
        state=state,
        is_fake=False,
    ))

def update_outage_periods():
    session = Session()
    sources = session.query(PowerSource).all()
    for source in sources:
        state_changes = session.query(StateChange).filter_by(source_id=source.id).order_by(StateChange.timestamp.asc()).all()
        for sc in state_changes:
            record_outage_transition(session, source.id, sc.state, sc.timestamp)
        session.commit()
    session.close()

if __name__ == "__main__":
    update_outage_periods()
    logger.info("Outage periods updated.")
