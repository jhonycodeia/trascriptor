# Transcriptor local de audio de Windows

Aplicación de escritorio para transcribir en español o inglés en dos columnas independientes. **Salida de Windows** captura lo que reproducen las aplicaciones por la salida predeterminada mediante WASAPI loopback. **Micrófono** captura la entrada predeterminada de Windows. Puedes usar cualquiera de las dos fuentes por separado o ambas a la vez.

## Requisitos

- Windows 10/11 con una salida de audio predeterminada y, para usar la segunda columna, un micrófono configurado como entrada predeterminada.
- Python 3.12.
- [`uv`](https://docs.astral.sh/uv/getting-started/installation/), el administrador de proyectos y paquetes de Astral.
- Conexión a Internet para instalar las dependencias con `uv sync` y descargar Whisper la primera vez que se procese un bloque con audio. La captura y transcripción se ejecutan localmente.

## Instalar e iniciar

Abre PowerShell en la carpeta del proyecto y ejecuta:

```powershell
uv sync
uv run transcriptor-local
```

`uv sync` crea el entorno virtual local e instala las versiones fijadas en `uv.lock`. Cada columna abre pausada y empieza a capturar al pulsar su botón **Iniciar**.

Si `uv` no encuentra Python 3.12 instalado, puedes instalarlo con:

```powershell
uv python install 3.12
```

## Uso

Cada columna tiene sus propios controles.

- **Iniciar** comienza una sesión de la fuente elegida. Si esa columna muestra un error de transcripción o guardado, el botón reintenta el procesamiento.
- **Pausar** detiene esa captura, cierra el bloque parcial y espera a que terminen sus bloques pendientes.
- **Limpiar** vacía el texto visible de esa columna. Las transcripciones permanecen en el TXT correspondiente.
- **X** cierra la aplicación y conserva los WAV que aún están pendientes.

La captura se divide en bloques de 30 segundos. Las dos fuentes comparten un modelo Whisper local. Cada columna muestra el texto reconocido en orden, con un espacio entre bloques. El archivo TXT también conserva la hora y el idioma de cada bloque.

## Archivos generados y recuperación

- Cada sesión de **Salida de Windows** crea `data/transcripcion_YYYYMMDD_HHMMSS.txt` y guarda sus WAV pendientes en `data/.pending/`.
- Cada sesión de **Micrófono** crea `data/transcripcion_microfono_YYYYMMDD_HHMMSS.txt` y guarda sus WAV pendientes en `data/.pending/microphone/`.
- Cada WAV se elimina después de guardar su texto en el TXT correspondiente o de confirmar que el bloque está vacío de voz. Si la transcripción o el guardado falla, el WAV queda disponible para reintentar con **Iniciar** en esa columna.
- `data/models/whisper/` contiene el modelo local descargado.
- Al abrir la aplicación, cada columna intenta recuperar los bloques pendientes de su fuente.

La carpeta `data/` contiene datos privados y archivos generados. No se incluye en Git.

Si no aparece texto en **Salida de Windows**, comprueba la reproducción y la salida predeterminada. Para **Micrófono**, comprueba la entrada predeterminada y que Windows permita el acceso al micrófono a las aplicaciones de escritorio.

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
tests/
```

No subas `.venv/`, `.uv-cache/`, `data/`, los WAV temporales, las transcripciones ni los modelos descargados. El programa crea `data/` y sus subcarpetas al ejecutarse.
