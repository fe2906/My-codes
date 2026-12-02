// =============================================================================================
//  service-supervisor - traduz o inventário (config/servicos.json) para o PM2.
//  NÃO edite os serviços aqui: edite o inventário e rode "supervisor adicionar <nome>".
//  Regras iguais para todos os serviços (religamento, logs, ambiente) ficam neste arquivo.
// =============================================================================================
const fs = require('fs');
const path = require('path');

const BASE = __dirname;
const REAL = path.join(BASE, 'config', 'servicos.json');
// SUPERVISOR_INVENTARIO / SUPERVISOR_RUNTIME permitem um inventário de TESTE isolado do real
const ARQ_INVENTARIO = process.env.SUPERVISOR_INVENTARIO
  || (fs.existsSync(REAL) ? REAL : path.join(BASE, 'config', 'servicos.example.json'));
// .replace remove o BOM que o Bloco de Notas pode gravar no início do arquivo
const inventario = JSON.parse(fs.readFileSync(ARQ_INVENTARIO, 'utf8').replace(/^﻿/, ''));

// %VAR% -> valor do ambiente. Variável inexistente NÃO vira texto vazio (isso transformaria "%PASTA%\python.exe"
// em "\python.exe" e o PM2 mostraria "online" com o spawn falhando): o serviço é pulado com erro no console.
const EXTRAS = {
  SUPERVISOR_RAIZ: BASE,
  SUPERVISOR_RUNTIME: process.env.SUPERVISOR_RUNTIME
    || (process.env.LOCALAPPDATA ? path.join(process.env.LOCALAPPDATA, 'service-supervisor')
      : path.join(require('os').homedir(), '.service-supervisor')),
};
function expandir(texto, faltando) {
  return String(texto || '').replace(/%([^%]+)%/g, (todo, nome) => {
    const chave = Object.keys(process.env).find((k) => k.toUpperCase() === nome.toUpperCase());
    if (chave !== undefined) return process.env[chave];
    if (EXTRAS[nome.toUpperCase()] !== undefined) return EXTRAS[nome.toUpperCase()];
    faltando.push(nome);
    return todo;
  });
}

const SRC = path.join(BASE, 'src');
const ambienteComum = (nome) => ({
  PYTHONUTF8: '1',
  PYTHONUNBUFFERED: '1',
  SUPERVISOR_SERVICO: nome,                   // a biblioteca cliente usa para identificar o serviço
  PYTHONPATH: SRC + (process.env.PYTHONPATH ? path.delimiter + process.env.PYTHONPATH : ''),
  ...(process.env.SUPERVISOR_INVENTARIO ? { SUPERVISOR_INVENTARIO: process.env.SUPERVISOR_INVENTARIO } : {}),
  ...(process.env.SUPERVISOR_RUNTIME ? { SUPERVISOR_RUNTIME: process.env.SUPERVISOR_RUNTIME } : {}),
});

// política padrão: religa sempre, espera crescente entre tentativas, nunca desiste
const politicaPadrao = {
  interpreter: 'none',
  autorestart: true,
  exp_backoff_restart_delay: 5000,
  min_uptime: '60s',
  max_restarts: 100000,
  kill_timeout: 20000,
  time: true,
  merge_logs: true,
};

const faltandoPython = [];
const PYTHON_PADRAO = expandir(inventario.python_padrao || 'python', faltandoPython);

const apps = [];
for (const s of inventario.servicos || []) {
  if (!s || s.ativo === false) continue;
  const faltando = [...faltandoPython];
  const python = s.python ? expandir(s.python, faltando) : PYTHON_PADRAO;
  const cwd = path.resolve(BASE, expandir(s.pasta || '.', faltando));
  const env = { ...ambienteComum(s.nome) };
  for (const [k, v] of Object.entries(s.env || {})) env[k] = expandir(v, faltando);   // segredos: só "%VAR%"
  if (faltando.length) {
    console.error(`[service-supervisor] ${s.nome}: variável de ambiente inexistente (${faltando.join(', ')}); serviço NÃO carregado`);
    continue;
  }
  apps.push({
    ...politicaPadrao,
    name: s.nome,
    cwd,
    script: python,
    args: s.modulo ? ['-u', '-m', ...String(s.modulo).split(' '), ...(s.args || [])] : ['-u', s.script, ...(s.args || [])],
    ...(s.reinicio_diario ? { cron_restart: s.reinicio_diario } : {}),
    ...(s.memoria_max ? { max_memory_restart: s.memoria_max } : {}),
    env,
  });
}

// o próprio vigia também roda no PM2 (se ele cair, o PM2 religa; se o PM2 cair, o guardião religa)
apps.push({
  ...politicaPadrao,
  name: 'supervisor-vigia',
  cwd: BASE,
  script: PYTHON_PADRAO,
  args: ['-u', '-m', 'supervisor_servicos', 'vigia'],
  env: ambienteComum('supervisor-vigia'),
});

module.exports = { apps };
