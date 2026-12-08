FROM node:22-alpine AS build

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY . .

ARG VITE_API_BASE_URL=/api
ARG VITE_APP_MODE=production
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL \
    VITE_APP_MODE=$VITE_APP_MODE

RUN npm run build && node scripts/render-nginx-conf.mjs --api-base-url "$VITE_API_BASE_URL" --out /app/dist-nginx.conf

FROM nginx:1.27-alpine

COPY --from=build /app/dist-nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
