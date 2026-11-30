enum SessionStatus { idle, connecting, live, error }

class SessionState {
  const SessionState({this.status = SessionStatus.idle, this.error});

  final SessionStatus status;
  final String? error;
}

class Captions {
  const Captions({this.source = '', this.translation = ''});

  final String source;
  final String translation;
}
