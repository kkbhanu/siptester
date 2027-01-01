#!/usr/bin/env python3
"""Publish a call.completed event to RabbitMQ (requires: pip install pika)."""
import json
import uuid

import pika

RABBIT_HOST = "127.0.0.1"
EXCHANGE = "voip"
ROUTING_KEY = "cdr.fs01"
QUEUE = "cdr_ingest"


def main():
    conn = pika.BlockingConnection(pika.ConnectionParameters(RABBIT_HOST))
    ch = conn.channel()

    ch.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
    ch.exchange_declare("voip.dlx", exchange_type="fanout", durable=True)
    ch.queue_declare(QUEUE, durable=True, arguments={
        "x-dead-letter-exchange": "voip.dlx",
    })
    ch.queue_bind(QUEUE, EXCHANGE, routing_key="cdr.#")

    event = {
        "event_id": str(uuid.uuid4()),
        "type": "call.completed",
        "version": 1,
        "occurred_at": "2026-11-28T10:12:33Z",
        "call_id": "call-1001@example.com",
        "tenant": "acme",
        "data": {
            "uuid": "b5f1c2d3-0000-0000-0000-000000000001",
            "caller": "+15551234567",
            "callee": "+15557654321",
            "duration_sec": 143,
            "billsec": 131,
            "hangup_cause": "NORMAL_CLEARING",
            "media_server": "fs-01",
        },
    }

    ch.basic_publish(
        EXCHANGE,
        ROUTING_KEY,
        json.dumps(event).encode(),
        properties=pika.BasicProperties(
            delivery_mode=2,
            content_type="application/json",
            message_id=event["event_id"],
        ),
    )
    print("published", event["event_id"])
    conn.close()


if __name__ == "__main__":
    main()
