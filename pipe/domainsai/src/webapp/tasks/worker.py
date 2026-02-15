from __future__ import annotations

from redis import Redis
from rq import Connection, Worker

from .. import create_app


def main() -> None:
    app = create_app()

    with app.app_context():
        redis_conn = Redis.from_url(app.config["REDIS_URL"])
        queue_name = app.config["RQ_QUEUE"]

    with Connection(redis_conn):
        worker = Worker([queue_name])
        worker.work(with_scheduler=True)


if __name__ == "__main__":
    main()
