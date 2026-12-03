# The jar is built before the image, with Gradle's dependency cache:
#   (cd services/payments-core/kotlin && ./gradlew bootJar -x test) && mkdir -p deploy/docker/dist \
#     && cp services/payments-core/kotlin/build/libs/payments-core-*[!n].jar deploy/docker/dist/payments-core.jar
FROM gcr.io/distroless/java25-debian13:nonroot
COPY deploy/docker/dist/payments-core.jar /app.jar
USER 65532:65532
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=75", "-Duser.timezone=UTC", "-jar", "/app.jar"]
