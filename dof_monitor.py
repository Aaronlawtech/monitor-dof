"""
Monitor DOF – Regulación Fintech
================================

Descarga el sumario del Diario Oficial de la Federación (DOF) desde SIDOF,
extrae todas las publicaciones del día y marca las que son relevantes para
regulación financiera / fintech según las reglas de `config.yaml`.

Uso:
    python dof_monitor.py                      # sumario más reciente
    python dof_monitor.py --fecha 2026-11-27   # una fecha pasada
    python dof_monitor.py --archivo pagina.html  # probar con un HTML guardado

Salida:
    data/AAAA-MM-DD.json      -> todas las publicaciones + hallazgos
    reportes/AAAA-MM-DD.md    -> reporte legible con los hallazgos
"""

import argparse
import json
import os
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import requests
import yaml
from bs4 import BeautifulSoup

import analisis          # prioridad, áreas, resumen y oportunidades de cada hallazgo
import generar_interfaz  # actualiza la página web (docs/) con los datos nuevos

# --- Constantes -------------------------------------------------------------

URL_BASE = "https://sidof.segob.gob.mx"
# Nos identificamos con un User-Agent claro (regla: ser respetuosos con el sitio).
# Cuando el repositorio esté en GitHub, conviene agregar aquí su URL.
USER_AGENT = "monitor-dof/1.0 (proyecto personal de monitoreo regulatorio)"
TIMEOUT_SEGUNDOS = 30

CARPETA_PROYECTO = Path(__file__).resolve().parent
CARPETA_DATOS = CARPETA_PROYECTO / "data"
CARPETA_REPORTES = CARPETA_PROYECTO / "reportes"

# Si la pestaña de la edición no trae nombre, usamos este respaldo.
EDICIONES_POR_PESTANA = {
    "resp-tab1": "Edición Extraordinaria",
    "resp-tab2": "Edición Vespertina",
    "resp-tab3": "Edición Matutina",
}


# --- Utilidades de texto -----------------------------------------------------

def limpiar(texto):
    """Quita espacios repetidos y saltos de línea."""
    return re.sub(r"\s+", " ", texto or "").strip()


def normalizar(texto):
    """Pasa a minúsculas y quita acentos, para comparar sin fallar por una tilde.
    Ej.: 'Tecnología Financiera' -> 'tecnologia financiera'."""
    sin_acentos = unicodedata.normalize("NFKD", texto or "")
    sin_acentos = "".join(c for c in sin_acentos if not unicodedata.combining(c))
    return limpiar(sin_acentos).lower()


def contiene(texto_normalizado, frase):
    """True si `frase` aparece como palabra/frase completa dentro del texto.
    Usamos límites de palabra (\\b) para que 'IFC' no coincida dentro de otra palabra."""
    patron = r"\b" + re.escape(normalizar(frase)) + r"\b"
    return re.search(patron, texto_normalizado) is not None


# --- 1. Descargar ------------------------------------------------------------

def descargar_sumario(fecha=None):
    """Descarga el HTML del sumario. Una sola petición por corrida.
    `fecha` es un objeto date o None (None = el sumario más reciente)."""
    if fecha:
        url = f"{URL_BASE}/welcome/{fecha.strftime('%d-%m-%Y')}"
    else:
        url = URL_BASE + "/"
    print(f"Descargando {url} ...")
    respuesta = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SEGUNDOS)
    respuesta.raise_for_status()  # si el sitio responde con error, nos detenemos
    return respuesta.text


# --- 2. Extraer publicaciones -----------------------------------------------

def nombre_de_edicion(soup, panel):
    """Busca el nombre de la edición en la pestaña que apunta a este panel."""
    id_panel = panel.get("id", "")
    pestana = soup.select_one(f'a[href="#{id_panel}"]')
    if pestana:
        return limpiar(pestana.get_text())
    if id_panel in EDICIONES_POR_PESTANA:
        return EDICIONES_POR_PESTANA[id_panel]
    # Respaldo: el texto "Edición Matutina del 1 de diciembre de 2026"
    etiqueta = soup.select_one(".edition-date")
    if etiqueta:
        return limpiar(etiqueta.get_text()).split(" del ")[0]
    return "Edición"


def extraer_publicaciones(html):
    """Lee el HTML del sumario y regresa (fecha, lista de publicaciones).

    La página de SIDOF es una lista "plana": van apareciendo, en orden,
    el título de la sección, el organismo (p. ej. PODER EJECUTIVO), la dependencia
    (p. ej. SECRETARIA DE HACIENDA) y después las notas de esa dependencia.
    Por eso recorremos los elementos en orden y vamos recordando el último
    encabezado que vimos de cada tipo."""
    soup = BeautifulSoup(html, "html.parser")

    # Fecha del sumario (formato DD-MM-YYYY en un input oculto).
    campo_fecha = soup.select_one("input#date")
    if not campo_fecha or not campo_fecha.get("value"):
        raise ValueError("No encontré la fecha del sumario (input#date). ¿Cambió la página?")
    fecha = datetime.strptime(campo_fecha["value"], "%d-%m-%Y").date()

    # Cada edición del día (matutina, vespertina, extraordinaria) es un panel.
    # Solo buscamos notas DENTRO de estos paneles: así ignoramos los carruseles
    # y destacados que también enlazan a /notas/... con IDs viejos.
    paneles = soup.select("div.tab-content div.tab-pane")
    if not paneles:
        paneles = soup.select('div[id$="-section"]')

    publicaciones = []
    ids_vistos = set()

    for panel in paneles:
        edicion = nombre_de_edicion(soup, panel)
        seccion = organismo = dependencia = ""

        for elemento in panel.find_all(["div", "a"]):
            clases = elemento.get("class", [])

            if elemento.name == "div" and "section-title" in clases:
                # Ej.: "UNICA SECCION", "PRIMERA SECCION"
                seccion = limpiar(elemento.find("h4").get_text()) if elemento.find("h4") else ""

            elif (elemento.name == "div" and "panel-heading" in clases
                  and "click-to-collapse" not in clases and "section-title" not in clases):
                # Ej.: "PODER EJECUTIVO", "ORGANISMOS AUTONOMOS"
                titulo = elemento.find("h4")
                if titulo:
                    organismo = limpiar(titulo.get_text())
                    dependencia = ""

            elif elemento.name == "a" and "accordion-toggle" in clases:
                # Ej.: "SECRETARIA DE HACIENDA Y CREDITO PUBLICO"
                dependencia = limpiar(elemento.get_text()) or limpiar(elemento.get("title"))

            elif elemento.name == "a" and "sumario-nota" in clases:
                coincidencia = re.search(r"/notas/(\d+)", elemento.get("href", ""))
                if not coincidencia:
                    continue
                id_nota = coincidencia.group(1)
                if id_nota in ids_vistos:
                    continue  # quitamos duplicados
                ids_vistos.add(id_nota)
                publicaciones.append({
                    "fecha": fecha.isoformat(),
                    "edicion": edicion,
                    "seccion": seccion,
                    "organismo": organismo,
                    "dependencia": dependencia,
                    "titulo": limpiar(elemento.get_text()),
                    "id": id_nota,
                    "url": f"{URL_BASE}/notas/{id_nota}",
                })

    return fecha, publicaciones


# --- 3. Filtrar -------------------------------------------------------------

def cargar_configuracion(ruta):
    with open(ruta, encoding="utf-8") as archivo:
        return yaml.safe_load(archivo)


def evaluar(publicacion, config):
    """Decide si una publicación es relevante y explica por qué.
    Regresa None si no es relevante, o un dict con 'relevancia' y 'motivos'.

    - Relevancia ALTA: el título contiene una palabra clave (las de
      `palabras_solo_del_sector`, como "circular", solo si la dependencia está en la lista).
    - Relevancia MEDIA: solo la dependencia está en la lista (puede ser ruido,
      p. ej. el tipo de cambio diario de Banxico), salvo que el título
      coincida con una frase de `excluir`."""
    titulo = normalizar(publicacion["titulo"])
    dependencia = normalizar(publicacion["dependencia"])

    palabras = [p for p in config.get("palabras_clave", []) if contiene(titulo, p)]

    dependencias = []
    for dep in config.get("dependencias", []):
        nombres = [dep["nombre"]] + dep.get("alias", [])
        if any(contiene(dependencia, n) for n in nombres):
            dependencias.append(dep["nombre"])

    # Palabras como "circular" solo cuentan si la publica una dependencia del sector.
    if dependencias:
        palabras += [p for p in config.get("palabras_solo_del_sector", []) if contiene(titulo, p)]

    if palabras:
        motivos = [f'palabra clave: "{p}"' for p in palabras]
        motivos += [f"dependencia: {d}" for d in dependencias]
        return {"relevancia": "alta", "motivos": motivos}

    if dependencias:
        excluida = any(contiene(titulo, frase) for frase in config.get("excluir", []))
        if excluida:
            return None
        return {"relevancia": "media", "motivos": [f"dependencia: {d}" for d in dependencias]}

    return None


def filtrar(publicaciones, config):
    hallazgos = []
    for pub in publicaciones:
        resultado = evaluar(pub, config)
        if resultado:
            hallazgos.append({**pub, **resultado})
    # Primero las de relevancia alta.
    hallazgos.sort(key=lambda h: 0 if h["relevancia"] == "alta" else 1)
    return hallazgos


# --- 4. Guardar resultados --------------------------------------------------

def escribir_reporte(fecha, publicaciones, hallazgos, resumen_dia=None):
    """Arma el reporte en Markdown (sirve para leerlo y como cuerpo del Issue).
    Los hallazgos se agrupan por prioridad (alta, media, baja)."""
    lineas = [
        f"# DOF {fecha.isoformat()} – hallazgos fintech / regulación financiera",
        "",
        f"Publicaciones revisadas: **{len(publicaciones)}** · Hallazgos: **{len(hallazgos)}**",
        "",
    ]
    if resumen_dia and hallazgos:
        origen = "IA" if resumen_dia.get("fuente") == "ia" else "reglas"
        lineas += [f"## Resumen del día ({origen})", "", resumen_dia["resumen"], ""]
        lineas += [f"- {p}" for p in resumen_dia.get("puntos_clave", [])]
        lineas.append("")
    if not hallazgos:
        lineas.append("Sin publicaciones relevantes según los filtros de `config.yaml`.")

    for nivel in ["alta", "media", "baja"]:
        grupo = [h for h in hallazgos if h.get("analisis", {}).get("prioridad", h["relevancia"]) == nivel]
        if not grupo:
            continue
        lineas += [f"## Prioridad {nivel}", ""]
        for h in grupo:
            a = h.get("analisis", {})
            lineas.append(f"### [{h['titulo']}]({h['url']})")
            lineas.append("")
            lineas.append(f"{h['dependencia'] or h['organismo']} · {h['edicion']} · "
                          f"{a.get('tipo_acto', '')} · Áreas: {', '.join(a.get('areas', [])) or '—'}")
            lineas.append("")
            if a.get("resumen"):
                lineas += [a["resumen"], ""]
            secciones = [
                ("A quién afecta", a.get("a_quien_afecta")),
                ("Cambios u obligaciones", a.get("cambios_u_obligaciones")),
                ("Fechas clave", [f"{f['fecha'] or 's/f'}: {f['descripcion']}" for f in a.get("fechas_clave", [])]),
                ("Áreas de oportunidad", a.get("areas_de_oportunidad")),
                ("Riesgos", a.get("riesgos")),
            ]
            for titulo, elementos in secciones:
                if elementos:
                    lineas.append(f"**{titulo}:**")
                    lineas += [f"- {e}" for e in elementos]
                    lineas.append("")
            if a.get("accion_sugerida"):
                lineas += [f"**Acción sugerida:** {a['accion_sugerida']}", ""]
            lineas.append(f"_Por qué esta prioridad:_ {a.get('justificacion', '')} "
                          f"_Filtro:_ {'; '.join(h['motivos'])}")
            lineas.append("")
    lineas += [
        "---",
        "Fuente: SIDOF (sidof.segob.gob.mx). Reporte automático: confirma siempre contra la publicación oficial.",
    ]
    return "\n".join(lineas) + "\n"


def guardar(fecha, publicaciones, hallazgos, resumen_dia):
    CARPETA_DATOS.mkdir(exist_ok=True)
    CARPETA_REPORTES.mkdir(exist_ok=True)
    ruta_json = CARPETA_DATOS / f"{fecha.isoformat()}.json"
    ruta_md = CARPETA_REPORTES / f"{fecha.isoformat()}.md"

    datos = {
        "fecha": fecha.isoformat(),
        "generado": datetime.now().isoformat(timespec="seconds"),
        "total_publicaciones": len(publicaciones),
        "total_hallazgos": len(hallazgos),
        "resumen_dia": resumen_dia,
        "hallazgos": hallazgos,
        "publicaciones": publicaciones,
    }
    ruta_json.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    ruta_md.write_text(escribir_reporte(fecha, publicaciones, hallazgos, resumen_dia), encoding="utf-8")
    return ruta_json, ruta_md


def avisar_a_github(**valores):
    """Cuando corre en GitHub Actions, deja valores para los siguientes pasos
    del workflow (p. ej. cuántos hallazgos hubo y dónde está el reporte)."""
    salida = os.environ.get("GITHUB_OUTPUT")
    if salida:
        with open(salida, "a", encoding="utf-8") as archivo:
            for clave, valor in valores.items():
                archivo.write(f"{clave}={valor}\n")


# --- Programa principal -----------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Monitor DOF – Regulación Fintech")
    parser.add_argument("--fecha", help="Fecha a consultar, formato AAAA-MM-DD (por defecto, la más reciente)")
    parser.add_argument("--archivo", help="Leer un HTML guardado en lugar de descargarlo (para pruebas)")
    parser.add_argument("--config", default=str(CARPETA_PROYECTO / "config.yaml"))
    parser.add_argument("--forzar", action="store_true", help="Procesar aunque ya exista el archivo de esa fecha")
    args = parser.parse_args()

    config = cargar_configuracion(args.config)

    if args.archivo:
        html = Path(args.archivo).read_text(encoding="utf-8", errors="replace")
    else:
        fecha_pedida = datetime.strptime(args.fecha, "%Y-%m-%d").date() if args.fecha else None
        html = descargar_sumario(fecha_pedida)

    fecha, publicaciones = extraer_publicaciones(html)
    print(f"Sumario del {fecha.isoformat()}: {len(publicaciones)} publicaciones.")

    if not publicaciones:
        print("No encontré publicaciones. Puede que la estructura de la página haya cambiado.")
        avisar_a_github(nuevo="false", hallazgos=0)
        return 1

    # Si es un día sin DOF (festivo), SIDOF muestra el último sumario:
    # para no avisar dos veces lo mismo, revisamos si ya lo procesamos.
    if (CARPETA_DATOS / f"{fecha.isoformat()}.json").exists() and not args.forzar:
        print("Ese sumario ya se había procesado; no hago nada (usa --forzar para repetir).")
        avisar_a_github(nuevo="false", hallazgos=0)
        return 0

    hallazgos = filtrar(publicaciones, config)
    print(f"Hallazgos: {len(hallazgos)}")
    resumen_dia = analisis.analizar_hallazgos(hallazgos, config)
    ruta_json, ruta_md = guardar(fecha, publicaciones, hallazgos, resumen_dia)

    for h in hallazgos:
        a = h["analisis"]
        print(f"  [{a['prioridad'].upper()}] {', '.join(a['areas'])} · {h['dependencia']}: {h['titulo'][:90]}")
    print(f"Guardado en {ruta_json.relative_to(CARPETA_PROYECTO)} y {ruta_md.relative_to(CARPETA_PROYECTO)}")
    generar_interfaz.generar()

    # "importantes" = prioridad alta o media: solo esos generan un Issue (aviso por correo).
    importantes = sum(1 for h in hallazgos if h["analisis"]["prioridad"] != "baja")
    avisar_a_github(nuevo="true", fecha=fecha.isoformat(), hallazgos=len(hallazgos),
                    importantes=importantes, reporte=ruta_md.relative_to(CARPETA_PROYECTO).as_posix())
    return 0


if __name__ == "__main__":
    sys.exit(main())
