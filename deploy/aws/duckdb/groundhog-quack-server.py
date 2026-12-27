"""Run the single-owner DuckDB Quack server for the AWS host."""

import os
import signal
import re
import time

import duckdb


db = duckdb.connect(os.environ["GROUNDHOG_DB_PATH"])
db.execute("INSTALL quack")
db.execute("LOAD quack")
bind = os.environ.get("GROUNDHOG_QUACK_BIND", "quack:127.0.0.1:19495")
if not re.fullmatch(r"quack:127\.0\.0\.1:[0-9]{1,5}", bind):
    raise ValueError("The backend must bind only to loopback behind the TLS endpoint.")
db.execute(
    "CALL quack_serve(?, token => ?, allow_other_hostname => true)",
    [bind, os.environ["GROUNDHOG_QUACK_TOKEN"]],
)

stopping = False


def stop(*_):
    global stopping
    stopping = True


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
while not stopping:
    time.sleep(1)
db.close()
