#!/usr/bin/env python3
"""Send a call.completed event to Amazon SQS (requires: pip install boto3)."""
import json
import os
import uuid

import boto3

QUEUE_URL = os.environ.get("SQS_QUEUE_URL", "http://localhost:4566/000000000000/cdr-ingest")
REGION = os.environ.get("AWS_REGION", "us-east-1")


def main():
    # LocalStack endpoints: add endpoint_url="http://localhost:4566"
    sqs = boto3.client("sqs", region_name=REGION)
    event = {
        "event_id": str(uuid.uuid4()),
        "type": "call.completed",
        "version": 1,
        "call_id": "call-1001@example.com",
        "tenant": "acme",
    }
    params = {
        "QueueUrl": QUEUE_URL,
        "MessageBody": json.dumps(event),
    }
    # FIFO queues require MessageGroupId; standard queues must not have it.
    if ".fifo" in QUEUE_URL:
        params["MessageGroupId"] = "acme"
        params["MessageDeduplicationId"] = event["event_id"]

    resp = sqs.send_message(**params)
    print("sent", resp["MessageId"])


if __name__ == "__main__":
    main()
