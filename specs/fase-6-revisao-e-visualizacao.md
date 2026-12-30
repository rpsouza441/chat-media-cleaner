# Fase 6 — Abrir a foto certa, decidir o destino e reduzir a revisão

Plano de implementação para o Antigravity. Manter o OCR opcional desligado, o perfil Limpar mensagens e o [guia visual](../DESIGN.md). Testar sem mover originais. Os números abaixo são uma referência de diagnóstico, nunca valores fixos na interface.

## 1. Prioridade máxima — foto e ação sempre correspondem

Em `web_ui/app.js`, `openLightbox` troca o endereço do mesmo elemento de imagem e atualiza legenda e ações imediatamente. O navegador pode manter os pixels anteriores durante a carga. Em `app_web.py`, a rota de original relê a sessão JSON e `_send_file` lê o arquivo inteiro antes de responder. O log contém nove WinError 10053 na escrita da resposta de original, após a leitura. A causa da latência permanece em aberto.

- Ao primeiro clique, abrir a ampliação, retirar a imagem anterior e mostrar a miniatura local do item com “Carregando original…”. Sem miniatura, mostrar um espaço reservado. Nunca combinar a imagem anterior com o nome ou os botões atuais.
- Identificar cada pedido por sessão, ID e sequência crescente. Cancelar a busca anterior ao trocar ou fechar. Carregar e decodificar fora da tela. Antes de exibir a imagem ou atualizar erro, legenda e controles, validar a sequência mesmo em A → B → A. Liberar URLs temporárias. Navegação e fechar ficam disponíveis. Habilitar classificação somente quando a imagem exibida corresponder ao item e o original estiver pronto.
- Em falha, manter a miniatura identificada e oferecer “Tentar novamente”. Ignorar cancelamento intencional. Uma edição assíncrona não pode reabrir uma janela fechada nem trocar a foto depois que o usuário navegou.
- No servidor, medir separadamente consulta à sessão, abertura/leitura e envio. No navegador medir tempo até miniatura e original decodificado. Comparar local e montagem rclone em primeira abertura e repetição, sem registrar caminhos pessoais. Não atribuir o atraso ao rclone sem medir.
- Enviar originais em blocos com tamanho conhecido, interromper ao desconectar e fechar recursos. Tratar desconexões de cliente apenas no envio, incluindo conexão abortada, redefinida e canal fechado. Contabilizar sem traceback repetitivo. Preservar erros de leitura, permissões e falhas de armazenamento. Evitar reler o JSON completo a cada foto usando índice por sessão com invalidação. Não baixar a galeria antecipadamente.
- Testar com respostas atrasadas e fora de ordem, falha, repetição, fechamento e navegação rápida por teclado. Um clique basta, nenhuma imagem ou ação obsoleta aparece e cancelar uma transferência não prejudica a próxima.

## 2. Seleção e destino

Em `web_ui/app.js`, `toggleSelect` só muda a seleção de edição. `computePlanStats` considera todos os itens classificados e o mapeamento. Hoje o usuário pode selecionar 70 fotos e ainda ter 720 no plano.

- No perfil padrão, cada cartão informa a consequência atual com texto “Fica na origem” ou “Vai para Mensagens”. Em Revisar, oferecer “Manter como foto” e “Incluir na movimentação”. Em Mensagens, “Retirar da movimentação”. Oferecer as mesmas decisões na ampliação. No perfil personalizado ou cópia, refletir o destino e a ação reais.
- Manter clique simples na imagem para ampliar. Tornar toda a faixa superior do cartão, inclusive área vazia e tamanho, um único rótulo clicável com altura mínima de 44 px. Permitir selecionar também pelo espaço de informações abaixo da imagem. Não interceptar botões, não alternar duas vezes. Preservar foco, teclado e rolagem. Atualizar só o cartão e a barra ao marcar.
- Com seleção ativa, exibir “70 selecionadas. Escolha o que fazer.” e ações “Manter 70 na origem”, “Incluir 70 na movimentação” e “Cancelar seleção”. Deixar documento e revisão em ações adicionais. Mostrar as ocultas por filtros. Não executar o plano enquanto houver seleção sem decisão. Não perder a seleção se salvar falhar.
- Separar da barra de edição o resumo global “720 imagens serão movidas após confirmação”. Explicar que nenhuma será apagada pelo painel. Após ação, atualizar aba e totais, mostrar resultado e permitir desfazer. Manter explícito que mover retira o arquivo da origem. Em modo cópia usar o verbo copiar.
- Aceite com 70 selecionadas em Revisar e 720 mensagens no perfil padrão. Só selecionar mantém 720. Manter como foto conserva 720 e reduz Revisar em 70. Incluir as 70 eleva o plano para 790. Desfazer recupera o estado anterior. Confirmar exige conferir o total e destino reais.

## 3. Reduzir dúvidas sem ampliar a limpeza

Reclassificação local dos sinais salvos, sem OCR e com limites padrão, reproduziu 2.042 imagens, 720 mensagens, 341 em revisão e 981 mantidas. Entre as dúvidas há 72 palpites de planta, 27 de cena real e 69 conflitos documento/mensagem. O melhor rótulo isolado não garante que a soma da classe foto atingiu o corte de 0,60. Roupas não possuem rótulo próprio.

1. Simular uma regra apenas para incerteza visual, sem mudar o corte global. Se o resultado automático for Revisar por `clip_incerto:foto_*`, houver EXIF de câmera, ausência de indício de captura e `p_photo >= 0.50`, sugerir Fotos_Outros. Preservar a precedência de correções manuais, documentos, conflitos e sinais de mensagem. Não promover qualquer dúvida a mensagem.
2. Na sessão de referência, o filtro inicial encontrou 96 candidatas a preservação, incluindo 66 plantas e 15 cenas reais. Projeção de 245 em revisão e 1.077 mantidas, com 720 mensagens inalteradas. Conferir amostra rotulada antes de ativar. Validar os IDs das mensagens, não apenas o total. Versionar a regra e mostrar diferenças antes de aplicar em sessão antiga.
3. Avaliar à parte fotos de roupas em cabides, enxovais, interiores e objetos. Testar um classificador secundário só nas dúvidas restantes, com exemplos negativos de catálogo, anúncio e cartão floral. Não modificar a distribuição original de scores sem comparação. Capturas contendo fotos pessoais não são descartáveis pelo nome. Manter conflitos documentais em revisão.
4. Para dúvidas restantes, agrupar por motivo e permitir preservar um grupo após prévia. Exibir “Parece uma foto de planta, mas a confiança foi baixa” em vez de truncar o sentido do motivo.

## Entrega e validação

Apresentar testes automatizados e demonstração com mídias fictícias de carga lenta, seleção em lote e desfazer. Relatar tempos medidos e o que não pôde ser comparado. Mostrar transições por categoria e erros confirmados em amostra rotulada. Não publicar fotos ou dados pessoais. Sem commit ou push nesta etapa.
