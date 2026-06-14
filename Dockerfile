FROM python:3.11-slim

# Instalacja niezbędnych bibliotek systemowych do działania Playwright (Chromium) w Linuxie
RUN apt-get update && apt-get install -y \
    libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
    libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 \
    libasound2 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Instalacja bibliotek Pythona
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Pobranie binarnej wersji przeglądarki dla Playwright

# Skopiowanie reszty kodu aplikacji
COPY . .

# Informacja o porcie dla Flaska
EXPOSE 5000

# Komendę startową (CMD) pomijamy celowo - zostanie przekazana dynamicznie w docker-compose.yml