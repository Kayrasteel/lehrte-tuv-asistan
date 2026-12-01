import os
import json
import asyncio
from fastapi import FastAPI, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

app = FastAPI(title="Ingenieurbüro Yavuz - TÜV Copilot")
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")


class DefectRequest(BaseModel):
    transcript: str
    vehicle_plate: str = ""
    lang: str = "de"


@app.get("/health")
async def health_check():
    return {"status": "ok", "service": "Ingenieurbüro Yavuz TÜV Copilot"}


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request=request, name="index.html", context={})


@app.post("/api/analyze-document")
async def analyze_document(
    file: UploadFile = File(...),
    abe_file: UploadFile | None = File(None),
    doc_type: str = Form("fahrzeugschein"),
    lang: str = Form("de")
):
    image_bytes = await file.read()
    abe_image_bytes = await abe_file.read() if abe_file and abe_file.filename else None
    size_kb = round(len(image_bytes) / 1024, 1)

    async def event_stream():
        msg_wait = (
            f"Bild empfangen ({size_kb} KB) – OCR, §19/§21-Abgleich & Schwachstellen-Check..."
            if lang == "de"
            else f"Görsel alındı ({size_kb} KB) – OCR, §19/§21 kontrolü ve kronik arıza taraması..."
        )
        yield json.dumps({"status": "progress", "message": msg_wait}) + "\n"
        await asyncio.sleep(0.5)

        if GEMINI_API_KEY:
            try:
                from google import genai
                from google.genai import types
                client = genai.Client(
                    api_key=GEMINI_API_KEY,
                    http_options=types.HttpOptions(api_version="v1beta"),
                )
                prompt = (
                    "Du bist der Dokumentationsassistent für Prüfingenieure von Ingenieurbüro Yavuz, "
                    "TÜV SÜD Partner in Lehrte. Analysiere das bereitgestellte Fahrzeugdokument sachlich "
                    "und unterstütze die Prüfung; stelle keine nicht belegten Tatsachen als sicher dar und "
                    "erfinde keine Fahrzeugdaten oder Mängel. Gib ausschließlich ein sauberes JSON-Objekt "
                    "ohne Markdown oder Vorwort zurück. Das JSON muss mindestens diese Schlüssel enthalten: "
                    "fahrzeug_daten (Objekt mit erkannten Fahrzeugangaben; unbekannte "
                    "Werte als null), pruef_ergebnis (genau einer der Werte OM, GM, EM, VU; nur soweit aus "
                    "dem Dokument ableitbar, andernfalls OM), maengel_liste (Liste erkannter bzw. zu prüfender "
                    "Punkte, leer wenn keine erkennbar sind) und kunden_zusammenfassung_tr (kurze, klare "
                    "Zusammenfassung auf Türkisch). Die Dokumentenanalyse allein ist keine amtliche HU- oder "
                    "Änderungsabnahmeentscheidung. Wenn zwei Bilder übermittelt wurden, ist das erste der Fahrzeugschein "
                    "(Zulassungsbescheinigung Teil I) und das zweite die ABE/das Teilegutachten. Lies beide Dokumente, "
                    "vergleiche Fahrzeugidentität und relevante Fahrzeugdaten mit Verwendungsbereich und Auflagen des "
                    "Bauteil-Gutachtens. Ergänze in diesem Fall exakt den JSON-Schlüssel §19_3_aenderungsabnahme "
                    "mit einem Objekt aus erforderlich (true/false/null), begruendung (kurzer beleggestützter Text) und "
                    "offene_punkte (Liste; unbekannte Werte nicht erraten). Beurteile eine Änderungsabnahme nur anhand "
                    "des lesbaren Gutachtens samt Auflagen; bei unklarem oder unvollständigem Dokument erforderlich=null. "
                    "Bei nur einem Bild setze §19_3_aenderungsabnahme auf null."
                )
                contents = [
                    types.Part.from_bytes(data=image_bytes, mime_type=file.content_type or "image/jpeg"),
                ]
                if abe_image_bytes:
                    contents.extend([
                        "Zweites Bild: ABE / Teilegutachten. Mit dem ersten Bild (Fahrzeugschein) abgleichen.",
                        types.Part.from_bytes(
                            data=abe_image_bytes,
                            mime_type=abe_file.content_type or "image/jpeg",
                        ),
                    ])
                contents.append(prompt)
                from google.genai import errors

                models = ("gemini-2.5-flash", "gemini-3.8-flash", "gemini-3.1-pro-preview")
                for index, model in enumerate(models):
                    try:
                        resp = await asyncio.to_thread(
                            client.models.generate_content, model=model, contents=contents
                        )
                        break
                    except errors.APIError as exc:
                        if exc.code not in (429, 404, 503) or index == len(models) - 1:
                            raise
                clean_text = resp.text.strip().removeprefix("```json").removesuffix("```").strip()
                try:
                    parsed = json.loads(clean_text)
                    yield json.dumps({"status": "done", "data": parsed, "mode": "live"}) + "\n"
                except Exception:
                    yield json.dumps({"status": "done", "raw_ai": resp.text, "mode": "live"}) + "\n"
                return
            except Exception as e:
                yield json.dumps({"status": "error", "message": f"API Fehler: {str(e)}"}) + "\n"
                return

        await asyncio.sleep(0.5)
        if doc_type == "abe":
            result = {
                "fahrzeug": "BMW 5er Reihe (Typ 560L / E60) – HSN: 0005 / TSN: 866",
                "modifikation": (
                    "Sonderräder 8,5Jx19 ET18 mit Bereifung 245/35 R19 & 255/35 R19"
                    if lang == "de"
                    else "Özel alaşım jant 8,5Jx19 ET18 (245/35 R19 ön & 255/35 R19 arka lastik)"
                ),
                "status": (
                    "Eintragungspflichtig nach §19(3) StVZO (Auflage A01/K1a)"
                    if lang == "de"
                    else "§19(3) StVZO kapsamında ruhsata işletme zorunlu (Koşul A01/K1a)"
                ),
                "pruefpunkte": (
                    [
                        "Radabdeckung an Achse 1 & 2 (30° vor / 50° hinter Radmitte) prüfen",
                        "Freigängigkeit bei voller Einfederung (Diagonaltest) kontrollieren",
                        "KBA-Nummer auf Felgeninnenseite mit Gutachten abgleichen"
                    ]
                    if lang == "de"
                    else [
                        "1. ve 2. aksta çamurluk taşma payını (teker merkezinden 30° ön / 50° arka) kontrol et",
                        "Tam esneme (çapraz yükleme testi) sırasında davlumbaz sürtme payına bak",
                        "Jant iç yüzeyindeki KBA numarasını ABE belgesiyle eşleştir"
                    ]
                ),
                "bekannte_schwachstellen": (
                    [
                        "Zugstreben-Gummilager Vorderachse (häufig ausgeschlagen)",
                        "Bremsleitungen über Hinterachse (Korrosion prüfen)",
                        "Ölverlust am Ventildeckel / Kurbelgehäuseentlüftung"
                    ]
                    if lang == "de"
                    else [
                        "Ön aks gergi kolu burçları (bu kasada sık boşluk yapar)",
                        "Arka aks üstü fren rekorları (korozyon/pas kontrolü)",
                        "Külbütör kapağı ve karter havalandırması yağ kaçağı"
                    ]
                )
            }
        else:
            result = {
                "fahrzeug": "VW Golf VII 2.0 TDI – HSN: 0603 / TSN: BKP",
                "modifikation": (
                    "Feld 15.1/15.2: 205/55 R16 91V | Feld 22: H&R Federn 28840-1 eingetragen"
                    if lang == "de"
                    else "Alan 15.1/15.2: 205/55 R16 91V | Alan 22: H&R spor yaylar 28840-1 ruhsata işli"
                ),
                "status": (
                    "Zulassungsbescheinigung vollständig – Keine offenen Auflagen"
                    if lang == "de"
                    else "Ruhsat kayıtları eksiksiz – Açıkta kalan yasal şerh yok"
                ),
                "pruefpunkte": (
                    [
                        "FIN (Feld E) am Federbeindom rechts mit Dokument abgleichen",
                        "Restfederweg und Kennzeichnung der H&R Federn (VA/HA) sichten",
                        "Nächste HU-Fälligkeit und Emissionsklasse (Euro 6) verifizieren"
                    ]
                    if lang == "de"
                    else [
                        "Sağ amortisör kulesindeki şasi numarasını (FIN / Alan E) ruhsatla karşılaştır",
                        "H&R yayların ön/arka kod baskılarını ve kalan süspansiyon stroğunu kontrol et",
                        "Bir sonraki HU muayene tarihini ve Euro 6 emisyon sınıfını doğrula"
                    ]
                ),
                "bekannte_schwachstellen": (
                    [
                        "Hintere Querlenkerlager Vorderachse (Rissbildung)",
                        "Bremsscheiben Hinterachse (Tragbild / Korrosion bei wenig Last)",
                        "Stoßdämpfer-Staubschutzmanschetten & Anschlagpuffer hinten"
                    ]
                    if lang == "de"
                    else [
                        "Ön salıncak arka burçları (kauçuk yırtılması)",
                        "Arka fren diskleri (az yüklü kullanımda paslanma / yüzey bozukluğu)",
                        "Arka amortisör toz körükleri ve darbe takozları"
                    ]
                )
            }
        if abe_image_bytes:
            result["§19_3_aenderungsabnahme"] = {
                "erforderlich": None,
                "begruendung": "Demo-Modus: Die beiden Dokumente wurden nicht durch Gemini abgeglichen.",
                "offene_punkte": ["Für eine belastbare Bewertung Gemini-Analyse aktivieren."],
            }
        else:
            result["§19_3_aenderungsabnahme"] = None
        yield json.dumps({"status": "done", "data": result, "mode": "demo"}) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@app.post("/api/classify-defects")
async def classify_defects(req: DefectRequest):
    text = req.transcript.strip()
    if not text:
        err = "Kein Sprachtext erkannt." if req.lang == "de" else "Sesli metin algılanamadı."
        return JSONResponse({"error": err}, status_code=400)

    parts = [p.strip() for p in text.replace(" und ", ",").replace(" ve ", ",").split(",") if p.strip()]
    classified = []
    overall = "OM (Ohne festgestellte Mängel)" if req.lang == "de" else "OM (Kusur Tespit Edilmedi)"
    has_em_or_vu = False

    for item in parts:
        low = item.lower()
        # Resmi Mängelbaum kodu tahmini
        if any(w in low for w in ["bremsschlauch", "bremsleitung", "brems", "fren"]):
            tree_code = "1.1.11 / 1.1.12"
        elif any(w in low for w in ["querlenker", "achsmanschette", "spurstange", "feder", "salıncak", "rot", "aks"]):
            tree_code = "5.3.3 / 5.3.4"
        elif any(w in low for w in ["licht", "scheinwerfer", "blinker", "kennzeichenbeleuchtung", "far", "sinyal", "plaka lambası"]):
            tree_code = "4.7.1 / 4.1.2"
        elif any(w in low for w in ["reifen", "profil", "lastik"]):
            tree_code = "5.2.3"
        elif any(w in low for w in ["auspuff", "dpf", "öl", "egzoz", "yağ"]):
            tree_code = "8.2.1 / 8.4.1"
        else:
            tree_code = "6.1.1"

        if any(w in low for w in ["bremsversagen", "achse gebrochen", "verkehrsunsicher", "fren tutmuyor", "aks kırık"]):
            code = "VU"
            label = "Verkehrsunsicher (Plakette entfernen)" if req.lang == "de" else "Trafiğe Çıkamaz (VU – Plaket sökülür)"
            overall = "VU – Verkehrsunsicher" if req.lang == "de" else "VU – Trafik Güvenliği Tehlikeli"
            has_em_or_vu = True
        elif any(w in low for w in ["bruch", "gerissen", "bremsschlauch", "porös", "manschette", "querlenker", "spiel", "abgefahren", "auspuff", "dpf", "fren hortumu", "salıncak", "boşluk", "çatlak", "körük"]):
            code = "EM"
            label = "Erheblicher Mangel (Nachprüfung erforderlich)" if req.lang == "de" else "Ağır Kusur (EM – Tekrar muayene gerekir)"
            has_em_or_vu = True
            if "VU" not in overall:
                overall = "EM – Plakette nicht zugeteilt" if req.lang == "de" else "EM – Muayene Onaylanmadı (Plaket Verilmedi)"
        else:
            code = "GM"
            label = "Geringer Mangel (Unverzügliche Beseitigung)" if req.lang == "de" else "Hafif Kusur (GM – En kısa sürede giderilmeli)"
            if overall.startswith("OM"):
                overall = "GM – Plakette zugeteilt (Hinweis)" if req.lang == "de" else "GM – Plaket Verildi (Hafif Kusur Notu)"

        classified.append({
            "befund": item[0].upper() + item[1:],
            "kategorie": code,
            "tree_code": tree_code,
            "beschreibung": label
        })

    header = "PRÜFBERICHT-ENTWURF" if req.lang == "de" else "MUAYENE RAPOR TASLAĞI"
    plate_lbl = "Kennzeichen" if req.lang == "de" else "Plaka"
    res_lbl = "Gesamtergebnis" if req.lang == "de" else "Genel Sonuç"
    plate_val = req.vehicle_plate or ("Nicht angegeben" if req.lang == "de" else "Belirtilmedi")

    report_lines = [
        f"{header} | Ingenieurbüro Yavuz (TÜV SÜD Partner Lehrte)",
        f"{plate_lbl}: {plate_val}",
        f"{res_lbl}: {overall}",
        "-" * 52
    ]
    for idx, c in enumerate(classified, 1):
        report_lines.append(f"{idx}. [{c['kategorie']} | {c['tree_code']}] {c['befund']} -> {c['beschreibung']}")

    # Müşteriye WhatsApp / SMS Özeti
    if req.lang == "de":
        cust_lines = [
            f"Guten Tag, hier ist die Zusammenfassung Ihrer HU-Prüfung (Ingenieurbüro Yavuz, Lehrte) für Fahrzeug {plate_val}:",
            f"Ergebnis: {overall}",
            "",
            "Festgestellte Punkte für die Werkstatt:"
        ]
        for c in classified:
            cust_lines.append(f"• {c['befund']} ({c['kategorie']})")
        if has_em_or_vu:
            cust_lines.append("\nBitte lassen Sie die Mängel fachgerecht beheben und stellen Sie das Fahrzeug innerhalb von 1 Monat zur Nachprüfung vor.")
        else:
            cust_lines.append("\nDie HU-Plakette wurde zugeteilt. Gute Fahrt!")
    else:
        cust_lines = [
            f"Merhaba, {plate_val} plakalı aracınızın TÜV SÜD muayene özeti (Ingenieurbüro Yavuz, Lehrte):",
            f"Sonuç: {overall}",
            "",
            "Serviste yaptırılması gereken maddeler:"
        ]
        for c in classified:
            cust_lines.append(f"• {c['befund']} ({c['kategorie']})")
        if has_em_or_vu:
            cust_lines.append("\nLütfen bu kusurları giderdikten sonra 1 ay içinde tekrar muayene (Nachprüfung) için istasyonumuza geliniz.")
        else:
            cust_lines.append("\nMuayene onaylandı ve plaketiniz verildi. İyi yolculuklar!")

    return {
        "overall": overall,
        "items": classified,
        "formatted_report": "\n".join(report_lines),
        "customer_summary": "\n".join(cust_lines)
    }
