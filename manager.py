import redis
import requests
from pymongo import MongoClient

def auto_populate_queue(category="frontend"):
    # Łączymy się z bazą Redis, która działa jako szybki broker wiadomości w pamięci RAM.
    # Używamy nazwy hosta 'redis', ponieważ tak nazywa się kontener w sieci Dockera.
    r = redis.Redis(host='redis', port=6379, db=0)
    
    # KLUCZOWE DLA INTERFEJSU: Resetujemy licznik do zera przed każdym nowym skrapowaniem.
    # Dzięki temu Flask wie, że zaczynamy od nowa i pasek postępu nie pokazuje starych danych.
    r.set("scraper:processed_count", 0)
    
    # Łączymy się z MongoDB – naszą główną, trwałą bazą danych, gdzie trzymamy całe oferty.
    # Ponownie: host 'mongodb' to nazwa kontenera z pliku docker-compose.
    mongo_client = MongoClient("mongodb://mongodb:27017")
    db = mongo_client["scraper_database"]      # Wybieramy bazę danych
    collection = db["jobs_collection"]          # Wybieramy konkretną tabelę (kolekcję)
    queue_name = "pracuj_jobs"                  # Nazwa naszej kolejki zadań w Redisie
    
    print(f"--- [Manager] Pobieram oferty dla: {category} ---")
    
    # Adres wewnętrznego API NoFluffJobs. Zamiast klikać na stronie, uderzamy prosto do źródła.
    api_url = "https://nofluffjobs.com/api/search/posting?salaryCurrency=PLN&salaryPeriod=month"
    
    # Payload to parametry, które wysyłamy do API – mówimy serwerowi, że chcemy np. ofert z frontendu
    # i prosimy o maksymalną paczkę 500 ofert na jednej stronie (żeby pobrać wszystko jednym rzutem).
    payload = {
        "rawSearch": f"category={category}",
        "page": 1,
        "pageSize": 500
    }
    
    # Nagłówki (Headers) są super ważne – udajemy w nich normalną przeglądarkę (User-Agent),
    # żeby serwer NoFluffJobs nas nie wykrył jako bota i nie zablokował nam dostępu.
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Content-Type": "application/json",
        "Referer": f"https://nofluffjobs.com/pl/{category}"
    }
    
    try:
        # Wysyłamy zapytanie POST do API z naszymi parametrami i nagłówkami.
        # Timeout=15 zabezpiecza program: jeśli serwer nie odpowie w 15 sekund, przerywamy, żeby nie zawiesić aplikacji.
        response = requests.post(api_url, json=payload, headers=headers, timeout=15)
        
        # Kod 200 oznacza, że serwer odebrał zapytanie i poprawnie odesłał nam dane.
        if response.status_code == 200:
            # Wyciągamy z formatu JSON listę surowych ogłoszeń (postings).
            postings = response.json().get("postings", [])
            
            # WYMAGANIE PROJEKTU (Przetwarzanie): Mapujemy surowe ID z API i sklejamy je w pełne linki URL.
            links = [f"https://nofluffjobs.com/pl/job/{job.get('id')}" for job in postings if job.get('id')]
            
            # DEDUPLIKACJA: Zamieniamy listę na set (zbiór), co automatycznie kasuje powtarzające się linki.
            # Następnie z powrotem robimy z tego zwykłą listę unikalnych adresów.
            unique_links = list(set(links))

            # Zapisujemy do Redisa całkowitą liczbę linków. To kluczowe dla paska postępu we Flasku,
            # bo silnik wie, do jakiej liczby ma dążyć (np. przetworzono 10 z 120 linków).
            r.set("scraper:total_jobs", len(unique_links))

            # WYMAGANIE PROJEKTU (Data Integrity / Samoleczenie danych): Automatyczna archiwizacja.
            # Szukamy w bazie MongoDB ofert, które mają status "active", ale ICH ADRESÓW URL NIE MA ($nin) 
            # na nowej liście pobranej przed chwilą z API (to oznacza, że pracodawca zamknął już ogłoszenie).
            # Jednym szybkim zapytaniem zmieniamy ich status na "inactive". Nie usuwamy ich z bazy, tylko archiwizujemy!
            result = collection.update_many(
                {"url": {"$nin": unique_links}, "status": "active"},
                {"$set": {"status": "inactive"}}
            )
            print(f"[Manager] Zarchiwizowano {result.modified_count} nieaktywnych ofert.")
            
            # Statystyki sesji: Wrzucamy do Redisa liczbę zarchiwizowanych ogłoszeń. 
            # Dzięki temu Flask w metodzie /get-status pobierze tę cyfrę i pokaże ją użytkownikowi po zakończeniu pracy.
            r.set("stats:archived", result.modified_count)

            # KOLEJKA ZADAŃ: Najpierw czyścimy starą, niedokończoną kolejkę w Redisie, żeby nie mieszać zadań.
            r.delete(queue_name)
            
            # Wrzucamy wszystkie unikalne linki do kolejki Redis za pomocą komendy LPUSH (Left Push).
            # Tworzy to strukturę kolejki FIFO/LIFO, z której nasze 4 procesy robocze będą jednocześnie podbierać zadania.
            for link in unique_links:
                r.lpush(queue_name, link)
            print(f"[Manager] Zaktualizowano kolejkę: {len(unique_links)} ofert.")
        else:
            print(f"[Manager] Błąd API: {response.status_code}")
    except Exception as e:
        # Obsługa błędów krytycznych (np. brak internetu, padnięta baza danych).
        # Dzięki temu blokowi try-except cały program nie wywali błędu w konsoli i się nie zawiesi.
        print(f"[Manager] Błąd krytyczny: {e}")

if __name__ == "__main__":
    auto_populate_queue("frontend")