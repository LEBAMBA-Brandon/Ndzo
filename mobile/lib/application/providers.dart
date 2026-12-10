import 'dart:typed_data';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:ndzo/data/mic_streamer.dart';
import 'package:ndzo/data/ws_client.dart';
import 'package:ndzo/domain/models.dart';

final wsClientProvider = Provider<WsClient>((ref) {
  final client = WsClient();
  ref.onDispose(client.close);
  return client;
});

final micStreamerProvider = Provider<MicStreamer>((ref) {
  final mic = MicStreamer();
  ref.onDispose(mic.dispose);
  return mic;
});

class CaptionsNotifier extends Notifier<Captions> {
  @override
  Captions build() => const Captions();

  void setSource(String text) =>
      state = Captions(source: text, translation: state.translation);

  void setTranslation(String text) =>
      state = Captions(source: state.source, translation: text);

  void clear() => state = const Captions();
}

class SessionNotifier extends Notifier<SessionState> {
  @override
  SessionState build() => const SessionState();

  Future<void> start({String src = 'fr', String dst = 'en'}) async {
    if (state.status == SessionStatus.connecting ||
        state.status == SessionStatus.live) {
      return;
    }
    state = const SessionState(status: SessionStatus.connecting);
    ref.read(captionsProvider.notifier).clear();
    final client = ref.read(wsClientProvider);
    try {
      final token = await client.fetchToken();
      await client.connect(
        token: token,
        srcLang: src,
        dstLang: dst,
        onJson: _onJson,
        onAudio: (_) {}, // lecture audio : étape suivante
        onClosed: _onClosed,
      );
      final micOk = await ref.read(micStreamerProvider).start(client.sendAudio);
      if (!micOk) {
        await client.close();
        state = const SessionState(
          status: SessionStatus.error,
          error: 'Accès au micro refusé',
        );
        return;
      }
      state = const SessionState(status: SessionStatus.live);
    } catch (e) {
      await ref.read(micStreamerProvider).stop();
      state = SessionState(status: SessionStatus.error, error: '$e');
    }
  }

  void _onJson(Map<String, dynamic> msg) {
    final captions = ref.read(captionsProvider.notifier);
    switch (msg['type']) {
      case 'transcript':
        captions.setSource(msg['text'] as String);
      case 'translation':
        captions.setTranslation(msg['text'] as String);
      case 'error':
        state = SessionState(
          status: SessionStatus.error,
          error: '${msg['code']}',
        );
    }
  }

  void _onClosed(Object? error) {
    ref.read(micStreamerProvider).stop();
    if (state.status != SessionStatus.live) return;
    state = error == null
        ? const SessionState()
        : SessionState(status: SessionStatus.error, error: '$error');
  }

  void sendTestChunk() => ref.read(wsClientProvider).sendAudio(Uint8List(3200));

  Future<void> stop() async {
    await ref.read(micStreamerProvider).stop();
    await ref.read(wsClientProvider).close();
    state = const SessionState();
  }
}

final captionsProvider = NotifierProvider<CaptionsNotifier, Captions>(
  CaptionsNotifier.new,
);

final sessionProvider = NotifierProvider<SessionNotifier, SessionState>(
  SessionNotifier.new,
);
