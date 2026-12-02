"""Lambda entry points. Not used when running locally."""

from __future__ import annotations

import asyncio
import json
import logging
import os

log = logging.getLogger("triage.aws")


def load_secrets() -> None:
    """Copy SecureString parameters under SSM_PREFIX into the environment at cold start,
    e.g. /ticket-triage/ANTHROPIC_API_KEY -> ANTHROPIC_API_KEY."""
    prefix = os.environ.get("SSM_PREFIX")
    if not prefix:
        return
    import boto3

    ssm = boto3.client("ssm")
    for page in ssm.get_paginator("get_parameters_by_path").paginate(Path=prefix, WithDecryption=True):
        for param in page["Parameters"]:
            os.environ[param["Name"].rsplit("/", 1)[-1]] = param["Value"]


def load_database_url() -> None:
    """RDS keeps the master password in Secrets Manager. Build DATABASE_URL from it."""
    secret_arn = os.environ.get("DB_SECRET_ARN")
    if not secret_arn or os.environ.get("DATABASE_URL"):
        return
    from urllib.parse import quote

    import boto3

    secret = json.loads(boto3.client("secretsmanager").get_secret_value(SecretId=secret_arn)["SecretString"])
    os.environ["DATABASE_URL"] = (
        f"postgresql+psycopg://{secret['username']}:{quote(secret['password'], safe='')}"
        f"@{os.environ['DB_HOST']}:5432/triage"
    )


load_secrets()
load_database_url()

from mangum import Mangum  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.main import build_service, create_app  # noqa: E402
from app.models import ZendeskTicketEvent  # noqa: E402

api_handler = Mangum(create_app())

_service = None


def worker_handler(event, context):
    """SQS trigger, batch size 1. Raising makes SQS retry, and after 3 tries the message goes to the DLQ."""
    global _service
    if _service is None:
        _service = build_service(get_settings())
    for message in event["Records"]:
        ticket = ZendeskTicketEvent.model_validate(json.loads(message["body"]))
        record = asyncio.run(_service.process(ticket))
        print(json.dumps({"event": "triaged", "ticket_id": ticket.ticket_id,
                          "urgency": record.classification.urgency.value,
                          "mode": record.classification.source, "latency_ms": record.latency_ms}))
