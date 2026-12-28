import json
import logging
from datetime import UTC, datetime


class JsonFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps(
            dict(
                time=datetime.fromtimestamp(record.created, UTC).isoformat(),
                level=record.levelname,
                logger=record.name,
                event=record.getMessage(),
            )
        )


def application_logger():
    logger = logging.getLogger("jobegal")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger
