class AppConfig {
  static const apiUrl = String.fromEnvironment(
    'API_URL',
    defaultValue: 'http://10.0.2.2:8000', // émulateur Android -> PC
  );

  static Uri get sessionUri => Uri.parse('$apiUrl/session');

  static Uri get wsUri {
    final u = Uri.parse(apiUrl);
    return u.replace(
      scheme: u.scheme == 'https' ? 'wss' : 'ws',
      path: '/ws/translate',
    );
  }
}
