# Chat Media Cleaner · Guia visual para o painel

Referência escolhida no [catálogo VoltAgent](https://github.com/VoltAgent/awesome-design-md) — [Linear DESIGN.md](https://getdesign.md/linear.app/design-md). Adaptação própria para revisão de fotos em português. Usar este arquivo como guia local mesmo sem acesso à internet. O plano de implementação está em [Fase 5](specs/fase-5-ux-ocr-opcional.md).

## Direção

Uma galeria de trabalho escura e compacta. As fotos ocupam o maior espaço. O usuário deve saber qual pasta está analisando, quais imagens vão sair dela e como impedir uma movimentação. Usar uma ação principal por etapa. Evitar banners, cartões de métricas grandes, gradientes decorativos e nomes de modelos no cabeçalho.

| Função | Valor inicial |
|---|---|
| Fundo, painel, superfície elevada | `#101114`, `#18191E`, `#22242B` |
| Texto principal e secundário | `#F7F8FA`, `#B7BAC6` |
| Divisor decorativo, contorno de controle | `#343640`, `#767B8C` |
| Ação principal, texto do botão | `#535FC7`, `#FFFFFF` |
| Seleção e foco | `#AFB8FF` com borda e marca de seleção |
| Mantida, revisar, falha | `#82D8B2`, `#FFD18C`, `#FF999F` com rótulo ou ícone |

Fonte local do sistema, corpo 15 px, metadados 13 px, título 22 px, números tabulares. Espaçamentos de 4, 8, 12, 16 e 24 px. Cantos de 8 px. Controles de pelo menos 40 px de altura, 44 px no toque. Foco externo de 2 px. Verificar contraste nos estados normal, selecionado, desabilitado e em foco.

## Composição

**Início** — coluna central de até 760 px. Nome do aplicativo discreto, título “Analisar fotos”, seletor da pasta, opção de amostra ou pasta inteira, OCR desmarcado e botão “Analisar fotos”. Configurações avançadas recolhidas. Sessões recentes abaixo, com data, pasta, quantidade e modo usado. Diferenciar retomar revisão de iniciar nova análise.

**Análise** — preservar a pasta e mostrar a fase atual, quantidade processada, total, tempo estimado e botão “Parar”. Mostrar “Parando após o arquivo atual” quando aplicável. Deixar resultados parciais identificados.

**Revisão em desktop** — exemplo ilustrativo, sem valores fixos na aplicação.

~~~text
Fotos / WhatsApp                       Análise rápida    Nova análise
─────────────────────────────────────────────────────────────────────
Mensagens 32  |  Revisar 17  |  Mantidas 71  |  Erros 0
Filtrar por motivo ▾   Ordenar ▾           Selecionar visíveis

┌───────────────┐ ┌───────────────┐ ┌───────────────┐ ┌───────────────┐
│ □             │ │ ✓             │ │ □             │ │ □             │
│ foto inteira  │ │ foto inteira  │ │ foto inteira  │ │ foto inteira  │
└───────────────┘ └───────────────┘ └───────────────┘ └───────────────┘
 Cartão           Conversa          Saudação          Meme

1 selecionada para editar    Manter na origem    Desfazer edição
31 para mover · 24 MB                           Conferir movimentação
~~~

- Grade fluida, miniaturas com largura mínima aproximada de 190 px em desktop. Usar `object-fit: contain` sobre fundo neutro para mostrar o texto das bordas. Sem texto sobre a imagem. Clique na foto amplia, clique na caixa seleciona. Oferecer “Manter” diretamente em cada candidato, inclusive por teclado.
- “Mantidas” agrupa rostos, outras fotos e documentos com subfiltros. “Revisar” permanece na origem por padrão. Se a aba inicial estiver vazia, explicar o resultado e oferecer abrir a revisão.
- Separar seleção para editar do plano efetivo. Ao selecionar visíveis, oferecer explicitamente todos os resultados do filtro. Informar seleções ocultas. O total a mover inclui todas as categorias mapeadas, mesmo fora da aba atual.
- Ampliação com foto inteira, nome, motivo, controles anterior/próxima e manter. Setas navegam, Esc fecha e devolve o foco. Ao retirar uma foto da lista, manter a posição e oferecer desfazer.
- Em largura estreita, usar duas colunas quando couberem, uma se necessário. Reorganizar filtros e barras de ações em linhas, sem cobrir a última foto. Evitar rolagem horizontal da página.

**Confirmação** — painel de resumo com origem, destino, ação, quantidades e volume. Ação explícita como “Mover 31 imagens”. Cancelar mantém a revisão. No resultado, separar movidas, copiadas, mantidas, pendentes e falhas. Exibir “Desfazer movimentação” apenas quando houver movimentação reversível. Não prometer espaço liberado em uma troca de pasta.
