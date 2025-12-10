from dataclasses import dataclass
from datetime import datetime, date
from typing import List, Dict, Any

import csv
import os
import json
import tempfile
import requests

# Optional desktop-only libraries (may be missing on Android)
try:
    from matplotlib.figure import Figure
    HAS_MPL = True
except Exception:
    Figure = None
    HAS_MPL = False

try:
    from reportlab.pdfgen import canvas as pdf_canvas
    from reportlab.lib.pagesizes import A4
    HAS_REPORTLAB = True
except Exception:
    pdf_canvas = None
    A4 = (595, 842)  # dummy fallback size, unused without reportlab
    HAS_REPORTLAB = False

from kivy.app import App
from kivy.lang import Builder
from kivy.uix.boxlayout import BoxLayout
from kivy.properties import ListProperty, StringProperty

KV = """
<RootWidget>:
    canvas.before:
        Color:
            rgba: 0.12, 0.12, 0.12, 1
        Rectangle:
            pos: self.pos
            size: self.size
    orientation: "vertical"
    padding: 10
    spacing: 10
    Label:
        id: offline_label
        text: root.offline_text
        size_hint_y: None
        height: "30dp"
        color: 1, 1, 1, 1

    BoxLayout:
        size_hint_y: None
        height: "40dp"
        spacing: 10

        Spinner:
            id: city_spinner
            text: root.city_text or "Wybierz miasto"
            values: root.city_names
            on_text: root.on_city_selected(self.text)
            background_color: 0.18, 0.18, 0.18, 1
            color: 1, 1, 1, 1

        TextInput:
            id: date_input
            hint_text: "Data YYYY-MM-DD"
            text: root.date_text
            size_hint_x: 0.5
            background_color: 0.2, 0.2, 0.2, 1
            foreground_color: 1, 1, 1, 1
            cursor_color: 1, 1, 1, 1

        Button:
            text: "Pobierz"
            size_hint_x: 0.4
            on_release: root.fetch_forecast()
            background_normal: ""
            background_color: 0.0, 0.45, 0.75, 1
            color: 1, 1, 1, 1

    BoxLayout:
        size_hint_y: None
        height: "40dp"
        spacing: 10

        TextInput:
            id: hour_from
            hint_text: "Od godz (0-23)"
            text: "8"
            input_filter: "int"
            background_color: 0.2, 0.2, 0.2, 1
            foreground_color: 1, 1, 1, 1
            cursor_color: 1, 1, 1, 1

        TextInput:
            id: hour_to
            hint_text: "Do godz (0-23)"
            text: "20"
            input_filter: "int"
            background_color: 0.2, 0.2, 0.2, 1
            foreground_color: 1, 1, 1, 1
            cursor_color: 1, 1, 1, 1

        TextInput:
            id: max_wind
            hint_text: "Wiatr <="
            text: "8.0"
            input_filter: "float"
            background_color: 0.2, 0.2, 0.2, 1
            foreground_color: 1, 1, 1, 1
            cursor_color: 1, 1, 1, 1

        Spinner:
            id: precip_mode
            text: "Dowolny opad"
            values: ["Dowolny opad", "Bez opadu", "Tylko z opadem"]
            background_color: 0.18, 0.18, 0.18, 1
            color: 1, 1, 1, 1

        Spinner:
            id: sort_mode
            text: "Godzina"
            values: ["Godzina", "Temp ↑", "Temp ↓"]
            background_color: 0.18, 0.18, 0.18, 1
            color: 1, 1, 1, 1

        Button:
            text: "Filtruj"
            size_hint_x: 0.4
            on_release: root.apply_filters()
            background_normal: ""
            background_color: 0.0, 0.45, 0.75, 1
            color: 1, 1, 1, 1

    Label:
        id: summary_label
        text: root.summary_text
        size_hint_y: None
        height: "30dp"
        color: 1, 1, 1, 1

    RecycleView:
        id: rv
        viewclass: "RVLabel"
        RecycleBoxLayout:
            default_size: None, dp(30)
            default_size_hint: 1, None
            size_hint_y: None
            height: self.minimum_height
            orientation: "vertical"

    Image:
        id: chart_image
        size_hint_y: 0.4
        allow_stretch: True
        keep_ratio: True

    BoxLayout:
        size_hint_y: None
        height: "40dp"
        spacing: 10

        Button:
            text: "Eksport CSV"
            on_release: root.export_csv()
            background_normal: ""
            background_color: 0.0, 0.45, 0.75, 1
            color: 1, 1, 1, 1

        Button:
            text: "Zapisz PNG"
            on_release: root.export_png()
            background_normal: ""
            background_color: 0.0, 0.45, 0.75, 1
            color: 1, 1, 1, 1

        Button:
            text: "Raport PDF"
            on_release: root.export_pdf()
            background_normal: ""
            background_color: 0.0, 0.45, 0.75, 1
            color: 1, 1, 1, 1

        Button:
            text: "ICS"
            on_release: root.export_ics()
            background_normal: ""
            background_color: 0.0, 0.45, 0.75, 1
            color: 1, 1, 1, 1

<RVLabel@Label>:
    color: 1, 1, 1, 1
"""

@dataclass
class City:
    id: str
    name: str
    lat: float
    lon: float

@dataclass
class HourRecord:
    dt: datetime
    temp: float
    precip: float
    wind: float

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

SETTINGS_FILE = "settings.json"
CACHE_FILE = "cache.json"

DEFAULT_SETTINGS = {
    "default_city_id": None,
    "alert_thresholds": {
        "max_wind": 8.0,
        "max_precip": 0.0,
        "min_temp": 5.0,
        "max_temp": 28.0
    },
    "language": "pl",
    "theme": "light"
}

def load_json(path: str, default: Any) -> Any:
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def save_json(path: str, data: Any) -> None:
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Nie udało się zapisać {path}: {e}")

def build_cache_key(city: City, day: date) -> str:
    return f"{city.lat:.4f},{city.lon:.4f},{day.isoformat()}"

def validate_coordinates(lat: float, lon: float) -> bool:
    return -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0

class RootWidget(BoxLayout):
    city_names = ListProperty([])
    city_text = StringProperty("")
    summary_text = StringProperty("Dzienne podsumowanie: —")
    date_text = StringProperty("")
    offline_text = StringProperty("")

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.cities: Dict[str, City] = {}
        self.city_by_name: Dict[str, City] = {}
        self.records_full: List[HourRecord] = []
        self.records_filtered: List[HourRecord] = []
        self.current_city = None
        self.current_date: date | None = None

        # settings and cache
        self.settings = load_json(SETTINGS_FILE, DEFAULT_SETTINGS)
        # ensure all keys exist
        for k, v in DEFAULT_SETTINGS.items():
            if k not in self.settings:
                self.settings[k] = v
        save_json(SETTINGS_FILE, self.settings)

        self.cache: Dict[str, Any] = load_json(CACHE_FILE, {})
        self.alerts = self.settings.get("alert_thresholds", DEFAULT_SETTINGS["alert_thresholds"])
        self.offline_text = ""

        self.load_cities_from_csv("miasta.csv")

        # domyślna data = dziś
        from datetime import date as _date
        self.date_text = _date.today().isoformat()

    def load_cities_from_csv(self, path: str):
        if not os.path.exists(path):
            print("Brak pliku miasta.csv – dodaj obok main.py")
            return

        with open(path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f, delimiter=";")
            for row in reader:
                try:
                    cid = row["id"].strip()
                    name = row["name"].strip()
                    lat = float(row["lat"].replace(",", "."))
                    lon = float(row["lon"].replace(",", "."))
                except Exception:
                    continue
                if not validate_coordinates(lat, lon):
                    continue
                city = City(cid, name, lat, lon)
                self.cities[cid] = city
                self.city_by_name[name] = city

            self.city_names = [c.name for c in self.cities.values()]

            # ustaw domyślne miasto z settings.json
            default_id = self.settings.get("default_city_id") if hasattr(self, "settings") else None
            if default_id and default_id in self.cities:
                city = self.cities[default_id]
                self.current_city = city
                self.city_text = city.name

    def on_city_selected(self, name: str):
        self.current_city = self.city_by_name.get(name)
        self.city_text = name

    def fetch_forecast(self):
        if not self.current_city:
            self.summary_text = "Wybierz miasto."
            return

        from datetime import datetime as _dt, date as _date
        try:
            day = _dt.strptime(self.ids.date_input.text.strip(), "%Y-%m-%d").date()
        except Exception:
            day = _date.today()
            self.ids.date_input.text = day.isoformat()

        self.current_date = day

        try:
            records, summary = self.fetch_open_meteo(self.current_city, day)
        except Exception as e:
            self.summary_text = f"Błąd pobierania: {e}"
            return

        self.records_full = records
        self.apply_filters()
        self.update_summary(summary)

    def fetch_open_meteo(self, city: City, day: date):
        params = {
            "latitude": city.lat,
            "longitude": city.lon,
            "hourly": "temperature_2m,precipitation,windspeed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,windspeed_10m_max",
            "timezone": "auto",
            "start_date": day.isoformat(),
            "end_date": day.isoformat()
        }
        cache_key = build_cache_key(city, day)

        try:
            resp = requests.get(OPEN_METEO_URL, params=params, timeout=8)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            # offline / timeout -> użyj cache jeśli dostępny
            if cache_key in self.cache:
                data = self.cache[cache_key]["data"]
                self.offline_text = "OFFLINE – używam danych z cache"
                return self.parse_open_meteo_data(data)
            raise RuntimeError("Brak połączenia z siecią oraz brak danych w cache.")

        if resp.status_code == 429:
            # rate limit
            if cache_key in self.cache:
                self.offline_text = "OFFLINE – limit API, używam danych z cache"
                data = self.cache[cache_key]["data"]
                return self.parse_open_meteo_data(data)
            raise RuntimeError("Przekroczono limit zapytań API (HTTP 429). Spróbuj później.")

        if resp.status_code != 200:
            # inne błędy HTTP
            if cache_key in self.cache:
                self.offline_text = "OFFLINE – błąd API, używam danych z cache"
                data = self.cache[cache_key]["data"]
                return self.parse_open_meteo_data(data)
            raise RuntimeError(f"API zwróciło błąd HTTP {resp.status_code}.")

        self.offline_text = ""
        data = resp.json()

        # zapis do cache
        from datetime import datetime as _dt
        self.cache[cache_key] = {
            "timestamp": _dt.now().isoformat(),
            "data": data,
        }
        save_json(CACHE_FILE, self.cache)

        return self.parse_open_meteo_data(data)

    def parse_open_meteo_data(self, data: Dict[str, Any]):
        hourly = data.get("hourly", {})
        times = hourly.get("time", [])
        temps = hourly.get("temperature_2m", [])
        precs = hourly.get("precipitation", [])
        winds = hourly.get("windspeed_10m", [])

        records: List[HourRecord] = []
        for t, temp, prec, wind in zip(times, temps, precs, winds):
            try:
                dt = datetime.fromisoformat(t)
            except ValueError:
                dt = datetime.strptime(t, "%Y-%m-%dT%H:%M")
            records.append(
                HourRecord(
                    dt=dt,
                    temp=float(temp),
                    precip=float(prec),
                    wind=float(wind),
                )
            )

        daily = data.get("daily", {})
        summary = {
            "t_max": (daily.get("temperature_2m_max") or [None])[0],
            "t_min": (daily.get("temperature_2m_min") or [None])[0],
            "prec_sum": (daily.get("precipitation_sum") or [None])[0],
            "wind_max": (daily.get("windspeed_10m_max") or [None])[0],
        }
        return records, summary

    def apply_filters(self):
        if not self.records_full:
            self.records_filtered = []
            self.update_list()
            return

        try:
            h_from = int(self.ids.hour_from.text or 0)
            h_to = int(self.ids.hour_to.text or 23)
        except ValueError:
            h_from, h_to = 0, 23

        if h_to < h_from:
            h_from, h_to = h_to, h_from

        try:
            wind_thr = float(self.ids.max_wind.text or "0")
        except ValueError:
            wind_thr = 0.0

        precip_mode = self.ids.precip_mode.text

        filtered: List[HourRecord] = []
        for r in self.records_full:
            hour = r.dt.hour
            if not (h_from <= hour <= h_to):
                continue

            if precip_mode == "Bez opadu" and r.precip != 0:
                continue
            if precip_mode == "Tylko z opadem" and r.precip <= 0:
                continue
            if wind_thr > 0 and r.wind >= wind_thr:
                continue

            filtered.append(r)

        # sortowanie
        sort_mode = self.ids.sort_mode.text if "sort_mode" in self.ids else "Godzina"
        if sort_mode == "Temp ↑":
            filtered.sort(key=lambda r: r.temp)
        elif sort_mode == "Temp ↓":
            filtered.sort(key=lambda r: r.temp, reverse=True)
        else:
            filtered.sort(key=lambda r: r.dt)

        self.records_filtered = filtered
        self.update_list()

    def update_summary(self, summary: Dict[str, Any]):
        if not summary or summary["t_max"] is None:
            self.summary_text = "Dzienne podsumowanie: —"
            return

        self.summary_text = (
            f"Tmax = {summary['t_max']:.1f} °C, "
            f"Tmin = {summary['t_min']:.1f} °C, "
            f"Opad = {summary['prec_sum']:.1f} mm, "
            f"Wiatr max = {summary['wind_max']:.1f}"
        )

    def update_list(self):
        items = []
        for r in self.records_filtered:
            txt = (
                f"{r.dt.strftime('%H:%M')}  |  "
                f"{r.temp:.1f}°C  |  "
                f"{r.precip:.2f}mm  |  "
                f"{r.wind:.1f}"
            )
            items.append({"text": txt})
        self.ids.rv.data = items
        self.update_chart()

    def update_chart(self):
        if not self.records_filtered:
            if "chart_image" in self.ids:
                self.ids.chart_image.source = ""
            return
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".png")
        tmp_path = tmp.name
        tmp.close()
        try:
            self._save_chart_png_internal(tmp_path)
            if "chart_image" in self.ids:
                self.ids.chart_image.source = tmp_path
        except Exception:
            pass

    # --- EXPORTS ---

    def export_csv(self):
        if not self.records_filtered or not self.current_city or not self.current_date:
            self.summary_text = "Brak danych do eksportu CSV."
            return
        filename = f"plan_pogoda_{self.current_city.name}_{self.current_date.isoformat()}.csv"
        filename = filename.replace(" ", "_")
        try:
            with open(filename, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f, delimiter=";")
                writer.writerow(["godzina", "temp", "opad", "wiatr"])
                for r in self.records_filtered:
                    writer.writerow([
                        r.dt.strftime("%Y-%m-%d %H:%M"),
                        f"{r.temp:.1f}",
                        f"{r.precip:.2f}",
                        f"{r.wind:.1f}",
                    ])
        except Exception as e:
            self.summary_text = f"Błąd zapisu CSV: {e}"
            return
        self.summary_text = f"Zapisano CSV: {filename}"

    def _save_chart_png_internal(self, path: str):
        if not HAS_MPL:
            raise RuntimeError("Matplotlib nie jest dostępny na tej platformie.")

        if not self.records_filtered:
            raise RuntimeError("Brak danych do wykresu.")

        fig = Figure(figsize=(6, 3))
        ax = fig.add_subplot(111)
        xs = [r.dt for r in self.records_filtered]
        ys = [r.temp for r in self.records_filtered]
        ax.plot(xs, ys, marker="o")
        ax.set_xlabel("Czas")
        ax.set_ylabel("Temperatura [°C]")
        fig.autofmt_xdate()
        fig.savefig(path, dpi=120, bbox_inches="tight")

    def export_png(self):
        if not self.records_filtered or not self.current_city or not self.current_date:
            self.summary_text = "Brak danych do wykresu."
            return
        filename = f"wykres_{self.current_city.name}_{self.current_date.isoformat()}.png"
        filename = filename.replace(" ", "_")
        try:
            self._save_chart_png_internal(filename)
        except Exception as e:
            self.summary_text = f"Błąd zapisu PNG: {e}"
            return
        self.summary_text = f"Wykres zapisany: {filename}"

    def export_pdf(self):
        if not HAS_REPORTLAB:
            self.summary_text = "Eksport PDF nie jest dostępny na tej platformie."
            return
        if not self.records_filtered or not self.current_city or not self.current_date:
            self.summary_text = "Brak danych do raportu PDF."
            return
        filename = f"plan_dnia_{self.current_city.name}_{self.current_date.isoformat()}.pdf"
        filename = filename.replace(" ", "_")

        # wygeneruj tymczasowy wykres PNG
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".png")
        tmp_path = tmp.name
        tmp.close()
        try:
            self._save_chart_png_internal(tmp_path)
        except Exception as e:
            self.summary_text = f"Błąd generowania wykresu do PDF: {e}"
            return

        try:
            c = pdf_canvas.Canvas(filename, pagesize=A4)
            width, height = A4

            title = f"Plan dnia – {self.current_city.name} – {self.current_date.isoformat()}"
            c.setFont("Helvetica-Bold", 16)
            c.drawString(40, height - 40, title)

            # tabela
            y = height - 80
            c.setFont("Helvetica-Bold", 10)
            c.drawString(40, y, "Godzina")
            c.drawString(120, y, "Temp [°C]")
            c.drawString(200, y, "Opad [mm]")
            c.drawString(280, y, "Wiatr")
            y -= 14
            c.setFont("Helvetica", 10)

            for r in self.records_filtered[:30]:
                if y < 200:
                    break
                c.drawString(40, y, r.dt.strftime("%H:%M"))
                c.drawString(120, y, f"{r.temp:.1f}")
                c.drawString(200, y, f"{r.precip:.2f}")
                c.drawString(280, y, f"{r.wind:.1f}")
                y -= 14

            # wykres
            img_height = 140
            img_width = width - 80
            c.drawImage(tmp_path, 40, 40, img_width, img_height, preserveAspectRatio=True, anchor="sw")

            c.showPage()
            c.save()
        except Exception as e:
            self.summary_text = f"Błąd zapisu PDF: {e}"
            return
        finally:
            try:
                os.remove(tmp_path)
            except Exception:
                pass

        self.summary_text = f"Raport PDF zapisany: {filename}"

    def export_ics(self):
        if not self.records_filtered or not self.current_city or not self.current_date:
            self.summary_text = "Brak danych do wygenerowania ICS."
            return

        alerts = self.alerts
        good: List[HourRecord] = []
        for r in self.records_filtered:
            if (
                r.precip <= alerts["max_precip"]
                and alerts["min_temp"] <= r.temp <= alerts["max_temp"]
                and r.wind <= alerts["max_wind"]
            ):
                good.append(r)

        if not good:
            self.summary_text = "Brak godzin sprzyjającej pogody."
            return

        from datetime import datetime as _dt
        now = _dt.utcnow().strftime("%Y%m%dT%H%M%SZ")

        def fmt_dt(dt: datetime) -> str:
            return dt.strftime("%Y%m%dT%H%M%S")

        lines = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Meteo Planner MOBI//EN",
        ]

        for i, r in enumerate(good):
            start = r.dt
            end = r.dt.replace(minute=0, second=0)
            uid = f"{start.strftime('%Y%m%dT%H%M%S')}-{i}@meteoplanner-mobi"
            summary = f"Sprzyjająca pogoda – {self.current_city.name}"
            desc = (
                f"Temperatura: {r.temp:.1f} °C, "
                f"opad: {r.precip:.2f} mm, "
                f"wiatr: {r.wind:.1f}"
            )
            lines.extend([
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{now}",
                f"DTSTART:{fmt_dt(start)}",
                f"DTEND:{fmt_dt(end)}",
                f"SUMMARY:{summary}",
                f"DESCRIPTION:{desc}",
                "END:VEVENT",
            ])

        lines.append("END:VCALENDAR")

        filename = f"sprzyjajaca_pogoda_{self.current_city.name}_{self.current_date.isoformat()}.ics"
        filename = filename.replace(" ", "_")
        try:
            with open(filename, "w", encoding="utf-8") as f:
                f.write("\r\n".join(lines))
        except Exception as e:
            self.summary_text = f"Błąd zapisu ICS: {e}"
            return

        self.summary_text = f"Plik ICS zapisany: {filename}"

class MeteoApp(App):
    def build(self):
        Builder.load_string(KV)
        return RootWidget()

if __name__ == "__main__":
    MeteoApp().run()