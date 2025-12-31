from machine import Pin, ADC, I2C, time_pulse_us
from ssd1306 import SSD1306_I2C
import network, socket, time

# =====================================================
#  NASTAVENIA
# =====================================================
WIFI_SSID = "Galaxy A51EF6F"
WIFI_PASS = "phad4143"
STATIC_IP = ("10.164.35.100", "255.255.255.0", "10.164.35.152", "8.8.8.8")

# Kalibrácia pôdy (uprav podľa RAW)
DRY_VALUE = 3900
WET_VALUE = 1500

# Nádrž
TANK_HEIGHT = 13       # cm
MIN_WATER  = 20        # % - pod týmto pumpu blokujeme/vypíname (ochrana pumpy)

# AUTO logika
DRY_START  = 30        # % - pod týmto AUTO štart
WET_STOP   = 50        # % - nad/rovno tomuto AUTO stop (iba v AUTO režime)

# Debounce E-STOP
DEBOUNCE_MS = 250

# =====================================================
#  WIFI
# =====================================================
def wifi_connect():
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    try:
        wlan.ifconfig(STATIC_IP)
        print("Skusam staticku IP:", STATIC_IP[0])
    except:
        print("Staticka IP sa nepodarila, pouzije sa DHCP")

    print("Pripajam sa na WiFi...")
    wlan.connect(WIFI_SSID, WIFI_PASS)
    while not wlan.isconnected():
        time.sleep(0.5)
        print(".", end="")
    print("\nWiFi OK:", wlan.ifconfig())
    return wlan

wifi_connect()

# =====================================================
#  SENZOR VLHKOSTI PÔDY (ADC)
# =====================================================
soil = ADC(Pin(32))
soil.atten(ADC.ATTN_11DB)
soil.width(ADC.WIDTH_12BIT)

def soil_percent(raw):
    if raw >= DRY_VALUE:
        return 0
    if raw <= WET_VALUE:
        return 100
    return int((DRY_VALUE - raw) * 100 / (DRY_VALUE - WET_VALUE))

# =====================================================
#  HC-SR04 – HLADINA VODY
# =====================================================
TRIG = Pin(5, Pin.OUT)
ECHO = Pin(18, Pin.IN)
SPEED = 343

def distance_cm():
    TRIG.value(0)
    time.sleep_us(5)
    TRIG.value(1)
    time.sleep_us(10)
    TRIG.value(0)
    t = time_pulse_us(ECHO, 1, 30000)
    if t < 0:
        return None
    return (t / 1_000_000) * SPEED * 100 / 2

def water_percent():
    d = distance_cm()
    if d is None:
        return None
    level = max(0, min(TANK_HEIGHT, TANK_HEIGHT - d))
    return int(level / TANK_HEIGHT * 100)

# =====================================================
#  OLED
# =====================================================
i2c = I2C(0, scl=Pin(22), sda=Pin(21))
oled = SSD1306_I2C(128, 64, i2c)

# =====================================================
#  PUMPA + E-STOP (LATCH)
# =====================================================
PUMP = Pin(26, Pin.OUT)
ESTOP = Pin(25, Pin.IN, Pin.PULL_UP)  # stlačené = 0

pump_on = False
mode = "AUTO"          # AUTO / MANUAL
emergency_mode = False # latch

# debounce pomocné premenné
last_estop = 1
last_estop_ms = 0

def set_pump(state: bool):
    global pump_on
    if pump_on == state:
        return
    pump_on = state
    PUMP.value(1 if pump_on else 0)
    print("PUMPA:", "ZAPNUTA" if pump_on else "VYPNUTA")

def toggle_emergency():
    """1x stlačenie = EMERGENCY ON, 2x stlačenie = OFF a návrat do AUTO."""
    global emergency_mode, mode
    if emergency_mode:
        emergency_mode = False
        mode = "AUTO"
        print("EMERGENCY MODE: OFF -> AUTO")
    else:
        emergency_mode = True
        set_pump(False)
        print("EMERGENCY MODE: ON (pumpa vypnuta)")

# =====================================================
#  WEB SERVER
# =====================================================
sock = socket.socket()
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.bind(("0.0.0.0", 80))
sock.listen(1)
sock.settimeout(0.1)

def send_redirect_root(cl):
    cl.send("HTTP/1.0 303 See Other\r\nLocation: /\r\n\r\n")
    cl.close()

def status_big_text(soil_p, water_p):
    if emergency_mode:
        return "🛑 EMERGENCY MODE – systém zablokovaný"

    if water_p is None:
        return "Chyba senzora hladiny"
    if water_p <= MIN_WATER:
        return "⚠ NEDOSTATOK VODY – pumpa blokovaná"

    if pump_on:
        return "PUMPA ZAPNUTÁ – polievam"

    if mode == "AUTO":
        return "AUTO – čakám na sucho"
    return "MANUAL – pumpa vypnutá"

def web_handler(soil_p, water_p):
    global mode

    try:
        cl, _ = sock.accept()
    except:
        return

    try:
        req = cl.recv(1024).decode()
        parts = req.split(" ")
        path = parts[1] if len(parts) > 1 else "/"

        # ---- prepnutie režimu ----
        if path.startswith("/mode_auto"):
            mode = "AUTO"
            send_redirect_root(cl); return

        if path.startswith("/mode_manual"):
            mode = "MANUAL"
            send_redirect_root(cl); return

        # ---- manuálne ovládanie pumpy cez web ----
        # v MANUAL chceme: ide až kým ju nevypnem alebo E-STOP
        if path.startswith("/manual_on"):
            mode = "MANUAL"
            if (not emergency_mode) and (water_p is not None) and (water_p > MIN_WATER):
                set_pump(True)
            send_redirect_root(cl); return

        if path.startswith("/manual_off"):
            mode = "MANUAL"
            set_pump(False)
            send_redirect_root(cl); return

        # ---- stránka ----
        water_txt  = f"{water_p}%" if water_p is not None else "ERR"
        status_txt = "ON" if pump_on else "OFF"
        big_txt    = status_big_text(soil_p, water_p)
        em_txt     = "ON" if emergency_mode else "OFF"

        html = f"""HTTP/1.0 200 OK

<html>
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="1">
<title>Smart zavlaha</title>
<style>
 body{{font-family:Arial;background:#f0f0f0}}
 .box{{background:white;padding:15px;width:390px;margin:auto;
      border-radius:8px;box-shadow:0 0 6px rgba(0,0,0,0.2)}}
 a.btn{{display:block;margin:6px 0;padding:10px;color:white;text-align:center;
       text-decoration:none;border-radius:6px}}
 .on{{background:#28a745}}
 .off{{background:#dc3545}}
 .mode{{background:#007bff}}
 .big{{margin-top:10px;font-size:18px;font-weight:bold;}}
 .small{{font-size:12px;color:#666}}
 .em{{color:#b00;font-weight:bold}}
</style>
</head>
<body>
<div class="box">
<h2>🌱 SMART ZÁVLAHA</h2>

<p><b>Režim:</b> {mode} &nbsp; | &nbsp; <span class="em">EMERGENCY: {em_txt}</span></p>
<p><b>Pôda:</b> {soil_p}%</p>
<p><b>Hladina:</b> {water_txt}</p>
<p><b>Pumpa:</b> {status_txt}</p>

<div class="big">{big_txt}</div>

<a class="btn on"  href="/manual_on">▶ MANUÁLNE ZAPNÚŤ</a>
<a class="btn off" href="/manual_off">⛔ MANUÁLNE VYPNÚŤ</a>

<a class="btn mode" href="/mode_auto">Prepnúť na AUTO</a>
<a class="btn mode" href="/mode_manual">Prepnúť na MANUAL</a>

<p class="small">
AUTO START: pôda ≤ {DRY_START}% (ak je voda &gt; {MIN_WATER}%)<br>
AUTO STOP (iba AUTO): pôda ≥ {WET_STOP}%<br>
Ochrana (vždy): voda ≤ {MIN_WATER}% → vypne / blokuje pumpu<br>
E-STOP: 1× stlač = EMERGENCY ON, 2× stlač = späť do AUTO
</p>
</div>
</body>
</html>
"""
        cl.send(html)
        cl.close()

    except Exception as e:
        print("WEB ERROR:", e)
        try: cl.close()
        except: pass

# =====================================================
#  HLAVNÁ SLUČKA
# =====================================================
while True:
    now = time.ticks_ms()

    # --- čítanie senzorov ---
    soil_raw = soil.read()
    soil_p = soil_percent(soil_raw)
    water_p = water_percent()

    # --- E-STOP latch (hrana + debounce) ---
    est = ESTOP.value()
    if est != last_estop and time.ticks_diff(now, last_estop_ms) > DEBOUNCE_MS:
        last_estop_ms = now
        # hrana 1->0 = stlačenie
        if last_estop == 1 and est == 0:
            toggle_emergency()
        last_estop = est

    # --- EMERGENCY blokuje pumpu aj automatiku ---
    if emergency_mode:
        set_pump(False)
    else:
        # ochrana: málo vody (odporúčané aj v MANUAL)
        if pump_on and water_p is not None and water_p <= MIN_WATER:
            print("STOP – nedostatok vody:", water_p, "%")
            set_pump(False)

        # AUTO STOP podľa vlhkosti – len v AUTO režime
        if mode == "AUTO" and pump_on and soil_p >= WET_STOP:
            print("AUTO STOP – vlhkost >= {}%: {}%".format(WET_STOP, soil_p))
            set_pump(False)

        # AUTO START – kontinuálne (len v AUTO režime)
        if (mode == "AUTO"
            and not pump_on
            and water_p is not None and water_p > MIN_WATER
            and soil_p <= DRY_START):
            print("AUTO START – poda sucha:", soil_p, "%")
            set_pump(True)

    # --- OLED ---
    oled.fill(0)
    oled.text("SMART ZAVL.", 0, 0)
    oled.text("M:{}{}".format(mode, " E" if emergency_mode else ""), 0, 10)
    oled.text("Poda:{}%".format(soil_p), 0, 22)
    oled.text("Voda:{}%".format(water_p) if water_p is not None else "Voda:ERR", 0, 34)
    oled.text("Pumpa:{}".format("ON" if pump_on else "OFF"), 0, 50)
    oled.show()

    # --- WEB ---
    web_handler(soil_p, water_p)

    time.sleep(0.3)

