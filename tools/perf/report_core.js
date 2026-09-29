/* Shared, offline report calculations. Keep this file loadable by both Node
 * and iOS JavaScriptCore; adapters own raw parsing and report presentation. */
var FTPerfReportCore = (function () {
  'use strict';

  function finite(value) {
    return typeof value === 'number' && Number.isFinite(value);
  }

  function weightedMetrics(rows, keys) {
    if (!Array.isArray(rows) || !Array.isArray(keys)) {
      throw new TypeError('weightedMetrics requires rows and keys arrays');
    }
    var result = {};
    keys.forEach(function (key) {
      if (typeof key !== 'string' || !key) throw new TypeError('metric key must be a string');
      var weighted = 0, coverage = 0, peak = null, count = 0;
      var reasons = Object.create(null);
      rows.forEach(function (row) {
        if (!row || typeof row !== 'object') return;
        var reason = row.metric_availability && row.metric_availability[key] &&
          row.metric_availability[key].reason;
        if (reason) reasons[String(reason)] = true;
        if (row.phase !== 'measured') return;
        var value = row[key], interval = row.sample_interval_ms;
        if (!finite(value) || value < 0 || !finite(interval) || interval <= 0) return;
        weighted += value * interval;
        coverage += interval;
        peak = peak === null ? value : Math.max(peak, value);
        count += 1;
      });
      var reasonList = Object.keys(reasons).sort();
      result[key] = {
        avg: coverage > 0 ? weighted / coverage : null,
        max: peak,
        sample_count: count,
        coverage_ms: coverage,
        aggregation: 'duration_weighted',
        phase: 'measured',
        availability_reason: coverage > 0 ? null :
          (reasonList.length ? reasonList.join('; ') : 'No valid measured samples')
      };
    });
    return result;
  }

  function frameTimings(cases) {
    if (!cases || typeof cases !== 'object' || Array.isArray(cases)) {
      throw new TypeError('frameTimings requires a case-to-rows object');
    }
    var result = {};
    Object.keys(cases).forEach(function (caseID) {
      var rows = cases[caseID];
      if (!Array.isArray(rows)) throw new TypeError('frame rows must be an array');
      var measured = rows.filter(function (row) {
        return row && typeof row === 'object' && row.phase === 'measured';
      });
      var intervals = [], windows = [], sources = Object.create(null);
      measured.forEach(function (row) {
        sources[String(row.source === undefined ? 'unknown' : row.source)] = true;
        if (Array.isArray(row.frame_times_ms)) row.frame_times_ms.forEach(function (value) {
          if (finite(value) && value > 0) intervals.push(value);
        });
        if (finite(row.foreground_duration_ms) && row.foreground_duration_ms > 0 &&
            finite(row.frame_count) && row.frame_count >= 0) windows.push(row);
      });
      intervals.sort(function (a, b) { return a - b; });
      function nearestRank(quantile) {
        return intervals.length ? intervals[Math.max(0, Math.ceil(intervals.length * quantile) - 1)] : null;
      }
      var duration = 0, frames = 0, slow = 0, slowKnown = true;
      windows.forEach(function (row) {
        duration += row.foreground_duration_ms;
        frames += row.frame_count;
        if (finite(row.slow_frame_count) && row.slow_frame_count >= 0 &&
            row.slow_frame_count <= row.frame_count) slow += row.slow_frame_count;
        else slowKnown = false;
      });
      result[caseID] = {
        render_fps: duration > 0 ? frames * 1000 / duration : null,
        frame_time_p95_ms: nearestRank(.95), frame_time_p99_ms: nearestRank(.99),
        slow_frame_ratio: frames > 0 && slowKnown ? slow / frames : null,
        frame_count: windows.length ? frames : null,
        foreground_duration_ms: windows.length ? duration : null,
        frame_window_availability_reason: windows.length ? null : 'No valid measured frame windows',
        frame_interval_count: intervals.length, frame_time_quantile_method: 'nearest_rank',
        frame_time_availability_reason: intervals.length ? null : 'No valid measured frame intervals',
        sources: Object.keys(sources).sort()
      };
    });
    return result;
  }

  function durationStatistics(cases) {
    if (!cases || typeof cases !== 'object' || Array.isArray(cases)) {
      throw new TypeError('durationStatistics requires a case-to-event object');
    }
    var result = {};
    var prefixes = ['sample_duration', 'sdk_api_duration', 'http_duration'];
    Object.keys(cases).forEach(function (caseID) {
      var item = cases[caseID];
      if (!item || typeof item !== 'object' || Array.isArray(item)) {
        throw new TypeError('duration event must contain a platform and row');
      }
      var row = item.row && typeof item.row === 'object' && !Array.isArray(item.row) ? item.row : {};
      var stats = {};
      prefixes.forEach(function (prefix) {
        var scope = typeof row[prefix + '_scope'] === 'string' && row[prefix + '_scope'] ? row[prefix + '_scope'] : null;
        var reason = typeof row[prefix + '_availability_reason'] === 'string' && row[prefix + '_availability_reason'];
        var out = {scope: scope, availability_reason: reason || (scope ? null : 'Not collected with an explicit scope')};
        ['count', 'avg_ns', 'p95_ns', 'p99_ns', 'quantile_method',
         'relative_error_bound', 'absolute_error_floor_ns'].forEach(function (field) {
          var value = row[prefix + '_' + field];
          out[field] = field === 'quantile_method' ?
            (typeof value === 'string' && value ? value : null) : (finite(value) ? value : null);
        });
        stats[prefix] = out;
      });
      var platform = item.platform;
      var legacyPrefix = platform === 'android' ? 'sample_duration' : 'sdk_api_duration';
      var legacyPresent = ['avg_ns', 'p95_ns', 'p99_ns'].some(function (field) {
        return finite(row['api_call_' + field]);
      }) || finite(row.api_call_count);
      var explicit = stats[legacyPrefix];
      var explicitPresent = explicit.scope || ['count', 'avg_ns', 'p95_ns', 'p99_ns'].some(function (field) {
        return explicit[field] !== null;
      });
      if (!row.measurement_contract_version && legacyPresent && !explicitPresent) {
        var count = platform === 'android' ? row.value : row.api_call_count;
        stats[legacyPrefix] = {
          count: finite(count) ? count : null,
          avg_ns: finite(row.api_call_avg_ns) ? row.api_call_avg_ns : null,
          p95_ns: finite(row.api_call_p95_ns) ? row.api_call_p95_ns : null,
          p99_ns: finite(row.api_call_p99_ns) ? row.api_call_p99_ns : null,
          scope: platform === 'android' ? 'legacy_producer_iteration_including_http' :
            'legacy_adapter_groups_excluding_http_wait',
          quantile_method: typeof row.api_quantile_method === 'string' && row.api_quantile_method ?
            row.api_quantile_method : (platform === 'android' ? 'nearest_rank' : 'unrecorded'),
          relative_error_bound: explicit.relative_error_bound,
          absolute_error_floor_ns: explicit.absolute_error_floor_ns,
          availability_reason: 'Legacy scope inferred; collector source revision unrecorded'
        };
      }
      result[caseID] = stats;
    });
    return result;
  }

  function repeatedMetrics(series) {
    if (!series || typeof series !== 'object' || Array.isArray(series)) {
      throw new TypeError('repeatedMetrics requires a metric-to-values object');
    }
    var result = {};
    Object.keys(series).forEach(function (key) {
      if (!Array.isArray(series[key])) throw new TypeError('repeated metric values must be arrays');
      var values = series[key].filter(finite).sort(function (a, b) { return a - b; });
      var count = values.length;
      result[key] = {
        median: count ? (count % 2 ? values[(count - 1) / 2] :
          (values[count / 2 - 1] + values[count / 2]) / 2) : null,
        min: count ? values[0] : null,
        max: count ? values[count - 1] : null,
        count: count
      };
    });
    return result;
  }

  function pairedDeltas(pairs) {
    if (!pairs || typeof pairs !== 'object' || Array.isArray(pairs)) {
      throw new TypeError('pairedDeltas requires a metric-to-pair object');
    }
    var result = {};
    Object.keys(pairs).forEach(function (key) {
      var pair = pairs[key];
      if (!pair || typeof pair !== 'object' || Array.isArray(pair)) {
        throw new TypeError('paired metric must contain current and reference values');
      }
      var current = pair.current, reference = pair.reference;
      var floor = pair.relative_floor === undefined ? 0 : pair.relative_floor;
      if (!finite(floor) || floor < 0) throw new TypeError('relative_floor must be nonnegative');
      var valid = finite(current) && finite(reference);
      var absolute = valid ? current - reference : null;
      var relative = valid && Math.abs(reference) > floor;
      result[key] = {
        absolute: absolute,
        relative_pct: relative ? absolute / reference * 100 : null,
        availability_reason: valid ? null : 'Non-numeric current or reference value',
        relative_availability_reason: !valid ? 'Non-numeric current or reference value' :
          (relative ? null : 'Reference magnitude is at or below relative floor')
      };
    });
    return result;
  }

  // Transport acceptance for this test: SDK upload success and a fully observed
  // empty queue boundary. Backend ingestion is outside this test's scope.
  function transportConfirmed(run, boundary) {
    if (!boundary || !run.run_id || boundary.run_id !== run.run_id ||
        boundary.status !== 'queue_empty' || boundary.next_round_blocked !== false) return false;
    var queues = boundary.queue_snapshot;
    if (!queues || queues.readable !== true || queues.empty !== true ||
        !Number.isInteger(queues.upload_success_count) || queues.upload_success_count <= 0) return false;
    var required = 3;
    var keys = ['replay_pending_file_count', 'inflight_request_count', 'upload_rejected_count'];
    var platform = run.platform === 'cocos' ? run.native_platform : run.platform;
    if (boundary.version === 4 && boundary.policy === 'progress_aware_queue_drain_v1') {
      var policy = boundary.drain_policy;
      var bounds = {version: [1, 1], soft_seconds: [1, 3600], step_seconds: [1, 600],
        hard_seconds: [1, 7200], sample_seconds: [1, 10], empty_samples: [2, 10]};
      if (!policy || Object.keys(policy).length !== Object.keys(bounds).length ||
          !Object.keys(bounds).every(function (key) {
            return Number.isInteger(policy[key]) && policy[key] >= bounds[key][0] && policy[key] <= bounds[key][1];
          }) || policy.hard_seconds < policy.soft_seconds || boundary.producer_closed !== true) return false;
      var coverage = boundary.queue_coverage;
      if (!Array.isArray(coverage) || !coverage.every(function (key) { return typeof key === 'string'; }) ||
          !['aggregate_sdk_database', 'replay_resource_files', 'inflight_sdk_requests'].every(function (key) {
            return coverage.indexOf(key) !== -1;
          })) return false;
      required = policy.empty_samples;
      keys.push(Object.prototype.hasOwnProperty.call(queues, 'storage_record_count') ?
        'storage_record_count' : 'database_record_count');
      if (coverage.indexOf('producer_workers') !== -1) keys.push('pending_worker_count');
    } else if (boundary.version === 3 && boundary.policy === 'preserved_storage_queue_drain_v1') {
      keys.push(platform === 'android' ? 'storage_record_count' : 'database_record_count');
      if (!Number.isInteger(queues.upload_failure_count) || queues.upload_failure_count < 0) return false;
      if (platform !== 'android') keys.push('http_400_count');
    } else return false;
    if (platform === 'android') keys = keys.concat(['pending_worker_count', 'discard_count']);
    // Reject explicit losses even when an adapter does not declare that counter.
    ['discard_count', 'http_400_count'].forEach(function (key) {
      // Android exports http_400_count=null; upload_rejected_count is its
      // authoritative rejection counter. Null optional counters add no claim.
      if (queues[key] !== undefined && queues[key] !== null) keys.push(key);
    });
    return Number.isInteger(boundary.consecutive_empty_samples) &&
      boundary.consecutive_empty_samples >= required && keys.every(function (key) { return queues[key] === 0; });
  }

  function confirmedTransportSource(run, summary) {
    if (!run.run_id || summary.run_id !== run.run_id) return null;
    if (['completed', 'stopped'].indexOf(summary.status) !== -1 && transportConfirmed(run, summary.upload_completion)) {
      return 'summary.upload_completion: SDK upload succeeded and observed queues drained; backend ingestion not required';
    }
    var recovery = summary.latest_upload_recovery;
    if (summary.workload_status === 'completed' && recovery && recovery.run_id === run.run_id &&
        recovery.status === 'completed' && recovery.identity_verified === true &&
        recovery.config_verified === true && recovery.storage_owner_verified === true &&
        recovery.upload_completion && recovery.upload_completion.version === 4 &&
        transportConfirmed(run, recovery.upload_completion)) {
      return 'upload-recovery.jsonl: SDK upload succeeded and verified recovery queues drained; backend ingestion not required';
    }
    return null;
  }

  function statusDimensions(cases) {
    if (!cases || typeof cases !== 'object' || Array.isArray(cases)) {
      throw new TypeError('statusDimensions requires a case-to-evidence object');
    }
    var executions = ['completed', 'stopped', 'failed', 'skipped', 'unsupported'];
    var measurements = ['valid', 'exploratory', 'invalid'];
    var deliveries = ['confirmed', 'pending', 'unknown', 'not_required'];
    var verdicts = ['pass', 'fail', 'inconclusive', 'not_applicable'];
    var result = {};
    Object.keys(cases).forEach(function (caseID) {
      var item = cases[caseID];
      if (!item || typeof item !== 'object' || Array.isArray(item)) {
        throw new TypeError('status case must contain run and summary evidence');
      }
      var run = item.run && typeof item.run === 'object' && !Array.isArray(item.run) ? item.run : {};
      var summary = item.summary && typeof item.summary === 'object' && !Array.isArray(item.summary) ? item.summary : {};
      var aliases = {upload_pending: 'completed', interrupted: 'stopped'};
      var rawExecution = summary.workload_status;
      var executionSource = 'summary.workload_status';
      rawExecution = aliases[rawExecution] || rawExecution;
      if (executions.indexOf(rawExecution) === -1) {
        rawExecution = summary.status;
        executionSource = 'summary.status (legacy inference)';
      }
      var execution = aliases[rawExecution] || rawExecution;
      if (executions.indexOf(execution) === -1) {
        execution = null;
        executionSource = 'unavailable';
      }

      var measurement, measurementSource;
      if (measurements.indexOf(summary.measurement_status) !== -1) {
        measurement = summary.measurement_status;
        measurementSource = 'summary.measurement_status';
      } else {
        measurement = execution === 'completed' && summary.status !== 'failed' ? 'exploratory' : 'invalid';
        measurementSource = 'conservative inference; validity not established';
      }
      var validity = item.workload_validity;
      if (validity && Array.isArray(validity.reasons) &&
          validity.reasons.some(function (reason) { return reason !== 'Run is not completed'; })) {
        measurement = 'invalid';
        measurementSource = 'Raw workload or measurement validation failed';
      }

      var config = run.config && typeof run.config === 'object' && !Array.isArray(run.config) ? run.config : {};
      var effective = run.effective_config && typeof run.effective_config === 'object' && !Array.isArray(run.effective_config) ? run.effective_config : {};
      var scenario = Object.prototype.hasOwnProperty.call(run, 'scenario') ? run.scenario : config.scenario;
      var baseline = scenario === 'baseline';
      var delivery, deliverySource;
      var transportSource = !baseline && effective.sdk_initialized !== false ? confirmedTransportSource(run, summary) : null;
      if (transportSource) {
        delivery = 'confirmed';
        deliverySource = transportSource;
      } else if (summary.delivery_status === 'confirmed') {
        delivery = 'unknown';
        deliverySource = 'verified SDK upload and queue evidence missing; source claim retained only in raw summary';
      } else if (summary.delivery_status === 'not_required' && (!baseline || effective.sdk_initialized === true)) {
        delivery = 'unknown';
        deliverySource = 'SDK-off baseline evidence missing; not-required claim not accepted';
      } else if (deliveries.indexOf(summary.delivery_status) !== -1) {
        delivery = summary.delivery_status;
        deliverySource = 'summary.delivery_status';
      } else if (summary.status === 'upload_pending') {
        delivery = 'pending';
        deliverySource = 'summary.status (legacy inference)';
      } else {
        delivery = 'unknown';
        deliverySource = 'unavailable; no delivery completion evidence';
      }

      var thresholdVersion = summary.threshold_version || run.threshold_version;
      var verdict, verdictSource;
      if (summary.verdict === 'pass' || summary.verdict === 'fail') {
        verdict = 'inconclusive';
        verdictSource = !thresholdVersion ? summary.verdict + ' claim lacks versioned thresholds' :
          'threshold version alone does not prove a shared evaluation of recorded metrics';
      } else if (verdicts.indexOf(summary.verdict) !== -1) {
        verdict = summary.verdict;
        verdictSource = 'summary.verdict';
      } else if (delivery === 'pending') {
        verdict = 'inconclusive';
        verdictSource = 'delivery pending; no completed verdict';
      } else {
        verdict = 'not_applicable';
        verdictSource = 'no explicit versioned verdict';
      }
      if ((run.process_boundary || {}).policy === 'forced_preserved_process_v1') {
        if (measurement !== 'invalid') measurement = 'exploratory';
        measurementSource = 'Previous SDK uploads may affect this run; excluded from isolated overhead and acceptance';
        verdict = 'inconclusive';
        verdictSource = measurementSource;
        if (baseline) { delivery = 'pending'; deliverySource = 'Retained uploads from previous runs'; }
      }
      result[caseID] = {execution: execution, measurement: measurement,
        delivery: delivery, verdict: verdict,
        sources: {execution: executionSource, measurement: measurementSource,
          delivery: deliverySource, verdict: verdictSource}};
    });
    return result;
  }

  function workloadCompleted(status, workloadStatus) {
    // Delivery may still be pending after a complete measured workload. Keep
    // that observation usable for exploratory statistics without converting it
    // to a delivery receipt. Failed exports and interrupted work stay excluded.
    if (workloadStatus !== undefined && workloadStatus !== null && workloadStatus !== 'completed') return false;
    return status === 'completed' || (status === 'upload_pending' && workloadStatus === 'completed');
  }

  function workloadValidity(cases) {
    if (!cases || typeof cases !== 'object' || Array.isArray(cases)) {
      throw new TypeError('workloadValidity requires case evidence');
    }
    var result = {};
    Object.keys(cases).forEach(function (caseID) {
      var item = cases[caseID];
      if (!item || typeof item !== 'object' || Array.isArray(item)) {
        throw new TypeError('workload validity case must be an object');
      }
      var event = item.event && typeof item.event === 'object' && !Array.isArray(item.event)
        ? item.event : {};
      var reasons = [];
      if (!workloadCompleted(item.summary_status, item.workload_status)) reasons.push('Run is not completed');
      if (item.complete_event_count !== 1) {
        reasons.push('Expected one complete workload event for this scenario');
      }
      var target = item.target_duration_seconds, duration = event.duration_ms;
      if (!finite(target) || target <= 0 || !finite(duration) || duration < target * 1000) {
        reasons.push('Measured duration is missing or shorter than requested');
      }
      var generated = finite(event.value) ? event.value : event.sample_count;
      if (!finite(generated) || generated < 0) {
        reasons.push('Generated sample count unavailable');
      }
      if (event.error_count || event.http_failure_count) {
        reasons.push('SDK or workload HTTP errors recorded');
      }
      if (item.compatibility_failed === true) reasons.push('Failed compatibility case');
      result[caseID] = {eligible: reasons.length === 0, reasons: reasons};
    });
    return result;
  }

  function workloadThroughput(cases) {
    if (!cases || typeof cases !== 'object' || Array.isArray(cases)) {
      throw new TypeError('workloadThroughput requires case evidence');
    }
    var result = {};
    Object.keys(cases).forEach(function (caseID) {
      var item = cases[caseID];
      if (!item || typeof item !== 'object' || Array.isArray(item)) {
        throw new TypeError('workload throughput case must be an object');
      }
      var event = item.event && typeof item.event === 'object' && !Array.isArray(item.event)
        ? item.event : {};
      var count = null, source = null;
      if (finite(event.sample_completed_count) && event.sample_completed_count >= 0) {
        count = event.sample_completed_count;
        source = 'sample_completed_count';
      } else if (finite(event.value) && event.value >= 0) {
        count = event.value;
        source = 'legacy_attempted_value';
      } else if (finite(event.sample_count) && event.sample_count >= 0) {
        count = event.sample_count;
        source = 'legacy_attempted_sample_count';
      }
      var duration = event.duration_ms;
      var rate = count !== null && finite(duration) && duration > 0
        ? count * 1000 / duration : null;
      if (!finite(rate)) rate = null;
      var target = item.target_rate_per_second;
      var ratio = rate !== null && finite(target) && target > 0 ? rate / target : null;
      if (!finite(ratio)) ratio = null;
      result[caseID] = {
        actual_rate_per_second: rate,
        throughput_ratio: ratio,
        count_source: source,
        rate_availability_reason: rate !== null ? null :
          (count === null ? 'Completed or legacy attempted sample count unavailable' :
            'Measured workload duration unavailable'),
        ratio_availability_reason: ratio !== null ? null :
          (rate === null ? 'Actual workload rate unavailable' : 'Target workload rate unavailable')
      };
    });
    return result;
  }

  function evaluateAcceptance(input) {
    if (!input || typeof input !== 'object' || Array.isArray(input)) {
      throw new TypeError('evaluateAcceptance requires a profile, target and cases');
    }
    var profile = input.profile, target = input.target, cases = input.cases;
    if (!profile || typeof profile !== 'object' || Array.isArray(profile) ||
        profile.schema_version !== 1 || typeof profile.profile_id !== 'string' ||
        !profile.profile_id || typeof profile.version !== 'string' || !profile.version ||
        !profile.target || typeof profile.target !== 'object' || Array.isArray(profile.target) ||
        !profile.cases || typeof profile.cases !== 'object' || Array.isArray(profile.cases) ||
        !Object.keys(profile.cases).length || !target || typeof target !== 'object' ||
        Array.isArray(target) || !cases || typeof cases !== 'object' || Array.isArray(cases)) {
      throw new TypeError('invalid versioned acceptance profile or evidence');
    }
    ['platform', 'device_tier'].forEach(function (key) {
      if (typeof profile.target[key] !== 'string' || !profile.target[key]) {
        throw new TypeError('acceptance profile target requires ' + key);
      }
    });
    if (!Array.isArray(profile.target.device_models) || !profile.target.device_models.length ||
        profile.target.device_models.some(function (model) {
          return typeof model !== 'string' || !model;
        })) throw new TypeError('acceptance profile requires explicit device models');
    var reasons = [], outcomes = {};
    if (target.platform !== profile.target.platform || target.device_tier !== profile.target.device_tier) {
      reasons.push('Acceptance target platform or device tier does not match the profile');
    }
    if (profile.target.device_models.indexOf(target.device_model) === -1) {
      reasons.push('Recorded device model is not in the versioned device tier');
    }
    if (target.target_kind !== 'physical' || target.simulator !== false ||
        target.build_type !== 'release' || target.synthetic !== false) {
      reasons.push('Physical Release non-synthetic target evidence is required');
    }
    if (target.isolation !== 'fresh_process_clean_storage') {
      reasons.push('Fresh-process clean-storage isolation is unverified');
    }
    var configured = Object.keys(profile.cases).sort();
    if (Object.keys(cases).sort().join('\u0000') !== configured.join('\u0000')) {
      reasons.push('Acceptance case set differs from the versioned profile');
    }
    var globalBlocked = reasons.length > 0;
    configured.forEach(function (caseID) {
      var policy = profile.cases[caseID], item = cases[caseID] || {};
      if (!policy || typeof policy !== 'object' || Array.isArray(policy) ||
          ['confirmed', 'not_required'].indexOf(policy.delivery_policy) === -1 ||
          typeof policy.comparison_required !== 'boolean' || !Array.isArray(policy.rules) ||
          !policy.rules.length) throw new TypeError('invalid acceptance case policy: ' + caseID);
      var caseReasons = [], rules = [], names = Object.create(null);
      var status = item.status && typeof item.status === 'object' ? item.status : {};
      if (status.execution !== 'completed' || status.measurement !== 'valid') {
        caseReasons.push('Execution or measurement is not verified for ' + caseID);
      }
      if (status.delivery !== policy.delivery_policy) {
        caseReasons.push('Delivery policy is not verified for ' + caseID);
      }
      if (policy.comparison_required && item.comparison_eligible !== true) {
        caseReasons.push('Strict comparison eligibility is unverified for ' + caseID);
      }
      var metrics = item.metrics && typeof item.metrics === 'object' && !Array.isArray(item.metrics) ? item.metrics : {};
      policy.rules.forEach(function (rule) {
        if (!rule || typeof rule !== 'object' || Array.isArray(rule) ||
            typeof rule.metric_id !== 'string' || !rule.metric_id || names[rule.metric_id] ||
            ['min', 'max'].indexOf(rule.operator) === -1 || !finite(rule.limit) ||
            !Number.isInteger(rule.min_valid_count) || rule.min_valid_count < 3 ||
            !finite(rule.min_coverage_ms_per_run) || rule.min_coverage_ms_per_run < 0 ||
            !rule.definition || typeof rule.definition !== 'object' || Array.isArray(rule.definition) ||
            ['version', 'unit', 'scope', 'method'].some(function (key) {
              return typeof rule.definition[key] !== 'string' || !rule.definition[key];
            })) throw new TypeError('invalid acceptance metric rule: ' + caseID);
        names[rule.metric_id] = true;
        var fact = metrics[rule.metric_id];
        var reason = null, verdict = 'inconclusive';
        if (!fact || typeof fact !== 'object' || Array.isArray(fact) ||
            !fact.definition || typeof fact.definition !== 'object' ||
            ['version', 'unit', 'scope', 'method'].some(function (key) {
              return fact.definition[key] !== rule.definition[key];
            })) {
          reason = 'Metric definition or observation is unavailable';
        } else if (!finite(fact.median) || !finite(fact.min) || !finite(fact.max) ||
                   fact.min > fact.median || fact.median > fact.max ||
                   !Number.isInteger(fact.count) || fact.count < rule.min_valid_count ||
                   !Array.isArray(fact.round_ids) || fact.round_ids.length !== fact.count ||
                   fact.round_ids.some(function (id) { return typeof id !== 'string' || !id; }) ||
                   new Set(fact.round_ids).size !== fact.count ||
                   !finite(fact.minimum_run_coverage_ms) ||
                   fact.minimum_run_coverage_ms < rule.min_coverage_ms_per_run) {
          reason = 'Distinct valid repetitions, range or per-run coverage are insufficient';
        } else if (rule.operator === 'max') {
          verdict = fact.max <= rule.limit ? 'pass' : fact.min > rule.limit ? 'fail' : 'inconclusive';
          if (verdict === 'inconclusive') reason = 'Observed repeat range crosses the threshold';
        } else {
          verdict = fact.min >= rule.limit ? 'pass' : fact.max < rule.limit ? 'fail' : 'inconclusive';
          if (verdict === 'inconclusive') reason = 'Observed repeat range crosses the threshold';
        }
        if (verdict === 'fail') reason = 'Observed repeat range violates the threshold';
        rules.push({metric_id: rule.metric_id, verdict: verdict, reason: reason,
          median: fact && finite(fact.median) ? fact.median : null,
          min: fact && finite(fact.min) ? fact.min : null,
          max: fact && finite(fact.max) ? fact.max : null,
          limit: rule.limit, operator: rule.operator,
          definition: rule.definition});
      });
      var verdict = caseReasons.length || rules.some(function (rule) { return rule.verdict === 'inconclusive'; }) ?
        'inconclusive' : rules.some(function (rule) { return rule.verdict === 'fail'; }) ? 'fail' : 'pass';
      outcomes[caseID] = {verdict: verdict, reasons: caseReasons, rules: rules};
      if (caseReasons.length) reasons.push.apply(reasons, caseReasons);
      rules.forEach(function (rule) {
        if (rule.reason) reasons.push(caseID + ' / ' + rule.metric_id + ': ' + rule.reason);
      });
    });
    var verdict = globalBlocked || configured.some(function (id) {
      return outcomes[id].verdict === 'inconclusive';
    }) ? 'inconclusive' : configured.some(function (id) {
      return outcomes[id].verdict === 'fail';
    }) ? 'fail' : 'pass';
    return {verdict: verdict, profile_id: profile.profile_id, threshold_version: profile.version,
      target: {platform: profile.target.platform, device_tier: profile.target.device_tier},
      cases: outcomes, reasons: reasons};
  }

  function reportStatus(input) {
    if (!input || typeof input !== 'object' || Array.isArray(input) ||
        !input.cases || typeof input.cases !== 'object' || Array.isArray(input.cases)) {
      throw new TypeError('reportStatus requires normalized case statuses');
    }
    var ids = Object.keys(input.cases);
    var excluded = input.excluded_count === undefined ? 0 : input.excluded_count;
    var planned = input.planned_count === undefined ? ids.length + excluded : input.planned_count;
    if (!Number.isInteger(excluded) || excluded < 0 || !Number.isInteger(planned) ||
        planned < ids.length + excluded) throw new TypeError('invalid report case counts');
    var statuses = ids.map(function (id) {
      var value = input.cases[id];
      if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new TypeError('report case status must be an object');
      }
      return value;
    });
    var executions = statuses.map(function (row) { return row.execution; });
    var measurements = statuses.map(function (row) { return row.measurement; });
    var deliveries = statuses.map(function (row) { return row.delivery; });
    var caseVerdicts = statuses.map(function (row) { return row.verdict; });
    var missing = Math.max(0, planned - ids.length - excluded);
    var reasons = [];
    if (!ids.length) reasons.push('No normalized cases available');
    if (excluded) reasons.push('Excluded or unreadable runs: ' + excluded);
    if (missing) reasons.push('Planned cases without evidence: ' + missing);
    if (input.analysis_ready !== true) reasons.push('Shared analysis is unavailable');
    if (input.comparison_eligible === false) reasons.push('Independent comparison eligibility is unverified');
    var execution = null;
    if (executions.indexOf('failed') !== -1) execution = 'failed';
    else if (executions.indexOf('stopped') !== -1) execution = 'stopped';
    else if (executions.indexOf('unsupported') !== -1) execution = 'unsupported';
    else if (executions.indexOf('skipped') !== -1) execution = 'skipped';
    else if (!excluded && !missing && ids.length && executions.every(function (value) { return value === 'completed'; })) {
      execution = 'completed';
    }
    var measurement = !ids.length || input.analysis_ready !== true || excluded || missing ||
      measurements.indexOf('invalid') !== -1 ? 'invalid' :
      (ids.length && measurements.every(function (value) { return value === 'valid'; }) ? 'valid' : 'exploratory');
    var delivery = !ids.length || excluded || missing ? 'unknown' :
      deliveries.indexOf('pending') !== -1 ? 'pending' :
      deliveries.some(function (value) { return value !== 'confirmed' && value !== 'not_required'; }) ? 'unknown' :
      deliveries.indexOf('confirmed') !== -1 ? 'confirmed' : 'not_required';
    if (execution !== 'completed') reasons.push('Report execution is not fully completed');
    if (measurement !== 'valid') reasons.push('Report measurement validity is unverified');
    if (delivery === 'pending') reasons.push('Report delivery remains pending');
    else if (delivery === 'unknown') reasons.push('Report delivery completion is unverified');
    var evaluation = input.acceptance ? evaluateAcceptance(input.acceptance) : null;
    var unresolvedCaseVerdict = caseVerdicts.some(function (value) { return value !== 'not_applicable'; });
    if (unresolvedCaseVerdict && !evaluation) reasons.push('Case verdicts require a shared threshold evaluation');
    var claimedVersion = typeof input.threshold_version === 'string' && input.threshold_version.trim() ?
      input.threshold_version.trim() : null;
    var version = evaluation ? evaluation.threshold_version : claimedVersion;
    if (!evaluation) reasons.push(version ? 'Versioned threshold evaluation is unavailable' :
      'No versioned acceptance thresholds configured');
    else reasons.push.apply(reasons, evaluation.reasons);
    var acceptanceMismatch = evaluation &&
      (Object.keys(evaluation.cases).sort().join('\u0000') !== ids.sort().join('\u0000') ||
       (claimedVersion && claimedVersion !== evaluation.threshold_version) ||
       ids.some(function (id) {
         var accepted = input.acceptance.cases[id] && input.acceptance.cases[id].status;
         return !accepted || ['execution', 'measurement', 'delivery'].some(function (key) {
           return accepted[key] !== input.cases[id][key];
         });
       }));
    if (acceptanceMismatch) reasons.push('Acceptance case set or claimed threshold version differs from the report');
    var blocked = execution !== 'completed' || measurement !== 'valid' ||
      (delivery !== 'confirmed' && delivery !== 'not_required') ||
      input.comparison_eligible === false || acceptanceMismatch ||
      (!evaluation && unresolvedCaseVerdict);
    return {execution: execution, measurement: measurement, delivery: delivery,
      verdict: evaluation ? (blocked ? 'inconclusive' : evaluation.verdict) :
        (version || blocked ? 'inconclusive' : 'not_applicable'),
      threshold_version: version, planned_count: planned, normalized_count: ids.length,
      excluded_count: excluded, reasons: reasons,
      acceptance_evaluation: evaluation};
  }

  function stableStringify(value) {
    if (Array.isArray(value)) return '[' + value.map(stableStringify).join(',') + ']';
    if (value && typeof value === 'object') {
      return '{' + Object.keys(value).sort().map(function (key) {
        return JSON.stringify(key) + ':' + stableStringify(value[key]);
      }).join(',') + '}';
    }
    return JSON.stringify(value);
  }

  function contractPairReasons(pairs) {
    if (!pairs || typeof pairs !== 'object' || Array.isArray(pairs)) {
      throw new TypeError('contractPairReasons requires a case-to-pair object');
    }
    var baseKeys = ['version', 'cpu_total_denominator', 'resource_phase', 'resource_aggregation',
      'scheduler', 'sample_unit', 'event_count_scope', 'throughput_window',
      'warmup_seconds', 'drain_seconds', 'workload_revision'];
    var cocosKeys = ['collector_version', 'execution_model', 'producer_count',
      'max_inflight_samples', 'http_fixture'];
    function validField(key, value) {
      if (key === 'version') return value === 1;
      if (key === 'warmup_seconds' || key === 'drain_seconds') return finite(value) && value >= 0;
      if (key === 'producer_count' || key === 'max_inflight_samples') return finite(value) && value > 0;
      if (key === 'http_fixture') return value !== null && value !== undefined &&
        (typeof value !== 'string' || value.length > 0);
      return typeof value === 'string' && value.length > 0;
    }
    var result = {};
    Object.keys(pairs).forEach(function (caseID) {
      var pair = pairs[caseID];
      if (!pair || typeof pair !== 'object' || Array.isArray(pair)) {
        throw new TypeError('contract pair must contain current and reference runs');
      }
      var a = pair.current && typeof pair.current === 'object' ? pair.current : {};
      var b = pair.reference && typeof pair.reference === 'object' ? pair.reference : {};
      function contract(run) {
        if (run.measurement_contract && typeof run.measurement_contract === 'object' &&
            !Array.isArray(run.measurement_contract)) return run.measurement_contract;
        var platform = run.platform === undefined ? 'android' : run.platform;
        return {version: 0, collector_version: 'unrecorded',
          resource_phase: platform === 'android' ? 'unrecorded' : 'measured',
          resource_aggregation: platform === 'android' ? 'legacy_arithmetic' : 'duration_weighted',
          scheduler: 'legacy_platform_specific',
          timing_provenance: 'inferred_from_legacy_platform_implementation; source_revision_unrecorded'};
      }
      var left = contract(a), right = contract(b), reasons = [];
      if (left.version !== 1 || right.version !== 1) {
        reasons.push('Missing or unsupported measurement contract; legacy runs are exploratory');
      }
      baseKeys.forEach(function (key) {
        if (!Object.prototype.hasOwnProperty.call(left, key) ||
            !validField(key, left[key]) || !validField(key, right[key]) ||
            left[key] !== right[key]) {
          reasons.push('Different or missing measurement contract ' + key);
        }
      });
      if (a.platform === 'cocos' || b.platform === 'cocos') {
        cocosKeys.forEach(function (key) {
          var hasLeft = Object.prototype.hasOwnProperty.call(left, key);
          var hasRight = Object.prototype.hasOwnProperty.call(right, key);
          // Older exploratory Cocos exports omit both sides. Preserve their
          // historical comparison while rejecting a mismatch or invalid value.
          if (left[key] !== right[key] ||
              (hasLeft && !validField(key, left[key])) ||
              (hasRight && !validField(key, right[key]))) {
            reasons.push('Different Cocos measurement contract ' + key);
          }
        });
      }
      ['build_type', 'build_identity', 'sdk_version'].forEach(function (key) {
        if (!a[key] || a[key] !== b[key]) reasons.push('Different or missing ' + key);
      });
      ['thermal_state', 'low_power_mode'].forEach(function (key) {
        var ae = a.environment && typeof a.environment === 'object' ? a.environment : {};
        var be = b.environment && typeof b.environment === 'object' ? b.environment : {};
        if (!Object.prototype.hasOwnProperty.call(ae, key) ||
            !Object.prototype.hasOwnProperty.call(be, key)) {
          reasons.push('Missing initial environment ' + key);
        }
      });
      function devicePresent(run) {
        if (typeof run.device_present === 'boolean') return run.device_present;
        return !!run.device && typeof run.device === 'object' &&
          !Array.isArray(run.device) && Object.keys(run.device).length > 0;
      }
      if (!devicePresent(a)) reasons.push('Device identity is unrecorded');
      if (!devicePresent(b)) reasons.push('Device identity is unrecorded');
      function workloadFingerprint(run) {
        if (typeof run.workload_fingerprint === 'string') return run.workload_fingerprint;
        var requested = run.requested_config && typeof run.requested_config === 'object' ? run.requested_config : {};
        var workload = requested.workload && typeof requested.workload === 'object' ? requested.workload : {};
        var selected = {};
        Object.keys(workload).forEach(function (key) {
          if (key !== 'scenarios' && key !== 'repetitions') selected[key] = workload[key];
        });
        return stableStringify(selected);
      }
      if (workloadFingerprint(a) !== workloadFingerprint(b)) {
        reasons.push('Different requested workload payload or timing');
      }
      result[caseID] = {reasons: reasons};
    });
    return result;
  }

  function strictPairPrerequisites(pairs) {
    if (!pairs || typeof pairs !== 'object' || Array.isArray(pairs)) {
      throw new TypeError('strictPairPrerequisites requires a case-to-pair object');
    }
    var result = {};
    Object.keys(pairs).forEach(function (caseID) {
      var pair = pairs[caseID];
      if (!pair || typeof pair !== 'object' || Array.isArray(pair) ||
          (pair.kind !== 'sdk_total' && pair.kind !== 'replay_increment')) {
        throw new TypeError('strict pair requires a supported comparison kind');
      }
      var current = pair.current && typeof pair.current === 'object' ? pair.current : {};
      var reference = pair.reference && typeof pair.reference === 'object' ? pair.reference : {};
      var dimensions = statusDimensions({current: current, reference: reference});
      var reasons = [];
      [['Current', dimensions.current, 'confirmed'],
        ['Reference', dimensions.reference, pair.kind === 'sdk_total' ? 'not_required' : 'confirmed']]
        .forEach(function (item) {
          var label = item[0], status = item[1], requiredDelivery = item[2];
          if (status.execution !== 'completed') reasons.push(label + ' execution is not completed');
          if (status.measurement !== 'valid') reasons.push(label + ' measurement validity is unverified');
          if (status.delivery !== requiredDelivery) {
            reasons.push(label + ' delivery is not verified as ' + requiredDelivery);
          }
        });
      [current, reference].forEach(function (side) {
        if (side.run && (side.run.cache_isolation === 'preserved' ||
            side.run.execution_policy === 'exploratory_preserved_storage_v1')) {
          reasons.push('Preserved SDK storage permits exploratory differences only; strict cache isolation is unverified');
        }
      });
      var a = current.workload_definition || (current.run && current.run.workload_definition);
      var b = reference.workload_definition || (reference.run && reference.run.workload_definition);
      if (!a || !b || typeof a !== 'object' || typeof b !== 'object' ||
          Array.isArray(a) || Array.isArray(b) || a.schema_version !== 1 || b.schema_version !== 1) {
        reasons.push('Versioned workload definition is unavailable');
      } else {
        var left = typeof current.workload_definition_fingerprint === 'string'
          ? current.workload_definition_fingerprint : stableStringify(a);
        var right = typeof reference.workload_definition_fingerprint === 'string'
          ? reference.workload_definition_fingerprint : stableStringify(b);
        if (left !== right) reasons.push('Versioned workload definitions differ');
      }
      result[caseID] = {reasons: reasons};
    });
    return result;
  }

  function pairIdentityReasons(pairs) {
    if (!pairs || typeof pairs !== 'object' || Array.isArray(pairs)) {
      throw new TypeError('pairIdentityReasons requires a case-to-pair object');
    }
    var result = {};
    Object.keys(pairs).forEach(function (caseID) {
      var pair = pairs[caseID];
      if (!pair || typeof pair !== 'object' || Array.isArray(pair) ||
          (pair.kind !== 'sdk_total' && pair.kind !== 'replay_increment')) {
        throw new TypeError('identity pair requires a supported comparison kind');
      }
      var a = pair.current && pair.current.run && typeof pair.current.run === 'object'
        ? pair.current.run : {};
      var b = pair.reference && pair.reference.run && typeof pair.reference.run === 'object'
        ? pair.reference.run : {};
      var reasons = [];
      if (pair.kind === 'sdk_total') {
        if (a.baseline_run_id && a.baseline_run_id !== b.run_id) {
          reasons.push('Reference differs from recorded baseline run identity');
        }
        if (b.scenario !== 'baseline') reasons.push('Reference is not an SDK-off baseline');
        if (a.platform === 'cocos' && a.baseline_case_id && a.baseline_case_id !== b.matrix_case_id) {
          reasons.push('Reference differs from the recorded baseline case identity');
        }
      } else if ((a.baseline_case_id || b.baseline_case_id) &&
                 a.baseline_case_id !== b.baseline_case_id) {
        reasons.push('Replay control belongs to another baseline case or repetition');
      }
      function settledProcess(run) {
        var boundary = run.process_boundary || {}, isolation = run.isolation_evidence || {};
        var cocosInitial = run.platform === 'cocos' && run.scenario === 'baseline' &&
          run.execution_policy === 'exploratory_preserved_storage_v1' &&
          run.cache_isolation === 'fresh_install' && boundary.previous_run_id === null;
        return (run.platform === 'ios' || run.platform === 'android' ||
          (run.platform === 'cocos' && run.execution_policy === 'exploratory_preserved_storage_v1')) &&
          (run.cache_isolation === 'preserved' || cocosInitial) &&
          boundary.version === 1 && boundary.policy === 'settled_preserved_process_v1' &&
          boundary.history_settled === true && boundary.sdk_storage_retained === true &&
          isolation.version === 1 && isolation.sdk_initialized_before_run === false &&
          isolation.performance_runs_in_process === 1 && !!isolation.launch_id &&
          boundary.launch_id === isolation.launch_id;
      }
      var settledPair = pair.kind === 'sdk_total' && settledProcess(a) && settledProcess(b) &&
        !!b.run_id && a.process_boundary.previous_run_id === b.run_id &&
        a.isolation_evidence.launch_id !== b.isolation_evidence.launch_id;
      var cocosSettledPair = a.platform === 'cocos' && b.platform === 'cocos' &&
        settledProcess(a) && settledProcess(b) && !!b.run_id &&
        a.isolation_evidence.launch_id !== b.isolation_evidence.launch_id &&
        (pair.kind === 'sdk_total' ? a.baseline_run_id === b.run_id :
          a.replay_control_run_id === b.run_id && a.process_boundary.previous_run_id === b.run_id);
      settledPair = settledPair || cocosSettledPair;
      var carryover = [a, b].some(function (run) {
        return (run.process_boundary || {}).policy === 'forced_preserved_process_v1';
      });
      if (carryover) reasons.push('Previous SDK uploads may affect this run; excluded from isolated overhead and acceptance');
      if (!carryover && !settledPair && (a.cache_isolation !== 'fresh_install' || b.cache_isolation !== 'fresh_install')) {
        reasons.push('SDK cache isolation is unverified; use fresh installations for paired runs');
      }
      result[caseID] = {reasons: reasons};
    });
    return result;
  }

  function pairWorkloadReasons(pairs) {
    if (!pairs || typeof pairs !== 'object' || Array.isArray(pairs)) {
      throw new TypeError('pairWorkloadReasons requires a case-to-pair object');
    }
    var result = {};
    var workloadKeys = ['rate_per_second', 'thread_count', 'enable_log',
      'enable_rum', 'enable_trace', 'duration_seconds'];
    function present(data, key) { return Object.prototype.hasOwnProperty.call(data, key); }
    function equal(a, b) {
      if (a === '@invalid-nonfinite' || b === '@invalid-nonfinite') return false;
      return stableStringify(a === undefined ? null : a) ===
        stableStringify(b === undefined ? null : b);
    }
    Object.keys(pairs).forEach(function (caseID) {
      var pair = pairs[caseID];
      if (!pair || typeof pair !== 'object' || Array.isArray(pair) ||
          (pair.kind !== 'sdk_total' && pair.kind !== 'replay_increment')) {
        throw new TypeError('workload pair requires a supported comparison kind');
      }
      var current = pair.current && typeof pair.current === 'object' ? pair.current : {};
      var reference = pair.reference && typeof pair.reference === 'object' ? pair.reference : {};
      var a = current.run && typeof current.run === 'object' ? current.run : {};
      var b = reference.run && typeof reference.run === 'object' ? reference.run : {};
      var ac = a.config && typeof a.config === 'object' ? a.config : {};
      var bc = b.config && typeof b.config === 'object' ? b.config : {};
      var reasons = [], strictReasons = [];
      workloadKeys.forEach(function (key) {
        if (!present(ac, key) || !equal(ac[key], bc[key])) {
          reasons.push('Different or missing workload ' + key);
        }
      });
      var am = a.requested_config && a.requested_config.measurement || {};
      var bm = b.requested_config && b.requested_config.measurement || {};
      if (!finite(am.sample_interval_ms) || am.sample_interval_ms <= 0 ||
          am.sample_interval_ms !== bm.sample_interval_ms) {
        reasons.push('Different or missing measurement sample interval');
      }
      var needsHTTP = ac.enable_rum === true || bc.enable_rum === true;
      if (needsHTTP) {
        var aid = a.http_workload_id, bid = b.http_workload_id;
        if (!aid || !bid) reasons.push('HTTP workload identity not recorded');
        var uncontrolled = a.http_workload_uncontrolled === true ||
          (typeof aid === 'string' && (aid === 'unverified' || aid === 'unknown' ||
            aid.indexOf('uncontrolled_public_response') !== -1));
        if (uncontrolled) reasons.push('Public HTTP response is not a controlled workload fixture');
        var ad = current.workload_definition || a.workload_definition;
        var bd = reference.workload_definition || b.workload_definition;
        if (ad && typeof ad === 'object' && !Array.isArray(ad) &&
            !equal(ad.http_fixture_id, aid)) {
          strictReasons.push('Current workload fixture definition does not match its run identity');
        }
        if (bd && typeof bd === 'object' && !Array.isArray(bd) &&
            !equal(bd.http_fixture_id, bid)) {
          strictReasons.push('Reference workload fixture definition does not match its run identity');
        }
      }
      var as = current.summary && typeof current.summary === 'object' ? current.summary : {};
      var bs = reference.summary && typeof reference.summary === 'object' ? reference.summary : {};
      if (!workloadCompleted(as.status, as.workload_status) || !workloadCompleted(bs.status, bs.workload_status)) {
        reasons.push('Both runs must be completed');
      }
      result[caseID] = {reasons: reasons, strict_reasons: strictReasons};
    });
    return result;
  }

  function pairContextReasons(pairs) {
    if (!pairs || typeof pairs !== 'object' || Array.isArray(pairs)) {
      throw new TypeError('pairContextReasons requires a case-to-pair object');
    }
    var result = {};
    var required = ['platform', 'native_platform', 'device'];
    var optional = ['engine', 'creator_version', 'scene_hash', 'build_type', 'http_workload_id'];
    function present(data, key) { return Object.prototype.hasOwnProperty.call(data, key); }
    function equal(a, b) {
      if (a === '@invalid-nonfinite' || b === '@invalid-nonfinite') return false;
      return stableStringify(a === undefined ? null : a) ===
        stableStringify(b === undefined ? null : b);
    }
    Object.keys(pairs).forEach(function (caseID) {
      var pair = pairs[caseID];
      if (!pair || typeof pair !== 'object' || Array.isArray(pair) ||
          (pair.kind !== 'sdk_total' && pair.kind !== 'replay_increment')) {
        throw new TypeError('context pair requires a supported comparison kind');
      }
      var a = pair.current && pair.current.run && typeof pair.current.run === 'object'
        ? pair.current.run : {};
      var b = pair.reference && pair.reference.run && typeof pair.reference.run === 'object'
        ? pair.reference.run : {};
      var reasons = [];
      required.forEach(function (key) {
        if (!present(a, key) || !equal(a[key], b[key])) reasons.push('Different or missing ' + key);
      });
      optional.forEach(function (key) {
        if (!equal(a[key], b[key])) reasons.push('Different ' + key);
      });
      var ae = a.environment && typeof a.environment === 'object' ? a.environment : {};
      var be = b.environment && typeof b.environment === 'object' ? b.environment : {};
      if (!equal(ae.thermal_state, be.thermal_state)) reasons.push('Initial thermal state differs');
      if (!equal(ae.low_power_mode, be.low_power_mode)) reasons.push('Initial low power mode differs');
      result[caseID] = {reasons: reasons};
    });
    return result;
  }

  function replayPairReasons(pairs) {
    if (!pairs || typeof pairs !== 'object' || Array.isArray(pairs)) {
      throw new TypeError('replayPairReasons requires a case-to-pair object');
    }
    var result = {};
    function present(value) {
      if (!value) return false;
      if (Array.isArray(value)) return value.length > 0;
      if (typeof value === 'object') return Object.keys(value).length > 0;
      return true;
    }
    function equal(a, b) {
      if (a === '@invalid-nonfinite' || b === '@invalid-nonfinite') return false;
      return stableStringify(a === undefined ? null : a) ===
        stableStringify(b === undefined ? null : b);
    }
    function applied(run) {
      if (run.sdk_projection && typeof run.sdk_projection === 'object') return run.sdk_projection;
      var effective = run.effective_config && typeof run.effective_config === 'object'
        ? run.effective_config : {};
      var sdk = effective.sdk && typeof effective.sdk === 'object' ? effective.sdk : {};
      var withoutReplay = {};
      Object.keys(sdk).forEach(function (key) {
        if (key !== 'replay') withoutReplay[key] = sdk[key];
      });
      return {replay_truthy: present(sdk.replay),
        replay_key_present: Object.prototype.hasOwnProperty.call(sdk, 'replay'),
        nonempty: present(sdk), other_fingerprint: stableStringify(withoutReplay),
        full_fingerprint: stableStringify(sdk)};
    }
    Object.keys(pairs).forEach(function (caseID) {
      var pair = pairs[caseID];
      if (!pair || typeof pair !== 'object' || Array.isArray(pair) ||
          (pair.kind !== 'sdk_total' && pair.kind !== 'replay_increment')) {
        throw new TypeError('Replay pair requires a supported comparison kind');
      }
      if (pair.kind !== 'replay_increment') {
        result[caseID] = {reasons: []};
        return;
      }
      var a = pair.current && pair.current.run && typeof pair.current.run === 'object'
        ? pair.current.run : {};
      var b = pair.reference && pair.reference.run && typeof pair.reference.run === 'object'
        ? pair.reference.run : {};
      var reasons = [];
      if (a.platform !== 'cocos' || b.platform !== 'cocos') {
        reasons.push('Replay increment requires Cocos runs');
      }
      if ((a.scenario !== 'sdk_light' && a.scenario !== 'sdk_medium') || a.scenario !== b.scenario) {
        reasons.push('Replay control must use the same SDK-enabled scenario');
      }
      [[a, true], [b, false]].forEach(function (item) {
        var run = item[0], enabled = item[1];
        var requested = run.requested_config && typeof run.requested_config === 'object'
          ? run.requested_config : {};
        var config = run.config && typeof run.config === 'object' ? run.config : {};
        if (requested.replay_enabled !== enabled || config.enable_session_replay !== enabled) {
          reasons.push('Replay on/off switches are missing or inconsistent');
        }
      });
      var exploratoryWithoutGate = a.execution_policy === 'exploratory_preserved_storage_v1' &&
        b.execution_policy === a.execution_policy && present(a.acceptance_gate) &&
        equal(a.acceptance_gate, b.acceptance_gate) &&
        !present(a.ios_gate_evidence_digest) && !present(b.ios_gate_evidence_digest);
      ['sdk_versions', 'sdk_version', 'session_replay_version', 'ios_gate_evidence_digest']
        .forEach(function (key) {
          if (key === 'ios_gate_evidence_digest' && exploratoryWithoutGate) return;
          if (!present(a[key]) || !equal(a[key], b[key])) {
            reasons.push('Different or missing Replay control ' + key);
          }
        });
      var ar = a.requested_config && typeof a.requested_config === 'object' ? a.requested_config : {};
      var br = b.requested_config && typeof b.requested_config === 'object' ? b.requested_config : {};
      ['sdk_config', 'engine', 'workload', 'measurement'].forEach(function (key) {
        if (!present(ar[key]) || !equal(ar[key], br[key])) {
          reasons.push('Different or missing requested ' + key + ' for Replay control');
        }
      });
      var left = applied(a), right = applied(b);
      if (!left.replay_truthy || right.replay_key_present || !right.nonempty) {
        reasons.push('Applied Replay configuration does not prove on/off control');
      }
      if (left.other_fingerprint === '@invalid-nonfinite' ||
          right.full_fingerprint === '@invalid-nonfinite' ||
          left.other_fingerprint !== right.full_fingerprint) {
        reasons.push('Applied SDK settings differ beyond Replay');
      }
      result[caseID] = {reasons: reasons};
    });
    return result;
  }

  // Count transmitted Log/RUM records, never generated calls or Replay files.
  // The pinned exporters omit a batch/attempt join key. Only complete, strictly
  // serial batch -> start -> successful end sequences are reconstructable.
  function uploadedEvents(input) {
    var run = input.run || {}, envelope = input.envelope || {}, summary = envelope.summary || {};
    var events = input.events, channels = {}, total = 0;
    var result = {value: null, status: 'unavailable', unit: 'events',
      scope: 'log_rum_successful_records_whole_session', phase: 'whole_session',
      source: 'sdk-diagnostics/events.jsonl', method: 'pinned_serial_batch_success_v1',
      channels: channels, reason: null};
    function unavailable(reason) { result.reason = reason; return result; }
    if (run.scenario === 'baseline') {
      result.status = 'not_required';
      return unavailable('SDK not initialized for this baseline');
    }
    if (!input.error && !envelope.schema_version && (!events || !events.length) &&
        input.complete_case_count === 1 && Number.isSafeInteger(input.legacy_count) && input.legacy_count >= 0) {
      result.value = input.legacy_count; result.status = 'legacy';
      result.scope = 'legacy_recorded_scope_unverified'; result.phase = 'unknown';
      result.source = 'stress.jsonl uploaded_count'; result.method = 'recorded_value';
      result.reason = 'Legacy recorded count; channel and phase scope unverified';
      return result;
    }
    if (!((run.platform === 'android' && run.sdk_version === '1.7.6-alpha08') ||
          (run.platform === 'ios' && run.sdk_version === '1.6.8-alpha.8')) ||
        (run.framework && run.framework !== 'native'))
      return unavailable('SDK batch association is not verified for this version');
    if (input.complete_case_count !== 1)
      return unavailable('Whole-session uploads cannot be assigned to multiple cases');
    if (input.error || envelope.error || summary.last_error || envelope.schema_version !== 1 ||
        !run.run_id || envelope.run_id !== run.run_id || summary.schema_version !== 1 ||
        !summary.session_id || summary.platform !== run.platform)
      return unavailable('Missing or mismatched diagnostic export');
    if (!Array.isArray(events) || summary.state !== 'stopped' ||
        !finite(summary.started_ms) || !finite(summary.updated_ms) || summary.updated_ms < summary.started_ms ||
        !summary.counters || typeof summary.counters !== 'object' ||
        !(summary.incomplete === false || summary.incomplete === 0) ||
        summary.omitted_records !== 0 || summary.pending_records !== 0 ||
        summary.in_flight_uploads !== 0 || summary.records !== events.length)
      return unavailable('Incomplete diagnostic event stream');
    if (events.some(function (event) {
      return !event || event.schema_version !== 1 || event.session_id !== summary.session_id ||
        !finite(event.time_ms) || event.time_ms < summary.started_ms || event.time_ms > summary.updated_ms;
    })) return unavailable('Diagnostic event identity or time mismatch');
    var counters = summary.counters || {}, seen = Object.create(null);
    ['log', 'rum'].forEach(function (channel) {
      var batch = null, attempt = null, count = 0, batches = 0, lastTime = -Infinity, reason = null;
      events.filter(function (event) { return event.channel === channel; }).forEach(function (event) {
        if (reason) return;
        if (event.time_ms < lastTime) { reason = 'Non-monotonic diagnostic events'; return; }
        lastTime = event.time_ms;
        if (event.event_type === 'retry' || event.event_type === 'discard') {
          reason = 'Retries or discarded records require explicit batch identity';
        } else if (event.event_type === 'batch') {
          if (batch !== null || !Number.isSafeInteger(event.count) || event.count <= 0)
            reason = 'Ambiguous or invalid upload batch';
          else batch = event.count;
        } else if (event.event_type === 'upload_start') {
          if (batch === null || attempt !== null || typeof event.attempt_id !== 'string' ||
              !event.attempt_id || seen[event.attempt_id]) reason = 'Unmatched or concurrent upload attempt';
          else { attempt = event.attempt_id; seen[attempt] = true; }
        } else if (event.event_type === 'upload_end') {
          if (batch === null || attempt === null || event.attempt_id !== attempt)
            reason = 'Unmatched upload completion';
          else if (event.outcome !== 'success' || !finite(event.status_code) ||
                   event.status_code < 200 || event.status_code >= 300 || event.transport_error)
            reason = 'Failed upload requires explicit batch identity';
          else { count += batch; batches++; batch = null; attempt = null; }
        }
      });
      if (!reason && (batch !== null || attempt !== null)) reason = 'Unfinished upload batch';
      if (!reason && (!Number.isSafeInteger(count) ||
          (counters[channel + '.batch.count'] || 0) !== count ||
          (counters[channel + '.batch.observations'] || 0) !== batches ||
          (counters[channel + '.upload_end.observations'] || 0) !== batches ||
          (counters[channel + '.upload_end.success'] || 0) !== batches))
        reason = 'Diagnostic counters disagree with event stream';
      channels[channel] = {value: reason ? null : count, successful_requests: batches, reason: reason};
      total += count;
    });
    var reasons = Object.keys(channels).filter(function (key) { return channels[key].reason; });
    if (reasons.length) return unavailable(reasons.map(function (key) { return key + ': ' + channels[key].reason; }).join('; '));
    if (!Number.isSafeInteger(total)) return unavailable('Invalid uploaded event total');
    result.value = total; result.status = 'available';
    return result;
  }

  return {version: 1, uploadedEvents: uploadedEvents, weightedMetrics: weightedMetrics, frameTimings: frameTimings,
    durationStatistics: durationStatistics,
    repeatedMetrics: repeatedMetrics,
    pairedDeltas: pairedDeltas, statusDimensions: statusDimensions,
    workloadValidity: workloadValidity, workloadThroughput: workloadThroughput,
    evaluateAcceptance: evaluateAcceptance, reportStatus: reportStatus,
    contractPairReasons: contractPairReasons, strictPairPrerequisites: strictPairPrerequisites,
    pairIdentityReasons: pairIdentityReasons, pairWorkloadReasons: pairWorkloadReasons,
    pairContextReasons: pairContextReasons, replayPairReasons: replayPairReasons};
}());

if (typeof module !== 'undefined' && module.exports) module.exports = FTPerfReportCore;
