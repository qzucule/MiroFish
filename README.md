<div align="center">

<img src="packaging/icon.png" width="96" alt="MiroFish Standalone">

# MiroFish Standalone

**Motor de inteligência de enxame auto-contido: ensaie o futuro antes de decidir.**

Carregue documentos, faça uma pergunta de previsão e deixe um enxame de agentes simular as reacções num mundo social paralelo.
No fim recebe um relatório de previsão e pode entrevistar qualquer agente.

Um único programa · grafo de conhecimento local · qualquer LLM compatível com OpenAI ou Ollama 100% offline · interface em português europeu e inglês

</div>

---

## O que é

O **MiroFish Standalone** é uma reimplementação auto-contida do fluxo do [MiroFish](https://github.com/666ghj/MiroFish)
(666ghj/MiroFish, AGPL-3.0). Mantém os cinco passos do original:

1. **Grafo** — o LLM desenha uma ontologia (tipos de actores e relações) e extrai entidades e factos dos documentos (GraphRAG local).
2. **Ambiente** — cada actor do grafo torna-se um agente com persona, memória, posição e ritmo próprios; junta-se uma multidão de cidadãos fictícios; um "director" define tempo, eventos e plataformas.
3. **Simulação** — duas plataformas em paralelo (microblog estilo X e fórum estilo Reddit): os agentes lêem um feed personalizado, publicam, comentam, gostam, partilham, seguem e mudam de opinião. Pode **injectar acontecimentos** a meio ("visão de Deus").
4. **Relatório** — o ReportAgent planeia o índice e escreve cada secção num ciclo ReAct com ferramentas (`insight_forge`, `panorama_search`, `quick_search`, `interview_agents`, `simulation_stats`).
5. **Interacção** — converse com qualquer agente (que se lembra do que publicou e leu) ou com o ReportAgent; faça entrevistas em grupo.

### Diferenças em relação ao original

| | MiroFish original | MiroFish Standalone |
|---|---|---|
| Memória / grafo | Zep Cloud (serviço externo, chave própria) | SQLite local + pesquisa BM25 |
| Simulação | OASIS / camel-ai (arrasta PyTorch, vários GB) | Motor próprio dual-plataforma, puro Python |
| Interface | Vue + Node.js, dois servidores | Página web servida pelo próprio programa |
| Instalação | Node 18+, Python 3.11–3.12, uv, `.env` com 2 chaves | Executável único **ou** `Iniciar-MiroFish.bat` |
| LLM | Qualquer API OpenAI (recomendado Qwen) | Igual + presets (OpenAI, Claude, Gemini, DeepSeek, Qwen, OpenRouter) + **Ollama/LM Studio offline** |
| Sem chave de API | Não funciona | **Modo demonstração** corre o fluxo completo offline |
| Idioma | Chinês / inglês | **Português europeu (pré-AO90)** / inglês; conteúdo gerado em pt-PT, pt-BR, en, es, fr |
| Documentos | PDF, MD, TXT | PDF, Word, Excel, PowerPoint, ODT, EPUB, e-mails (.eml, .msg, .mbox), CSV, MD, TXT, HTML, JSON |
| Fontes web | — | Jornais (RSS e ligações), Google Notícias, YouTube, Facebook, Instagram, X, Reddit, Telegram, CSV de *social listening* |

## Instalação

### Opção A — executável (sem instalar nada)

Descarregue da página **[Releases](https://github.com/qzucule/MiroFish/releases/latest)** o ficheiro do seu sistema e execute-o:

- **Windows**: `MiroFish-Standalone-Windows.exe` (se o SmartScreen avisar: *Mais informações → Executar mesmo assim*)
- **macOS**: `MiroFish-Standalone-macOS` → `chmod +x` e abrir com botão direito → *Abrir* (binário não assinado)
- **Linux**: `chmod +x MiroFish-Standalone-Linux && ./MiroFish-Standalone-Linux`

A aplicação abre sozinha no browser em `http://127.0.0.1:5001`. Fechar a janela da consola termina o programa.

> Os executáveis são gerados e verificados automaticamente pelo GitHub Actions (`.github/workflows/release.yml`) a cada envio para o ramo
> `standalone`; a versão da Release vem de `mirofish/__init__.py`.

### Opção B — com Python 3.10+

- **Windows**: duplo clique em `Iniciar-MiroFish.bat`
- **macOS**: duplo clique em `iniciar.command`
- **Linux**: `./iniciar.sh`

Na primeira execução cria um ambiente virtual `.venv` e instala as 6 dependências (Flask, Waitress, pypdf, openpyxl, certifi, olefile).

### Opção C — manual

```bash
pip install -r requirements.txt
python -m mirofish            # abre a interface
# ou: pip install .  →  comando "mirofish"
```

Docker (opcional): `docker build -t mirofish-standalone . && docker run -p 5001:5001 -v mirofish:/data mirofish-standalone`

## Primeiros passos

1. Abra a aplicação. Arranca em **modo demonstração** (motor determinístico, sem LLM) — ideal para conhecer o fluxo.
2. Clique em **Usar o exemplo incluído** (cenário fictício de aumento de preços de TV por satélite) e depois em **Criar e construir o grafo**.
3. Siga a régua da esquerda: Grafo → Ambiente → Simulação → Relatório → Interacção.
4. Quando quiser resultados reais, abra **Definições**, escolha o fornecedor, cole a chave e clique **Testar ligação**.

## Configurar o modelo de linguagem

| Fornecedor | URL base | Modelo sugerido | Chave |
|---|---|---|---|
| Ollama (local) | `http://localhost:11434/v1` | `qwen2.5:7b` (ou maior) | não |
| LM Studio (local) | `http://localhost:1234/v1` | o modelo carregado | não |
| OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` | sim |
| Anthropic Claude | `https://api.anthropic.com/v1/` | `claude-haiku-5-5` | sim |
| Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai/` | `gemini-2.5-flash` | sim |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` | sim |
| Qwen (DashScope) | `https://dashscope-intl.aliyuncs.com/compatible-mode/v1` | `qwen-plus` | sim |
| OpenRouter | `https://openrouter.ai/api/v1` | qualquer | sim |

Os nomes de modelos mudam com frequência — confirme no seu fornecedor. A chave fica apenas em `~/MiroFishStandalone/settings.json`.
Também pode usar variáveis de ambiente compatíveis com o original (`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL_NAME`) — ver `.env.example`.

**100% offline**: instale o [Ollama](https://ollama.com), execute `ollama pull qwen2.5:7b`, escolha *Ollama* nas Definições e reduza
*Pedidos em paralelo* para 1–2. Modelos pequenos produzem JSON menos fiável; o programa repara e repete automaticamente, mas modelos ≥7B dão melhores resultados.

### Custo e escala

Cada ronda faz ≈ (agentes activos ÷ *agentes por pedido*) chamadas por plataforma. Com os valores por omissão
(24 actores + 8 cidadãos, 12 rondas, 3 agentes por pedido, 2 plataformas) uma simulação completa faz ordem de 100–250 chamadas,
mais ~40 para o grafo e ~25 para o relatório. Comece com poucas rondas (o original recomenda < 40) e aumente.
A página **Definições → Utilização do modelo** mostra chamadas e tokens gastos.

## Recolher fontes da web (v1.1)

No passo 1 (**Grafo**), o botão **Recolher da web** abre um painel com nove fontes. Cada recolha vira um documento do projecto
(com fonte, data, autor e métricas) e o botão **Actualizar o grafo** extrai só os documentos novos — não reconstrói tudo.
Use **Testar (sem gravar)** para ver uma amostra antes de juntar ao projecto.

| Fonte | Como funciona | Precisa de chave? |
|---|---|---|
| Jornais (RSS) | Feeds de O País, Carta de Moçambique, @Verdade, Domingo, Notícias, Folha de Maputo, Club of Mozambique, Zitamar, Al Jazeera, CNN, BBC, The New York Times, Bloomberg e The Guardian, ou qualquer outro feed. Filtra por período e palavra; abre cada notícia para ler o texto completo. | Não |
| Páginas web | Ligações de notícias ou páginas; extrai o texto principal (JSON-LD, metadados, densidade de parágrafos), descobre o feed RSS de páginas de arquivo. | Não |
| Google Notícias | Pesquisa por edição (Moçambique, Portugal, Brasil, África do Sul, Reino Unido, EUA) e período. Guarda títulos, fontes e datas. | Não |
| YouTube | YouTube Data API v3: vídeos por pesquisa ou ligação, estatísticas e comentários. | Chave gratuita |
| Facebook | Graph API: publicações da página que gere, reacções, partilhas e comentários. | Token de página |
| Instagram | Graph API: publicações e comentários da conta profissional ligada à página. | Token de página |
| X/Twitter | API v2, pesquisa recente (últimos 7 dias). Paga por utilização: sem créditos a API responde 402. | Bearer Token |
| Reddit | Pesquisa pública e comentários. | Não |
| Telegram | Pré-visualização pública de canais (`t.me/s/canal`). | Não |

**Chaves:** **Definições → Fontes e redes sociais**. Ficam só em `~/MiroFishStandalone/settings.json`, aparecem mascaradas na
interface e nunca saem do computador, excepto para a própria API.

- *YouTube:* Google Cloud Console → APIs e serviços → activar «YouTube Data API v3» → Credenciais → Chave de API.
- *Facebook/Instagram:* Meta for Developers → criar app → Graph API Explorer → token **de página** com `pages_read_engagement`
  e `pages_read_user_content` (e `instagram_basic` para o Instagram). Só funciona com páginas que administra.
- *X:* console.x.com → app → Bearer Token, com créditos carregados.

**Boas práticas incluídas:** respeita o `robots.txt`, faz pausas por domínio, identifica-se com um *user agent* próprio,
anonimiza autores particulares («Utilizador 1, 2…») — páginas oficiais, contas verificadas e contas com ≥10 000 seguidores
ficam identificadas. As redes sociais são lidas **só pelas APIs oficiais**, não por raspagem (que viola os termos de serviço).
Artigos de acesso pago ficam com o resumo. Use o material recolhido para análise interna e respeite os direitos de autor.

**Ficheiros de *social listening*:** um CSV/Excel exportado (Meta Business Suite, Brandwatch, Talkwalker…) com colunas como
data, rede, autor, texto, gostos, comentários e partilhas é convertido automaticamente numa lista de publicações anonimizada.

## Linha de comandos

```bash
mirofish serve --port 5001 [--no-browser] [--host 0.0.0.0]
mirofish run --file relatorio.pdf --file dados.xlsx --requirement "Como vai reagir o mercado a…?" --rounds 10 --out ./saida
mirofish demo                      # pipeline completo offline com o exemplo
mirofish --home D:\MiroFishDados   # pasta de dados alternativa (ou MIROFISH_HOME)
```

## Onde ficam os dados

Tudo em `~/MiroFishStandalone` (Windows: `C:\Users\<nome>\MiroFishStandalone`): `mirofish.db` (SQLite com projectos, grafo,
simulações, relatórios, conversas), `settings.json` e `exports/`. Para fazer cópia de segurança, copie a pasta.
Cada simulação pode ser exportada em ZIP (JSON + relatório) pela API `/api/simulations/<id>/export`.

## Arquitectura

```
navegador ──HTTP──► Flask/Waitress (mirofish/server.py) ──► serviços
                                                            ├─ projects.py     documentos-semente (PDF, Word, Excel…)
                                                            ├─ graph.py        ontologia → extracção paralela → fusão → BM25
                                                            ├─ environment.py  personas, multidão, rede inicial, director
                                                            ├─ simulation.py   motor dual-plataforma, feed, memória temporal
                                                            ├─ report.py       ReportAgent ReAct + exportação HTML
                                                            └─ interact.py     conversas e entrevistas
llm.py  ── cliente OpenAI-compatível (JSON robusto, novas tentativas, fallback sem response_format)
mock_llm.py ── motor de demonstração determinístico
db.py   ── SQLite (WAL), uma base de dados para tudo
```

Documentação técnica completa — decisões, lógica de cada passo, prompts e limitações: [`docs/DECISOES-E-ARQUITECTURA.md`](docs/DECISOES-E-ARQUITECTURA.md).

## Desenvolvimento

```bash
pip install -r requirements.txt pytest
pytest -q                                   # inclui pipeline completo contra um servidor OpenAI falso
pip install pyinstaller && pyinstaller packaging/mirofish.spec --noconfirm   # executável em dist/
```

## Limitações (honestas)

- As previsões são **cenários plausíveis** produzidos por agentes LLM a partir do material fornecido — não certezas. Confronte-as com dados reais.
- A escala é de dezenas a poucas centenas de agentes (o custo cresce com cada agente activo), não os milhares do discurso do original.
- O modo demonstração usa modelos de frase: a estrutura e os números são reais, o texto não. Serve para conhecer o fluxo.
- Executáveis não assinados (avisos do SmartScreen/Gatekeeper na primeira execução).
- Sites que geram as notícias só com JavaScript, ou que bloqueiam robôs, podem devolver pouco texto; nesses casos use o feed RSS ou o Google Notícias.

## Licença e créditos

AGPL-3.0 (ver `LICENSE`), em linha com o projecto original. Conceito, fluxo e nomes das ferramentas do ReportAgent: [MiroFish](https://github.com/666ghj/MiroFish)
de 666ghj / Shanda Group. Este projecto não copia código do original; reimplementa o fluxo de raiz. Ver `NOTICE.md`.

---

## English summary

**MiroFish Standalone** is a self-contained re-implementation of the [MiroFish](https://github.com/666ghj/MiroFish) swarm-intelligence
prediction workflow: knowledge graph → agent environment → dual-platform social simulation (X-style + Reddit-style) with god's-eye
event injection → ReAct ReportAgent → chat/interviews with any agent. It replaces Zep Cloud with a local SQLite graph, OASIS/PyTorch
with a built-in pure-Python engine, and the Node/Vue frontend with a page served by the app itself. Run the single executable
(Releases) or `python -m mirofish`; it starts in an offline **demo mode**, and works with any OpenAI-compatible LLM or fully offline
with Ollama. Version 1.1 adds web sources: newspaper RSS feeds and links (Mozambican and international presets), Google News,
YouTube, Facebook/Instagram and X through their official APIs (keys stored locally), Reddit, Telegram, social-listening CSV,
EPUB, PowerPoint, ODT and e-mail files (.eml, .msg, .mbox), with incremental graph updates. Interface in European Portuguese and English. AGPL-3.0.
