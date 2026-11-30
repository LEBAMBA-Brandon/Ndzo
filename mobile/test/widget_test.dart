import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ndzo/main.dart';

void main() {
  testWidgets('affiche le titre et le bouton Démarrer', (tester) async {
    await tester.pumpWidget(const ProviderScope(child: NdzoApp()));
    expect(find.text('Ndzo'), findsOneWidget);
    expect(find.text('Démarrer'), findsOneWidget);
  });
}
