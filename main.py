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


class AnalyzeDefectsRequest(BaseModel):
    defects: list[str]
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
        progress_labels = {
            "reifen_kba": ("Reifen-/KBA-Abgleich", "Lastik/KBA uyumluluk kontrolü"),
            "unfall": ("Unfallschaden-Vorprüfung", "Kaza hasarı ön incelemesi"),
            "oldtimer": ("§23 StVZO Oldtimer-Vorprüfung", "§23 StVZO klasik araç ön kontrolü"),
        }
        label_de, label_tr = progress_labels.get(doc_type, ("§19/§21-Abgleich & Schwachstellen-Check", "§19/§21 kontrolü ve kronik arıza taraması"))
        msg_wait = (
            f"Bild empfangen ({size_kb} KB) – OCR, {label_de}..."
            if lang == "de"
            else f"Görsel alındı ({size_kb} KB) – OCR, {label_tr}..."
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
                mode_instructions = {
                    "reifen_kba": (
                        "Spezialmodus Reifen/KBA: Lies aus dem Fahrzeugschein Achslasten (Felder 7/8) und "
                        "Geschwindigkeits-/Reifenangaben (insbesondere Feld 15 sowie vorhandene Auflagen). "
                        "Lies aus dem weiteren Bild die Reifenseitenwand (Dimension, Lastindex, Geschwindigkeitsindex) "
                        "und eine erkennbare KBA-Nummer der Felge. Vergleiche Werte nur, wenn lesbar; kennzeichne "
                        "fehlende Angaben als null/offene Punkte und behaupte keine Freigabe ohne passende Unterlagen. "
                        "Gib zusätzlich den Schlüssel reifen_kba_pruefung mit den Unterfeldern erkannte_reifendaten, "
                        "erkannte_kba_nummer, kompatibilitaet (ja/nein/unklar) und begruendung zurück."
                    ),
                    "unfall": (
                        "Spezialmodus Unfallschaden: Beschreibe auf den Fotos sichtbare Schäden und ordne betroffene "
                        "Bauteile vorsichtig Erneuern oder Instandsetzen zu; wenn eine Sichtprüfung nicht genügt, "
                        "markiere die Entscheidung als offen. Prüfe Hinweise auf mögliche verdeckte Schäden an "
                        "ADAS-/Radar-Sensoren, Halterungen, Stoßfängerträgern und Kalibrierbedarf nur als Vorverdacht; "
                        "keine Diagnose aus dem Foto behaupten. Gib zusätzlich den Schlüssel unfall_vorpruefung mit "
                        "sichtbare_schaeden (Liste aus bauteil, empfehlung Erneuern/Instandsetzen/Prüfen, begruendung), "
                        "adas_radar_vorverdacht (ja/nein/unklar) und offene_pruefungen zurück."
                    ),
                    "oldtimer": (
                        "Spezialmodus Oldtimer: Lies, soweit vorhanden, die Erstzulassung (Zulassungsbescheinigung "
                        "Teil I, Feld B) und erkennbare Fahrzeug-/Bauteilangaben. Führe eine unverbindliche Vorprüfung "
                        "für §23 StVZO / H-Kennzeichen durch: 30-Jahres-Kriterium ab Erstzulassung und Hinweise auf "
                        "zeitgenössischen Zustand bzw. zeitgenössische Umbauten. Fehlen Datum oder Belege, Ergebnis "
                        "unklar und offene Nachweise benennen; keine amtliche Begutachtung ersetzen. Gib zusätzlich "
                        "oldtimer_vorpruefung mit erstzulassung, dreissig_jahre_kriterium (erfuellt/nicht_erfuellt/unklar), "
                        "zeitgenoessische_kompatibilitaet (plausibel/nicht_plausibel/unklar), begruendung und "
                        "offene_nachweise zurück."
                    ),
                }
                mode_instruction = mode_instructions.get(doc_type, "")
                prompt = (
                    "Du bist der Dokumentationsassistent für Prüfingenieure von Ingenieurbüro Yavuz, "
                    "TÜV SÜD Partner in Lehrte. Analysiere das bereitgestellte Fahrzeugdokument sachlich "
                    "und unterstütze die Prüfung; stelle keine nicht belegten Tatsachen als sicher dar und "
                    "erfinde keine Fahrzeugdaten oder Mängel. Gib ausschließlich ein sauberes JSON-Objekt "
                    "ohne Markdown oder Vorwort zurück. Das JSON muss mindestens diese Schlüssel enthalten: "
                    "fahrzeug_daten (Objekt mit erkannten Fahrzeugangaben; unbekannte "
                    "Werte als null), pruef_ergebnis (genau einer der Werte OM, GM, EM, VU; nur soweit aus "
                    "dem Dokument ableitbar, andernfalls OM), maengel_liste (Liste erkannter bzw. zu prüfender "
                    "Punkte, leer wenn keine erkennbar sind), kunden_zusammenfassung_tr (kurze, klare "
                    "Zusammenfassung auf Türkisch) und kunden_zusammenfassung_de (inhaltlich gleiche, "
                    "professionell formulierte Zusammenfassung auf Deutsch; immer ausgeben, auch wenn sie leer ist). "
                    "Die Dokumentenanalyse allein ist keine amtliche HU- oder "
                    "Änderungsabnahmeentscheidung. Wenn zwei Bilder übermittelt wurden, ist das erste der Fahrzeugschein "
                    "(Zulassungsbescheinigung Teil I) und das zweite die ABE/das Teilegutachten. Lies beide Dokumente, "
                    "vergleiche Fahrzeugidentität und relevante Fahrzeugdaten mit Verwendungsbereich und Auflagen des "
                    "Bauteil-Gutachtens. Ergänze in diesem Fall exakt den JSON-Schlüssel §19_3_aenderungsabnahme "
                    "mit einem Objekt aus erforderlich (true/false/null), begruendung (kurzer beleggestützter Text) und "
                    "offene_punkte (Liste; unbekannte Werte nicht erraten). Beurteile eine Änderungsabnahme nur anhand "
                    "des lesbaren Gutachtens samt Auflagen; bei unklarem oder unvollständigem Dokument erforderlich=null. "
                    "Bei nur einem Bild setze §19_3_aenderungsabnahme auf null. "
                    + mode_instruction
                )
                contents = [
                    types.Part.from_bytes(data=image_bytes, mime_type=file.content_type or "image/jpeg"),
                ]
                if doc_type == "reifen_kba":
                    contents.append(
                        "Bildinhalt für Reifen/KBA-Abgleich: falls vorhanden, dies ist das Foto der Reifenflanke "
                        "und/oder der KBA-Kennzeichnung. Der zuerst übermittelte Upload kann der Fahrzeugschein sein."
                    )
                elif doc_type == "unfall":
                    contents.append(
                        "Bildinhalt für Unfall-Vorprüfung: Unfall-/Schadenfotos; beschreibe nur visuell erkennbare "
                        "Schäden und kennzeichne ADAS-/Radar-Risiken als prüfbedürftigen Vorverdacht."
                    )
                elif doc_type == "oldtimer":
                    contents.append(
                        "Bildinhalt für Oldtimer-Vorprüfung: Fahrzeugschein und/oder Fahrzeug-/Umbaufotos; "
                        "lies die Erstzulassung aus Feld B, falls sichtbar."
                    )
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


@app.post("/api/analyze-defects")
async def analyze_defects(req: AnalyzeDefectsRequest):
    defects = [item.strip() for item in req.defects if item and item.strip()]
    if not defects:
        return JSONResponse({"error": "Mindestens ein Mangel erforderlich."}, status_code=400)

    if not GEMINI_API_KEY:
        return JSONResponse({"error": "Gemini API key is not configured."}, status_code=503)

    try:
        from google import genai
        from google.genai import errors, types

        client = genai.Client(
            api_key=GEMINI_API_KEY,
            http_options=types.HttpOptions(api_version="v1beta"),
        )
        prompt = (
            "Du unterstützt Prüfingenieure bei der Dokumentation erkannter Fahrzeugmängel. "
            "Übersetze und formuliere jeden übermittelten Mangel als präzise, sachliche deutsche "
            "TÜV-Mangelbaum-Formulierung. Erfinde keine Details und gib keine nicht belegte "
            "Mangelbaum-Nummer an; verwende null, wenn kein Code sicher bestimmbar ist. "
            "Klassifiziere jeden Eintrag ausschließlich als GM, EM oder VU nach HU-Kriterien. "
            "Gib ausschließlich JSON zurück, Schema: {\"items\":[{\"eingabe\":string,"
            "\"mangel\":string,\"mangelbaum_code\":string|null,\"kategorie\":\"GM\"|\"EM\"|\"VU\","
            "\"begruendung\":string}],\"gesamtbewertung\":\"GM\"|\"EM\"|\"VU\"}. "
            "Gesamtbewertung ist die schwerste Kategorie der Einzelbefunde. Dies ist nur ein "
            "Dokumentationsvorschlag, keine amtliche Prüfentscheidung. Eingaben: "
            + json.dumps(defects, ensure_ascii=False)
        )
        models = ("gemini-2.5-flash", "gemini-3.8-flash", "gemini-3.1-pro-preview")
        response = None
        for index, model in enumerate(models):
            try:
                response = await asyncio.to_thread(
                    client.models.generate_content,
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(response_mime_type="application/json"),
                )
                break
            except errors.APIError as exc:
                if exc.code not in (429, 404, 503) or index == len(models) - 1:
                    raise

        clean_text = (response.text or "").strip().removeprefix("```json").removesuffix("```").strip()
        data = json.loads(clean_text)
        allowed = {"GM", "EM", "VU"}
        if data.get("gesamtbewertung") not in allowed or not isinstance(data.get("items"), list):
            raise ValueError("Gemini returned an invalid defect analysis schema")
        for item in data["items"]:
            if item.get("kategorie") not in allowed or not item.get("mangel"):
                raise ValueError("Gemini returned an invalid defect item")
        return data
    except Exception as exc:
        return JSONResponse({"error": f"Defektanalyse fehlgeschlagen: {exc}"}, status_code=502)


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
