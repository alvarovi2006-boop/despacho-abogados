"""
Herramienta web para un despacho de abogados.

Flujo:
  1. El usuario sube un archivo .txt con las notas de reunión.
  2. El texto se envía a Claude, que extrae 4 secciones:
       - Resumen de la reunión
       - Acuerdos alcanzados
       - Próximos pasos
       - Fecha del siguiente contacto
  3. El resultado se genera como PDF descargable.
"""

import io
import json
import os
import uuid

import anthropic
from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from reportlab.lib.enums import TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "cambia-esta-clave-en-produccion")

UPLOAD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

ALLOWED_TEXT = {".txt"}

MODEL = "claude-sonnet-4-6"

# La clave se lee del entorno: ANTHROPIC_API_KEY.
claude = anthropic.Anthropic()


SYSTEM_PROMPT = """Eres un asistente jurídico que procesa notas de reuniones de un \
despacho de abogados. A partir del texto que te proporcione el usuario, extrae la \
información y devuélvela EXCLUSIVAMENTE como un objeto JSON válido, sin texto adicional \
ni marcadores de código, con esta estructura exacta:

{
  "resumen": "Resumen claro y conciso de lo tratado en la reunión.",
  "acuerdos": ["Acuerdo 1", "Acuerdo 2"],
  "proximos_pasos": ["Paso 1", "Paso 2"],
  "fecha_siguiente_contacto": "Fecha del próximo contacto o reunión (o 'No especificada')."
}

Escribe en español. Si algún dato no aparece en las notas, indícalo de forma honesta \
en lugar de inventarlo."""


def extraer_secciones(texto):
    """Envía el texto a Claude y devuelve un dict con las 4 secciones."""
    respuesta = claude.messages.create(
        model=MODEL,
        max_tokens=4096,
        system=SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": f"Notas de la reunión:\n\n{texto}",
            }
        ],
    )

    contenido = next((b.text for b in respuesta.content if b.type == "text"), "")
    return _parsear_json(contenido)


def _parsear_json(contenido):
    """Parsea el JSON devuelto por el modelo de forma tolerante."""
    contenido = contenido.strip()
    # Por si el modelo envolviera el JSON en un bloque ```json ... ```
    if contenido.startswith("```"):
        contenido = contenido.split("```", 2)[1]
        if contenido.lstrip().startswith("json"):
            contenido = contenido.lstrip()[4:]
    inicio = contenido.find("{")
    fin = contenido.rfind("}")
    if inicio != -1 and fin != -1:
        contenido = contenido[inicio : fin + 1]
    datos = json.loads(contenido)

    return {
        "resumen": datos.get("resumen", "No disponible."),
        "acuerdos": datos.get("acuerdos", []) or [],
        "proximos_pasos": datos.get("proximos_pasos", []) or [],
        "fecha_siguiente_contacto": datos.get(
            "fecha_siguiente_contacto", "No especificada."
        ),
    }


def generar_pdf(datos, nombre_origen):
    """Genera el PDF en memoria y devuelve un BytesIO."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
        leftMargin=2.2 * cm,
        rightMargin=2.2 * cm,
        title="Acta de reunión",
    )

    estilos = getSampleStyleSheet()
    estilo_titulo = ParagraphStyle(
        "TituloDoc",
        parent=estilos["Title"],
        fontSize=20,
        spaceAfter=6,
    )
    estilo_sub = ParagraphStyle(
        "Subtitulo",
        parent=estilos["Normal"],
        fontSize=9,
        textColor="#666666",
        spaceAfter=18,
    )
    estilo_seccion = ParagraphStyle(
        "Seccion",
        parent=estilos["Heading2"],
        fontSize=13,
        textColor="#1a3c5e",
        spaceBefore=14,
        spaceAfter=6,
    )
    estilo_texto = ParagraphStyle(
        "Cuerpo",
        parent=estilos["Normal"],
        fontSize=11,
        leading=16,
        alignment=TA_JUSTIFY,
    )
    estilo_item = ParagraphStyle(
        "Item",
        parent=estilo_texto,
        leftIndent=14,
        spaceAfter=4,
    )

    elementos = [
        Paragraph("Acta de reunión", estilo_titulo),
        Paragraph(f"Documento generado a partir de: {nombre_origen}", estilo_sub),
    ]

    def esc(t):
        return (
            str(t)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

    elementos.append(Paragraph("Resumen de la reunión", estilo_seccion))
    elementos.append(Paragraph(esc(datos["resumen"]), estilo_texto))

    elementos.append(Paragraph("Acuerdos alcanzados", estilo_seccion))
    if datos["acuerdos"]:
        for a in datos["acuerdos"]:
            elementos.append(Paragraph(f"&bull;&nbsp;{esc(a)}", estilo_item))
    else:
        elementos.append(Paragraph("No se registraron acuerdos.", estilo_texto))

    elementos.append(Paragraph("Próximos pasos", estilo_seccion))
    if datos["proximos_pasos"]:
        for p in datos["proximos_pasos"]:
            elementos.append(Paragraph(f"&bull;&nbsp;{esc(p)}", estilo_item))
    else:
        elementos.append(Paragraph("No se registraron próximos pasos.", estilo_texto))

    elementos.append(Paragraph("Fecha del siguiente contacto", estilo_seccion))
    elementos.append(Paragraph(esc(datos["fecha_siguiente_contacto"]), estilo_texto))

    elementos.append(Spacer(1, 1 * cm))

    doc.build(elementos)
    buffer.seek(0)
    return buffer


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/procesar", methods=["POST"])
def procesar():
    archivo = request.files.get("archivo")
    if not archivo or archivo.filename == "":
        flash("Selecciona un archivo .txt.")
        return redirect(url_for("index"))

    nombre = secure_filename(archivo.filename)
    ext = os.path.splitext(nombre)[1].lower()

    if ext not in ALLOWED_TEXT:
        flash("Formato no admitido. Sube un archivo .txt.")
        return redirect(url_for("index"))

    ruta_temp = os.path.join(UPLOAD_DIR, f"{uuid.uuid4().hex}{ext}")
    archivo.save(ruta_temp)

    try:
        with open(ruta_temp, "r", encoding="utf-8", errors="replace") as f:
            texto = f.read()

        if not texto.strip():
            flash("El archivo no contiene texto que procesar.")
            return redirect(url_for("index"))

        datos = extraer_secciones(texto)
        pdf = generar_pdf(datos, nombre)
    except Exception as exc:  # noqa: BLE001
        app.logger.exception("Error procesando el archivo")
        flash(f"Ocurrió un error al procesar el archivo: {exc}")
        return redirect(url_for("index"))
    finally:
        if os.path.exists(ruta_temp):
            os.remove(ruta_temp)

    salida = f"acta_{os.path.splitext(nombre)[0]}.pdf"
    return send_file(
        pdf,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=salida,
    )


if __name__ == "__main__":
    app.run(debug=True, port=5000)
