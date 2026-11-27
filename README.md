# Transcriptor local de audio de Windows

Aplicación de escritorio para transcribir en español o inglés el audio que reproducen las aplicaciones de Windows. Captura la salida predeterminada con WASAPI loopback; **no usa el micrófono**. La interfaz clásica tiene los botones **Iniciar**, **Pausar** y **Limpiar**, además de la **X** para cerrar.

## Requisitos

- Windows 10/11 con altavoces o auriculares configurados como salida predeterminada.
- Python 3.12.
- [`uv`](https://docs.astral.sh/uv/getting-started/installation/), el administrador de proyectos y paquetes de Astral.
- Conexión a Internet para instalar las dependencias con `uv sync` y descargar Whisper la primera vez que se procese un bloque con audio. Después la transcripción funciona localmente; el audio no se envía a Internet.

## Instalar e iniciar

Abre PowerShell en la carpeta del proyecto y ejecuta:

```powershell
uv sync
uv run transcriptor-local
```

`uv sync` crea el entorno virtual local e instala las versiones fijadas en `uv.lock`. La ventana abre pausada; no empieza a capturar hasta pulsar **Iniciar**.

Si `uv` no encuentra Python 3.12 instalado, puedes instalarlo con:

```powershell
uv python install 3.12
```

## Uso

- **Iniciar:** captura el audio que sale por el dispositivo predeterminado de Windows.
- **Pausar:** detiene la captura y espera a que se procesen los bloques pendientes.
- **Limpiar:** borra el texto visible en la ventana. No modifica el TXT; los bloques nuevos seguirán apareciendo.
- **X:** cierra la aplicación.

La captura se divide en bloques de 30 segundos, en línea con la ventana de audio que usa Whisper. Hasta dos bloques se transcriben simultáneamente y se muestran en orden, separados por espacios. El área visual muestra solo el texto reconocido; el archivo TXT también conserva la hora y el idioma de cada bloque.

## Archivos generados y recuperación

- Cada sesión crea `data/transcripcion_YYYYMMDD_HHMMSS.txt` y agrega cada resultado al final.
- Los bloques sin voz se descartan y no agregan líneas vacías.
- Los WAV temporales se guardan en `data/.pending/` mientras se procesan. Se eliminan al obtener su transcripción; si la transcripción falla, permanecen para reintentar con **Iniciar**.
- `data/models/whisper/` contiene el modelo local descargado.
- Si se cierra la aplicación con bloques pendientes, intenta recuperarlos al iniciar.

La carpeta `data/` contiene datos privados y archivos generados. No se incluye en Git.

Si no aparece texto, confirma que haya audio reproduciéndose y que la salida correcta esté seleccionada como dispositivo predeterminado de Windows.

## Configuración

Edita `config.toml` para cambiar la carpeta relativa de datos, la duración del bloque o el modelo Whisper. Las rutas de datos se resuelven dentro de la carpeta del proyecto.

## Archivos para subir a Git

Incluye estos archivos y carpetas:

```text
.gitignore
README.md
config.toml
pyproject.toml
uv.lock
src/transcriptor_local/
```

No subas `.venv/`, `.uv-cache/`, `data/`, los WAV temporales, las transcripciones ni los modelos descargados. El programa crea `data/` y sus subcarpetas al ejecutarse.
