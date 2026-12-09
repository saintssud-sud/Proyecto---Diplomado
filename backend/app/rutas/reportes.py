"""Reportes para la decisión.

Cinco reportes agregados sobre las lecturas y las alertas del dominio, más un
informe imprimible. Se resuelven **en el servidor** y con las mismas consultas
filtradas que ya usa el resto del contrato, de modo que el resultado contiene
exactamente las lecturas que el usuario tiene autorización de ver.

    GET /reportes/variables-fuera-de-rango   variables fuera de rango
    GET /reportes/desviaciones               frecuencia y duración de desviaciones
    GET /reportes/alertas                    alertas activas, atendidas y tiempo de respuesta
    GET /reportes/comparacion-modulos        tendencias y cumplimiento entre módulos
    GET /reportes/disponibilidad             disponibilidad de sensores y lecturas faltantes
    GET /reportes/informe.html               informe con los cinco, imprimible en PDF

Todos comparten los filtros `modulo_id`, `desde` y `hasta`. El informe imprimible
incorpora el logotipo, el título, los filtros aplicados, el usuario que lo genera
y la fecha y hora de emisión; la exportación a PDF se obtiene con la impresión del
navegador, que respeta el estilo de impresión declarado en la propia página.

**Una sola lectura por módulo.** Los cinco reportes se calculan siempre sobre la
misma *fotografía* del periodo (`_instantanea`): se consulta el módulo una vez y
sus lecturas una vez, y de ahí salen los cinco resultados. Esto no es un detalle
de estilo: la memoria intermedia de consultas vence a los diez segundos y el
informe completo tarda más que eso, de modo que sin la fotografía cada reporte
volvería a la base y multiplicaría por cinco el consumo de lecturas de la capa
gratuita de Cloud Firestore.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import HTMLResponse

from ..config import Configuracion, obtener_configuracion
from ..dependencias import obtener_repositorio
from ..errores import CODIGO_NO_AUTENTICADO, CODIGO_SIN_PERMISO, ErrorApi
from ..esquemas import CATALOGO_VARIABLES
from ..repositorios.base import RepositorioDatos
from ..seguridad import UsuarioAutenticado, requiere_consulta, resolver_identidad
from ..servicios import evaluacion
from ..servicios import lecturas as servicio_lecturas

enrutador = APIRouter(prefix="/reportes", tags=["Reportes"])

# Intervalo nominal del módulo de adquisición (apartado 2.6.2 de la monografía).
SEGUNDOS_ENTRE_LECTURAS = 300

# Lecturas que se leen como máximo por módulo y por reporte. Acota el consumo de
# la capa gratuita de Cloud Firestore: cada lectura es un documento facturado.
LIMITE_LECTURAS = 1000

MOTIVO_SIN_RANGO = "sin_rango"


# ---------------------------------------------------------------------------
#  Utilidades internas
# ---------------------------------------------------------------------------


def _nombre_variable(codigo: str) -> str:
    """Etiqueta legible de la variable, tomada del catálogo del dominio.

    Los nombres no se repiten acá: salen de `CATALOGO_VARIABLES`, que es la misma
    fuente que usa la validación, de modo que una variable nueva en el catálogo
    aparece con su nombre correcto en los reportes sin tocar este módulo.
    """
    definicion = CATALOGO_VARIABLES.get(str(codigo).strip().lower())
    return definicion.nombre if definicion else str(codigo)


def _a_datetime(valor: Any) -> datetime | None:
    """Normaliza la marca de tiempo: Firestore devuelve datetime, la API fechas ISO."""
    if isinstance(valor, datetime):
        return valor
    if isinstance(valor, str):
        try:
            return datetime.fromisoformat(valor.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _perfil_de(modulo: dict[str, Any]) -> str | None:
    """Identificador del perfil de cultivo asociado al módulo."""
    return modulo.get("perfil_id") or modulo.get("perfil") or modulo.get("id_perfil")


def _rangos_del_modulo(
    repositorio: RepositorioDatos, modulo: dict[str, Any]
) -> dict[str, tuple[float, float]]:
    """Rangos vigentes del perfil del módulo, indexados por nombre de variable."""
    perfil = _perfil_de(modulo)
    if not perfil:
        return {}
    rangos: dict[str, tuple[float, float]] = {}
    for rango in repositorio.listar_rangos(perfil_id=perfil):
        variable = str(rango.get("variable") or "").lower()
        minimo, maximo = rango.get("minimo"), rango.get("maximo")
        if variable and minimo is not None and maximo is not None:
            rangos[variable] = (float(minimo), float(maximo))
    return rangos


def _modulos(repositorio: RepositorioDatos, modulo_id: str | None) -> list[dict[str, Any]]:
    """Módulos que entran en el reporte: uno concreto o todos los activos."""
    if modulo_id:
        modulo = repositorio.obtener_modulo(modulo_id)
        return [modulo] if modulo else []
    return [m for m in repositorio.listar_modulos() if m.get("activo", True)]


def _lecturas_del_periodo(
    repositorio: RepositorioDatos,
    modulo_id: str,
    desde: datetime | None,
    hasta: datetime | None,
    limite: int,
) -> list[dict[str, Any]]:
    """Lecturas vigentes del módulo en el periodo consultado."""
    return servicio_lecturas.vigentes(
        repositorio.listar_lecturas(
            modulo_id=modulo_id, desde=desde, hasta=hasta, limite=limite
        )
    )


def _instantanea(
    repositorio: RepositorioDatos,
    modulo_id: str | None,
    desde: datetime | None,
    hasta: datetime | None,
    limite: int,
) -> list[dict[str, Any]]:
    """Fotografía del periodo: por módulo, su perfil, sus rangos y sus lecturas.

    Es la única fuente de los cinco reportes, de modo que un mismo informe lee la
    base una vez por módulo en lugar de cinco.

    Las lecturas se limitan a las **variables del catálogo**. En la base pueden
    quedar registros de versiones anteriores del sistema con códigos que ya no se
    gestionan, y un reporte de gestión no debe mezclarlos con las seis variables
    que el sistema sí define: aparecerían con su código crudo y sin rango.
    """
    foto: list[dict[str, Any]] = []
    for modulo in _modulos(repositorio, modulo_id):
        lecturas = [
            lectura
            for lectura in _lecturas_del_periodo(
                repositorio, str(modulo["id"]), desde, hasta, limite
            )
            if str(lectura.get("variable", "")).strip().lower() in CATALOGO_VARIABLES
        ]
        foto.append(
            {
                "modulo": modulo,
                "rangos": _rangos_del_modulo(repositorio, modulo),
                "lecturas": lecturas,
            }
        )
    return foto


def _evaluadas(
    lecturas: Sequence[dict[str, Any]], rangos: dict[str, tuple[float, float]]
) -> list[tuple[dict[str, Any], str]]:
    """Parea cada lectura con su estado respecto del rango vigente."""
    resultado: list[tuple[dict[str, Any], str]] = []
    for lectura in lecturas:
        variable = str(lectura.get("variable", "")).lower()
        minimo, maximo = rangos.get(variable, (None, None))
        if minimo is None or maximo is None:
            resultado.append((lectura, MOTIVO_SIN_RANGO))
            continue
        estado = evaluacion.evaluar_lectura(float(lectura.get("valor", 0)), minimo, maximo)
        resultado.append((lectura, estado))
    return resultado


def _porcentaje(parte: int, total: int) -> float:
    return round(100.0 * parte / total, 1) if total else 0.0


# ---------------------------------------------------------------------------
#  Cálculo de los reportes sobre la fotografía
# ---------------------------------------------------------------------------


def _calcular_fuera_de_rango(foto: list[dict[str, Any]]) -> dict[str, Any]:
    """Cuenta, por módulo y variable, cuántas lecturas quedaron fuera del rango."""
    filas: list[dict[str, Any]] = []
    for entrada in foto:
        modulo = entrada["modulo"]
        rangos = entrada["rangos"]
        agrupadas: dict[str, dict[str, int]] = {}
        for lectura, estado in _evaluadas(entrada["lecturas"], rangos):
            variable = str(lectura.get("variable", "")).lower()
            casilla = agrupadas.setdefault(
                variable, {"total": 0, "bajo": 0, "alto": 0, MOTIVO_SIN_RANGO: 0}
            )
            casilla["total"] += 1
            if estado == evaluacion.ESTADO_BAJO:
                casilla["bajo"] += 1
            elif estado == evaluacion.ESTADO_ALTO:
                casilla["alto"] += 1
            elif estado == MOTIVO_SIN_RANGO:
                casilla[MOTIVO_SIN_RANGO] += 1
        for variable, casilla in sorted(agrupadas.items()):
            fuera = casilla["bajo"] + casilla["alto"]
            evaluables = casilla["total"] - casilla[MOTIVO_SIN_RANGO]
            rango = rangos.get(variable)
            filas.append(
                {
                    "modulo_id": str(modulo["id"]),
                    "modulo": modulo.get("nombre", str(modulo["id"])),
                    "perfil": _perfil_de(modulo),
                    "variable": variable,
                    "variable_nombre": _nombre_variable(variable),
                    "rango_minimo": rango[0] if rango else None,
                    "rango_maximo": rango[1] if rango else None,
                    "lecturas": casilla["total"],
                    "evaluadas": evaluables,
                    "sin_rango": casilla[MOTIVO_SIN_RANGO],
                    "fuera_de_rango": fuera,
                    "por_debajo": casilla["bajo"],
                    "por_encima": casilla["alto"],
                    # El cumplimiento se mide sobre lo que tiene rango: una
                    # variable sin rango no se puede declarar cumplida.
                    "cumplimiento": _porcentaje(evaluables - fuera, evaluables),
                }
            )
    return {
        "filas": filas,
        "totales": {
            "modulos": len({f["modulo_id"] for f in filas}),
            "variables": len(filas),
            "lecturas": sum(f["lecturas"] for f in filas),
            "evaluadas": sum(f["evaluadas"] for f in filas),
            "sin_rango": sum(f["sin_rango"] for f in filas),
            "fuera_de_rango": sum(f["fuera_de_rango"] for f in filas),
        },
    }


def _calcular_desviaciones(foto: list[dict[str, Any]]) -> dict[str, Any]:
    """Episodios de desviación por variable: cuántos, cuándo y cuánto duraron.

    La duración se mide entre la primera y la última lectura desviada del
    episodio. Dos lecturas desviadas pertenecen al mismo episodio cuando entre
    ellas no pasa más de un intervalo nominal de medición.
    """
    tolerancia = timedelta(seconds=SEGUNDOS_ENTRE_LECTURAS * 2)
    filas: list[dict[str, Any]] = []
    for entrada in foto:
        modulo = entrada["modulo"]
        desviadas: dict[str, list[datetime]] = {}
        for lectura, estado in _evaluadas(entrada["lecturas"], entrada["rangos"]):
            if not evaluacion.requiere_alerta(estado):
                continue
            marca = _a_datetime(lectura.get("timestamp"))
            if marca is None:
                continue
            desviadas.setdefault(str(lectura.get("variable", "")).lower(), []).append(marca)

        for variable, marcas in sorted(desviadas.items()):
            # Las lecturas llegan de la más reciente a la más antigua; para medir
            # duraciones hay que recorrerlas en orden cronológico.
            grupos: list[list[datetime]] = []
            for marca in sorted(marcas):
                if grupos and marca - grupos[-1][-1] <= tolerancia:
                    grupos[-1].append(marca)
                else:
                    grupos.append([marca])
            duraciones = [(max(g) - min(g)).total_seconds() for g in grupos]
            filas.append(
                {
                    "modulo_id": str(modulo["id"]),
                    "modulo": modulo.get("nombre", str(modulo["id"])),
                    "variable": variable,
                    "variable_nombre": _nombre_variable(variable),
                    "episodios": len(grupos),
                    "lecturas_desviadas": sum(len(g) for g in grupos),
                    "primera": min(min(g) for g in grupos) if grupos else None,
                    "ultima": max(max(g) for g in grupos) if grupos else None,
                    "duracion_total_segundos": int(sum(duraciones)),
                    "duracion_media_segundos": int(sum(duraciones) / len(duraciones))
                    if duraciones
                    else 0,
                    "duracion_maxima_segundos": int(max(duraciones)) if duraciones else 0,
                }
            )
    return {
        "filas": filas,
        "totales": {
            "variables_con_desviaciones": len(filas),
            "episodios": sum(f["episodios"] for f in filas),
            "duracion_total_segundos": sum(f["duracion_total_segundos"] for f in filas),
        },
    }


def _calcular_alertas(alertas: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Cuenta las alertas por estado y calcula el tiempo medio de atención."""
    activas = [a for a in alertas if str(a.get("estado", "")).lower() == "activa"]
    atendidas = [a for a in alertas if str(a.get("estado", "")).lower() != "activa"]

    tiempos: list[float] = []
    for alerta in atendidas:
        creada = _a_datetime(alerta.get("timestamp"))
        cerrada = _a_datetime(
            alerta.get("atendida_en") or alerta.get("atendida_el") or alerta.get("actualizada_en")
        )
        if creada and cerrada:
            tiempos.append((cerrada - creada).total_seconds())

    por_variable: dict[str, dict[str, int]] = {}
    for alerta in alertas:
        variable = str(alerta.get("variable", "")).lower()
        casilla = por_variable.setdefault(variable, {"activas": 0, "atendidas": 0})
        if str(alerta.get("estado", "")).lower() == "activa":
            casilla["activas"] += 1
        else:
            casilla["atendidas"] += 1

    return {
        "resumen": {
            "total": len(alertas),
            "activas": len(activas),
            "atendidas": len(atendidas),
            "tiempo_medio_respuesta_segundos": int(sum(tiempos) / len(tiempos)) if tiempos else None,
            "tiempo_maximo_respuesta_segundos": int(max(tiempos)) if tiempos else None,
            "con_tiempo_medido": len(tiempos),
        },
        "por_variable": [
            {"variable": v, "variable_nombre": _nombre_variable(v), **c}
            for v, c in sorted(por_variable.items())
        ],
        "activas": [
            {
                "id": a.get("id"),
                "modulo_id": a.get("modulo_id"),
                "variable": a.get("variable"),
                "valor": a.get("valor"),
                "rango_minimo": a.get("rango_minimo"),
                "rango_maximo": a.get("rango_maximo"),
                "desviacion": a.get("desviacion"),
                "timestamp": a.get("timestamp"),
            }
            for a in activas[:50]
        ],
    }


def _calcular_comparacion(foto: list[dict[str, Any]]) -> dict[str, Any]:
    """Un renglón por módulo: cumplimiento global y promedio de cada variable."""
    filas: list[dict[str, Any]] = []
    for entrada in foto:
        modulo = entrada["modulo"]
        lecturas = entrada["lecturas"]
        evaluadas = _evaluadas(lecturas, entrada["rangos"])
        fuera = sum(1 for _, estado in evaluadas if evaluacion.requiere_alerta(estado))
        con_rango = sum(1 for _, estado in evaluadas if estado != MOTIVO_SIN_RANGO)
        promedios: dict[str, list[float]] = {}
        for lectura in lecturas:
            variable = str(lectura.get("variable", "")).lower()
            promedios.setdefault(variable, []).append(float(lectura.get("valor", 0)))
        filas.append(
            {
                "modulo_id": str(modulo["id"]),
                "modulo": modulo.get("nombre", str(modulo["id"])),
                "perfil": _perfil_de(modulo),
                "lecturas": len(lecturas),
                "evaluadas": con_rango,
                "sin_rango": len(lecturas) - con_rango,
                "fuera_de_rango": fuera,
                "cumplimiento": _porcentaje(con_rango - fuera, con_rango),
                "promedios": {
                    v: round(sum(valores) / len(valores), 3)
                    for v, valores in sorted(promedios.items())
                    if valores
                },
            }
        )
    return {
        "filas": filas,
        "totales": {
            "modulos": len(filas),
            "lecturas": sum(f["lecturas"] for f in filas),
            "evaluadas": sum(f["evaluadas"] for f in filas),
            "sin_rango": sum(f["sin_rango"] for f in filas),
            "cumplimiento_global": _porcentaje(
                sum(f["evaluadas"] - f["fuera_de_rango"] for f in filas),
                sum(f["evaluadas"] for f in filas),
            ),
        },
    }


def _calcular_disponibilidad(
    foto: list[dict[str, Any]], desde: datetime | None, hasta: datetime | None
) -> dict[str, Any]:
    """Compara las lecturas registradas con las esperadas según el intervalo nominal.

    Las esperadas se calculan sobre el periodo consultado; si no se indica
    periodo, se toma el comprendido entre la primera y la última lectura de cada
    variable, que es el único tramo con evidencia.
    """
    filas: list[dict[str, Any]] = []
    for entrada in foto:
        modulo = entrada["modulo"]
        por_variable: dict[str, list[datetime]] = {}
        for lectura in entrada["lecturas"]:
            marca = _a_datetime(lectura.get("timestamp"))
            if marca is None:
                continue
            por_variable.setdefault(str(lectura.get("variable", "")).lower(), []).append(marca)
        for variable, marcas in sorted(por_variable.items()):
            marcas.sort()
            inicio = desde or marcas[0]
            fin = hasta or marcas[-1]
            span = max((fin - inicio).total_seconds(), 0)
            esperadas = int(span // SEGUNDOS_ENTRE_LECTURAS) + 1
            registradas = len(marcas)
            filas.append(
                {
                    "modulo_id": str(modulo["id"]),
                    "modulo": modulo.get("nombre", str(modulo["id"])),
                    "variable": variable,
                    "variable_nombre": _nombre_variable(variable),
                    "primera": marcas[0],
                    "ultima": marcas[-1],
                    "registradas": registradas,
                    "esperadas": esperadas,
                    "faltantes": max(esperadas - registradas, 0),
                    "disponibilidad": _porcentaje(min(registradas, esperadas), esperadas),
                }
            )
    return {
        "filas": filas,
        "totales": {
            "variables": len(filas),
            "registradas": sum(f["registradas"] for f in filas),
            "esperadas": sum(f["esperadas"] for f in filas),
            "faltantes": sum(f["faltantes"] for f in filas),
        },
    }


# ---------------------------------------------------------------------------
#  Endpoints de los cinco reportes
# ---------------------------------------------------------------------------


@enrutador.get(
    "/variables-fuera-de-rango",
    summary="Variables fuera de rango por cultivo, módulo y periodo",
)
def variables_fuera_de_rango(
    modulo_id: str | None = Query(default=None, max_length=64),
    desde: datetime | None = Query(default=None),
    hasta: datetime | None = Query(default=None),
    limite: int = Query(default=LIMITE_LECTURAS, ge=1, le=20000),
    _: UsuarioAutenticado = Depends(requiere_consulta),
    repositorio: RepositorioDatos = Depends(obtener_repositorio),
) -> dict[str, Any]:
    """Cuenta, por módulo y variable, cuántas lecturas quedaron fuera del rango."""
    calculado = _calcular_fuera_de_rango(
        _instantanea(repositorio, modulo_id, desde, hasta, limite)
    )
    return {
        "reporte": "variables_fuera_de_rango",
        "filtros": {"modulo_id": modulo_id, "desde": desde, "hasta": hasta, "limite": limite},
        **calculado,
    }


@enrutador.get(
    "/desviaciones",
    summary="Frecuencia y duración de las desviaciones por variable",
)
def desviaciones(
    modulo_id: str | None = Query(default=None, max_length=64),
    desde: datetime | None = Query(default=None),
    hasta: datetime | None = Query(default=None),
    limite: int = Query(default=LIMITE_LECTURAS, ge=1, le=20000),
    _: UsuarioAutenticado = Depends(requiere_consulta),
    repositorio: RepositorioDatos = Depends(obtener_repositorio),
) -> dict[str, Any]:
    """Episodios de desviación: cuántos hubo, cuándo y cuánto duraron."""
    calculado = _calcular_desviaciones(
        _instantanea(repositorio, modulo_id, desde, hasta, limite)
    )
    return {
        "reporte": "desviaciones",
        "filtros": {"modulo_id": modulo_id, "desde": desde, "hasta": hasta, "limite": limite},
        **calculado,
    }


@enrutador.get(
    "/alertas",
    summary="Alertas activas y atendidas, con el tiempo de respuesta",
)
def reporte_alertas(
    modulo_id: str | None = Query(default=None, max_length=64),
    _: UsuarioAutenticado = Depends(requiere_consulta),
    repositorio: RepositorioDatos = Depends(obtener_repositorio),
) -> dict[str, Any]:
    """Cuenta las alertas por estado y calcula el tiempo medio de atención."""
    alertas = repositorio.listar_alertas(modulo_id=modulo_id, limite=1000)
    return {
        "reporte": "alertas",
        "filtros": {"modulo_id": modulo_id},
        **_calcular_alertas(alertas),
    }


@enrutador.get(
    "/comparacion-modulos",
    summary="Comparación de tendencias y cumplimiento de rangos entre módulos",
)
def comparacion_modulos(
    desde: datetime | None = Query(default=None),
    hasta: datetime | None = Query(default=None),
    limite: int = Query(default=LIMITE_LECTURAS, ge=1, le=20000),
    _: UsuarioAutenticado = Depends(requiere_consulta),
    repositorio: RepositorioDatos = Depends(obtener_repositorio),
) -> dict[str, Any]:
    """Un renglón por módulo: cumplimiento global y promedio de cada variable."""
    calculado = _calcular_comparacion(_instantanea(repositorio, None, desde, hasta, limite))
    return {
        "reporte": "comparacion_modulos",
        "filtros": {"desde": desde, "hasta": hasta, "limite": limite},
        **calculado,
    }


@enrutador.get(
    "/disponibilidad",
    summary="Disponibilidad de los sensores y lecturas faltantes por periodo",
)
def disponibilidad(
    modulo_id: str | None = Query(default=None, max_length=64),
    desde: datetime | None = Query(default=None),
    hasta: datetime | None = Query(default=None),
    limite: int = Query(default=LIMITE_LECTURAS, ge=1, le=20000),
    _: UsuarioAutenticado = Depends(requiere_consulta),
    repositorio: RepositorioDatos = Depends(obtener_repositorio),
) -> dict[str, Any]:
    """Lecturas registradas frente a las esperadas según el intervalo nominal."""
    calculado = _calcular_disponibilidad(
        _instantanea(repositorio, modulo_id, desde, hasta, limite), desde, hasta
    )
    return {
        "reporte": "disponibilidad",
        "filtros": {"modulo_id": modulo_id, "desde": desde, "hasta": hasta, "limite": limite},
        **calculado,
    }


# ---------------------------------------------------------------------------
#  Informe imprimible (PDF del navegador)
# ---------------------------------------------------------------------------


def requiere_consulta_para_informe(
    token: str | None = Query(
        default=None,
        min_length=8,
        max_length=4096,
        description="Token de identidad, para abrir el informe desde el navegador o una vista web.",
    ),
    autorizacion: str | None = Header(default=None, alias="Authorization"),
    repositorio: RepositorioDatos = Depends(obtener_repositorio),
    configuracion: Configuracion = Depends(obtener_configuracion),
) -> UsuarioAutenticado:
    """Autoriza el informe aceptando el token en la cabecera o en la dirección.

    El informe se abre directamente en el navegador —o en la vista web del
    cliente— y esa navegación no puede añadir cabeceras. Por eso esta vista, y
    solo esta, admite el token en la dirección. La verificación es la misma:
    token de Firebase, perfil registrado, cuenta activa y rol de consulta.
    """
    if autorizacion and autorizacion.lower().startswith("bearer "):
        token = autorizacion.split(" ", 1)[1].strip()
    if not token:
        raise ErrorApi(
            401,
            CODIGO_NO_AUTENTICADO,
            "Falta el token de identidad para generar el informe.",
        )
    usuario = resolver_identidad(token, repositorio, configuracion)
    if usuario.rol not in configuracion.roles_consulta:
        raise ErrorApi(
            403,
            CODIGO_SIN_PERMISO,
            "La operación requiere un rol habilitado para consultar el cultivo.",
            {"rol_requerido": sorted(configuracion.roles_consulta), "rol_actual": usuario.rol},
        )
    return usuario


def _tabla(encabezados: Sequence[str], filas: Iterable[Sequence[Any]]) -> str:
    """Arma una tabla HTML con encabezado fijo."""
    cabecera = "".join(f"<th>{c}</th>" for c in encabezados)
    cuerpo = []
    for fila in filas:
        celdas = "".join(f"<td>{'' if c is None else c}</td>" for c in fila)
        cuerpo.append(f"<tr>{celdas}</tr>")
    return f"<table><thead><tr>{cabecera}</tr></thead><tbody>{''.join(cuerpo)}</tbody></table>"


def _minutos(segundos: int | None) -> str:
    if segundos is None:
        return "sin datos de atención"
    if segundos < 60:
        return f"{int(segundos)} s"
    return f"{int(segundos) // 60} min"


@enrutador.get(
    "/informe.html",
    summary="Informe de gestión con los cinco reportes, imprimible en PDF",
    response_class=HTMLResponse,
)
def informe_html(
    modulo_id: str | None = Query(default=None, max_length=64),
    desde: datetime | None = Query(default=None),
    hasta: datetime | None = Query(default=None),
    limite: int = Query(default=LIMITE_LECTURAS, ge=1, le=20000),
    usuario: UsuarioAutenticado = Depends(requiere_consulta_para_informe),
    repositorio: RepositorioDatos = Depends(obtener_repositorio),
) -> HTMLResponse:
    """Devuelve los cinco reportes en un documento listo para imprimir o guardar en PDF.

    El informe lleva el logotipo del sistema, el título, los filtros aplicados, el
    usuario que lo genera y la fecha y hora de emisión, y define un estilo de
    impresión que oculta los controles de pantalla y respeta los saltos de página.
    Los cinco reportes se calculan sobre una sola fotografía del periodo.
    """
    foto = _instantanea(repositorio, modulo_id, desde, hasta, limite)
    r1 = _calcular_fuera_de_rango(foto)
    r2 = _calcular_desviaciones(foto)
    r3 = _calcular_alertas(repositorio.listar_alertas(modulo_id=modulo_id, limite=1000))
    r4 = _calcular_comparacion(foto)
    r5 = _calcular_disponibilidad(foto, desde, hasta)
    emitido = datetime.now(timezone.utc).astimezone()

    estilo = """
    :root { color-scheme: light; }
    * { box-sizing: border-box; }
    body { font-family: "Segoe UI", Arial, sans-serif; font-size: 11px; color: #1f2430; margin: 28px; }
    header { display: flex; align-items: center; gap: 14px; border-bottom: 3px solid #1a5aa0; padding-bottom: 10px; }
    .logo { width: 52px; height: 52px; flex: none; }
    h1 { font-size: 19px; margin: 0; color: #1a5aa0; }
    .subtitulo { font-size: 12px; color: #5a6270; margin-top: 2px; }
    .meta { margin: 10px 0 18px; font-size: 10.5px; color: #5a6270; }
    .meta b { color: #1f2430; }
    h2 { font-size: 13px; color: #1a5aa0; margin: 22px 0 6px; border-bottom: 1px solid #cfd8e6; padding-bottom: 3px; }
    table { width: 100%; border-collapse: collapse; margin-bottom: 8px; }
    th, td { border: 1px solid #b8c4d6; padding: 3px 5px; text-align: left; }
    th { background: #e8eef8; font-weight: 600; }
    tfoot td { background: #f4f7fc; font-weight: 600; }
    .nota { font-size: 10px; color: #6b7280; margin: 2px 0 10px; }
    .acciones { margin: 18px 0; }
    button { font: inherit; padding: 8px 16px; background: #1a5aa0; color: #fff; border: 0; border-radius: 4px; cursor: pointer; }
    @media print {
      body { margin: 12mm; }
      .acciones { display: none; }
      h2 { break-after: avoid; }
      table { break-inside: auto; }
      tr { break-inside: avoid; }
    }
    """

    logo = """
    <svg class="logo" viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg">
      <circle cx="32" cy="32" r="30" fill="#1a5aa0"/>
      <path d="M32 12c7 10 13 16 13 23a13 13 0 1 1-26 0c0-7 6-13 13-23z" fill="#c9e6d4"/>
      <path d="M25 36a7 7 0 0 0 7 7" stroke="#1a5aa0" stroke-width="2.5" fill="none" stroke-linecap="round"/>
    </svg>
    """

    filtros = (
        f"módulo: <b>{modulo_id or 'todos'}</b> · "
        f"desde: <b>{desde.isoformat(timespec='minutes') if desde else 'sin límite'}</b> · "
        f"hasta: <b>{hasta.isoformat(timespec='minutes') if hasta else 'sin límite'}</b> · "
        f"lecturas consideradas: <b>hasta {limite} por módulo</b>"
    )
    meta = (
        f"Emitido por <b>{usuario.correo or usuario.uid}</b> (rol: {usuario.rol}) · "
        f"<b>{emitido.strftime('%d/%m/%Y %H:%M')}</b> · {filtros}"
    )

    secciones = [
        "<h2>1 · Variables fuera de rango por cultivo, módulo y periodo</h2>",
        _tabla(
            ["Módulo", "Variable", "Rango", "Lecturas", "Sin rango", "Fuera", "Debajo", "Encima", "Cumplimiento %"],
            [
                [
                    f["modulo"], f["variable_nombre"],
                    f"{f['rango_minimo']} – {f['rango_maximo']}" if f["rango_minimo"] is not None else "sin rango",
                    f["lecturas"], f["sin_rango"], f["fuera_de_rango"], f["por_debajo"],
                    f["por_encima"], f["cumplimiento"],
                ]
                for f in r1["filas"]
            ],
        )
        + f"<p class='nota'>Totales: {r1['totales']['lecturas']} lecturas · "
          f"{r1['totales']['sin_rango']} sin rango definido (no se evalúan) · "
          f"{r1['totales']['fuera_de_rango']} fuera de rango · "
          f"{r1['totales']['modulos']} módulo(s).</p>",

        "<h2>2 · Frecuencia y duración de las desviaciones</h2>",
        _tabla(
            ["Módulo", "Variable", "Episodios", "Lecturas desviadas", "Duración total", "Duración media"],
            [
                [
                    f["modulo"], f["variable_nombre"], f["episodios"], f["lecturas_desviadas"],
                    f"{f['duracion_total_segundos'] // 60} min", f"{f['duracion_media_segundos'] // 60} min",
                ]
                for f in r2["filas"]
            ],
        )
        + f"<p class='nota'>Total de episodios: {r2['totales']['episodios']} · "
          f"duración acumulada: {r2['totales']['duracion_total_segundos'] // 60} min.</p>",

        "<h2>3 · Alertas activas, atendidas y tiempo de respuesta</h2>",
        _tabla(
            ["Concepto", "Valor"],
            [
                ["Alertas registradas", r3["resumen"]["total"]],
                ["Activas", r3["resumen"]["activas"]],
                ["Atendidas", r3["resumen"]["atendidas"]],
                ["Tiempo medio de respuesta", _minutos(r3["resumen"]["tiempo_medio_respuesta_segundos"])],
                ["Tiempo máximo de respuesta", _minutos(r3["resumen"]["tiempo_maximo_respuesta_segundos"])],
            ],
        ),

        "<h2>4 · Comparación de tendencias y cumplimiento entre módulos</h2>",
        _tabla(
            ["Módulo", "Lecturas", "Sin rango", "Fuera de rango", "Cumplimiento %", "Promedios por variable"],
            [
                [
                    f["modulo"], f["lecturas"], f["sin_rango"], f["fuera_de_rango"],
                    f["cumplimiento"],
                    ", ".join(f"{k} {v}" for k, v in f["promedios"].items()) or "—",
                ]
                for f in r4["filas"]
            ],
        )
        + f"<p class='nota'>Cumplimiento global: {r4['totales']['cumplimiento_global']} %.</p>",

        "<h2>5 · Disponibilidad de los sensores y lecturas faltantes</h2>",
        _tabla(
            ["Módulo", "Variable", "Registradas", "Esperadas", "Faltantes", "Disponibilidad %"],
            [
                [
                    f["modulo"], f["variable_nombre"], f["registradas"], f["esperadas"],
                    f["faltantes"], f["disponibilidad"],
                ]
                for f in r5["filas"]
            ],
        )
        + f"<p class='nota'>Intervalo nominal de medición: {SEGUNDOS_ENTRE_LECTURAS // 60} minutos · "
          f"lecturas esperadas según el periodo consultado.</p>",
    ]

    documento = f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>SI.G.VA.C.H. · Informe de gestión</title>
<style>{estilo}</style>
</head>
<body>
<header>
  {logo}
  <div>
    <h1>SI.G.VA.C.H. · Informe de gestión del cultivo</h1>
    <div class="subtitulo">Sistema de Gestión de Variables para Cultivos Hidropónicos</div>
  </div>
</header>
<p class="meta">{meta}</p>
<div class="acciones"><button onclick="window.print()">Imprimir o guardar en PDF</button></div>
{''.join(secciones)}
<p class="nota">Documento generado por el servicio de SIGVACH. Los valores provienen de las lecturas
almacenadas y de los rangos de referencia vigentes del perfil de cultivo de cada módulo.</p>
</body>
</html>"""

    marca = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    return HTMLResponse(
        content=documento,
        headers={"Content-Disposition": f'inline; filename="sigvach-informe-{marca}.html"'},
    )
