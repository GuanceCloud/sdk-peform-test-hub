"""Validate native-identity-bound RVI IP packet observations for shared reports."""
import hashlib
import json
import math
import re


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def load_rvi_network(run_dir, run):
    root = run_dir/'rvi-network'
    if not root.exists():
        return None
    try:
        metadata = json.loads((root/'metadata.json').read_text())
        body = (root/'packets.jsonl').read_bytes()
        isolation = run.get('isolation_evidence') or {}
        if (metadata.get('schema_version') != 1 or metadata.get('collector') != 'ios_rvi_pktap_v1'
                or metadata.get('run_id') != run.get('run_id') or metadata.get('scope') != 'process'
                or metadata.get('byte_layer') != 'ip_packet' or metadata.get('interfaces') != 'physical_en_pdp_ip'
                or metadata.get('payload_saved') is not False or (run.get('device') or {}).get('simulator') is not False
                or not isolation.get('launch_id') or metadata.get('launch_id') != isolation['launch_id']
                or type(metadata.get('pid')) is not int or metadata['pid'] <= 0
                or metadata['pid'] != isolation.get('process_id') or metadata.get('bundle_id') != run.get('package')
                or metadata.get('rate_window_ms') != 1000 or not re.fullmatch(r'[A-Fa-f0-9-]{16,64}',metadata.get('udid',''))
                or hashlib.sha256(body).hexdigest() != metadata.get('packets_sha256')):
            raise ValueError('Invalid RVI run/launch/PID identity, packet digest or byte scope')
        for name in ('run.json','stress.jsonl'):
            if hashlib.sha256((run_dir/name).read_bytes()).hexdigest() != metadata.get('native_artifact_sha256',{}).get(name):
                raise ValueError('Native phase or run evidence changed after RVI export')
        start, end = metadata.get('started_ms'), metadata.get('ended_ms')
        if not number(start) or not number(end) or end <= start:
            raise ValueError('Missing RVI capture coverage boundaries')
        elapsed = end-metadata.get('start_request_ms',start)
        if not number(metadata.get('monotonic_duration_ms')) or abs(elapsed-metadata['monotonic_duration_ms'])>100:
            raise ValueError('RVI host clock discontinuity')
        packets = [json.loads(line) for line in body.decode().splitlines() if line]
        executable = metadata.get('executable', 'FTPerfTestApp')
        if not isinstance(executable, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', executable):
            raise ValueError('Invalid RVI executable identity')
        names = {executable, executable[:16], executable[:15]}
        if len(packets) != metadata.get('packet_count'):
            raise ValueError('RVI packet count differs from exported metadata')
        for packet in packets:
            if (packet.get('pid') != metadata['pid'] or packet.get('process_name') not in names
                    or packet.get('direction') not in ('rx','tx') or packet.get('ip_version') not in (4,6)
                    or not number(packet.get('time_ms')) or not start-500 <= packet['time_ms'] <= end+500
                    or type(packet.get('ip_bytes')) is not int or packet['ip_bytes'] < (20 if packet['ip_version']==4 else 40)
                    or not re.fullmatch(r'(?:en|pdp_ip)\d+',packet.get('interface',''))):
                raise ValueError('Invalid RVI packet metadata, attribution or timestamp')
        return {'metadata': metadata, 'packets': sorted(packets,key=lambda p:p['time_ms'])}
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as error:
        return {'error':str(error)}


def rvi_network_window(evidence, stress, case_id, run_id, *, traffic_phase='measured'):
    if traffic_phase not in ('measured','measured_and_drain'):
        raise ValueError('Unsupported RVI traffic phase')
    metric = {'value':None,'status':'unavailable','unit':'bytes','scope':'process','byte_layer':'ip_packet',
              'collector':'ios_rvi_pktap_v1','phase':traffic_phase,'source':'rvi-network/packets.jsonl',
              'method':'sum_attributed_IP_packet_lengths','coverage_ms':0,'sample_count':0}
    rate = {'avg':None,'max':None,'scope':'process','sample_count':0,'coverage_ms':0,
            'peak_method':'complete_nonoverlapping_1000ms_packet_windows'}
    if evidence.get('error'):
        metric['reason']=evidence['error'];return metric,rate
    events=[x for x in stress if x.get('run_id',run_id)==run_id and x.get('case_id',x.get('scenario'))==case_id]
    starts=[x for x in events if x.get('measurement_phase')=='measured' and x.get('phase')=='start']
    def ends_drain(event):
        if event.get('phase')=='drain_complete':return True
        # Cocos writes one terminal diagnostic snapshot instead of drain_complete.
        window=event.get('sdk_traffic_window')
        if event.get('phase')!='diagnostics_window' or not isinstance(window,dict):return False
        start,end=window.get('start'),window.get('end')
        return (isinstance(start,dict) and isinstance(end,dict)
                and number(start.get('elapsed_realtime_ms')) and number(end.get('elapsed_realtime_ms'))
                and end['elapsed_realtime_ms']>=start['elapsed_realtime_ms'])
    ends=[x for x in events if x.get('measurement_phase')==('drain' if traffic_phase=='measured_and_drain' else 'measured')
          and (ends_drain(x) if traffic_phase=='measured_and_drain' else x.get('phase')=='complete')]
    if len(starts)!=1 or len(ends)!=1 or not number(starts[0].get('time_ms')) or not number(ends[0].get('time_ms')) or ends[0]['time_ms']<=starts[0]['time_ms']:
        metric['reason']='Missing or invalid unambiguous RVI phase boundaries';return metric,rate
    start,end=starts[0]['time_ms'],ends[0]['time_ms'];meta=evidence['metadata']
    left,right=max(start,meta['started_ms']),min(end,meta['ended_ms'])
    if right<=left:
        metric['reason']='RVI capture does not cover the requested phase';return metric,rate
    packets=[p for p in evidence['packets'] if left<=p['time_ms']<right]
    tx=sum(p['ip_bytes'] for p in packets if p['direction']=='tx');rx=sum(p['ip_bytes'] for p in packets if p['direction']=='rx')
    reasons=[]
    if left>start:reasons.append('RVI capture began after measurement start')
    if right<end:reasons.append('RVI capture stopped before the requested phase ended')
    if meta.get('error'):reasons.append(meta['error'])
    if meta.get('kernel_dropped_packets')!=0:reasons.append('RVI capture has dropped packets or an unknown drop count')
    if meta.get('invalid_packet_lines')!=0:reasons.append('Some captured packet headers could not be parsed')
    duration=right-left;total=tx+rx
    metric.update(value=total,status='partial' if reasons else 'complete',rx_bytes=rx,tx_bytes=tx,
                  requested_start_ms=start,requested_end_ms=end,observed_start_ms=left,observed_end_ms=right,
                  boundary_offsets_ms=[left-start,right-end],
                  coverage_ms=duration,sample_count=len(packets),missing_tail_ms=end-right,
                  reason='; '.join(reasons) or None,interfaces='physical_en_pdp_ip',
                  kernel_dropped_packets=meta.get('kernel_dropped_packets'))
    bins=[0]*int(duration//1000)
    for p in packets:
        index=int((p['time_ms']-left)//1000)
        if index<len(bins):bins[index]+=p['ip_bytes']
    rate.update(avg=total*1000/duration,max=max(bins) if bins else None,
                coverage_ms=duration,sample_count=len(bins))
    return metric,rate
