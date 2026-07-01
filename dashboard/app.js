/**
 * Stratura Agent — Dashboard Application
 * Interatividade, Kanban, Chat e Filtros
 */

// ═══════════════════════════════════════════════════════════════════════════
// CONSTANTES
// ═══════════════════════════════════════════════════════════════════════════

const API_BASE = '/api';

const STATUS_CONFIG = {
    nova_pendencia:      { label: 'Nova pendência',       color: '#818cf8', icon: '🆕' },
    validada_atribuida:  { label: 'Validada / atribuída', color: '#60a5fa', icon: '✅' },
    em_andamento:        { label: 'Em andamento',         color: '#34d399', icon: '🔄' },
    aguardando_terceiro: { label: 'Aguardando terceiro',  color: '#fbbf24', icon: '⏳' },
    em_risco_atrasada:   { label: 'Em risco / atrasada',  color: '#f87171', icon: '🔴' },
    concluida:           { label: 'Concluída',            color: '#a78bfa', icon: '🏁' },
    cancelada:           { label: 'Cancelada',            color: '#6b7280', icon: '❌' },
};

const KANBAN_COLUMNS = [
    'nova_pendencia',
    'validada_atribuida',
    'em_andamento',
    'aguardando_terceiro',
    'em_risco_atrasada',
    'concluida',
];

// ═══════════════════════════════════════════════════════════════════════════
// STATE
// ═══════════════════════════════════════════════════════════════════════════

let pendencias = [];
let resumo = {};
let filtroAtual = { tipo: 'status', valor: 'all' };
let carregando = false;
let draggedCardId = null;
let isDragging = false;

// ═══════════════════════════════════════════════════════════════════════════
// API CALLS
// ═══════════════════════════════════════════════════════════════════════════

async function apiGet(endpoint) {
    try {
        const res = await fetch(`${API_BASE}${endpoint}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
    } catch (err) {
        console.error(`API GET ${endpoint}:`, err);
        return null;
    }
}

async function apiPost(endpoint, data) {
    try {
        const res = await fetch(`${API_BASE}${endpoint}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(data),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
    } catch (err) {
        console.error(`API POST ${endpoint}:`, err);
        return null;
    }
}

async function apiPut(endpoint, data) {
    try {
        const res = await fetch(`${API_BASE}${endpoint}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(data),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
    } catch (err) {
        console.error(`API PUT ${endpoint}:`, err);
        return null;
    }
}

// ═══════════════════════════════════════════════════════════════════════════
// DATA LOADING
// ═══════════════════════════════════════════════════════════════════════════

async function carregarDados() {
    const [pends, res] = await Promise.all([
        apiGet('/pendencias'),
        apiGet('/resumo'),
    ]);

    if (pends) pendencias = pends;
    if (res) resumo = res;

    renderizarTudo();
}

// ═══════════════════════════════════════════════════════════════════════════
// RENDERING
// ═══════════════════════════════════════════════════════════════════════════

function renderizarTudo() {
    renderizarResumo();
    renderizarKanban();
    renderizarFiltrosLaterais();
    atualizarContadores();
}

// ─── Resumo ──────────────────────────────────────────────────────────────

function renderizarResumo() {
    const el = (id) => document.getElementById(id);
    el('summary-abertas').textContent = resumo.total_abertas || 0;
    el('summary-criticas').textContent = resumo.total_criticas || 0;
    el('summary-atrasadas').textContent = resumo.total_atrasadas || 0;
    el('summary-incompletas').textContent = resumo.total_incompletas || 0;
    el('summary-concluidas').textContent = resumo.total_concluidas || 0;

    // Animate numbers
    document.querySelectorAll('.card-value').forEach(el => {
        el.style.animation = 'none';
        el.offsetHeight; // trigger reflow
        el.style.animation = 'cardSlideIn 0.3s ease-out';
    });
}

// ─── Kanban ──────────────────────────────────────────────────────────────

function renderizarKanban() {
    const board = document.getElementById('kanban-board');
    board.innerHTML = '';

    const pendenciasFiltradas = filtrarPendencias();

    KANBAN_COLUMNS.forEach(statusKey => {
        const config = STATUS_CONFIG[statusKey];
        const cards = pendenciasFiltradas.filter(p => p.status === statusKey);

        const column = document.createElement('div');
        column.className = 'kanban-column';
        column.dataset.status = statusKey;
        column.innerHTML = `
            <div class="kanban-column-header">
                <div class="kanban-column-title">
                    <span class="column-dot" style="background:${config.color}"></span>
                    ${config.label}
                </div>
                <span class="kanban-column-count">${cards.length}</span>
            </div>
            <div class="kanban-cards" id="col-${statusKey}" data-status="${statusKey}">
                ${cards.length === 0
                    ? '<div class="empty-state"><span class="icon">📭</span><span class="text">Nenhuma pendência</span></div>'
                    : cards.map(p => renderCard(p)).join('')
                }
            </div>
        `;

        // Drop zone listeners
        const dropZone = column.querySelector('.kanban-cards');
        dropZone.addEventListener('dragover', handleDragOver);
        dropZone.addEventListener('dragenter', handleDragEnter);
        dropZone.addEventListener('dragleave', handleDragLeave);
        dropZone.addEventListener('drop', handleDrop);

        board.appendChild(column);
    });
}

function renderCard(p) {
    const prazoStr = p.prazo ? formatarData(p.prazo) : 'Sem prazo';
    const prazoClass = calcularPrazoClass(p.prazo, p.status);
    const incompleta = !p.completa;

    return `
        <div class="pendencia-card priority-${p.prioridade} ${incompleta ? 'incompleta' : ''}"
             draggable="true"
             ondragstart="handleDragStart(event, '${p.id}')"
             ondragend="handleDragEnd(event)"
             onclick="handleCardClick(event, '${p.id}')"
             id="card-${p.id}">
            <div class="card-header">
                <span class="card-id">${p.id}</span>
                <span class="card-priority-badge ${p.prioridade}">${p.prioridade}</span>
            </div>
            <div class="card-title">${escapeHtml(p.titulo)}</div>
            <div class="card-meta">
                <div class="card-meta-row">
                    <span class="icon">👤</span>
                    <span>${escapeHtml(p.responsavel)}</span>
                </div>
                ${p.proximo_passo ? `
                <div class="card-meta-row">
                    <span class="icon">➡️</span>
                    <span>${escapeHtml(truncar(p.proximo_passo, 60))}</span>
                </div>` : ''}
            </div>
            <div class="card-footer">
                <span class="card-tema-tag">${escapeHtml(p.tema)}</span>
                <span class="card-prazo ${prazoClass}">📅 ${prazoStr}</span>
            </div>
            ${incompleta ? `
            <div class="card-incomplete-badge">
                ⚠️ Dados faltantes
            </div>` : ''}
        </div>
    `;
}

// ─── Filtros Laterais ────────────────────────────────────────────────────

function renderizarFiltrosLaterais() {
    // Responsáveis
    const respContainer = document.getElementById('filtro-responsaveis');
    const responsaveis = [...new Set(pendencias.map(p => p.responsavel))].sort();
    respContainer.innerHTML = responsaveis.map(nome => {
        const count = pendencias.filter(p => p.responsavel === nome && !['concluida', 'cancelada'].includes(p.status)).length;
        return `
            <button class="filter-btn ${filtroAtual.tipo === 'responsavel' && filtroAtual.valor === nome ? 'active' : ''}"
                    data-filter="responsavel" data-value="${nome}"
                    onclick="setFilter(this)">
                <span>👤</span> ${escapeHtml(nome)}
                <span class="filter-count">${count}</span>
            </button>
        `;
    }).join('');

    // Temas
    const temaContainer = document.getElementById('filtro-temas');
    const temas = [...new Set(pendencias.map(p => p.tema))].sort();
    temaContainer.innerHTML = temas.map(tema => {
        const count = pendencias.filter(p => p.tema === tema && !['concluida', 'cancelada'].includes(p.status)).length;
        return `
            <button class="filter-btn ${filtroAtual.tipo === 'tema' && filtroAtual.valor === tema ? 'active' : ''}"
                    data-filter="tema" data-value="${tema}"
                    onclick="setFilter(this)">
                <span>🏷️</span> ${escapeHtml(tema)}
                <span class="filter-count">${count}</span>
            </button>
        `;
    }).join('');
}

function atualizarContadores() {
    const statusCounts = {};
    KANBAN_COLUMNS.forEach(s => statusCounts[s] = 0);
    pendencias.forEach(p => {
        if (statusCounts[p.status] !== undefined) statusCounts[p.status]++;
    });

    document.getElementById('count-all').textContent = pendencias.length;
    document.getElementById('count-nova').textContent = statusCounts.nova_pendencia;
    document.getElementById('count-validada').textContent = statusCounts.validada_atribuida;
    document.getElementById('count-andamento').textContent = statusCounts.em_andamento;
    document.getElementById('count-aguardando').textContent = statusCounts.aguardando_terceiro;
    document.getElementById('count-risco').textContent = statusCounts.em_risco_atrasada;
    document.getElementById('count-concluida').textContent = statusCounts.concluida;
}

// ═══════════════════════════════════════════════════════════════════════════
// DRAG & DROP
// ═══════════════════════════════════════════════════════════════════════════

function handleDragStart(e, cardId) {
    isDragging = true;
    draggedCardId = cardId;
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', cardId);

    // Delay adding the class so the ghost image captures the original look
    requestAnimationFrame(() => {
        const card = document.getElementById(`card-${cardId}`);
        if (card) card.classList.add('dragging');
    });
}

function handleDragEnd(e) {
    const card = document.getElementById(`card-${draggedCardId}`);
    if (card) card.classList.remove('dragging');

    // Clear all drop-zone highlights
    document.querySelectorAll('.kanban-cards').forEach(z => {
        z.classList.remove('drag-over');
    });

    // Reset after a short delay so onclick doesn't fire
    setTimeout(() => {
        isDragging = false;
        draggedCardId = null;
    }, 50);
}

function handleDragOver(e) {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
}

function handleDragEnter(e) {
    e.preventDefault();
    const zone = e.currentTarget;
    zone.classList.add('drag-over');
}

function handleDragLeave(e) {
    const zone = e.currentTarget;
    // Only remove if we're truly leaving (not entering a child)
    if (!zone.contains(e.relatedTarget)) {
        zone.classList.remove('drag-over');
    }
}

async function handleDrop(e) {
    e.preventDefault();
    const zone = e.currentTarget;
    zone.classList.remove('drag-over');

    const cardId = e.dataTransfer.getData('text/plain');
    const novoStatus = zone.dataset.status;

    if (!cardId || !novoStatus) return;

    // Find the card's current status
    const pend = pendencias.find(p => p.id === cardId);
    if (!pend || pend.status === novoStatus) return;

    // Optimistic update: move card in local state immediately
    pend.status = novoStatus;
    renderizarTudo();

    // Persist to API
    await apiPut(`/pendencias/${cardId}`, { status: novoStatus });
    await carregarDados();
}

function handleCardClick(e, cardId) {
    // Don't open modal if this was a drag
    if (isDragging) return;
    abrirModal(cardId);
}

// ═══════════════════════════════════════════════════════════════════════════
// FILTERS
// ═══════════════════════════════════════════════════════════════════════════

function setFilter(btn) {
    const tipo = btn.dataset.filter;
    const valor = btn.dataset.value;

    // Toggle: se clicar no mesmo filtro, volta para "all"
    if (filtroAtual.tipo === tipo && filtroAtual.valor === valor && valor !== 'all') {
        filtroAtual = { tipo: 'status', valor: 'all' };
    } else {
        filtroAtual = { tipo, valor };
    }

    // Atualizar visual dos botões
    document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
    if (filtroAtual.valor === 'all') {
        document.querySelector('[data-value="all"]').classList.add('active');
    } else {
        btn.classList.add('active');
    }

    renderizarKanban();
}

function filtrarPendencias() {
    if (filtroAtual.valor === 'all') return pendencias;

    switch (filtroAtual.tipo) {
        case 'status':
            return pendencias.filter(p => p.status === filtroAtual.valor);
        case 'responsavel':
            return pendencias.filter(p => p.responsavel === filtroAtual.valor);
        case 'tema':
            return pendencias.filter(p => p.tema === filtroAtual.valor);
        default:
            return pendencias;
    }
}

// ═══════════════════════════════════════════════════════════════════════════
// MODAL
// ═══════════════════════════════════════════════════════════════════════════

async function abrirModal(id) {
    const data = await apiGet(`/pendencias/${id}`);
    if (!data) return;

    const overlay = document.getElementById('modal-overlay');
    const title = document.getElementById('modal-title');
    const body = document.getElementById('modal-body');

    const statusConfig = STATUS_CONFIG[data.status] || {};

    title.innerHTML = `📝 Editar — ${data.id}`;

    // Build status options
    const statusOptions = Object.entries(STATUS_CONFIG).map(([key, cfg]) =>
        `<option value="${key}" ${data.status === key ? 'selected' : ''}>${cfg.icon} ${cfg.label}</option>`
    ).join('');

    // Build priority options
    const prioridades = ['baixa', 'media', 'alta', 'critica'];
    const prioridadeLabels = { baixa: 'Baixa', media: 'Média', alta: 'Alta', critica: 'Crítica' };
    const prioridadeOptions = prioridades.map(p =>
        `<option value="${p}" ${data.prioridade === p ? 'selected' : ''}>${prioridadeLabels[p]}</option>`
    ).join('');

    // Build responsavel options (fetch from API)
    let responsavelOptions = '';
    const responsaveis = await apiGet('/responsaveis');
    if (responsaveis) {
        responsavelOptions = responsaveis.map(r =>
            `<option value="${r.nome}" ${data.responsavel === r.nome ? 'selected' : ''}>${r.nome} — ${r.cargo || ''}</option>`
        ).join('');
    }

    // Format prazo for date input (yyyy-mm-dd)
    const prazoValue = data.prazo || '';

    body.innerHTML = `
        <form id="form-editar-pendencia" class="modal-form">
            <div class="modal-form-grid">
                <div class="modal-field">
                    <label class="modal-field-label" for="edit-titulo">Título</label>
                    <input type="text" id="edit-titulo" class="modal-input" value="${escapeAttr(data.titulo)}" />
                </div>

                <div class="modal-field">
                    <label class="modal-field-label" for="edit-status">Status</label>
                    <select id="edit-status" class="modal-input">
                        ${statusOptions}
                    </select>
                </div>

                <div class="modal-field">
                    <label class="modal-field-label" for="edit-responsavel">Responsável</label>
                    <select id="edit-responsavel" class="modal-input">
                        ${responsavelOptions}
                    </select>
                </div>

                <div class="modal-field">
                    <label class="modal-field-label" for="edit-prioridade">Prioridade</label>
                    <select id="edit-prioridade" class="modal-input">
                        ${prioridadeOptions}
                    </select>
                </div>

                <div class="modal-field">
                    <label class="modal-field-label" for="edit-prazo">
                        Prazo
                        ${!data.prazo ? '<span class="campo-faltante-tag">⚠️ faltante</span>' : ''}
                    </label>
                    <input type="date" id="edit-prazo" class="modal-input ${!data.prazo ? 'input-faltante' : ''}" value="${prazoValue}" />
                </div>

                <div class="modal-field">
                    <label class="modal-field-label" for="edit-tema">Tema</label>
                    <input type="text" id="edit-tema" class="modal-input" value="${escapeAttr(data.tema)}" />
                </div>
            </div>

            <div class="modal-field">
                <label class="modal-field-label" for="edit-descricao">Descrição</label>
                <textarea id="edit-descricao" class="modal-input modal-textarea" rows="3">${escapeHtml(data.descricao)}</textarea>
            </div>

            <div class="modal-field">
                <label class="modal-field-label" for="edit-proximo-passo">
                    Próximo Passo
                    ${!data.proximo_passo ? '<span class="campo-faltante-tag">⚠️ faltante</span>' : ''}
                </label>
                <textarea id="edit-proximo-passo" class="modal-input modal-textarea ${!data.proximo_passo ? 'input-faltante' : ''}" rows="2" placeholder="Descreva a próxima ação objetiva...">${data.proximo_passo ? escapeHtml(data.proximo_passo) : ''}</textarea>
            </div>

            <div class="modal-field">
                <label class="modal-field-label" for="edit-impacto">Impacto Financeiro</label>
                <input type="text" id="edit-impacto" class="modal-input" value="${escapeAttr(data.impacto_financeiro || '')}" placeholder="Ex: R$ 5,3MM" />
            </div>

            ${data.campos_faltantes ? `
            <div class="modal-faltantes-alert">
                <span>⚠️ Campos faltantes:</span>
                <strong>${JSON.parse(data.campos_faltantes).join(', ')}</strong>
            </div>` : ''}

            <div class="modal-actions">
                <button type="submit" class="btn btn-primary btn-lg" id="btn-salvar-edicao">
                    💾 Salvar Alterações
                </button>
                <button type="button" class="btn" onclick="fecharModal()">Cancelar</button>
            </div>
        </form>

        <div class="modal-field mt-md">
            <div class="modal-field-label">📜 Histórico</div>
            <div class="history-timeline">
                ${(data.historico || []).map(h => `
                    <div class="history-item ${h.tipo_evento}">
                        <div class="history-date">${formatarDataHora(h.data)}</div>
                        <div class="history-desc">${escapeHtml(h.descricao)}</div>
                    </div>
                `).join('')}
                ${(!data.historico || data.historico.length === 0) ? '<div class="text-muted text-sm">Nenhum evento registrado</div>' : ''}
            </div>
        </div>
    `;

    // Attach form submit handler
    document.getElementById('form-editar-pendencia').addEventListener('submit', async (e) => {
        e.preventDefault();
        await salvarEdicao(data.id);
    });

    overlay.classList.add('active');
}

async function salvarEdicao(id) {
    const btn = document.getElementById('btn-salvar-edicao');
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> Salvando...';

    const prazoVal = document.getElementById('edit-prazo').value || null;

    const payload = {
        titulo: document.getElementById('edit-titulo').value.trim(),
        descricao: document.getElementById('edit-descricao').value.trim(),
        responsavel: document.getElementById('edit-responsavel').value,
        tema: document.getElementById('edit-tema').value.trim(),
        prioridade: document.getElementById('edit-prioridade').value,
        prazo: prazoVal,
        status: document.getElementById('edit-status').value,
        proximo_passo: document.getElementById('edit-proximo-passo').value.trim() || null,
        impacto_financeiro: document.getElementById('edit-impacto').value.trim() || null,
    };

    // Remove null/empty values to send only what changed
    Object.keys(payload).forEach(k => {
        if (payload[k] === null || payload[k] === '') delete payload[k];
    });

    const result = await apiPut(`/pendencias/${id}`, payload);

    if (result) {
        // Show success feedback
        btn.innerHTML = '✅ Salvo!';
        btn.classList.add('btn-success-feedback');

        // Refresh board
        await carregarDados();

        // Close modal after brief feedback
        setTimeout(() => {
            fecharModal();
        }, 600);
    } else {
        btn.disabled = false;
        btn.innerHTML = '❌ Erro — Tentar novamente';
        setTimeout(() => {
            btn.innerHTML = '💾 Salvar Alterações';
        }, 2000);
    }
}

function fecharModal(event) {
    if (event && event.target !== event.currentTarget) return;
    document.getElementById('modal-overlay').classList.remove('active');
}

// ═══════════════════════════════════════════════════════════════════════════
// ACTIONS
// ═══════════════════════════════════════════════════════════════════════════

async function mudarStatus(id, novoStatus) {
    await apiPut(`/pendencias/${id}`, { status: novoStatus });
    fecharModal();
    await carregarDados();
}

async function cancelarPendencia(id) {
    if (!confirm(`Deseja cancelar a pendência ${id}?`)) return;
    await fetch(`${API_BASE}/pendencias/${id}/cancelar`, { method: 'DELETE' });
    fecharModal();
    await carregarDados();
}

async function verificarPrazos() {
    const res = await apiPost('/verificar-prazos', {});
    if (res) {
        if (res.alteradas > 0) {
            adicionarMensagemChat(
                'agent',
                `⏰ Verificação de prazos concluída.\n${res.alteradas} pendência(s) marcada(s) como "Em risco / atrasada": ${res.pendencias.join(', ')}`
            );
        } else {
            adicionarMensagemChat('agent', '✅ Nenhuma pendência com prazo vencido.');
        }
        await carregarDados();
    }
}

// ═══════════════════════════════════════════════════════════════════════════
// CHAT
// ═══════════════════════════════════════════════════════════════════════════

async function enviarMensagem() {
    const input = document.getElementById('chat-input');
    const btn = document.getElementById('chat-send-btn');
    const texto = input.value.trim();

    if (!texto || carregando) return;

    // Mostrar mensagem do usuário
    adicionarMensagemChat('user', texto);
    input.value = '';
    input.style.height = 'auto';

    // Loading state
    carregando = true;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> Processando...';

    try {
        const resultado = await apiPost('/processar-mensagem', {
            texto: texto,
            autor: null,
        });

        if (resultado && resultado.mensagem_formatada) {
            adicionarMensagemChat('agent', resultado.mensagem_formatada);
        } else if (resultado) {
            adicionarMensagemChat('agent', resultado.mensagem_resumo || 'Processamento concluído.');
        } else {
            adicionarMensagemChat('agent', '❌ Erro ao processar a mensagem. Verifique o servidor.');
        }

        // Recarregar dados
        await carregarDados();

    } catch (err) {
        console.error('Erro ao enviar mensagem:', err);
        adicionarMensagemChat('agent', `❌ Erro: ${err.message}`);
    } finally {
        carregando = false;
        btn.disabled = false;
        btn.innerHTML = 'Enviar ➤';
    }
}

function adicionarMensagemChat(tipo, texto) {
    const container = document.getElementById('chat-messages');
    const agora = new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });

    const avatarContent = tipo === 'agent' ? '🏛️' : '👤';

    const msgDiv = document.createElement('div');
    msgDiv.className = `chat-message ${tipo}`;
    msgDiv.innerHTML = `
        <div class="chat-avatar">${avatarContent}</div>
        <div>
            <div class="chat-bubble">${escapeHtml(texto)}</div>
            <div class="chat-timestamp">${agora}</div>
        </div>
    `;

    container.appendChild(msgDiv);
    container.scrollTop = container.scrollHeight;
}

// ═══════════════════════════════════════════════════════════════════════════
// UTILITIES
// ═══════════════════════════════════════════════════════════════════════════

function escapeHtml(text) {
    if (!text) return '';
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

function escapeAttr(text) {
    if (!text) return '';
    return text.toString().replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function truncar(text, max) {
    if (!text || text.length <= max) return text;
    return text.substring(0, max) + '...';
}

function formatarData(isoDate) {
    if (!isoDate) return '';
    const parts = isoDate.split('-');
    if (parts.length === 3) {
        return `${parts[2]}/${parts[1]}`;
    }
    return isoDate;
}

function formatarDataHora(isoDatetime) {
    if (!isoDatetime) return '';
    try {
        const d = new Date(isoDatetime);
        return d.toLocaleDateString('pt-BR', {
            day: '2-digit', month: '2-digit',
            hour: '2-digit', minute: '2-digit',
        });
    } catch {
        return isoDatetime;
    }
}

function calcularPrazoClass(prazoIso, status) {
    if (!prazoIso || status === 'concluida' || status === 'cancelada') return 'ok';
    const hoje = new Date();
    hoje.setHours(0, 0, 0, 0);
    const prazo = new Date(prazoIso + 'T23:59:59');

    const diffDias = Math.ceil((prazo - hoje) / (1000 * 60 * 60 * 24));

    if (diffDias < 0) return 'vencido';
    if (diffDias <= 3) return 'proximo';
    return 'ok';
}

// ═══════════════════════════════════════════════════════════════════════════
// EVENT LISTENERS
// ═══════════════════════════════════════════════════════════════════════════

// Auto-resize textarea
document.getElementById('chat-input').addEventListener('input', function() {
    this.style.height = 'auto';
    this.style.height = Math.min(this.scrollHeight, 120) + 'px';
});

// Enter to send (Shift+Enter for newline)
document.getElementById('chat-input').addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        enviarMensagem();
    }
});

// Close modal with Escape
document.addEventListener('keydown', function(e) {
    if (e.key === 'Escape') {
        document.getElementById('modal-overlay').classList.remove('active');
    }
});

// ═══════════════════════════════════════════════════════════════════════════
// AUTO-REFRESH
// ═══════════════════════════════════════════════════════════════════════════

setInterval(carregarDados, 30000); // Refresh a cada 30s

// ═══════════════════════════════════════════════════════════════════════════
// INIT
// ═══════════════════════════════════════════════════════════════════════════

document.addEventListener('DOMContentLoaded', () => {
    carregarDados();
});
