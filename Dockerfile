# One service: Django serves the API and the built React app.
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PORT=8000
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ ./
COPY --from=web /web/dist /app/frontend/dist
# One worker so the in-process cache is shared; threads cover concurrent requests.
CMD gunicorn config.wsgi --bind 0.0.0.0:$PORT --workers 1 --threads 8 --timeout 120
