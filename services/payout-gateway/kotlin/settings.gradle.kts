pluginManagement {
    repositories {
        mavenCentral()
        gradlePluginPortal()
    }
    // Resolve plugins from their Maven Central modules, so a build needs only Maven Central.
    resolutionStrategy {
        eachPlugin {
            when (requested.id.id) {
                "org.springframework.boot" -> useModule("org.springframework.boot:spring-boot-gradle-plugin:${requested.version}")
                "com.google.protobuf" -> useModule("com.google.protobuf:protobuf-gradle-plugin:${requested.version}")
            }
        }
    }
}

rootProject.name = "payout-gateway"
