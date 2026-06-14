import multiprocessing
import time
from engine import run_worker

def run_multiprocessing_engine():
    # WYMAGANIE PROJEKTU (Skalowalność): Definiujemy liczbę równoległych procesów.
    # Warto wspomnieć prowadzącemu, że idealnie jest ustawić tę wartość pod liczbę rdzeni CPU na serwerze.
    num_processes = 4 
    print(f"=== URUCHAMIANIE SILNIKA: {num_processes} PROCESÓW ===")
    
    processes = []
    # Tworzymy pętlę, która powoła do życia naszych pracowników (workerów).
    for i in range(num_processes):
        worker_id = i + 1
        
        # Tworzymy fizyczny, odizolowany proces w systemie operacyjnym.
        # Jako 'target' wskazujemy funkcję z modułu engine, a w 'args' przekazujemy jego unikalny numer.
        p = multiprocessing.Process(target=run_worker, args=(worker_id,))
        processes.append(p)
        
        # .start() to moment, w którym system operacyjny przydziela procesowi osobny rdzeń CPU 
        # i własną, bezpieczną pamięć RAM. Procesy ruszają i pracują jednocześnie.
        p.start()
        print(f"[System] Proces [{worker_id}] (PID: {p.pid}) wystartował.")

    try:
        # Pętla nieskończona, która działa jak nadrzędny "Manager/Supervisor" nadzorujący pracowników.
        while True:
            # Iterujemy po naszej liście procesów i sprawdzamy ich stan.
            for i, p in enumerate(processes):
                
                # MECHANIZM AUTO-HEALING (Samoleczenie): 
                # Jeśli funkcja .is_alive() zwróci False, to znaczy, że proces z jakiegoś powodu padł 
                # (np. serwer NoFluffJobs rzucił błędem, skończyła się pamięć albo wystąpił błąd sieciowy).
                if not p.is_alive():
                    print(f"⚠️ Proces [{i+1}] padł! Restart...")
                    
                    # Tworzymy nowy proces w miejsce tego zepsutego, dajemy mu ten sam numer ID...
                    new_p = multiprocessing.Process(target=run_worker, args=(i+1,))
                    processes[i] = new_p
                    
                    # ... i odpalany go natychmiast. System działa dalej bez przerw i bez udziału człowieka.
                    new_p.start()
                    
            # Usypiamy pętlę nadzorcy na 5 sekund. Dzięki temu nie obciążamy procesora ciągłym 
            # sprawdzaniem statusów w ułamkach milisekund. Nadzorca budzi się, sprawdza i idzie spać.
            time.sleep(5)
            
    except KeyboardInterrupt:
        # Bezpieczne wyłączanie: Jeśli wciśniemy Ctrl+C w terminalu, pętla zostaje przerwana,
        # a ten blok kodu przelatuje po procesach i komendą .terminate() bezpiecznie zamyka 
        # wszystkich pracowników, żeby nie zostali w systemie jako procesy-widma (zombie).
        for p in processes:
            p.terminate()

if __name__ == "__main__":
    # WYMAGANIE DOCKERA: Wymuszamy metodę 'spawn' do uruchamiania procesów. 
    # Jest to krytyczne w kontenerach Docker (szczególnie na Linux/Mac), ponieważ gwarantuje, 
    # że każdy proces dostanie świeżą, czystą kopię interpretera Pythona i nie skopiuje śmieci z pamięci RAM.
    multiprocessing.set_start_method('spawn', force=True)
    run_multiprocessing_engine()