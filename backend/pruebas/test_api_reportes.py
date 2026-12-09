"""Pruebas de los reportes para la decisión.

Se comprueba la lógica de agregación —conteos, cumplimiento, episodios de
desviación, disponibilidad— y el informe imprimible, con las mismas identidades
y el mismo repositorio en memoria que el resto de la suite.
"""

from datetime import datetime, timedelta, timezone

import pytest

from .conftest import UID_INVITADO, cabecera, cabecera_dispositivo

BASE = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)
RUTA = "/api/v1/reportes"


def _insertar(entorno, valor, variable="ph", minutos=0):
    """Inserta una lectura con marca de tiempo controlada."""
    return entorno.repositorio.crear_lectura(
        {
            "modulo_id": entorno.modulo_id,
            "variable": variable,
            "valor": valor,
            "unidad": "pH",
            "origen": "automatico",
            "timestamp": BASE + timedelta(minutes=minutos),
        }
    )


def _alerta(entorno, estado, minutos=0, atendida_en=None):
    return entorno.repositorio.crear_alerta(
        {
            "modulo_id": entorno.modulo_id,
            "variable": "ph",
            "valor": 7.4,
            "rango_minimo": 5.5,
            "rango_maximo": 6.5,
            "desviacion": "alto",
            "estado": estado,
            "timestamp": BASE + timedelta(minutes=minutos),
            "atendida_en": atendida_en,
        }
    )


# --- Reporte 1 · variables fuera de rango ----------------------------------


def test_variables_fuera_de_rango_cuenta_y_porcentaje(entorno, cliente_operador):
    _insertar(entorno, 6.0, minutos=0)   # dentro
    _insertar(entorno, 6.4, minutos=5)   # dentro
    _insertar(entorno, 7.0, minutos=10)  # por encima
    _insertar(entorno, 5.0, minutos=15)  # por debajo

    respuesta = cliente_operador.get(f"{RUTA}/variables-fuera-de-rango")
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["reporte"] == "variables_fuera_de_rango"
    assert len(cuerpo["filas"]) == 1
    fila = cuerpo["filas"][0]
    assert fila["variable"] == "ph"
    assert fila["rango_minimo"] == 5.5 and fila["rango_maximo"] == 6.5
    assert fila["lecturas"] == 4
    assert fila["evaluadas"] == 4
    assert fila["fuera_de_rango"] == 2
    assert fila["por_encima"] == 1
    assert fila["por_debajo"] == 1
    assert fila["cumplimiento"] == 50.0
    assert cuerpo["totales"]["fuera_de_rango"] == 2
    assert cuerpo["totales"]["modulos"] == 1


def test_variable_sin_rango_no_se_cuenta_como_cumplida(entorno, cliente_operador):
    _insertar(entorno, 6.0)                     # pH: dentro
    _insertar(entorno, 700, variable="tds")     # TDS: sin rango definido

    cuerpo = cliente_operador.get(f"{RUTA}/variables-fuera-de-rango").json()
    filas = {f["variable"]: f for f in cuerpo["filas"]}
    assert filas["ph"]["cumplimiento"] == 100.0
    assert filas["tds"]["sin_rango"] == 1
    assert filas["tds"]["evaluadas"] == 0
    assert filas["tds"]["cumplimiento"] == 0.0
    assert cuerpo["totales"]["sin_rango"] == 1


def test_variables_fuera_de_rango_filtra_por_modulo(entorno, cliente_operador):
    _insertar(entorno, 6.0)

    cuerpo = cliente_operador.get(
        f"{RUTA}/variables-fuera-de-rango", params={"modulo_id": entorno.modulo_inactivo_id}
    ).json()
    assert cuerpo["filas"] == []
    assert cuerpo["totales"]["lecturas"] == 0


def test_variables_fuera_de_rango_filtra_por_periodo(entorno, cliente_operador):
    _insertar(entorno, 7.0, minutos=0)
    _insertar(entorno, 6.0, minutos=60)

    cuerpo = cliente_operador.get(
        f"{RUTA}/variables-fuera-de-rango",
        params={"desde": (BASE + timedelta(minutes=30)).isoformat()},
    ).json()
    assert cuerpo["filas"][0]["lecturas"] == 1
    assert cuerpo["filas"][0]["fuera_de_rango"] == 0


# --- Reporte 2 · desviaciones ----------------------------------------------


def test_desviaciones_agrupa_episodios_contiguos(entorno, cliente_operador):
    _insertar(entorno, 6.0, minutos=0)    # dentro
    _insertar(entorno, 7.0, minutos=5)    # episodio 1
    _insertar(entorno, 7.1, minutos=10)   # episodio 1 (contiguo)
    _insertar(entorno, 6.0, minutos=15)   # vuelve al rango
    _insertar(entorno, 5.0, minutos=180)  # episodio 2 (lejos)
    _insertar(entorno, 5.1, minutos=185)  # episodio 2 (contiguo)

    cuerpo = cliente_operador.get(f"{RUTA}/desviaciones").json()
    fila = cuerpo["filas"][0]
    assert fila["variable"] == "ph"
    assert fila["episodios"] == 2
    assert fila["lecturas_desviadas"] == 4
    assert fila["duracion_maxima_segundos"] == 300
    assert fila["duracion_total_segundos"] == 600
    assert fila["duracion_media_segundos"] == 300
    assert cuerpo["totales"]["episodios"] == 2


def test_desviaciones_sin_desviaciones_devuelve_vacio(entorno, cliente_operador):
    _insertar(entorno, 6.0)
    _insertar(entorno, 6.2, minutos=5)

    cuerpo = cliente_operador.get(f"{RUTA}/desviaciones").json()
    assert cuerpo["filas"] == []
    assert cuerpo["totales"]["episodios"] == 0


# --- Reporte 3 · alertas ----------------------------------------------------


def test_reporte_alertas_cuenta_estados_y_tiempo_de_respuesta(entorno, cliente_operador):
    _alerta(entorno, "activa", minutos=0)
    _alerta(entorno, "atendida", minutos=10, atendida_en=BASE + timedelta(minutes=40))
    _alerta(entorno, "atendida", minutos=20, atendida_en=BASE + timedelta(minutes=80))

    cuerpo = cliente_operador.get(f"{RUTA}/alertas").json()
    assert cuerpo["resumen"]["total"] == 3
    assert cuerpo["resumen"]["activas"] == 1
    assert cuerpo["resumen"]["atendidas"] == 2
    assert cuerpo["resumen"]["tiempo_medio_respuesta_segundos"] == 2700
    assert cuerpo["resumen"]["tiempo_maximo_respuesta_segundos"] == 3600
    assert len(cuerpo["activas"]) == 1
    assert cuerpo["activas"][0]["desviacion"] == "alto"


# --- Reporte 4 · comparación entre módulos ---------------------------------


def test_comparacion_modulos_solo_incluye_modulos_activos(entorno, cliente_operador):
    _insertar(entorno, 6.0, minutos=0)
    _insertar(entorno, 7.0, minutos=5)

    cuerpo = cliente_operador.get(f"{RUTA}/comparacion-modulos").json()
    assert len(cuerpo["filas"]) == 1
    fila = cuerpo["filas"][0]
    assert fila["modulo_id"] == entorno.modulo_id
    assert fila["lecturas"] == 2
    assert fila["fuera_de_rango"] == 1
    assert fila["cumplimiento"] == 50.0
    assert fila["promedios"]["ph"] == 6.5
    assert cuerpo["totales"]["cumplimiento_global"] == 50.0


# --- Reporte 5 · disponibilidad --------------------------------------------


def test_disponibilidad_compara_registradas_con_esperadas(entorno, cliente_operador):
    for indice in range(6):
        _insertar(entorno, 6.0, minutos=indice * 5)

    cuerpo = cliente_operador.get(f"{RUTA}/disponibilidad").json()
    fila = cuerpo["filas"][0]
    assert fila["registradas"] == 6
    assert fila["esperadas"] == 6
    assert fila["faltantes"] == 0
    assert fila["disponibilidad"] == 100.0


def test_disponibilidad_detecta_lecturas_faltantes(entorno, cliente_operador):
    # 25 minutos de periodo con solo 3 lecturas: faltan 3 de las 6 esperadas.
    _insertar(entorno, 6.0, minutos=0)
    _insertar(entorno, 6.0, minutos=10)
    _insertar(entorno, 6.0, minutos=25)

    cuerpo = cliente_operador.get(f"{RUTA}/disponibilidad").json()
    fila = cuerpo["filas"][0]
    assert fila["esperadas"] == 6
    assert fila["registradas"] == 3
    assert fila["faltantes"] == 3
    assert fila["disponibilidad"] == 50.0


# --- Informe imprimible -----------------------------------------------------


def test_informe_incluye_logotipo_titulo_usuario_y_fecha(entorno, cliente_con_token):
    _insertar(entorno, 6.0)
    _insertar(entorno, 7.4, minutos=5)

    respuesta = cliente_con_token.get(
        f"{RUTA}/informe.html", headers=cabecera("operador")
    )
    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"].startswith("text/html")
    documento = respuesta.text
    assert "<svg class=\"logo\"" in documento            # logotipo
    assert "Informe de gestión del cultivo" in documento  # título
    assert "operador@sigvach.com" in documento            # usuario generador
    assert "Emitido por" in documento                     # fecha y hora de emisión
    assert "window.print()" in documento                  # exportación a PDF
    for titulo in (
        "Variables fuera de rango",
        "Frecuencia y duración de las desviaciones",
        "Alertas activas, atendidas y tiempo de respuesta",
        "Comparación de tendencias",
        "Disponibilidad de los sensores",
    ):
        assert titulo in documento
    assert "Módulo 1" in documento


def test_informe_refleja_los_filtros_aplicados(entorno, cliente_con_token):
    respuesta = cliente_con_token.get(
        f"{RUTA}/informe.html",
        headers=cabecera("operador"),
        params={"modulo_id": entorno.modulo_id, "desde": BASE.isoformat()},
    )
    documento = respuesta.text
    assert entorno.modulo_id in documento
    assert "2026-12-01T08:00" in documento


# --- Autorización -----------------------------------------------------------


@pytest.mark.parametrize(
    "ruta",
    [
        "/variables-fuera-de-rango",
        "/desviaciones",
        "/alertas",
        "/comparacion-modulos",
        "/disponibilidad",
        "/informe.html",
    ],
)
def test_reportes_exigen_identidad(ruta, cliente_publico):
    assert cliente_publico.get(f"{RUTA}{ruta}").status_code == 401


@pytest.mark.parametrize(
    "ruta",
    [
        "/variables-fuera-de-rango",
        "/desviaciones",
        "/alertas",
        "/comparacion-modulos",
        "/disponibilidad",
        "/informe.html",
    ],
)
def test_reportes_permiten_consulta_al_invitado(ruta, cliente_con_token):
    respuesta = cliente_con_token.get(f"{RUTA}{ruta}", headers=cabecera("invitado"))
    assert respuesta.status_code == 200, f"{ruta} debería ser de consulta"


def test_reporte_de_alertas_acepta_lectura_del_modulo(entorno, cliente_operador):
    """El módulo publica por la API y el reporte lo ve sin intervención."""
    for valor in (6.0, 7.4):
        respuesta = cliente_operador.post(
            "/api/v1/lecturas",
            json={"modulo_id": entorno.modulo_id, "variable": "ph", "valor": valor},
            headers=cabecera_dispositivo(),
        )
        assert respuesta.status_code == 201

    cuerpo = cliente_operador.get(f"{RUTA}/variables-fuera-de-rango").json()
    assert cuerpo["filas"][0]["lecturas"] == 2
    assert cuerpo["filas"][0]["fuera_de_rango"] == 1


def test_uid_del_invitado_aparece_en_el_informe(entorno, cliente_con_token):
    documento = cliente_con_token.get(
        f"{RUTA}/informe.html", headers=cabecera("invitado")
    ).text
    assert UID_INVITADO not in documento  # se muestra el correo, no el uid interno
    assert "invitado@sigvach.com" in documento


def test_informe_acepta_el_token_en_la_direccion(entorno, cliente_con_token):
    """La vista imprimible se abre desde el navegador, que no envía cabeceras."""
    respuesta = cliente_con_token.get(
        f"{RUTA}/informe.html", params={"token": "token-invitado"}
    )
    assert respuesta.status_code == 200
    assert "invitado@sigvach.com" in respuesta.text


def test_informe_rechaza_un_token_invalido_en_la_direccion(entorno, cliente_con_token):
    respuesta = cliente_con_token.get(
        f"{RUTA}/informe.html", params={"token": "token-que-no-existe"}
    )
    assert respuesta.status_code == 401


def test_solo_el_informe_admite_el_token_en_la_direccion(entorno, cliente_publico):
    """Los reportes de datos exigen la cabecera: el token en la dirección no basta."""
    respuesta = cliente_publico.get(
        f"{RUTA}/variables-fuera-de-rango", params={"token": "token-invitado"}
    )
    assert respuesta.status_code == 401


# --- Consumo de la base -----------------------------------------------------


def test_el_informe_usa_una_sola_fotografia(entorno, cliente_con_token, monkeypatch):
    """El informe no debe repetir la consulta: los cinco reportes salen de una foto.

    La memoria intermedia de consultas vence a los diez segundos y el informe
    tarda más, así que sin esta propiedad cada uno de los cinco reportes volvería
    a la base y multiplicaría por cinco el consumo de la capa gratuita.
    """
    from app.rutas import reportes

    llamadas: list[int] = []
    original = reportes._instantanea

    def contar(*args, **kwargs):
        llamadas.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(reportes, "_instantanea", contar)
    respuesta = cliente_con_token.get(f"{RUTA}/informe.html", headers=cabecera("operador"))
    assert respuesta.status_code == 200
    assert len(llamadas) == 1


def test_cada_reporte_de_datos_usa_una_sola_fotografia(entorno, cliente_operador, monkeypatch):
    from app.rutas import reportes

    llamadas: list[int] = []
    original = reportes._instantanea

    def contar(*args, **kwargs):
        llamadas.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(reportes, "_instantanea", contar)
    for ruta in (
        "/variables-fuera-de-rango",
        "/desviaciones",
        "/comparacion-modulos",
        "/disponibilidad",
    ):
        assert cliente_operador.get(f"{RUTA}{ruta}").status_code == 200
    assert len(llamadas) == 4  # una por reporte, ni una más
