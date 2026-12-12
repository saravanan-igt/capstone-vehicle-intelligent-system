"""Monthly cron job to reset B2C customer AI run quotas.

Run on the 1st of every month via AWS ECS Scheduled Task or Kubernetes CronJob:
    python -m app.ops.reset_b2c_quotas
"""

import logging

from app.application.b2c import reset_monthly_quotas
from app.bootstrap import configure_runtime
from app.config import Settings
from app.infrastructure.db import make_engine, make_session_factory, session_scope

log = logging.getLogger("vla.ops.reset_b2c_quotas")


def main() -> None:
    settings = Settings()
    configure_runtime(settings)
    engine = make_engine(settings.database_admin_url or settings.database_url)
    sessions = make_session_factory(engine)
    with session_scope(sessions) as s:
        count = reset_monthly_quotas(s)
    engine.dispose()
    log.info("reset monthly AI quotas for %d B2C customers", count)
    print(f"reset monthly AI quotas for {count} B2C customers")


if __name__ == "__main__":
    main()
