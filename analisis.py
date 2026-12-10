"""
Análisis de los hallazgos: prioridad, área, resumen y áreas de oportunidad.

Funciona en dos niveles:

1. Reglas (siempre, gratis): clasifica cada hallazgo por tipo de acto
   (decreto, disposiciones, acuerdo, oficio...), área temática (fintech, pagos,
   PLD, banca, fiscal...) y le asigna una prioridad alta / media / baja.

2. Inteligencia artificial (opcional): si existe la variable de entorno
   ANTHROPIC_API_KEY, descarga el texto completo de cada hallazgo y le pide a
   Claude un resumen, a quién afecta, obligaciones, fechas clave, áreas de
   oportunidad, riesgos y una acción sugerida. También arma un resumen del día.
   Si no hay clave o la llamada falla, se queda el análisis por reglas.

Uso independiente (para analizar un día que ya se descargó):
    python analisis.py --fecha 2026-11-27
"""

import argparse
import json
import os
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

CARPETA_PROYECTO = Path(__file__).resolve().parent
URL_BASE = "https://sidof.segob.gob.mx"
USER_AGENT = "monitor-dof/1.0 (proyecto personal de monitoreo regulatorio)"

# Lista fija de áreas: así las de reglas y las de la IA se pueden filtrar igual.
AREAS = [
    "Fintech (IFPE/IFC)",
    "Activos virtuales",
    "Pagos y medios de pago",
    "PLD/FT",
    "Banca y crédito",
    "Mercado de valores",
    "Seguros y fianzas",
    "Ahorro para el retiro",
    "Protección al usuario",
    "Fiscal",
    "Autorizaciones y sanciones",
    "Otro",
]
# Áreas centrales del monitor: suben un nivel la prioridad.
AREAS_CENTRALES = {"Fintech (IFPE/IFC)", "Activos virtuales", "Pagos y medios de pago", "PLD/FT"}
# Áreas que, por sí solas, no hacen financiera una publicación.
AREAS_NO_FINANCIERAS = {"Autorizaciones y sanciones", "Otro"}


# ---------------------------------------------------------------------------
# 1. Análisis por reglas
# ---------------------------------------------------------------------------

def _normalizar(texto):
    import unicodedata
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", texto).strip().lower()


# Palabras (sin acentos) que indican cada área.
PALABRAS_POR_AREA = {
    "Fintech (IFPE/IFC)": ["tecnologia financiera", "ley fintech", "fondos de pago electronico", "ifpe", "ifc",
                           "financiamiento colectivo", "modelos novedosos"],
    "Activos virtuales": ["activos virtuales", "activo virtual", "criptoactivo"],
    "Pagos y medios de pago": ["pagos digitales", "medios de pago", "sistema de pagos", "sistemas de pagos",
                               "transferencias", "spei", "pagos en efectivo", "tarjetas de credito",
                               "tarjetas de debito", "pagos con tarjetas", "medios de disposicion",
                               "camaras de compensacion", "cobro digital", "codi"],
    "PLD/FT": ["procedencia ilicita", "lavado de dinero", "unidad de inteligencia financiera",
               "actividades vulnerables", "beneficiario controlador", "financiamiento al terrorismo"],
    "Banca y crédito": ["banca multiple", "banca de desarrollo", "instituciones de credito", "institucion de credito",
                        "sofom", "sofipo", "sociedades financieras populares", "cooperativas de ahorro",
                        "uniones de credito"],
    "Mercado de valores": ["mercado de valores", "casas de bolsa", "emisoras", "fondos de inversion",
                           "bolsa de valores"],
    "Seguros y fianzas": ["seguros", "fianzas", "aseguradoras", "afianzadoras"],
    "Ahorro para el retiro": ["ahorro para el retiro", "afore", "siefore"],
    "Protección al usuario": ["usuarios de servicios financieros", "proteccion y defensa de los usuarios"],
    "Fiscal": ["impuesto", "fiscal", "resolucion miscelanea", "comprobantes fiscales", "cfdi",
               "servicio de administracion tributaria"],
    "Autorizaciones y sanciones": ["autorizacion para la organizacion y operacion", "revoca", "revocacion",
                                   "sancion", "multa", "inhabilitacion"],
}

# Área "por defecto" según la dependencia (si el título no dice más).
AREA_POR_DEPENDENCIA = {
    "comision nacional bancaria y de valores": "Banca y crédito",
    "banco de mexico": "Pagos y medios de pago",
    "comision nacional del sistema de ahorro para el retiro": "Ahorro para el retiro",
    "comision nacional de seguros y fianzas": "Seguros y fianzas",
    "comision nacional para la proteccion y defensa de los usuarios": "Protección al usuario",
    "servicio de administracion tributaria": "Fiscal",
    "unidad de inteligencia financiera": "PLD/FT",
}

# Reguladores financieros: si uno de ellos emite una norma general (ley, reglamento, disposiciones,
# circular), se considera financiera aunque el título no permita saber el área exacta.
DEPENDENCIAS_DEL_SECTOR = ["secretaria de hacienda y credito publico", *AREA_POR_DEPENDENCIA]

# Tipo de acto según cómo empieza el título, con su peso (3 = más importante).
TIPOS_DE_ACTO = [
    (r"^(decreto|ley)\b", "Ley o decreto", 3),
    (r"^reglamento\b", "Reglamento", 3),
    (r"^(resolucion|disposiciones)\b", "Disposiciones / resolución", 3),
    (r"^circular\b", "Circular", 3),
    (r"^(acuerdo|lineamientos|reglas|norma)\b", "Acuerdo / lineamientos", 2),
    (r"^(oficio|autorizacion)\b", "Oficio / autorización", 1),
    (r"^(aviso|convocatoria|edicto|extracto)\b", "Aviso", 1),
]


def analizar_con_reglas(hallazgo):
    titulo = _normalizar(hallazgo["titulo"])
    dependencia = _normalizar(hallazgo.get("dependencia", ""))

    tipo, peso = "Otro", 1
    for patron, nombre, valor in TIPOS_DE_ACTO:
        if re.search(patron, titulo):
            tipo, peso = nombre, valor
            break

    areas = [area for area, palabras in PALABRAS_POR_AREA.items()
             if any(re.search(r"\b" + re.escape(p) + r"\b", titulo) for p in palabras)]
    for nombre_dep, area in AREA_POR_DEPENDENCIA.items():
        if nombre_dep in dependencia and area not in areas:
            areas.append(area)
    if not areas:
        areas = ["Otro"]

    es_financiera = any(a not in AREAS_NO_FINANCIERAS for a in areas)
    if not es_financiera and peso == 3 and any(d in dependencia for d in DEPENDENCIAS_DEL_SECTOR):
        es_financiera = True  # norma general de un regulador financiero
    puntos = peso + (1 if any(a in AREAS_CENTRALES for a in areas) else 0)

    if not es_financiera:
        prioridad = "baja"
        motivo = "no se identificó un área financiera en el título"
    elif puntos >= 3:
        prioridad = "alta"
        motivo = f"{tipo.lower()} sobre {', '.join(areas).lower()}"
    elif puntos == 2:
        prioridad = "media"
        motivo = f"{tipo.lower()} del sector financiero"
    else:
        prioridad = "baja"
        motivo = f"{tipo.lower()}: normalmente de alcance individual"

    return {
        "fuente": "reglas",
        "tipo_acto": tipo,
        "areas": areas,
        "prioridad": prioridad,
        "justificacion": f"Clasificación automática por reglas: {motivo}.",
    }


# ---------------------------------------------------------------------------
# 2. Análisis con IA (Claude)
# ---------------------------------------------------------------------------

def descargar_texto(id_nota):
    """Texto completo de la publicación (lo que SIDOF muestra en el iframe)."""
    url = f"{URL_BASE}/notas/docFuente/{id_nota}"
    respuesta = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    respuesta.raise_for_status()
    soup = BeautifulSoup(respuesta.content, "html.parser")
    for etiqueta in soup(["script", "style"]):
        etiqueta.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ")).strip()


INSTRUCCIONES = """Eres un analista de regulación financiera mexicana. Recibes una publicación del \
Diario Oficial de la Federación (DOF) y debes analizarla para este lector:

{perspectiva}

Reglas:
- Básate solo en el texto de la publicación. No inventes artículos, plazos, montos ni autoridades.
  Si algo no está en el texto, no lo pongas; si es dudoso, dilo en la justificación.
- Cita artículos o disposiciones solo cuando el texto los mencione.
- Escribe en español formal, claro y breve. El resumen: 2 a 4 oraciones, lo esencial primero.
- Prioridad: "alta" si crea, modifica o elimina obligaciones generales para entidades financieras o \
fintech (leyes, reglamentos, disposiciones de carácter general, circulares de autoridades financieras, \
acuerdos con efectos generales); "media" si es relevante pero acotado (autorizaciones a una entidad, \
criterios, avisos del sector); "baja" si es rutinario o casi no toca al sector.
- es_relevante = false si la publicación en realidad no tiene que ver con regulación financiera \
(por ejemplo, una circular de otra materia que el filtro marcó por error).
- Áreas de oportunidad: mejoras o tareas de cumplimiento que esta publicación sugiere para el área \
legal y de cumplimiento (por ejemplo, actualizar manuales o políticas, ajustar controles, capacitar al personal).
- Fechas clave: entrada en vigor, plazos para cumplir, periodos de consulta. Usa formato AAAA-MM-DD \
cuando el texto dé la fecha exacta; si es relativa ("90 días naturales después de su publicación"), \
escríbela así en la descripción y deja la fecha vacía."""

ESQUEMA_ANALISIS = {
    "type": "object",
    "properties": {
        "resumen": {"type": "string"},
        "prioridad": {"type": "string", "enum": ["alta", "media", "baja"]},
        "justificacion": {"type": "string"},
        "es_relevante": {"type": "boolean"},
        "tipo_acto": {"type": "string"},
        "areas": {"type": "array", "items": {"type": "string", "enum": AREAS}},
        "a_quien_afecta": {"type": "array", "items": {"type": "string"}},
        "cambios_u_obligaciones": {"type": "array", "items": {"type": "string"}},
        "fechas_clave": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"fecha": {"type": "string"}, "descripcion": {"type": "string"}},
                "required": ["fecha", "descripcion"],
                "additionalProperties": False,
            },
        },
        "areas_de_oportunidad": {"type": "array", "items": {"type": "string"}},
        "riesgos": {"type": "array", "items": {"type": "string"}},
        "accion_sugerida": {"type": "string"},
    },
    "required": ["resumen", "prioridad", "justificacion", "es_relevante", "tipo_acto", "areas",
                 "a_quien_afecta", "cambios_u_obligaciones", "fechas_clave", "areas_de_oportunidad",
                 "riesgos", "accion_sugerida"],
    "additionalProperties": False,
}

ESQUEMA_RESUMEN_DIA = {
    "type": "object",
    "properties": {
        "resumen": {"type": "string"},
        "puntos_clave": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["resumen", "puntos_clave"],
    "additionalProperties": False,
}


def _llamar_a_claude(cliente, modelo, sistema, contenido, esquema):
    """Una llamada a Claude que regresa JSON validado contra `esquema`, o None si se negó a responder."""
    respuesta = cliente.beta.messages.create(
        model=modelo,
        max_tokens=16000,
        # Si el filtro de seguridad rechaza la petición, el servidor la reintenta con otro modelo.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": esquema}},
        system=sistema,
        messages=[{"role": "user", "content": contenido}],
    )
    if respuesta.stop_reason == "refusal":
        print("    La IA no analizó esta publicación (rechazo); se queda el análisis por reglas.")
        return None
    if respuesta.stop_reason == "max_tokens":
        print("    La respuesta de la IA quedó incompleta; se queda el análisis por reglas.")
        return None
    texto = next(b.text for b in respuesta.content if b.type == "text")
    return json.loads(texto)


def crear_cliente():
    """Cliente de Claude, o None si no hay clave configurada."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    import anthropic  # solo se necesita si se usa la IA
    return anthropic.Anthropic()


# ---------------------------------------------------------------------------
# 3. Orquestación
# ---------------------------------------------------------------------------

ORDEN_PRIORIDAD = {"alta": 0, "media": 1, "baja": 2}


def analizar_hallazgos(hallazgos, config):
    """Agrega la clave 'analisis' a cada hallazgo y regresa el resumen del día (dict)."""
    import anthropic

    opciones = config.get("analisis", {})
    opciones_ia = opciones.get("ia", {})
    cliente = crear_cliente() if opciones_ia.get("activo", True) else None
    modelo = opciones_ia.get("modelo", "claude-opus-5-5")
    max_caracteres = int(opciones_ia.get("max_caracteres", 120000))
    pausa = float(opciones.get("pausa_segundos", 2))
    sistema = INSTRUCCIONES.format(perspectiva=opciones.get("perspectiva", "").strip())

    if hallazgos and cliente is None:
        print("Análisis por reglas (sin ANTHROPIC_API_KEY no se usa la IA).")

    for i, h in enumerate(hallazgos):
        h["analisis"] = analizar_con_reglas(h)
        if cliente is None:
            continue

        print(f"  Analizando con IA {i + 1}/{len(hallazgos)}: {h['titulo'][:70]}...")
        try:
            if i > 0:
                time.sleep(pausa)  # una petición a la vez, sin saturar SIDOF
            texto = descargar_texto(h["id"])
            aviso = ""
            if len(texto) > max_caracteres:
                # No recortamos en silencio: se avisa a la IA y queda registrado.
                aviso = (f"\n\n[AVISO: el texto completo tiene {len(texto)} caracteres; solo se incluyen los "
                         f"primeros {max_caracteres}. Indícalo en la justificación.]")
                texto = texto[:max_caracteres]
            contenido = (
                f"Fecha de publicación: {h['fecha']}\nDependencia: {h['dependencia']}\n"
                f"Título: {h['titulo']}\n\nTexto completo:\n{texto}{aviso}"
            )
            resultado = _llamar_a_claude(cliente, modelo, sistema, contenido, ESQUEMA_ANALISIS)
            if resultado:
                h["analisis"] = {"fuente": "ia", "modelo": modelo, "texto_recortado": bool(aviso), **resultado}
                if not resultado["es_relevante"]:
                    h["analisis"]["prioridad"] = "baja"
        except anthropic.AuthenticationError:
            print("    La clave de la API no es válida; se desactiva la IA en esta corrida.")
            cliente = None
        except (anthropic.RateLimitError, anthropic.APIStatusError, anthropic.APIConnectionError) as error:
            print(f"    Error de la API ({type(error).__name__}); se queda el análisis por reglas.")
        except requests.RequestException as error:
            print(f"    No se pudo descargar el texto ({error}); se queda el análisis por reglas.")

    hallazgos.sort(key=lambda h: (ORDEN_PRIORIDAD[h["analisis"]["prioridad"]],
                                  0 if h["relevancia"] == "alta" else 1))
    return resumen_del_dia(hallazgos, cliente, modelo)


def resumen_del_dia(hallazgos, cliente, modelo):
    conteo = {p: sum(1 for h in hallazgos if h["analisis"]["prioridad"] == p) for p in ORDEN_PRIORIDAD}
    base = {"conteo_prioridad": conteo, "fuente": "reglas"}

    if not hallazgos:
        return {**base, "resumen": "Sin publicaciones relevantes este día.", "puntos_clave": []}

    analizados_ia = [h for h in hallazgos if h["analisis"]["fuente"] == "ia"]
    if cliente and analizados_ia:
        import anthropic
        lineas = []
        for h in analizados_ia:
            a = h["analisis"]
            lineas.append(f"- [{a['prioridad'].upper()}] {h['titulo']} ({h['dependencia']}). "
                          f"Resumen: {a['resumen']} Oportunidades: {'; '.join(a['areas_de_oportunidad'])}")
        sistema = ("Eres un analista de regulación financiera mexicana. Con los análisis de las publicaciones "
                   "del DOF de un día, escribe un resumen ejecutivo de 2 a 3 oraciones (lo más importante primero) "
                   "y de 1 a 4 puntos clave accionables. Español formal. No agregues información que no esté en "
                   "los análisis.")
        try:
            resultado = _llamar_a_claude(cliente, modelo, sistema, "\n".join(lineas), ESQUEMA_RESUMEN_DIA)
            if resultado:
                return {**base, "fuente": "ia", **resultado}
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as error:
            print(f"  No se pudo generar el resumen del día con IA ({type(error).__name__}).")

    # Resumen por reglas: cuenta por prioridad y lista lo más importante.
    partes = [f"{n} de prioridad {p}" for p, n in conteo.items() if n]
    principales = [h for h in hallazgos if h["analisis"]["prioridad"] != "baja"]  # ya vienen ordenados
    resumen = f"{len(hallazgos)} hallazgo{'s' if len(hallazgos) != 1 else ''}: {', '.join(partes)}."
    if not principales:
        resumen += " Ninguno parece de alta o media importancia: lo marcado es rutinario o ajeno al sector."
    return {
        **base,
        "resumen": resumen,
        "puntos_clave": [f"{h['analisis']['tipo_acto']} – {h['dependencia']}: "
                         f"{h['titulo'] if len(h['titulo']) <= 160 else h['titulo'][:160].rsplit(' ', 1)[0] + '…'}"
                         for h in principales[:3]],
    }


# ---------------------------------------------------------------------------
# Uso independiente: analizar (o re-analizar) un día ya descargado
# ---------------------------------------------------------------------------

def main():
    import yaml
    import dof_monitor
    import generar_interfaz
    from datetime import date

    parser = argparse.ArgumentParser(description="Analiza los hallazgos de un día ya descargado")
    parser.add_argument("--fecha", required=True, help="AAAA-MM-DD (o 'todas')")
    args = parser.parse_args()

    config = yaml.safe_load((CARPETA_PROYECTO / "config.yaml").read_text(encoding="utf-8"))
    rutas = (sorted((CARPETA_PROYECTO / "data").glob("*.json")) if args.fecha == "todas"
             else [CARPETA_PROYECTO / "data" / f"{args.fecha}.json"])

    for ruta in rutas:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        print(f"{datos['fecha']}: {len(datos['hallazgos'])} hallazgos")
        datos["resumen_dia"] = analizar_hallazgos(datos["hallazgos"], config)
        ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
        fecha = date.fromisoformat(datos["fecha"])
        ruta_md = CARPETA_PROYECTO / "reportes" / f"{datos['fecha']}.md"
        ruta_md.write_text(dof_monitor.escribir_reporte(fecha, datos["publicaciones"], datos["hallazgos"],
                                                        datos["resumen_dia"]), encoding="utf-8")
    generar_interfaz.generar()


if __name__ == "__main__":
    main()
