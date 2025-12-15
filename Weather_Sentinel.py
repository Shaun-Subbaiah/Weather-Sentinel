import time
import threading
import requests
from datetime import datetime, timedelta
from win10toast import ToastNotifier
import pystray
from pystray import MenuItem as item
from PIL import Image, ImageDraw
import tkinter as tk
from tkinter import ttk
import os

# CONFIGURATION ===============================================

API_KEY = """Insert Your WeatherAPI.com Key Here"""

# MAKE SURE THE ICON IS IN THE SAME FOLDER AS THIS FILE!!!
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_PATH = os.path.join(SCRIPT_DIR, "weather_icon.ico")

CHECK_INTERVAL = 15 * 60  
INCLEMENT_KEYWORDS = ["rain", "snow", "sleet", "freezing", "thunder", "fog"]
NOTIFICATION_COOLDOWN = 300  

# GLOBAL VARS =================================================
""" Got a thread lock to keep things tame! """
_notification_lock = threading.Lock()
_last_alert_time = None
_forecast_window = None
_forecast_tree = None
_forecast_title = None
_forecast_subtitle = None
 
# LOADING THE ICON ============================================

def load_icon():
    """Loads up the weather_icon.ico with fallback just in case."""
    if not os.path.exists(ICON_PATH):
        return create_fallback_icon()
    
    try:
        icon = Image.open(ICON_PATH)
        return icon
    except Exception:
        return create_fallback_icon()


def create_fallback_icon():
    """Helps create a simple cloud with a lightning icon with pillow, I tried but it looks a bit odd, thats why theres the main icon"""
    img = Image.new("RGB", (64, 64), "white")
    draw = ImageDraw.Draw(img)
    # This is for the Cloud
    draw.ellipse((10, 18, 54, 40), fill="#B0B0B0")
    draw.ellipse((5, 22, 35, 44), fill="#909090")
    # This is for the Lightning
    draw.polygon([(32, 28), (28, 38), (32, 38), (26, 50), (34, 40), (30, 40), (36, 28)],
                 fill="yellow", outline="orange")
    return img


# STARTUP CHECKS ==============================================
 
def startup_check():
    """Checks if everything works fine before startng"""
    issues = []
    
    # Icon check
    if not os.path.exists(ICON_PATH):
        issues.append("Icon file not found (will use fallback)")
    
    # Internet and API check
    try:
        data = get_weather()
        if not data:
            issues.append("Cannot connect to WeatherAPI.com")
        elif "error" in data:
            issues.append(f"API Error: {data['error']['message']}")
    except Exception as e:
        issues.append(f"Network error: {str(e)}")
    
    # Popup
    if issues:
        return startup_error_screen(issues)
    
    return True


def startup_error_screen(issues):
    """The screen which shows the startup problems"""
    result = [False]  # Use list to modify in nested function
    
    root = tk.Tk()
    root.title("Weather Sentinel - Startup Issues")
    root.geometry("450x250")
    root.configure(bg="#1a1a1a")
    
    # Icon
    try:
        root.iconbitmap(ICON_PATH)
    except:
        pass
    
    # Title
    tk.Label(root, 
             text="Weather Sentinel encountered startup issues:",
             font=("Segoe UI", 11, "bold"),
             fg="#e0e0e0",
             bg="#1a1a1a",
             pady=15).pack()
    
    # Issues list
    issues_frame = tk.Frame(root, bg="#252525", relief="solid", borderwidth=1)
    issues_frame.pack(padx=20, pady=10, fill="both", expand=True)
    
    for issue in issues:
        tk.Label(issues_frame,
                text=f"* {issue}",
                font=("Segoe UI", 9),
                fg="#ff6b6b",
                bg="#252525",
                anchor="w",
                padx=10,
                pady=3).pack(fill="x")
    
    # Buttons
    button_frame = tk.Frame(root, bg="#1a1a1a")
    button_frame.pack(pady=15)
    
    def on_continue():
        result[0] = True
        root.destroy()
    
    def on_exit():
        result[0] = False
        root.destroy()
    
    tk.Button(button_frame,
             text="Continue Anyway",
             command=on_continue,
             width=15,
             bg="#2d2d30",
             fg="#e0e0e0",
             font=("Segoe UI", 9),
             relief="flat",
             cursor="hand2").pack(side="left", padx=5)
    
    tk.Button(button_frame,
             text="Exit",
             command=on_exit,
             width=15,
             bg="#2d2d30",
             fg="#e0e0e0",
             font=("Segoe UI", 9),
             relief="flat",
             cursor="hand2").pack(side="left", padx=5)
    
    root.mainloop()
    return result[0]


# THE API! ====================================================

def get_weather():
    """Gets the 24hr forecast"""
    url = f"http://api.weatherapi.com/v1/forecast.json?key={API_KEY}&q=auto:ip&days=2"
    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException:
        return None


def get_city(data):
    """Gets city name"""
    try:
        return data["location"]["name"]
    except (KeyError, TypeError):
        return "Your Location"


def get_region_country(data):
    """Get region and country formatted as 'Massachusetts, United States'."""
    try:
        region = data["location"]["region"]
        country = data["location"]["country"]
        
        # "United States of America" felt too long so this was a personal touch!
        if "United States of America" in country:
            country = "United States"
        
        return f"{region}, {country}"
    except (KeyError, TypeError):
        return ""


def parse_weather_events(data):
    """Gets a list of all bad weather for the next 24 hours"""
    events = []
    now = datetime.now()
    cutoff = now + timedelta(hours=24)
    
    try:
        for day in data["forecast"]["forecastday"]:
            for hour in day["hour"]:
                condition = hour["condition"]["text"]
                
                # Check for inclement weather keywords
                if not any(kw in condition.lower() for kw in INCLEMENT_KEYWORDS):
                    continue
                
                start = datetime.fromtimestamp(hour["time_epoch"])
                
                # Only future events within 24 hours
                if start <= now or start > cutoff:
                    continue
                
                events.append({
                    "condition": condition,
                    "start": start,
                    "end": start + timedelta(hours=1)
                })
        
        # Merge same consecutive weather events
        return merge_consecutive_events(events)
    
    except (KeyError, TypeError):
        return []


def merge_consecutive_events(events):
    """Merge consecutive weather events into single blocks, if they are the same"""
    if not events:
        return []
    
    merged = []
    current = events[0].copy()
    
    for event in events[1:]:
        time_gap = (event["start"] - current["end"]).total_seconds() / 60
        
        # If same condition and consecutive (within 15 min), extend current event
        if event["condition"] == current["condition"] and time_gap <= 15:
            current["end"] = event["end"]
        else:
            # Save current and start new event
            merged.append(current)
            current = event.copy()
    
    # Don't forget the last event
    merged.append(current)
    return merged


# NOTIFICATIONS ===============================================

_toaster = ToastNotifier()

def notify(title, message):
    """Send notification, also has cooldown to prevent chaos"""
    global _last_alert_time
    
    with _notification_lock:
        now = datetime.now()
        
        # Check cooldown
        if _last_alert_time:
            elapsed = (now - _last_alert_time).total_seconds()
            if elapsed < NOTIFICATION_COOLDOWN:
                return
        
        _toaster.show_toast(title, message, threaded=True, duration=7)
        _last_alert_time = now


# FORECAST WINDOW =============================================

def update_window(data):
    """Update forecast window with new info"""
    global _forecast_tree, _forecast_title, _forecast_subtitle
    
    if not _forecast_tree or not _forecast_title:
        return
    
    try:
        # Clear existing 
        for forecast_row in _forecast_tree.get_children():
            _forecast_tree.delete(forecast_row)
        
        # Update title and subtitle
        city = get_city(data)
        location_detail = get_region_country(data)
        _forecast_title.config(text=f"Upcoming Weather Events in {city}")
        if _forecast_subtitle:
            _forecast_subtitle.config(text=location_detail)
        
        # Fills in event info
        events = parse_weather_events(data)
        if events:
            for e in events:
                date_str = e["start"].strftime("%b %d")
                duration = f"{e['start'].strftime('%I:%M %p')} - {e['end'].strftime('%I:%M %p')}"
                _forecast_tree.insert("", "end", values=(e["condition"], date_str, duration))
        else:
            _forecast_tree.insert("", "end", values=("No inclement weather expected", "", ""))
    
    except tk.TclError:
        pass  # Window closed


def show_window():
    """Shows the forecast window or helps focus the window if its already open"""
    global _forecast_window, _forecast_tree, _forecast_title, _forecast_subtitle
    
    # Focus existing window
    if _forecast_window:
        try:
            _forecast_window.lift()
            _forecast_window.focus_force()
            return
        except tk.TclError:
            _forecast_window = None
    
    # Get data
    data = get_weather()
    if not data:
        show_error()
        return
    
    # Create window (dark theme!)
    city = get_city(data)
    location_detail = get_region_country(data)
    
    win = tk.Tk()
    win.title(f"Weather Sentinel - {city}")
    win.geometry("540x340")
    win.configure(bg="#1a1a1a")
    
    # Set icon
    try:
        win.iconbitmap(ICON_PATH)
    except tk.TclError:
        pass
    
    _forecast_window = win
    
    # Title area
    title_frame = tk.Frame(win, bg="#1a1a1a")
    title_frame.pack(pady=(20, 5))
    
    # Title - text with city
    title = tk.Label(title_frame, 
                     text=f"Upcoming Weather Events in {city}",
                     font=("Segoe UI", 11, "bold"), 
                     fg="#e0e0e0",
                     bg="#1a1a1a")
    title.pack()
    _forecast_title = title
    
    # Subtitle - region, country
    subtitle = tk.Label(title_frame,
                       text=location_detail,
                       font=("Segoe UI", 9),
                       fg="#8a8a8a",
                       bg="#1a1a1a")
    subtitle.pack()
    _forecast_subtitle = subtitle
    
    # Table frame
    table_frame = tk.Frame(win, bg="#1a1a1a")
    table_frame.pack(fill="both", expand=True, padx=22, pady=(10, 20))
    
    # Dark theme on table
    style = ttk.Style()
    style.theme_use("clam")
    style.configure("Dark.Treeview",
                   background="#252525",
                   foreground="#e0e0e0",
                   fieldbackground="#252525",
                   borderwidth=1,
                   relief="solid",
                   rowheight=32)
    style.configure("Dark.Treeview.Heading",
                   background="#2d2d30",
                   foreground="#e0e0e0",
                   borderwidth=1,
                   relief="flat",
                   font=("Segoe UI", 10, "bold"))
    # No hover effects
    style.map("Dark.Treeview",
             background=[("selected", "#2d2d2d")],
             foreground=[("selected", "#ffffff")])
    style.map("Dark.Treeview.Heading",
             background=[("active", "#2d2d30")],
             foreground=[("active", "#e0e0e0")],
             relief=[("active", "flat")])
    
    # Table setup
    tree = ttk.Treeview(table_frame, 
                       columns=("Condition", "Date", "Duration"), 
                       show="headings",
                       style="Dark.Treeview")
    tree.heading("Condition", text="Weather Condition")
    tree.heading("Date", text="Date")
    tree.heading("Duration", text="Time Period")
    tree.column("Condition", width=200, anchor="center")
    tree.column("Date", width=100, anchor="center")
    tree.column("Duration", width=180, anchor="center")
    
    # Only adds a scrollbar if needed
    scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scrollbar.set)
    
    tree.pack(side="left", fill="both", expand=True)
    _forecast_tree = tree
    
    # Initial data
    events = parse_weather_events(data)
    if events:
        for e in events:
            date_str = e["start"].strftime("%b %d")
            duration = f"{e['start'].strftime('%I:%M %p')} - {e['end'].strftime('%I:%M %p')}"
            tree.insert("", "end", values=(e["condition"], date_str, duration))
        
        # Again, only show scrollbar if needed
        if len(events) > 8:
            scrollbar.pack(side="right", fill="y")
    else:
        tree.insert("", "end", values=("No inclement weather expected", "", ""))
    
    # Cleanup on close
    def cleanup():
        global _forecast_window, _forecast_tree, _forecast_title, _forecast_subtitle
        _forecast_window = None
        _forecast_tree = None
        _forecast_title = None
        _forecast_subtitle = None
        win.destroy()
    
    win.protocol("WM_DELETE_WINDOW", cleanup)
    win.mainloop()


def show_error():
    """Error screen - cant get data"""
    win = tk.Tk()
    win.title("Weather Sentinel Error")
    win.geometry("300x100")
    win.configure(bg="#1a1a1a")
    
    # Set icon
    try:
        win.iconbitmap(ICON_PATH)
    except tk.TclError:
        pass
    
    tk.Label(win, 
             text="Unable to fetch weather data.\nCheck your connection.",
             pady=20,
             fg="#e0e0e0",
             bg="#1a1a1a").pack()
    
    tk.Button(win, 
              text="OK", 
              command=win.destroy, 
              width=10,
              bg="#2d2d30",
              fg="#e0e0e0",
              relief="flat").pack()
    
    win.mainloop()


# BACKGROUND WEATHER CHECK ====================================

def monitor_weather():
    """Checks weather every 15 mins, alerts if needed"""
    last_check = time.time() - CHECK_INTERVAL  
    
    while True:
        current = time.time()
        elapsed = current - last_check
        
        # Check if time passed, mainly to to factor in for when the system sleeps
        if elapsed >= CHECK_INTERVAL:
            data = get_weather()
            if data:
                # Alert for upcoming events
                events = parse_weather_events(data)
                now = datetime.now()
                
                for event in events:
                    mins_until = (event["start"] - now).total_seconds() / 60
                    
                    # Alert if 5-60 minutes away
                    if 5 <= mins_until <= 60:
                        notify("Weather Sentinel Alert!",
                               f"{event['condition']} at {event['start'].strftime('%I:%M %p')}")
                        break
                
                # Update the window
                if _forecast_window:
                    try:
                        _forecast_window.after(0, lambda: update_window(data))
                    except tk.TclError:
                        pass
            
            last_check = current
        
        # Wakes up to check time passed, every min
        time.sleep(min(60, max(1, CHECK_INTERVAL - (time.time() - last_check))))


# THE TRAY ====================================================

def on_show_forecast(icon, item):
    """Shows forecast window (menu or left-click)"""
    threading.Thread(target=show_window, daemon=True).start()


def on_exit(icon, item):
    """Exit app"""
    icon.stop()


def start_tray():
    """Starts up and runs the tray icon."""
    # Tray menu with its actions
    menu = pystray.Menu(
        item("Show Forecast", on_show_forecast, default=True, visible=False),
        item("Exit", on_exit)
    )
    
    icon = pystray.Icon(
        "WeatherSentinel",
        load_icon(),
        "Weather Sentinel - Click to view forecast",
        menu=menu
    )
    
    def setup(tray_icon):
        tray_icon.visible = True
    
    icon.run(setup)


# ENTRY POINT =================================================

if __name__ == "__main__":
    # Runs startup checks
    if not startup_check():
        exit(1)
    
    # Start background monitor
    monitor_thread = threading.Thread(target=monitor_weather, daemon=True)
    monitor_thread.start()
    
    # Runs the tray
    start_tray()