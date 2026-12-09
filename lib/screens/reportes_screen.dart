import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';
import 'package:url_launcher/url_launcher.dart';

import '../repositories/api/reportes_api_repository.dart';
import '../services/api_cliente.dart';
import '../services/api_errores.dart';
import '../widgets/vista_con_estados.dart';

/// Resultado de los cinco reportes, tal como los entrega el servicio.
class ReportesDelSistema {
  const ReportesDelSistema({
    required this.fueraDeRango,
    required this.desviaciones,
    required this.alertas,
    required this.comparacion,
    required this.disponibilidad,
  });

  final Map<String, dynamic> fueraDeRango;
  final Map<String, dynamic> desviaciones;
  final Map<String, dynamic> alertas;
  final Map<String, dynamic> comparacion;
  final Map<String, dynamic> disponibilidad;
}

/// Reportes para la decisión.
///
/// Presenta los cinco reportes que el servicio calcula: variables fuera de
/// rango, frecuencia y duración de las desviaciones, alertas y tiempo de
/// respuesta, comparación entre módulos y disponibilidad de los sensores.
///
/// El cálculo **no** se hace acá: la pantalla solo muestra lo que el servicio
/// devuelve ya agregado. Así la aplicación móvil, la web y el informe impreso
/// muestran siempre el mismo número.
class ReportesScreen extends StatefulWidget {
  const ReportesScreen({super.key, this.moduloId});

  /// Si se indica, los reportes se limitan a ese módulo de cultivo.
  final String? moduloId;

  @override
  State<ReportesScreen> createState() => _ReportesScreenState();
}

class _ReportesScreenState extends State<ReportesScreen> {
  late final ReportesApiRepository _repositorio;

  EstadoVista _estado = EstadoVista.cargando;
  ReportesDelSistema? _datos;
  String? _mensajeError;
  bool _errorDeConexion = false;

  @override
  void initState() {
    super.initState();
    _repositorio = ReportesApiRepository(context.read<ApiCliente>());
    _cargar();
  }

  Future<void> _cargar() async {
    setState(() {
      _estado = EstadoVista.cargando;
      _mensajeError = null;
      _errorDeConexion = false;
    });

    try {
      final List<Map<String, dynamic>> respuestas = await Future.wait(
        <Future<Map<String, dynamic>>>[
          _repositorio.variablesFueraDeRango(moduloId: widget.moduloId),
          _repositorio.desviaciones(moduloId: widget.moduloId),
          _repositorio.alertas(moduloId: widget.moduloId),
          _repositorio.comparacionModulos(),
          _repositorio.disponibilidad(moduloId: widget.moduloId),
        ],
      );

      if (!mounted) return;
      final ReportesDelSistema datos = ReportesDelSistema(
        fueraDeRango: respuestas[0],
        desviaciones: respuestas[1],
        alertas: respuestas[2],
        comparacion: respuestas[3],
        disponibilidad: respuestas[4],
      );
      setState(() {
        _datos = datos;
        _estado = EstadoVista.conDatos;
      });
    } on ErrorConexion catch (error) {
      if (!mounted) return;
      setState(() {
        _estado = EstadoVista.error;
        _errorDeConexion = true;
        _mensajeError = error.mensaje;
      });
    } on ErrorApi catch (error) {
      if (!mounted) return;
      setState(() {
        _estado = EstadoVista.error;
        _mensajeError = error.mensaje;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFFF2F3F5),
      appBar: AppBar(
        backgroundColor: const Color(0xFF39B54A),
        foregroundColor: Colors.white,
        elevation: 0,
        title: const Text(
          'Reportes',
          style: TextStyle(fontWeight: FontWeight.bold),
        ),
        actions: <Widget>[
          IconButton(
            icon: const Icon(Icons.refresh),
            tooltip: 'Actualizar',
            onPressed: _cargar,
          ),
          // Mismo margen que la pantalla de inicio: en la web el borde del
          // navegador queda muy cerca y el ícono parece cortado.
          const SizedBox(width: 48),
        ],
      ),
      body: VistaConEstados<ReportesDelSistema>(
        estado: _estado,
        datos: _datos,
        mensajeError: _mensajeError,
        errorDeConexion: _errorDeConexion,
        alReintentar: _cargar,
        tituloVacio: 'Todavía no hay datos para reportar',
        mensajeVacio: 'Los reportes se arman con las lecturas registradas. '
            'Cuando el módulo publique mediciones vas a ver los totales acá.',
        alMostrarDatos: (BuildContext contexto, ReportesDelSistema datos) {
          return RefreshIndicator(
            onRefresh: _cargar,
            child: ListView(
              padding: const EdgeInsets.fromLTRB(12, 12, 12, 24),
              children: <Widget>[
                _avisoDeCalculo(),
                _reporteFueraDeRango(datos.fueraDeRango),
                _reporteDesviaciones(datos.desviaciones),
                _reporteAlertas(datos.alertas),
                _reporteComparacion(datos.comparacion),
                _reporteDisponibilidad(datos.disponibilidad),
                _informeImprimible(),
              ],
            ),
          );
        },
      ),
    );
  }

  // --- Secciones -----------------------------------------------------------

  Widget _avisoDeCalculo() {
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: const Color(0xFFE8F2E9),
        borderRadius: BorderRadius.circular(8),
      ),
      child: const Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Icon(Icons.info_outline, size: 18, color: Color(0xFF2E7D32)),
          SizedBox(width: 8),
          Expanded(
            child: Text(
              'Los reportes se calculan en el servidor, con los rangos de '
              'referencia del perfil de cultivo de cada módulo.',
              style: TextStyle(fontSize: 12.5, height: 1.35),
            ),
          ),
        ],
      ),
    );
  }

  Widget _reporteFueraDeRango(Map<String, dynamic> datos) {
    final Map<String, dynamic> totales = _mapa(datos['totales']);
    final List<Map<String, dynamic>> filas = _filas(datos);

    return _tarjeta(
      titulo: '1 · Variables fuera de rango',
      subtitulo: 'Por cultivo, módulo y periodo',
      resumen: <String>[
        '${_entero(totales['lecturas'])} lecturas',
        '${_entero(totales['fuera_de_rango'])} fuera de rango',
        '${_entero(totales['modulos'])} módulo(s)',
      ],
      encabezados: const <String>['Variable', 'Lecturas', 'Fuera', 'Cumple'],
      filas: filas
          .map((Map<String, dynamic> fila) => <String>[
                _texto(fila['variable_nombre']),
                _entero(fila['lecturas']),
                _entero(fila['fuera_de_rango']),
                '${_numero(fila['cumplimiento'])} %',
              ])
          .toList(growable: false),
      mensajeVacio: 'Sin lecturas en el periodo',
    );
  }

  Widget _reporteDesviaciones(Map<String, dynamic> datos) {
    final Map<String, dynamic> totales = _mapa(datos['totales']);
    final List<Map<String, dynamic>> filas = _filas(datos);

    return _tarjeta(
      titulo: '2 · Desviaciones',
      subtitulo: 'Frecuencia y duración, agrupadas en episodios',
      resumen: <String>[
        '${_entero(totales['episodios'])} episodios',
        '${_minutos(totales['duracion_total_segundos'])} acumulados',
      ],
      encabezados: const <String>['Variable', 'Episodios', 'Duración'],
      filas: filas
          .map((Map<String, dynamic> fila) => <String>[
                _texto(fila['variable_nombre']),
                _entero(fila['episodios']),
                _minutos(fila['duracion_total_segundos']),
              ])
          .toList(growable: false),
      mensajeVacio: 'Sin desviaciones en el periodo',
    );
  }

  Widget _reporteAlertas(Map<String, dynamic> datos) {
    final Map<String, dynamic> resumen = _mapa(datos['resumen']);
    final Object? medio = resumen['tiempo_medio_respuesta_segundos'];

    return _tarjeta(
      titulo: '3 · Alertas y tiempo de respuesta',
      subtitulo: 'Activas, atendidas y cuánto tardó la atención',
      resumen: <String>[
        '${_entero(resumen['activas'])} activas',
        '${_entero(resumen['atendidas'])} atendidas',
        medio == null
            ? 'sin tiempos medidos'
            : 'respuesta media ${_minutos(medio)}',
      ],
      encabezados: const <String>['Variable', 'Activas', 'Atendidas'],
      filas: _filas(datos)
          .map((Map<String, dynamic> fila) => <String>[
                _texto(fila['variable_nombre']),
                _entero(fila['activas']),
                _entero(fila['atendidas']),
              ])
          .toList(growable: false),
      mensajeVacio: 'Sin alertas registradas',
    );
  }

  Widget _reporteComparacion(Map<String, dynamic> datos) {
    final Map<String, dynamic> totales = _mapa(datos['totales']);
    final List<Map<String, dynamic>> filas = _filas(datos);

    return _tarjeta(
      titulo: '4 · Comparación entre módulos',
      subtitulo: 'Cumplimiento y promedios por módulo',
      resumen: <String>[
        'cumplimiento global ${_numero(totales['cumplimiento_global'])} %',
        '${_entero(totales['modulos'])} módulo(s)',
      ],
      encabezados: const <String>['Módulo', 'Lecturas', 'Cumple'],
      filas: filas
          .map((Map<String, dynamic> fila) => <String>[
                _texto(fila['modulo']),
                _entero(fila['lecturas']),
                '${_numero(fila['cumplimiento'])} %',
              ])
          .toList(growable: false),
      mensajeVacio: 'Sin módulos con lecturas',
    );
  }

  Widget _reporteDisponibilidad(Map<String, dynamic> datos) {
    final Map<String, dynamic> totales = _mapa(datos['totales']);
    final List<Map<String, dynamic>> filas = _filas(datos);

    return _tarjeta(
      titulo: '5 · Disponibilidad de los sensores',
      subtitulo: 'Lecturas registradas frente a las esperadas',
      resumen: <String>[
        '${_entero(totales['registradas'])} registradas',
        '${_entero(totales['faltantes'])} faltantes',
      ],
      encabezados: const <String>['Variable', 'Registradas', 'Faltan', 'Disp.'],
      filas: filas
          .map((Map<String, dynamic> fila) => <String>[
                _texto(fila['variable_nombre']),
                _entero(fila['registradas']),
                _entero(fila['faltantes']),
                '${_numero(fila['disponibilidad'])} %',
              ])
          .toList(growable: false),
      mensajeVacio: 'Sin lecturas para medir disponibilidad',
    );
  }

  Widget _informeImprimible() {
    return Card(
      margin: const EdgeInsets.only(top: 4),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            const Text(
              'Informe imprimible',
              style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 6),
            const Text(
              'Los cinco reportes reunidos en una página, con el logotipo, los '
              'filtros aplicados, el usuario que lo genera y la fecha de '
              'emisión. Se abre en el navegador, y desde ahí se imprime o se '
              'guarda en PDF.',
              style: TextStyle(fontSize: 12.5, height: 1.35),
            ),
            const SizedBox(height: 10),
            Wrap(
              alignment: WrapAlignment.end,
              spacing: 4,
              children: <Widget>[
                TextButton.icon(
                  icon: const Icon(Icons.picture_as_pdf_outlined, size: 18),
                  label: const Text('Abrir informe (PDF)'),
                  onPressed: _abrirInforme,
                ),
                TextButton.icon(
                  icon: const Icon(Icons.table_view_outlined, size: 18),
                  label: const Text('Descargar CSV'),
                  onPressed: _descargarCsv,
                ),
                TextButton.icon(
                  icon: const Icon(Icons.link, size: 18),
                  label: const Text('Copiar enlace'),
                  onPressed: _copiarEnlaceDelInforme,
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  /// Descarga el historial del periodo en CSV.
  ///
  /// El archivo lo genera el servidor con las lecturas que el usuario tiene
  /// autorización de ver. Se abre navegando, así que viaja el token en la
  /// dirección y el navegador se encarga de la descarga.
  Future<void> _descargarCsv() async {
    final String? token = await FirebaseAuth.instance.currentUser?.getIdToken();
    if (token == null || token.isEmpty) {
      _avisar('No hay una sesión iniciada para exportar.');
      return;
    }
    final String enlace = _repositorio.urlDelCsv(
      moduloId: widget.moduloId,
      token: token,
    );
    final bool abierto = await launchUrl(
      Uri.parse(enlace),
      mode: LaunchMode.externalApplication,
    );
    if (!abierto) {
      _avisar('No se pudo iniciar la descarga del CSV.');
    }
  }

  /// Abre el informe imprimible en el navegador, con el token de la sesión.
  ///
  /// El informe es la única vista del contrato que admite el token en la
  /// dirección, precisamente porque se abre navegando y una navegación no puede
  /// enviar cabeceras. Desde el navegador el usuario lo imprime o lo guarda en
  /// PDF, que es la exportación que el sistema ofrece hoy.
  Future<void> _abrirInforme() async {
    final String? token = await FirebaseAuth.instance.currentUser?.getIdToken();
    if (token == null || token.isEmpty) {
      _avisar('No hay una sesión iniciada para emitir el informe.');
      return;
    }
    final String enlace = _repositorio.urlDelInforme(
      moduloId: widget.moduloId,
      token: token,
    );
    final bool abierto = await launchUrl(
      Uri.parse(enlace),
      mode: LaunchMode.externalApplication,
    );
    if (!abierto) {
      _avisar('No se pudo abrir el informe. Copiá el enlace y abrilo a mano.');
    }
  }

  Future<void> _copiarEnlaceDelInforme() async {
    final String? token = await FirebaseAuth.instance.currentUser?.getIdToken();
    final String enlace = _repositorio.urlDelInforme(
      moduloId: widget.moduloId,
      token: token,
    );
    await Clipboard.setData(ClipboardData(text: enlace));
    if (!mounted) return;
    _avisar('Enlace del informe copiado.');
  }

  void _avisar(String mensaje) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(mensaje)),
    );
  }

  // --- Piezas de presentación ---------------------------------------------

  Widget _tarjeta({
    required String titulo,
    required String subtitulo,
    required List<String> resumen,
    required List<String> encabezados,
    required List<List<String>> filas,
    required String mensajeVacio,
  }) {
    // Tope alto: el servicio limita el reporte a las seis variables del
    // catálogo, así que en la práctica se ven todas las filas.
    const int maximo = 12;
    final List<List<String>> visibles =
        filas.length > maximo ? filas.sublist(0, maximo) : filas;

    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(
              titulo,
              style: const TextStyle(fontSize: 15, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 2),
            Text(
              subtitulo,
              style: const TextStyle(fontSize: 12, color: Colors.black54),
            ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: resumen
                  .map((String texto) => _etiqueta(texto))
                  .toList(growable: false),
            ),
            const SizedBox(height: 12),
            if (filas.isEmpty)
              Text(
                mensajeVacio,
                style: const TextStyle(fontSize: 12.5, color: Colors.black54),
              )
            else ...<Widget>[
              _tabla(encabezados, visibles),
              if (filas.length > maximo)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    'y ${filas.length - maximo} más…',
                    style: const TextStyle(fontSize: 11.5, color: Colors.black45),
                  ),
                ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _etiqueta(String texto) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: const Color(0xFFEDEFF2),
        borderRadius: BorderRadius.circular(20),
      ),
      child: Text(
        texto,
        style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
      ),
    );
  }

  Widget _tabla(List<String> encabezados, List<List<String>> filas) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Row(
          children: encabezados
              .map((String texto) => Expanded(
                    child: Text(
                      texto,
                      style: const TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.bold,
                        color: Colors.black54,
                      ),
                    ),
                  ))
              .toList(growable: false),
        ),
        const Divider(height: 12),
        ...filas.map((List<String> fila) {
          return Padding(
            padding: const EdgeInsets.symmetric(vertical: 3),
            child: Row(
              children: fila
                  .map((String texto) => Expanded(
                        child: Text(
                          texto,
                          style: const TextStyle(fontSize: 12),
                        ),
                      ))
                  .toList(growable: false),
            ),
          );
        }),
      ],
    );
  }

  // --- Lectura tolerante de las respuestas --------------------------------

  Map<String, dynamic> _mapa(Object? valor) {
    if (valor is Map<String, dynamic>) return valor;
    return const <String, dynamic>{};
  }

  List<Map<String, dynamic>> _filas(Map<String, dynamic> datos) {
    final Object? valor = datos['filas'];
    if (valor is List) {
      return valor.whereType<Map<String, dynamic>>().toList(growable: false);
    }
    return const <Map<String, dynamic>>[];
  }

  String _texto(Object? valor) {
    final String texto = valor?.toString() ?? '';
    return texto.isEmpty ? '—' : texto;
  }

  String _entero(Object? valor) {
    if (valor is num) return valor.round().toString();
    final int? numero = int.tryParse(valor?.toString() ?? '');
    return numero == null ? '—' : numero.toString();
  }

  String _numero(Object? valor) {
    if (valor is num) {
      return valor == valor.roundToDouble()
          ? valor.round().toString()
          : valor.toStringAsFixed(1).replaceAll('.', ',');
    }
    return '—';
  }

  String _minutos(Object? segundos) {
    if (segundos is! num) return '—';
    final int total = segundos.round();
    if (total < 60) return '$total s';
    return '${total ~/ 60} min';
  }
}
