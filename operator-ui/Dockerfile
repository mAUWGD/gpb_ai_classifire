FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html vite.config.js ./
COPY src ./src
COPY public ./public
RUN npm run build

FROM nginx:1.28-alpine
ENV BACKEND_URL=http://api:8000 DEMO_SITE_URL=https://localhost:5173/ OPERATOR_UI_TOKEN=dev-operator
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
