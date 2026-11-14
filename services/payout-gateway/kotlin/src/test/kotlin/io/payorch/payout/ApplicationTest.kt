package io.payorch.payout

import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.context.SpringBootTest

@SpringBootTest(properties = ["payorch.grpc-port=0"])
class ApplicationTest {
    @Autowired lateinit var server: GrpcServer

    @Test
    fun `the service starts with the bundled cutoffs and serves gRPC`() {
        assertTrue(server.isRunning)
    }
}
