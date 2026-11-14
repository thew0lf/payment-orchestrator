import java.time.Duration
import com.google.protobuf.gradle.id
import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import org.springframework.boot.gradle.plugin.SpringBootPlugin

plugins {
    kotlin("jvm") version "2.4.21"
    kotlin("plugin.spring") version "2.4.21"
    id("org.springframework.boot") version "4.1.2"
    id("com.google.protobuf") version "0.10.1"
}

group = "io.payorch"
version = "0.1.0"

// Bytecode for Java 21 so it runs on the JDK 21 or 25 a builder has; CI builds and tests on 25.
java {
    sourceCompatibility = JavaVersion.VERSION_21
    targetCompatibility = JavaVersion.VERSION_21
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_21)
        freeCompilerArgs.addAll("-Xjsr305=strict")
        allWarningsAsErrors.set(true)
    }
}

repositories {
    mavenCentral()
    maven("https://maven-central.storage-download.googleapis.com/maven2/")
}

val grpcVersion = "1.85.1"
val protobufVersion = "4.36.2"

dependencies {
    implementation(platform(SpringBootPlugin.BOM_COORDINATES))
    implementation(platform("io.grpc:grpc-bom:$grpcVersion"))

    implementation("org.springframework.boot:spring-boot-starter-webmvc")
    implementation("org.springframework.boot:spring-boot-starter-jdbc")
    implementation("org.springframework.boot:spring-boot-starter-flyway")
    implementation("org.springframework.boot:spring-boot-starter-actuator")
    implementation("org.springframework.boot:spring-boot-starter-jackson")
    implementation("tools.jackson.module:jackson-module-kotlin")
    implementation("org.flywaydb:flyway-database-postgresql")
    implementation("org.jetbrains.kotlin:kotlin-reflect")
    implementation("org.apache.kafka:kafka-clients")
    implementation("com.nimbusds:nimbus-jose-jwt:10.10")
    implementation("io.temporal:temporal-sdk:1.40.0")
    runtimeOnly("org.postgresql:postgresql")

    implementation("io.grpc:grpc-protobuf")
    implementation("io.grpc:grpc-stub")
    runtimeOnly("io.grpc:grpc-netty-shaded")
    implementation("com.google.protobuf:protobuf-java:$protobufVersion")

    testImplementation("org.springframework.boot:spring-boot-starter-test")
    testImplementation("org.springframework.boot:spring-boot-starter-webmvc-test")
    testImplementation("io.grpc:grpc-inprocess")
    testImplementation("io.temporal:temporal-testing:1.40.0")
    testImplementation("io.zonky.test:embedded-postgres:2.2.2")
    testRuntimeOnly("org.junit.platform:junit-platform-launcher")
}

// The OpenAPI document the permission guard reads, packaged into the jar.
tasks.processResources {
    from("../../../contracts/openapi") { include("payment-orchestrator.v1.yaml"); into("openapi") }
}

// Java and gRPC stubs for the platform's service contracts, straight from contracts/proto.
sourceSets {
    main { proto { srcDir("../../../contracts/proto") } }
}

protobuf {
    protoc { artifact = "com.google.protobuf:protoc:$protobufVersion" }
    plugins { id("grpc") { artifact = "io.grpc:protoc-gen-grpc-java:$grpcVersion" } }
    generateProtoTasks {
        all().configureEach { plugins { maybeCreate("grpc").option("@generated=omit") } }
    }
}

tasks.test {
    useJUnitPlatform()
    // A test that hangs fails with its thread dump instead of holding the build.
    systemProperty("junit.jupiter.execution.timeout.default", "3m")
    systemProperty("junit.jupiter.execution.timeout.thread.mode.default", "SEPARATE_THREAD")
    timeout.set(Duration.ofMinutes(20))
    testLogging { events("started", "failed"); exceptionFormat = org.gradle.api.tasks.testing.logging.TestExceptionFormat.FULL }
}
