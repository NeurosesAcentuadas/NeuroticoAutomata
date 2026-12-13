/**
 * Neuróses Acentuadas · Bot do Telegram para revisar legendas
 *
 * Fica dentro da planilha (Extensões > Apps Script) e responde na hora aos
 * comandos do grupo. Tudo o que ele faz é escrever na aba Posts; quem publica
 * continua sendo o agente no GitHub.
 *
 * Comandos (N = número do post, coluna ID):
 *   /ver N                       mostra o post e as legendas atuais
 *   /ajustar N <pedido>          o Gemini reescreve as duas legendas seguindo o pedido
 *   /ajustar N ig <pedido>       só a do Instagram (tt = só a do TikTok)
 *   /ig N <texto>                troca a legenda do Instagram pelo texto enviado
 *   /tt N <texto>                troca a legenda do TikTok pelo texto enviado
 *   /ambas N <texto>             usa o mesmo texto nas duas redes
 *   /aprovar N                   marca Aprovado: sai no horário marcado
 *   /publicar N                  aprova e publica agora (não espera o horário)
 *   /ajuda                       lista os comandos
 *
 * Propriedades do script (Configurações do projeto > Propriedades do script):
 *   TELEGRAM_BOT_TOKEN   token do bot (o mesmo do GitHub)
 *   TELEGRAM_CHAT_ID     número do grupo (o mesmo do GitHub)
 *   GEMINI_API_KEY       chave do AI Studio (a mesma do GitHub)
 *   WEBAPP_URL           endereço do app da Web (termina em /exec)
 *   GITHUB_TOKEN         opcional: token para o /publicar rodar o agente na hora
 *   GITHUB_REPO          opcional: NeurosesAcentuadas/NeuroticoAutomata
 *   GEMINI_MODELOS       opcional: lista de modelos separados por vírgula
 */

const VERSAO_BOT = '2026-12-11';
const ABA = 'Posts';
const ABA_REGISTRO = 'Registro do bot';
const COLUNAS = {
  id: 'id', titulo: 'titulo', quando: 'data e hora', plataformas: 'plataformas',
  tipo: 'tipo', midia: 'midia', episodio: 'episodio', briefing: 'briefing',
  legenda_instagram: 'legenda instagram', legenda_tiktok: 'legenda tiktok',
  aprovado: 'aprovado', status: 'status', controle: 'controle',
};
const NOME_REDE = { instagram: 'Instagram', tiktok: 'TikTok' };
const MODELOS_PADRAO = 'gemini-3.5-flash,gemini-2.5-flash,gemini-3.1-flash-lite,gemini-2.5-flash-lite';
const LIMITE_LEGENDA = 2200;

const AJUDA = [
  'Comandos do agente (N = número do post):',
  '',
  '/ver N · mostra o post e as legendas',
  '/ajustar N <pedido> · o Gemini reescreve as duas legendas',
  '/ajustar N ig <pedido> · só a do Instagram (tt = só TikTok)',
  '/ig N <texto> · usa o seu texto no Instagram',
  '/tt N <texto> · usa o seu texto no TikTok',
  '/ambas N <texto> · o mesmo texto nas duas redes',
  '/aprovar N · libera para sair no horário marcado',
  '/publicar N · aprova e publica agora',
  '',
  'Exemplo: /ajustar 6 mais curta, com "Não sou burro. Sou ruim de prova." no gancho',
  'Qualquer mudança de legenda desmarca o Aprovado. Depois de revisar, mande /aprovar N.',
  '',
  'Versão do bot: ' + VERSAO_BOT,
].join('\n');

// ------------------------------------------------------------------
// Entrada do Telegram
// ------------------------------------------------------------------

function doPost(e) {
  const reg = { update: '', chat: '', texto: '', resultado: '' };
  try {
    const props = PropertiesService.getScriptProperties();
    const chave = (e && e.parameter && e.parameter.k) || '';
    if (!chave || chave !== String(props.getProperty('WEBHOOK_KEY') || '').trim()) {
      reg.resultado = 'Ignorado: chave do webhook diferente (rode ligarWebhook)';
      return ok_();
    }
    if (!e.postData || !e.postData.contents) {
      reg.resultado = 'Ignorado: chamada sem conteúdo';
      return ok_();
    }

    const upd = JSON.parse(e.postData.contents);
    reg.update = upd.update_id;
    // O Telegram reenvia a mesma mensagem quando recebe o redirecionamento do Google:
    // cada update é tratado uma vez só.
    const cache = CacheService.getScriptCache();
    const marca = 'upd_' + upd.update_id;
    if (cache.get(marca)) {
      reg.resultado = 'Repetição (já tratado)';
      reg.silencioso = true;
      return ok_();
    }
    cache.put(marca, '1', 21600);

    const msg = upd.message;
    if (!msg || !msg.text) {
      reg.resultado = 'Ignorado: sem texto';
      return ok_();
    }
    reg.chat = String(msg.chat.id);
    reg.texto = msg.text.slice(0, 120);
    if (msg.text.charAt(0) !== '/') {
      reg.resultado = 'Ignorado: não é comando';
      return ok_();
    }
    const esperado = String(props.getProperty('TELEGRAM_CHAT_ID') || '').trim();
    if (reg.chat !== esperado) {
      reg.resultado = 'Ignorado: chat diferente do TELEGRAM_CHAT_ID (' + esperado + ')';
      return ok_();
    }

    const lock = LockService.getScriptLock();
    lock.waitLock(30000);
    try {
      tratar_(msg);
      reg.resultado = 'OK';
    } catch (err) {
      reg.resultado = 'Erro: ' + (err && err.message ? err.message : err);
      console.error(err && err.stack ? err.stack : err);
      try { responder_(msg, '⚠️ ' + (err && err.message ? err.message : err)); } catch (e2) {}
    } finally {
      lock.releaseLock();
    }
  } catch (err) {
    reg.resultado = 'Erro no doPost: ' + (err && err.message ? err.message : err);
    console.error(err && err.stack ? err.stack : err);
  } finally {
    if (!reg.silencioso) registrar_(reg);
  }
  return ok_();
}

/** Anota cada mensagem na aba "Registro do bot" (as 500 mais recentes). */
function registrar_(reg) {
  try {
    console.log(JSON.stringify(reg));
    const ss = planilha_().getParent();
    let aba = ss.getSheetByName(ABA_REGISTRO);
    if (!aba) {
      aba = ss.insertSheet(ABA_REGISTRO);
      aba.appendRow(['Quando', 'Versão do bot', 'Update', 'Chat', 'Mensagem', 'Resultado']);
      aba.setFrozenRows(1);
    }
    aba.appendRow([new Date(), VERSAO_BOT, String(reg.update), "'" + reg.chat, "'" + reg.texto, reg.resultado]);
    if (aba.getLastRow() > 600) aba.deleteRows(2, 100);
  } catch (e) {
    console.error('Não consegui registrar: ' + e);
  }
}

function doGet() {
  return ContentService.createTextOutput('Bot do Neuróses Acentuadas no ar.');
}

function ok_() {
  return ContentService.createTextOutput('ok');
}

// ------------------------------------------------------------------
// Comandos
// ------------------------------------------------------------------

function tratar_(msg) {
  const m = msg.text.match(/^\/([A-Za-zÀ-ú_]+)(?:@\S+)?(?:\s+([\s\S]*))?$/);
  if (!m) return;
  const cmd = normalizar_(m[1]);
  const resto = (m[2] || '').trim();

  if (['ajuda', 'help', 'start', 'comandos'].indexOf(cmd) >= 0) {
    return responder_(msg, AJUDA);
  }
  const conhecidos = ['ver', 'ajustar', 'ig', 'tt', 'ambas', 'aprovar', 'publicar'];
  if (conhecidos.indexOf(cmd) < 0) return;

  const p = resto.match(/^#?(\d+)\s*([\s\S]*)$/);
  if (!p) return responder_(msg, 'Faltou o número do post. Exemplo: /' + cmd + ' 6 ...  (/ajuda lista os comandos)');
  const post = acharPost_(p[1]);
  if (!post) return responder_(msg, 'Não achei o post #' + p[1] + ' na planilha (coluna ID).');
  const arg = p[2].trim();

  if (cmd === 'ver') return responder_(msg, resumo_(post));

  if (post.concluido && cmd !== 'ver') {
    return responder_(msg, 'O post #' + post.id + ' já foi publicado. Mudanças agora só pelo app das redes.');
  }

  if (cmd === 'ajustar') return cmdAjustar_(msg, post, arg);
  if (cmd === 'ig' || cmd === 'tt' || cmd === 'ambas') return cmdTexto_(msg, post, cmd, arg);
  if (cmd === 'aprovar') return cmdAprovar_(msg, post, false);
  if (cmd === 'publicar') return cmdAprovar_(msg, post, true);
}

function cmdAjustar_(msg, post, arg) {
  let redes = post.redes;
  const alvo = arg.match(/^(ig|instagram|tt|tiktok)\b\s*([\s\S]*)$/i);
  let pedido = arg;
  if (alvo) {
    redes = [/^(ig|instagram)$/i.test(alvo[1]) ? 'instagram' : 'tiktok'];
    pedido = alvo[2].trim();
  }
  if (!pedido) return responder_(msg, 'Diga o que mudar. Exemplo: /ajustar ' + post.id + ' mais curta e mais ácida');

  responder_(msg, '✍️ Reescrevendo o post #' + post.id + '...');
  const novas = reescrever_(post, redes, pedido);
  redes.forEach(function (r) { escrever_(post, 'legenda_' + r, novas[r]); });
  escrever_(post, 'aprovado', false);

  const partes = ['✍️ Nova versão · Post #' + post.id + ' · ' + post.titulo];
  redes.forEach(function (r) { partes.push('\n— ' + NOME_REDE[r].toUpperCase() + ' —\n' + novas[r]); });
  partes.push('\nGostou? /aprovar ' + post.id + '  ·  Mais ajustes? /ajustar ' + post.id + ' <pedido>');
  responder_(msg, partes.join('\n'));
}

function cmdTexto_(msg, post, cmd, texto) {
  if (!texto) return responder_(msg, 'Mande o texto depois do número. Exemplo: /' + cmd + ' ' + post.id + ' Sua legenda aqui');
  if (texto.length > LIMITE_LEGENDA) {
    return responder_(msg, 'O texto tem ' + texto.length + ' caracteres; o limite é ' + LIMITE_LEGENDA + '.');
  }
  const redes = cmd === 'ig' ? ['instagram'] : cmd === 'tt' ? ['tiktok'] : post.redes;
  redes.forEach(function (r) { escrever_(post, 'legenda_' + r, texto); });
  escrever_(post, 'aprovado', false);
  const nomes = redes.map(function (r) { return NOME_REDE[r]; }).join(' e ');
  const fora = redes.filter(function (r) { return post.redes.indexOf(r) < 0; });
  let aviso = '';
  if (fora.length) aviso = '\n(Atenção: este post não está marcado para ' + fora.map(function (r) { return NOME_REDE[r]; }).join(', ') + ' na coluna Plataformas.)';
  responder_(msg, '✅ Legenda do ' + nomes + ' do post #' + post.id + ' atualizada com o seu texto.' + aviso +
    '\nPara liberar: /aprovar ' + post.id);
}

function cmdAprovar_(msg, post, agora) {
  const faltando = post.redes.filter(function (r) { return !String(post.valores['legenda_' + r] || '').trim(); });
  if (faltando.length) {
    return responder_(msg, 'O post #' + post.id + ' ainda não tem legenda para ' +
      faltando.map(function (r) { return NOME_REDE[r]; }).join(' e ') + '. Espere o agente escrever ou use /ig, /tt ou /ambas.');
  }
  escrever_(post, 'aprovado', true);
  const fuso = Session.getScriptTimeZone();
  if (!agora) {
    const quando = post.quando instanceof Date ? post.quando : null;
    if (quando && quando > new Date()) {
      return responder_(msg, '👍 Post #' + post.id + ' aprovado. Vai ao ar em ' +
        Utilities.formatDate(quando, fuso, "dd/MM 'às' HH:mm") + ' (pode atrasar até 30 min).');
    }
    return responder_(msg, '👍 Post #' + post.id + ' aprovado. O horário já passou: ele sai na próxima rodada do agente (até 30 min).');
  }
  const quando = post.quando instanceof Date ? post.quando : null;
  if (!quando || quando > new Date()) escrever_(post, 'quando', new Date());
  const disparou = dispararAgente_();
  responder_(msg, '🚀 Post #' + post.id + ' aprovado para publicar agora. ' +
    (disparou ? 'O agente já foi acionado: o resultado chega aqui em alguns minutos.'
              : 'Ele sai na próxima rodada do agente (até 30 min).'));
}

// ------------------------------------------------------------------
// Planilha
// ------------------------------------------------------------------

function planilha_() {
  const id = String(PropertiesService.getScriptProperties().getProperty('PLANILHA_ID') || '').trim();
  const ss = id ? SpreadsheetApp.openById(id) : SpreadsheetApp.getActiveSpreadsheet();
  const aba = ss.getSheetByName(ABA);
  if (!aba) throw new Error('Não achei a aba "' + ABA + '" na planilha.');
  return aba;
}

function mapear_(cabecalho) {
  const mapa = {};
  cabecalho.forEach(function (nome, i) {
    const n = normalizar_(nome);
    Object.keys(COLUNAS).forEach(function (k) {
      if (mapa[k] === undefined && n.indexOf(COLUNAS[k]) === 0) mapa[k] = i;
    });
  });
  ['id', 'legenda_instagram', 'legenda_tiktok', 'aprovado'].forEach(function (k) {
    if (mapa[k] === undefined) throw new Error('A aba Posts não tem a coluna "' + COLUNAS[k] + '".');
  });
  return mapa;
}

function acharPost_(numero) {
  const aba = planilha_();
  const dados = aba.getDataRange().getValues();
  const col = mapear_(dados[0]);
  for (let i = 1; i < dados.length; i++) {
    if (String(dados[i][col.id]).trim() === String(numero)) {
      const valores = {};
      Object.keys(col).forEach(function (k) { valores[k] = dados[i][col[k]]; });
      let controle = {};
      try { controle = JSON.parse(valores.controle || '{}'); } catch (e) { controle = {}; }
      const plat = normalizar_(valores.plataformas || '');
      let redes = ['instagram', 'tiktok'].filter(function (r) { return plat.indexOf(r) >= 0; });
      if (!redes.length) redes = ['instagram', 'tiktok'];
      return {
        aba: aba, linha: i + 1, col: col, valores: valores, id: String(numero),
        titulo: String(valores.titulo || 'sem título'), redes: redes,
        quando: valores.quando, concluido: !!controle.concluido,
      };
    }
  }
  return null;
}

function escrever_(post, chave, valor) {
  if (post.col[chave] === undefined) return;
  const celula = post.aba.getRange(post.linha, post.col[chave] + 1);
  if (typeof valor === 'string' && /^[=+@]/.test(valor)) valor = "'" + valor;
  celula.setValue(valor);
  post.valores[chave] = valor;
}

function resumo_(post) {
  const fuso = Session.getScriptTimeZone();
  const quando = post.quando instanceof Date
    ? Utilities.formatDate(post.quando, fuso, 'dd/MM/yyyy HH:mm') : String(post.quando || '');
  const linhas = [
    'Post #' + post.id + ' · ' + post.titulo,
    'Quando: ' + quando + ' · ' + post.redes.map(function (r) { return NOME_REDE[r]; }).join(' e '),
    'Aprovado: ' + (post.valores.aprovado === true ? 'sim' : 'não'),
    'Status: ' + (post.valores.status || '—'),
  ];
  post.redes.forEach(function (r) {
    linhas.push('\n— ' + NOME_REDE[r].toUpperCase() + ' —\n' + (String(post.valores['legenda_' + r] || '').trim() || '(sem legenda ainda)'));
  });
  return linhas.join('\n');
}

// ------------------------------------------------------------------
// Gemini
// ------------------------------------------------------------------

const REGRAS = [
  'Você é o redator de redes sociais do podcast Neuróses Acentuadas, de Jeff Barcellos e Dani Hype,',
  'sobre as cobranças, dúvidas e contradições da vida adulta. Escreva em português do Brasil.',
  'Quem fala são dois caras admitindo as próprias neuroses e rindo delas, nunca um coach:',
  'nada de lição, moral da história, conselho, consolo ou promessa de solução.',
  'Assinatura do programa: "É sério, mas também é só podcast." Público: homens de 27 a 45 anos.',
  'Regras que não podem ser quebradas:',
  '- Uma ideia por peça. Linha 1 = gancho que funciona sozinho. Termina com uma pergunta para quem lê e UM CTA só.',
  '- Ácido com ideias, nunca com pessoas. Nenhum nome de pessoa real além de Jeff e Dani.',
  '- Sem jargão de autoajuda ("virar a chave", "mindset", "sua melhor versão", "jornada", "propósito" como solução), a não ser para tirar sarro.',
  '- Sem frases de coach: "a verdade é que", "às vezes a gente", "o importante é", "lembre-se", "permita-se", "você merece", "cada um tem seu tempo", "respeite seu processo".',
  '- Instagram: frase real entre aspas na linha 1, um ou dois parágrafos de cena com autoironia, chamada variada, pergunta "E você: ...? 👇", 5 hashtags.',
  '- TikTok: uma ou duas frases rápidas com no máximo um emoji, chamada curta, 5 hashtags.',
  '- Palavrão só na versão leve ("pra cacete", "pra caramba") e nunca na primeira linha.',
  '- Vulnerável sem ser coitado: admitir o medo e rir dele. Específico ganha de genérico.',
  '- Não invente dados, estudos, números nem falas que não estejam na legenda atual, no briefing ou no pedido.',
  '- Se o tema tocar em suicídio: sem humor sobre o fato e inclua "Se você estiver em sofrimento, o CVV atende 24h pelo 188 ou em cvv.org.br."',
  '- Grafia: "Neuróses Acentuadas"; o @ é @neurosesacentuadas. 3 a 5 hashtags em minúsculas no fim.',
  '- Instagram: até 1.200 caracteres. TikTok: até 300 caracteres.',
  '- Siga o pedido de ajuste da equipe. Se ele trouxer uma frase entre aspas, use a frase exatamente como veio.',
].join('\n');

function reescrever_(post, redes, pedido) {
  const atuais = redes.map(function (r) {
    return '— ' + NOME_REDE[r] + ' (atual) —\n' + (String(post.valores['legenda_' + r] || '').trim() || '(vazia)');
  }).join('\n\n');
  const chaves = redes.map(function (r) { return '"' + r + '"'; }).join(', ');
  const texto = [
    'Reescreva a(s) legenda(s) abaixo seguindo o pedido de ajuste.',
    'Episódio: ' + (post.valores.episodio || 'não informado'),
    'Briefing: ' + (String(post.valores.briefing || '').trim() || '(sem briefing)'),
    '', atuais, '',
    'PEDIDO DE AJUSTE: ' + pedido, '',
    'Responda APENAS com um objeto JSON com as chaves ' + chaves + '.',
  ].join('\n');

  const tom = tomDeVoz_();
  const sistema = tom
    ? REGRAS + '\n\n===== TOM DE VOZ ATUAL (aba "Tom de voz" da planilha; vale mais que as regras acima) =====\n' +
      tom + '\nOs exemplos aprovados mostram o tom. Não copie frases deles em posts de outro assunto.'
    : REGRAS;
  const resposta = gemini_(sistema, texto);
  const saida = {};
  redes.forEach(function (r) {
    let t = String(resposta[r] || '').trim();
    if (!t) throw new Error('O Gemini não devolveu a legenda do ' + NOME_REDE[r] + '. Tente de novo.');
    if (t.length > LIMITE_LEGENDA) t = t.slice(0, LIMITE_LEGENDA).replace(/\n[^\n]*$/, '');
    saida[r] = t;
  });
  return saida;
}

/** Lê a aba "Tom de voz" como texto. Se não existir, devolve vazio. */
function tomDeVoz_() {
  try {
    const ss = planilha_().getParent();
    const aba = ss.getSheetByName('Tom de voz');
    if (!aba) return '';
    const linhas = aba.getDataRange().getDisplayValues();
    const saida = [];
    let rotulos = [];
    linhas.forEach(function (linha) {
      const cel = linha.map(function (c) { return String(c).trim(); });
      const cheias = cel.filter(function (c) { return c; });
      if (!cheias.length) { rotulos = []; return; }
      if (cheias.length >= 2 && cheias.every(function (c) { return c.length <= 40; })) {
        rotulos = cel;
        saida.push('\n## ' + cheias.join(' | '));
        return;
      }
      if (cheias.length === 1) { saida.push(cheias[0]); return; }
      const partes = [];
      cel.forEach(function (c, i) {
        if (!c) return;
        partes.push(i > 0 && rotulos[i] ? '[' + rotulos[i] + '] ' + c : c);
      });
      saida.push(partes.join('\n'));
    });
    return saida.join('\n').trim();
  } catch (e) {
    console.warn('Não consegui ler a aba Tom de voz: ' + e);
    return '';
  }
}

function gemini_(sistema, pedido) {
  const props = PropertiesService.getScriptProperties();
  const chave = props.getProperty('GEMINI_API_KEY');
  if (!chave) throw new Error('Falta a propriedade GEMINI_API_KEY no Apps Script.');
  const modelos = (props.getProperty('GEMINI_MODELOS') || MODELOS_PADRAO).split(',');
  const corpo = {
    systemInstruction: { parts: [{ text: sistema }] },
    contents: [{ role: 'user', parts: [{ text: pedido }] }],
    generationConfig: { temperature: 0.8, responseMimeType: 'application/json' },
  };
  let ultimo = '';
  for (let i = 0; i < modelos.length; i++) {
    const modelo = modelos[i].trim();
    if (!modelo) continue;
    const r = UrlFetchApp.fetch(
      'https://generativelanguage.googleapis.com/v1beta/models/' + modelo + ':generateContent', {
        method: 'post', contentType: 'application/json', muteHttpExceptions: true,
        headers: { 'x-goog-api-key': chave }, payload: JSON.stringify(corpo),
      });
    if (r.getResponseCode() === 200) {
      try {
        const dados = JSON.parse(r.getContentText());
        return JSON.parse(dados.candidates[0].content.parts[0].text);
      } catch (e) {
        ultimo = modelo + ': resposta inesperada';
        continue;
      }
    }
    ultimo = modelo + ': HTTP ' + r.getResponseCode();
  }
  throw new Error('O Gemini não respondeu (' + ultimo + '). Tente de novo em alguns minutos.');
}

// ------------------------------------------------------------------
// Telegram e GitHub
// ------------------------------------------------------------------

function tg_(metodo, corpo) {
  const token = String(PropertiesService.getScriptProperties().getProperty('TELEGRAM_BOT_TOKEN') || '').trim();
  if (!token) throw new Error('Falta a propriedade TELEGRAM_BOT_TOKEN no Apps Script.');
  const r = UrlFetchApp.fetch('https://api.telegram.org/bot' + token + '/' + metodo, {
    method: 'post', contentType: 'application/json', muteHttpExceptions: true,
    payload: JSON.stringify(corpo || {}),
  });
  const res = JSON.parse(r.getContentText());
  if (!res.ok && metodo === 'sendMessage') console.error('Telegram recusou a resposta: ' + res.description);
  return res;
}

function responder_(msg, texto) {
  // O Telegram aceita até 4.096 caracteres por mensagem: textos longos vão em partes.
  const partes = [];
  let resto = String(texto);
  while (resto.length > 4000) {
    let corte = resto.lastIndexOf('\n', 4000);
    if (corte < 1000) corte = 4000;
    partes.push(resto.slice(0, corte));
    resto = resto.slice(corte);
  }
  partes.push(resto);
  partes.forEach(function (p, i) {
    const corpo = { chat_id: msg.chat.id, text: p, disable_web_page_preview: true };
    if (i === 0) corpo.reply_parameters = { message_id: msg.message_id, allow_sending_without_reply: true };
    tg_('sendMessage', corpo);
  });
}

function dispararAgente_() {
  const props = PropertiesService.getScriptProperties();
  const token = props.getProperty('GITHUB_TOKEN');
  const repo = props.getProperty('GITHUB_REPO');
  if (!token || !repo) return false;
  const r = UrlFetchApp.fetch('https://api.github.com/repos/' + repo + '/actions/workflows/publicar.yml/dispatches', {
    method: 'post', contentType: 'application/json', muteHttpExceptions: true,
    headers: { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json' },
    payload: JSON.stringify({ ref: 'main' }),
  });
  if (r.getResponseCode() !== 204) console.error('GitHub: ' + r.getResponseCode() + ' ' + r.getContentText());
  return r.getResponseCode() === 204;
}

function normalizar_(texto) {
  return String(texto || '').normalize('NFD').replace(/[̀-ͯ]/g, '')
    .replace(/[º°]/g, 'o').replace(/\s+/g, ' ').trim().toLowerCase();
}

// ------------------------------------------------------------------
// Configuração (rode pelo menu de funções do editor)
// ------------------------------------------------------------------

/** 1. Confere as propriedades, a planilha e manda uma mensagem de teste no grupo. */
function testarConfiguracao() {
  const props = PropertiesService.getScriptProperties();
  ['TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID', 'GEMINI_API_KEY', 'WEBAPP_URL'].forEach(function (k) {
    if (!props.getProperty(k)) throw new Error('Falta a propriedade ' + k + '.');
  });
  const aba = planilha_();
  mapear_(aba.getRange(1, 1, 1, aba.getLastColumn()).getValues()[0]);
  const r = tg_('sendMessage', { chat_id: props.getProperty('TELEGRAM_CHAT_ID'),
    text: '🤖 Bot do Neuróses Acentuadas conectado à planilha. Mande /ajuda para ver os comandos.' });
  if (!r.ok) throw new Error('O Telegram recusou: ' + JSON.stringify(r));
  registrar_({ update: 'teste', chat: props.getProperty('TELEGRAM_CHAT_ID'), texto: 'testarConfiguracao', resultado: 'OK' });
  console.log('Tudo certo (versão ' + VERSAO_BOT + '): planilha encontrada, mensagem enviada ao grupo e linha criada na aba Registro do bot.');
}

/** 2. Liga o webhook: a partir daqui o Telegram entrega os comandos a este script. */
function ligarWebhook() {
  const props = PropertiesService.getScriptProperties();
  const url = (props.getProperty('WEBAPP_URL') || '').trim();
  if (!/^https:\/\/script\.google\.com\/.+\/exec$/.test(url)) {
    throw new Error('WEBAPP_URL precisa ser o endereço do app da Web, terminando em /exec.');
  }
  let chave = props.getProperty('WEBHOOK_KEY');
  if (!chave) {
    chave = Utilities.getUuid().replace(/-/g, '');
    props.setProperty('WEBHOOK_KEY', chave);
  }
  const r = tg_('setWebhook', { url: url + '?k=' + chave, allowed_updates: ['message'], drop_pending_updates: true });
  console.log(JSON.stringify(r));
  if (!r.ok) throw new Error('O Telegram recusou o webhook: ' + r.description);
  console.log('Webhook ligado. Mande /ajuda no grupo para testar.');
}

/** Mostra o estado do webhook (útil se o bot parar de responder). */
function verWebhook() {
  console.log(JSON.stringify(tg_('getWebhookInfo', {}), null, 2));
}

/** Desliga o webhook (o bot para de responder; os avisos do agente continuam). */
function desligarWebhook() {
  console.log(JSON.stringify(tg_('deleteWebhook', { drop_pending_updates: true })));
}

/** Diagnóstico: mostra de qual bot é o token, o estado do grupo cadastrado e os grupos onde o bot está. */
function diagnosticarTelegram() {
  const props = PropertiesService.getScriptProperties();
  const eu = tg_('getMe', {});
  if (!eu.ok) throw new Error('Token recusado pelo Telegram: ' + JSON.stringify(eu));
  console.log('1) O token cadastrado é do bot @' + eu.result.username + ' (confira se é este bot que está no grupo).');

  const atual = String(props.getProperty('TELEGRAM_CHAT_ID') || '').trim();
  const chat = tg_('getChat', { chat_id: atual });
  console.log('2) TELEGRAM_CHAT_ID cadastrado: ' + atual + ' -> ' +
    (chat.ok ? 'OK, grupo "' + chat.result.title + '"' : chat.description));

  const upd = tg_('getUpdates', {});
  if (!upd.ok) {
    console.log('3) Não deu para listar as mensagens: ' + upd.description +
      ' (se falar em webhook, rode desligarWebhook e tente de novo).');
    return;
  }
  const grupos = {};
  upd.result.forEach(function (u) {
    ['message', 'my_chat_member', 'edited_message'].forEach(function (k) {
      const c = u[k] && u[k].chat;
      if (c && (c.type === 'group' || c.type === 'supergroup')) grupos[c.id] = c;
    });
  });
  const ids = Object.keys(grupos);
  if (!ids.length) {
    console.log('3) Nenhum grupo nas mensagens recentes. Mande /start@' + eu.result.username +
      ' no grupo e rode esta função de novo.');
    return;
  }
  console.log('3) Grupos que falaram com o bot recentemente:');
  ids.forEach(function (id) {
    const m = tg_('getChatMember', { chat_id: id, user_id: eu.result.id });
    const status = m.ok ? m.result.status : m.description;
    const dica = (m.ok && ['member', 'administrator'].indexOf(m.result.status) >= 0) ? '   <- use este' : '';
    console.log('   ' + grupos[id].type + ' "' + (grupos[id].title || '') + '" id: ' + id + ' · bot: ' + status + dica);
  });
}
