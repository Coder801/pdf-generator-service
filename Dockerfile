FROM python:3.11-slim

# System libraries required by Chromium (Playwright)
RUN apt-get update && apt-get install -y \
    wget \
    gnupg \
    ca-certificates \
    fonts-liberation \
    libasound2 \
    libatk-bridge2.0-0 \
    libatk1.0-0 \
    libatspi2.0-0 \
    libcups2 \
    libdbus-1-3 \
    libdrm2 \
    libgbm1 \
    libgtk-3-0 \
    libnspr4 \
    libnss3 \
    libwayland-client0 \
    libxcomposite1 \
    libxdamage1 \
    libxfixes3 \
    libxkbcommon0 \
    libxrandr2 \
    xdg-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies first to cache this layer
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Download Chromium for Playwright
RUN playwright install chromium
RUN playwright install-deps chromium

# Copy the application code
COPY . .

# The image is meant to run on Railway: its edge proxy passes the client IP in X-Real-IP
# (and sends no X-Forwarded-For). Clear CLIENT_IP_HEADER when the container is exposed
# directly, otherwise clients could forge the header to dodge the rate limit.
# Logs are one JSON object per line, which Railway turns into searchable attributes.
ENV CLIENT_IP_HEADER=X-Real-IP \
    LOG_FORMAT=json

# Default port (Railway and other platforms override it with $PORT)
EXPOSE 8000

# Start the server
CMD uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}
