import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:ndzo/application/providers.dart';
import 'package:ndzo/domain/models.dart';

class HomePage extends ConsumerWidget {
  const HomePage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final session = ref.watch(sessionProvider);
    final notifier = ref.read(sessionProvider.notifier);
    final live = session.status == SessionStatus.live;
    final busy = session.status == SessionStatus.connecting;

    return Scaffold(
      appBar: AppBar(title: const Text('Ndzo')),
      body: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(_label(session)),
            const SizedBox(height: 24),
            const CaptionsView(),
            const Spacer(),
            if (live) ...[
              OutlinedButton(
                onPressed: notifier.sendTestChunk,
                child: const Text('Envoyer un test'),
              ),
              const SizedBox(height: 12),
              FilledButton(
                onPressed: notifier.stop,
                child: const Text('Arrêter'),
              ),
            ] else
              FilledButton(
                onPressed: busy ? null : notifier.start,
                child: const Text('Démarrer'),
              ),
          ],
        ),
      ),
    );
  }

  String _label(SessionState s) => switch (s.status) {
    SessionStatus.idle => 'Prêt',
    SessionStatus.connecting => 'Connexion…',
    SessionStatus.live => 'Connecté',
    SessionStatus.error => 'Erreur : ${s.error}',
  };
}

class CaptionsView extends ConsumerWidget {
  const CaptionsView({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final captions = ref.watch(captionsProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(captions.source, style: Theme.of(context).textTheme.bodyLarge),
        const SizedBox(height: 8),
        Text(
          captions.translation,
          style: Theme.of(context).textTheme.titleLarge,
        ),
      ],
    );
  }
}
