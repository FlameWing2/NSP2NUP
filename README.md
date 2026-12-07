# NSP2NUP

Convierte un juego de Nintendo Switch (`.nsp`, `.xci`, `.nsz`, `.xcz`), con su actualización y sus DLC, en **un único archivo `.nup`** para [Peanuts Native](https://github.com/igawa6/peanuts-native).

**Solo crea el `.nup`.** No genera shaders, packs ni carpetas `TITLEID-work`: copias el `.nup` al dispositivo y Peanuts Native se encarga de obtener y compilar los shaders.

> **Compatibilidad:** de momento solo funciona con **Peanuts Native** (probado en una Odin 3). Banana Native no está soportado por ahora.

## Descarga

Descarga `NSP2NUP-x.y.z-windows.zip` desde [Releases](../../releases), extrae y ejecuta `NSP2NUP.exe`. No hace falta instalar nada (Windows 10/11 de 64 bits).

> Windows SmartScreen puede avisar la primera vez porque el `.exe` no está firmado: *Más información → Ejecutar de todos modos*.

## Requisitos

- **Tus propias claves (`prod.keys`).** No se incluyen ni se distribuyen. El programa las busca en `%USERPROFILE%\.switch\prod.keys`; si no, las eliges con el botón `…`.
- Tus propias copias de los juegos.

## Uso

1. **Juego base:** el `.nsp` / `.xci` del juego.
2. **Actualizaciones:** pulsa **+** para añadir la última. Si añades varias, por defecto solo entra la más reciente (como hace Peanuts Native); marca *Incluir todas* para meterlas todas (el `.nup` será más grande).
3. **DLC:** **+** para añadir, **−** para quitar los seleccionados.
4. **Carpeta destino** y **Convertir a .nup**.

El resultado se llama `Nombre del juego [TITLEID][vVERSIÓN].nup`, el mismo formato que usa Peanuts Native.

## Cómo funciona

NSP2NUP es una interfaz gráfica para el importador oficial de Peanuts Native, `nximport_cli` ([`dm/peanuts/import`](https://github.com/igawa6/peanuts-native/tree/main/dm/peanuts/import), licencia MIT). Por eso el `.nup` es idéntico al que genera la propia app.

1. `nximport_cli probe` lee cada archivo y el programa comprueba que la actualización y los DLC sean del mismo juego que el base.
2. `nximport_cli nup` escribe el `.nup` en un archivo temporal dentro de la carpeta destino.
3. `nximport_cli verify` lo comprueba. Si está bien se renombra; si falla o se cancela, se borra.

Mientras importa un `.nsz` "solid", el importador usa temporalmente una carpeta oculta en el destino y la borra al terminar.

## Ejecutar desde el código

Necesitas Python 3.9 o superior con Tkinter y un `nximport_cli` compilado.

- **Windows:** `python nsp2nup.py`
- **Linux:** `./nsp2nup.sh` (necesita `python3-tk`)

El programa busca `nximport_cli(.exe)` junto a `nsp2nup.py`, en `NX_IMPORTER` o en el `PATH`; también puedes elegirlo con `…`.

### Compilar `nximport_cli`

Windows, con [MSYS2](https://www.msys2.org/), en la terminal *MSYS2 UCRT64*:

```sh
pacman -S mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-zlib mingw-w64-ucrt-x86_64-cmake git
git clone --depth 1 https://github.com/igawa6/peanuts-native
cmake -G "MinGW Makefiles" -S peanuts-native/dm/peanuts/import -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --target nximport_cli
```

Linux (con `cmake`, `gcc` y `zlib1g-dev`):

```sh
git clone --depth 1 https://github.com/igawa6/peanuts-native
cmake -S peanuts-native/dm/peanuts/import -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --target nximport_cli
```

### Crear el `.exe`

Ejecuta `construir_exe_windows.bat`: instala PyInstaller y deja `dist\NSP2NUP.exe`. Para la release, comprime en un `.zip` `NSP2NUP.exe`, `nximport_cli.exe`, `LICENSE` y la carpeta `licencias`.

## Aviso legal

Este proyecto no incluye ni distribuye claves, firmware ni contenido de ningún juego. Úsalo solo con juegos que te pertenezcan y con las claves de tu propia consola. No compartas archivos `.nup`, shaders ni packs.

## Licencia

NSP2NUP se publica bajo la [licencia MIT](LICENSE). Las licencias del software de terceros incluido en la versión compilada están en [`licencias/`](licencias/AVISOS-DE-TERCEROS.txt).
