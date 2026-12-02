# Roblox Optimizer

**Optimizador automático de Roblox para Windows 11**

Roblox Optimizer es una aplicación de escritorio desarrollada en Python que aplica determinados ajustes de Windows cuando detecta que Roblox está en ejecución. Su objetivo es reducir algunas cargas visuales del sistema y ajustar la prioridad del proceso del juego.

La aplicación también permite iniciar el cliente oficial de Roblox y procura restaurar los ajustes temporales cuando termina la sesión.

## Características

- **Detección automática:** identifica los procesos del cliente de Roblox, incluida la versión de escritorio y la versión de Microsoft Store.
- **Resolución adaptativa:** consulta los modos que Windows ofrece para la pantalla y selecciona una resolución inferior compatible, conservando la proporción de imagen y evitando reducciones excesivas.
- **Prioridad Alta:** intenta establecer la prioridad del proceso del juego en **Alta (High)**. Nunca utiliza la prioridad **Tiempo real**.
- **Efectos visuales de Windows:** reduce animaciones, transparencias y otros efectos visuales configurados por la aplicación.
- **Restauración de ajustes:** al detectar que Roblox se cerró, intenta devolver la resolución y los efectos visuales a sus valores anteriores.
- **Inicio desde la aplicación:** incluye un botón para abrir el cliente oficial de Roblox que ya está instalado en el equipo.
- **Registro de actividad:** guarda eventos y errores en un archivo de registro para facilitar el diagnóstico.
- **Recuperación de ajustes visuales:** utiliza una copia de seguridad para intentar recuperar la configuración visual si una sesión anterior terminó inesperadamente.

## Funcionamiento

1. Abre Roblox Optimizer.
2. La aplicación queda a la espera de que se inicie Roblox.
3. Cuando detecta el proceso del juego, aplica los ajustes disponibles.
4. Mientras Roblox está abierto, comprueba su estado.
5. Cuando detecta que el juego se cerró, intenta restaurar los ajustes temporales.

También puedes iniciar Roblox con el botón **Iniciar Roblox** de la ventana del optimizador.

## Requisitos

- Windows 11.
- Roblox instalado en el equipo.
- Python 3.10 o superior, únicamente si ejecutas el proyecto desde el código fuente.

## Descargar y ejecutar

### Usar la versión ejecutable

1. Entra en la sección [Releases](https://github.com/Eddy-129/optimizador-roblox/releases).
2. Descarga el ejecutable de la versión que quieras utilizar.
3. Abre Roblox Optimizer.
4. Pulsa **Iniciar Roblox** o inicia el juego normalmente.
5. Mantén abierta la aplicación mientras juegas para que pueda detectar el cierre de Roblox y restaurar los ajustes.

### Ejecutar desde el código fuente

1. Instala Python 3.10 o superior.
2. Descarga o clona este repositorio.
3. Abre una terminal en la carpeta del proyecto.
4. Instala la dependencia:

   ```bash
   py -m pip install -r requirements.txt
   ```

5. Ejecuta la aplicación sin mostrar una ventana de consola:

   ```bash
   pythonw roblox_optimizer.pyw
   ```

El archivo `requirements.txt` contiene las dependencias externas necesarias.

## Archivos de registro y respaldo

La aplicación guarda sus archivos de soporte en:

```text
%LOCALAPPDATA%\\OptimizadorRoblox
```

Entre ellos se encuentran:

- `optimizador.log`: registro de funcionamiento y errores.
- `visual_backup.json`: copia de seguridad de determinados ajustes visuales de Windows mientras se aplican las optimizaciones.

## Pruebas de rendimiento

Capturas reales tomadas en el mismo equipo y en el mismo mapa de Roblox, con y sin el optimizador. Los FPS se midieron con un medidor externo basado en [PresentMon](https://github.com/GameTechDev/PresentMon), que lee los fotogramas reales que muestra el juego (cuadro oscuro en la esquina: FPS actuales, promedio, 1% low y mínimo).

**Equipo de prueba:** AMD Ryzen 5 7520U con Radeon Graphics (gráficos integrados), 15.2 GB de RAM, Windows 11, pantalla de 1920×1080 a 60 Hz.

### Sin optimización

Resolución nativa de 1920×1080.

<p>
  <img src="pruebas/sin-optimizacion-1.png" alt="Roblox sin optimización, promedio 29.3 FPS" width="49%">
  <img src="pruebas/sin-optimizacion-2.png" alt="Roblox sin optimización, promedio 10.9 FPS" width="49%">
</p>

| Captura | Promedio | 1% low | Mínimo |
|---|---|---|---|
| sin-optimizacion-1 | 29.3 FPS | 4.8 FPS | 0.6 FPS |
| sin-optimizacion-2 | 10.9 FPS | 9.0 FPS | 8.4 FPS |

### Con optimización

Con el optimizador activo (prioridad Alta, efectos visuales reducidos y resolución 1024×768 a 60 Hz).

<p>
  <img src="pruebas/con-optimizacion-1.png" alt="Roblox con optimización, promedio 41.6 FPS" width="49%">
  <img src="pruebas/con-optimizacion-2.png" alt="Roblox con optimización, promedio 42.7 FPS" width="49%">
</p>

| Captura | Promedio | 1% low | Mínimo |
|---|---|---|---|
| con-optimizacion-1 | 41.6 FPS | 29.8 FPS | 14.9 FPS |
| con-optimizacion-2 | 42.7 FPS | 30.1 FPS | 5.0 FPS |

> Estas pruebas corresponden a un solo equipo y a un solo mapa. Los resultados pueden variar según el hardware, el juego y las condiciones de cada sesión.

## Consideraciones importantes

- La resolución disponible depende de los modos que admitan Windows, la pantalla y sus controladores. Si no encuentra una opción adecuada, la aplicación no fuerza un cambio.
- El cambio de prioridad puede ser rechazado por Windows o por restricciones de permisos.
- La prioridad Alta y los ajustes visuales no garantizan un aumento específico de FPS. Los resultados dependen del equipo, Roblox y las condiciones de cada sesión.
- La aplicación modifica ajustes de Windows relacionados con la pantalla y los efectos visuales; por eso incluye mecanismos para intentar restaurarlos.
- No modifica archivos de Roblox ni inyecta código en el juego.
- Windows SmartScreen o algunos antivirus podrían mostrar advertencias sobre el ejecutable si no está firmado digitalmente.

## Dependencias

- [psutil](https://pypi.org/project/psutil/): permite detectar y administrar procesos.

Las demás funciones utilizan módulos de la biblioteca estándar de Python y funciones nativas de Windows.

## Licencia

Este proyecto está distribuido bajo la licencia MIT. Consulta el archivo [LICENSE](LICENSE) para conocer los términos de uso, modificación y distribución.

## Aviso legal

Roblox Optimizer es un proyecto independiente. No está afiliado, asociado, patrocinado ni respaldado por Roblox Corporation.
