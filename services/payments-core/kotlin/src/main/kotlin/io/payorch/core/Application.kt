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
    runApplication<PaymentsCoreApplication>(*args)
}
