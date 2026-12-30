# Fase 5 — Plano de implementação para o Antigravity

**Entrega pedida:** redesenhar o painel de fotos e tornar o OCR opcional de ponta a ponta. Este plano complementa a [Fase 4](refinamento-fotos-whatsapp.md) e substitui seu padrão de ativação do OCR. Aplicar o [DESIGN.md do projeto](../DESIGN.md) desde o início. A referência Linear do catálogo VoltAgent já foi escolhida e adaptada. Não aguardar escolha de tema, instalação de skill ou outro arquivo de design.

## 1. Registrar o ponto de partida

- Preservar alterações locais. Ler `web_ui/index.html`, `app_web.py`, `triagem.py`, `ocr_signals.py`, scripts de inicialização e testes. Registrar o resultado da suíte atual e capturar início e revisão com dados fictícios para comparação visual.
- Manter HTML, CSS e JavaScript atuais como base. Separar arquivos se facilitar a manutenção, garantindo que o servidor local os entregue. Não adicionar dependência de CDN, serviço externo, framework novo ou processo de build para o usuário.
- Manter CLIP dupla vista, proteção de rostos, documentos e casos incertos, correções manuais, perfis, registro e desfazer. Fora do escopo vídeos, contas, reconhecimento de pessoas e exclusão definitiva.

## 2. Entregar análise rápida por padrão

**Na tela principal**, antes de analisar, exibir uma caixa desmarcada “Ler texto nas imagens (OCR)” com a ajuda “Ajuda a encontrar mensagens sobre paisagens. A análise pode demorar mais.” Deixar os limites técnicos recolhidos. A opção vale para a próxima análise. Iniciar cada nova abertura do painel com OCR desligado, inclusive com configuração antiga gravada como ligada. Não alterar o histórico de sessões.

| Área | Trabalho obrigatório |
|---|---|
| `web_ui/index.html` | Remover `checked` de `useOcrCheck` e o padrão ligado em `cfg.use_ocr !== false`. Enviar booleano explícito ao analisar. Remover OCR permanente do subtítulo. Distinguir modo da sessão aberta da opção de próxima análise. |
| `app_web.py` | Alinhar `DEFAULT_CONFIG`, leitura de configuração, `ensure_models`, `start_analysis` e `/api/analyze`. Campo ausente significa desligado. Aceitar apenas booleanos válidos. Ignorar preferência antiga sem perder as outras. Não inicializar, importar ou executar o motor opcional no modo rápido. Não reutilizar OCR da análise anterior quando desligado. |
| `triagem.py` | Adicionar `--ocr` como adesão explícita. Preservar `--sem-ocr` para compatibilidade, rejeitando flags conflitantes. Sem flag, executar sem OCR. Manter os mesmos critérios de decisão na CLI e no painel. |
| Instalação | Separar dependências exclusivas de OCR das básicas nos dois sistemas. Retirar RapidOCR das verificações e instalações automáticas de `iniciar.cmd` e `iniciar.sh`. Conferir imports transitivos antes de remover pacotes. Fornecer procedimento opcional testável, preservando DirectML no Windows e ONNX Runtime no Linux. Atualizar README. |
| Feedback | Exibir “Análise rápida”, “Com leitura de texto” ou “OCR indisponível”, conforme o que de fato ocorreu. Se solicitado e ausente, orientar a instalação e oferecer continuar sem OCR ou cancelar. Na CLI, erro claro com instrução. Não instalar pacotes silenciosamente. |

**Critério de aceite** — uma instalação limpa sem RapidOCR abre o painel e analisa imagens sem baixar ou carregar o OCR. A opção habilitada usa a seleção de imagens já existente. Reabrir uma análise antiga com OCR mantém seus sinais e correções. Marcar ou desmarcar a opção não recalcula retroativamente resultados existentes. Diferenciar OCR desligado, indisponível e dispensado para uma imagem protegida.

## 3. Redesenhar o fluxo completo

1. Implementar os tokens, tipografia e composição do guia local. Substituir a sequência longa de painéis por etapas claras de início, análise, revisão e confirmação. Conservar o navegador de pastas, amostra, sessões e modo personalizado.
2. Priorizar a galeria na revisão. Aplicar a grade de imagens inteiras, agrupamento com contadores, filtros, motivos em português, seleção em lote, ação rápida de manter e ampliação acessível. Preservar posição, seleção e ajustes manuais ao mudar filtros e carregar mais.
3. Exibir separadamente o total selecionado para edição e o total a mover ou copiar. Trocar a confirmação genérica por um resumo acessível. Calcular o resumo com a mesma lista da execução. Bloquear confirmação durante recálculo e ignorar respostas antigas de ajustes rápidos. Qualquer mudança posterior invalida a prévia.
4. No perfil Limpar mensagens, manter dúvidas e protegidas na origem. Impedir no servidor a execução de itens com erro ou identidade incompleta. Revalidar categorias com os parâmetros e ajustes manuais confirmados. Preservar a parada entre arquivos, o histórico e a restauração.
5. Cobrir estados de pasta vazia, nenhum candidato, sessão parcial, OCR ausente, erro de leitura, destino inválido, cancelamento e conclusão parcial. Não ocultar falhas sob mensagem de sucesso.

## 4. Validar antes de concluir

- Automatizar casos de API sem campo OCR, configuração legada ligada, CLI com e sem flag, dependência ausente e duas análises seguidas com OCR ligado e depois desligado. Usar um teste que falhe se o modelo OCR for inicializado no modo rápido.
- Rodar a suíte existente e registrar comando e resultado. Exercitar o painel real com arquivos fictícios em diretório temporário. Validar fluxo só por teclado, ampliação com setas e Esc, edição em lote, desfazer, filtros, revisão e confirmação. Confirmar que selecionar uma foto para edição não induz o usuário a mover outras sem ver o total.
- Capturar antes e depois em desktop (1440 × 900) e janela estreita (390 × 844). Verificar contraste, foco, textos longos e ausência de sobreposição. Demonstrar início, revisão com seleção, ampliação e confirmação. Usar apenas mídias fictícias nas evidências.
- Medir a mesma versão com OCR desligado e ligado, na mesma máquina, mesma amostra autorizada e CLIP dupla vista idêntico. Só leitura, sem mover originais. Separar carregamento inicial, tempo total, imagens por segundo, quantidade submetida ao OCR e mudanças de categoria nos dois sentidos. Alternar ordem e usar mediana de três rodadas por modo quando viável. Registrar limitações.
- O comparativo anterior de 43 s e 122 s mudou também o CLIP e outras regras. Não atribuir toda a diferença ao OCR. Conferir cartões recuperados, mensagens perdidas e fotos pessoais afetadas apenas com rótulos validados. Sem rótulos, reportar divergências e deixar precisão em aberto.

## Entrega

Apresentar arquivos alterados, instruções de instalação opcional, testes, comparativo de desempenho e capturas antes/depois. Indicar o que não pôde ser validado. A entrega visual exige mudanças observáveis na navegação e na galeria além da paleta. Não publicar, fazer push ou incluir imagens pessoais, caches e relatórios privados no Git.
