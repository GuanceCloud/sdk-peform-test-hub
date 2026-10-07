'use strict';
var core = require('./report_core.js');
var input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', function (chunk) { input += chunk; });
process.stdin.on('end', function () {
  try {
    var request = JSON.parse(input);
    var metrics;
    if (request.operation === 'compatibility_cases') {
      metrics = {report: core.compatibilityCases(request.rows)};
    } else if (request.operation === 'uploaded_events') {
      metrics = {report: core.uploadedEvents(request.input)};
    } else if (request.operation === 'weighted_metrics') {
      metrics = core.weightedMetrics(request.rows, request.keys);
    } else if (request.operation === 'cpu_timeline') {
      metrics = core.cpuTimeline(request.rows, request.keys);
    } else if (request.operation === 'frame_timings') {
      metrics = core.frameTimings(request.cases);
    } else if (request.operation === 'duration_statistics') {
      metrics = core.durationStatistics(request.cases);
    } else if (request.operation === 'repeated_metrics') {
      metrics = core.repeatedMetrics(request.series);
    } else if (request.operation === 'paired_deltas') {
      metrics = core.pairedDeltas(request.pairs);
    } else if (request.operation === 'status_dimensions') {
      metrics = core.statusDimensions(request.cases);
    } else if (request.operation === 'workload_validity') {
      metrics = core.workloadValidity(request.cases);
    } else if (request.operation === 'workload_throughput') {
      metrics = core.workloadThroughput(request.cases);
    } else if (request.operation === 'report_status') {
      metrics = {report: core.reportStatus(request.input)};
    } else if (request.operation === 'report_assessment') {
      metrics = {report: core.reportAssessment(request.input)};
    } else if (request.operation === 'evaluate_acceptance') {
      metrics = {report: core.evaluateAcceptance(request.input)};
    } else if (request.operation === 'contract_pair_reasons') {
      metrics = core.contractPairReasons(request.pairs);
    } else if (request.operation === 'strict_pair_prerequisites') {
      metrics = core.strictPairPrerequisites(request.pairs);
    } else if (request.operation === 'pair_identity_reasons') {
      metrics = core.pairIdentityReasons(request.pairs);
    } else if (request.operation === 'pair_workload_reasons') {
      metrics = core.pairWorkloadReasons(request.pairs);
    } else if (request.operation === 'pair_context_reasons') {
      metrics = core.pairContextReasons(request.pairs);
    } else if (request.operation === 'replay_pair_reasons') {
      metrics = core.replayPairReasons(request.pairs);
    } else {
      throw new Error('unsupported report operation');
    }
    process.stdout.write(JSON.stringify({version: core.version, metrics: metrics}));
  } catch (error) {
    process.stderr.write(String(error.message || error) + '\n');
    process.exitCode = 1;
  }
});
