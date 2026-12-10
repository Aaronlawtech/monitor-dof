"""
Genera los datos de la interfaz web (docs/datos.js) a partir de data/*.json.

La página docs/index.html es fija; lo único que cambia cada día es docs/datos.js.
Se guarda como .js (y no .json) para que la página funcione también al abrirla
con doble clic desde la computadora: los navegadores no dejan leer un .json
local, pero sí cargar un <script>.

Uso:
    python generar_interfaz.py
"""

import json
from datetime import datetime
from pathlib import Path

import yaml

CARPETA_PROYECTO = Path(__file__).resolve().parent
CARPETA_DATOS = CARPETA_PROYECTO / "data"
CARPETA_DOCS = CARPETA_PROYECTO / "docs"


def generar():
    dias, hallazgos, publicaciones = [], [], []

    # Recorremos los archivos del más reciente al más antiguo.
    for ruta in sorted(CARPETA_DATOS.glob("*.json"), reverse=True):
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        dias.append({
            "fecha": datos["fecha"],
            "total_publicaciones": datos["total_publicaciones"],
            "total_hallazgos": datos["total_hallazgos"],
            "resumen_dia": datos.get("resumen_dia"),
        })
        hallazgos.extend(datos["hallazgos"])
        # Para que el archivo no crezca de más, guardamos las publicaciones
        # con nombres de campo cortos y solo lo necesario.
        for p in datos["publicaciones"]:
            publicaciones.append({
                "f": p["fecha"], "e": p["edicion"], "o": p["organismo"],
                "d": p["dependencia"], "t": p["titulo"], "id": p["id"],
            })

    config = yaml.safe_load((CARPETA_PROYECTO / "config.yaml").read_text(encoding="utf-8"))
    contenido = {
        "generado": datetime.now().isoformat(timespec="minutes"),
        "config": {
            "dependencias": [d["nombre"] for d in config.get("dependencias", [])],
            "palabras_clave": config.get("palabras_clave", []),
            "palabras_solo_del_sector": config.get("palabras_solo_del_sector", []),
            "excluir": config.get("excluir", []),
        },
        "dias": dias,
        "hallazgos": hallazgos,
        "publicaciones": publicaciones,
    }

    CARPETA_DOCS.mkdir(exist_ok=True)
    ruta_salida = CARPETA_DOCS / "datos.js"
    ruta_salida.write_text(
        "// Archivo generado por generar_interfaz.py. No editar a mano.\n"
        "window.DATOS = " + json.dumps(contenido, ensure_ascii=False) + ";\n",
        encoding="utf-8",
    )
    print(f"Interfaz actualizada: {len(dias)} días, {len(hallazgos)} hallazgos -> docs/datos.js")
    return ruta_salida


if __name__ == "__main__":
    generar()
