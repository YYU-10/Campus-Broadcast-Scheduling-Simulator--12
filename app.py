from flask import Flask, render_template, jsonify, request
from datetime import datetime, timedelta
import uuid
import threading
import time as _time

app = Flask(__name__)

# --- In-memory data store ---
programs = {}
schedule = []
execution_log = []
log_version = 0
schedule_version = 0

sim_time = {
    'current': datetime.now().replace(hour=6, minute=0, second=0, microsecond=0),
    'running': False,
    'speed': 10
}
sim_lock = threading.Lock()

DAY_START_HOUR = 6
DAY_END_HOUR = 22


def get_sim_time():
    return sim_time['current']


def get_day_start():
    return get_sim_time().replace(hour=DAY_START_HOUR, minute=0, second=0, microsecond=0)


def get_day_end():
    return get_sim_time().replace(hour=DAY_END_HOUR, minute=0, second=0, microsecond=0)


def format_time(dt):
    return dt.strftime('%H:%M:%S')


def generate_id():
    return str(uuid.uuid4())[:8]


def add_log(action, detail, category='system'):
    global log_version
    execution_log.append({
        'id': generate_id(),
        'time': format_time(get_sim_time()),
        'real_time': datetime.now().strftime('%H:%M:%S'),
        'action': action,
        'detail': detail,
        'category': category
    })
    log_version += 1


def bump_schedule_version():
    global schedule_version
    schedule_version += 1


def rebuild_schedule():
    """Rebuild full day schedule from programs dict, ordered by priority."""
    global schedule
    now = get_sim_time()
    base_time = get_day_start()

    items = []
    for pid, prog in programs.items():
        items.append({
            'id': pid,
            'name': prog['name'],
            'type': prog['type'],
            'duration': prog['duration'],
            'priority': prog['priority'],
            'is_emergency': prog['type'] == '紧急通知',
            'inserted_at': prog.get('inserted_at'),
            'status': 'pending'
        })

    # Emergency items get placed at their insertion time, others sorted by priority
    emergency_items = [i for i in items if i['is_emergency']]
    normal_items = [i for i in items if not i['is_emergency']]
    normal_items.sort(key=lambda x: (x['priority'], x['name']))

    # Build schedule: start with normal items from day start
    new_schedule = []
    current_time = base_time

    # Place normal items sequentially by priority
    normal_slots = []
    for item in normal_items:
        slot = {
            **item,
            'start_time': current_time,
            'end_time': current_time + timedelta(minutes=item['duration'])
        }
        normal_slots.append(slot)
        current_time = slot['end_time']

    # Now insert emergency items at their recorded insertion times
    # Each emergency pushes subsequent items forward
    new_schedule = list(normal_slots)

    for em in sorted(emergency_items, key=lambda x: x['inserted_at'] or base_time):
        insert_time = em['inserted_at'] if em['inserted_at'] else now
        em_item = {
            **em,
            'start_time': insert_time,
            'end_time': insert_time + timedelta(minutes=em['duration'])
        }

        # Find where to insert based on time
        insert_idx = len(new_schedule)
        for i, slot in enumerate(new_schedule):
            if slot['start_time'] >= insert_time:
                insert_idx = i
                break
            elif slot['start_time'] < insert_time < slot['end_time']:
                # Split: this item gets interrupted
                insert_idx = i + 1
                # Adjust the interrupted item: it resumes after emergency
                remaining_duration = (slot['end_time'] - insert_time).total_seconds() / 60
                slot['end_time'] = insert_time
                slot['duration'] = (insert_time - slot['start_time']).total_seconds() / 60
                if remaining_duration > 0.5:
                    resume_item = {
                        'id': slot['id'] + '_r',
                        'name': slot['name'] + '(续)',
                        'type': slot['type'],
                        'duration': remaining_duration,
                        'priority': slot['priority'],
                        'is_emergency': False,
                        'inserted_at': None,
                        'status': 'pending',
                        'start_time': em_item['end_time'],
                        'end_time': em_item['end_time'] + timedelta(minutes=remaining_duration)
                    }
                    new_schedule.insert(insert_idx, resume_item)
                break

        new_schedule.insert(insert_idx, em_item)

        # Push all subsequent items forward
        push_time = em_item['end_time']
        for i in range(insert_idx + 1, len(new_schedule)):
            if new_schedule[i]['start_time'] < push_time:
                new_schedule[i]['start_time'] = push_time
                new_schedule[i]['end_time'] = push_time + timedelta(minutes=new_schedule[i]['duration'])
            push_time = new_schedule[i]['end_time']

    # Sort final schedule by start_time
    new_schedule.sort(key=lambda x: x['start_time'])

    # Remove zero-duration items
    new_schedule = [s for s in new_schedule if s['duration'] > 0.1]

    # Update statuses
    for item in new_schedule:
        if item['end_time'] <= now:
            item['status'] = 'completed'
        elif item['start_time'] <= now < item['end_time']:
            item['status'] = 'playing'
        else:
            item['status'] = 'pending'

    schedule = new_schedule
    bump_schedule_version()


def update_schedule_status():
    """Update playing status based on current sim time, log transitions."""
    now = get_sim_time()
    changed = False
    for item in schedule:
        old_status = item['status']
        if item['end_time'] <= now:
            item['status'] = 'completed'
            if old_status == 'playing':
                add_log('播放完成', f"节目《{item['name']}》播放完毕", 'play')
                changed = True
        elif item['start_time'] <= now < item['end_time']:
            item['status'] = 'playing'
            if old_status != 'playing':
                add_log('开始播放', f"节目《{item['name']}》开始播放", 'play')
                changed = True
        else:
            item['status'] = 'pending'
    if changed:
        bump_schedule_version()


def detect_conflicts():
    """Detect schedule conflicts: overlaps and day-end overflow."""
    conflicts = []
    for i in range(len(schedule) - 1):
        current_end = schedule[i]['end_time']
        next_start = schedule[i + 1]['start_time']
        if current_end > next_start:
            overlap = (current_end - next_start).total_seconds() / 60
            conflicts.append({
                'id': f"conflict_{i}",
                'type': 'overlap',
                'severity': 'high' if overlap > 5 else 'medium',
                'item1_id': schedule[i]['id'],
                'item1_name': schedule[i]['name'],
                'item1_type': schedule[i]['type'],
                'item1_start': format_time(schedule[i]['start_time']),
                'item1_end': format_time(current_end),
                'item2_id': schedule[i + 1]['id'],
                'item2_name': schedule[i + 1]['name'],
                'item2_type': schedule[i + 1]['type'],
                'item2_start': format_time(next_start),
                'item2_end': format_time(schedule[i + 1]['end_time']),
                'overlap_minutes': round(overlap, 1),
                'description': f"《{schedule[i]['name']}》与《{schedule[i + 1]['name']}》存在{overlap:.1f}分钟时间重叠"
            })

    day_end = get_day_end()
    if schedule:
        last = schedule[-1]
        if last['end_time'] > day_end:
            overflow = (last['end_time'] - day_end).total_seconds() / 60
            conflicts.append({
                'id': 'conflict_dayend',
                'type': 'overflow',
                'severity': 'high',
                'item1_id': last['id'],
                'item1_name': last['name'],
                'item1_type': last['type'],
                'item1_start': format_time(last['start_time']),
                'item1_end': format_time(last['end_time']),
                'item2_id': 'day_end',
                'item2_name': '播出日结束',
                'item2_type': 'system',
                'item2_start': format_time(day_end),
                'item2_end': format_time(day_end),
                'overlap_minutes': round(overflow, 1),
                'description': f"节目《{last['name']}》超出播出日结束时间{overflow:.1f}分钟"
            })

    # Check total scheduled time vs available time
    total_scheduled = sum(item['duration'] for item in schedule)
    available = (DAY_END_HOUR - DAY_START_HOUR) * 60
    if total_scheduled > available:
        conflicts.append({
            'id': 'conflict_total',
            'type': 'capacity',
            'severity': 'warning',
            'item1_id': 'total',
            'item1_name': '总节目时长',
            'item1_type': 'system',
            'item1_start': '',
            'item1_end': f'{total_scheduled:.0f}分钟',
            'item2_id': 'available',
            'item2_name': '可用时间',
            'item2_type': 'system',
            'item2_start': '',
            'item2_end': f'{available}分钟',
            'overlap_minutes': round(total_scheduled - available, 1),
            'description': f"总节目时长({total_scheduled:.0f}分钟)超出可用播出时间({available}分钟)，超出{total_scheduled - available:.0f}分钟"
        })

    return conflicts


def get_schedule_stats():
    """Get summary statistics for the schedule."""
    if not schedule:
        return {'total_programs': 0, 'total_duration': 0, 'completed': 0, 'playing': 0, 'pending': 0, 'emergency_count': 0}

    return {
        'total_programs': len(schedule),
        'total_duration': sum(item['duration'] for item in schedule),
        'completed': sum(1 for item in schedule if item['status'] == 'completed'),
        'playing': sum(1 for item in schedule if item['status'] == 'playing'),
        'pending': sum(1 for item in schedule if item['status'] == 'pending'),
        'emergency_count': sum(1 for item in schedule if item.get('is_emergency'))
    }


# --- Routes ---
@app.route('/')
def index():
    return render_template('index.html')


# --- API ---
@app.route('/api/programs', methods=['GET'])
def api_get_programs():
    return jsonify(list(programs.values()))


@app.route('/api/programs', methods=['POST'])
def api_create_program():
    data = request.json
    pid = generate_id()
    program = {
        'id': pid,
        'name': data['name'],
        'type': data['type'],
        'duration': int(data['duration']),
        'priority': int(data['priority']),
        'created_at': format_time(get_sim_time())
    }
    programs[pid] = program
    add_log('创建节目', f"创建了{program['type']}《{program['name']}》，时长{program['duration']}分钟，优先级{program['priority']}", 'create')
    rebuild_schedule()
    return jsonify(program), 201


@app.route('/api/programs/<pid>', methods=['DELETE'])
def api_delete_program(pid):
    if pid in programs:
        prog = programs.pop(pid)
        add_log('删除节目', f"删除了节目《{prog['name']}》", 'delete')
        rebuild_schedule()
        return jsonify({'success': True})
    return jsonify({'error': 'Not found'}), 404


@app.route('/api/schedule', methods=['GET'])
def api_get_schedule():
    update_schedule_status()
    result = []
    for item in schedule:
        result.append({
            'id': item['id'],
            'name': item['name'],
            'type': item['type'],
            'duration': round(item['duration'], 1),
            'priority': item['priority'],
            'start_time': format_time(item['start_time']),
            'end_time': format_time(item['end_time']),
            'status': item['status'],
            'is_emergency': item.get('is_emergency', False)
        })
    return jsonify(result)


@app.route('/api/emergency', methods=['POST'])
def api_insert_emergency():
    data = request.json
    pid = generate_id()
    now = get_sim_time()

    program = {
        'id': pid,
        'name': data['name'],
        'type': '紧急通知',
        'duration': int(data.get('duration', 5)),
        'priority': 0,
        'created_at': format_time(now),
        'inserted_at': now
    }
    programs[pid] = program

    # Log the emergency insertion
    add_log('紧急插播', f"插入紧急通知《{program['name']}》，时长{program['duration']}分钟", 'emergency')

    # Find currently playing or next upcoming item
    interrupted_name = None
    for item in schedule:
        if item['status'] == 'playing':
            interrupted_name = item['name']
            break

    # Rebuild entire schedule with emergency properly positioned
    rebuild_schedule()

    # Log the rescheduling details
    if interrupted_name:
        add_log('节目中断', f"节目《{interrupted_name}》被紧急通知中断", 'emergency')

    # Log the shift of subsequent programs
    shifted_items = [item for item in schedule if item['start_time'] > now and not item.get('is_emergency')]
    if shifted_items:
        names = '、'.join([f"《{s['name']}》" for s in shifted_items[:5]])
        suffix = f"等{len(shifted_items)}个节目" if len(shifted_items) > 5 else ''
        add_log('节目顺延', f"后续节目{names}{suffix}已重新排列时间", 'reschedule')

    # Detect new conflicts
    conflicts = detect_conflicts()
    if conflicts:
        add_log('冲突告警', f"检测到{len(conflicts)}个排程冲突", 'conflict')

    return jsonify({'success': True, 'program': program, 'conflicts': len(conflicts)}), 201


@app.route('/api/conflicts', methods=['GET'])
def api_get_conflicts():
    update_schedule_status()
    return jsonify(detect_conflicts())


@app.route('/api/logs', methods=['GET'])
def api_get_logs():
    return jsonify(list(reversed(execution_log[-200:])))


@app.route('/api/stats', methods=['GET'])
def api_get_stats():
    update_schedule_status()
    return jsonify(get_schedule_stats())


@app.route('/api/state', methods=['GET'])
def api_get_state():
    """Unified state endpoint for efficient polling."""
    update_schedule_status()
    return jsonify({
        'time': {
            'current': format_time(get_sim_time()),
            'running': sim_time['running'],
            'speed': sim_time['speed']
        },
        'stats': get_schedule_stats(),
        'schedule_version': schedule_version,
        'log_version': log_version,
        'conflict_count': len(detect_conflicts())
    })


@app.route('/api/time', methods=['GET'])
def api_get_time():
    update_schedule_status()
    return jsonify({
        'current': format_time(get_sim_time()),
        'running': sim_time['running'],
        'speed': sim_time['speed']
    })


@app.route('/api/time/advance', methods=['POST'])
def api_advance_time():
    data = request.json
    minutes = int(data.get('minutes', 1))
    with sim_lock:
        sim_time['current'] += timedelta(minutes=minutes)
    update_schedule_status()
    add_log('时间推进', f"模拟时间推进{minutes}分钟，当前时间 {format_time(get_sim_time())}", 'time')
    return jsonify({'current': format_time(get_sim_time())})


@app.route('/api/time/set', methods=['POST'])
def api_set_time():
    data = request.json
    hour = int(data.get('hour', 6))
    minute = int(data.get('minute', 0))
    with sim_lock:
        sim_time['current'] = sim_time['current'].replace(hour=hour, minute=minute, second=0)
    update_schedule_status()
    add_log('设置时间', f"模拟时间设置为 {format_time(get_sim_time())}", 'time')
    return jsonify({'current': format_time(get_sim_time())})


@app.route('/api/time/start', methods=['POST'])
def api_start_time():
    data = request.json or {}
    speed = int(data.get('speed', sim_time['speed']))
    sim_time['running'] = True
    sim_time['speed'] = speed
    add_log('开始模拟', f"模拟时钟启动，速度 x{speed}", 'time')
    bump_schedule_version()
    return jsonify({'running': True, 'speed': speed})


@app.route('/api/time/pause', methods=['POST'])
def api_pause_time():
    sim_time['running'] = False
    add_log('暂停模拟', f"模拟时钟已暂停，当前时间 {format_time(get_sim_time())}", 'time')
    bump_schedule_version()
    return jsonify({'running': False, 'speed': sim_time['speed']})


@app.route('/api/time/speed', methods=['POST'])
def api_set_speed():
    data = request.json
    speed = int(data.get('speed', 10))
    sim_time['speed'] = speed
    add_log('调整速度', f"模拟速度调整为 x{speed}", 'time')
    return jsonify({'running': sim_time['running'], 'speed': speed})


@app.route('/api/time/tick', methods=['POST'])
def api_tick_time():
    """Called by frontend timer to advance time when running."""
    if sim_time['running']:
        with sim_lock:
            sim_time['current'] += timedelta(seconds=sim_time['speed'])
        update_schedule_status()
    return jsonify({
        'current': format_time(get_sim_time()),
        'running': sim_time['running'],
        'speed': sim_time['speed'],
        'schedule_version': schedule_version,
        'log_version': log_version
    })


@app.route('/api/reset', methods=['POST'])
def api_reset_all():
    global programs, schedule, execution_log, schedule_version, log_version
    programs = {}
    schedule = []
    execution_log = []
    schedule_version = 0
    log_version = 0
    sim_time['current'] = datetime.now().replace(hour=6, minute=0, second=0, microsecond=0)
    sim_time['running'] = False
    sim_time['speed'] = 10
    add_log('系统重置', '所有数据已清空，模拟时间重置为06:00', 'system')
    return jsonify({'success': True})


@app.route('/api/demo', methods=['POST'])
def api_load_demo():
    """Load demo programs for quick testing."""
    demo_programs = [
        {'name': '晨间新闻', 'type': '新闻播报', 'duration': 15, 'priority': 2},
        {'name': '校园晨曲', 'type': '音乐节目', 'duration': 20, 'priority': 3},
        {'name': '英语听力训练', 'type': '英语角', 'duration': 25, 'priority': 4},
        {'name': '课间音乐', 'type': '音乐节目', 'duration': 10, 'priority': 5},
        {'name': '午间通知', 'type': '校园通知', 'duration': 10, 'priority': 1},
        {'name': '文学欣赏', 'type': '文艺欣赏', 'duration': 20, 'priority': 6},
        {'name': '体育广播操', 'type': '体育时间', 'duration': 15, 'priority': 3},
        {'name': '晚间新闻', 'type': '新闻播报', 'duration': 15, 'priority': 2},
    ]
    for prog in demo_programs:
        pid = generate_id()
        programs[pid] = {
            'id': pid,
            'name': prog['name'],
            'type': prog['type'],
            'duration': prog['duration'],
            'priority': prog['priority'],
            'created_at': format_time(get_sim_time())
        }
    rebuild_schedule()
    add_log('加载演示', f"已加载{len(demo_programs)}个演示广播节目", 'system')
    return jsonify({'success': True, 'count': len(demo_programs)})


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000)
