#!/usr/bin/env python3
"""Generate Android/iOS/Cocos analysis DOCX from raw runs using the shared report model.

Requires python-docx and Pillow for Word output and shared workload charts. HTML/JSON tooling stays dependency-free.
The adjacent .analysis.json preserves complete grouped configuration and metrics.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

from report_presentation import chart_unit, throughput_availability, REPLAY_CAPTURE_NOTE, UPLOAD_ACCEPTANCE_NOTE, sdk_versions_text
from report_details import PHASE_NOTE, PHASE_COLUMNS, phase_resource_rows, CPU_PEAK_COLUMNS, cpu_peak_rows, cocos_pool_availability, workload_budget_keys, ADMISSION_COLUMNS
from generate_matrix_report import THRESHOLDS, chart_case_label, collect_inputs, replay_state, summarize, traffic_repetition_groups, workload_target
from generate_report import METRICS, load_run, numeric, read_json, redact
from report_presentation import (ASSESSMENT_COLUMNS, DEFAULT_ACCEPTANCE_NOTE, assessment_details, assessment_validity_rows,
                                 assessment_rule_rows, status_value, report_reason_text, stress_chart_data, verdict_diagnostics, status_source_text)
from report_sections import SECTIONS
from report_review_context import review_text
from default_acceptance import select_acceptance_policy
from sdk_traffic import matrix_traffic_presentation, evidence_presentation


def tr(lang, en, zh):
    return zh if lang == 'zh' else en


def text(value):
    if value is None:
        return 'N/A'
    if isinstance(value, (dict, list)):
        value = json.dumps(redact(value), ensure_ascii=False, sort_keys=True)
    # XML 1.0 cannot carry arbitrary control bytes from an external run artifact.
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(value))


def number(value):
    if not numeric(value):
        return 'N/A'
    return f'{0 if abs(value) < .0005 else value:.3f}'


METRIC_LABELS = {
    **{f'budget_{key}_{field}': (f'{key} {field}', f'{label} {"计划" if field == "planned" else "完成"}', 'count', 1)
       for key, label in [('steps', '业务步骤'), ('logs', '日志输入'), ('actions', 'Action 输入'), ('views', '页面进入'),
                          ('scrolls', '滚动'), ('http', 'HTTP 请求'), ('images', '网络图片显示'), ('errors', 'Error 输入'),
                          ('moves', '移动'), ('fires', '开火'), ('rounds', '回合切换')]
       for field in ('planned', 'completed')},
    'sample_expired_count': ('Expired input slots', '超期输入', 'count', 1),
    'business_target_count': ('Planned business inputs', '计划业务输入', 'count', 1),
    'business_attempted_count': ('Admitted business inputs', '已准入业务输入', 'count', 1),
    'business_completed_count': ('Completed business inputs (including HTTP)', '已完成业务输入（含 HTTP）', 'count', 1),
    'business_failed_count': ('Failed business inputs', '失败业务输入', 'count', 1),
    'business_expired_count': ('Expired business inputs', '超期业务输入', 'count', 1),
    'business_backpressure_count': ('Business capacity rejected', '业务容量拒绝', 'count', 1),
    'business_phase_closed_count': ('Business inputs not reached before close', '结束前未执行的业务输入', 'count', 1),
    'business_late_count': ('Business inputs delayed over 250 ms', '延迟超过 250 ms 的业务输入', 'count', 1),
    'business_delay_max_ms': ('Maximum business admission delay ms', '最大业务准入延迟 ms', 'ms', 1),
    'pressure_backpressure_count': ('Pressure capacity rejected', '压力容量拒绝', 'count', 1),
    'pressure_expired_count': ('Expired pressure inputs', '超期压力输入', 'count', 1),
    'business_action_count': ('Business actions', '业务 Action', 'count', 1),
    'synthetic_action_count': ('Synthetic actions', '合成 Action', 'count', 1),
    'synthetic_error_count': ('Synthetic errors', '合成 Error 输入', 'count', 1),
    'network_image_displayed_count': ('Network images displayed', '网络图片显示', 'count', 1),
    'schedule_late_count': ('Expired slots skipped', '过期调度跳过', 'count', 1),
    'schedule_delay_max_ms': ('Maximum scheduling delay', '最大调度延迟', 'ms', 1),
    'completed_throughput_ratio': ('Completed throughput / target', '完成吞吐 / 目标吞吐', '%', .01),
    'budget_completion_ratio': ('Lowest operation budget completion', '最低操作预算完成率', '%', .01),
    'memory_java_heap_used_bytes': ('Java heap used', 'Java 堆已用内存', 'MiB', 1048576),
    'memory_native_heap_allocated_bytes': ('Native heap allocated', 'Native 堆已分配内存', 'MiB', 1048576),
    'memory_private_dirty_kb': ('Private dirty memory', '私有脏页内存', 'MiB', 1024),
    'uploaded_count': ('SDK uploaded events (Log + RUM, whole session)', 'SDK 上传事件数（Log + RUM，诊断全程）', 'count', 1),
    'actual_rate_per_second': ('Reported workload rate', '报告负载速率', 'samples/s', 1),
    'issued_rate_per_second': ('Issued workload', '发送负载', 'samples/s', 1),
    'completed_rate_per_second': ('Completed workload', '成功完成负载', 'samples/s', 1),
    **{key: (en, zh, 'count', 1) for key, en, zh in [('game_move_count', 'Game moves', '游戏移动'), ('game_fire_count', 'Game shots', '游戏射击'), ('game_hit_count', 'Game hits', '游戏命中'), ('game_round_start_count', 'Rounds started', '回合开始'), ('game_round_complete_count', 'Rounds completed', '回合完成')]},
    'cocos_scene_update_mean_ms': ('Scene update mean', '场景更新平均耗时', 'ms', 1),
    'cocos_scene_update_window_p99_max_ms': ('Maximum window scene P99', '场景更新窗口 P99 最大值', 'ms', 1),
    'cocos_created_nodes': ('Nodes created', '创建节点数', 'count', 1),
    'cocos_destroyed_nodes': ('Nodes destroyed', '销毁节点数', 'count', 1),
    'cocos_transform_updates': ('Node transform updates', '节点变换次数', 'count', 1),
    'cocos_active_nodes_peak': ('Active nodes peak', '活动节点峰值', 'count', 1),
    'cocos_pool_acquire_count': ('Pool acquisitions', '对象池取用次数', 'count', 1),
    'cocos_pool_release_count': ('Pool returns', '对象池归还次数', 'count', 1),
    'cocos_pool_miss_count': ('Pool misses', '对象池未命中次数', 'count', 1),
    'sample_duration_p95_ms': ('Whole sample P95', '整次 sample P95', 'ms', 1),
    'sample_duration_p99_ms': ('Whole sample P99', '整次 sample P99', 'ms', 1),
    'http_duration_p95_ms': ('HTTP P95', 'HTTP P95', 'ms', 1),
    'http_duration_p99_ms': ('HTTP P99', 'HTTP P99', 'ms', 1),
    'sample_target_count': ('Planned samples', '计划 sample', 'count', 1),
    'sample_attempted_count': ('Issued samples', '发起 sample', 'count', 1),
    'sample_completed_count': ('Completed samples', '完成 sample', 'count', 1),
    'sample_failed_count': ('Failed samples', '失败 sample', 'count', 1),
    'sample_not_started_count': ('Samples not started', '未发起 sample', 'count', 1),
    'sample_backpressure_count': ('Capacity rejected', '容量拒绝次数', 'count', 1),
    'sample_inflight_peak': ('Peak in flight', '在途峰值', 'count', 1),
    'production_duration_ms': ('Production window', '投放窗口', 'ms', 1),
    'throughput_ratio': ('Target completion', '目标完成率', '%', .01),
    'cpu_process_pct_total': ('Process CPU across all cores', '进程 CPU 全核口径', '%', 1),
    'cpu_process_pct_single_core': ('Process CPU single core scale', '进程 CPU 单核口径', '%', 1),
    'memory_phys_footprint_bytes': ('Physical footprint', '物理内存占用 footprint', 'MiB', 1048576),
    'memory_resident_bytes': ('Resident memory', '驻留内存 RSS', 'MiB', 1048576),
    'memory_pss_kb': ('Android PSS', 'Android PSS', 'MiB', 1024),
    'thread_count': ('Threads', '线程数', 'count', 1),
    'fd_count': ('File descriptors', '文件描述符', 'count', 1),
    'disk_sdk_event_cache_bytes': ('SDK event cache occupancy', 'SDK 事件缓存占用', 'bytes', 1),
    'disk_sdk_file_datastore_bytes': ('Android FileDataStore occupancy', 'Android FileDataStore 占用', 'bytes', 1),
    'disk_sdk_database_bytes': ('SDK database and sidecars', 'SDK 数据库及附属文件', 'bytes', 1),
    'disk_run_dir_bytes_growth': ('Run directory growth', '运行目录增长', 'bytes', 1),
    'disk_usable_bytes_min': ('Minimum available disk', '最小可用磁盘空间', 'bytes', 1),
    'replay_capture_attempt_count': ('Capture attempts', '捕获尝试', 'count', 1),
    'replay_image_saved_count': ('Saved images', '保存图片', 'count', 1),
    'replay_capture_skipped_count': ('Skipped captures', '跳过捕获', 'count', 1),
    'replay_skip_approx_static_count': ('Near-static skips', '近似静态跳过', 'count', 1),
    'replay_skip_dedupe_count': ('Duplicate image skips', '重复图片跳过', 'count', 1),
    'replay_capture_outcome_balance': ('Capture outcome balance', '捕获结果窗口差额', 'count', 1),
    'network_process_rx_bytes': ('Process received bytes', '进程接收字节数', 'bytes', 1),
    'network_process_tx_bytes': ('Process transmitted bytes', '进程发送字节数', 'bytes', 1),
    'render_fps': ('Frame callback FPS', '帧回调 FPS', 'FPS', 1),
    'frame_time_p95_ms': ('Callback interval P95', '回调间隔 P95', 'ms', 1),
    'frame_time_p99_ms': ('Callback interval P99', '回调间隔 P99', 'ms', 1),
    'slow_frame_ratio': ('Slow frames', '慢帧比例', '%', .01),
    'sdk_api_duration_p95_ms': ('SDK call groups P95', 'SDK 调用片段耗时 P95', 'ms', 1),
    'sdk_api_duration_p99_ms': ('SDK call groups P99', 'SDK 调用片段耗时 P99', 'ms', 1),
    'replay_saved_fps': ('Replay saved FPS', 'Replay 保存 FPS', 'FPS', 1),
    'replay_observed_saved_fps': ('Replay observed saved FPS', 'Replay 观察窗口保存 FPS', 'FPS', 1),
    'replay_image_mib_per_min': ('Replay image data', 'Replay 图片数据量', 'MiB/min', 1),
    'replay_image_payload_bytes': ('Replay image payload', 'Replay 图片字节数', 'bytes', 1),
    'replay_segment_payload_bytes': ('Replay segment payload', 'Replay 分段字节数', 'bytes', 1),
    'replay_generated_observed_mib_per_min': ('Generated payload / observation window', '观察窗口数据生成速率（非上传）', 'MiB/min', 1),
    'replay_drain_image_payload_bytes': ('Drain image payload', '结束尾段图片字节数', 'bytes', 1),
    'replay_drain_segment_payload_bytes': ('Drain segment payload', '结束尾段分段字节数', 'bytes', 1),
    'replay_upload_bytes': ('Replay upload bytes', 'Replay 实际上传字节数', 'bytes', 1),
}


def metric_info(key, lang):
    base = key.removesuffix('_relative_pct').removesuffix('_delta')
    peak = base not in METRIC_LABELS and base not in METRICS and base.endswith(('_peak', '_max'))
    label_base = base.removesuffix('_peak').removesuffix('_max') if peak else base
    fallback_unit = ('bytes' if label_base.endswith('_bytes') else
                     'B/s' if label_base.endswith('_bytes_per_sec') else
                     'count' if label_base.endswith('_count') else
                     'ms' if label_base.endswith('_ms') else '')
    shared_label, shared_unit = METRICS.get(label_base, (label_base, fallback_unit))
    en, zh, unit, divisor = METRIC_LABELS.get(label_base, (shared_label, shared_label, shared_unit, 1))
    if peak:
        en += ' peak'; zh += ' 峰值'
    label = tr(lang, en, zh)
    if key.endswith('_relative_pct'):
        return label + tr(lang, ' relative change', ' 相对变化'), '%', 1
    if key.endswith('_delta'):
        unit = 'pp' if base.startswith('cpu_') else unit
        label += tr(lang, ' delta', ' 差值')
    return label, unit, divisor


def metric_row(key, values, lang):
    label, unit, divisor = metric_info(key, lang)
    if (key.startswith('disk_') and unit == 'bytes') or unit == 'MiB':
        display_unit, factor = chart_unit('storage_bytes' if unit == 'bytes' else ' MiB',
                                          [value / divisor for field in ('median', 'min', 'max')
                                           if numeric(value := values.get(field))])
        unit, divisor = display_unit.strip(), divisor / factor
    def scaled(value):
        return number(value / divisor) if numeric(value) else 'N/A'
    return [label, unit, scaled(values.get('median')),
            f'{scaled(values.get("min"))} – {scaled(values.get("max"))}', values.get('count', 0)]


def evidence_label(status, lang):
    labels = {
        'synthetic_only': ('Synthetic fixtures only', '仅合成测试数据'),
        'functional_only': ('Functional evidence only', '仅功能证据'),
        'device_or_build_unverified': ('Device or build unverified', '设备或构建未验证'),
        'review_required': ('Physical evidence requiring review', '真机证据仍需核查'),
        'repeated_device_evidence': ('Repeated physical runs awaiting acceptance', '重复真机运行待验收'),
    }
    return tr(lang, *labels.get(status, ('Unverified', '未验证')))


def replay_switch_label(condition, lang):
    if condition['scenario'] == 'baseline' or condition.get('replay_enabled') is False:
        return tr(lang, 'Replay off', 'Replay 关闭')
    if condition.get('replay_enabled') is True:
        return tr(lang, 'Replay on', 'Replay 开启')
    return tr(lang, 'Replay switch unrecorded', 'Replay 开关未记录')


def reason_text(reason, lang):
    translations = {
        'Fewer than three valid independent repetitions': '有效独立重复运行少于三次',
        'Fewer than three valid pairs with independent baselines': '使用独立基线的有效配对少于三组',
        'Fewer than three valid Replay pairs with independent no-Replay controls': '使用独立无 Replay 对照的有效配对少于三组',
        'Fewer than three analytical workload pairs with independent baselines': '使用独立基线的负载匹配分析配对少于三组',
        'Fewer than three analytical Replay pairs with independent no-Replay controls': '使用独立无 Replay 对照的 Replay 分析配对少于三组',
        'Fewer than three strict pairs with verified execution, measurement and whole-round delivery': '已验证执行、测量与整轮上传的严格配对少于三组',
        'Fewer than three strict Replay pairs with verified delivery': '上传已验证的严格 Replay 配对少于三组',
        'Initial thermal/power metadata unavailable': '缺少初始温度或低电量模式信息',
        'Initial thermal/power conditions require review': '初始温度或低电量模式需要核查',
        'Measurement shorter than the 60-second core acceptance duration': '测量时长小于核心验收要求的 60 秒',
        'Fresh-install cache isolation unverified': '未验证全新安装的缓存隔离',
        'CPU lacks three runs with at least 90% measured coverage': 'CPU 尚无三次采集覆盖率至少为 90% 的运行',
        'Cocos FPS lacks three runs with at least 90% measured coverage': 'Cocos FPS 尚无三次采集覆盖率至少为 90% 的运行',
        'Measurement sample interval unavailable': '缺少采样周期',
        'Linked valid baseline not supplied': '未提供关联的有效基线',
        'Actual throughput below target review line': '实际吞吐低于目标检查阈值',
        'FPS drop relative to matched baseline': 'FPS 相对匹配基线下降',
        'CPU increase in percentage points': 'CPU 使用率百分点增量超过检查阈值',
        'Memory increase; inspect this native metric independently': '内存增量需要按该原生指标独立核查',
        'Android PSS increase': 'Android PSS 增量需要核查',
    }
    return translations.get(reason, report_reason_text([reason], lang)) if lang == 'zh' else reason


def build_analysis(paths, links=None, planned=None, thresholds=None, acceptance_profile=None, *, acceptance_policy='none', compatibility_paths=(), assessment_scope='workload', review_context=None):
    result = summarize(paths, links, thresholds, allowed_platforms=('android', 'ios', 'cocos'),
                       acceptance_profile=acceptance_profile,
                       acceptance_policy=acceptance_policy, assessment_scope=assessment_scope,
                       compatibility_paths=compatibility_paths, review_context=review_context)
    result['generated_at_utc'] = datetime.now(timezone.utc).isoformat()
    result['report_generator'] = 'ft-perf-word-v1'
    result['source_files'] = []
    # Historical companion-JSON key stays readable; all presentations consume
    # the common OS/framework-aware records calculated by summarize().
    result['android_sdk_traffic'] = [item for item in result['sdk_traffic']
                                     if item['identity']['platform'] == 'android']
    result['external_proxy_traffic'] = []
    result['upload_recovery_attempts'] = []
    result['source_case_ids'] = {}
    accepted_run_ids = {row['run_id'] for row in result['runs']}
    for path in paths:
        data = None
        try:
            data = load_run(path)
            if data['run']['run_id'] not in accepted_run_ids:
                continue
            if data['run']['run_id'] in accepted_run_ids and data['run'].get('matrix_case_id'):
                result['source_case_ids'][data['run']['run_id']] = str(data['run']['matrix_case_id'])
            from upload_settlement import read_recovery_attempts
            result['upload_recovery_attempts'].extend(
                {'run_id': data['run']['run_id'], **attempt}
                for attempt in read_recovery_attempts(path))
        except (ValueError, OSError, TypeError, KeyError):
            # The matrix analyzer records unreadable runs in excluded. They
            # cannot supply an identity-safe SDK traffic model here either.
            pass
        proxy = read_json(path / 'sdk_proxy_traffic.json') if data is not None else None
        if proxy is not None:
            if not isinstance(proxy, dict) or proxy.get('run_id') != data['run']['run_id']:
                raise ValueError('External proxy evidence belongs to another run')
            result['external_proxy_traffic'].append(proxy)
        for name in ('run.json', 'summary.json', 'sdk_applied_config.json', 'stress.jsonl', 'compatibility.jsonl',
                     'resource_samples.jsonl', 'resource_summary.json', 'frame_samples.jsonl',
                     'replay_samples.jsonl', 'network-images.jsonl', 'sdk_diagnostics.json', 'sdk_proxy_traffic.json',
                     'upload-recovery.jsonl', 'upload-recovery-drain.jsonl',
                     *(data.get('normalization_sources', ()) if data else ())):
            source = path / name
            if source.is_file():
                result['source_files'].append({'run_directory': path.name, 'file': name,
                                               'sha256': hashlib.sha256(source.read_bytes()).hexdigest()})
    return redact(result)


def document_setup(lang):
    try:
        from docx import Document
        from docx.shared import Cm, Pt, RGBColor
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
    except ImportError as error:
        raise RuntimeError('Word output requires python-docx; use a Python runtime containing it.') from error
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.top_margin, section.bottom_margin = Cm(1.2), Cm(1.6)
    # Keep the footer below the body even when a long CJK paragraph fills a page.
    section.footer_distance = Cm(.5)
    section.left_margin = section.right_margin = Cm(1.8)
    for name in ('Normal', 'Title', 'Subtitle', 'Heading 1', 'Heading 2', 'Heading 3'):
        style = doc.styles[name]
        style.font.name = 'Arial Unicode MS' if lang == 'zh' else 'Arial'
        style.font.color.rgb = RGBColor(0, 0, 0)
        fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        for key in list(fonts.attrib):
            if 'theme' in key.lower():
                del fonts.attrib[key]
        fonts.set(qn('w:eastAsia'), 'Arial Unicode MS')
        for border in list(style.element.xpath('./w:pPr/w:pBdr')):
            border.getparent().remove(border)
    doc.styles['Normal'].font.size = Pt(10)
    doc.styles['Normal'].paragraph_format.space_after = Pt(5)
    doc.styles['Normal'].paragraph_format.line_spacing = 1.08
    doc.styles['Title'].font.size = Pt(23)
    doc.styles['Heading 1'].font.size = Pt(16)
    doc.styles['Heading 2'].font.size = Pt(12)
    footer = section.footer.paragraphs[0]
    footer.add_run(tr(lang, 'SDK performance evidence   Page ', 'SDK 性能测试证据   页 '))
    field = OxmlElement('w:fldSimple'); field.set(qn('w:instr'), 'PAGE')
    footer._p.append(field)
    footer.style = doc.styles['Normal']
    doc.core_properties.author = 'FT SDK Performance Test Hub'
    doc.core_properties.subject = tr(lang, 'Mobile performance test evidence', '移动端性能测试证据')
    return doc


def add_table(doc, headers, rows, widths):
    from docx.shared import Cm, Pt
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    table = doc.add_table(rows=1, cols=len(headers)); table.autofit = False
    for column, width in zip(table.columns, widths):
        column.width = Cm(width)
    for i, header in enumerate(headers):
        table.rows[0].cells[i].text = text(header)
    repeat = OxmlElement('w:tblHeader'); table.rows[0]._tr.get_or_add_trPr().append(repeat)
    for row in rows:
        for cell, value in zip(table.add_row().cells, row):
            cell.text = text(value)
    for row_number, row in enumerate(table.rows):
        keep = OxmlElement('w:cantSplit'); row._tr.get_or_add_trPr().append(keep)
        for index, cell in enumerate(row.cells):
            cell.width = Cm(widths[index]); cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            properties = cell._tc.get_or_add_tcPr()
            shade = OxmlElement('w:shd'); shade.set(qn('w:fill'), 'EAF0F7' if row_number == 0 else 'FFFFFF')
            properties.append(shade)
            borders = OxmlElement('w:tcBorders')
            for edge in ('top', 'left', 'bottom', 'right'):
                element = OxmlElement('w:' + edge)
                for key, value in [('val', 'single'), ('sz', '4'), ('color', 'D9D9D9')]:
                    element.set(qn('w:' + key), value)
                borders.append(element)
            properties.append(borders)
            margins = OxmlElement('w:tcMar')
            for edge in ('top', 'left', 'bottom', 'right'):
                element = OxmlElement('w:' + edge); element.set(qn('w:w'), '65'); element.set(qn('w:type'), 'dxa'); margins.append(element)
            properties.append(margins)
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_after = Pt(1)
                paragraph.paragraph_format.line_spacing = 1.05
                paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT if index == 0 else WD_ALIGN_PARAGRAPH.CENTER
                for run in paragraph.runs:
                    run.font.size = Pt(9); run.bold = row_number == 0
    doc.add_paragraph().paragraph_format.space_after = Pt(1)
    return table


def add_stress_charts(doc, groups, lang):
    """Render the shared six vertical chart series, six conditions per panel."""
    from io import BytesIO
    from PIL import Image, ImageDraw, ImageFont
    from docx.shared import Cm, Pt
    font_paths = (['/Library/Fonts/Arial Unicode.ttf',
                   '/System/Library/Fonts/Supplemental/Arial Unicode.ttf',
                   '/System/Library/Fonts/Hiragino Sans GB.ttc',
                   '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
                   '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc'] if lang == 'zh' else
                  ['/System/Library/Fonts/Supplemental/Arial.ttf',
                   '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'])
    font_path = next((p for p in font_paths if Path(p).exists()), None)
    font = ImageFont.truetype(font_path, 23) if font_path else ImageFont.load_default(size=23)
    title_font = ImageFont.truetype(font_path, 30) if font_path else ImageFont.load_default(size=30)
    for start in range(0, len(groups), 6):
        selected = groups[start:start+6]
        labels, metrics, targets = [], [], []
        for i, group in enumerate(selected, start+1):
            c = group['conditions']; target = workload_target(c)
            labels.append(chart_case_label(i, c))
            metrics.append({key:value.get('median') for key,value in group['metrics'].items()})
            targets.append(target)
        for spec in stress_chart_data(labels, metrics, targets, lang=lang,
                                      scenarios=[group['conditions'].get('scenario') for group in selected]):
            image = Image.new('RGB', (1600, 710), 'white'); draw = ImageDraw.Draw(image)
            draw.text((28,18),spec['title'],font=title_font,fill='#172033')
            x = 30
            for series in spec['series']:
                draw.rectangle((x,74,x+18,92),fill=series['color']); draw.text((x+28,66),series['label'],font=font,fill='#334155')
                x += int(draw.textlength(series['label'],font=font))+68
            left,right,top,bottom = 110,1570,130,520
            ceiling = max([v for s in spec['series'] for v in s['values'] if numeric(v) and v>0] or [1])*1.18
            for i in range(5):
                y=bottom-(bottom-top)*i/4
                draw.line((left,y,right,y),fill='#e2e8f0',width=2)
                draw.text((10,y-13),f'{ceiling*i/4:,.1f}',font=font,fill='#475569')
            chart_labels = spec['labels']
            group_width=(right-left)/max(1,len(chart_labels)); count=len(spec['series']); width=group_width*.72/count
            for i,label in enumerate(chart_labels):
                center=left+(i+.5)*group_width
                draw.multiline_text((center,540),label,font=font,fill='#334155',anchor='ma',align='center')
                for j,series in enumerate(spec['series']):
                    value=series['values'][i]; x=center-group_width*.36+j*width
                    if numeric(value):
                        y=bottom-value/ceiling*(bottom-top)
                        draw.rectangle((x+3,y,x+width-3,bottom),fill=series['color'])
                        text=f'{value:,.2f}'.rstrip('0').rstrip('.')
                    else: y=bottom; text='N/A'
                    # Dense grouped counts need staggered labels to stay readable.
                    label_offset = 28 + (j % 2) * 28 if count > 2 else 28
                    draw.text((x+width/2,y-label_offset),text,font=font,fill='#172033',anchor='ma')
            draw.text((30,670),'Unit: '+(spec['unit'] or 'calls'),font=font,fill='#475569')
            stream=BytesIO(); image.save(stream,format='PNG'); stream.seek(0)
            paragraph=doc.add_paragraph(); paragraph.paragraph_format.keep_with_next=True
            paragraph.add_run().add_picture(stream,width=Cm(16.2))
            doc.add_paragraph(spec['note']).paragraph_format.space_after=Pt(8)


def render_docx(analysis, output, lang='en'):
    if not analysis['runs']:
        raise ValueError('No completed runs with usable measurements')
    doc = document_setup(lang)
    groups = analysis['groups']
    if not groups:
        from docx.shared import Cm, Pt
        doc.sections[0].top_margin = doc.sections[0].bottom_margin = Cm(1.2)
        doc.styles['Normal'].paragraph_format.space_after = Pt(5)
    platforms = sorted({g['conditions']['platform'] for g in groups} |
                       {row['identity']['raw_platform'] for row in analysis.get('sdk_traffic', [])})
    platform = ' '.join({'android': 'Android', 'ios': 'iOS', 'cocos': 'Cocos'}.get(p, p) for p in platforms)
    title = (platform + ' ' if platform else '') + tr(lang, 'SDK Performance Test Analysis', 'SDK 性能测试分析报告')
    doc.core_properties.title = title
    doc.add_paragraph(title, 'Title')
    title_element = doc.paragraphs[0]._p
    blocks = {key: [] for key, _, _ in SECTIONS}

    def capture(key):
        """Keep OOXML relationships (notably chart images) in this document."""
        body = doc.element.body
        for element in list(body)[:-1]:  # The final sectPr stays in the body.
            if element is title_element:
                continue  # Keep the title at the front of the final document.
            body.remove(element)
            blocks[key].append(element)
    if analysis.get('fixture_only') or any(g['conditions'].get('evidence_kind') == 'synthetic_report_fixture' for g in groups):
        doc.add_paragraph(tr(lang, 'Synthetic layout fixture only. No SDK or device performance test was executed.',
                             '仅用于版式验证的合成数据。未执行 SDK 或设备性能测试。'))
    functional = any(g['status'] == 'functional_only' for g in groups)
    workload = analysis['report_status'].get('assessment_scope', 'workload') == 'workload'
    if workload:
        doc.add_paragraph(tr(lang, 'Automatic assessment covers workload achievement and report evidence validity. Resource values and baseline differences are left to user judgment.',
                             '自动评估仅判断负载是否达成及报告数据是否有效；资源实测值与基线差值由用户自行判断。'))
    elif analysis['report_status'].get('acceptance_evaluation'):
        doc.add_paragraph(tr(lang,
            'This report evaluates the declared versioned acceptance rules against available evidence. '
            'The verdict and limitations below determine the result; no optimal configuration is established.',
            '本报告依据现有证据评估指定的版本化验收规则。结果以以下结论及限制为准；当前未形成最优配置结论。'))
    else:
        doc.add_paragraph(tr(lang,
            'This report supports SDK integration review using structured workload, resource and frame evidence. '
            'Device acceptance is not evaluated, and no optimal configuration is established.',
            '本报告依据结构化负载、资源和帧数据，供 SDK 集成人员核查测试结果。报告不执行真机验收，当前未形成最优配置结论。'))
    if functional:
        doc.add_paragraph(tr(lang, 'Simulator or debug groups provide functional evidence only and cannot support device performance conclusions.',
                             '包含模拟器或 Debug 组；这些组仅验证功能与数据链路，不能用于真机性能结论。'))
    from pending_uploads import CARRYOVER_REASON
    if any(row['status_dimensions'].get('sources', {}).get('measurement') == CARRYOVER_REASON for row in analysis['runs']):
        doc.add_paragraph(tr(lang, CARRYOVER_REASON, '上一轮 SDK 上传可能影响本轮数据；不用于隔离开销对比或验收。'))
    if analysis['runs']:
        doc.add_paragraph(tr(lang,
            'Delivery status is reported separately from workload completion. Exploratory observations do not establish whole-round ingestion or strict isolation.',
            '上传状态与负载完成状态分别报告。探索性观测不证明整轮入库或严格隔离。'))
    doc.add_paragraph(tr(lang, f'{len(groups)} configuration groups · {len(analysis["runs"])} completed runs with evidence',
                         f'{len(groups)} 个配置组 · {len(analysis["runs"])} 个有证据的已完成运行'))
    parent_status=analysis['report_status']
    assessment = assessment_details(parent_status, lang)
    workload = assessment['assessment_scope'] == 'workload'
    doc.add_heading(tr(lang, 'Workload and report validity', '负载达成与报告有效性') if workload else tr(lang, 'Performance conclusion', '性能结论'), 2)
    doc.add_paragraph(assessment['headline'])
    doc.add_paragraph((tr(lang, 'Report validity: ', '报告有效性：') if workload else tr(lang, 'Acceptance status: ', '验收状态：')) + assessment['gate'])
    doc.add_paragraph((tr(lang, 'Workload achievement: ', '负载达成：') if workload else tr(lang, 'Performance verdict: ', '性能结论：')) + assessment['conclusion'])
    if not workload:
        doc.add_paragraph(tr(lang, 'Formal physical-device acceptance: ', '正式真机验收：') + assessment['formal_conclusion'])
    doc.add_paragraph(assessment['scope_note'])
    if assessment['rule']:
        doc.add_paragraph(tr(lang, 'Rule version: ', '规则版本：') + assessment['rule'])
    if assessment['uses_project_defaults']:
        doc.add_paragraph(report_reason_text([DEFAULT_ACCEPTANCE_NOTE], lang))
    doc.add_paragraph(tr(lang, 'Reason: ', '原因：') + assessment['primary_reason'])
    doc.add_paragraph(assessment['usage'])
    findings = [rule for rule in assessment['rule_rows'] if rule.get('observed_relation') in ('outside_limit', 'crosses_limit')]
    if findings:
        doc.add_heading(tr(lang, 'Observed metric findings', '指标观测发现'), 3)
        for rule in findings:
            row = assessment_rule_rows({'rule_rows': [rule]}, lang, {
                group['group_id']: chart_case_label(index, group['conditions'])
                for index, group in enumerate(groups, 1)})[0]
            doc.add_paragraph(row['case'] + ' · ' + row['metric'] + ': ' + row['median']
                              + ' (' + row['limit'] + ') · ' + row['observation'])
    doc.add_heading(tr(lang, 'Assessment details', '评估详情'), 3)
    rule_rows = assessment_rule_rows(assessment, lang, {
        group['group_id']: chart_case_label(index, group['conditions'])
        for index, group in enumerate(groups, 1)})
    if rule_rows:
        # Keep the rule values readable within the portrait page's 17.4 cm body.
        for keys, widths, title in (
                (('case', 'metric', 'limit', 'median', 'range', 'observation'),
                 [1.8, 4, 2, 2, 3.2, 4.4], ('Measured values and thresholds', '观测值与阈值')),
                (('case', 'metric', 'repetitions', 'coverage', 'result'),
                 [1.8, 4, 2.2, 4, 5.4], ('Evidence requirements and verdict', '证据要求与结论'))):
            doc.add_paragraph(tr(lang, *title))
            headings = dict(ASSESSMENT_COLUMNS)
            add_table(doc, [report_reason_text([headings[key]], lang) for key in keys],
                      [[row[key] for key in keys] for row in rule_rows], widths)
    validity_rows = assessment_validity_rows(assessment, lang, {
        group['group_id']: chart_case_label(index, group['conditions']) for index, group in enumerate(groups, 1)})
    if validity_rows:
        doc.add_heading(tr(lang, 'Core metric evidence validity', '核心指标数据有效性'), 3)
        keys = ('case', 'metric', 'repetitions', 'coverage', 'result')
        headings = dict(ASSESSMENT_COLUMNS) | {'result': 'Evidence result'}
        add_table(doc, [report_reason_text([headings[key]], lang) for key in keys],
                  [[row[key] for key in keys] for row in validity_rows], [1.8, 4, 2.2, 4, 5.4])
    for reason in assessment['reasons']:
        doc.add_paragraph(reason, style='List Bullet')
    doc.add_heading(tr(lang, 'Next steps', '下一步'), 3)
    for step in assessment['next_steps']:
        doc.add_paragraph(step, style='List Number')
    doc.add_heading(tr(lang, 'Verdict diagnostics', '结论诊断'), 2)
    add_table(doc, [tr(lang, 'Run / scope', '运行 / 范围'),
                    tr(lang, 'Diagnostic source', '诊断来源'),
                    tr(lang, 'Recorded evidence / reason', '记录证据 / 原因')],
              [[row[key] for key in ('scope', 'source', 'evidence')]
               for row in verdict_diagnostics(analysis, lang)], [4.2, 5.2, 8.0])
    capture('summary')
    if groups:
        doc.add_heading(tr(lang, 'Evidence overview', '证据概览'), 2)
        overview = []
        for i, group in enumerate(groups, 1):
            c = group['conditions']; work = c.get('config') or {}
            overview.append([chart_case_label(i, c), workload_target(c),
                             group['valid_repetitions'], group['independent_baselines'], evidence_label(group['status'], lang)])
        add_table(doc, [tr(lang, 'Group and scenario', '组与场景'), 'samples/s', tr(lang, 'Runs', '运行数'),
                        tr(lang, 'Baselines', '独立基线'), tr(lang, 'Scope', '证据范围')], overview, [6, 2, 1.6, 2, 5.8])
        status_keys = ('execution', 'measurement', 'delivery') if workload else ('execution', 'measurement', 'delivery', 'verdict')
        status_headings = [tr(lang, 'Run', '运行'), tr(lang, 'Execution', '执行'), tr(lang, 'Measurement', '测量'),
                           tr(lang, 'Delivery', '上传')]
        if not workload:
            status_headings.append(tr(lang, 'Verdict', '结论'))
        add_table(doc, status_headings, [
            [row['run_id']] + [status_value((row.get('status_dimensions') or {}).get(key, 'N/A'), lang)
                               for key in status_keys]
            for row in analysis['runs']
        ], [5.4, 4, 4, 4] if workload else [4.2, 3.1, 3.4, 3.1, 3.6])
        capture('summary')
        doc.add_heading(tr(lang, 'Configuration Overview', '配置总览'), 2)
        config_rows = []
        for index, group in enumerate(groups, 1):
            condition = group['conditions']; work = condition.get('config') or {}
            case_ids = [analysis['source_case_ids'][identifier] for identifier in group['run_ids']
                        if identifier in analysis.get('source_case_ids', {})]
            config_rows.append([
                chart_case_label(index, condition), condition.get('platform'),
                workload_target(condition), work.get('duration_seconds'),
                work.get('warmup_seconds'), work.get('thread_count'),
                replay_state(condition), ', '.join(case_ids) or None,
            ])
        add_table(doc, [tr(lang, 'Case', '用例'), tr(lang, 'Platform', '平台'),
                        tr(lang, 'Target sample/s', '目标 sample/s'),
                        tr(lang, 'Measured s', '测量秒数'), tr(lang, 'Warmup s', '预热秒数'),
                        tr(lang, 'Threads', '线程数'), tr(lang, 'Replay', '回放'),
                        tr(lang, 'Source case IDs', '原始用例 ID')],
                  config_rows, [2.6, 1.7, 2, 1.7, 1.7, 1.4, 1.4, 4.9])
        capture('cases')
    doc.add_paragraph(report_reason_text([UPLOAD_ACCEPTANCE_NOTE], lang))
    if analysis.get('upload_recovery_attempts'):
        doc.add_heading(tr(lang, 'Upload recovery attempts', '上传恢复尝试'), 2)
        add_table(doc, [tr(lang, 'Run', '运行'), tr(lang, 'Attempt', '尝试'),
                        tr(lang, 'Recovery', '恢复'), tr(lang, 'Local queue', '本地队列')],
                  [[row.get('run_id'), row.get('attempt_id'), row.get('status'),
                    (row.get('upload_completion') or {}).get('status')]
                   for row in analysis['upload_recovery_attempts']], [4.3, 5.2, 3, 4.9])
        doc.add_paragraph(tr(lang,
            'The original timeout remains recorded. Verified recovery can confirm upload success and queue settlement without revising measured performance.',
            '原始超时记录保留。通过校验的恢复记录可确认上传成功且队列排空，不改变测量阶段的性能结果。'))
    capture('summary')
    if groups:
        doc.add_heading(tr(lang, 'Per-run throughput provenance', '各次运行吞吐来源'), 2)
        doc.add_paragraph(tr(lang,
            'Completed sample count is the numerator when recorded. Older runs fall back to attempted workload counts and retain that limitation.',
            '有完成 sample 数时以它为分子。旧运行会回退到发起的负载数量，并保留这一口径限制。'))
        add_table(doc, [tr(lang, 'Run', '运行'), tr(lang, 'Count source', '数量来源'),
                        tr(lang, 'Rate availability', '速率可用性'),
                        tr(lang, 'Ratio availability', '比率可用性')], [
            [row['run_id'], row['throughput_provenance'].get('count_source'),
             reason_text(throughput_availability(row['throughput_provenance'], row['metrics'])['rate_availability'], lang),
             reason_text(throughput_availability(row['throughput_provenance'], row['metrics'])['ratio_availability'], lang)]
            for row in analysis['runs']
        ], [5.8, 4.2, 3.8, 3.7])
        doc.add_heading(tr(lang, 'Resource costs by phase', '各阶段资源开销'), 2)
        doc.add_paragraph(reason_text(PHASE_NOTE, lang))
        phase_rows = phase_resource_rows(analysis['runs'])
        add_table(doc, [reason_text(label, lang) for _, label in PHASE_COLUMNS],
                  [[reason_text(row[key], lang) if isinstance(row[key], str) else number(row[key])
                    for key, _ in PHASE_COLUMNS] for row in phase_rows], [3.3, 1.5, 3.3, 1, 2, 2, 2.5, 1.8])
        doc.add_heading(tr(lang, 'CPU peak window evidence', 'CPU 峰值窗口证据'), 2)
        add_table(doc, [reason_text(label, lang) for _, label in CPU_PEAK_COLUMNS],
                  [[reason_text(row.get(key), lang) if isinstance(row.get(key), str) else number(row.get(key))
                    for key, _ in CPU_PEAK_COLUMNS] for row in cpu_peak_rows(analysis['runs'])],
                  [3.3, 2.4, 1.8, 2.1, 1.8, 2.1, 2.1, 2.1])
        doc.add_heading(tr(lang, 'Workload charts', '负载对比图'), 2)
        add_stress_charts(doc, groups, lang)
        capture('performance')
    doc.add_heading(tr(lang, 'Source index', '数据索引'), 2)
    for i, group in enumerate(groups, 1):
        doc.add_paragraph(f'C{i}: ' + ', '.join(group['run_ids']))
    doc.add_paragraph(tr(lang, 'Machine-readable evidence: ', '机器可读证据：') + output.with_suffix('.analysis.json').name)
    if groups:
        doc.add_paragraph(tr(lang, 'The companion JSON contains complete conditions, review thresholds, per-run metrics, baseline identities and source SHA256 hashes. Hashes support reproducibility and do not certify device authenticity or acceptance.',
                                 '配套 JSON 保存完整条件、检查阈值、单次指标、基线标识与源文件 SHA256。哈希用于复现核对，不证明设备真实性或验收通过。'))
    doc.add_heading(tr(lang, 'Measurement definitions', '测试口径'), 2)
    for en, zh in [
        ('A sample is one workload attempt. SDK uploaded event counts require SDK-side evidence and are separate from generated calls and upload request counts. Missing counts are N/A. API return latency excludes HTTP waiting.',
         '一个 sample 表示一次负载尝试。SDK 上传事件数需要 SDK 侧证据，与生成调用数和上传请求次数分别统计；缺失计数显示 N/A。API 返回耗时不含 HTTP 等待。'),
        ('Core comparisons use measured windows; phase tables show warmup and drain separately. Resource means are interval-weighted; frame quantiles merge raw frames per run. Repetition tables show median and min–max of per-run results. N/A means unavailable, never zero.',
         '核心对比使用 measured 阶段，阶段表单独展示预热和排空。资源均值按采样时长加权；帧分位数在每次运行内合并原始帧计算。重复结果展示各次指标的中位数与最小至最大值。N/A 表示不可用，不代表零。'),
        ('Match device, build, workload, sampling interval, scene, cache and thermal conditions before comparing. Keep footprint, RSS and PSS distinct; CPU deltas use percentage points.',
         '配对前须匹配设备、构建、负载、采样周期、场景、缓存与温度条件。footprint、RSS 与 PSS 分别解释；CPU 差值使用百分点。'),
        ('Render loop FPS is not display FPS. Replay observation-window saved FPS differs from recording-duration FPS; missing recording duration never falls back to workload duration.',
         '渲染循环 FPS 不等于屏幕呈现帧率。Replay 观察窗口保存 FPS 与录制时长下的保存 FPS 不同；缺失录制时长时不用负载时长替代。'),
    ]:
        doc.add_paragraph(tr(lang, en, zh))
    capture('evidence')
    for index, group in enumerate(groups, 1):
        c = group['conditions']; work = c.get('config') or {}; device = c.get('device') or {}
        case_label = chart_case_label(index, c)
        doc.add_heading(case_label + ' · ' + tr(lang, 'Device and versions', '设备与版本'), 2)
        doc.add_paragraph(f'{c["platform"]} · {c.get("native_platform") or c["platform"]} · {c["scenario"]} · {evidence_label(group["status"], lang)}').paragraph_format.keep_with_next = True
        doc.add_paragraph(tr(lang, 'Device and build: ', '设备与构建：') + ' · '.join(text(value) for value in
                          (device.get('model'), device.get('os_version'), c.get('build_type'))) +
                          tr(lang, f' · simulator={text(device.get("simulator"))} · {text(device.get("cpu_core_count"))} cores',
                                   f' · 模拟器={text(device.get("simulator"))} · {text(device.get("cpu_core_count"))} 核')).paragraph_format.keep_with_next = True
        doc.add_paragraph(tr(lang, 'SDK versions:', 'SDK 版本：') + '\n' + text(sdk_versions_text(c)))
        if c.get('creator_version'):
            doc.add_paragraph('Cocos Creator: ' + text(c['creator_version']))
        capture('environment')
        doc.add_heading(case_label + ' · ' + tr(lang, 'Case and configuration', '测试用例与配置'), 2)
        source_case_ids = [str(item['matrix_case_id']) for item in
                           analysis.get('sdk_traffic', analysis.get('android_sdk_traffic', []))
                           if item.get('run_id') in group['run_ids'] and item.get('matrix_case_id')]
        if source_case_ids:
            doc.add_paragraph(tr(lang, 'Source case IDs: ', '原始用例 ID：') + ', '.join(source_case_ids))
        doc.add_paragraph(tr(lang, 'Workload: ', '负载配置：') + f'{text(workload_target(c))} samples/s · {text(work.get("duration_seconds"))} s · ' +
                          tr(lang, f'{text(work.get("thread_count"))} producer threads', f'{text(work.get("thread_count"))} 个生产线程') +
                          tr(lang, ' · warmup ', ' · 预热 ') + text(work.get('warmup_seconds')) + ' s' +
                          tr(lang, ' · Replay ', ' · Replay ') + replay_state(c))
        if c['platform'] == 'cocos':
            doc.add_paragraph(tr(lang, 'Logical producers / in-flight limit: ', '逻辑生产者／在途上限：') + f'{text(work.get("producer_count"))} / {text(work.get("max_inflight_samples"))}')
        interval = (c.get('measurement') or {}).get('sample_interval_ms')
        doc.add_paragraph(tr(lang, 'Collection: ', '采集：') + f'{text(interval)} ms · {text(c.get("cache_isolation"))} · ' + text(c.get('frame_sources')))
        doc.add_paragraph(tr(lang, 'Initial thermal state / low power mode: ', '初始温度状态／低电量模式：') +
                          f'{text(c.get("initial_thermal_state"))} / {text(c.get("low_power_mode"))}')
        if c['platform'] == 'cocos':
            engine = c.get('engine') or {}; requested = c.get('requested_engine') or {}
            replay = (c.get('sdk_config') or {}).get('replay') or {}; image = replay.get('imagePolicy') or {}
            applied_replay = ((c.get('effective_config') or {}).get('sdk') or {}).get('replay') or {}
            add_table(doc, [tr(lang, 'Setting', '设置'), tr(lang, 'Requested', '请求值'), tr(lang, 'Applied evidence', '应用证据')], [
                [tr(lang, 'Game FPS', '游戏 FPS'), requested.get('target_fps'), engine.get('configured_fps')],
                [tr(lang, 'Game quality', '游戏画质'), requested.get('quality'), engine.get('quality')],
                [tr(lang, 'Scene', '场景'), requested.get('scene'), engine.get('scene')],
                [tr(lang, 'Render scale', '渲染比例'), engine.get('render_scale_requested'), engine.get('render_scale_effective')],
                [tr(lang, 'Replay capture FPS', 'Replay 采集 FPS'), replay.get('captureFps'), applied_replay.get('captureFps')],
                [tr(lang, 'Replay image quality', 'Replay 图像质量'), image.get('quality'), (applied_replay.get('imagePolicy') or {}).get('quality')],
                [tr(lang, 'Image longest edge px', '图片最长边 px'), replay.get('maxImageDimension'), applied_replay.get('maxImageDimension')],
                [tr(lang, 'Frame byte cap', '每帧字节上限'), image.get('maxFrameBytes'), (applied_replay.get('imagePolicy') or {}).get('maxFrameBytes')],
            ], [6.4, 4.5, 6.5])
        doc.add_paragraph(tr(lang, 'Requested module switches: ', '请求的模块开关：') + text(c.get('modules') or {'replay_enabled': c.get('replay_enabled')}))
        if c['scenario'] == 'baseline':
            doc.add_paragraph(tr(lang, 'SDK initialization is disabled in this baseline despite the requested module switches used to match its workload.',
                                     '本基线不初始化 SDK；请求的模块开关仅用于匹配负载内容。'))
        doc.add_paragraph(tr(lang, 'Full requested and effective SDK/engine configuration is retained in the adjacent analysis JSON. Configuration values are initialization evidence, not proof of backend ingestion or every runtime internal state.',
                                 '完整请求配置与生效 SDK／引擎配置保存在同名 analysis JSON 中。配置值属于初始化证据，不代表服务端入库或所有内部运行状态。'))
        if isinstance(c.get('applied_config'), dict):
            applied = c['applied_config']
            doc.add_paragraph(tr(lang, 'SDK configuration evidence: ', 'SDK 配置证据：')
                              + text(applied.get('evidence_level')))
            settings = applied.get('FTSDKConfig') or applied.get('sdk') or {}
            add_table(doc, [tr(lang, 'SDK setting', 'SDK 设置'), tr(lang, 'API argument', 'API 参数')],
                      [[key, text(value)] for key, value in sorted(settings.items())], [7, 10])
        definition = c.get('workload_definition')
        if isinstance(definition, dict):
            doc.add_heading(tr(lang, 'Versioned workload definition', '版本化负载定义'), 3)
            add_table(doc, [tr(lang, 'Field', '字段'), tr(lang, 'Recorded value', '记录值')],
                      [[key, text(value)] for key, value in sorted(definition.items())], [7, 10])
        else:
            doc.add_paragraph(tr(lang, 'Versioned workload definition unavailable for this run.',
                                     '本次运行没有版本化负载定义。'))
        capture('cases')
        doc.add_heading(case_label + ' · ' + tr(lang, 'Throughput resources and frames', '吞吐资源与帧指标'), 2)
        keys = ['actual_rate_per_second', 'issued_rate_per_second', 'completed_rate_per_second',
                'sample_duration_p95_ms', 'sample_duration_p99_ms', 'http_duration_p95_ms', 'http_duration_p99_ms',
                'sample_target_count', 'sample_attempted_count', 'sample_completed_count', 'sample_failed_count',
                'sample_not_started_count', 'sample_backpressure_count', 'sample_inflight_peak', 'production_duration_ms', 'throughput_ratio', 'sdk_api_duration_p95_ms', 'sdk_api_duration_p99_ms', 'uploaded_count',
                'cpu_process_pct_total', 'cpu_process_pct_single_core',
                'cpu_process_pct_total_max', 'cpu_process_pct_single_core_max',
                'memory_phys_footprint_bytes', 'memory_phys_footprint_bytes_max',
                'memory_resident_bytes', 'memory_resident_bytes_max', 'memory_pss_kb', 'memory_pss_kb_max',
                'thread_count', 'thread_count_max', 'fd_count', 'fd_count_max',
                'disk_sdk_event_cache_bytes', 'disk_sdk_event_cache_bytes_max',
                'disk_sdk_database_bytes', 'disk_sdk_database_bytes_max',
                'render_fps', 'frame_time_p95_ms', 'frame_time_p99_ms', 'slow_frame_ratio']
        native = c.get('native_platform') or c['platform']
        if c['platform'] == 'cocos':
            keys = [key for key in keys if key not in ('render_fps', 'frame_time_p95_ms', 'frame_time_p99_ms', 'slow_frame_ratio')]
        keys = [key for key in keys if not (native == 'ios' and key.startswith('memory_pss_kb')) and not (native == 'android' and key.startswith(('memory_phys_footprint_bytes', 'memory_resident_bytes')))]
        if native == 'android':
            keys += [key + suffix for key in ('memory_java_heap_used_bytes', 'memory_native_heap_allocated_bytes', 'memory_private_dirty_kb') for suffix in ('', '_max')]
            keys += ['disk_sdk_file_datastore_bytes', 'disk_sdk_file_datastore_bytes_max']
        headers = [tr(lang, 'Metric', '指标'), tr(lang, 'Unit', '单位'), tr(lang, 'Median', '中位数'), tr(lang, 'Range', '范围'), 'n']
        from report_details import UPLOAD_NOTE, uploaded_event_cells
        upload_evidence = [row.get('uploaded_events', {}) for row in analysis['runs'] if row['group_id'] == group['group_id']]
        upload_value, upload_reason = uploaded_event_cells(group['metrics'].get('uploaded_count'), upload_evidence)
        metric_rows = []
        for key in keys:
            cells = metric_row(key, group['metrics'].get(key, {}), lang)
            if key == 'uploaded_count':
                if any(item.get('status') == 'legacy' for item in upload_evidence):
                    cells[0] = tr(lang, 'SDK uploaded events', 'SDK 上传事件数')
                if upload_value == 'Not applicable':
                    cells[2] = tr(lang, 'Not applicable', '不适用')
            metric_rows.append(cells)
        add_table(doc, headers, metric_rows, [6.1, 2, 2.7, 5.3, 1.3])
        doc.add_paragraph(tr(lang,
            'SDK event-cache occupancy: Android FileDataStore tree plus SQLite/sidecars; iOS SQLite/sidecars. Includes retained history and storage metadata; excludes Replay, host outputs and memory queues. Non-atomic samples and missing scan coverage are retained in the companion JSON. Paired changes do not isolate new SDK allocation.',
            'SDK 事件缓存占用：Android 为 FileDataStore 目录与 SQLite 及附属文件，iOS 为 SQLite 及附属文件。包含历史残留和存储元数据，不包含 Replay、测试输出及内存队列。非原子采样和缺失覆盖保留在配套 JSON 中；配对变化不能单独归因于 SDK 新增分配。'))
        doc.add_paragraph(tr(lang, 'Upload count evidence', '上传计数依据') + ': ' + reason_text(upload_reason, lang))
        doc.add_paragraph(reason_text(UPLOAD_NOTE, lang))
        capture('performance')
        if c['platform'] == 'cocos':
            keys = ['render_fps', 'frame_time_p95_ms', 'frame_time_p99_ms', 'slow_frame_ratio',
                    'game_move_count', 'game_fire_count', 'game_hit_count', 'game_round_start_count', 'game_round_complete_count', 'replay_capture_attempt_count', 'replay_image_saved_count', 'replay_capture_skipped_count',
                    'replay_skip_approx_static_count', 'replay_skip_dedupe_count', 'replay_capture_outcome_balance', 'cocos_scene_update_mean_ms', 'cocos_scene_update_window_p99_max_ms',
                     'cocos_created_nodes', 'cocos_destroyed_nodes', 'cocos_transform_updates', 'cocos_active_nodes_peak',
                     'cocos_pool_acquire_count', 'cocos_pool_release_count', 'cocos_pool_miss_count',
                     'replay_saved_fps', 'replay_observed_saved_fps', 'replay_image_mib_per_min',
                     'replay_image_payload_bytes', 'replay_segment_payload_bytes', 'replay_generated_observed_mib_per_min',
                     'replay_drain_image_payload_bytes', 'replay_drain_segment_payload_bytes']
            doc.add_heading(case_label + ' · ' + tr(lang, 'Cocos and Replay measurements', 'Cocos 与 Replay 指标'), 2)
            doc.add_paragraph(reason_text(cocos_pool_availability(c, group['metrics'])['reason'], lang))
            doc.add_paragraph(reason_text(REPLAY_CAPTURE_NOTE, lang))
            doc.add_paragraph(tr(lang,
                'Replay image and segment bytes are generated payload, not upload traffic. Observed rates use the measured observation window; drain bytes are separate. Transport diagnostics remain in the companion JSON.',
                'Replay 图片与分段字节为生成的数据量，不等于上传流量。观察速率按测量阶段观察窗口计算，结束尾段字节单独统计。传输诊断保留在配套 JSON 中。'))
            add_table(doc, headers, [metric_row(key, group['metrics'].get(key, {}), lang) for key in keys], [6.1, 2, 2.7, 5.3, 1.3])
            capture('specialized')
        doc.add_heading(case_label + ' · ' + tr(lang, 'SDK-off baseline differences', 'SDK 关闭基线差异'), 2)
        if c['scenario'] == 'baseline':
            doc.add_paragraph(tr(lang, 'This is an SDK-off baseline. SDK overhead comparisons do not apply.', '本组为 SDK 关闭基线，不计算 SDK 开销差值。'))
        else:
            doc.add_paragraph(tr(lang,
                f'Analytical workload pairs: {group["paired_repetitions"]}; independent baselines: {group["independent_baselines"]}; '
                f'strict pairs with verified execution, measurement and whole-round delivery: {group.get("strict_paired_repetitions", 0)}.',
                f'负载匹配的分析配对：{group["paired_repetitions"]}；独立基线：{group["independent_baselines"]}；'
                f'已验证执行、测量与整轮上传的严格配对：{group.get("strict_paired_repetitions", 0)}。'))
            delta_keys = [key for key in group['paired_deltas'] if not key.startswith('network_')
                          and (key.endswith('_delta') or key == 'render_fps_relative_pct')]
            delta_keys = [key for key in delta_keys if not (native == 'ios' and key == 'memory_pss_kb_delta') and not (native == 'android' and key in ('memory_phys_footprint_bytes_delta', 'memory_resident_bytes_delta'))]
            if delta_keys:
                add_table(doc, headers, [metric_row(key, group['paired_deltas'][key], lang) for key in delta_keys], [6.1, 2, 2.7, 5.3, 1.3])
            else:
                doc.add_paragraph(tr(lang, 'Matched baseline deltas unavailable.', '无可用的匹配基线差值。'))
            reasons = sorted({reason for row in analysis['runs'] if row['group_id'] == group['group_id'] and not row['pair']['eligible'] for reason in row['pair']['reasons']})
            for reason in reasons:
                doc.add_paragraph(tr(lang, 'Pair excluded: ', '配对排除原因：') + text(reason_text(reason, lang)))
        if c['platform'] == 'cocos' and c.get('replay_enabled') is True and c['scenario'] != 'baseline':
            doc.add_heading(tr(lang, 'Replay increment relative to SDK without Replay', 'Replay 相对无录制 SDK 的增量'), 3)
            doc.add_paragraph(tr(lang,
                f'Analytical Replay pairs: {group["replay_paired_repetitions"]}; independent no-Replay controls: {group["independent_replay_controls"]}; '
                f'strict pairs with verified execution, measurement and whole-round delivery: {group.get("strict_replay_paired_repetitions", 0)}.',
                f'Replay 分析配对：{group["replay_paired_repetitions"]}；独立无 Replay 对照：{group["independent_replay_controls"]}；'
                f'已验证执行、测量与整轮上传的严格配对：{group.get("strict_replay_paired_repetitions", 0)}。'))
            replay_keys = [key for key in group['replay_paired_deltas'] if not key.startswith('network_')
                           and (key.endswith('_delta') or key == 'render_fps_relative_pct')]
            replay_keys = [key for key in replay_keys if not (native == 'ios' and key == 'memory_pss_kb_delta') and not (native == 'android' and key in ('memory_phys_footprint_bytes_delta', 'memory_resident_bytes_delta'))]
            if replay_keys:
                add_table(doc, headers, [metric_row(key, group['replay_paired_deltas'][key], lang) for key in replay_keys], [6.1, 2, 2.7, 5.3, 1.3])
            else:
                doc.add_paragraph(tr(lang, 'N/A: no valid matched Replay control differences.', 'N/A：没有有效的 Replay 对照差值。'))
            replay_reasons = sorted({reason for row in analysis['runs'] if row['group_id'] == group['group_id'] and not row['replay_pair']['eligible'] for reason in row['replay_pair']['reasons']})
            for reason in replay_reasons:
                doc.add_paragraph(tr(lang, 'Replay pair excluded: ', 'Replay 配对排除原因：') + text(reason_text(reason, lang)))
        capture('comparisons')
        doc.add_heading(case_label + ' · ' + tr(lang, 'Limitations and review findings', '局限与待核查项'), 2)
        for concern in group['concerns']:
            doc.add_paragraph(tr(lang, 'Limitation: ', '局限：') + text(reason_text(concern, lang)))
        if group['review_flags']:
            for flag in group['review_flags']:
                label, unit, divisor = metric_info(flag['metric'], lang)
                doc.add_paragraph(tr(lang, 'Review: ', '待核查：') + f'{label} {number(flag["median"]/divisor)} {unit}; ' +
                                  tr(lang, 'review line ', '检查阈值 ') + f'{number(flag["threshold"]/divisor)} {unit}. ' + text(reason_text(flag['reason'], lang)))
        elif not workload:
            doc.add_paragraph(tr(lang, 'No available median crossed the configured review lines. This is not proof of no overhead or a passed performance test.',
                                     '可用中位数未触发配置的检查阈值；这不能证明无开销，也不代表性能测试通过。'))
        doc.add_paragraph(tr(lang, 'SDK internal logs and server ingestion are not verified by this report. Only completed workloads with usable measurements contribute to comparisons.',
                                 '本报告未核验 SDK 内部日志和服务端入库。仅已完成负载且测量可用的运行参与对比。'))
        if 'budget_steps_planned' in group['metrics']:
            game = 'budget_moves_planned' in group['metrics']
            doc.add_heading(case_label + ' · ' + (tr(lang, 'Scripted gameplay budgets', '游戏脚本负载预算') if game else tr(lang, 'Browsing workload budgets', '浏览场景负载预算')), 2)
            doc.add_paragraph(tr(lang,
                'Business commands and pressure inputs retain their original input budgets. Admission deadlines do not bound HTTP completion. Achievement is the minimum of duration-adjusted completed throughput and operation budget completion.',
                '业务指令与压力输入保留原输入预算。准入截止时间不限制 HTTP 完成时间。达成率取计入尾部耗时的完成速率比例与各操作预算完成率中的最低值。') if game else tr(lang,
                'Light counts meaningful scripted steps, excluding idle time. Medium replaces mixed requests with browsing requests to preserve its total target. Achievement uses the lowest budget completion ratio and duration-adjusted completed steps. Image display does not prove Replay asset upload.',
                'Light 仅统计有业务内容的脚本步骤，不计空闲 tick。Medium 的浏览请求替换混合请求，保持总目标速率。负载达成取各预算完成比例与计入尾部时间的步骤速率比例中的最低值。图片显示不能证明 Replay 图片上传。'))
            keys = [f'budget_{key}_{field}' for key in workload_budget_keys([group['metrics']])
                    for field in ('planned', 'completed')]
            keys += ['completed_throughput_ratio', 'budget_completion_ratio', 'throughput_ratio']
            keys += [key for key, _, _ in ADMISSION_COLUMNS if group['metrics'].get(key, {}).get('count', 0)]
            if not game:
                keys += ['business_action_count', 'synthetic_action_count', 'network_image_displayed_count', 'schedule_late_count', 'schedule_delay_max_ms']
            add_table(doc, headers, [metric_row(key, group['metrics'].get(key, {}), lang) for key in keys], [6.1, 2, 2.7, 5.3, 1.3])
        capture('correctness')
    traffic_items = analysis.get('sdk_traffic', analysis.get('android_sdk_traffic', []))
    for item in traffic_items:
        doc.add_paragraph(text(item['run_id']) + ' · ' + status_source_text(item['status_dimensions'], 'delivery' if workload else 'verdict', lang))
        capture('correctness')
        notes = evidence_presentation({'upload_settlement': item.get('upload_settlement')}, lang)['notes']
        if notes:
            doc.add_heading(text(item['run_id']), 3)
            for note in notes:
                doc.add_paragraph(text(note))
            capture('correctness')
    traffic_labels = {}
    for index, group in enumerate(groups, 1):
        base_label = chart_case_label(index, group['conditions'])
        run_ids = group['run_ids']
        for repetition, identifier in enumerate(run_ids, 1):
            traffic_labels[identifier] = base_label + (f' [r{repetition}]' if len(run_ids) > 1 else '')
    traffic_matrix = matrix_traffic_presentation(
        traffic_items, lang,
        analysis.get('traffic_case_order'), traffic_labels,
        {row['run_id']: row['pair'] for row in analysis['runs']}, traffic_repetition_groups(groups))
    if traffic_matrix is not None:
        doc.add_heading(traffic_matrix['network_chart']['title'], 2)
        doc.add_paragraph(traffic_matrix['network_chart']['note'])
        doc.add_paragraph(traffic_matrix['bandwidth_chart']['note'])
        add_table(doc, traffic_matrix['network_headers'], traffic_matrix['network_rows'], [3.2] + [2.0] * 7)
        capture('performance')
        per_run_traffic = matrix_traffic_presentation(
            traffic_items, lang, analysis.get('traffic_case_order'), traffic_labels,
            {row['run_id']: row['pair'] for row in analysis['runs']})
        doc.add_heading(tr(lang, 'Per-run traffic values', '逐轮流量数值'), 2)
        add_table(doc, per_run_traffic['network_headers'], per_run_traffic['network_rows'], [3.2] + [2.0] * 7)
        for item in traffic_items:
            if item.get('model') is None and item.get('unavailable_reason'):
                doc.add_paragraph(text(item['run_id']) + ': ' + text(item['unavailable_reason']))
        capture('evidence')
    from compatibility_evidence import STATUSES, CASE_COLUMNS, SCOPE_NOTE, ENVIRONMENT_NOTE, MISSING_NOTE
    doc.add_heading(tr(lang, 'Compatibility', '兼容性测试'), 2)
    compatibility = analysis.get('compatibility', [])
    doc.add_paragraph(reason_text(SCOPE_NOTE if compatibility else MISSING_NOTE, lang))
    if compatibility:
        doc.add_paragraph(reason_text(ENVIRONMENT_NOTE, lang))
    for record in compatibility:
        doc.add_heading(record['run_id'], 3)
        doc.add_paragraph(reason_text(record['source'], lang) + ' · ' + reason_text(record['environment_relation'], lang))
        doc.add_paragraph(tr(lang, 'Started UTC', '开始时间 UTC') + ': ' + text(record['started_at_utc']) +
                          ' · ' + tr(lang, 'Execution', '执行') + ': ' + text(status_value(record['execution'], lang)))
        add_table(doc, [reason_text(key.capitalize(), lang) for key in STATUSES],
                  [[str(record['counts'][key]) for key in STATUSES]], [3.48] * len(STATUSES))
        add_table(doc, [reason_text(label, lang) for _, label in CASE_COLUMNS],
                  [[status_value(row.get(key), lang) if key == 'status' else text(row.get(key)) for key, _ in CASE_COLUMNS] for row in record['cases']], [17.4 / len(CASE_COLUMNS)] * len(CASE_COLUMNS))
        capture('specialized')
        doc.add_heading(record['run_id'] + ' · ' + tr(lang, 'Compatibility evidence', '兼容性证据'), 3)
        add_table(doc, [tr(lang, 'Case', '用例'), tr(lang, 'Observed values', '观测值')],
                  [[text(row.get('case_id')), text(row.get('details'))] for row in record['cases']], [5, 12.4])
        doc.add_paragraph(text({key: value for key, value in record.items() if key not in ('cases', 'counts')}))
        capture('evidence')
    capture('specialized')
    doc.add_heading(tr(lang, 'Tuning decisions and further validation', '调优决策与后续验证'), 2)
    if groups:
        doc.add_paragraph(tr(lang, 'No optimal load, game FPS or quality preset is recommended from these artifacts alone. Physical Release repetitions, compatibility and applicable acceptance evidence are required for formal conclusions. Exploratory Cocos runs may vary one game or Replay setting at a time with a matching baseline while acceptance remains pending.',
                                 '仅凭这些产物不推荐最优负载、游戏 FPS 或画质。正式结论需要真机 Release 重复运行、兼容性与适用的验收证据。验收待完成时，Cocos 探索性运行可逐项改变游戏或 Replay 设置，并配对相同条件的基线。'))
        doc.add_paragraph(tr(lang, 'A review-line crossing identifies a follow-up measurement, not a bottleneck cause. Correlate device profiling, frame timing, workload HTTP and actual upload evidence before attributing changes to the SDK.',
                                 '超出检查阈值仅用于确定复测项，不能直接定位瓶颈。归因前应核对设备分析工具、帧时间、负载 HTTP 和真实上传证据。'))
    else:
        doc.add_paragraph(tr(lang, 'No valid performance repetitions are available. Resolve the excluded-run reasons and verify whole-round delivery before evaluating overhead or tuning.',
                                 '当前没有有效性能重复运行。须先处理运行排除原因并验证整轮上传，才能评估开销或调优。'))
    capture('summary')
    for block in (analysis.get('review_context') or {}).get('blocks', []):
        doc.add_heading(review_text(block['title'], lang), 2)
        doc.add_paragraph(review_text(block['note'], lang))
        columns = block['columns']
        add_table(doc, [review_text(c['label'], lang) for c in columns],
                  [[review_text(row[c['key']], lang) for c in columns] for row in block['rows']],
                  [17.4 / len(columns)] * len(columns))
        doc.add_paragraph('Sources: ' + ', '.join(block['source_ids']))
        capture(block['section'])
    for key, en, zh in SECTIONS:
        doc.add_heading(tr(lang, en, zh), 1)
        if blocks[key]:
            for element in blocks[key]:
                doc.element.body.insert(len(doc.element.body) - 1, element)
        else:
            doc.add_paragraph(tr(lang, 'N/A — no applicable or verified data.', 'N/A — 没有适用或可验证的数据。'))
    output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dirs', nargs='*', type=Path)
    parser.add_argument('--matrix', action='append', type=Path, default=[])
    parser.add_argument('--compatibility-run', nargs='+', action='extend', type=Path, default=[],
                        help='Raw functional run directories to attach without changing performance statistics')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--review-context', type=Path, help='Hash-verified review annotations bound to these run IDs; never override metrics or verdicts')
    parser.add_argument('--lang', choices=('en', 'zh'), default='en')
    parser.add_argument('--acceptance-profile', type=Path,
                        help='Explicit versioned acceptance rules; review lines are separate')
    parser.add_argument('--acceptance-policy', choices=('default', 'none'),
                        help='Use project defaults automatically (default), or disable acceptance evaluation')
    parser.add_argument('--assessment-scope', choices=('workload', 'engineering', 'acceptance'), default='workload',
                        help='Workload achievement and report validity (default); legacy threshold views are explicit opt-ins')
    for key, default in THRESHOLDS.items():
        parser.add_argument('--' + key.replace('_', '-'), type=float, default=default)
    args = parser.parse_args(argv)
    if args.output.suffix.lower() != '.docx':
        parser.error('--output must end in .docx')
    thresholds = {key: getattr(args, key) for key in THRESHOLDS}
    if any(not numeric(value) or value < 0 for value in thresholds.values()):
        parser.error('Review lines require finite nonnegative values')
    paths, links, planned = collect_inputs(args.run_dirs, args.matrix)
    if not paths and not planned:
        parser.error('Supply raw run directories or a matrix manifest')
    profile = None
    if args.acceptance_profile:
        if not args.acceptance_profile.is_file():
            parser.error('Acceptance profile file does not exist')
        profile = json.loads(args.acceptance_profile.read_text())
        if not isinstance(profile, dict) or profile.get('schema_version') != 1:
            parser.error('Acceptance profile must be a schema_version 1 object')
    policy = select_acceptance_policy(profile, args.acceptance_policy)
    analysis = build_analysis(paths, links, planned, thresholds, profile, acceptance_policy=policy,
                              assessment_scope=args.assessment_scope,
                              compatibility_paths=args.compatibility_run, review_context=args.review_context)
    if not analysis['runs']:
        print('No completed runs with usable measurements; no Word report generated')
        return 1
    render_docx(analysis, args.output, args.lang)
    args.output.with_suffix('.analysis.json').write_text(json.dumps(analysis, ensure_ascii=False, indent=2) + '\n')
    if analysis['acceptance_input']:
        args.output.with_suffix('.acceptance-profile.json').write_text(
            json.dumps(analysis['acceptance_input']['profile'], ensure_ascii=False, indent=2) + '\n')
    print(f'{len(analysis["groups"])} groups, {len(analysis["excluded"])} excluded; {args.output}')
    return 0 if analysis['groups'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        print(f'Word report failed: {error}', file=sys.stderr)
        sys.exit(1)
