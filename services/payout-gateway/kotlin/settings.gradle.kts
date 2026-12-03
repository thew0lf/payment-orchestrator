pluginManagement {
    repositories {
        mavenCentral()
        // Google's mirror of Maven Central, for when Central answers not found under load.
        maven("https://maven-central.storage-download.googleapis.com/maven2/")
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
