import '../../config/api_config.dart';
import '../../services/api_cliente.dart';

/// Reportes para la decisión.
///
/// Corresponde al recurso `/api/v1/reportes` del contrato. Los reportes **se
/// calculan en el servidor**: aquí solo se consultan y se presentan. Esa
/// decisión es deliberada —el servidor tiene los rangos de referencia y es un
/// único lugar auditable— y evita que la aplicación y la web mantengan dos
/// versiones de la misma regla de negocio.
///
/// Cada método devuelve el cuerpo tal como lo entrega el contrato, con dos
/// claves comunes: `filas` (el detalle) y `totales` o `resumen` (los agregados).
/// No se modelan con clases propias porque son resúmenes de forma variable: la
/// pantalla lee las claves que necesita y tolera que falten.
class ReportesApiRepository {
  ReportesApiRepository(this._cliente);

  final ApiCliente _cliente;

  static const String _recurso = 'reportes';

  /// Los cinco reportes en una sola consulta y sobre una sola lectura.
  ///
  /// Es la ruta que usa la pantalla: pedir los cinco reportes por separado
  /// significa cinco fotografías del periodo y, por lo tanto, cinco veces las
  /// mismas lecturas. En la capa gratuita de Firestore eso agota la cuota diaria.
  Future<Map<String, dynamic>> conjunto({
    String? moduloId,
    DateTime? desde,
    DateTime? hasta,
  }) {
    return _consultar(
      'conjunto',
      moduloId: moduloId,
      desde: desde,
      hasta: hasta,
    );
  }

  /// Variables fuera de rango por cultivo, módulo y periodo.
  Future<Map<String, dynamic>> variablesFueraDeRango({
    String? moduloId,
    DateTime? desde,
    DateTime? hasta,
  }) {
    return _consultar(
      'variables-fuera-de-rango',
      moduloId: moduloId,
      desde: desde,
      hasta: hasta,
    );
  }

  /// Frecuencia y duración de las desviaciones, agrupadas en episodios.
  Future<Map<String, dynamic>> desviaciones({
    String? moduloId,
    DateTime? desde,
    DateTime? hasta,
  }) {
    return _consultar(
      'desviaciones',
      moduloId: moduloId,
      desde: desde,
      hasta: hasta,
    );
  }

  /// Alertas activas y atendidas, con el tiempo de respuesta.
  Future<Map<String, dynamic>> alertas({String? moduloId}) {
    return _consultar('alertas', moduloId: moduloId);
  }

  /// Comparación de tendencias y cumplimiento entre módulos.
  Future<Map<String, dynamic>> comparacionModulos({
    DateTime? desde,
    DateTime? hasta,
  }) {
    return _consultar('comparacion-modulos', desde: desde, hasta: hasta);
  }

  /// Disponibilidad de los sensores y lecturas faltantes por periodo.
  Future<Map<String, dynamic>> disponibilidad({
    String? moduloId,
    DateTime? desde,
    DateTime? hasta,
  }) {
    return _consultar(
      'disponibilidad',
      moduloId: moduloId,
      desde: desde,
      hasta: hasta,
    );
  }

  /// Dirección del informe imprimible (PDF desde el navegador).
  ///
  /// Es la única vista del contrato que admite el token en la dirección, porque
  /// se abre navegando y una navegación no puede enviar cabeceras.
  String urlDelInforme({String? moduloId, String? token}) {
    final String base = ApiConfig.baseUrl + ApiConfig.ruta('$_recurso/informe.html');
    final List<String> partes = <String>[
      if (token != null && token.isNotEmpty) 'token=$token',
      if (moduloId != null && moduloId.isNotEmpty) 'modulo_id=$moduloId',
    ];
    if (partes.isEmpty) {
      return base;
    }
    return '$base?${partes.join('&')}';
  }

  /// Dirección de la exportación en CSV del periodo consultado.
  ///
  /// Igual que el informe, se abre navegando desde la aplicación, así que la
  /// ruta acepta el token en la dirección. El archivo lo genera el servidor: el
  /// cliente no decide qué lecturas contiene.
  String urlDelCsv({
    String? moduloId,
    String? variable,
    DateTime? desde,
    DateTime? hasta,
    String? token,
  }) {
    final String base =
        ApiConfig.baseUrl + ApiConfig.ruta('exportaciones/lecturas.csv');
    final List<String> partes = <String>[
      if (token != null && token.isNotEmpty) 'token=$token',
      if (moduloId != null && moduloId.isNotEmpty) 'modulo_id=$moduloId',
      if (variable != null && variable.isNotEmpty) 'variable=$variable',
      if (desde != null) 'desde=${desde.toIso8601String()}',
      if (hasta != null) 'hasta=${hasta.toIso8601String()}',
    ];
    if (partes.isEmpty) {
      return base;
    }
    return '$base?${partes.join('&')}';
  }

  Future<Map<String, dynamic>> _consultar(
    String nombre, {
    String? moduloId,
    DateTime? desde,
    DateTime? hasta,
  }) {
    return _cliente.obtenerMapa(
      ApiConfig.ruta('$_recurso/$nombre'),
      parametros: <String, String>{
        if (moduloId != null && moduloId.isNotEmpty) 'modulo_id': moduloId,
        if (desde != null) 'desde': desde.toIso8601String(),
        if (hasta != null) 'hasta': hasta.toIso8601String(),
      },
    );
  }
}
