"""Android SDK inner-log signal counts shared by single and matrix reports."""

import re


SIGNAL_KEYS = (
    'sync_data_count', 'sync_poll_ready', 'rum_data_write', 'rum_data_insert',
    'rum_data_update', 'log_cache_insert', 'log_batch_prepared', 'sync_success',
    'session_replay_failed', 'session_replay_success', 'session_replay_start',
    'session_replay_stop', 'session_replay_new_view', 'session_replay_invalid_context',
    'upload_url_missing', 'cache_drop', 'file_lock_or_failed', 'old_run_refs',
)


def count_log_signals(run_dir, run_id):
    path = run_dir / 'sdk-inner.log'
    if not path.is_file():
        return dict.fromkeys(SIGNAL_KEYS, 0)
    text = path.read_text(encoding='utf-8', errors='replace')

    def count(pattern):
        return len(re.findall(pattern, text))

    old_run_refs = sum(match.group(1) != run_id for match in
                       re.finditer(r'run_id=([0-9]{8}-[0-9]{6}-[0-9a-fA-F]+)', text))
    rum_data_write = count(r'FTTrackInner syncDataBackground:')
    log_cache_insert = count(r'judgeLogCachePolicy:insert-result=true')
    return {
        'sync_data_count': text.count('Sync Data Count') + rum_data_write + log_cache_insert,
        'sync_poll_ready': count(r'Sync Poll Ready'),
        'rum_data_write': rum_data_write,
        'rum_data_insert': count(r'FTTrackInner syncDataBackground:[^\n]*insert=true'),
        'rum_data_update': count(r'FTTrackInner syncDataBackground:[^\n]*\bupdate\b'),
        'log_cache_insert': log_cache_insert,
        'log_batch_prepared': count(r'TrackLogManager Sending log batch'),
        'sync_success': text.count('Sync Success'),
        'session_replay_failed': text.count('Session Upload Failed'),
        'session_replay_success': text.count('Session Upload Success'),
        'session_replay_start': count(r'SessionReplayFeature start record'),
        'session_replay_stop': count(r'SessionReplayFeature stopRecording'),
        'session_replay_new_view': count(r'SessionReplayRecordWriter SR forceNew'),
        'session_replay_invalid_context': count(r'RumContextDataHandler SR RumContextDataHandler: Invalid RUM context'),
        'upload_url_missing': text.count('Upload URL not configured'),
        'cache_drop': text.count('drop by Cache limit'),
        'file_lock_or_failed': text.count('FileLockInterruptionException') + text.count('failed: null'),
        'old_run_refs': old_run_refs,
    }
