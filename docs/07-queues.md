# Queueing strategies: RabbitMQ, SQS, Kafka

VoIP systems generate two very different kinds of events:

1. **Real-time control events** — registration changes, presence updates, call setup hints. These must be fast; a queue adds latency and is often the wrong tool.
2. **Post-call / side-effect events** — CDRs, voicemail notifications, webhooks, analytics, billing, transcription jobs. These are ideal for queues.

## Comparison

| Feature | RabbitMQ | Amazon SQS | Apache Kafka |
|---|---|---|---|
| Model | Message broker with exchanges/queues | Managed queue service | Distributed commit log |
| Delivery | Push (consumer) + pull | Pull only | Pull (consumer groups) |
| Ordering | Per queue (with care) | Standard: best-effort; FIFO: strict per group | Per partition key |
| Retention | Until ack (then deleted) | Until visibility timeout/receive; max 14 days | Configurable retention (hours→weeks), replayable |
| Throughput | High (tens of thousands/s) | High, scales automatically | Very high, partitioned |
| Replay | No (unless you re-publish) | No | Yes — reset offset |
| Multi-consumer | Competing consumers; fan-out via exchanges | Competing consumers; SNS for fan-out | Consumer groups, each group sees all events |
| Ops burden | Medium (you run clusters) | Low (managed) | High (brokers, Zookeeper/KRaft, schema registry) |
| Best for | Work queues, RPC, routing | AWS-native decoupling, simple workers | Event streaming, analytics, audit, replay |

## Decision guide for VoIP

| Need | Pick |
|---|---|
| CDR → billing/analytics | Kafka (replay + many consumers) or RabbitMQ (simple) |
| Voicemail notification jobs | RabbitMQ |
| Send SMS/email after missed call | SQS + Lambda, or RabbitMQ |
| Presence update fan-out to 100k watchers | Not a queue; use SIP NOTIFY / pub-sub, or Redis streams |
| Call-state events for a UI | Redis Streams or WebSocket; Kafka if you need history |
| Webhook delivery with retries | RabbitMQ (dead-letter + delayed retry) or SQS + DLQ |
| Audit trail of every SIP request | Kafka with Call-ID as key |
| Cross-region ingest | SQS (managed) or Kafka MirrorMaker |

## Core patterns

### 1. Work queue (competing consumers)

```
Kamailio/FreeSWITCH -> exchange -> queue -> workers -> DB
```

Use for: CDR ingestion, transcription, voicemail conversion.

RabbitMQ: `topic` exchange with routing key `cdr.fs.node1`, queue `cdr_ingest`.
SQS: standard queue `cdr-ingest` with multiple consumers; accept at-least-once and deduplicate by CDR UUID.
Kafka: topic `voip.cdr` partitioned by `call-id`.

### 2. Fan-out (one event, many consumers)

RabbitMQ: `fanout`/`topic` exchange bound to several queues.
SQS: SNS topic → multiple SQS queues.
Kafka: multiple consumer groups on the same topic.

Use for: "call completed" → billing, analytics, CRM update, notification service.

### 3. Priority queue

RabbitMQ supports per-message priority (with `x-max-priority`). SQS has no priority; run separate high/normal queues. Kafka has no priority; use separate topics.

Use for: operational alerts > normal CDRs > batch analytics.

### 4. Delayed retry and dead-letter

RabbitMQ: `x-dead-letter-exchange` + TTL or the delayed-message plugin.
SQS: visibility timeout + redrive policy to DLQ.
Kafka: retry topic (`topic-retry-1`, `-retry-2`) + DLT.

Example: webhook receiver returns 500 → retry 3 times with backoff → DLQ → alert. **Never lose CDRs silently**; a DLQ with monitoring is mandatory.

### 5. Exactly-once is a trap

Most VoIP pipelines should target **at-least-once + idempotent consumers**:

- CDR idempotency key: `uuid` from FreeSWITCH or `Call-ID` + `to-tag`.
- Use `INSERT ... ON CONFLICT (uuid) DO NOTHING` in PostgreSQL.
- Store processed event IDs in Redis with TTL.
- Make webhook handlers idempotent by using an event ID.

## Payload conventions

```json
{
  "event_id": "c4b2...uuid",
  "type": "call.completed",
  "version": 1,
  "occurred_at": "2026-11-28T10:12:33Z",
  "call_id": "call-1001@example.com",
  "tenant": "acme",
  "data": {
    "uuid": "b5f...",
    "caller": "+15551234567",
    "callee": "+15557654321",
    "duration_sec": 143,
    "billsec": 131,
    "hangup_cause": "NORMAL_CLEARING",
    "media_server": "fs-01"
  }
}
```

Rules: include `event_id`, `version`, `occurred_at`, and a correlation ID (`call_id`). Keep the body small (<100 KB for RabbitMQ/SQS; Kafka can handle more but large payloads hurt).

## RabbitMQ example (Python, pika)

```python
# scripts/queues/rabbit_publisher.py
import json, pika

conn = pika.BlockingConnection(pika.ConnectionParameters('127.0.0.1'))
ch = conn.channel()
ch.exchange_declare('voip', exchange_type='topic', durable=True)
ch.queue_declare('cdr_ingest', durable=True,
                 arguments={'x-dead-letter-exchange': 'voip.dlx'})
ch.queue_bind('cdr_ingest', 'voip', routing_key='cdr.#')

event = {"event_id": "e-1", "type": "call.completed", "call_id": "call-1001@example.com"}
ch.basic_publish('voip', 'cdr.fs01', json.dumps(event).encode(),
                 properties=pika.BasicProperties(delivery_mode=2))  # persistent
conn.close()
```

Consumer: manual ack only after the DB write succeeds. Set `basic_qos(prefetch_count=N)` sized to your DB pool.

## SQS example (Python, boto3)

```python
# scripts/queues/sqs_sender.py
import json, boto3

sqs = boto3.client('sqs', region_name='us-east-1')
queue_url = 'https://sqs.us-east-1.amazonaws.com/123456789012/cdr-ingest'
sqs.send_message(QueueUrl=queue_url,
                 MessageBody=json.dumps({"event_id": "e-1", "type": "call.completed"}),
                 MessageGroupId='acme')  # omit for standard queues
```

Use FIFO queues when order per tenant/call matters. Set visibility timeout longer than your maximum processing time; otherwise duplicate processing is guaranteed.

## Kafka example (Python, confluent-kafka)

```python
# scripts/queues/kafka_producer.py
import json
from confluent_kafka import Producer

p = Producer({'bootstrap.servers': 'kafka-1:9092,kafka-2:9092'})
p.produce('voip.cdr',
          key='call-1001@example.com',   # partitioning + ordering key
          value=json.dumps({"event_id": "e-1", "type": "call.completed"}),
          callback=lambda err, msg: print(err) if err else None)
p.flush()
```

Consumer: commit offsets after processing (or use transactions for exactly-once *within Kafka*). Keep partition count high enough for parallelism but not so high that rebalancing hurts.

## Bridging SIP platforms to queues

| Source | Integration |
|---|---|
| FreeSWITCH | `mod_json_cdr` writes files → filebeat/fluentbit → queue; or `mod_event_socket` ESL script publishes directly; or `mod_kafka`/HTTP API module if available |
| Kamailio | `acc` JSON/CDR → syslog/HTTP → queue; `rabbitmq` / `kafka` modules (where built); `event_route` to publish events |
| LiveKit | Webhooks (JWT-verified) → HTTP endpoint → queue; Egress completion events |
| Asterisk | `cdr.conf` / `cel` → aggregator → queue |

## Failure handling checklist

- Persistent messages / durable queues / replication enabled.
- DLQ + alert on depth > 0.
- Consumer idempotency by event ID.
- Backpressure: if queue depth grows, do not block call setup — drop or sample non-critical telemetry.
- Schema versioning; consumers ignore unknown fields.
- Never put SRTP keys, passwords or full SIP bodies containing PII into a shared topic without a need and policy.
