FROM eclipse-temurin:25-jdk AS build
WORKDIR /src
COPY contracts/proto contracts/proto
COPY services/payments-core/kotlin services/payments-core/kotlin
WORKDIR /src/services/payments-core/kotlin
RUN --mount=type=cache,target=/root/.gradle ./gradlew --no-daemon bootJar -x test && cp build/libs/payments-core-*.jar /app.jar

FROM gcr.io/distroless/java25-debian13:nonroot
COPY --from=build /app.jar /app.jar
USER 65532:65532
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=75", "-jar", "/app.jar"]
