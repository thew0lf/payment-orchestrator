# The jar is built before the image, with Gradle's dependency cache:
#   (cd services/payout-gateway/kotlin && ./gradlew bootJar -x test) && mkdir -p deploy/docker/dist \
#     && cp services/payout-gateway/kotlin/build/libs/payout-gateway-*[!n].jar deploy/docker/dist/payout-gateway.jar
FROM gcr.io/distroless/java25-debian13:nonroot
COPY deploy/docker/dist/payout-gateway.jar /app.jar
USER 65532:65532
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=75", "-Duser.timezone=UTC", "-jar", "/app.jar"]
