# Backend de SIGVACH — API

Servicio que expone el contrato de la API del sistema **SI.G.VA.C.H.** Es el único
componente que accede a Cloud Firestore y el lugar donde residen la validación de los
datos, la autorización por rol y las reglas de negocio. La aplicación Flutter y el
módulo de adquisición (ESP32) consumen esta API; ninguno de los dos accede a la base
de datos.

El presente documento es la base del **manual de instalación y despliegue** que se
incorpora como Anexo B de la monografía.

---

## 1. Responsabilidad del servicio

| Decisión | Dónde se toma |
|---|---|
| ¿La petición está autenticada? | Aquí, verificando el token de identidad o la clave de dispositivo |
| ¿El rol del usuario permite esta operación? | Aquí, en la dependencia de autorización |
| ¿El dato recibido es válido? | Aquí, en los esquemas de entrada |
| ¿La lectura está fuera de rango? | Aquí, en el servicio de evaluación |
| ¿Se genera una alerta? | Aquí, y la alerta queda referenciada a su lectura |
| Cómo se presenta la información | Aplicación Flutter |

## 2. Estructura

```
backend/
├── app/
│   ├── main.py               # Aplicación FastAPI: registro, rutas, CORS y manejadores de error
│   ├── config.py             # Configuración leída del entorno
│   ├── errores.py            # Formato único de error {"codigo", "mensaje", "detalle"}
│   ├── esquemas.py           # Esquemas de entrada y salida, con la validación
│   ├── seguridad.py          # Autenticación y autorización (usuario y dispositivo)
│   ├── registro_peticiones.py # Una línea por petición: método, ruta, código y duración
│   ├── dependencias.py       # Proveedores de repositorios
│   ├── servicios/
│   │   ├── evaluacion.py     # Evaluación de rangos, alertas, resumen y CSV
│   │   └── lecturas.py       # Registro de una lectura y generación de su alerta
│   ├── repositorios/
│   │   ├── base.py           # Interfaz de persistencia
│   │   ├── firestore.py      # Implementación sobre Cloud Firestore
│   │   ├── cache.py          # Memoria intermedia de las consultas de lecturas
│   │   └── memoria.py        # Implementación en memoria (desarrollo y pruebas)
│   └── rutas/                # salud · lecturas · módulos · perfiles · rangos · alertas · exportaciones · reportes · usuarios
├── pruebas/                  # 181 pruebas automatizadas
├── requirements.txt          # Dependencias del servicio
└── requirements-dev.txt      # Dependencias de las pruebas
```

### 2.1 Registro de una línea por petición

El servicio escribe **una línea por cada petición** que atiende, con cuatro datos y nada
más: método, ruta declarada, código de respuesta y duración en milisegundos.

```
2026-10-05 13:07:52 INFO [sigvach] peticion metodo=GET ruta=/api/v1/modulos/{modulo_id} codigo=401 duracion_ms=113.7
```

Lo resuelve el middleware ASGI `MiddlewareRegistroPeticiones`
(`app/registro_peticiones.py`), que escribe la línea en un bloque `finally`: queda
registrada también la petición que termina en una excepción no prevista, que es la que
más interesa ver. Se apoya en el registro estándar de Python, con el mismo registro
(`logging.getLogger("sigvach")`) que ya usaban `main.py` y el repositorio de Firestore.

**Qué no se registra.** Ni la cabecera `Authorization` ni la `X-Device-Key`, ni los
cuerpos de petición o respuesta —el registro de lecturas manuales lleva observaciones
escritas por personas—, ni la cadena de consulta. La ruta se escribe **declarada**, con
los parámetros entre llaves, de modo que `/api/v1/usuarios/AbC123` se registre como
`/api/v1/usuarios/{uid}` y el registro sirva para diagnosticar sin dejar rastro de datos.

**El registro no puede tumbar una petición.** Todo el trabajo de registro está encerrado
en una función que no propaga ninguna excepción: si el registro falla, la petición se
atiende igual. Hay pruebas para las dos cosas —una petición cuyo registrador falla
responde 200, y una petición rechazada por autorización sigue respondiendo 401— en
`pruebas/test_registro_peticiones.py`.

El nivel se ajusta con `NIVEL_REGISTRO`. Sin configuración explícita, el módulo añade un
manejador sobre la salida estándar cuando nadie configuró otro: ni Uvicorn ni la
plataforma de despliegue configuran el registro de la aplicación, y sin ese manejador los
mensajes de nivel INFO se descartan y el registro quedaría vacío.

### 2.2 Memoria intermedia de las consultas de lecturas (RNF-01)

La medición del **RNF-01** del 5 de octubre de 2026 dejó el incumplimiento por escrito:
con 200 registros en una sola consulta, la mediana era de 878 ms y el percentil 95 de
1.461 ms, contra un objetivo de 800 ms (`evidencia/rendimiento-2026-10-05-limite-200.txt`).
El filtrado no era el costo —las consultas ya empujan sus filtros a Firestore y usan el
índice compuesto—, sino **leer y serializar muchos documentos en cada petición**, repetida
además cada pocos segundos desde el panel.

`app/repositorios/cache.py` envuelve al repositorio activo con `RepositorioConCache`, que
memoriza el resultado de `listar_lecturas` durante unos segundos. Se envuelve en
`dependencias.obtener_repositorio`, el único lugar donde se elige la implementación, de
modo que la memoria vale igual sobre Cloud Firestore (el servicio) y sobre el repositorio
en memoria (desarrollo y pruebas). **El contrato de la API no cambia**: mismas rutas,
mismos campos y mismos códigos.

| Decisión | Cómo se resuelve |
|---|---|
| ¿Cuánto dura lo memorizado? | `SEGUNDOS_CACHE_LECTURAS`, diez segundos por omisión; con `0` la memoria queda desactivada y toda consulta va a la base |
| ¿Qué consultas comparten resultado? | Solo las que coinciden en **los cinco** parámetros: módulo, variable, fecha desde, fecha hasta y límite. Las fechas se normalizan a UTC para que dos instantes iguales escritos con otro uso horario compartan clave |
| ¿Cómo se evita mostrar datos viejos? | Al registrar o eliminar una lectura se descarta lo memorizado de la colección: el panel ve el dato recién registrado |
| ¿Y si la memoria falla? | Ninguna operación de la memoria propaga su error: se deja constancia en el registro y se consulta la base como antes. Si lo que falla es el descarte tras una escritura, la memoria queda fuera de servicio hasta el próximo arranque, porque la corrección manda sobre el rendimiento |
| ¿Se ve en el registro? | Con `NIVEL_REGISTRO=DEBUG`, cada consulta anota si salió de la memoria o de la base: es lo que permite atribuir una consulta lenta al camino que le corresponde |

La frescura no queda comprometida: el módulo de adquisición publica cada cinco minutos y
medio, así que diez segundos de antigüedad en la consulta no cambian lo que muestra el
panel. Las pruebas de `pruebas/test_cache_lecturas.py` comprueban las cinco decisiones de
la tabla, incluida la invalidación al registrar por las dos vías —dispositivo y registro
manual— y que los dos repositorios se comportan igual.

## 3. Requisitos

- Python 3.13 o superior.
- Las dependencias de `requirements.txt`.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
```

## 4. Ejecución local

### 4.1 Modo de demostración, sin Firebase

Permite probar la API completa sin credenciales: el repositorio guarda los datos en
memoria y el proceso arranca con la configuración por defecto.

```bash
# Windows (PowerShell)
$env:USAR_REPOSITORIO_EN_MEMORIA="true"
$env:DEVICE_API_KEY="clave-de-demostracion"
uvicorn app.main:app --reload --port 8000
```

```bash
# Linux / macOS
USAR_REPOSITORIO_EN_MEMORIA=true DEVICE_API_KEY=clave-de-demostracion \
  uvicorn app.main:app --reload --port 8000
```

Los datos se pierden al detener el proceso. Es el modo previsto para la demostración
en vivo cuando no haya conectividad o cuando los sensores no estén calibrados.

**El servicio arranca con datos de demostración ya cargados**, para que el sistema pueda
recorrerse completo sin Firebase ni sensores:

| Qué se carga | Detalle |
|---|---|
| Perfil de cultivo | `perfil-lechuga`, predefinido, con seis rangos de referencia (pH, EC, TDS, temperatura de la solución y ambiental, y humedad) |
| Módulos | `modulo-1` activo (Invernadero Norte) y `modulo-2` inactivo, para poder mostrar el rechazo de lecturas de un módulo inactivo |
| Lecturas | Doce, repartidas en las últimas treinta y seis horas, una de ellas de origen manual con su observación |
| Alertas | Tres, generadas por la misma lógica que las generará en producción: pH 7.4, EC 2.3 y humedad 42, cada una referenciada a su lectura |

Las lecturas se registran con el **mismo servicio que usa la ingesta real**, de modo que la
semilla no inventa alertas: las produce la regla de negocio. Reiniciar el servicio no duplica
el historial.

Comprobaciones rápidas con el servicio en marcha:

```powershell
# Estado del servicio
Invoke-RestMethod http://localhost:8000/api/v1/salud

# Publicar una lectura como lo haría el módulo de adquisición
Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/v1/lecturas `
  -Headers @{ "X-Device-Key" = "clave-de-demostracion"; "Content-Type" = "application/json" } `
  -Body '{"modulo_id":"modulo-1","variable":"ph","valor":7.9}'

# Con una clave equivocada debe responder 401
Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/v1/lecturas `
  -Headers @{ "X-Device-Key" = "clave-equivocada"; "Content-Type" = "application/json" } `
  -Body '{"modulo_id":"modulo-1","variable":"ph","valor":6.1}'
```

El valor `7.9` del ejemplo sale del rango del perfil, así que genera una alerta: es la forma
más rápida de mostrar la regla de negocio funcionando de extremo a extremo.

### 4.2 Modo real, con Cloud Firestore

1. Copiar `.env.example` (en la raíz del proyecto) como `.env` y completar los valores.
2. Descargar la clave de la cuenta de servicio del proyecto de Firebase y colocarla
   **fuera del repositorio**, indicando su ruta en `GOOGLE_APPLICATION_CREDENTIALS`,
   o pegar su contenido en `FIREBASE_SERVICE_ACCOUNT_JSON`.
3. Iniciar el servicio:

```bash
uvicorn app.main:app --reload --port 8000
```

### 4.3 Comprobación

```bash
curl http://localhost:8000/api/v1/salud
```

Respuesta esperada: `{"estado":"ok","version_api":"v1","entorno":"desarrollo","base_de_datos":"conectada"}`.

## 5. Documentación del contrato

El propio servicio publica su contrato, que es el documento citado en el apartado 2.4.4
de la monografía:

- Interfaz navegable: <http://localhost:8000/docs>
- Especificación OpenAPI: <http://localhost:8000/api/v1/openapi.json>

### 5.1 Reportes para la decisión

El servicio resuelve cinco reportes agregados y un informe imprimible. Todos
exigen el nivel de autorización de consulta —los ven el administrador, el
operador y el invitado— y comparten los filtros `modulo_id`, `desde` y `hasta`:

| Reporte | Ruta | Qué responde |
|---|---|---|
| Variables fuera de rango | `GET /api/v1/reportes/variables-fuera-de-rango` | Por módulo y variable: lecturas, cuántas quedaron por debajo y por encima del rango del perfil, y el porcentaje de cumplimiento |
| Frecuencia y duración de las desviaciones | `GET /api/v1/reportes/desviaciones` | Cuántos episodios de desviación hubo, cuándo ocurrieron y cuánto duraron el primero, el último, el promedio y el máximo |
| Alertas y tiempo de respuesta | `GET /api/v1/reportes/alertas` | Alertas activas y atendidas por variable, y el tiempo medio y máximo que tardó la atención |
| Comparación entre módulos | `GET /api/v1/reportes/comparacion-modulos` | Un renglón por módulo con su cumplimiento global y el promedio de cada variable, para comparar tendencias |
| Disponibilidad de los sensores | `GET /api/v1/reportes/disponibilidad` | Lecturas registradas frente a las esperadas según el intervalo nominal de medición: cuántas faltan y qué porcentaje del periodo quedó cubierto |
| Informe imprimible | `GET /api/v1/reportes/informe.html` | Los cinco reportes reunidos en una página con el logotipo, el título, los filtros aplicados, el usuario que lo genera y la fecha y hora de emisión |

Las lecturas de una variable **sin rango definido** no se cuentan como
cumplidas: se informan aparte, porque sin referencia no hay nada que cumplir.
Un episodio de desviación se cierra cuando pasan más de dos intervalos
nominales de medición sin lecturas fuera de rango.

Dos criterios de eficiencia, porque cada lectura es un documento facturado en la
capa gratuita de Cloud Firestore:

- los cinco reportes de un mismo informe se calculan sobre **una sola fotografía
  del periodo** (se consulta cada módulo y sus lecturas una vez, no cinco), y una
  prueba automatizada fija esa propiedad;
- cada consulta se acota a **1 000 lecturas por módulo** por omisión, ampliable
  hasta 20 000 con el parámetro `limite`. La memoria intermedia de consultas
  vence a los diez segundos, de modo que el tope es lo que evita que un informe
  sobre un histórico largo agote la cuota diaria.

El informe se abre directamente en el navegador —o en la vista web del
cliente—, así que esa vista admite el token de identidad también en la
dirección, única y exclusivamente para ella:

```
http://localhost:8000/api/v1/reportes/informe.html?token=<token-de-identidad>
```

La exportación a PDF se obtiene con la impresión del navegador: la página
declara su propio estilo de impresión, que oculta los controles de pantalla y
respeta los saltos de página. Los cinco reportes de datos, en cambio, exigen el
token en la cabecera `Authorization`, como el resto del contrato.

## 6. Pruebas

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Las pruebas no requieren credenciales ni conexión: sustituyen el repositorio de
Cloud Firestore por el de memoria y el verificador de identidad por uno simulado.
La última ejecución registró 181 casos aprobados y ninguno fallido
(`pytest -q`, 7 de diciembre de 2026): treinta y dos más que antes de la memoria
intermedia de lecturas, de los cuales veintinueve corresponden a los reportes para
la decisión.

| Archivo | Qué verifica |
|---|---|
| `pruebas/test_evaluacion.py` | Evaluación de rangos, generación de alertas, resumen de series y exportación en CSV |
| `pruebas/test_api_reportes.py` | Los cinco reportes y el informe: conteos y porcentajes de cumplimiento, agrupación de episodios de desviación, tiempo de respuesta de las alertas, disponibilidad frente al intervalo nominal, contenido del informe (logotipo, título, usuario, fecha) y autorización —también la del invitado y la del token en la dirección, admitido solo en el informe— |
| `pruebas/test_validacion.py` | Validación de los datos de entrada, en el esquema y a través de la API (código 422 y campo rechazado) |
| `pruebas/test_api_lecturas.py` | Contrato de lecturas: recepción desde el dispositivo, registro manual, filtros, resumen y exportación |
| `pruebas/test_api_autorizacion.py` | Autenticación, autorización por rol, cuenta desactivada y acceso público al diagnóstico |
| `pruebas/test_cache_lecturas.py` | Memoria intermedia de lecturas: que la segunda consulta igual no vuelva a la base, que la clave distinga cualquier cambio de parámetros, que registrar o eliminar descarte lo memorizado, el vencimiento de la ventana y que un fallo de la memoria no tumbe la petición |
| `pruebas/test_registro_peticiones.py` | El registro de una línea por petición: los cuatro datos, la ausencia de credenciales y de la cadena de consulta, y que un fallo del registro no rompa la petición |
| `pruebas/test_semilla.py` | Datos del modo de demostración y las alertas que la propia regla de negocio genera sobre ellos |

## 7. Variables de entorno

La plantilla completa está en `.env.example`, en la raíz del proyecto. Las variables
que afectan a este servicio son:

| Variable | Para qué |
|---|---|
| `PORT` | Puerto de escucha |
| `ALLOWED_ORIGINS` | Orígenes autorizados para las peticiones del navegador, separados por comas |
| `DEVICE_API_KEY` | Clave que autentica al módulo de adquisición (cabecera `X-Device-Key`) |
| `FIREBASE_PROJECT_ID` | Identificador del proyecto de Firebase |
| `FIREBASE_SERVICE_ACCOUNT_JSON` | Credenciales de la cuenta de servicio, en una sola línea |
| `GOOGLE_APPLICATION_CREDENTIALS` | Ruta al archivo de credenciales (alternativa a la anterior) |
| `USAR_REPOSITORIO_EN_MEMORIA` | Fuerza el repositorio en memoria, para demostración |
| `SEGUNDOS_CACHE_LECTURAS` | Ventana de la memoria intermedia de las consultas de lecturas, en segundos (por omisión `10`; con `0` queda desactivada) |
| `NIVEL_REGISTRO` | Nivel del registro de la aplicación, incluida la línea de cada petición, y el acierto o fallo de la memoria de lecturas (por omisión `INFO`) |
| `ROL_ADMINISTRADOR` · `ROL_OPERADOR` | Nombres de los roles que habilitan la administración y la operación |
| `MINUTOS_TOLERANCIA_RELOJ` | Tolerancia admitida para la marca de tiempo que envía el dispositivo |

## 8. Despliegue

Plataforma prevista: **Render**, capa gratuita. El procedimiento completo, con las capturas que hay
que tomar y los problemas previsibles, está en [`../docs/10_DESPLIEGUE.md`](../docs/10_DESPLIEGUE.md).

### 8.1 Despliegue por Blueprint (recomendado)

El repositorio incluye `render.yaml`, que declara el servicio completo. En Render: **New** →
**Blueprint** → elegir el repositorio. Render lee el archivo y pide únicamente los valores de las
variables marcadas con `sync: false`.

### 8.2 Despliegue manual

1. Crear un *Web Service* apuntando al repositorio del proyecto.
2. Directorio raíz: `backend`.
3. Comando de compilación: `pip install -r requirements.txt`.
4. Comando de inicio: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
5. Ruta de comprobación de salud: `/api/v1/salud`.
6. Cargar las variables de entorno en el panel del servicio (nunca en el repositorio).
7. Comprobar el despliegue consultando `/api/v1/salud` y verificar que la respuesta
   indique `"base_de_datos":"conectada"`.

**Limitación declarada.** La capa gratuita suspende el servicio tras un periodo de
inactividad, por lo que la primera petición posterior puede demorar hasta treinta
segundos. Se documenta en el apartado 2.9 y se mitiga invocando el endpoint de salud
antes de la demostración.

## 9. Índices de Cloud Firestore

Las consultas de lecturas que combinan un filtro de igualdad con un rango de fechas, y
las que ordenan por marca de tiempo, requieren un índice compuesto. Firestore devuelve
en el error un enlace directo para crearlo. Los índices declarados en
`firestore.indexes.json` son:

| Colección | Campos |
|---|---|
| `modulos_cultivo` | `activo` (asc) · `nombre` (asc) |
| `lecturas` | `modulo_id` (asc) · `timestamp` (desc) |
| `lecturas` | `variable` (asc) · `timestamp` (desc) |
| `alertas` | `estado` (asc) · `modulo_id` (asc) · `timestamp` (desc) |
| `alertas` | `estado` (asc) · `timestamp` (desc) |
| `alertas` | `modulo_id` (asc) · `timestamp` (desc) — **falta declararlo** (véase el pendiente 3) |

Los índices declarados no bastan hasta que se despliegan con
`firebase deploy --only firestore:indexes`.

## 10. Pendientes conocidos

- `uvicorn` 0.52.4 está instalado y el **arranque real del servicio quedó verificado** el
  14/09/2026 con el comando de despliegue (`uvicorn app.main:app --host 0.0.0.0 --port $PORT`),
  contra el repositorio en memoria: el estado respondió `conectada`, la publicación de una
  lectura desde el dispositivo devolvió 201 con su estado respecto del rango, y una clave de
  dispositivo equivocada devolvió 401. `firebase-admin` sigue pendiente de instalar: la conexión
  con Cloud Firestore debe comprobarse en el entorno de despliegue.
- El borrado de la cuenta de autenticación de un usuario dado de baja requiere funciones
  del lado del servidor; hoy alcanza con eliminar su perfil, según lo declarado en 2.7.
- **La consulta de alertas por módulo responde HTTP 500 en el servicio publicado.** La
  operación `GET /api/v1/alertas?modulo_id=...` —sin el filtro `estado`— necesita el índice
  compuesto `alertas(modulo_id asc, timestamp desc)`, que **no** está declarado en
  `firestore.indexes.json`; Firestore rechaza la consulta y el servicio responde
  `{"codigo":"error_interno", ...}`. Con el filtro `estado` la consulta funciona, porque ese
  índice sí está declarado, y ese es el rodeo que usa hoy `scripts/respaldar_base.py` para
  respaldar las alertas. Comprobado contra el servicio publicado el 5 de octubre de 2026:
  `GET /api/v1/alertas?modulo_id=v6wrYSXxeHyttf3prDd7` → **500**, y
  `GET /api/v1/alertas?estado=activa&modulo_id=v6wrYSXxeHyttf3prDd7` → **200**. Se corrige
  declarando el índice que falta y desplegándolo.
