#!/usr/bin/env python3
"""Produce a call.completed event to Kafka (requires: pip install confluent-kafka)."""
import json
import uuid

from confluent_kafka import Producer

BOOTSTRAP = "127.0.0.1:9092"
TOPIC = "voip.cdr"


def delivery_report(err, msg):
    if err is not None:
        print("delivery failed:", err)
    else:
        print(f"delivered to {msg.topic()}[{msg.partition()}] @ {msg.offset()}")


def main():
    producer = Producer({"bootstrap.servers": BOOTSTRAP})
    event = {
        "event_id": str(uuid.uuid4()),
        "type": "call.completed",
        "version": 1,
        "call_id": "call-1001@example.com",
        "tenant": "acme",
        "data": {"duration_sec": 143, "hangup_cause": "NORMAL_CLEARING"},
    }
    producer.produce(
        TOPIC,
        key=event["call_id"],   # stable partition + ordering per call
        value=json.dumps(event),
        callback=delivery_report,
    )
    producer.flush()


if __name__ == "__main__":
    main()
