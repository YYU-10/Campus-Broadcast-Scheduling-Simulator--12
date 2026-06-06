// === State ===
let state = {
    running: false,
    speed: 10,
    scheduleVersion: -1,
    logVersion: -1,
    currentTab: 'timeline',
    logFilter: 'all',
    tickTimer: null,
    pollTimer: null,
    lastLogCount: 0
};

// === Init ===
document.addEventListener('DOMContentLoaded', () => {
    initTabs();
    loadAll();
    startPolling();
});

function initTabs() {
    document.querySelectorAll('.tab').forEach(tab => {
        tab.addEventListener('click', () => {
            document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
            document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
            tab.classList.add('active');
            const tabName = tab.dataset.tab;
            document.getElementById('tab-' + tabName).classList.add('active');
            state.currentTab = tabName;
            refreshTab(tabName);
        });
    });
}

async function loadAll() {
    await Promise.all([
        refreshTime(),
        loadSchedule(),
        loadPrograms(),
        loadConflicts(),
        refreshLogs()
    ]);
}

// === Polling System ===
function startPolling() {
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = setInterval(pollState, 800);
}

async function pollState() {
    try {
        if (state.running) {
            const data = await api('/api/time/tick', 'POST');
            updateClockDisplay(data.current, true);

            if (data.schedule_version !== state.scheduleVersion) {
                state.scheduleVersion = data.schedule_version;
                loadSchedule();
            }
            if (data.log_version !== state.logVersion) {
                state.logVersion = data.log_version;
                if (state.currentTab === 'logs') refreshLogs();
                updateLogBadge();
            }
        } else {
            const data = await api('/api/state');
            updateClockDisplay(data.time.current, data.time.running);
            updateHeaderStats(data.stats, data.conflict_count);

            if (data.schedule_version !== state.scheduleVersion) {
                state.scheduleVersion = data.schedule_version;
                loadSchedule();
            }
            if (data.log_version !== state.logVersion) {
                state.logVersion = data.log_version;
                if (state.currentTab === 'logs') refreshLogs();
            }
        }
    } catch (e) {
        // Silent retry on network errors
    }
}

function refreshTab(tab) {
    if (tab === 'timeline') loadSchedule();
    else if (tab === 'programs') loadPrograms();
    else if (tab === 'conflicts') loadConflicts();
    else if (tab === 'logs') refreshLogs();
}

// === API Helper ===
async function api(url, method = 'GET', data = null) {
    const opts = { method, headers: { 'Content-Type': 'application/json' } };
    if (data) opts.body = JSON.stringify(data);
    const res = await fetch(url, opts);
    return res.json();
}

// === Clock & Simulation Controls ===
function updateClockDisplay(timeStr, running) {
    document.getElementById('sim-time').textContent = timeStr;
    state.running = running;

    const statusEl = document.getElementById('clock-status');
    statusEl.textContent = running ? '运行中' : '已暂停';
    statusEl.classList.toggle('running', running);

    document.getElementById('btn-play').classList.toggle('active', running);
    document.getElementById('btn-pause').classList.toggle('active', !running);

    // Update timeline current-time marker without full reload
    updateTimelineMarker(timeStr);
    updateNowPlaying();
}

function updateHeaderStats(stats, conflictCount) {
    if (stats) {
        document.getElementById('stat-total').textContent = `节目: ${stats.total_programs}`;
        document.getElementById('stat-playing').textContent = `播放中: ${stats.playing}`;
        document.getElementById('stat-conflicts').textContent = `冲突: ${conflictCount || 0}`;
    }
    // Update conflict badge
    const badge = document.getElementById('conflict-badge');
    if (conflictCount > 0) {
        badge.style.display = 'inline';
        badge.textContent = conflictCount;
    } else {
        badge.style.display = 'none';
    }
}

async function refreshTime() {
    const data = await api('/api/time');
    updateClockDisplay(data.current, data.running);
    state.speed = data.speed;
    updateSpeedButtons(data.speed);
}

async function startSim() {
    const data = await api('/api/time/start', 'POST', { speed: state.speed });
    updateClockDisplay(document.getElementById('sim-time').textContent, true);
    showToast('模拟开始运行', 'success');
}

async function pauseSim() {
    const data = await api('/api/time/pause', 'POST');
    updateClockDisplay(document.getElementById('sim-time').textContent, false);
    showToast('模拟已暂停', 'info');
}

async function setSpeed(speed) {
    state.speed = speed;
    await api('/api/time/speed', 'POST', { speed });
    updateSpeedButtons(speed);
    showToast(`模拟速度: x${speed}`, 'info');
}

function updateSpeedButtons(speed) {
    document.querySelectorAll('.speed-btn').forEach(btn => {
        btn.classList.toggle('active', parseInt(btn.dataset.speed) === speed);
    });
}

async function advanceTime(minutes) {
    await api('/api/time/advance', 'POST', { minutes });
    const data = await api('/api/state');
    updateClockDisplay(data.time.current, data.time.running);
    updateHeaderStats(data.stats, data.conflict_count);
    state.scheduleVersion = data.schedule_version;
    loadSchedule();
    if (state.currentTab === 'logs') refreshLogs();
}

// === Timeline ===
let cachedSchedule = [];

async function loadSchedule() {
    cachedSchedule = await api('/api/schedule');
    renderTimeline(cachedSchedule);
    renderScheduleList(cachedSchedule);
    updateNowPlaying();

    // Also update stats
    const stateData = await api('/api/stats');
    updateHeaderStats(stateData, null);
}

function renderTimeline(items) {
    const container = document.getElementById('timeline-container');
    const ruler = document.getElementById('timeline-ruler');

    if (items.length === 0) {
        container.innerHTML = '<div style="text-align:center;color:#95a5a6;padding:24px;">暂无节目安排，请在"节目编排"中添加节目或加载演示数据</div>';
        ruler.innerHTML = '';
        return;
    }

    const dayStart = 6 * 60;
    const dayEnd = 22 * 60;
    const totalMinutes = dayEnd - dayStart;

    // Ruler
    let rulerHtml = '';
    for (let h = 6; h <= 22; h += 1) {
        const pos = ((h * 60 - dayStart) / totalMinutes) * 100;
        rulerHtml += `<span class="ruler-mark" style="left:${pos}%">${String(h).padStart(2, '0')}:00</span>`;
    }
    ruler.innerHTML = rulerHtml;

    // Bars
    let html = '<div class="timeline-bar-wrapper">';
    items.forEach(item => {
        const startMin = timeToMinutes(item.start_time);
        const endMin = timeToMinutes(item.end_time);
        const left = ((startMin - dayStart) / totalMinutes) * 100;
        const width = ((endMin - startMin) / totalMinutes) * 100;

        const cls = item.is_emergency ? 'emergency' : `status-${item.status}`;
        const label = width > 4 ? item.name : '';
        html += `<div class="timeline-bar ${cls}"
                      style="left:${Math.max(0, left)}%;width:${Math.max(0.3, width)}%"
                      title="${item.name} (${item.start_time} - ${item.end_time})\n类型: ${item.type} | 时长: ${item.duration}分钟 | 状态: ${statusText(item.status)}">
                    ${label}
                 </div>`;
    });

    // Now marker
    const now = document.getElementById('sim-time').textContent;
    const nowMin = timeToMinutes(now);
    if (nowMin >= dayStart && nowMin <= dayEnd) {
        const nowPos = ((nowMin - dayStart) / totalMinutes) * 100;
        html += `<div class="timeline-now" style="left:${nowPos}%" id="timeline-now-marker"></div>`;
    }

    html += '</div>';
    container.innerHTML = html;
}

function updateTimelineMarker(timeStr) {
    const marker = document.getElementById('timeline-now-marker');
    if (!marker) return;
    const dayStart = 6 * 60;
    const dayEnd = 22 * 60;
    const totalMinutes = dayEnd - dayStart;
    const nowMin = timeToMinutes(timeStr);
    if (nowMin >= dayStart && nowMin <= dayEnd) {
        const nowPos = ((nowMin - dayStart) / totalMinutes) * 100;
        marker.style.left = nowPos + '%';
    }
}

function updateNowPlaying() {
    const panel = document.getElementById('now-playing');
    const playing = cachedSchedule.find(item => item.status === 'playing');
    if (playing) {
        panel.style.display = 'flex';
        document.getElementById('now-playing-info').textContent =
            `${playing.is_emergency ? '[紧急] ' : ''}${playing.name} (${playing.type})`;
        const now = document.getElementById('sim-time').textContent;
        const elapsed = timeToMinutes(now) - timeToMinutes(playing.start_time);
        const pct = Math.min(100, (elapsed / playing.duration) * 100);
        document.getElementById('now-playing-progress').textContent =
            `${playing.start_time} - ${playing.end_time} | 进度 ${pct.toFixed(0)}%`;
    } else {
        panel.style.display = 'none';
    }
}

function renderScheduleList(items) {
    const list = document.getElementById('schedule-list');
    if (items.length === 0) {
        list.innerHTML = '';
        return;
    }

    list.innerHTML = items.map(item => {
        const cls = [
            item.is_emergency ? 'emergency' : '',
            item.status === 'playing' ? 'playing' : '',
            item.status === 'completed' ? 'completed' : ''
        ].filter(Boolean).join(' ');

        return `<div class="schedule-item ${cls}">
            <span class="time-range">${item.start_time} - ${item.end_time}</span>
            <span class="item-name">${item.is_emergency ? '[紧急] ' : ''}${item.name}</span>
            <span class="item-type">${item.type}</span>
            <span class="item-duration">${item.duration}分钟</span>
            <span class="status-badge ${item.status}">${statusText(item.status)}</span>
        </div>`;
    }).join('');
}

// === Programs ===
async function loadPrograms() {
    const progs = await api('/api/programs');
    document.getElementById('prog-count').textContent = progs.length;
    const list = document.getElementById('program-list');

    if (progs.length === 0) {
        list.innerHTML = '<p style="text-align:center;color:#95a5a6;padding:20px;">暂无节目，请创建或加载演示数据</p>';
        return;
    }

    list.innerHTML = progs.map(p => `
        <div class="program-card">
            <div class="prog-info">
                <span class="prog-name">${p.type === '紧急通知' ? '[紧急] ' : ''}${p.name}</span>
                <span class="prog-meta">${p.type} | ${p.duration}分钟 | 优先级 ${p.priority} | 创建于 ${p.created_at}</span>
            </div>
            <button class="btn-delete" onclick="deleteProgram('${p.id}')">删除</button>
        </div>
    `).join('');
}

async function createProgram(e) {
    e.preventDefault();
    const data = {
        name: document.getElementById('prog-name').value,
        type: document.getElementById('prog-type').value,
        duration: document.getElementById('prog-duration').value,
        priority: document.getElementById('prog-priority').value
    };
    await api('/api/programs', 'POST', data);
    document.getElementById('prog-name').value = '';
    showToast(`节目《${data.name}》已创建`, 'success');
    loadPrograms();
    loadSchedule();
    loadConflicts();
}

async function deleteProgram(id) {
    await api('/api/programs/' + id, 'DELETE');
    showToast('节目已删除', 'info');
    loadPrograms();
    loadSchedule();
    loadConflicts();
}

async function insertEmergency(e) {
    e.preventDefault();
    const name = document.getElementById('emg-name').value;
    const duration = document.getElementById('emg-duration').value;
    const result = await api('/api/emergency', 'POST', { name, duration });
    document.getElementById('emg-name').value = '';

    showToast(`紧急通知《${name}》已插播！后续节目已自动调整。`, 'warning');

    // Refresh all views immediately
    loadPrograms();
    loadSchedule();
    loadConflicts();
    if (state.currentTab === 'logs') refreshLogs();

    // Switch to timeline to show impact
    switchToTab('timeline');
}

// === Conflicts ===
async function loadConflicts() {
    const conflicts = await api('/api/conflicts');
    const container = document.getElementById('conflicts-container');
    const summary = document.getElementById('conflict-summary');

    // Update badge
    const badge = document.getElementById('conflict-badge');
    if (conflicts.length > 0) {
        badge.style.display = 'inline';
        badge.textContent = conflicts.length;
    } else {
        badge.style.display = 'none';
    }

    if (conflicts.length === 0) {
        summary.textContent = '';
        container.innerHTML = `
            <div class="no-conflicts">
                <div class="check-icon">&#10003;</div>
                <h3>排程正常，无冲突</h3>
                <p>所有节目时间排列正确，无时间重叠或超时</p>
            </div>`;
        return;
    }

    summary.textContent = `检测到 ${conflicts.length} 个冲突`;
    container.innerHTML = conflicts.map(c => `
        <div class="conflict-card severity-${c.severity}">
            <span class="conflict-type type-${c.type}">${conflictTypeName(c.type)}</span>
            <div class="conflict-description">${c.description}</div>
            <div class="conflict-details">
                <div class="conflict-item">
                    <div class="ci-name">${c.item1_name}</div>
                    <div class="ci-time">${c.item1_start ? c.item1_start + ' - ' + c.item1_end : c.item1_end}</div>
                </div>
                <div class="conflict-arrow">&#9888;</div>
                <div class="conflict-item">
                    <div class="ci-name">${c.item2_name}</div>
                    <div class="ci-time">${c.item2_start ? c.item2_start + ' - ' + c.item2_end : c.item2_end}</div>
                </div>
            </div>
            <div class="conflict-metric">超出: ${c.overlap_minutes} 分钟</div>
        </div>
    `).join('');
}

function conflictTypeName(type) {
    const map = { overlap: '时间重叠', overflow: '超出播出', capacity: '容量超限' };
    return map[type] || type;
}

// === Logs ===
async function refreshLogs() {
    const logs = await api('/api/logs');
    state.logVersion = logs.length;
    renderLogs(logs);
}

function renderLogs(logs) {
    const container = document.getElementById('logs-container');
    const filtered = state.logFilter === 'all' ? logs :
        logs.filter(l => l.category === state.logFilter);

    if (filtered.length === 0) {
        container.innerHTML = '<div style="text-align:center;color:#95a5a6;padding:40px;">暂无日志记录</div>';
        return;
    }

    container.innerHTML = filtered.map(log => `
        <div class="log-entry">
            <span class="log-time">${log.time}</span>
            <span class="log-real-time">${log.real_time}</span>
            <span class="log-action cat-${log.category}">${log.action}</span>
            <span class="log-detail">${log.detail}</span>
        </div>
    `).join('');
}

function filterLogs(filter) {
    state.logFilter = filter;
    document.querySelectorAll('.log-filter').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.filter === filter);
    });
    refreshLogs();
}

function updateLogBadge() {
    const badge = document.getElementById('log-badge');
    if (state.currentTab !== 'logs') {
        badge.style.display = 'inline';
        badge.textContent = 'new';
    }
}

// === Utilities ===
async function loadDemo() {
    await api('/api/demo', 'POST');
    showToast('已加载8个演示节目', 'success');
    loadAll();
}

async function resetAll() {
    if (confirm('确定要重置所有数据吗？所有节目和日志将被清除。')) {
        await api('/api/reset', 'POST');
        state.scheduleVersion = -1;
        state.logVersion = -1;
        cachedSchedule = [];
        showToast('系统已重置', 'info');
        loadAll();
    }
}

function switchToTab(tabName) {
    document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
    document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
    const tab = document.querySelector(`[data-tab="${tabName}"]`);
    if (tab) tab.classList.add('active');
    document.getElementById('tab-' + tabName).classList.add('active');
    state.currentTab = tabName;

    // Hide log badge when viewing logs
    if (tabName === 'logs') {
        document.getElementById('log-badge').style.display = 'none';
    }
}

function timeToMinutes(timeStr) {
    if (!timeStr) return 0;
    const parts = timeStr.split(':');
    return parseInt(parts[0]) * 60 + parseInt(parts[1]) + (parts[2] ? parseInt(parts[2]) / 60 : 0);
}

function statusText(status) {
    const map = { completed: '已播放', playing: '播放中', pending: '待播放' };
    return map[status] || status;
}

function showToast(message, type = 'info') {
    const container = document.getElementById('toast-container');
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => {
        toast.style.opacity = '0';
        toast.style.transform = 'translateX(100%)';
        setTimeout(() => toast.remove(), 300);
    }, 3000);
}
