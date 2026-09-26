"""Replay producer payload evidence; never substitutes payload size for upload bytes."""
from measurement_contract import finite

NOTE = ('Image and encoded segment bytes describe generated payload before transport, not upload traffic. '
        'Observed MiB/min uses the measured observation window, not recording duration. '
        'Drain payload is separate; upload bytes remain N/A without a transport collector.')


def capture_evidence(rows):
    """Explain Cocos observer counters without inferring recording or upload rates."""
    measured = [row for row in rows if row.get('phase') == 'measured']
    stats = replay_statistics(rows)
    def count(key, sparse=False):
        # This host emits sparse event counters only after observing diagnostics.
        known = measured and all(row.get('availability') == 'observed' and
            row.get('payload_scope') == 'saved_image_and_encoded_segment_before_transport' for row in measured)
        values = [row.get(key, 0 if sparse and known else None) for row in measured]
        return sum(values) if values and all(finite(value) and value >= 0 for value in values) else None
    return {'phase': 'measured', 'source': 'replay_samples.jsonl',
            'capture_attempt_count': count('capture_attempt_count'),
            'image_saved_count': count('image_saved_count'),
            'skip_approx_static_count': count('skip_approx_static', sparse=True),
            **{key: stats[key] for key in ('replay_image_payload_bytes', 'replay_segment_payload_bytes',
                                         'replay_observation_window_ms')}}


def replay_statistics(rows):
    def total(samples, key):
        if not samples or not all(finite(r.get(key)) and r[key] >= 0 for r in samples):
            return None
        return sum(r[key] for r in samples)

    measured = [r for r in rows if r.get('phase') == 'measured']
    drain = [r for r in rows if r.get('phase') == 'drain']
    saved = total(measured, 'image_saved_count')
    image = total(measured, 'image_payload_bytes')
    segment = total(measured, 'segment_payload_bytes')
    duration = total(measured, 'recorded_duration_ms')
    window = total(measured, 'observation_window_ms')
    # Final flushes may have zero duration; the full observed interval must be positive.
    valid_window = window is not None and window > 0
    def rate(value):
        return value * 60000 / window / 1048576 if value is not None and valid_window else None
    payload = image + segment if image is not None and segment is not None else None
    return {
        'replay_saved_fps': saved * 1000 / duration if saved is not None and duration else None,
        'replay_observed_saved_fps': saved * 1000 / window if saved is not None and valid_window else None,
        'replay_image_mib_per_min': image * 60000 / duration / 1048576 if image is not None and duration else None,
        'replay_image_payload_bytes': image,
        'replay_segment_payload_bytes': segment,
        'replay_generated_payload_bytes': payload,
        'replay_observation_window_ms': window,
        'replay_image_observed_mib_per_min': rate(image),
        'replay_segment_observed_mib_per_min': rate(segment),
        'replay_generated_observed_mib_per_min': rate(payload),
        'replay_drain_image_payload_bytes': total(drain, 'image_payload_bytes'),
        'replay_drain_segment_payload_bytes': total(drain, 'segment_payload_bytes'),
        # Producer callbacks do not establish network transfer or server receipt.
        'replay_upload_bytes': None,
    }


COLUMNS = [('label', 'Scenario / load'),
           ('replay_image_payload_bytes', 'Replay image bytes', 1),
           ('replay_segment_payload_bytes', 'Replay segment bytes', 1),
           ('replay_generated_observed_mib_per_min', 'Generated payload MiB/min (observed)', 1),
           ('replay_drain_image_payload_bytes', 'Drain image bytes', 1),
           ('replay_drain_segment_payload_bytes', 'Drain segment bytes', 1),
           ('replay_upload_bytes', 'Replay upload bytes', 1)]


def replay_table(rows):
    from report_details import grid
    return '<h3>Replay Payload and Upload Evidence</h3><p class="muted">' + NOTE + '</p>' + grid(rows, COLUMNS)
