# Avisos e créditos

## Projecto original

O conceito, o fluxo de cinco passos (grafo → ambiente → simulação → relatório → interacção) e os nomes das
ferramentas do ReportAgent (`insight_forge`, `panorama_search`, `quick_search`, `interview_agents`) vêm do
**MiroFish** — <https://github.com/666ghj/MiroFish> — de 666ghj, com apoio do Shanda Group, publicado sob AGPL-3.0.

O MiroFish Standalone é uma reimplementação independente desse fluxo, escrita de raiz em Python e JavaScript
sem código do original, e distribuída sob a mesma licença (AGPL-3.0) por respeito à obra original.
Não é afiliado nem aprovado pelos autores do MiroFish.

O MiroFish original usa o [OASIS](https://github.com/camel-ai/oasis) (camel-ai) para a simulação social e o
[Zep Cloud](https://www.getzep.com/) para a memória; esta versão substitui ambos por componentes locais.

## Tipos de letra incluídos (SIL Open Font License 1.1)

- **Atkinson Hyperlegible** — Braille Institute of America. Licença: `mirofish/static/fonts/OFL-atkinson-hyperlegible.txt`
- **Source Serif 4** — Adobe. Licença: `mirofish/static/fonts/OFL-source-serif-4.txt`

Distribuídos a partir dos pacotes `@fontsource/*` (npm).

## Dependências de execução

Flask (BSD-3), Waitress (ZPL 2.1), pypdf (BSD-3), openpyxl (MIT), certifi (MPL-2.0), olefile (BSD-2).

## Fontes web

Os nomes de jornais e redes sociais nas predefinições identificam fontes públicas; o programa não tem ligação a nenhuma delas.
Os conteúdos recolhidos pertencem aos respectivos autores e devem ser usados para análise interna, respeitando os termos de cada serviço.

## Exemplo incluído

`mirofish/static/examples/cenario-exemplo.md` é um cenário **inteiramente fictício**. Empresas, pessoas e
instituições nele referidas (SatVision Moçambique, StarTV África, Autoridade Reguladora das Comunicações, etc.) são inventadas.
