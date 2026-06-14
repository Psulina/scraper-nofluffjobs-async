import asyncio
import redis.asyncio as aioredis
import aiohttp
import random
import re
from bs4 import BeautifulSoup
from motor.motor_asyncio import AsyncIOMotorClient
from datetime import datetime, timezone

# Globalna nazwa klucza kolejki w Redis, z której wszystkie procesy pobierają zadania.
QUEUE_NAME = "pracuj_jobs"

def clean_html_section(soup_element):
    """
    FUNKCJA POMOCNICZA DO OCZYSZCZANIA KODU HTML.
    
    PO CO? Strony internetowe są pełne śmieci: skryptów, stylów CSS i ikon. 
    Ta funkcja wycina te elementy przed zapisem do bazy danych. 
    Dzięki temu oszczędzamy miejsce w MongoDB, a opis oferty zawiera wyłącznie czystą treść.
    """
    if not soup_element:
        # Zabezpieczenie: jeśli dana sekcja nie istnieje na stronie, zwracamy domyślny akapit HTML
        return "<p class='text-muted'>Brak danych.</p>"
    
    # 1. Usuwamy ikony SVG oraz elementy tekstowe-śmieci (np. przyciski interaktywne)
    for junk in soup_element.find_all(['button', 'span', 'a', 'svg']):
        if junk.name == 'svg':
            # .decompose() fizycznie i całkowicie wycina element z drzewa dokumentu HTML
            junk.decompose()
        elif junk.string and re.search(r'(pokaż|tłumaczenie|ukryj)', junk.string, re.IGNORECASE):
            # Wyrażeniem regularnym szukamy i kasujemy napisy typu "Pokaż więcej" lub "Ukryj"
            junk.decompose()
        
    # 2. Czyścimy style inline oraz techniczne atrybuty wygenerowane przez framework Angular
    for tag in soup_element.find_all(True):
        if tag.has_attr('style'):
            del tag['style'] # Kasujemy style CSS, żeby tekst na naszym froncie dopasował się do naszego wyglądu
        # NoFluffJobs używa Angulara, który dodaje do tagów atrybuty np. _ngcontent-c12. Filtrujemy je i usuwamy.
        tag.attrs = {k: v for k, v in tag.attrs.items() if not k.startswith('_ng')}
    
    # 3. Usuwamy zbędne łamania linii <br>, które mogłyby popsuć estetykę tekstu w aplikacji webowej
    for br in soup_element.find_all('br'):
        br.decompose()
        
    # Zamieniamy oczyszczony obiekt BeautifulSoup z powrotem na czysty tekst (kod HTML)
    return str(soup_element)

def parse_html(html_content, url):
    """
    WYMAGANIE PROJEKTU: SELEKCJA I STRUKTURYZACJA DANYCH.
    
    PO CO? Ta funkcja bierze surowy kod HTML pobrany z sieci i wyciąga z niego 
    konkretne informacje o ofercie pracy, układając je w słownik gotowy dla MongoDB.
    """
    # BeautifulSoup buduje w pamięci drzewo obiektów z kodu HTML, ułatwiając nawigację
    soup = BeautifulSoup(html_content, 'html.parser')
    try:
        # Każde wyszukiwanie posiada zabezpieczenie (if) na wypadek, gdyby na stronie zabrakło tagu
        title = soup.find('h1').text.strip() if soup.find('h1') else "Brak tytułu"
        company = (soup.find('a', id='postingCompanyUrl') or soup.find('h2')).text.strip() if soup.find('h2') else "Brak firmy"
        
        salary = "Nie podano"
        # Szukamy klasy, która w swojej nazwie zawiera słowo 'salary' (niezależnie od wielkości liter)
        salary_box = soup.find(class_=lambda x: x and 'salary' in str(x).lower())
        if salary_box:
            h4 = salary_box.find('h4')
            if h4 and h4.contents:
                # Wyciągamy tekst pensji i podmieniamy twarde spacje (\xa0) na zwykłe spacje
                salary = h4.contents[0].string.strip().replace("\xa0", " ")
        
        # --- BLOK METADANYCH (Kategoria, Poziom, Lokalizacja) ---
        # Używamy selektorów CSS (.select_one), aby precyzyjnie namierzyć znaczniki w strukturze
        category_tag = soup.select_one('common-posting-cat-tech a[data-cy="JobOffer_Category"]')
        category = category_tag.text.strip() if category_tag else "Nie podano"
        
        seniority_tag = soup.select_one('common-posting-seniority span')
        seniority = seniority_tag.text.strip() if seniority_tag else "Nie podano"
        
        # Logika wyciągania lokalizacji – sprawdzamy różne komponenty, bo NoFluffJobs zmienia strukturę zależnie od oferty
        location = "Nie podano"
        loc_component = soup.select_one('common-posting-locations') or soup.select_one('common-posting-locations-provinces') or soup.select_one('common-posting-header')
        
        if loc_component:
            raw_loc_text = loc_component.get_text(separator=" ", strip=True)
            if "Lokalizacje:" in raw_loc_text:
                location = raw_loc_text.split("Lokalizacje:")[0].strip()
            else:
                location = raw_loc_text.split("arrow_drop_down")[0].strip()
        
        # Jeśli powyższe zawiodło, sprawdzamy selektory dla widoku mobilnego strony
        if location == "Nie podano" or location == "":
            remote_tag = soup.select_one('[data-cy="location_mobile_remote"]')
            pin_tag = soup.select_one('[data-cy="location_mobile_pin"]')
            if remote_tag:
                location = remote_tag.get_text(separator=" ", strip=True)
            elif pin_tag:
                location = pin_tag.get_text(separator=" ", strip=True)

        # Czyszczenie tekstu lokalizacji z technicznych nazw ikon fontów (np. "room", "arrow_drop_down")
        location = location.replace("arrow_drop_down", "").replace("room", "").strip()
        if not location:
            location = "Nie podano"

        # Tryb pracy: przeszukujemy cały tekst strony pod kątem słów kluczowych
        work_type = "Stacjonarna"
        full_page_lower = soup.get_text().lower()
        if "zdalna" in full_page_lower or "remote" in full_page_lower or "zdalny" in full_page_lower:
            work_type = "Zdalna"
        elif "hybrydowa" in full_page_lower or "hybrid" in full_page_lower or "hybrydowy" in full_page_lower:
            work_type = "Hybrydowa"

        # WYRAŻENIA REGULARNE (Regex): Szukamy daty ważności ogłoszenia na podstawie wzorców tekstowych
        expiration_date = "Nie podano"
        page_text = soup.get_text(separator=" ", strip=True).replace("\xa0", " ")
        # Szukamy frazy "Oferta ważna do:" i pobieramy tekst, który następuje po niej
        match = re.search(r'Oferta ważna do:\s*([^)]+\))', page_text)
        if match:
            expiration_date = match.group(1).strip()
        else:
            # Alternatywny wzorzec: szukamy daty w formacie DD.MM.RRRR po tekście
            match_alt = re.search(r'Oferta ważna do:\s*(\d{2}\.\d{2}\.\d{4})', page_text)
            if match_alt:
                expiration_date = match_alt.group(1).strip()

        # Zabezpieczenie przed wyciągnięciem zbyt długiego bloku tekstu
        if len(expiration_date) > 40:
            expiration_date = expiration_date.split(")")[0].strip() + ")" if ")" in expiration_date else expiration_date[:10].strip()
        # --- KONIEC BLOKU METADANYCH ---

        # Pobieranie list technologii (Must Have / Nice to Have) za pomocą selektorów atrybutów CSS sekcji
        must_have = [t.text.strip() for t in soup.select('section[branch="musts"] li')]
        nice_to_have = [t.text.strip() for t in soup.select('section[branch="nices"] li')]

        # Funkcje wewnętrzne ułatwiające szukanie powtarzalnych sekcji na stronie po ich nagłówkach tekstowych
        def get_section_by_header(header_text):
            header = soup.find(lambda tag: tag.name in ['h2', 'h3'] and header_text in tag.get_text())
            return header.parent if header else None

        def get_about_company_content():
            company_container = soup.find(id='posting-company')
            if not company_container:
                return ""
            ul_element = company_container.find('ul', class_='list-group')
            ul_html = clean_html_section(ul_element) if ul_element else ""
            content_article = company_container.find('article', class_='tw-p-5')
            article_html = clean_html_section(content_article) if content_article else ""
            return f"{ul_html} {article_html}"

        req_section = soup.select_one('section[data-cy-section="JobOffer_Requirements"]')
        benefits_section = get_section_by_header("Benefity")
        perks_section = get_section_by_header("Udogodnienia w biurze")
        details_html = f"{clean_html_section(benefits_section)} {clean_html_section(perks_section)}"

        # Zwracamy ustrukturyzowany dokument JSON, idealnie dopasowany do zapisu w MongoDB
        return {
            "url": url, 
            "title": title, 
            "company": company, 
            "salary": salary,
            "category": category,          
            "seniority": seniority,        
            "work_type": work_type,
            "location": location,
            "expiration_date": expiration_date,  
            "must_have": must_have,
            "nice_to_have": nice_to_have,
            "req_description": clean_html_section(req_section),
            "job_description": clean_html_section(soup.select_one('section[data-cy-section="JobOffer_Project"]')),
            "tasks": clean_html_section(soup.select_one('section[data-cy-section="JobOffer_DailyTasks"]')),
            "details": details_html,
            "about_company": get_about_company_content(),
            "status": "active",
            "last_seen": datetime.now(timezone.utc) # Znacznik czasu zapisu w standardzie strefy czasowej UTC
        }
    except Exception as e:
        print(f"[Błąd Parsowania]: {e}")
        return None

async def fetch_job_details(session, url):
    """
    ASYNCHRONICZNE ŻĄDANIE SIECIOWE HTTP GET.
    
    PO CO? `async def` sprawia, że ta funkcja jest korutyną. Słowo `await` przy session.get() 
    nakazuje programowi: "Wystrzel zapytanie sieciowe po HTML i zamiast czekać bezczynnie 
    na odpowiedź serwera, odblokuj procesor dla innych zadań w tle". 
    To eliminuje zjawisko blokowania wątku na operacjach wejścia/wyjścia (I/O-bound).
    """
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    try:
        # async with gwarantuje automatyczne i asynchroniczne zamknięcie strumienia sieciowego po pobraniu danych
        async with session.get(url, headers=headers, timeout=15) as response:
            # await response.text() asynchronicznie czyta strumień tekstowy kodu HTML ze skarpowanej strony
            return (await response.text(), response.status)
    except Exception as e: 
        print(f"[Błąd sieci] Nie udało się pobrać {url}: {e}")
        return None, 500

async def worker_loop(worker_id):
    """
    GŁÓWNA ASYNCHRONICZNA PĘTLA ROBOCZA PRACOWNIKA.
    
    PO CO? To serce wykonawcze każdego procesu roboczego. Odpowiada za ciągłą komunikację 
    z bazami Redis oraz MongoDB w sposób nieblokujący, realizując architekturę kolejkową.
    """
    # Nawiązujemy asynchroniczne połączenie z Redisem – używamy nazwy hosta z sieci Dockera ('redis')
    r = await aioredis.from_url("redis://redis:6379")
    
    # Nawiązujemy asynchroniczne połączenie z MongoDB przy użyciu Motor (asynchroniczny klient Mongo)
    # Zwykły MongoClient zablokowałby pętlę zdarzeń asyncio podczas zapisu na dysk, Motor robi to asynchronicznie.
    mongo_client = AsyncIOMotorClient("mongodb://mongodb:27017")
    collection = mongo_client["scraper_database"]["jobs_collection"]
    
    # Otwieramy jedną sesję kliencką HTTP (ClientSession) wielokrotnego użytku dla całego workera (Connection Pooling)
    async with aiohttp.ClientSession() as session:
        while True:
            # RPOP: Pobieramy i usuwamy element z końca listy (kolejki) w bazie Redis.
            # Ta operacja w Redisie jest atomowa – gwarantuje, że dwa procesy nigdy nie pobiorą tego samego linku.
            url_bytes = await r.rpop(QUEUE_NAME)
            
            if url_bytes is None:
                # Jeśli kolejka w Redis jest pusta, usypiamy pętlę asynchronicznie na 5 sekund,
                # oddając moc procesora innym procesom, i po przebudzeniu sprawdzamy ponownie.
                await asyncio.sleep(5)
                continue
            
            # Dekodujemy link z bajtów na tekst UTF-8 i usuwamy ukośnik z końca adresu
            url = url_bytes.decode('utf-8').rstrip('/')
            
            # Pobieramy kod HTML strony (wywołanie asynchroniczne – await)
            html_content, status_code = await fetch_job_details(session, url)
            
            if status_code == 200 and html_content:
                # Parsowanie HTML to operacja procesora (CPU-bound) – wykonuje się synchronicznie
                data = parse_html(html_content, url)
                if data:
                    # Szukamy w MongoDB, czy oferta o tym adresie URL już u nas istnieje (zapobieganie duplikatom)
                    existing = await collection.find_one({"url": url})
                    
                    if existing:
                        # UPSERT: Jeśli ogłoszenie istnieje, aktualizujemy je za pomocą operatora $set
                        await collection.update_one({"url": url}, {"$set": data})
                        # .incr() atomowo podbija licznik statystyk w Redis o 1 (oferty zaktualizowane)
                        await r.incr("scraper:stats:existing")
                    else:
                        # Jeśli to nowa oferta, wstawiamy cały nowy dokument do bazy danych
                        await collection.insert_one(data)
                        await r.incr("scraper:stats:new")
                    
                    # Podbijamy ogólne liczniki postępu w Redis, z których aplikacja Flask buduje pasek postępu
                    await r.incr("scraper:stats:found")
                    await r.incr("scraper:processed_count")
                    print(f"[Worker {worker_id}] Przetworzono pomyślnie: {url}")
            else:
                # KROK ZABEZPIECZAJĄCY INTEGRALNOŚĆ PANELU: Jeśli strona zwróci błąd sieciowy lub 404, 
                # i tak podbijamy licznik 'processed_count'. Gdybyśmy tego nie zrobili, licznik postępu 
                # we Flasku nigdy nie dobiłby do 100% i pasek ładowania użytkownika zaciąłby się w miejscu.
                await r.incr("scraper:processed_count")
            
            # MECHANIAM ANTY-BANNINGU (Polityka grzecznościowa bota):
            # Usypiamy asynchronicznie proces na losowy czas z przedziału 0.5 - 1.5 sekundy.
            # Dzięki temu zapytania nie lecą sztywno jak z karabinu maszynowego, co chroni nasze IP 
            # przed zablokowaniem (Wykryciem przez firewall / Rate Limiting portalu NoFluffJobs).
            await asyncio.sleep(random.uniform(0.5, 1.5))

def run_worker(worker_id):
    """
    PUNKT WEJŚCIA DLA MECHANIZMU WIELOPROCESOWOŚCI.
    
    PO CO? Tę funkcję wywołuje skrypt main.py za pomocą biblioteki `multiprocessing`.
    Ta funkcja fizycznie budzi się na osobnym rdzeniu procesora i jej jedynym zadaniem jest
    uruchomienie i zarządzanie asynchroniczną pętlą zdarzeń (`asyncio.run`) dla tego procesu.
    """
    try:
        # asyncio.run() inicjalizuje pętlę zdarzeń (Event Loop) wewnątrz niezależnego procesu systemowego.
        # W tym momencie proces wchodzi w tryb nieblokującej wielozadaniowości asynchronicznej.
        asyncio.run(worker_loop(worker_id))
    except KeyboardInterrupt:
        # Przechwytujemy Ctrl+C, żeby proces wyłączył się czysto bez sypania błędami crashu w konsoli
        print(f"[Proces {worker_id}] Zatrzymano przez użytkownika.")
    except Exception as e:
        # Przechwycenie błędów krytycznych: informacja trafia do logów, a nadrzędny proces-manager
        # z pliku main.py natychmiast zauważy, że ten wątek padł i zrestartuje go, zapewniając Auto-Healing.
        print(f"[Proces {worker_id}] Wystąpił błąd krytyczny: {e}")