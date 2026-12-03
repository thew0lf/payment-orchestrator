package io.payorch.payout

import org.apache.kafka.clients.producer.KafkaProducer
import org.apache.kafka.clients.producer.ProducerConfig
import org.apache.kafka.clients.producer.ProducerRecord
import org.apache.kafka.common.serialization.StringSerializer
import org.slf4j.LoggerFactory
import org.springframework.jdbc.core.simple.JdbcClient
import org.springframework.transaction.support.TransactionTemplate
import tools.jackson.databind.json.JsonMapper
import java.io.File
import java.time.OffsetDateTime
import java.util.Properties
import java.util.concurrent.TimeUnit

/** Where published events go: Kafka in a cluster, a JSON lines file on a laptop. */
fun interface EventSink {
    fun publish(key: String, value: String)
}

class FileSink(path: String) : EventSink {
    private val file = File(path)

    @Synchronized
    override fun publish(key: String, value: String) = file.appendText(value + "\n")
}

/**
 * Kafka with all-replica acknowledgement and idempotent production, waiting for each send. TLS and
 * SCRAM-SHA-512 match the brokers the ingester uses.
 */
class KafkaSink(brokers: String, private val topic: String, tls: Boolean, username: String?, password: String?) : EventSink, AutoCloseable {
    private val producer = KafkaProducer<String, String>(
        Properties().apply {
            put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, brokers)
            put(ProducerConfig.ACKS_CONFIG, "all")
            put(ProducerConfig.ENABLE_IDEMPOTENCE_CONFIG, true)
            put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, StringSerializer::class.java)
            put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, StringSerializer::class.java)
            if (!username.isNullOrBlank()) {
                put("security.protocol", if (tls) "SASL_SSL" else "SASL_PLAINTEXT")
                put("sasl.mechanism", "SCRAM-SHA-512")
                put("sasl.jaas.config", "org.apache.kafka.common.security.scram.ScramLoginModule required username=\"$username\" password=\"$password\";")
            } else if (tls) {
                put("security.protocol", "SSL")
            }
        },
    )

    override fun publish(key: String, value: String) {
        producer.send(ProducerRecord(topic, key, value)).get(10, TimeUnit.SECONDS)
    }

    override fun close() = producer.close()
}

/**
 * The transactional outbox's other half. Rows are claimed with FOR UPDATE SKIP LOCKED, so replicas
 * share the work; each is published as an event envelope keyed by its aggregate, then marked
 * published in the same transaction. A crash between publish and commit publishes that event again:
 * delivery is at least once, and consumers deduplicate on eventId.
 */
class OutboxPublisher(private val db: JdbcClient, private val tx: TransactionTemplate, private val sink: EventSink, private val producer: String) {
    private val log = LoggerFactory.getLogger(javaClass)
    private val json = JsonMapper()

    fun publishBatch(limit: Int = 200): Int = tx.execute<Int> {
        val rows = db.sql(
            """select id, event_id, tenant_id, aggregate_type, aggregate_id, event_type, payload::text as payload, created_at
               from outbox where published_at is null order by id limit ? for update skip locked""",
        ).param(limit).query { rs, _ ->
            val type = rs.getString("event_type")
            Triple(
                rs.getLong("id"), rs.getString("aggregate_id"),
                linkedMapOf(
                    "eventId" to rs.getString("event_id"), "eventType" to type, "schemaVersion" to 1,
                    "tenant" to mapOf("tenantId" to rs.getString("tenant_id")),
                    "aggregateType" to (rs.getString("aggregate_type").ifBlank { type.substringBefore('.') }),
                    "aggregateId" to rs.getString("aggregate_id"), "aggregateSequence" to rs.getLong("id"),
                    "occurredAt" to rs.getObject("created_at", OffsetDateTime::class.java).toInstant().toString(),
                    "producer" to producer, "body" to json.readTree(rs.getString("payload")),
                ),
            )
        }.list()
        rows.forEach { (_, key, envelope) -> sink.publish(key, json.writeValueAsString(envelope)) }
        if (rows.isNotEmpty()) {
            db.sql("update outbox set published_at = now() where id = any(?)").param(rows.map { it.first }.toTypedArray()).update()
        }
        rows.size
    }

    /** Drains the outbox; a failure leaves the rest for the next run. */
    fun drain(): Int {
        var total = 0
        try {
            while (true) {
                val n = publishBatch()
                total += n
                if (n == 0) break
            }
        } catch (e: Exception) {
            log.warn("outbox publish stopped after {}: {}", total, e.message)
        }
        return total
    }
}

/** Picks the event sink from the environment and publishes the outbox on a fixed delay. */
@org.springframework.context.annotation.Configuration
class OutboxWiring {
    @org.springframework.context.annotation.Bean(destroyMethod = "")
    fun eventSink(env: org.springframework.core.env.Environment): EventSink {
        val brokers = env.getProperty("KAFKA_BROKERS")
        return if (brokers.isNullOrBlank()) {
            FileSink(env.getProperty("EVENTS_FILE", "events.jsonl"))
        } else {
            KafkaSink(brokers, env.getProperty("KAFKA_TOPIC", "payorch.events.v1"), env.getProperty("KAFKA_TLS", "true").toBoolean(), env.getProperty("KAFKA_USERNAME"), env.getProperty("KAFKA_PASSWORD"))
        }
    }

    @org.springframework.context.annotation.Bean
    fun outboxPublisher(db: JdbcClient, tx: TransactionTemplate, sink: EventSink, env: org.springframework.core.env.Environment) =
        OutboxPublisher(db, tx, sink, env.getProperty("spring.application.name", "payorch"))

    @org.springframework.context.annotation.Bean
    fun outboxSchedule(publisher: OutboxPublisher) = OutboxSchedule(publisher)
}

class OutboxSchedule(private val publisher: OutboxPublisher) {
    @org.springframework.scheduling.annotation.Scheduled(fixedDelayString = "\${payorch.outbox-every:1s}")
    fun run() {
        publisher.drain()
    }
}
