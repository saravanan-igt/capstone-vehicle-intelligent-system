"""AWS production runtime helpers: Secrets Manager secret hydration and SES transactional email."""

import json
import logging
import os
from typing import Any

log = logging.getLogger("vla.aws")


def hydrate_aws_secrets(secret_id: str | None, region: str | None = None) -> int:
    """Loads JSON key/value secrets from AWS Secrets Manager into process env without overwriting explicit env vars."""
    if not secret_id:
        return 0
    try:
        import boto3
    except ImportError:
        log.warning("boto3 not installed; skipping AWS Secrets Manager hydration for %s", secret_id)
        return 0
    client = boto3.client("secretsmanager", region_name=region or os.getenv("AWS_REGION", "us-east-1"))
    resp = client.get_secret_value(SecretId=secret_id)
    secret_str = resp.get("SecretString")
    if not secret_str:
        return 0
    data = json.loads(secret_str)
    loaded = 0
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(k, str) and v is not None and not os.getenv(k):
                os.environ[k] = str(v)
                loaded += 1
    log.info("loaded %d secrets from AWS Secrets Manager (%s)", loaded, secret_id)
    return loaded


def send_ses_email(to_email: str, subject: str, body_text: str, from_email: str | None,
                   region: str | None = None) -> dict[str, Any]:
    """Sends a transactional email via AWS SES when AWS_SES_FROM_EMAIL is configured."""
    if not from_email:
        return {"sent": False, "provider": "none"}
    try:
        import boto3
    except ImportError:
        return {"sent": False, "provider": "ses_unavailable"}
    client = boto3.client("ses", region_name=region or os.getenv("AWS_REGION", "us-east-1"))
    resp = client.send_email(
        Source=from_email,
        Destination={"ToAddresses": [to_email]},
        Message={
            "Subject": {"Data": subject, "Charset": "UTF-8"},
            "Body": {"Text": {"Data": body_text, "Charset": "UTF-8"}},
        },
    )
    return {"sent": True, "provider": "aws_ses", "message_id": resp.get("MessageId")}
