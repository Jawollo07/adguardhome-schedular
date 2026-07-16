import sys
import argparse
import logging
from datetime import datetime
import requests
import urllib3
import os
from dotenv import load_dotenv

# Deaktiviere SSL-Warnungen (falls dein AdGuard Home ein selbstsigniertes Zertifikat nutzt)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Setup Logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout)
    ]
)

# ==============================================================================
# 1. KONFIGURATION
# ==============================================================================
load_dotenv()
# Trage hier die Verbindungsdaten deines AdGuard Home Servers ein:
AGH_CONFIG = {
    "url": os.getenv("AGH_URL"),
    "username": os.getenv("AGH_USERNAME"),
    "password": os.getenv("AGH_PASSWORD")
}

# Hier definierst du deine Clients und deren individuelle Zeitpläne.
# Wochentage: 0 = Montag, 1 = Dienstag, 2 = Mittwoch, 3 = Donnerstag, 4 = Freitag, 5 = Samstag, 6 = Sonntag
CLIENT_SCHEDULES = [
    {
        "client_name": "Kinder-Tablet",  # Muss EXAKT mit dem Namen in AdGuard Home übereinstimmen
        
        # Standardverhalten, wenn KEIN Zeitplan aktiv ist:
        "default_use_global": True,          # Sollen standardmäßig die globalen Sperren gelten?
        "default_blocked_services": [],      # Standardmäßig blockierte Dienste (wenn kein Slot aktiv ist)
        
        # Individuelle Zeitfenster:
        "time_slots": [
            {
                "days": [0, 1, 2, 3, 4],     # Montag bis Freitag (Schulwoche)
                "start": "20:00",
                "end": "07:00",              # Bis zum nächsten Morgen um 07:00 Uhr (Übernacht-Sperre)
                "blocked_services": ["youtube", "tiktok", "netflix"]
            },
            {
                "days": [5, 6],              # Samstag und Sonntag (Wochenende)
                "start": "22:00",
                "end": "08:00",              # Spätere Sperre am Wochenende
                "blocked_services": ["youtube", "tiktok"]
            }
        ]
    },
    {
        "client_name": "Arbeits-PC",
        "default_use_global": True,
        "default_blocked_services": [],
        "time_slots": [
            {
                "days": [0, 1, 2, 3, 4],     # Fokus-Zeit während der Arbeitswoche
                "start": "09:00",
                "end": "17:00",
                "blocked_services": ["facebook", "instagram"]
            }
        ]
    }
]

# ==============================================================================
# 2. LOGIK UND API-ABSTIMMUNG
# ==============================================================================

def is_slot_active(current_dt, slot):
    """
    Prüft, ob der aktuelle Zeitpunkt in ein definiertes Zeitfenster fällt.
    Unterstützt auch Zeitfenster, die über Mitternacht laufen (z.B. 20:00 bis 07:00).
    """
    current_time = current_dt.time()
    current_weekday = current_dt.weekday()
    
    start = datetime.strptime(slot["start"], "%H:%M").time()
    end = datetime.strptime(slot["end"], "%H:%M").time()
    days = slot["days"]
    
    # Szenario A: Zeitfenster am selben Tag (z.B. 09:00 - 17:00)
    if start <= end:
        if current_weekday in days:
            return start <= current_time < end
        return False
        
    # Szenario B: Zeitfenster geht über Mitternacht (z.B. 20:00 - 07:00)
    else:
        # Phase 1: Abend des aktuellen Tages (z. B. Montagabend ab 20:00 Uhr)
        if current_weekday in days and current_time >= start:
            return True
        # Phase 2: Morgen des Folgetages (z. B. Dienstagmorgen vor 07:00 Uhr)
        # Wir prüfen, ob der gestrige Wochentag in den konfigurierten Tagen lag
        prev_weekday = (current_weekday - 1) % 7
        if prev_weekday in days and current_time < end:
            return True
        return False


def update_adguard_clients():
    base_url = AGH_CONFIG["url"].rstrip("/")
    auth = (AGH_CONFIG["username"], AGH_CONFIG["password"])
    
    # 1. Alle aktuellen Clients aus AdGuard Home abrufen
    try:
        response = requests.get(f"{base_url}/control/clients", auth=auth, verify=False, timeout=10)
        response.raise_for_status()
        agh_data = response.json()
    except Exception as e:
        logging.error(f"Konnte Verbindung zu AdGuard Home nicht herstellen: {e}")
        return
        
    clients_list = agh_data.get("clients", [])
    current_dt = datetime.now()
    
    # 2. Zeitpläne für jeden konfigurierten Client durchgehen
    for client_config in CLIENT_SCHEDULES:
        client_name = client_config["client_name"]
        
        # Client in der AdGuard-Liste suchen
        agh_client = next((c for c in clients_list if c["name"] == client_name), None)
        if not agh_client:
            logging.warning(f"Client '{client_name}' wurde in AdGuard Home nicht gefunden! Bitte erstelle ihn dort zuerst.")
            continue
            
        # Bestimmen, welche Sperren aktuell aktiv sein SOLLTEN
        active_services = set()
        any_slot_active = False
        
        for slot in client_config.get("time_slots", []):
            if is_slot_active(current_dt, slot):
                active_services.update(slot["blocked_services"])
                any_slot_active = True
                
        if any_slot_active:
            target_blocked = sorted(list(active_services))
            target_use_global = False  # Eigene Sperren überschreiben die globalen Regeln
        else:
            target_blocked = sorted(client_config.get("default_blocked_services", []))
            target_use_global = client_config.get("default_use_global", True)
            
        # Aktuellen IST-Zustand aus AdGuard Home holen
        current_blocked = sorted(agh_client.get("blocked_services", []))
        current_use_global = agh_client.get("use_global_blocked_services", True)
        
        # 3. Nur updaten, wenn sich der Zustand tatsächlich geändert hat (schont Festplatte/SD-Karte!)
        if current_blocked == target_blocked and current_use_global == target_use_global:
            logging.debug(f"[{client_name}] Zustand ist bereits korrekt. Keine Aktion erforderlich.")
            continue
            
        # Kopie der bestehenden Client-Daten modifizieren (um andere Einstellungen wie IP/Tags nicht zu verlieren)
        updated_client_data = agh_client.copy()
        updated_client_data["blocked_services"] = target_blocked
        updated_client_data["use_global_blocked_services"] = target_use_global
        
        payload = {
            "name": client_name,
            "data": updated_client_data
        }
        
        # Update über API an AdGuard Home senden
        try:
            update_resp = requests.post(
                f"{base_url}/control/clients/update",
                auth=auth,
                json=payload,
                verify=False,
                timeout=10
            )
            update_resp.raise_for_status()
            logging.info(f"[{client_name}] Status geändert -> Blockierte Dienste: {target_blocked} (Nutzt globale Filter: {target_use_global})")
        except Exception as e:
            logging.error(f"[{client_name}] Fehler beim Aktualisieren: {e}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Präziser Zeitplan-Manager für AdGuard Home Clients")
    parser.add_argument("--loop", action="store_true", help="Führt das Skript dauerhaft in einer Schleife aus")
    parser.add_argument("--interval", type=int, default=60, help="Prüfintervall in Sekunden im Loop-Modus (Standard: 60)")
    args = parser.parse_args()
    
    if args.loop:
        logging.info(f"Starte im Schleifen-Modus (Intervall: {args.interval} Sekunden)...")
        import time as time_module
        while True:
            update_adguard_clients()
            time_module.sleep(args.interval)
    else:
        logging.info("Führe einmaligen Abgleich aus (optimal für Cron)...")
        update_adguard_clients()
