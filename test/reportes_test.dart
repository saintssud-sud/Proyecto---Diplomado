import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:provider/provider.dart';
import 'package:sigvach/repositories/api/reportes_api_repository.dart';
import 'package:sigvach/screens/reportes_screen.dart';
import 'package:sigvach/services/api_cliente.dart';

/// Cliente que responde con el servicio simulado indicado.
ApiCliente _cliente(Future<http.Response> Function(http.Request) responder) {
  return ApiCliente(
    cliente: MockClient(responder),
    obtenerToken: () async => 'token-de-prueba',
    baseUrl: 'https://api.ejemplo.test',
    espera: const Duration(seconds: 2),
  );
}

http.Response _json(Object cuerpo, {int estado = 200}) {
  return http.Response.bytes(
    utf8.encode(jsonEncode(cuerpo)),
    estado,
    headers: <String, String>{'content-type': 'application/json'},
  );
}

/// Respuestas de los cinco reportes, con la forma del contrato.
Map<String, dynamic> _fueraDeRango() => <String, dynamic>{
      'reporte': 'variables_fuera_de_rango',
      'filas': <dynamic>[
        <String, dynamic>{
          'variable': 'ph',
          'variable_nombre': 'pH',
          'lecturas': 10,
          'fuera_de_rango': 4,
          'cumplimiento': 60.0,
        },
      ],
      'totales': <String, dynamic>{
        'modulos': 1,
        'variables': 1,
        'lecturas': 10,
        'fuera_de_rango': 4,
      },
    };

Map<String, dynamic> _desviaciones() => <String, dynamic>{
      'reporte': 'desviaciones',
      'filas': <dynamic>[
        <String, dynamic>{
          'variable': 'ph',
          'variable_nombre': 'pH',
          'episodios': 2,
          'duracion_total_segundos': 1800,
        },
      ],
      'totales': <String, dynamic>{
        'episodios': 2,
        'duracion_total_segundos': 1800,
      },
    };

Map<String, dynamic> _alertas() => <String, dynamic>{
      'reporte': 'alertas',
      'resumen': <String, dynamic>{
        'total': 5,
        'activas': 3,
        'atendidas': 2,
        'tiempo_medio_respuesta_segundos': 2100,
      },
      'filas': <dynamic>[
        <String, dynamic>{
          'variable': 'ph',
          'variable_nombre': 'pH',
          'activas': 3,
          'atendidas': 2,
        },
      ],
    };

Map<String, dynamic> _comparacion() => <String, dynamic>{
      'reporte': 'comparacion_modulos',
      'filas': <dynamic>[
        <String, dynamic>{
          'modulo': 'Módulo 1',
          'lecturas': 10,
          'cumplimiento': 60.0,
        },
      ],
      'totales': <String, dynamic>{
        'modulos': 1,
        'lecturas': 10,
        'cumplimiento_global': 60.0,
      },
    };

Map<String, dynamic> _disponibilidad() => <String, dynamic>{
      'reporte': 'disponibilidad',
      'filas': <dynamic>[
        <String, dynamic>{
          'variable': 'ph',
          'variable_nombre': 'pH',
          'registradas': 10,
          'esperadas': 12,
          'faltantes': 2,
          'disponibilidad': 83.3,
        },
      ],
      'totales': <String, dynamic>{
        'registradas': 10,
        'esperadas': 12,
        'faltantes': 2,
      },
    };

/// Responde según la ruta pedida, con los cinco reportes del contrato.
Future<http.Response> _servicioCompleto(http.Request peticion) async {
  final String ruta = peticion.url.path;
  if (ruta.endsWith('/reportes/conjunto')) {
    return _json(<String, dynamic>{
      'reporte': 'conjunto',
      'fuera_de_rango': _fueraDeRango(),
      'desviaciones': _desviaciones(),
      'alertas': _alertas(),
      'comparacion': _comparacion(),
      'disponibilidad': _disponibilidad(),
    });
  }
  if (ruta.contains('variables-fuera-de-rango')) return _json(_fueraDeRango());
  if (ruta.contains('desviaciones')) return _json(_desviaciones());
  if (ruta.contains('alertas')) return _json(_alertas());
  if (ruta.contains('comparacion-modulos')) return _json(_comparacion());
  if (ruta.contains('disponibilidad')) return _json(_disponibilidad());
  return _json(<String, dynamic>{'mensaje': 'ruta no simulada'}, estado: 404);
}

/// Envuelve la pantalla con el cliente que necesita.
Widget _pantalla(ApiCliente cliente) {
  return Provider<ApiCliente>.value(
    value: cliente,
    child: const MaterialApp(home: ReportesScreen()),
  );
}

void main() {
  group('Repositorio de reportes', () {
    test('consulta las cinco rutas del recurso reportes', () async {
      final List<String> pedidas = <String>[];
      final ReportesApiRepository repositorio = ReportesApiRepository(
        _cliente((http.Request peticion) async {
          pedidas.add(peticion.url.path);
          return _servicioCompleto(peticion);
        }),
      );

      await repositorio.variablesFueraDeRango();
      await repositorio.desviaciones();
      await repositorio.alertas();
      await repositorio.comparacionModulos();
      await repositorio.disponibilidad();

      expect(pedidas.length, 5);
      expect(pedidas[0], contains('/api/v1/reportes/variables-fuera-de-rango'));
      expect(pedidas[1], contains('/api/v1/reportes/desviaciones'));
      expect(pedidas[2], contains('/api/v1/reportes/alertas'));
      expect(pedidas[3], contains('/api/v1/reportes/comparacion-modulos'));
      expect(pedidas[4], contains('/api/v1/reportes/disponibilidad'));
    });

    test('envía el módulo y el periodo como parámetros', () async {
      Uri? capturada;
      final ReportesApiRepository repositorio = ReportesApiRepository(
        _cliente((http.Request peticion) async {
          capturada = peticion.url;
          return _json(_fueraDeRango());
        }),
      );

      await repositorio.variablesFueraDeRango(
        moduloId: 'M-1',
        desde: DateTime.utc(2026, 12, 9),
        hasta: DateTime.utc(2026, 12, 10),
      );

      expect(capturada, isNotNull);
      expect(capturada!.queryParameters['modulo_id'], 'M-1');
      expect(capturada!.queryParameters['desde'], startsWith('2026-12-09'));
      expect(capturada!.queryParameters['hasta'], startsWith('2026-12-10'));
    });

    test('la dirección del informe lleva el token y el módulo', () {
      final ReportesApiRepository repositorio = ReportesApiRepository(
        _cliente((http.Request peticion) async => _json(<String, dynamic>{})),
      );

      final String enlace = repositorio.urlDelInforme(
        moduloId: 'M-1',
        token: 'abc123',
      );

      expect(enlace, contains('/api/v1/reportes/informe.html'));
      expect(enlace, contains('token=abc123'));
      expect(enlace, contains('modulo_id=M-1'));
    });
  });

  group('Pantalla de reportes', () {
    testWidgets('muestra los cinco reportes con sus totales', (WidgetTester tester) async {
      // Lienzo alto para que el ListView construya las cinco tarjetas: en una
      // pantalla normal las de abajo no se construyen hasta desplazarse.
      tester.view.physicalSize = const Size(1200, 3200);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      await tester.pumpWidget(_pantalla(_cliente(_servicioCompleto)));
      await tester.pumpAndSettle();

      expect(find.textContaining('Variables fuera de rango'), findsOneWidget);
      expect(find.textContaining('Desviaciones'), findsOneWidget);
      expect(find.textContaining('Alertas y tiempo de respuesta'), findsOneWidget);
      expect(find.textContaining('Comparación entre módulos'), findsOneWidget);
      expect(find.textContaining('Disponibilidad de los sensores'), findsOneWidget);

      // Los totales que entrega el servicio se muestran tal cual.
      expect(find.textContaining('10 lecturas'), findsOneWidget);
      expect(find.textContaining('3 activas'), findsOneWidget);
      expect(find.textContaining('60 %'), findsWidgets);
    });

    testWidgets('un fallo de conexión se informa y ofrece reintentar',
        (WidgetTester tester) async {
      await tester.pumpWidget(
        _pantalla(
          _cliente(
            (http.Request peticion) async =>
                throw http.ClientException('sin red'),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.textContaining('conexión'), findsWidgets);
      expect(find.text('Reintentar'), findsOneWidget);
    });
  });
}
