#!/usr/bin/env python3
"""Generate iOS/Cocos analysis DOCX from raw runs using the shared report model.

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

from generate_matrix_report import THRESHOLDS, collect_inputs, summarize
from generate_report import numeric, redact
from report_presentation import stress_chart_data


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
    'actual_rate_per_second': ('Completed workload (legacy attempted fallback)', '完成负载（旧数据回退为发起量）', 'samples/s', 1),
    'issued_rate_per_second': ('Issued workload', '发送负载', 'samples/s', 1),
    'completed_rate_per_second': ('Completed workload', '成功完成负载', 'samples/s', 1),
    'cocos_scene_update_mean_ms': ('Scene update mean', '场景更新平均耗时', 'ms', 1),
    'cocos_scene_update_window_p99_max_ms': ('Maximum window scene P99', '场景更新窗口 P99 最大值', 'ms', 1),
    'cocos_created_nodes': ('Nodes created', '创建节点数', 'count', 1),
    'cocos_destroyed_nodes': ('Nodes destroyed', '销毁节点数', 'count', 1),
    'cocos_transform_updates': ('Node transform updates', '节点变换次数', 'count', 1),
    'cocos_active_nodes_peak': ('Active nodes peak', '活动节点峰值', 'count', 1),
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
    'network_process_rx_bytes': ('Process received bytes', '进程接收字节数', 'bytes', 1),
    'network_process_tx_bytes': ('Process transmitted bytes', '进程发送字节数', 'bytes', 1),
    'render_fps': ('Render loop FPS', '渲染循环 FPS', 'FPS', 1),
    'frame_time_p95_ms': ('Frame time P95', '帧耗时 P95', 'ms', 1),
    'frame_time_p99_ms': ('Frame time P99', '帧耗时 P99', 'ms', 1),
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
    en, zh, unit, divisor = METRIC_LABELS.get(base, (base, base, '', 1))
    label = tr(lang, en, zh)
    if key.endswith('_relative_pct'):
        return label + tr(lang, ' relative change', ' 相对变化'), '%', 1
    if key.endswith('_delta'):
        unit = 'pp' if base.startswith('cpu_') else unit
        label += tr(lang, ' delta', ' 差值')
    return label, unit, divisor


def metric_row(key, values, lang):
    label, unit, divisor = metric_info(key, lang)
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
    return translations.get(reason, reason) if lang == 'zh' else reason


def build_analysis(paths, links=None, planned=None, thresholds=None):
    result = summarize(paths, links, thresholds)
    result['excluded'].extend(planned or [])
    result['generated_at_utc'] = datetime.now(timezone.utc).isoformat()
    result['report_generator'] = 'ft-perf-word-v1'
    result['source_files'] = []
    for path in paths:
        for name in ('run.json', 'summary.json', 'stress.jsonl', 'compatibility.jsonl',
                     'resource_samples.jsonl', 'frame_samples.jsonl', 'replay_samples.jsonl'):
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
    section.top_margin = section.bottom_margin = Cm(1.8)
    section.left_margin = section.right_margin = Cm(1.8)
    for name in ('Normal', 'Title', 'Subtitle', 'Heading 1', 'Heading 2', 'Heading 3'):
        style = doc.styles[name]
        style.font.name = 'Arial'
        style.font.color.rgb = RGBColor(0, 0, 0)
        fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        for key in list(fonts.attrib):
            if 'theme' in key.lower():
                del fonts.attrib[key]
        fonts.set(qn('w:eastAsia'), 'Heiti SC')
        for border in list(style.element.xpath('./w:pPr/w:pBdr')):
            border.getparent().remove(border)
    doc.styles['Normal'].font.size = Pt(10)
    doc.styles['Normal'].paragraph_format.space_after = Pt(7)
    doc.styles['Normal'].paragraph_format.line_spacing = 1.15
    doc.styles['Title'].font.size = Pt(23)
    doc.styles['Heading 1'].font.size = Pt(16)
    doc.styles['Heading 2'].font.size = Pt(12)
    footer = section.footer.paragraphs[0]
    footer.add_run(tr(lang, 'SDK performance evidence   Page ', 'SDK 性能测试证据   页 '))
    field = OxmlElement('w:fldSimple'); field.set(qn('w:instr'), 'PAGE')
    footer._p.append(field)
    footer.style = doc.styles['Normal']
    doc.core_properties.author = 'FT SDK Performance Test Hub'
    doc.core_properties.subject = tr(lang, 'iOS and Cocos performance test evidence', 'iOS 与 Cocos 性能测试证据')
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
                element = OxmlElement('w:' + edge); element.set(qn('w:w'), '85'); element.set(qn('w:type'), 'dxa'); margins.append(element)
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
    font_paths = ['/System/Library/Fonts/Supplemental/Arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf']
    font_path = next((p for p in font_paths if Path(p).exists()), None)
    font = ImageFont.truetype(font_path, 23) if font_path else ImageFont.load_default(size=23)
    title_font = ImageFont.truetype(font_path, 30) if font_path else ImageFont.load_default(size=30)
    for start in range(0, len(groups), 6):
        selected = groups[start:start+6]
        labels, metrics, targets = [], [], []
        for i, group in enumerate(selected, start+1):
            c = group['conditions']; target = (c.get('config') or {}).get('rate_per_second')
            tier = 'medium' if c.get('scenario') == 'sdk_medium' or target == (c.get('workload') or {}).get('medium_rate_per_second') else 'light'
            state = 'on' if c.get('replay_enabled') else 'off'
            scene = (c.get('requested_engine') or {}).get('scene', '')
            labels.append(f'C{i} {c["scenario"]}\n{tier} {target} sample/s\nR:{state} {scene}')
            metrics.append({key:value.get('median') for key,value in group['metrics'].items()})
            targets.append(target)
        for spec in stress_chart_data(labels, metrics, targets):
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
            group_width=(right-left)/max(1,len(labels)); count=len(spec['series']); width=group_width*.72/count
            for i,label in enumerate(labels):
                center=left+(i+.5)*group_width
                draw.multiline_text((center,540),label,font=font,fill='#334155',anchor='ma',align='center')
                for j,series in enumerate(spec['series']):
                    value=series['values'][i]; x=center-group_width*.36+j*width
                    if numeric(value):
                        y=bottom-value/ceiling*(bottom-top)
                        draw.rectangle((x+3,y,x+width-3,bottom),fill=series['color'])
                        text=f'{value:,.2f}'.rstrip('0').rstrip('.')
                    else: y=bottom; text='N/A'
                    draw.text((x+width/2,y-28),text,font=font,fill='#172033',anchor='ma')
            draw.text((30,670),'Unit: '+(spec['unit'] or 'calls'),font=font,fill='#475569')
            stream=BytesIO(); image.save(stream,format='PNG'); stream.seek(0)
            paragraph=doc.add_paragraph(); paragraph.paragraph_format.keep_with_next=True
            paragraph.add_run().add_picture(stream,width=Cm(17.4))
            doc.add_paragraph(spec['note']).paragraph_format.space_after=Pt(10)


def render_docx(analysis, output, lang='en'):
    doc = document_setup(lang)
    groups = analysis['groups']
    platforms = sorted({g['conditions']['platform'] for g in groups})
    platform = ' '.join('iOS' if p == 'ios' else 'Cocos' for p in platforms) or 'SDK'
    title = platform + tr(lang, ' SDK Performance Test Analysis', ' SDK 性能测试分析报告')
    doc.core_properties.title = title
    doc.add_paragraph(title, 'Title')
    if analysis.get('fixture_only') or any(g['conditions'].get('evidence_kind') == 'synthetic_report_fixture' for g in groups):
        doc.add_paragraph(tr(lang, 'Synthetic layout fixture only. No SDK or device performance test was executed.',
                             '仅用于版式验证的合成数据。未执行 SDK 或设备性能测试。'))
    functional = any(g['status'] == 'functional_only' for g in groups)
    doc.add_paragraph(tr(lang,
        'This report supports SDK integration review using structured workload, resource and frame evidence. '
        'Device acceptance is not evaluated, and no optimal configuration is established.',
        '本报告依据结构化负载、资源和帧数据，供 SDK 集成人员核查测试结果。报告不执行真机验收，当前未形成最优配置结论。'))
    if functional:
        doc.add_paragraph(tr(lang, 'Simulator or debug groups provide functional evidence only and cannot support device performance conclusions.',
                             '包含模拟器或 Debug 组；这些组仅验证功能与数据链路，不能用于真机性能结论。'))
    doc.add_paragraph(tr(lang, f'{len(groups)} configuration groups · {len(analysis["runs"])} valid runs · {len(analysis["excluded"])} excluded entries',
                         f'{len(groups)} 个配置组 · {len(analysis["runs"])} 个有效运行 · {len(analysis["excluded"])} 项排除记录'))
    doc.add_heading(tr(lang, 'Evidence overview', '证据概览'), 1)
    overview = []
    for i, group in enumerate(groups, 1):
        c = group['conditions']; work = c.get('config') or {}
        switch = '' if c['platform'] != 'cocos' else ' ' + replay_switch_label(c, lang)
        overview.append([f'C{i} {c["platform"]} {c["scenario"]}' + switch, work.get('rate_per_second'),
                         group['valid_repetitions'], group['independent_baselines'], evidence_label(group['status'], lang)])
    add_table(doc, [tr(lang, 'Group and scenario', '组与场景'), 'samples/s', tr(lang, 'Runs', '运行数'),
                    tr(lang, 'Baselines', '独立基线'), tr(lang, 'Scope', '证据范围')], overview, [6, 2, 1.6, 2, 5.8])
    if groups:
        doc.add_heading(tr(lang, 'Workload charts', '负载对比图'), 1)
        add_stress_charts(doc, groups, lang)
    doc.add_heading(tr(lang, 'Measurement definitions', '测试口径'), 1)
    for en, zh in [
        ('A sample is one workload attempt, not a count of accepted, cached or uploaded SDK events. API return latency excludes HTTP waiting and does not prove ingestion.',
         '一个 sample 表示一次负载尝试，不等于 SDK 接收、缓存或上传的数据条数。API 返回耗时不含 HTTP 等待，也不证明服务端入库。'),
        ('Only measured windows are included. Resource means are interval-weighted; frame quantiles merge raw frames per run. Repetition tables show median and min–max of per-run results. N/A means unavailable, never zero.',
         '仅统计 measured 阶段。资源均值按采样时长加权；帧分位数在每次运行内合并原始帧计算。重复结果展示各次指标的中位数与最小至最大值。N/A 表示不可用，不代表零。'),
        ('Comparisons require matching device, build, workload, sampling interval, scene, cache and thermal conditions. Footprint, RSS and PSS remain distinct. CPU deltas use percentage points.',
         '配对需要设备、构建、负载、采样周期、场景、缓存与温度条件匹配。footprint、RSS 与 PSS 分别解释；CPU 差值使用百分点。'),
        ('Render loop FPS does not measure display presentation. Replay observation-window FPS is distinct from exact recording FPS. Missing recording duration cannot be replaced by the workload duration.',
         '渲染循环 FPS 不等于屏幕实际呈现帧率。Replay 观察窗口保存 FPS 与有效录制时长下的保存 FPS 分开计算；缺失录制时长时不使用负载时长替代。'),
    ]:
        doc.add_paragraph(tr(lang, en, zh))
    for index, group in enumerate(groups, 1):
        if index == 1:
            doc.add_page_break()
        c = group['conditions']; work = c.get('config') or {}; device = c.get('device') or {}
        doc.add_heading(f'C{index} ' + tr(lang, 'Test conditions and results', '测试条件与结果'), 1)
        doc.add_paragraph(f'{c["platform"]} · {c.get("native_platform") or c["platform"]} · {c["scenario"]} · {evidence_label(group["status"], lang)}').paragraph_format.keep_with_next = True
        doc.add_paragraph(tr(lang, 'Device and build: ', '设备与构建：') + ' · '.join(text(value) for value in
                          (device.get('model'), device.get('os_version'), c.get('build_type'))) +
                          tr(lang, f' · simulator={text(device.get("simulator"))} · {text(device.get("cpu_core_count"))} cores',
                                   f' · 模拟器={text(device.get("simulator"))} · {text(device.get("cpu_core_count"))} 核')).paragraph_format.keep_with_next = True
        versions = {key: c[key] for key in ('sdk_version', 'session_replay_version', 'sdk_versions', 'creator_version') if c.get(key)}
        doc.add_paragraph(tr(lang, 'Dependencies: ', '依赖版本：') + text(versions))
        doc.add_paragraph(tr(lang, 'Workload: ', '负载配置：') + f'{text(work.get("rate_per_second"))} samples/s · {text(work.get("duration_seconds"))} s · ' +
                          tr(lang, f'{text(work.get("thread_count"))} producer threads', f'{text(work.get("thread_count"))} 个生产线程'))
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
        doc.add_heading(tr(lang, 'Throughput resources and frames', '吞吐资源与帧指标'), 2)
        keys = ['actual_rate_per_second', 'issued_rate_per_second', 'completed_rate_per_second',
                'sample_duration_p95_ms', 'sample_duration_p99_ms', 'http_duration_p95_ms', 'http_duration_p99_ms',
                'sample_target_count', 'sample_attempted_count', 'sample_completed_count', 'sample_failed_count',
                'sample_not_started_count', 'sample_backpressure_count', 'sample_inflight_peak', 'production_duration_ms', 'throughput_ratio', 'sdk_api_duration_p95_ms', 'sdk_api_duration_p99_ms',
                'cpu_process_pct_total', 'memory_phys_footprint_bytes', 'memory_resident_bytes', 'memory_pss_kb',
                'render_fps', 'frame_time_p95_ms', 'frame_time_p99_ms', 'slow_frame_ratio']
        native = c.get('native_platform') or c['platform']
        keys = [key for key in keys if not (native == 'ios' and key == 'memory_pss_kb') and not (native == 'android' and key in ('memory_phys_footprint_bytes', 'memory_resident_bytes'))]
        if c['platform'] == 'cocos':
            keys += ['cocos_scene_update_mean_ms', 'cocos_scene_update_window_p99_max_ms',
                     'cocos_created_nodes', 'cocos_destroyed_nodes', 'cocos_transform_updates', 'cocos_active_nodes_peak', 'replay_saved_fps', 'replay_observed_saved_fps', 'replay_image_mib_per_min',
                     'replay_image_payload_bytes', 'replay_segment_payload_bytes', 'replay_generated_observed_mib_per_min',
                     'replay_drain_image_payload_bytes', 'replay_drain_segment_payload_bytes', 'replay_upload_bytes']
            doc.add_paragraph(tr(lang,
                'Replay image and segment bytes are generated payload, not upload traffic. Observed rates use the measured observation window; drain bytes are separate. Actual upload bytes remain unavailable.',
                'Replay 图片与分段字节为生成的数据量，不等于上传流量。观察速率按测量阶段观察窗口计算，结束尾段字节单独统计，实际上传字节仍不可用。'))
        headers = [tr(lang, 'Metric', '指标'), tr(lang, 'Unit', '单位'), tr(lang, 'Median', '中位数'), tr(lang, 'Range', '范围'), 'n']
        add_table(doc, headers, [metric_row(key, group['metrics'].get(key, {}), lang) for key in keys], [6.1, 2, 2.7, 5.3, 1.3])
        doc.add_heading(tr(lang, 'SDK-off baseline differences and anomaly evidence', 'SDK 关闭基线差异与异常证据'), 2)
        if c['scenario'] == 'baseline':
            doc.add_paragraph(tr(lang, 'This is an SDK-off baseline. SDK overhead comparisons do not apply.', '本组为 SDK 关闭基线，不计算 SDK 开销差值。'))
        else:
            doc.add_paragraph(tr(lang, f'{group["paired_repetitions"]} valid pairs using {group["independent_baselines"]} independent baselines.',
                                     f'{group["paired_repetitions"]} 个有效配对，使用 {group["independent_baselines"]} 个独立基线。'))
            delta_keys = [key for key in group['paired_deltas'] if key.endswith('_delta') or key == 'render_fps_relative_pct']
            delta_keys = [key for key in delta_keys if not (native == 'ios' and key == 'memory_pss_kb_delta') and not (native == 'android' and key in ('memory_phys_footprint_bytes_delta', 'memory_resident_bytes_delta'))]
            if delta_keys:
                add_table(doc, headers, [metric_row(key, group['paired_deltas'][key], lang) for key in delta_keys], [6.1, 2, 2.7, 5.3, 1.3])
            else:
                doc.add_paragraph(tr(lang, 'Matched baseline deltas unavailable.', '无可用的匹配基线差值。'))
            reasons = sorted({reason for row in analysis['runs'] if row['group_id'] == group['group_id'] and not row['pair']['eligible'] for reason in row['pair']['reasons']})
            for reason in reasons:
                doc.add_paragraph(tr(lang, 'Pair excluded: ', '配对排除原因：') + text(reason_text(reason, lang)))
        if c['platform'] == 'cocos' and c.get('replay_enabled') is True and c['scenario'] != 'baseline':
            doc.add_heading(tr(lang, 'Replay increment relative to SDK without Replay', 'Replay 相对无录制 SDK 的增量'), 2)
            doc.add_paragraph(tr(lang,
                f'{group["replay_paired_repetitions"]} valid pairs using {group["independent_replay_controls"]} independent no-Replay controls.',
                f'{group["replay_paired_repetitions"]} 个有效配对，使用 {group["independent_replay_controls"]} 个独立无 Replay 对照。'))
            replay_keys = [key for key in group['replay_paired_deltas'] if key.endswith('_delta') or key == 'render_fps_relative_pct']
            replay_keys = [key for key in replay_keys if not (native == 'ios' and key == 'memory_pss_kb_delta') and not (native == 'android' and key in ('memory_phys_footprint_bytes_delta', 'memory_resident_bytes_delta'))]
            if replay_keys:
                add_table(doc, headers, [metric_row(key, group['replay_paired_deltas'][key], lang) for key in replay_keys], [6.1, 2, 2.7, 5.3, 1.3])
            else:
                doc.add_paragraph(tr(lang, 'N/A: no valid matched Replay control differences.', 'N/A：没有有效的 Replay 对照差值。'))
            replay_reasons = sorted({reason for row in analysis['runs'] if row['group_id'] == group['group_id'] and not row['replay_pair']['eligible'] for reason in row['replay_pair']['reasons']})
            for reason in replay_reasons:
                doc.add_paragraph(tr(lang, 'Replay pair excluded: ', 'Replay 配对排除原因：') + text(reason_text(reason, lang)))
        for concern in group['concerns']:
            doc.add_paragraph(tr(lang, 'Limitation: ', '局限：') + text(reason_text(concern, lang)))
        if group['review_flags']:
            for flag in group['review_flags']:
                label, unit, divisor = metric_info(flag['metric'], lang)
                doc.add_paragraph(tr(lang, 'Review: ', '待核查：') + f'{label} {number(flag["median"]/divisor)} {unit}; ' +
                                  tr(lang, 'review line ', '检查阈值 ') + f'{number(flag["threshold"]/divisor)} {unit}. ' + text(reason_text(flag['reason'], lang)))
        else:
            doc.add_paragraph(tr(lang, 'No available median crossed the configured review lines. This is not proof of no overhead or a passed performance test.',
                                     '可用中位数未触发配置的检查阈值；这不能证明无开销，也不代表性能测试通过。'))
        doc.add_paragraph(tr(lang, 'SDK internal logs and server ingestion are not verified by this report. Failed or incomplete runs are listed separately rather than silently treated as successful measurements.',
                                 '本报告未核验 SDK 内部日志和服务端入库。失败或未完成运行单独列出，不计为成功测量。'))
    doc.add_heading(tr(lang, 'Tuning decisions and further validation', '调优决策与后续验证'), 1)
    doc.add_paragraph(tr(lang, 'No optimal load, game FPS or quality preset is recommended from these artifacts alone. Verify physical Release repetitions and compatibility first. For Cocos, complete iOS G1 acceptance before measurements; then vary one game or Replay setting at a time with a matching baseline.',
                             '仅凭这些产物不推荐最优负载、游戏 FPS 或画质。先补齐真机 Release 重复运行及兼容性验收；Cocos 实测须先通过 iOS G1，再逐项改变游戏或 Replay 设置并配对相同条件的基线。'))
    doc.add_paragraph(tr(lang, 'A review-line crossing identifies a follow-up measurement, not a bottleneck cause. Correlate device profiling, frame timing, workload HTTP and actual upload evidence before attributing changes to the SDK.',
                             '超出检查阈值仅用于确定复测项，不能直接定位瓶颈。归因前应核对设备分析工具、帧时间、负载 HTTP 和真实上传证据。'))
    doc.add_heading(tr(lang, 'Excluded runs and source index', '排除记录与数据索引'), 1)
    if analysis['excluded']:
        for row in analysis['excluded']:
            if row.get('metrics'):
                doc.add_paragraph(tr(lang, 'Excluded run load evidence ', '排除运行的负载证据 ') + text(row.get('run_id')))
                add_table(doc, [tr(lang, 'Metric', '指标'), tr(lang, 'Value', '值')],
                    [[metric_info(k,lang)[0], row['metrics'].get(k)] for k in ('sample_target_count','sample_attempted_count','sample_completed_count','sample_failed_count','sample_not_started_count','issued_rate_per_second','actual_rate_per_second')], [10,7.4])
        add_table(doc, [tr(lang, 'Run or input', '运行或输入'), tr(lang, 'Reason', '原因')],
                  [[row.get('run_id') or Path(row.get('path', '')).name, row.get('reason')] for row in analysis['excluded']], [6, 11.4])
    else:
        doc.add_paragraph(tr(lang, 'No runs were excluded by raw-data validation.', '原始数据校验未排除运行。'))
    for i, group in enumerate(groups, 1):
        doc.add_paragraph(f'C{i}: ' + ', '.join(group['run_ids']))
    doc.add_paragraph(tr(lang, 'Machine-readable evidence: ', '机器可读证据：') + output.with_suffix('.analysis.json').name)
    doc.add_paragraph(tr(lang, 'The companion JSON contains complete conditions, review thresholds, per-run metrics, baseline identities and source SHA256 hashes. Hashes support reproducibility and do not certify device authenticity or acceptance.',
                             '配套 JSON 保存完整条件、检查阈值、单次指标、基线标识与源文件 SHA256。哈希用于复现核对，不证明设备真实性或验收通过。'))
    output.parent.mkdir(parents=True, exist_ok=True)
    doc.save(output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dirs', nargs='*', type=Path)
    parser.add_argument('--matrix', action='append', type=Path, default=[])
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--lang', choices=('en', 'zh'), default='en')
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
    analysis = build_analysis(paths, links, planned, thresholds)
    render_docx(analysis, args.output, args.lang)
    args.output.with_suffix('.analysis.json').write_text(json.dumps(analysis, ensure_ascii=False, indent=2) + '\n')
    print(f'{len(analysis["groups"])} groups, {len(analysis["excluded"])} excluded; {args.output}')
    return 0 if analysis['groups'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        print(f'Word report failed: {error}', file=sys.stderr)
        sys.exit(1)
