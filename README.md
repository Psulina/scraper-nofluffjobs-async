# Wieloprocesowy i Asynchroniczny Scraper Ofert Pracy z Panelem Flask

Projekt zaawansowanego systemu do masowego pobierania, oczyszczania i strukturyzacji danych o ofertach pracy z portalu NoFluffJobs.

## 🚀 Kluczowe Cechy Architektury
* **Wieloprocesowość (`multiprocessing`):** Wykorzystanie wielu rdzeni procesora do równoległego parsowania danych i ominięcia blokady GIL w Pythonie. Imponuje mechanizmem **Auto-healingu** (samoleczenia procesów-workerów).
* **Asynchroniczność (`asyncio` & `aiohttp`):** Nieblokujące operacje wejścia/wyjścia (I/O-bound) podczas pobierania kodu HTML z sieci.
* **Architektura Kolejkowa (Redis):** Wykorzystanie pamięci RAM bazy Redis jako atomowej kolejki zadań FIFO.
* **Baza Dokumentowa (MongoDB):** Przechowywanie oczyszczonych, ustrukturyzowanych dokumentów JSON z ofertami pracy.
* **Konteneryzacja (Docker & Docker Compose):** Całe środowisko podzielone na mikroserwisy uruchamiane jedną komendą.

## 🛠️ Technologie
* Python 3
* Flask (Dashboard użytkownika + Live Stats)
* Redis (Kolejka i Liczniki)
* MongoDB + Motor (Baza danych)
* BeautifulSoup4 & Regex (Parsowanie i czyszczenie danych)
* Docker & Docker Compose

## 💻 Jak uruchomić?
Projekt został w pełni skonteneryzowany. Do uruchomienia wymagany jest jedynie zainstalowany Docker.

```bash
docker-compose up --build