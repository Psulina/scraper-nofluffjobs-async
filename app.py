import threading
from flask import Flask, render_template, redirect, url_for, jsonify
from pymongo import MongoClient
import redis

app = Flask(__name__)

# Konfiguracja MongoDB – łączymy się synchronicznie, ponieważ Flask działa w architekturze
# żądanie-odpowiedź i potrzebuje bazy do szybkiego renderowania szablonów HTML.
mongo_client = MongoClient("mongodb://mongodb:27017")
db = mongo_client["scraper_database"]
collection = db["jobs_collection"]

# Konfiguracja Redis – służy do odczytywania liczników na żywo dla paska postępu
r_client = redis.Redis(host='redis', port=6379, db=0)

# SŁOWNIK STANU: Globalny obiekt przechowujący aktualny stan działania scrapowania.
# Te dane są dynamicznie modyfikowane przez wątek tła i odczytywane przez trasę /get-status.
scraping_status = {"running": False, "message": "Gotowy", "progress": 0}

def run_scraper_process():
    """
    PROCES TŁA (Wątek pobierania).
    Wywoływany asynchronicznie, by nie zamrozić serwera Flask (żeby strona WWW ciągle działała).
    """
    global scraping_status
    try:
        # Krok 1: Zmieniamy status wizualny na stronie
        scraping_status = {"running": True, "message": "Uruchamianie Playwright i zbieranie linków...", "progress": 10}
        
        # Krok 2: Importujemy i odpalamy managera, który pobierze listę linków z API i wrzuci je do bazy Redis.
        # Robimy import lokalny (wewnątrz funkcji), aby uniknąć problemu cyklicznych importów w Pythonie.
        from manager import auto_populate_queue
        auto_populate_queue("frontend") 

        # Krok 3: Kiedy manager skończy pracę, przekazuje pałeczkę silnikowi wieloprocesowemu.
        # Nie ustawiamy paska na sztywno, bo /get-status sam wyliczy postęp na podstawie zrobionych ofert.
        scraping_status["message"] = "Silnik wieloprocesowy przetwarza oferty..."
        
    except Exception as e:
        # Awaria: w razie błędu resetujemy stan i przekazujemy komunikat o błędzie na front strony
        scraping_status = {"running": False, "message": f"Błąd: {str(e)}", "progress": 0}

@app.route('/')
def index():
    """
    STRONA GŁÓWNA (Dashboard).
    Pobiera wszystkie oferty z MongoDB i dzieli je na aktywne i archiwalne,
    a następnie przekazuje do szablonu Jinja2 (index.html).
    """
    # Wyciągamy z bazy listy ofert w formie słowników Pythona
    active_jobs = list(collection.find({"status": "active"}))
    archived_jobs = list(collection.find({"status": "inactive"}))
    
    # Agregujemy szybkie statystyki globalne bazy danych na potrzeby bocznego panelu (Widgetu)
    stats = {
        "total": collection.count_documents({}),
        "active": len(active_jobs),
        "archived": len(archived_jobs)
    }
    return render_template('index.html', active_jobs=active_jobs, archived_jobs=archived_jobs, stats=stats)

@app.route('/start-scraping')
def start_scraping():
    """
    ENDPOINT STARTU: Uruchamia skrypt zbierający.
    """
    global scraping_status
    if not scraping_status["running"]:
        # CZYSTKA SESJI: Przed każdym nowym uruchomieniem kasujemy stare liczniki z bazy Redis,
        # dzięki temu nowa sesja zaczyna naliczanie od zera, a użytkownik widzi pusty pasek postępu.
        r_client.delete(
            "scraper:stats:found", 
            "scraper:stats:new", 
            "scraper:stats:existing", 
            "stats:archived",
            "scraper:processed_count",
            "scraper:total_jobs" 
        )
        
        scraping_status = {"running": True, "message": "Inicjalizacja...", "progress": 5}
        
        # WIELOWĄTKOWOŚĆ (Threading): Odpalamy zbieranie w osobnym wątku Pythona (Thread).
        # Gdybyśmy wywołali funkcję normalnie, serwer Flask zablokowałby się na kilkanaście minut, 
        # a strona WWW przestałaby odpowiadać (wyrzuciłoby błąd Timeout). Wątek pozwala działać w tle.
        threading.Thread(target=run_scraper_process).start()
        return jsonify({"status": "started"})
        
    return jsonify({"status": "already_running"})

@app.route('/get-status')
def get_status():
    """
    ENDPOINT MONITORUJĄCY (Odpytywany przez JavaScript w tle strony co 1-2 sekundy).
    Odczytuje w locie dane liczbowe z pamięci RAM bazy Redis i wylicza procentowy postęp.
    """
    global scraping_status
    
    # Pobieramy z bazy Redis aktualne liczniki sesji. 
    # Jeśli klucz nie istnieje (bo skrypt dopiero rusza), dajemy domyślne 0 za pomocą operatora `or`.
    found = int(r_client.get("scraper:stats:found") or 0)
    new = int(r_client.get("scraper:stats:new") or 0)
    existing = int(r_client.get("scraper:stats:existing") or 0)
    archived = int(r_client.get("stats:archived") or 0)
    
    summary_data = {
        "found": found, 
        "new": new, 
        "existing": existing, 
        "archived": archived
    }
    
    processed = int(r_client.get("scraper:processed_count") or 0)
    total = int(r_client.get("scraper:total_jobs") or 0)
    
    # Dynamiczne obliczanie paska postępu w trakcie działania systemu
    if scraping_status["running"]:
        if total > 0:
            # WZÓR: (Przetworzone oferty / Wszystkie oferty znalezione przez Managera) * 100
            percentage = int((processed / total) * 100)
            # Funkcja min(..., 100) gwarantuje, że pasek nie wyskoczy ponad 100% z powodów zaokrągleń
            scraping_status["progress"] = min(percentage, 100)
            scraping_status["message"] = f"Przetwarzanie: {processed}/{total} ofert."
            
            # AUTOMATYCZNE WYŁĄCZENIE MONITORINGU: Jeśli przetworzono wszystkie zadania z kolejki,
            # przestawiamy flagę running na False, zatrzymując odpytywanie i kończąc sesję sukcesem.
            if processed >= total:
                scraping_status["running"] = False
                scraping_status["message"] = "Zakończono!"
                scraping_status["progress"] = 100
        else:
            # Jeśli manager jeszcze szuka ofert i total_jobs wynosi 0, pomijamy blok, 
            # aby uniknąć krytycznego błędu ZeroDivisionError (dzielenia przez zero).
            pass

    # Klonujemy słownik stanu i dołączamy podsumowanie liczbowe do wysłania na front strony
    response = scraping_status.copy()
    response["summary"] = summary_data
    return jsonify(response)

@app.route('/clear')
def clear_database():
    """
    CZYSZCZENIE SYSTEMU (Reset fabryczny aplikacji).
    Usuwa absolutnie wszystko z bazy danych MongoDB oraz czyści kolejki/statystyki w Redis.
    """
    collection.delete_many({}) # Usuwa wszystkie dokumenty z kolekcji ofert pracy
    r_client.delete("pracuj_jobs") # Kasuje kolejkę zadań
    r_client.delete(
        "scraper:stats:found", "scraper:stats:new", 
        "scraper:stats:existing", "stats:archived", 
        "scraper:processed_count", "scraper:total_jobs"
    )
    return redirect(url_for('index')) # Przekierowuje użytkownika z powrotem na odświeżoną stronę główną

if __name__ == '__main__':
    # KONFIGURACJA SIECIOWA I DOCKEROWA:
    # host='0.0.0.0' udostępnia aplikację na zewnątrz kontenera Dockera.
    # use_reloader=False wyłącza mechanizm podwójnego przeładowywania kodu Flaska.
    # Jest to krytyczne, ponieważ domyślny reloader Flaska odpala serwer dwa razy w tle, 
    # co na systemach Windows/Docker potrafi zablokować porty sieciowe lub zepsuć start wątków w tle.
    app.run(host='0.0.0.0', port=5000, debug=True, use_reloader=False)