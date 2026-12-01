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

# The image is meant to run behind one reverse proxy (Railway): take the client IP
# for rate limiting from the last X-Forwarded-For entry. Set to 0 when exposed directly.
ENV TRUSTED_PROXY_HOPS=1

# Default port (Railway and other platforms override it with $PORT)
EXPOSE 8000

# Start the server
CMD uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}
