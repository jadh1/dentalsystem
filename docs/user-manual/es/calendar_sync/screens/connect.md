---
module: calendar_sync
screen: connect
route: /settings/integrations/calendar-sync
related_endpoints:
  - GET /api/v1/calendar_sync/settings
  - GET /api/v1/calendar_sync/{provider}/connect
  - GET /api/v1/calendar_sync/{provider}/callback
  - DELETE /api/v1/calendar_sync/{provider}/connection
related_permissions:
  - calendar_sync.settings.read
  - calendar_sync.settings.write
last_verified_commit: d22eff27
---

# Conectar un calendario

Página en **Configuración → Integraciones → Sincronización de
calendario**. Cualquier rol del personal puede usar esta página para su
propia cuenta.

## Pasos

1. Busca el proveedor que quieres conectar — **Google Calendar** o
   **Microsoft Outlook**.
2. Si aparece **No configurado**, tu administrador debe completar primero
   una configuración inicial (ver la documentación técnica del módulo);
   no hay nada que puedas hacer en esta página hasta entonces.
3. Haz clic en **Conectar**. Serás dirigido a la pantalla de inicio de
   sesión y consentimiento del propio proveedor. Revisa los permisos
   solicitados y apruébalos.
4. Volverás a esta página. Si todo funcionó, el proveedor mostrará ahora
   **Conectado**. Si algo falló, mostrará **Error** con una breve
   explicación — haz clic en **Reconectar** para volver a intentarlo.
5. Las citas nuevas asignadas a ti, los cambios de horario y las
   cancelaciones aparecerán automáticamente en ese calendario en
   aproximadamente un minuto.

## Desconectar

Haz clic en **Desconectar** junto a un proveedor conectado. Dentisflow
deja de sincronizar con él inmediatamente; los eventos que ya existan en
ese calendario se dejan tal cual (no se eliminan).

## Cosas que debes saber

- La sincronización es **en un solo sentido**: Dentisflow → tu calendario,
  nunca en la otra dirección. Editar el evento directamente en
  Google/Outlook no cambia nada en Dentisflow.
- Una cita cancelada elimina el evento correspondiente de tu calendario
  externo.
- Es personal: conectar tu calendario nunca comparte tu agenda con otros
  miembros del personal más allá de lo que ya podrían ver en la agenda de
  Dentisflow.
