"""Pruebas del contrato de lecturas: recepción, evaluación, alertas y consulta."""

from .conftest import CLAVE_DISPOSITIVO, UID_OPERADOR, cabecera, cabecera_dispositivo


def _lectura(entorno, valor: float, variable: str = "ph") -> dict:
    return {"modulo_id": entorno.modulo_id, "variable": variable, "valor": valor}


# ---------------------------------------------------------------------------
# Recepción desde el módulo de adquisición
# ---------------------------------------------------------------------------


def test_lectura_valida_se_almacena_con_su_estado(cliente_publico, entorno):
    respuesta = cliente_publico.post(
        "/api/v1/lecturas", json=_lectura(entorno, 6.1), headers=cabecera_dispositivo()
    )
    assert respuesta.status_code == 201
    cuerpo = respuesta.json()
    assert cuerpo["variable"] == "ph"
    assert cuerpo["estado_rango"] == "dentro"
    assert cuerpo["origen"] == "automatico"
    # La unidad se hereda del catálogo, no se toma del cliente.
    assert cuerpo["unidad"] == ""
    assert cuerpo["id"]


def test_sin_clave_de_dispositivo_se_responde_401(cliente_publico, entorno):
    respuesta = cliente_publico.post("/api/v1/lecturas", json=_lectura(entorno, 6.1))
    assert respuesta.status_code == 401
    assert respuesta.json()["codigo"] == "no_autenticado"
    assert entorno.repositorio.listar_lecturas() == []


def test_con_clave_de_dispositivo_invalida_se_responde_401(cliente_publico, entorno):
    respuesta = cliente_publico.post(
        "/api/v1/lecturas",
        json=_lectura(entorno, 6.1),
        headers=cabecera_dispositivo("clave-equivocada"),
    )
    assert respuesta.status_code == 401
    assert entorno.repositorio.listar_lecturas() == []


def test_lectura_a_un_modulo_inexistente_se_responde_404(cliente_publico):
    respuesta = cliente_publico.post(
        "/api/v1/lecturas",
        json={"modulo_id": "M-inexistente", "variable": "ph", "valor": 6.1},
        headers=cabecera_dispositivo(),
    )
    assert respuesta.status_code == 404
    assert respuesta.json()["codigo"] == "no_encontrado"


def test_lectura_a_un_modulo_inactivo_se_responde_409(cliente_publico, entorno):
    respuesta = cliente_publico.post(
        "/api/v1/lecturas",
        json={"modulo_id": entorno.modulo_inactivo_id, "variable": "ph", "valor": 6.1},
        headers=cabecera_dispositivo(),
    )
    assert respuesta.status_code == 409
    assert respuesta.json()["codigo"] == "conflicto"


# ---------------------------------------------------------------------------
# Evaluación contra el rango y generación de alertas
# ---------------------------------------------------------------------------


def test_lectura_fuera_de_rango_genera_una_alerta(cliente_publico, cliente_operador, entorno):
    respuesta = cliente_publico.post(
        "/api/v1/lecturas", json=_lectura(entorno, 7.4), headers=cabecera_dispositivo()
    )
    assert respuesta.status_code == 201
    lectura = respuesta.json()
    assert lectura["estado_rango"] == "alto"

    alertas = cliente_operador.get("/api/v1/alertas", params={"estado": "activa"}).json()
    assert len(alertas) == 1
    assert alertas[0]["lectura_id"] == lectura["id"]
    assert alertas[0]["rango_maximo"] == 6.5


def test_lectura_dentro_de_rango_no_genera_alerta(cliente_publico, cliente_operador, entorno):
    cliente_publico.post(
        "/api/v1/lecturas", json=_lectura(entorno, 6.0), headers=cabecera_dispositivo()
    )
    assert cliente_operador.get("/api/v1/alertas").json() == []


def test_variable_sin_rango_configurado_no_genera_alerta(cliente_publico, entorno):
    respuesta = cliente_publico.post(
        "/api/v1/lecturas",
        json=_lectura(entorno, 72.0, variable="humedad"),
        headers=cabecera_dispositivo(),
    )
    assert respuesta.status_code == 201
    assert respuesta.json()["estado_rango"] == "sin_rango"
    assert entorno.repositorio.listar_alertas() == []


def test_cada_lectura_fuera_de_rango_produce_exactamente_una_alerta(cliente_publico, entorno):
    for valor in (7.4, 7.9):
        cliente_publico.post(
            "/api/v1/lecturas", json=_lectura(entorno, valor), headers=cabecera_dispositivo()
        )
    assert len(entorno.repositorio.listar_alertas()) == 2


# ---------------------------------------------------------------------------
# Registro manual y consulta
# ---------------------------------------------------------------------------


def test_registro_manual_queda_con_origen_manual(cliente_operador, entorno):
    respuesta = cliente_operador.post(
        "/api/v1/lecturas/manual",
        json={
            "modulo_id": entorno.modulo_id,
            "variable": "ph",
            "valor": 6.2,
            "observacion": "medición con kit colorimétrico",
        },
    )
    assert respuesta.status_code == 201
    assert respuesta.json()["origen"] == "manual"


# ---------------------------------------------------------------------------
# Trazabilidad de quién registró la lectura (RNF-08)
# ---------------------------------------------------------------------------


def test_la_lectura_manual_conserva_al_usuario_que_la_registro(cliente_operador, entorno):
    respuesta = cliente_operador.post(
        "/api/v1/lecturas/manual",
        json=_lectura(entorno, 6.3),
    )
    assert respuesta.status_code == 201
    # El autor lo resuelve el servidor a partir de la sesión, no el cliente.
    assert respuesta.json()["registrado_por"] == UID_OPERADOR


def test_la_lectura_del_dispositivo_no_se_atribuye_a_un_usuario(cliente_publico, entorno):
    respuesta = cliente_publico.post(
        "/api/v1/lecturas", json=_lectura(entorno, 6.1), headers=cabecera_dispositivo()
    )
    assert respuesta.status_code == 201
    # Queda identificada por su módulo y su origen automático, sin usuario.
    assert respuesta.json()["registrado_por"] is None
    assert respuesta.json()["origen"] == "automatico"


def test_el_cliente_no_puede_declarar_quien_registro_la_lectura(cliente_publico, entorno):
    cuerpo = _lectura(entorno, 6.1)
    cuerpo["registrado_por"] = "u-otro"
    respuesta = cliente_publico.post(
        "/api/v1/lecturas", json=cuerpo, headers=cabecera_dispositivo()
    )
    # El contrato rechaza los campos no previstos: la atribución no se falsifica.
    assert respuesta.status_code == 422


def test_consulta_filtrada_por_variable(cliente_publico, cliente_operador, entorno):
    cliente_publico.post(
        "/api/v1/lecturas", json=_lectura(entorno, 6.0), headers=cabecera_dispositivo()
    )
    cliente_publico.post(
        "/api/v1/lecturas",
        json=_lectura(entorno, 70.0, variable="humedad"),
        headers=cabecera_dispositivo(),
    )
    respuesta = cliente_operador.get("/api/v1/lecturas", params={"variable": "humedad"})
    assert respuesta.status_code == 200
    lecturas = respuesta.json()
    assert len(lecturas) == 1
    assert lecturas[0]["variable"] == "humedad"


def test_consulta_con_variable_inexistente_se_responde_422(cliente_operador):
    respuesta = cliente_operador.get("/api/v1/lecturas", params={"variable": "oxigeno"})
    assert respuesta.status_code == 422
    assert "variables_admitidas" in respuesta.json()["detalle"]


def test_resumen_de_la_serie_consultada(cliente_publico, cliente_operador, entorno):
    for valor in (6.0, 6.6, 5.4):
        cliente_publico.post(
            "/api/v1/lecturas", json=_lectura(entorno, valor), headers=cabecera_dispositivo()
        )
    resumen = cliente_operador.get("/api/v1/lecturas/resumen").json()
    assert len(resumen) == 1
    assert resumen[0]["variable"] == "ph"
    assert resumen[0]["cantidad"] == 3
    assert resumen[0]["promedio"] == 6.0
    assert resumen[0]["maximo"] == 6.6
    assert resumen[0]["minimo"] == 5.4


# ---------------------------------------------------------------------------
# Exportación
# ---------------------------------------------------------------------------


def test_exportacion_csv_contiene_las_lecturas_consultadas(cliente_publico, cliente_con_token, entorno):
    """La descarga se abre navegando, así que el token viaja también en la dirección.

    Por eso la prueba usa el camino real de verificación (`cliente_con_token`)
    en lugar del doble de identidad: es la misma autorización que el informe
    imprimible, aplicada a la exportación.
    """
    cliente_publico.post(
        "/api/v1/lecturas", json=_lectura(entorno, 6.0), headers=cabecera_dispositivo()
    )
    respuesta = cliente_con_token.get(
        "/api/v1/exportaciones/lecturas.csv", headers=cabecera("operador")
    )
    assert respuesta.status_code == 200
    assert "text/csv" in respuesta.headers["content-type"]
    assert "attachment" in respuesta.headers["content-disposition"]
    contenido = respuesta.text
    assert "id,modulo_id,variable,valor,unidad,origen,timestamp" in contenido
    assert entorno.modulo_id in contenido


def test_exportacion_csv_acepta_el_token_en_la_direccion(cliente_publico, cliente_con_token, entorno):
    """Abrir la descarga desde la aplicación no permite enviar cabeceras."""
    cliente_publico.post(
        "/api/v1/lecturas", json=_lectura(entorno, 6.0), headers=cabecera_dispositivo()
    )
    respuesta = cliente_con_token.get(
        "/api/v1/exportaciones/lecturas.csv", params={"token": "token-operador"}
    )
    assert respuesta.status_code == 200
    assert "text/csv" in respuesta.headers["content-type"]


def test_exportacion_csv_sin_token_no_autoriza(cliente_publico):
    """Sin identidad no hay descarga, aunque el token falte en la dirección."""
    respuesta = cliente_publico.get("/api/v1/exportaciones/lecturas.csv")
    assert respuesta.status_code == 401


# ---------------------------------------------------------------------------
# Anulación (no hay borrado de lecturas: RNF-08)
# ---------------------------------------------------------------------------


MOTIVO = "Medición repetida: el instrumento portátil estaba descalibrado."


def test_anular_lectura_requiere_rol_de_administracion(cliente_publico, cliente_operador, cliente_administrador, entorno):
    creada = cliente_publico.post(
        "/api/v1/lecturas", json=_lectura(entorno, 6.0), headers=cabecera_dispositivo()
    ).json()

    # El operador no puede anular: la operación es de administración.
    assert cliente_operador.post(
        f"/api/v1/lecturas/{creada['id']}/anulacion", json={"motivo": MOTIVO}
    ).status_code == 403

    # El motivo es obligatorio y tiene que ser informativo.
    assert cliente_administrador.post(
        f"/api/v1/lecturas/{creada['id']}/anulacion", json={"motivo": "corto"}
    ).status_code == 422
    assert cliente_administrador.post(
        f"/api/v1/lecturas/{creada['id']}/anulacion", json={}
    ).status_code == 422


def test_anular_una_lectura_la_marca_y_no_la_borra(cliente_publico, cliente_administrador, entorno):
    creada = cliente_publico.post(
        "/api/v1/lecturas", json=_lectura(entorno, 6.0), headers=cabecera_dispositivo()
    ).json()

    respuesta = cliente_administrador.post(
        f"/api/v1/lecturas/{creada['id']}/anulacion", json={"motivo": MOTIVO}
    )
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["anulada"] is True
    assert cuerpo["motivo_anulacion"] == MOTIVO
    assert cuerpo["anulada_por"]
    assert cuerpo["anulada_en"]

    # El dato no se pierde: la lectura sigue existiendo y se puede consultar.
    consulta = cliente_administrador.get(f"/api/v1/lecturas/{creada['id']}")
    assert consulta.status_code == 200
    assert consulta.json()["anulada"] is True

    # Pero deja de contarse en las consultas del panel.
    listado = cliente_administrador.get("/api/v1/lecturas?limite=100").json()
    assert all(lectura["id"] != creada["id"] for lectura in listado)


def test_anular_dos_veces_es_un_conflicto(cliente_publico, cliente_administrador, entorno):
    creada = cliente_publico.post(
        "/api/v1/lecturas", json=_lectura(entorno, 6.0), headers=cabecera_dispositivo()
    ).json()

    assert cliente_administrador.post(
        f"/api/v1/lecturas/{creada['id']}/anulacion", json={"motivo": MOTIVO}
    ).status_code == 200
    repetida = cliente_administrador.post(
        f"/api/v1/lecturas/{creada['id']}/anulacion", json={"motivo": MOTIVO}
    )
    assert repetida.status_code == 409


def test_no_hay_ruta_para_borrar_lecturas(cliente_administrador, entorno):
    """El borrado físico no existe: la ruta que lo hacía ya no está en el contrato."""
    respuesta = cliente_administrador.delete("/api/v1/lecturas/lectura-cualquiera")
    assert respuesta.status_code == 405


def test_no_se_puede_eliminar_un_modulo_con_lecturas(cliente_publico, cliente_administrador, entorno):
    cliente_publico.post(
        "/api/v1/lecturas", json=_lectura(entorno, 6.0), headers=cabecera_dispositivo()
    )
    respuesta = cliente_administrador.delete(f"/api/v1/modulos/{entorno.modulo_id}")
    assert respuesta.status_code == 409
    assert "desactívelo" in respuesta.json()["mensaje"]
