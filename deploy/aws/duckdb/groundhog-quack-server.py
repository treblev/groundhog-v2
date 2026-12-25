"""Run the single-owner DuckDB Quack server for the AWS host."""

import os
import signal
import time

import duckdb


db = duckdb.connect(os.environ["GROUNDHOG_DB_PATH"])
db.execute("INSTALL quack")
db.execute("LOAD quack")
db.execute(
    "CALL quack_serve('quack:0.0.0.0:9494', token => ?, allow_other_hostname => true)",
    [os.environ["GROUNDHOG_QUACK_TOKEN"]],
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
