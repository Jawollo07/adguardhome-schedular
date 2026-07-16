import os
import json
import time
import sys
import logging
import threading
from datetime import datetime
import requests
import urllib3
from flask import Flask, render_template_string, request, redirect, url_for, flash

# SSL-Warnungen deaktivieren (für selbstsignierte Zertifikate)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Logging Setup
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)

CONFIG_FILE = "config.json"

# Standard-Konfiguration, falls keine Datei existiert
DEFAULT_CONFIG = {
    "agh_config": {
        "url": "https://dns-manage.mcjj.de:443",
        "username": "Admin",
        "password": "MCJJserver2024@dns"
    },
    "client_schedules": [
        {
            "client_name": "Kinder-Tablet",
            "default_use_global": True,
            "default_blocked_services": [],
            "time_slots": [
                {
                    "days": [0, 1, 2, 3, 4],
                    "start": "20:00",
                    "end": "07:00",
                    "blocked_services": ["youtube", "tiktok", "netflix"]
                }
            ]
        }
    ]
}

def load_config():
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_CONFIG, f, indent=4, ensure_ascii=False)
        return DEFAULT_CONFIG
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_config(config):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=4, ensure_ascii=False)

# ==============================================================================
# SCHEDULER LOGIK (Hintergrund-Thread)
# ==============================================================================

def is_slot_active(current_dt, slot):
    current_time = current_dt.time()
    current_weekday = current_dt.weekday()
    
    start = datetime.strptime(slot["start"], "%H:%M").time()
    end = datetime.strptime(slot["end"], "%H:%M").time()
    days = slot["days"]
    
    if start <= end:
        if current_weekday in days:
            return start <= current_time < end
        return False
    else:
        if current_weekday in days and current_time >= start:
            return True
        prev_weekday = (current_weekday - 1) % 7
        if prev_weekday in days and current_time < end:
            return True
        return False

def check_and_update_schedules():
    config = load_config()
    agh = config["agh_config"]
    base_url = agh["url"].rstrip("/")
    auth = (agh["username"], agh["password"])
    
    try:
        response = requests.get(f"{base_url}/control/clients", auth=auth, verify=False, timeout=5)
        response.raise_for_status()
        agh_data = response.json()
    except Exception as e:
        logging.error(f"[Scheduler] Verbindungsfehler zu AdGuard Home: {e}")
        return
        
    clients_list = agh_data.get("clients", [])
    current_dt = datetime.now()
    
    for client_config in config["client_schedules"]:
        client_name = client_config["client_name"]
        agh_client = next((c for c in clients_list if c["name"] == client_name), None)
        
        if not agh_client:
            logging.warning(f"[Scheduler] Client '{client_name}' nicht in AGH gefunden.")
            continue
            
        active_services = set()
        any_slot_active = False
        
        for slot in client_config.get("time_slots", []):
            if is_slot_active(current_dt, slot):
                active_services.update(slot["blocked_services"])
                any_slot_active = True
                
        if any_slot_active:
            target_blocked = sorted(list(active_services))
            target_use_global = False
        else:
            target_blocked = sorted(client_config.get("default_blocked_services", []))
            target_use_global = client_config.get("default_use_global", True)
            
        current_blocked = sorted(agh_client.get("blocked_services", []))
        current_use_global = agh_client.get("use_global_blocked_services", True)
        
        if current_blocked == target_blocked and current_use_global == target_use_global:
            continue
            
        updated_client_data = agh_client.copy()
        updated_client_data["blocked_services"] = target_blocked
        updated_client_data["use_global_blocked_services"] = target_use_global
        
        try:
            update_resp = requests.post(
                f"{base_url}/control/clients/update",
                auth=auth,
                json={"name": client_name, "data": updated_client_data},
                verify=False,
                timeout=5
            )
            update_resp.raise_for_status()
            logging.info(f"[Scheduler] Update für {client_name}: Blockiert={target_blocked}")
        except Exception as e:
            logging.error(f"[Scheduler] Fehler beim Update von {client_name}: {e}")

def scheduler_loop():
    logging.info("Hintergrund-Scheduler gestartet...")
    while True:
        try:
            check_and_update_schedules()
        except Exception as e:
            logging.error(f"[Scheduler Loop-Fehler]: {e}")
        time.sleep(60)

# ==============================================================================
# FLASK WEB INTERFACE
# ==============================================================================

app = Flask(__name__)
app.secret_key = "ein_geheimer_schluessel_fuer_flash_messages"

# HTML-Templates als Strings, um das Skript portabel zu halten (Single-File)
BASE_LAYOUT = """
<!DOCTYPE html>
<html lang="de">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>AdGuard Home Zeitplaner</title>
    <script src="https://cdn.jsdelivr.net/npm/@tailwindcss/browser@4"></script>
</head>
<body class="bg-slate-50 text-slate-800 font-sans antialiased">
    <nav class="bg-indigo-600 text-white shadow-md mb-8">
        <div class="max-w-5xl mx-auto px-4 py-4 flex justify-between items-center">
            <a href="/" class="text-xl font-bold tracking-tight">🛡️ AGH Zeitplan-Manager</a>
            <span class="text-xs bg-indigo-500 px-3 py-1 rounded-full text-indigo-100">Status: Aktiv</span>
        </div>
    </nav>
    <main class="max-w-5xl mx-auto px-4 pb-12">
        {% with messages = get_flashed_messages(with_categories=true) %}
            {% if messages %}
                {% for category, msg in messages %}
                    <div class="p-4 mb-4 rounded-lg text-sm {% if category=='error' %}bg-red-100 text-red-700{% else %}bg-green-100 text-green-700{% endif %} shadow-sm">
                        {{ msg }}
                    </div>
                {% endfor %}
            {% endif %}
        {% endwith %}
        {% block content %}{% endblock %}
    </main>
</body>
</html>
"""

INDEX_TEMPLATE = """
{% extends "base" %}
{% block content %}
<div class="grid grid-cols-1 md:grid-cols-3 gap-8">
    <!-- Links: AGH Verbindungseinstellungen -->
    <div class="bg-white p-6 rounded-xl shadow-xs border border-slate-200 h-fit">
        <h2 class="text-lg font-semibold mb-4 text-slate-900 border-b pb-2">AdGuard Verbindung</h2>
        <form action="/save_settings" method="POST" class="space-y-4">
            <div>
                <label class="block text-xs font-medium text-slate-500 uppercase tracking-wider mb-1">AGH URL</label>
                <input type="text" name="url" value="{{ config.agh_config.url }}" class="w-full px-3 py-2 border rounded-lg text-sm bg-slate-50 focus:bg-white focus:ring-2 focus:ring-indigo-500 outline-none">
            </div>
            <div>
                <label class="block text-xs font-medium text-slate-500 uppercase tracking-wider mb-1">Username</label>
                <input type="text" name="username" value="{{ config.agh_config.username }}" class="w-full px-3 py-2 border rounded-lg text-sm bg-slate-50 focus:bg-white focus:ring-2 focus:ring-indigo-500 outline-none">
            </div>
            <div>
                <label class="block text-xs font-medium text-slate-500 uppercase tracking-wider mb-1">Passwort</label>
                <input type="password" name="password" value="{{ config.agh_config.password }}" class="w-full px-3 py-2 border rounded-lg text-sm bg-slate-50 focus:bg-white focus:ring-2 focus:ring-indigo-500 outline-none">
            </div>
            <button type="submit" class="w-full bg-indigo-600 hover:bg-indigo-700 text-white font-medium py-2 px-4 rounded-lg text-sm transition-colors cursor-pointer">Verbindung Speichern</button>
        </form>
    </div>

    <!-- Rechts: Client Zeitpläne -->
    <div class="md:col-span-2 space-y-6">
        <div class="flex justify-between items-center">
            <h2 class="text-xl font-bold text-slate-900">Überwachte Clients</h2>
            <a href="/edit/_new" class="bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold py-2 px-4 rounded-lg transition-colors shadow-xs">+ Neuen Client hinzufügen</a>
        </div>
        
        {% if not config.client_schedules %}
            <div class="bg-white p-8 text-center rounded-xl border border-dashed border-slate-300 text-slate-400">
                Noch keine Client-Zeitpläne angelegt.
            </div>
        {% endif %}

        {% for client in config.client_schedules %}
        <div class="bg-white rounded-xl shadow-xs border border-slate-200 overflow-hidden">
            <div class="bg-slate-100 px-6 py-4 flex justify-between items-center border-b border-slate-200">
                <div>
                    <h3 class="font-bold text-slate-900 text-lg">{{ client.client_name }}</h3>
                    <p class="text-xs text-slate-500">
                        Außerhalb der Zeiten: 
                        {% if client.default_use_global %}
                            <span class="text-indigo-600 font-medium">Globale Filter aktiv</span>
                        {% else %}
                            <span class="text-amber-600 font-medium">Blockiert: {{ client.default_blocked_services | join(', ') or 'Keine' }}</span>
                        {% endif %}
                    </p>
                </div>
                <div class="flex space-x-2">
                    <a href="/edit/{{ loop.index0 }}" class="bg-slate-200 hover:bg-slate-300 text-slate-700 text-xs font-medium py-1.5 px-3 rounded-md transition-colors">Bearbeiten</a>
                    <a href="/delete_client/{{ loop.index0 }}" onclick="return confirm('Client wirklich löschen?')" class="bg-red-50 hover:bg-red-100 text-red-600 text-xs font-medium py-1.5 px-3 rounded-md transition-colors">Löschen</a>
                </div>
            </div>
            <div class="p-6 space-y-4">
                <h4 class="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2">Zeitfenster & Sperren</h4>
                {% for slot in client.time_slots %}
                <div class="flex items-start justify-between p-3 bg-slate-50 rounded-lg border border-slate-150 text-sm">
                    <div class="space-y-1">
                        <div class="font-semibold text-slate-800">
                            ⏰ {{ slot.start }} - {{ slot.end }} Uhr
                        </div>
                        <div class="text-xs text-indigo-600 font-medium">
                            📅 {% set days_map = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'] %}
                            {% for d in slot.days %}{{ days_map[d] }} {% endfor %}
                        </div>
                    </div>
                    <div class="text-right">
                        <span class="block text-xs font-medium text-slate-400 uppercase">Gesperrte Dienste</span>
                        <div class="flex flex-wrap gap-1 mt-1 justify-end">
                            {% for service in slot.blocked_services %}
                                <span class="bg-red-100 text-red-700 px-2 py-0.5 rounded text-xs font-medium">{{ service }}</span>
                            {% endfor %}
                        </div>
                    </div>
                </div>
                {% endfor %}
            </div>
        </div>
        {% endfor %}
    </div>
</div>
{% endblock %}
"""

EDIT_TEMPLATE = """
{% extends "base" %}
{% block content %}
<div class="bg-white p-6 md:p-8 rounded-xl shadow-xs border border-slate-200 max-w-3xl mx-auto">
    <h2 class="text-xl font-bold text-slate-900 mb-6">{% if id == '_new' %}Neuen Client hinzufügen{% else %}Zeitplan bearbeiten{% endif %}</h2>
    
    <form action="/save_client/{{ id }}" method="POST" class="space-y-6">
        <div>
            <label class="block text-sm font-semibold text-slate-700 mb-1">Client Name (Muss exakt dem Namen in AdGuard entsprechen)</label>
            <input type="text" name="client_name" value="{{ client.client_name }}" required class="w-full px-3 py-2 border rounded-lg bg-slate-50 focus:bg-white focus:ring-2 focus:ring-indigo-500 outline-none">
        </div>

        <div class="p-4 bg-slate-50 rounded-lg border border-slate-200 space-y-4">
            <h3 class="font-semibold text-sm text-slate-800">Verhalten AUẞERHALB der aktiven Sperrzeiten</h3>
            <div class="flex items-center">
                <input type="checkbox" id="default_use_global" name="default_use_global" value="true" {% if client.default_use_global %}checked{% endif %} class="h-4 w-4 text-indigo-600 border-slate-300 rounded focus:ring-indigo-500">
                <label for="default_use_global" class="ml-2 text-sm text-slate-700">Standardmäßig die globalen AdGuard-Filter nutzen</label>
            </div>
            <div>
                <label class="block text-xs font-medium text-slate-500 uppercase tracking-wider mb-1">Dienste dauerhaft blockieren (Kommagetrennt, z.B. facebook, instagram)</label>
                <input type="text" name="default_blocked_services" value="{{ client.default_blocked_services | join(', ') }}" class="w-full px-3 py-2 border rounded-lg text-sm bg-white focus:ring-2 focus:ring-indigo-500 outline-none" placeholder="Nur nötig wenn 'Globale Filter nutzen' aus ist">
            </div>
        </div>

        <div>
            <h3 class="font-bold text-slate-900 text-lg mb-4">Zeitfenster (Slots)</h3>
            <div id="slots-container" class="space-y-6">
                <!-- Javascript fügt hier die Slots ein -->
            </div>
            <button type="button" onclick="addSlotField()" class="mt-4 text-xs font-semibold bg-slate-100 hover:bg-slate-200 text-slate-700 py-2 px-4 rounded-lg transition-colors cursor-pointer">+ Weiteres Zeitfenster hinzufügen</button>
        </div>

        <div class="flex justify-between items-center pt-6 border-t border-slate-200">
            <a href="/" class="text-sm font-medium text-slate-500 hover:text-slate-700">Abbrechen</a>
            <button type="submit" class="bg-indigo-600 hover:bg-indigo-700 text-white font-semibold py-2.5 px-6 rounded-lg text-sm shadow-sm transition-colors cursor-pointer">Änderungen speichern</button>
        </div>
    </form>
</div>

<script>
// Vorhandene Slots als JSON an JS übergeben
const initialSlots = {{ client.time_slots | tojson }};
const daysName = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];

function addSlotField(slotData = { start: '20:00', end: '07:00', days: [0,1,2,3,4], blocked_services: ['youtube'] }) {
    const container = document.getElementById('slots-container');
    const slotIdx = container.children.length;
    
    const slotDiv = document.createElement('div');
    slotDiv.className = "p-4 bg-indigo-50/50 rounded-xl border border-indigo-100 relative space-y-4";
    
    // Wochentage Checkboxen generieren
    let daysHtml = '';
    for(let i=0; i<7; i++) {
        const checked = slotData.days.includes(i) ? 'checked' : '';
        daysHtml += `
            <label class="inline-flex flex-col items-center p-2 bg-white rounded-md border border-slate-200 cursor-pointer min-w-10">
                <span class="text-xs font-bold text-slate-600 mb-1">${daysName[i]}</span>
                <input type="checkbox" name="slot_${slotIdx}_day_${i}" value="${i}" ${checked} class="rounded text-indigo-600">
            </label>
        `;
    }

    slotDiv.innerHTML = `
        <button type="button" onclick="this.parentElement.remove()" class="absolute top-3 right-3 text-red-500 hover:text-red-700 text-xs font-bold cursor-pointer">✕ Entfernen</button>
        <div class="grid grid-cols-2 gap-4">
            <div>
                <label class="block text-xs font-semibold text-slate-500 uppercase mb-1">Von (Uhrzeit)</label>
                <input type="time" name="slot_${slotIdx}_start" value="${slotData.start}" required class="w-full px-3 py-1.5 border rounded-lg bg-white text-sm">
            </div>
            <div>
                <label class="block text-xs font-semibold text-slate-500 uppercase mb-1">Bis (Uhrzeit)</label>
                <input type="time" name="slot_${slotIdx}_end" value="${slotData.end}" required class="w-full px-3 py-1.5 border rounded-lg bg-white text-sm">
            </div>
        </div>
        <div>
            <label class="block text-xs font-semibold text-slate-500 uppercase mb-1">Tage auswählen</label>
            <div class="flex flex-wrap gap-1.5">${daysHtml}</div>
        </div>
        <div>
            <label class="block text-xs font-semibold text-slate-500 uppercase mb-1">Zu sperrende Dienste (Kommagetrennt, z.B. youtube, tiktok)</label>
            <input type="text" name="slot_${slotIdx}_services" value="${slotData.blocked_services.join(', ')}" required class="w-full px-3 py-2 border rounded-lg bg-white text-sm" placeholder="youtube, tiktok, netflix">
        </div>
    `;
    container.appendChild(slotDiv);
}

// Initial beim Laden befüllen
if(initialSlots.length === 0) {
    addSlotField();
} else {
    initialSlots.forEach(slot => addSlotField(slot));
}
</script>
{% endblock %}
"""

@app.route('/base')
def base_template(): return BASE_LAYOUT

@app.route('/')
def index():
    config = load_config()
    return render_template_string(INDEX_TEMPLATE, config=config)

@app.route('/save_settings', methods=['POST'])
def save_settings():
    config = load_config()
    config["agh_config"]["url"] = request.form.get("url").strip()
    config["agh_config"]["username"] = request.form.get("username").strip()
    config["agh_config"]["password"] = request.form.get("password").strip()
    save_config(config)
    flash("Verbindungseinstellungen erfolgreich gespeichert!", "success")
    return redirect(url_for('index'))

@app.route('/edit/<idx>')
def edit_client(idx):
    config = load_config()
    if idx == '_new':
        client = {"client_name": "", "default_use_global": True, "default_blocked_services": [], "time_slots": []}
    else:
        try:
            client = config["client_schedules"][int(idx)]
        except (IndexError, ValueError):
            flash("Client nicht gefunden.", "error")
            return redirect(url_for('index'))
    return render_template_string(EDIT_TEMPLATE, client=client, id=idx)

@app.route('/save_client/<idx>', methods=['POST'])
def save_client(idx):
    config = load_config()
    client_name = request.form.get("client_name").strip()
    default_use_global = request.form.get("default_use_global") == "true"
    
    def_services_raw = request.form.get("default_blocked_services", "")
    default_blocked_services = [s.strip().lower() for s in def_services_raw.split(",") if s.strip()]
    
    # Rekonstruktion der Slots aus den dynamischen Formularfeldern
    time_slots = []
    slot_idx = 0
    while True:
        # Prüfen, ob für diesen Index Formulardaten existieren
        if f"slot_{slot_idx}_start" not in request.form:
            # Wir machen weiter, falls Indizes Lücken haben, brechen aber nach 20 leeren Versuchen ab
            if slot_idx > 20: break
            slot_idx += 1
            continue
            
        start = request.form.get(f"slot_{slot_idx}_start")
        end = request.form.get(f"slot_{slot_idx}_end")
        services_raw = request.form.get(f"slot_{slot_idx}_services", "")
        blocked_services = [s.strip().lower() for s in services_raw.split(",") if s.strip()]
        
        days = []
        for d in range(7):
            if request.form.get(f"slot_{slot_idx}_day_{d}") is not None:
                days.append(d)
                
        time_slots.append({
            "days": days,
            "start": start,
            "end": end,
            "blocked_services": blocked_services
        })
        slot_idx += 1

    client_data = {
        "client_name": client_name,
        "default_use_global": default_use_global,
        "default_blocked_services": default_blocked_services,
        "time_slots": time_slots
    }

    if idx == '_new':
        config["client_schedules"].append(client_data)
    else:
        config["client_schedules"][int(idx)] = client_data
        
    save_config(config)
    flash(f"Zeitplan für '{client_name}' erfolgreich gespeichert!", "success")
    
    # Direkt nach dem Speichern einmalig triggern
    threading.Thread(target=check_and_update_schedules).start()
    return redirect(url_for('index'))

@app.route('/delete_client/<int:idx>')
def delete_client(idx):
    config = load_config()
    try:
        removed = config["client_schedules"].pop(idx)
        save_config(config)
        flash(f"Client '{removed['client_name']}' gelöscht.", "success")
    except IndexError:
        flash("Fehler beim Löschen des Clients.", "error")
    return redirect(url_for('index'))

if __name__ == '__main__':
    import jinja2

    # Konfiguration initialisieren
    load_config()

    # Jinja beibringen, "base" als Template-Namen aufzulösen,
    # damit {% extends "base" %} funktioniert (render_template_string
    # nutzt sonst nur den Dateisystem-Loader, der "base" nicht kennt)
    app.jinja_loader = jinja2.ChoiceLoader([
        app.jinja_loader,
        jinja2.DictLoader({"base": BASE_LAYOUT})
    ])

    # Scheduler in eigenem Thread im Hintergrund starten
    bg_thread = threading.Thread(target=scheduler_loop, daemon=True)
    bg_thread.start()

    # Webserver starten (erreichbar unter Port 5000)
    logging.info("Starte Webserver auf http://0.0.0.0:5000 ...")
    app.run(host='0.0.0.0', port=5000, debug=False)
