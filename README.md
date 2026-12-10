# Monitor DOF – Regulación Fintech 🇲🇽

**Para un área de cumplimiento regulatorio, revisar el Diario Oficial de la Federación todos los días
es lento y es fácil que se pase algo:** las disposiciones y circulares que afectan a bancos, IFPE, IFC
y SOFOM se publican entre cientos de avisos ajenos al sector. Este monitor revisa el DOF cada día hábil,
detecta lo relevante para regulación financiera y fintech, lo prioriza y avisa automáticamente.

![Tablero del Monitor DOF](docs/captura.png)

**Autor:** Fernando Aaron Ortega Arango — abogado (UNAM) enfocado en regulación financiera, PLD y
automatización legal · [LinkedIn](PENDIENTE-ENLACE-LINKEDIN)

## Qué demuestra este proyecto

- **Conocimiento regulatorio:** autoridades del sistema financiero mexicano (SHCP, CNBV, Banxico, UIF,
  CONDUSEF, CNSF, CONSAR, SAT) y su normativa: Ley Fintech, disposiciones de carácter general, circulares
  y prevención de lavado de dinero (PLD). Ese conocimiento se traduce en reglas de filtrado y de prioridad.
- **Automatización legal:** Python (extracción del sumario oficial y análisis por reglas), GitHub Actions
  (corrida diaria y avisos por Issue, sin servidores ni contraseñas) y la API de Claude (resumen,
  obligaciones, plazos y riesgos de cada publicación, con salida estructurada).
- **Criterio de cumplimiento:** cada hallazgo explica por qué se marcó, distingue prioridad alta, media
  y baja, y remite siempre a la publicación oficial.

## ¿Por qué?

Las reformas, disposiciones de carácter general y circulares que afectan a instituciones
de tecnología financiera (IFPE, IFC), bancos y demás entidades reguladas se publican en el DOF
junto con cientos de avisos que no tienen que ver con el sector. Revisar el sumario a mano
todos los días es lento y es fácil que algo se pase. Este monitor hace el primer filtro.

## ¿Cómo funciona?

```
SIDOF (sumario del día)  →  extraer publicaciones  →  filtrar  →  data/*.json + reportes/*.md  →  Issue
```

1. **Descarga** el sumario desde [SIDOF](https://sidof.segob.gob.mx/) (una sola petición por corrida).
2. **Extrae** cada publicación: edición, sección, organismo, dependencia, título, ID y enlace.
3. **Filtra** con las reglas de [`config.yaml`](config.yaml):
   - **Relevancia alta:** el título contiene una palabra clave (p. ej. *Ley Fintech*,
     *fondos de pago electrónico*, *activos virtuales*, *disposiciones de carácter general*).
     Algunas, como *circular*, solo cuentan si la publica una dependencia del sector.
   - **Relevancia media:** la publica una dependencia del sector (SHCP, CNBV, Banxico, CONDUSEF,
     CNSF, CONSAR, SAT, UIF), descartando publicaciones rutinarias como el tipo de cambio diario.
4. **Analiza** cada hallazgo ([`analisis.py`](analisis.py)):
   - **Por reglas (siempre, gratis):** tipo de acto (decreto, disposiciones, circular, acuerdo, oficio…),
     área (fintech, pagos, PLD, banca, fiscal…) y **prioridad** alta / media / baja.
   - **Con IA (opcional):** si hay una clave de la API de Claude, descarga el texto completo y genera
     resumen, a quién afecta, cambios u obligaciones, fechas clave, **áreas de oportunidad**, riesgos y una
     acción sugerida; además detecta falsos positivos y redacta un resumen ejecutivo del día.
5. **Guarda** los datos en `data/AAAA-MM-DD.json` y un reporte por prioridad en `reportes/AAAA-MM-DD.md`.
6. **Avisa:** GitHub Actions lo corre de lunes a viernes a las 9:00 (hora del centro de México);
   si hay hallazgos de prioridad alta o media, abre un Issue y GitHub envía el aviso por correo.

### Activar el análisis con IA

1. Crea una clave en la consola de Anthropic (tiene costo por uso; un día típico son pocos centavos de dólar).
2. Local: define la variable de entorno `ANTHROPIC_API_KEY`. En GitHub: *Settings → Secrets and variables →
   Actions → New repository secret* con el nombre `ANTHROPIC_API_KEY`.
3. Para analizar días que ya se descargaron: `python analisis.py --fecha todas`.

La perspectiva del análisis (para quién se buscan oportunidades) y el modelo se ajustan en `config.yaml`.
El análisis con IA es un apoyo: siempre debe confirmarse contra el texto oficial.

## Interfaz web

`docs/index.html` es un tablero para revisar los resultados:

- **Resumen:** resumen ejecutivo del día, hallazgos agrupados por prioridad, conteo por área,
  próximas fechas clave y áreas de oportunidad.
- **Nuevos:** hallazgos que aún no marcas como revisados, agrupados por día.
- **Anteriores:** historial por fecha, con filtro por prioridad y por área, búsqueda y destacados (★).
- **Todas las publicaciones:** todo el sumario de cada día, para detectar lo que el filtro no marcó.
- **Filtros:** las reglas vigentes de `config.yaml`.

Se abre con doble clic (no necesita servidor) y se actualiza sola cada vez que corre el monitor
(`generar_interfaz.py` escribe `docs/datos.js`). En GitHub se puede publicar gratis con
**GitHub Pages** (Settings → Pages → rama `main`, carpeta `/docs`).
Lo que marcas como revisado o destacado se guarda en tu navegador.

## Seguridad

- Sin credenciales en el código: la clave de la API de Claude es una variable de entorno (en GitHub, un *Secret*).
- Las acciones del workflow están fijadas a un commit exacto y las dependencias a versiones exactas;
  Dependabot propone las actualizaciones.
- El tablero escapa todo el texto externo (SIDOF e IA) y tiene una política de seguridad de contenido (CSP)
  que impide cargar recursos de otros sitios.

## Uso local

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (en Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt

python dof_monitor.py                     # sumario más reciente
python dof_monitor.py --fecha 2026-11-27  # una fecha pasada
python dof_monitor.py --forzar            # volver a procesar una fecha ya revisada
```

Para cambiar qué se considera relevante, edita `config.yaml`; no hace falta tocar el código.

## Notas técnicas

- `www.dof.gob.mx` presenta errores de certificado, por eso se usa SIDOF (Secretaría de Gobernación).
- SIDOF no tiene API pública: el sumario se lee del HTML con BeautifulSoup. Si la página cambia
  de estructura, el monitor avisa que no encontró publicaciones.
- Fechas pasadas: `https://sidof.segob.gob.mx/welcome/DD-MM-AAAA`.
- Texto completo de una publicación: `https://sidof.segob.gob.mx/notas/docFuente/{ID}`.
- Si un día no hay DOF, SIDOF muestra el último sumario; el monitor detecta que ya lo procesó
  y no repite el aviso.

## Aviso

Herramienta de apoyo, no sustituye la consulta de la publicación oficial ni constituye asesoría
jurídica. El filtro trabaja sobre títulos, así que puede dejar pasar publicaciones relevantes
con títulos genéricos o marcar algunas que no lo son.
