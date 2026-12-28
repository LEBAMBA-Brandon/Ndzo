from ndzo_capture.loadtest import Results, summarize


def test_summary_measures_spread_and_missing_messages() -> None:
    results = Results(connected=2)
    results.arrivals[(1, False)] = [10.0, 10.050]
    results.arrivals[(1, True)] = [11.0]  # un téléphone n'a pas reçu ce message
    summary = summarize(results)
    assert summary["messages"] == 2
    assert summary["delivery_percent"] == 75.0
    assert round(summary["spread_max_ms"]) == 50


def test_summary_without_caption() -> None:
    assert summarize(Results(connected=5))["messages"] == 0
