import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;
import 'package:ndzo/core/config.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

class WsClient {
  WebSocketChannel? _channel;
  StreamSubscription<dynamic>? _sub;

  Future<String> fetchToken() async {
    final res = await http
        .post(AppConfig.sessionUri)
        .timeout(const Duration(seconds: 8));
    if (res.statusCode != 200) {
      throw Exception('Session refusée (${res.statusCode})');
    }
    final body = jsonDecode(res.body) as Map<String, dynamic>;
    return body['token'] as String;
  }

  Future<void> connect({
    required String token,
    required String srcLang,
    required String dstLang,
    required void Function(Map<String, dynamic>) onJson,
    required void Function(Uint8List) onAudio,
    required void Function(Object?) onClosed,
  }) async {
    await close();
    final channel = WebSocketChannel.connect(AppConfig.wsUri);
    await channel.ready;
    _channel = channel;
    channel.sink.add(
      jsonEncode({
        'v': 1,
        'type': 'start',
        'token': token,
        'src_lang': srcLang,
        'dst_lang': dstLang,
      }),
    );
    _sub = channel.stream.listen(
      (event) {
        if (event is String) {
          onJson(jsonDecode(event) as Map<String, dynamic>);
        } else if (event is List<int>) {
          onAudio(Uint8List.fromList(event));
        }
      },
      onError: onClosed,
      onDone: () => onClosed(null),
    );
  }

  void sendAudio(Uint8List bytes) => _channel?.sink.add(bytes);

  Future<void> close() async {
    final channel = _channel;
    if (channel == null) return;
    _channel = null;
    try {
      channel.sink.add(jsonEncode({'v': 1, 'type': 'stop'}));
    } catch (_) {}
    await _sub?.cancel();
    _sub = null;
    await channel.sink.close();
  }
}
