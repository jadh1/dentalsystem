---
module: calendar_sync
last_verified_commit: d22eff27
---

# Sincronización de calendario

Este módulo opcional permite conectar tu **Google Calendar o Microsoft
Outlook personal** a Dentisflow. Una vez conectado, tus citas de
Dentisflow aparecen automáticamente en ese calendario.

La agenda de Dentisflow es siempre la fuente de verdad. La sincronización
va **en un solo sentido**: Dentisflow → tu calendario externo. Si editas o
borras el evento directamente en Google Calendar u Outlook, Dentisflow no
detecta ese cambio — la próxima actualización hecha dentro de Dentisflow
lo sobrescribirá.

## Pantallas

- [Conectar un calendario](./screens/connect.md) — conectar, ver el
  estado y desconectar Google Calendar / Outlook.

## Antes de empezar

- Esta función debe configurarse primero por el administrador de la
  clínica (requiere una configuración inicial en Google Cloud Console o
  Microsoft Entra). Si ves "No configurado" junto a un proveedor,
  consulta con tu administrador.
- Cada miembro del personal conecta **su propio** calendario — no existe
  una conexión de calendario compartida para toda la clínica. Un dentista
  y una higienista de la misma clínica conectan cada uno su propia
  cuenta de forma independiente.
