# MiroFish Standalone — decisões, lógica e contexto

> Documento de referência de tudo o que foi construído: o pedido, a interpretação adoptada, as decisões e porquê,
> a arquitectura, a lógica de cada passo (com fórmulas e regras), os testes, o empacotamento, a publicação no GitHub
> e os pressupostos que convém validar. Ortografia: português europeu, norma pré-AO90.

---

## 1. Contexto e pedido

**Pedido (12/12/2026):** «connect to my github and create mirofish standalone software for me».

**Projecto de referência:** [MiroFish](https://github.com/666ghj/MiroFish) (666ghj, apoio do Shanda Group, AGPL-3.0) —
motor de previsão por inteligência de enxame: a partir de material-semente (notícias, relatórios, políticas) constrói um
mundo digital paralelo onde agentes com personalidade, memória e comportamento próprios interagem; o utilizador pode
injectar variáveis e recebe um relatório de previsão e um mundo com que pode conversar. Commit de referência analisado:
`7657031` (Outubro 2026), ~48 700 linhas (Python/Flask + Vue).

**Conta GitHub:** `qzucule` (já tinha um fork público `qzucule/MiroFish`).

## 2. Interpretação de "standalone"

A análise do código original mostrou porque é que ele **não** é standalone:

| Dependência do original | Problema |
|---|---|
| **Zep Cloud** (`zep-cloud==3.25.0`) | Serviço externo pago/quota, segunda chave de API; todo o grafo e memória vivem na nuvem. O código recusa explicitamente instâncias locais (`ZEP_API_URL não suportado`). |
| **OASIS / camel-ai** (`camel-oasis==0.2.5`, `camel-ai==0.2.78`) | Arrasta PyTorch/transformers (vários GB); corre em subprocessos com IPC por ficheiros. |
| **Node.js 18+ / Vue / Vite** | Segundo servidor (porta 3000) além do Flask (porta 5001); `npm install`. |
| **uv, Python 3.11–3.12** | Gestor de pacotes adicional, versões restritas. |
| Interface e prompts em chinês | Barreira para o utilizador (pt-PT). |

**Decisão:** reimplementar de raiz o mesmo fluxo de cinco passos como **um único programa** que:

- corre com duplo clique (executável PyInstaller) ou `python -m mirofish`;
- guarda tudo localmente (SQLite) e não precisa de serviços externos além do LLM;
- funciona com **qualquer LLM compatível com a API OpenAI** e **totalmente offline com Ollama/LM Studio**;
- tem um **modo demonstração** que corre o fluxo completo sem chave de API (útil para conhecer, testar e validar a instalação);
- tem interface em **português europeu (pré-AO90)** e inglês, e gera conteúdo em pt-PT, pt-BR, en, es ou fr.

**Alternativas consideradas e rejeitadas:**

1. *Fork do original trocando o Zep por Neo4j local* — continuaria a exigir Neo4j, Node e PyTorch; não seria standalone.
2. *Empacotar o original em Docker* — o Docker não é standalone para um utilizador Windows típico e mantinha o Zep Cloud.
3. *Executável Electron/Tauri* — +100 MB e outra cadeia de build; o browser do sistema chega.

**Licença:** AGPL-3.0, por respeito ao original (o código é novo; o conceito, o fluxo e os nomes das ferramentas vêm do MiroFish).

## 3. Arquitectura

```
navegador ──HTTP (127.0.0.1:5001)──► Waitress/Flask  mirofish/server.py  (API REST + ficheiros estáticos)
                                         │
             ┌───────────────┬───────────┼──────────────┬───────────────┬──────────────┐
         projects.py      graph.py   environment.py  simulation.py     report.py     interact.py
         documentos       passo 1    passo 2         passo 3           passo 4       passo 5
                                         │
     core.py: Core = { Settings (settings.json), Database (SQLite WAL), JobManager (threads), llm() }
     llm.py:  cliente OpenAI-compatível (urllib, sem dependências)  ·  mock_llm.py: motor de demonstração
     prompts.py: todos os prompts de sistema  ·  textutil.py: normalização, BM25, segmentação, JSON robusto
     parsing.py: PDF (pypdf), Word (zip/XML), Excel (openpyxl), CSV/TXT/MD/HTML/JSON,
                 PowerPoint, ODT, EPUB, e-mails .eml/.mbox/.msg (olefile), CSV de redes sociais
     web.py + services/sources.py: recolha web (v1.1)
```

**Princípios:**

- **Um processo, uma base de dados.** `~/MiroFishStandalone/mirofish.db` (ou `MIROFISH_HOME`). Modo WAL, uma ligação por thread,
  bloqueio global de escrita → sem "database is locked" com dezenas de threads.
- **Tarefas longas em segundo plano.** `JobManager` corre cada passo numa thread e grava progresso na tabela `jobs`; a interface
  sonda `/api/jobs/<id>`. Ao reiniciar a aplicação, tarefas e simulações a meio ficam `interrupted` e podem ser retomadas.
- **Dependências mínimas** (5, todas com wheels universais): Flask, Waitress, pypdf, openpyxl, certifi. Interface sem build
  (JavaScript ES modules puro), tipos de letra incluídos (offline).
- **O LLM só vê texto.** Os serviços passam `hints` estruturados que só o motor de demonstração usa; com um LLM real tudo
  depende dos prompts — por isso há um teste que corre o pipeline contra um servidor OpenAI falso que só lê os prompts.

### Modelo de dados (SQLite)

| Tabela | Conteúdo |
|---|---|
| `projects` | nome, pergunta de previsão (`requirement`), idioma do conteúdo, ontologia (JSON), resumo |
| `documents`, `chunks` | texto extraído e blocos (com marca `extracted` para retomar extracções) |
| `entities` | actores do grafo: nome, `norm_name` (chave de fusão), tipo, resumo, menções, `origin` (document/simulation), `simulation_id` |
| `relations` | factos: origem, destino, tipo, frase do facto, `origin`, `sim_round`, `valid_at` (tempo simulado) |
| `simulations` | parâmetros, configuração (JSON), ronda actual/total, estado |
| `agents` | persona, perfil, actividade (JSON), posição actual (`stance`), seguidores, ligação à entidade |
| `posts` | publicações, comentários (`parent_id`), partilhas (`repost_of`), citações (`quote_of`), eventos; contadores; sentimento |
| `reactions`, `follows` | gostos/desgostos e rede de seguidores por plataforma |
| `actions` | registo de todas as acções por ronda |
| `rounds`, `stance_log` | métricas por ronda e plataforma; posição de cada agente em cada ronda |
| `events` | acontecimentos agendados ou injectados, com marca `applied` |
| `reports` | índice, Markdown, registo do raciocínio do ReportAgent |
| `chats`, `interviews` | conversas e entrevistas |
| `jobs`, `llm_calls` | tarefas em segundo plano; utilização do modelo (tokens, latência, erros) |

## 4. Lógica de cada passo

### Passo 1 — Grafo de conhecimento (`services/graph.py`)

1. **Segmentação** (`textutil.chunk_text`): blocos de ~1 800 caracteres (configurável) por parágrafos, com 150 de sobreposição;
   parágrafos enormes partem-se por frases. Limite `max_chunks` (40): acima disso faz **amostragem uniforme** para cobrir todo o material.
2. **Ontologia** (prompt `ONTOLOGY_SYSTEM`): até ~12 000 caracteres de excerto + pergunta → 6–10 tipos de entidade (os dois últimos
   são sempre os genéricos `Person` e `Organization`) e 5–10 tipos de relação. Só **actores que podem falar** (pessoas, empresas,
   instituições, media, grupos), nunca conceitos. Normalização: PascalCase/UPPER_SNAKE, duplicados removidos, `RELATED_TO` garantido.
3. **Extracção paralela** (prompt `EXTRACT_SYSTEM`, `concurrency` threads): por bloco, entidades `{name, type, summary}` e relações
   `{source, target, type, fact}` onde cada facto é uma frase auto-suficiente.
4. **Fusão** (`GraphMerger`): chave `norm_name` (sem acentos, minúsculas, sem pontuação, sem artigo inicial). Regras adicionais:
   apelido isolado → pessoa única com esse apelido; forma curta de marca ("SatVision") ↔ forma longa ("SatVision Moçambique") quando
   não há ambiguidade. Na fusão: `mentions += 1`, resumo acumulado (até ~900 caracteres), fica o nome mais completo.
   Tipos fora da ontologia são mapeados para `Person`/`Organization`. Relações com extremos desconhecidos são descartadas; factos
   repetidos (mesmo par, tipo e frase normalizada) também.
5. **Pesquisa** (`SearchIndex`): BM25 sobre factos, resumos de entidades e (por simulação) publicações; índice em cache invalidado
   pela contagem de linhas. Substitui as pesquisas do Zep.

### Passo 2 — Ambiente (`services/environment.py`)

1. **Selecção de actores:** entidades do documento ordenadas por `2 × grau + menções`; ficam as `max_agents` primeiras (24).
2. **Personas em lotes de 4** (paralelo; prompt `PERSONA_SYSTEM`): username, bio, persona de 120–220 palavras (identidade, valores,
   estilo de escrita, o que pensa do cenário e porquê), idade, género, MBTI, profissão, interesses, **posição inicial**
   (`supportive | opposing | neutral | observer`), tendência de sentimento (−1..1), nível de actividade, publicações e comentários por
   hora, horas activas, peso de influência (0,3–3). Organizações = conta oficial (tom institucional); media = voz noticiosa.
   Tudo é validado e limitado (`_norm_profile`): sinónimos de posição ("support", "against"…), horas fora de 0–23 descartadas, etc.
   Se um lote falhar, os agentes recebem perfil por regra — nenhuma entidade fica sem agente.
3. **Multidão** (`crowd_agents`, 8): cidadãos fictícios diversos (idade, ocupação, região, posição), em lotes de 8; cada um vira
   também uma entidade de origem `simulation` para receber memória no grafo.
4. **Rede inicial:** seguem-se mutuamente os agentes cujas entidades têm relação no grafo; cada agente segue cada um dos
   influentes de topo (¼ dos agentes, mín. 3) com probabilidade 0,6. Seguidores iniciais ≈ `50 × influência² + ruído`.
5. **Director da simulação** (prompt `SIMCONFIG_SYSTEM`): horas totais, minutos por ronda, hora de início, horas de pico/baixa,
   agentes activos por ronda (mín./máx.), temas quentes, direcção narrativa, 2–5 publicações iniciais (pelos actores que
   naturalmente abririam o debate), 0–2 eventos agendados, pesos do algoritmo de cada plataforma e justificação.
   **Orçamento de rondas:** se `horas × 60 / minutos` exceder `max_rounds`, aumenta-se o tempo por ronda (nunca se ultrapassa o orçamento).

### Passo 3 — Simulação (`services/simulation.py`)

Duas plataformas em **threads paralelas**, cada uma com estado próprio em memória (publicações, reacções, seguidores) e
persistência em SQLite. Cada ronda = `minutes_per_round` de tempo simulado.

**Activação de agentes** (por ronda e plataforma, semente determinística):

```
mult(hora) = 1,5 (pico) | 0,08 (madrugada) | 0,5 (06–08h) | 0,8 (09–18h) | 1,0 (restante)
base       = actividade × mult × (1,25 se a hora está nas horas activas do agente, senão 0,55)
ritmo      = (publicações/h + comentários/h) × minutos_por_ronda / 60
p(activo)  = limitar(base × min(1,5; 0,35 + ritmo/3), 0,01, 0,95)
```

Depois força-se o intervalo `[mín × min(1, mult×1,2) ; máx × min(1,5, mult)]` (completando com os mais prováveis ou amostrando).

**Feed personalizado** (o "algoritmo de recomendação"; `feed_size` = 6):

```
pontuação = w_recência / (1 + idade_em_rondas)
          + w_popularidade × log(1 + gostos + 2·comentários + 2·partilhas) / log(1 + máximo)
          + w_relevância × sobreposição(interesses do agente, palavras da publicação)
          + 0,35 se segue o autor
          + 0,04 × influência do autor
          + câmara_de_eco × (+0,25 se o autor tem a mesma posição, −0,08 se não)
          + 1,0 se é um acontecimento (notícia injectada/agendada)
```

Candidatos: publicações das últimas 5 rondas ainda não gostadas/comentadas pelo agente (completadas pelas mais populares).
Partilhas mostram o original com "partilhado por @x". No fórum, cada publicação leva os 2 comentários mais votados.

**Observação enviada ao LLM por agente:** persona, posição actual, tendência, influência, seguidores, interesses, as suas 3 últimas
acções, notificações (respostas/citações às suas publicações desde a última activação) e o feed. A posição dos autores **não** é
revelada ao LLM — o agente tem de a inferir pelo texto.

**Decisão em lote:** `agents_batch` (3) agentes por pedido, `concurrency` pedidos em paralelo. Resposta JSON
`{"decisions":[{"agent_id", "actions":[…], "stance"}]}` com 0–3 acções por agente:

| Microblog (estilo X) | Fórum (estilo Reddit) |
|---|---|
| CREATE_POST (≤ 280 car.), COMMENT, LIKE_POST, REPOST, QUOTE_POST, FOLLOW, DO_NOTHING | CREATE_POST (título + corpo), COMMENT, LIKE_POST (voto +), DISLIKE_POST (voto −), FOLLOW, DO_NOTHING |

**Validação ao aplicar:** sinónimos aceites (post/tweet, reply, upvote, retweet…); `post_id` tem de existir na plataforma ("#12"
aceite); não se gosta da própria publicação nem duas vezes; partilha de partilha → original; comentários incrementam o pai e
toda a cadeia até à raiz; FOLLOW por username ou id. A **posição devolvida** actualiza o agente e é registada em `stance_log`
(é assim que se mede a evolução da opinião). Lotes que falham não param a ronda; 3 rondas seguidas com todos os lotes falhados abortam.

**Acontecimentos ("visão de Deus"):** eventos agendados pelo director ou injectados pelo utilizador entram como publicação
especial em ambas as plataformas e no cenário de todos os agentes nessa ronda ("BREAKING NEWS THIS ROUND").

**Memória temporal dinâmica** (substitui o `zep_graph_memory_updater`): no fim de cada ronda, cada publicação com texto gera
factos no grafo — `REPLIED_TO` / `QUOTED` (autor → autor visado) e `MENTIONED` (autor → entidade cujo nome aparece no texto),
com o carimbo `[Twitter R3, 2026-12-13 12:00]`, `sim_round` e `valid_at`. O ReportAgent e os agentes pesquisam estes factos.

**Controlo:** iniciar, pausar, retomar, parar, prolongar (+4 rondas), recomeçar do zero (repõe posições iniciais).
Retomar depois de interrupção apaga os vestígios da ronda incompleta e **recalcula contadores** a partir das tabelas.

### Passo 4 — ReportAgent (`services/report.py`)

1. **Contexto:** resumo do material, estatísticas do grafo, temas quentes, direcção narrativa e métricas (`stats_text`):
   publicações/comentários/partilhas/gostos e sentimento por plataforma, sentimento e acções por ronda, posições iniciais vs finais,
   nº de agentes que mudaram de posição, 5 publicações com mais envolvimento, 5 agentes mais influentes, eventos aplicados.
2. **Índice** (3 a `report_max_sections` secções orientadas à previsão: trajectória, actores e coligações, pontos de viragem,
   cenários, recomendações).
3. **Cada secção num ciclo ReAct** (máx. `report_max_tool_calls` = 4): o LLM devolve `{"tool", "args"}` ou `{"final"}`.
   É obrigado a usar pelo menos uma ferramenta; regras: só números vindos das ferramentas, citar evidência, ser preditivo com níveis de confiança.

| Ferramenta | O que faz |
|---|---|
| `insight_forge(query)` | o LLM parte a pergunta em 3–5 sub-perguntas; para cada uma, BM25 sobre factos + publicações (sem repetir) |
| `panorama_search(query)` | visão ampla: contexto documental + linha temporal da simulação ordenada por ronda |
| `quick_search(query, limit)` | pesquisa BM25 directa |
| `interview_agents(topic, max_agents)` | escolhe agentes relevantes (BM25 sobre persona + publicações) **alternando posições** e entrevista-os em paralelo |
| `simulation_stats()` | as métricas quantitativas acima |

4. **Montagem:** título, síntese, índice, secções numeradas e **anexo metodológico** (motor, modelo, tempo simulado, plataformas,
   raciocínio do director, métricas, aviso de que são cenários e não certezas). Exporta `.md` e `.html` auto-contido (pronto a imprimir/PDF).
   O raciocínio (chamadas e resultados) fica visível na interface.

### Passo 5 — Interacção (`services/interact.py`)

- **Conversa com um agente:** prompt de sistema com persona, perfil, posição actual, a sua memória (últimas 10 publicações/comentários,
  com o que estavam a responder) e factos do grafo relevantes para a pergunta; histórico da conversa persistido.
- **Conversa com o ReportAgent:** relatório (até 14 000 caracteres) + evidência pesquisada para a pergunta.
- **Entrevista em grupo:** a mesma pergunta a vários agentes em paralelo; respostas agrupadas por posição.

## 5. Cliente LLM (`llm.py`) e robustez

- `POST {base_url}/chat/completions` com `urllib` (respeita `HTTPS_PROXY`; certificados do sistema + `certifi`).
- **Modo JSON automático:** envia `response_format: json_object`; se o fornecedor responder 400, desliga-o e repete (lembra-se).
- **Novas tentativas** com recuo exponencial para 429/5xx/timeouts; erros 401/403/404 explicados em português.
- **Extracção de JSON tolerante** (`extract_json`): remove `<think>…</think>` (modelos de raciocínio), blocos ```json, texto à volta,
  vírgulas finais, aspas tipográficas e fecha estruturas truncadas. Se mesmo assim falhar, pede de novo "apenas JSON".
- Registo de cada chamada (`llm_calls`): tokens, latência, sucesso — visível nas Definições.

## 6. Motor de demonstração (`mock_llm.py`)

Determinístico (semente por conteúdo). Extrai nomes próprios por heurística (sequências de palavras com maiúscula, siglas, marcas
em CamelCase; remove cargos como "Director-Geral da…"; ignora títulos e palavras soltas), classifica por pistas (governo, empresa,
media, associação, especialista…), gera personas e conteúdos por modelos de frase coerentes com a posição, faz deriva de opinião
(12% de probabilidade quando exposto a posições contrárias populares) e escreve o relatório **com os números reais** da simulação.
Serve para conhecer o fluxo, testar e validar a instalação — o texto não tem valor analítico.

## 7. Interface (`mirofish/static`)

- SPA em JavaScript puro (ES modules), servida pelo próprio programa; sem CDN (funciona offline).
- **Identidade visual "carta náutica":** papel azul-pálido `#EAF1F4`, tinta azul-marinho `#0D2B45`, o cardume (agentes) em azul-céu
  `#00A9E0`, o "olhar de Deus" (injecção de eventos) em ouro `#D08C00`. Cores de posição constantes em toda a aplicação:
  apoia `#2E9E6B`, contra `#D64545`, neutro `#6B7C8F`, observador `#7A5BB5`.
- Tipografia: **Atkinson Hyperlegible** (interface; desenhada para legibilidade, zero cortado) e **Source Serif 4** (relatório, lido como documento).
- Navegação por uma **régua de sondagem** vertical com os 5 passos (é uma sequência real, daí a numeração); passos bloqueados até haver dados.
- Página inicial com um cardume animado (boids que se ligam aos vizinhos — o enxame a formar um grafo); respeita "reduzir movimento".
- Grafo em canvas com layout de forças, zoom, arrastamento, pesquisa, painel de factos por entidade e opção de incluir a memória da simulação.
- Simulação ao vivo (sondagem a cada 2,5 s): relógio simulado, controlos, KPI, gráficos SVG (acções, sentimento, posições por ronda),
  feeds lado a lado, ranking de envolvimento e caixa de injecção de acontecimentos.
- Responsiva até telemóvel; foco visível; textos em `i18n.js` (pt-PT pré-AO90 e EN).

## 8. Empacotamento e distribuição

| Forma | Ficheiros |
|---|---|
| Executável único | `packaging/mirofish.spec` (PyInstaller, onefile, consola visível com o endereço; ~33 MB em Linux) |
| Com Python | `Iniciar-MiroFish.bat` (Windows, cria `.venv` na primeira vez), `iniciar.sh`, `iniciar.command` (macOS) |
| Pacote Python | `pyproject.toml` → comandos `mirofish` / `mirofish-standalone` |
| Contentor (opcional) | `Dockerfile` |
| CI | `.github/workflows/ci.yml` — testes em Ubuntu e Windows, Python 3.11 e 3.12 |
| Executáveis | `.github/workflows/release.yml` — Windows, macOS e Linux; corre os testes, constrói, **verifica o executável** (`--version` + `demo`) e, numa etiqueta `vX.Y.Z`, publica uma Release |

## 9. Testes (33, todos a passar)

- `test_textutil.py` — JSON robusto, segmentação, BM25, normalização, palavras-chave com acentos.
- `test_parsing.py` — Word, Excel, codificações (cp1252, BOM), HTML, formatos não suportados.
- `test_pipeline_demo.py` — pipeline completo; nomes de utilizador únicos; eventos aplicados; memória no grafo; **coerência
  contadores ↔ reacções**; relatório com secções e anexo; conversas; entrevistas; parar/prolongar/retomar/recomeçar.
- `test_llm_path.py` — cliente contra servidor OpenAI falso (cabeçalho de autorização, fallback sem modo JSON, recuperação de 500)
  e **pipeline completo por HTTP** com respostas embrulhadas em `<think>`/blocos de código, sinónimos de acções, ids inválidos,
  orçamento de rondas.
- `test_sources.py` (v1.1) — extracção de artigos sem lixo (menus, partilhas, rodapés, scripts), RSS/Atom, robots.txt,
  codificação cp1252, período e filtro por palavra, descoberta de feeds, Google Notícias, YouTube (paginação, comentários
  desactivados), Facebook (paginação, página não anonimizada), Instagram, X (erro 402 de créditos), Reddit, Telegram e a
  tarefa de recolha → documento → actualização incremental do grafo. Tudo contra um servidor local que imita os sites e as APIs.
- `test_parsing_extra.py` (v1.1) — EPUB (ordem da *spine*), .eml/.mbox (MIME, assunto codificado, anexos), .msg (fluxos OLE,
  data FILETIME), PowerPoint (ordem numérica dos diapositivos), ODT, CSV/Excel de redes sociais (anonimização, tabela comum intacta).
- `test_api.py` — API como a interface a usa (multipart, tarefas, grafo, simulação, feed, exportação ZIP, relatório md/html, chat,
  entrevistas, apagar), máscara da chave de API, erros legíveis.

Verificações adicionais feitas: percurso completo na interface com Chromium (sem erros de consola), capturas desktop/telemóvel
e PT/EN, executável Linux construído e testado (`--version`, `demo`, servidor e ficheiros estáticos).

## 10. Publicação no GitHub

- **Código:** <https://github.com/qzucule/MiroFish/tree/standalone> — ramo **`standalone`** do fork `qzucule/MiroFish`,
  com histórico próprio (não mistura com o código original; o ramo `main` do fork não foi alterado). O fork é **público**.
- **Executáveis:** <https://github.com/qzucule/MiroFish/releases/tag/v1.0.0> — Release `v1.0.0` com
  `MiroFish-Standalone-Windows.exe` (~15,6 MB), `MiroFish-Standalone-macOS` (~14,3 MB) e `MiroFish-Standalone-Linux` (~30 MB).
  Gerados pelo workflow *Executáveis*, que em cada sistema corre todos os testes, constrói o executável e **verifica-o**
  (`--version` e pipeline `demo` completo) antes de publicar. O workflow *Testes* corre em Ubuntu e Windows com Python 3.11 e 3.12.
- **Porquê um ramo no fork:** a integração GitHub da sessão não pode criar repositórios novos (`403 Resource not accessible by integration`)
  nem enviar etiquetas; o fork era o único repositório com permissão de escrita depois de instalada a GitHub App da Claude. A Release e a
  etiqueta `v1.0.0` são criadas pelo próprio workflow (a versão vem de `mirofish/__init__.py`), que corre a cada envio para o ramo `standalone`
  (alterações só em documentação não reconstroem os executáveis).
- **Nova versão:** alterar `__version__` em `mirofish/__init__.py` e enviar para `standalone` → nova Release `vX.Y.Z`.
- **Repositório dedicado (opcional):** criar no GitHub um repositório vazio `mirofish-standalone` e enviar o ramo:
  `git clone -b standalone https://github.com/qzucule/MiroFish mirofish-standalone && cd mirofish-standalone &&`
  `git push https://github.com/qzucule/mirofish-standalone.git standalone:main` (depois trocar `standalone` por `main` nos workflows).

## 11. Pressupostos a validar

1. **"Standalone" = um programa local sem serviços externos** (excepto o LLM, que pode ser local). Se a intenção era outra
   (ex.: alterar o próprio fork do original para correr offline), o caminho seria diferente.
2. **Repositório:** ficou no ramo `standalone` do fork existente; um repositório dedicado é opcional (ver §10).
3. **Visibilidade:** o fork `qzucule/MiroFish` é **público**, logo o código e os executáveis também. Nada de confidencial foi incluído
   (o exemplo é fictício). Para privado, use um repositório dedicado privado.
4. **Modelo por omissão nas Definições** — os nomes de modelos dos fornecedores mudam; confirmar o modelo disponível na sua conta.
5. **Escala:** pensado para dezenas a poucas centenas de agentes por simulação (custo linear nos agentes activos).

## 12. Próximos passos sugeridos

- Testar com o LLM que vai usar (ex.: Qwen-plus, GPT-4o-mini ou Ollama) num caso real, com relatórios internos como semente.
- Afinar os prompts de personas/acções para o contexto local (canais, linguagem, plataformas como WhatsApp/Facebook).
- Acrescentar uma terceira plataforma (estilo WhatsApp/grupos) se for relevante para a previsão.
- Exportação do relatório para Word/PowerPoint.

## 13. Versão 1.1 — Fontes web

### Pedido
«Como acrescentar fontes para fazer *web scraping* de jornais e redes sociais?» Escolhas do utilizador: jornais (ligações + RSS),
Google Notícias, redes sociais por API, importação de CSV de *social listening*, PDF, livros e e-mails; construir na aplicação;
chaves de YouTube, Facebook/Instagram e X; predefinições para Al Jazeera, CNN, Bloomberg, The New York Times, etc.

### Decisões
| Decisão | Porquê |
|---|---|
| Cada recolha = um documento Markdown do projecto, com `source_json` | Reaproveita todo o pipeline (segmentação, extracção, BM25, ReportAgent cita a fonte). A recolha fica auditável e removível. |
| **Actualização incremental do grafo** (só documentos sem blocos) | Recolhas repetidas não obrigam a reconstruir; o orçamento `max_chunks` passa a ser por execução (amostra uniforme, resto fica pendente). |
| RSS primeiro, texto completo depois | O RSS é estável e legal; abrir cada notícia dá o texto integral. Se o artigo extraído for mais curto que o resumo, fica o resumo. |
| Extractor próprio (sem BeautifulSoup/trafilatura) | Mantém o executável pequeno. Ordem: JSON-LD `articleBody` → contentor com maior densidade de parágrafos (penaliza menus, partilhas, rodapés, ligações) → metadados. Detecta *paywall*. |
| Redes sociais só por **API oficial** | Raspar Facebook/Instagram/X viola os termos e parte a cada mudança. YouTube (chave gratuita), Graph API v26.0 (token de página), X API v2 (paga por utilização). Reddit JSON público e Telegram `t.me/s/` são públicos. |
| Anonimização por omissão | Particulares → «Utilizador N» (consistente dentro da recolha). Ficam identificados a própria página, contas verificadas e contas com ≥10 000 seguidores (figuras públicas/meios). Desligável nas Definições. |
| `robots.txt` e pausas por domínio | Boa cidadania e menor risco de bloqueio. O Google Notícias é lido pelo feed RSS público (não sujeito ao robots da pesquisa). |
| Chaves só em `settings.json` local, mascaradas («••••1234») | O valor mascarado nunca substitui a chave guardada; a API e a interface só mostram os 4 últimos caracteres. |
| Novos formatos | EPUB (livros), .eml/.mbox/.msg (e-mails do Gmail/Thunderbird/Outlook), PowerPoint, ODT; CSV/Excel com colunas de texto + data/autor/rede/métricas convertidos em lista de publicações. |

### Lógica
- `web.py`: `Fetcher` (urllib, gzip, detecção de codificação por cabeçalho/meta/BOM com recurso a cp1252, 3 tentativas, limite 6 MB,
  cache de `robots.txt`), `extract_article`, `parse_feed` (RSS 2.0/Atom/RDF, repara `&` soltos), `discover_feed`.
- `services/sources.py`: colectores `rss`, `urls`, `google_news`, `youtube`, `facebook`, `instagram`, `x`, `reddit`, `telegram`;
  `run_collection` (tarefa em segundo plano com progresso) e `preview` (amostra sem gravar). Erros parciais ficam no documento.
- API: `GET /api/sources/meta`, `POST /api/sources/preview`, `POST /api/projects/<id>/sources/collect`.
- Interface: botão **Recolher da web** no passo 1, separadores por fonte, predefinições por região, aviso de chave em falta;
  secção **Fontes e redes sociais** nas Definições.

### Pressupostos a validar
1. Alguns feeds das predefinições podem mudar de endereço; a verificação no computador do utilizador indica quais responderam.
2. A API do X é paga; sem créditos a recolha falha com mensagem clara.
3. Facebook/Instagram só dão acesso a páginas que o utilizador administra (limite da Meta, não do programa).
4. Conteúdo recolhido para análise interna — não republicar textos integrais.
