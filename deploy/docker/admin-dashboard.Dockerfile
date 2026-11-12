FROM node:24-alpine AS build
WORKDIR /src
COPY contracts/openapi contracts/openapi
COPY apps/admin-dashboard apps/admin-dashboard
WORKDIR /src/apps/admin-dashboard
RUN npm ci && npm run build

FROM gcr.io/distroless/nodejs24-debian12:nonroot
WORKDIR /app
COPY --from=build /src/apps/admin-dashboard/.next/standalone ./
COPY --from=build /src/apps/admin-dashboard/.next/static ./.next/static
ENV NODE_ENV=production PORT=3000 HOSTNAME=0.0.0.0
USER 65532:65532
CMD ["server.js"]
