# Tod4S3

## Qué hace

NikuTodusS3 es un bot de Telegram que recibe archivos o enlaces públicos, los sube a ToDus S3 y devuelve enlaces de descarga. Incluye cola de tareas, historial y controles para pausar o reanudar. Las descargas normales usan el chat privado; las respuestas automáticas de APK y soporte se limitan al grupo `@grupozonaoscura`.

## Bot Todus y bot de IA separados

Este repositorio/servicio ejecuta únicamente el bot principal Todus con `TELEGRAM_BOT_TOKEN`. El bot AiTod4S3 se mantiene en un servicio de Railway independiente; configura allí `TELEGRAM_AI_BOT_TOKEN` y nunca reutilices el token del bot Todus. No despliegues un mismo token de Telegram en dos servicios de polling activos.

Los botones de los canales `@Dark_Zone_666` y `@darzPrbo` son promocionales: abrir los canales y pulsar **Ya me uní · continuar** habilita visualmente el acceso, sin comprobar membresías. Los canales son opcionales y el bot no requiere permisos de administrador en ellos. El bot secundario ofrece `/start` y `/reset`, funciona en chats privados y grupos donde Telegram le entregue los mensajes, muestra el indicador de escritura y un estado de trabajo, conserva hasta seis mensajes de contexto y presenta el código en bloques copiables.

Cada usuario recibe **10 preguntas iniciales** y, tras agotarlas, **5 preguntas por cada ventana móvil de 10 horas**; los intentos fallidos no descuentan cupo. El usuario puede elegir entre seis personalidades con botones: Normal, Escritor, Programador, Profesor, Amigo y Creativo; la opción elegida se guarda junto con el estado del bot. El dueño y los administradores delegados del bot principal quedan exentos automáticamente; también se pueden añadir IDs con `SECONDARY_AI_ADMIN_IDS`. En `/admin`, disponible en privado para el dueño con ID `5721542653` y los IDs autorizados, hay estadísticas, pausa/activación de IA, lista paginada de usuarios, bloqueo/desbloqueo, reinicio de conversación, avisos con vista previa y confirmación, y errores recientes.

El bot de IA guarda sus cuotas e historial en `/data/secondary_ai_bot_state.json`; su servicio nuevo necesita un Volume persistente montado en `/data`. El estado guardado en el servicio anterior no se importa automáticamente: conserva intacto el volumen antiguo hasta decidir si quieres migrarlo.

Los enlaces a archivos en la nube caducan a las **2 horas** para todos los planes.

Al registrarse una persona, confirmarse un referido o completarse una transferencia, el bot publica un aviso anónimo en `PUBLIC_CHANNEL_ID` (por defecto `@darzPrbo`). El aviso no incluye nombres, IDs, nombres de archivo ni enlaces; los archivos descargados no se reenvían al canal. Agrega el bot como administrador con permiso para publicar.

La subida a ToDus usa un `PUT` directo: no necesita cuenta, teléfono ni contraseña de ToDus.

Las descargas de plataformas se limitan a contenido accesible públicamente. Usa el bot solo con archivos o medios que tengas derecho a descargar y compartir, respetando las leyes y las condiciones de cada servicio. El bot no carga cookies ni intenta acceder a publicaciones privadas, eludir inicios de sesión o saltar DRM o restricciones de plataforma.

Los enlaces directos `.xapk` y `.apks` se transfieren como archivos completos y conservan su extensión; el bot no los extrae, convierte ni instala. Estos formatos pueden contener varias APK y datos OBB, no necesariamente una APK única. [OWASP MASTG](https://mas.owasp.org/MASTG/techniques/android/MASTG-TECH-0145/) [Android Developers](https://developer.android.com/guide/app-bundle/app-bundle-format).

## Respuestas automáticas en el grupo

En `@grupozonaoscura`, el bot detecta palabras como `bot`, `APK`, `aplicación`, `descarga`, `actualización`, `registro`, `iniciar sesión`, `vincular`, `ToDus`, `problema`, `error` y `ayuda`. Cuando alguien pide o menciona la aplicación, adjunta la versión más reciente del APK indicada por `web/android-update.json`; valida el SHA-256 antes de enviarla. Para preguntas comunes usa respuestas predefinidas de descarga, acceso, registro, vinculación e instalación. Estas respuestas automáticas no se envían por privado.

El comando `/apk` también publica la última APK en el grupo. El comando `/app` en el grupo hace lo mismo y añade los pasos de vinculación; en el chat privado `/app` conserva su función existente de generar el código de un solo uso que se introduce en la APK.

Para que el bot detecte texto normal sin que los usuarios lo mencionen, agrégalo como administrador de `@grupozonaoscura` o desactiva **Group Privacy** con `/setprivacy` en @BotFather. Debe tener permiso para enviar mensajes y documentos. Puedes cambiar el grupo objetivo con `APP_SUPPORT_GROUP` (usuario `@...` o ID numérico). El bot responde solo al grupo configurado; no contesta automáticamente en otros grupos.

## Instalación local

Necesitas Docker con Docker Compose y un token creado con [@BotFather](https://t.me/BotFather).

```bash
git clone https://github.com/tod4s3migrar2/tod4s3pro6.git
cd tod4s3pro6
cp .env.example .env
```

Edita `.env` y configura, como mínimo, `TELEGRAM_BOT_TOKEN`. Para activar el respaldo, configura también `TELEGRAM_BACKUP_CHAT_ID` como se explica abajo. Si recibirás reenvíos de Telegram mayores de 20 MiB, agrega `TELEGRAM_API_ID` y `TELEGRAM_API_HASH` obtenidos en [my.telegram.org](https://my.telegram.org); no son el token de BotFather.

```bash
docker compose up -d --build
docker compose logs -f
```

Abre el bot, ejecuta `/start` y prueba primero con un archivo pequeño. `.env` está excluido de Git: nunca subas tokens, hashes, cookies ni sesiones al repositorio.

## Configurar el respaldo cifrado

1. Crea un grupo o canal privado para las copias y agrega el bot como administrador. Dale permiso para publicar y fijar mensajes; también debe poder editar o borrar su copia anterior.
2. En `.env` o en las variables de Railway, configura:

   ```env
   TELEGRAM_BACKUP_CHAT_ID=-1001234567890
   TELEGRAM_BACKUP_INTERVAL_SECONDS=300
   BOT_DATA_DIR=/data
   ```

   Sustituye el ID de ejemplo por el ID numérico real del chat, o usa su `@usuario` público.
3. En Railway, monta un Volume en la ruta `/data`. En la instalación Docker local, Compose crea los volúmenes persistentes `bot-data` y `bot-tmp`.
4. Reinicia el servicio y comprueba los logs. La restauración inicial reintenta errores temporales de Telegram; `/backup restaurar`, disponible en privado para el dueño, vuelve a intentar leer la copia fijada. Solo restaura archivos locales ausentes o vacíos y no sobrescribe datos existentes. El comando `/backup` sin argumentos fuerza una copia inmediata.

El bot Todus restaura primero la copia fijada y después abre su sesión MTProto opcional. Guarda automáticamente al arrancar, después de cambios, cada 300 segundos por defecto y al cerrar ordenadamente. La copia incluye los planes Premium (`user_plans.json`), el estado de la aplicación (`sync_app.json`), el uso, el historial, los usuarios y, si existe, la sesión MTProto. Puede conservar el archivo de estado heredado del antiguo bot IA en la copia, pero Todus ya no lo ejecuta ni comparte ese volumen con el servicio AiTod4S3 nuevo; no hay importación automática entre servicios. El contenido se cifra con AES-256-GCM y la clave se deriva de `TELEGRAM_BOT_TOKEN`; conserva el mismo token para poder restaurar copias existentes. La copia cifrada debe mantenerse por debajo de 20 MiB para que la Bot API pueda descargarla al restaurar.

## Variables principales

- `TELEGRAM_BOT_TOKEN`: obligatorio; se obtiene de @BotFather.
- `APP_SUPPORT_GROUP`: grupo objetivo de las respuestas automáticas; predeterminado `@grupozonaoscura`.
- `TELEGRAM_BACKUP_CHAT_ID`: chat donde se publica y fija la copia.
- `TELEGRAM_BACKUP_INTERVAL_SECONDS`: intervalo automático; predeterminado 300 segundos, mínimo 30.
- `BOT_DATA_DIR`: ruta de datos persistentes; usa `/data` y monta un volumen en esa ruta.
- `TELEGRAM_API_ID` y `TELEGRAM_API_HASH`: opcionales; necesarios para que MTProto descargue reenvíos grandes de Telegram. Se obtienen en my.telegram.org y no sustituyen el token del bot.
- `MAX_FILE_SIZE_MIB`: máximo de entrada; `0` significa sin límite artificial. El modo ToDus divide los archivos grandes en partes de hasta 950 MiB.
- `MAX_PART_SIZE_MIB`: tamaño de cada parte; predeterminado 1900 MiB. Los archivos mayores se dividen en partes con enlaces separados.
- `MAX_TRANSFER_HOURS`: tiempo máximo para una transferencia; predeterminado 24 horas.
- `MAX_CONCURRENT_UPLOADS`: workers simultáneos de transferencias; predeterminado 3.
- `MAX_AUTO_RETRIES`: reintentos ante errores temporales de red, Telegram o ToDus; predeterminado 2.

Las tareas de usuarios VIP reciben prioridad en la cola, conservando el orden FIFO dentro de la cola personal de cada usuario. Para evitar que una espera prolongada bloquee a otros planes, cada minuto en cola aumenta la prioridad de la tarea hasta que obtiene un worker. Los reintentos automáticos solo se aplican a fallos transitorios; los enlaces inválidos, límites de cuota y errores permanentes siguen mostrando el error sin repetir la tarea indefinidamente.

## Saldo y referidos

Cada usuario recibe **600 MB de cuota gratis por periodo móvil de 24 horas** y **5$ de saldo virtual**. Los 600 MB son una cuota agregada de transferencias gratuitas en el bot, no un máximo universal por archivo: una transferencia se acepta solo si su tamaño cabe en la cuota disponible, incluidas las reservas de otras tareas y los bonos de datos vigentes. `MAX_FILE_SIZE_MIB=0` no impone un límite artificial independiente. Las descargas directas de enlaces que la APK guarda localmente no pasan por el servicio cloud del bot y no consumen esta cuota.

Cada persona referida válida cuenta una sola vez y aporta **un referido para canjear paquetes**. Los niveles son **100 MB por 1 referido, 200 MB por 2, 300 MB por 3, 400 MB por 4, 1 GB por 5, 2 GB por 6, 3 GB por 8, 5 GB por 10 y 10 GB por 15**. Se pueden canjear desde la sección de referidos del bot o desde Tod4S3 Sync. El canje usa únicamente referidos: no descuenta puntos de compra ni saldo monetario. Los bonos de datos no vencen y se descuentan después de consumir la cuota gratis vigente. El endpoint de Sync valida costos y tamaños en el servidor y usa identificadores de solicitud idempotentes por cuenta para que un reintento de red no descuente dos veces.

Los roles y planes Premium asignados por un administrador siguen gestionándose de forma independiente de la cuota gratuita.

## Tienda y entregas de Tod4S3 Sync

Desde la Tienda del bot, un administrador puede publicar archivos y añadir planes Premium manuales con duración, precio CUP y precio opcional en saldo de referidos. La descripción de un archivo es opcional. Las publicaciones de archivos visibles en la Tienda del bot también se ofrecen en la Tienda de la APK; los planes Premium no aparecen en la APK. Al crear un pedido, los administradores reciben en el chat del bot la identidad registrada del comprador, su ID de Telegram, el teléfono ToDus guardado si existe, el artículo y el estado del pedido.

El bot revisa cada 12 horas las entregas ToDus registradas como descargas o actualizaciones de la APK y elimina las que superen 12 horas cuando puede asociarlas inequívocamente con todos sus mensajes remotos. Las entregas normales del bot, recientes o incompletas/ambiguas se omiten y se conservan para evitar borrar mensajes ajenos.

## Límites de archivos

La Bot API pública solo permite descargar archivos de hasta 20 MiB con `getFile`; para reenvíos mayores se necesita MTProto. Telegram limita el tamaño de los archivos adjuntos a 2 GB, o 4 GB con Premium ([FAQ de Telegram](https://telegram.org/faq#q-what-can-i-send-my-friends), [Bot API](https://core.telegram.org/bots/api#file)). Por eso, un adjunto de Telegram de 100 GB no es posible.

Con `MAX_FILE_SIZE_MIB=0` no hay un límite artificial de entrada. Esto no significa tamaño infinito: el archivo debe poder descargarse desde el origen y el servicio necesita espacio temporal suficiente para guardarlo y crear sus partes. En ToDus las partes se envían como archivos separados de hasta 950 MiB; el usuario debe unirlas en el teléfono con una herramienta de archivos como ZArchiver.

## Despliegue en Railway

Crea el servicio desde `https://github.com/tod4s3migrar2/tod4s3pro6` en la rama `main`; el backend activo es `https://tod4s3pro6-production-6bad28b2.up.railway.app/`. Railway usa `Dockerfile` y `railway.json`. En **Variables**, configura `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BACKUP_CHAT_ID` y `BOT_DATA_DIR=/data`. Monta un Volume con ruta `/data`. Añade `TELEGRAM_API_ID` y `TELEGRAM_API_HASH` solo si el bot debe descargar reenvíos grandes de Telegram. Guarda los cambios y espera el redeploy.

Si aparece el aviso de directorio **NO PERSISTENTE**, el volumen no está montado en `/data` o `BOT_DATA_DIR` apunta a otra ruta; los datos locales podrían perderse al redesplegar.
