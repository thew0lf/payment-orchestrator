package io.payorch.core

import org.springframework.boot.autoconfigure.SpringBootApplication
import org.springframework.boot.context.properties.ConfigurationPropertiesScan
import org.springframework.boot.runApplication
import org.springframework.scheduling.annotation.EnableScheduling

/** The payments core: the public API, the payment state machine, the ledger and the outbox. */
@SpringBootApplication
@ConfigurationPropertiesScan
@EnableScheduling
class PaymentsCoreApplication

fun main(args: Array<String>) {
    // Every timestamp in logs and audit records is UTC (PCI DSS 10.6).
    java.util.TimeZone.setDefault(java.util.TimeZone.getTimeZone("UTC"))
    runApplication<PaymentsCoreApplication>(*args)
}
