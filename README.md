# Optimizador de Roblox

Programa para Windows 11 que optimiza Roblox automáticamente al abrirlo.

## Qué hace
- Cambia la resolucion a la mas baja posible-accecible.
- Pone el proceso de Roblox en prioridad Alta (nunca Tiempo real).
- Desactiva los efectos visuales de Windows para ganar rendimiento.
- Al cerrar Roblox, restaura la resolución y los efectos originales.
- Botón «Iniciar Roblox» para abrir el cliente oficial desde el programa.

No modifica archivos de Roblox ni inyecta código.

## Uso
1. Descarga `OptimizadorRoblox.exe` desde la sección **Releases**.
2. Ábrelo y déjalo abierto mientras juegas.

## Ejecutar desde el código
1. Instala Python 3.10 o superior
2. `py -m pip install -r requirements.txt`
3. Doble clic en `roblox_optimizer.pyw`.

## Avisos
- Windows SmartScreen o el antivirus pueden marcar el .exe porque no está firmado.
- Los efectos visuales se guardan en una copia de seguridad en
  `%LOCALAPPDATA%\OptimizadorRoblox`; si algo falla, el programa la usa para restaurar.
- Proyecto independiente, no afiliado a Roblox Corporation.
- NOTA: el programa es de codigo abierto, aclare varias cosas al hacer el programa, eres libre de editarlo.
