import 'dart:async';
import 'dart:typed_data';

import 'package:record/record.dart';

/// Capture le micro en PCM 16 kHz mono 16 bits et le découpe en
/// paquets de 100 ms (3200 octets).
class MicStreamer {
  static const chunkBytes = 3200;

  final AudioRecorder _recorder = AudioRecorder();
  final BytesBuilder _buffer = BytesBuilder(copy: false);
  StreamSubscription<Uint8List>? _sub;

  Future<bool> start(void Function(Uint8List) onChunk) async {
    if (!await _recorder.hasPermission()) return false;
    await stop();
    final stream = await _recorder.startStream(
      const RecordConfig(
        encoder: AudioEncoder.pcm16bits,
        sampleRate: 16000,
        numChannels: 1,
        echoCancel: true,
        noiseSuppress: true,
      ),
    );
    _sub = stream.listen((data) {
      _buffer.add(data);
      if (_buffer.length < chunkBytes) return;
      final all = _buffer.takeBytes();
      var offset = 0;
      while (all.length - offset >= chunkBytes) {
        onChunk(Uint8List.sublistView(all, offset, offset + chunkBytes));
        offset += chunkBytes;
      }
      if (offset < all.length) {
        _buffer.add(Uint8List.sublistView(all, offset));
      }
    });
    return true;
  }

  Future<void> stop() async {
    await _sub?.cancel();
    _sub = null;
    if (await _recorder.isRecording()) {
      await _recorder.stop();
    }
    _buffer.clear();
  }

  Future<void> dispose() async {
    await stop();
    await _recorder.dispose();
  }
}
