# Fase 4 — Separar mensagens de WhatsApp de fotografias pessoais

**Especificação para o Antigravity · Implementação pendente**

## Objetivo e limites

Ao abrir o programa, selecionar uma pasta da galeria e analisar, o usuário deve conseguir retirar cartões, memes e capturas de mensagens com poucas decisões manuais. O caso prioritário é uma mensagem sobre uma paisagem que hoje passa por fotografia. Uma foto pessoal marcada para limpeza é o erro mais grave.

Uso pontual, processamento local, Windows e Debian, inclusive pastas montadas via rclone. Manter os formatos de imagem atuais. Sem exclusão permanente. Ficam para outra fase vídeos, identificação de pessoas, duplicados, serviços em segundo plano, acesso em rede e integrações nativas com provedores. Não adicionar fotos pessoais ao Git.

Esta fase complementa [a triagem](triagem-spec.md) e [o painel](web-dryrun-spec.md). Em caso de conflito, aplicar os critérios abaixo ao fluxo de limpeza. Entregar primeiro o motor e a execução segura, depois a experiência visual.

## 1. Motor de classificação

### 1.1 Diagnóstico e estratégia

- Em `clip_classifier.py`, o recorte central de 224 × 224 pode ocultar texto nas extremidades. A primeira etapa aceita a foto antes de considerar se existe mensagem sobreposta. Verificar essa hipótese com testes comparativos.
- Em `triagem.py`, preservar o tratamento atual de rostos confiáveis. Unificar a extração de sinais e as regras usadas por `classify`, `analyze_photo` e `classify_from_analysis`. Hoje zoom e medição de área usam cortes diferentes. Testar a mesma entrada na CLI e no painel.
- Em `web_ui/index.html`, remover a conversão automática de `Sem_Rosto` para `Prints_Mensagens`. Compartilhar a decisão com o servidor ou validar a equivalência das duas implementações com os mesmos dados de teste. O servidor valida o plano final.

### 1.2 Sinais novos

1. Corrigir orientação EXIF antes da análise. Manter a leitura central como referência. Para imagens sem rosto protegido, avaliar também uma versão inteira com proporção preservada e preenchimento neutro. Incluir paisagens, flores e praias com e sem mensagens nos exemplos comparativos do CLIP. Evitar favorecer uma classe apenas pelo aumento do número de frases.
2. Examinar texto sobreposto em toda a imagem, inclusive bordas, em resolução legível. Avaliar OCR local em português com detecção de regiões de texto. Incluir imagens classificadas como foto com alta confiança quando houver indício de texto ou divergência entre as duas vistas. Medir custo e documentar instalação em ambos os sistemas.
3. Normalizar caixa, acentos e pontuação para reconhecer saudações, frases motivacionais e correntes. Avaliar posição, tamanho e distribuição do texto, balões de conversa e elementos de interface. Uma palavra isolada, uma placa, uma data ou uma marca d’água não bastam para indicar descarte.
4. Usar EXIF de câmera como evidência de preservação. Nome de WhatsApp, formato vertical, falta de EXIF e ausência de rosto nunca bastam para limpeza. Não penalizar fotografias pessoais recomprimidas.
5. Guardar apenas sinais derivados, motivos e pontuações para recalcular decisões. Não persistir texto integral do OCR, dados de documentos ou coordenadas. Não transmitir imagens a APIs externas.

### 1.3 Ordem de decisão

| Condição | Resultado esperado |
|---|---|
| Falha de leitura ou arquivo alterado | Bloquear operação e informar motivo |
| Multiquadro, imagem muito pequena ou rosto minúsculo em conflito com mensagem | Revisar |
| Rosto confiável segundo as proteções atuais | Com_Rosto, manter na origem |
| CLIP ausente ou desligado, sem rosto protegido | Revisar, manter na origem |
| Indício forte de comprovante, receita, nota ou documento | Documentos, manter na origem |
| Dúvida entre documento e mensagem ou evidências pessoais conflitantes | Revisar |
| Mensagem reconhecida com composição de cartão, mesmo com fundo fotográfico | Prints_Mensagens |
| Captura de conversa ou meme com evidência visual forte, sem conflito documental | Prints_Mensagens |
| Fotografia provável sem evidência suficiente de mensagem | Fotos_Outros |
| Demais casos | Revisar |

Manter inicialmente os cortes atuais de rosto 0,65, revisão 0,40, CLIP 0,60 e documento 0,55. Exigir evidência positiva para mensagem. Como ponto de partida, na via de não-foto exigir também pontuação de mensagem de pelo menos 0,60 e superior à de documento. Se documento alcançar o corte, protegê-lo. Se documento ficar em 0,54 e mensagem em 0,46, enviar para revisão. Aplicar a comparação documental de segunda etapa somente quando pertinente a uma possível não-foto ou mensagem.

Para recuperar cartões que passam como foto, aceitar a combinação de saudação reconhecida e composição gráfica confirmada pela vista inteira ou pelas regiões de texto. Se houver só um sinal fraco, revisar. Se o OCR falhar, sinalizar a limitação e revisar casos dependentes dele. Calibrar com exemplos rotulados antes de ajustar os padrões. Tratar os scores como sinais do modelo, sem exibi-los como probabilidade de acerto.

### 1.4 Sessões e ajustes

- Versionar o esquema, modelos e regras. Salvar sinais das duas vistas, estado do OCR, motivos e identidade do arquivo. Manter ajustes manuais ao mover sliders ou reabrir a sessão. Uma correção manual vale apenas para o mesmo arquivo.
- Recalcular a partir dos sinais em memória, sem repetir inferência ou reler a pasta. Alterar a opção CLIP deve atualizar a prévia imediatamente. Se faltarem sinais, indicar necessidade de reanálise.
- Abrir sessões antigas para consulta. Exigir nova análise antes de movimentar itens sem identificação verificável. Não descartar silenciosamente decisões manuais.

## 2. Execução segura

Em `app_web.py`, `triagem.py` e no painel, criar o perfil **Limpar mensagens**. Por padrão só `Prints_Mensagens` recebe destino. Revisar, fotos e documentos ficam na origem. Preservar o modo de organização personalizado como escolha explícita. Não reaplicar silenciosamente um mapeamento antigo que mova tudo.

1. Análise somente leitura na galeria. Informar se a sessão é amostral, incompleta ou contém falhas. Mostrar quantidade e tamanho dos itens selecionados, mantidos e bloqueados. Diferenciar bytes movidos de espaço efetivamente liberado.
2. Receber IDs da sessão e decisões, resolver os caminhos no servidor e recusar itens desconhecidos, repetidos ou fora da raiz. Validar subpastas de destino e impedir que a saída seja reanalisada como entrada.
3. Registrar tamanho e data de alteração na análise e verificar novamente antes de executar. Para candidatos a mover, comparar também o hash do conteúdo analisado com o atual. Em divergência, pular e solicitar reanálise. Nunca sobrescrever.
4. Confirmar o plano exato antes de copiar ou mover. O perfil de limpeza envia os aprovados para pasta separada e reversível. Não apagar automaticamente. Manter cópia disponível para testes.
5. Registrar intenção e conclusão por arquivo em diário persistente, mantendo o CSV e a compatibilidade do desfazer. Parar deve concluir o arquivo em curso e impedir o começo do próximo. Mostrar resultado parcial e permitir reconciliação após interrupção.
6. Usar a mesma rotina segura para mover e desfazer. Entre volumes, verificar integridade da cópia antes de remover a origem. Se a persistência remota não puder ser confirmada, preservar a origem e registrar cópia pendente. Se o original já existir ou o destino tiver mudado, bloquear a restauração e explicar.

## 3. Interface e UX

Antes desta etapa, consultar as instruções e a skill de UX para Gemini/Antigravity que o proprietário disponibilizar no repositório. Registrar qual orientação foi usada. A skill ainda não faz parte desta especificação. Na ausência dela, concluir o fluxo funcional com os componentes atuais e deixar a direção visual em aberto.

- **Início** — pasta de origem, amostra ou análise completa, perfil de limpeza em destaque e configurações avançadas recolhidas.
- **Análise** — fase atual, progresso, estimativa, falhas e ação Parar com retorno visível.
- **Revisão** — abrir nos candidatos à limpeza. Separar dúvidas, protegidas e erros. Filtros por motivo, confiança, tamanho e pasta. Exibir imagem inteira ao ampliar, inclusive texto nas bordas. Mostrar motivos em português, como “Saudação sobre uma paisagem”.
- **Decisão** — permitir selecionar em lote, manter uma foto, marcar como mensagem e desfazer a última edição. Distinguir seleção visível de todos os resultados. Preservar seleção e correções ao filtrar. Mostrar como os ajustes alteram os totais antes da confirmação.
- **Conclusão** — indicar origem, destino, ação, quantidades reais, falhas e itens pendentes. Acesso direto ao registro e ao desfazer. Nunca chamar uma cópia de espaço liberado.
- Validar fluxo por teclado, foco visível, legibilidade, contraste e estados sem depender apenas de cor. Conferir janela estreita e desktop, pasta vazia, modelo indisponível, interrupção e erro parcial. Evitar carregar originais em massa.

## 4. Critérios de aceite e evidências

Criar testes automatizados com sinais simulados e arquivos temporários. Validar a inferência separadamente com imagens sintéticas e uma amostra rotulada autorizada, fora do Git. Não executar movimentação na galeria real durante os testes.

| Caso | Aceite no perfil padrão |
|---|---|
| Mesma paisagem limpa e com “Bom dia” destacado no topo, centro e rodapé | Preservar a limpa e identificar os três cartões |
| Print de conversa com paisagem e balões | Candidato a mensagem |
| Pet, praia sem EXIF, foto encaminhada, placa de rua e data de câmera | Nenhuma entra na limpeza |
| Rosto confiável sobre fundo com texto | Preservar |
| Comprovante em captura e caso documental 0,54 contra 0,46 | Proteger o primeiro e revisar o segundo |
| CLIP desligado, OCR indisponível, erro de leitura | Sem promoção indevida a mensagem e falha visível |
| Mesmos sinais e limites na CLI e no painel | Categoria e motivo idênticos, inclusive nos limites |
| Reabrir sessão, filtrar e ajustar sliders | Correções preservadas e nenhuma inferência nova |
| Arquivo substituído, destino ocupado, falha de cópia, interrupção e desfazer entre volumes | Sem perda nem sobrescrita, registro consistente e recuperação verificável |

Comparar versão atual e proposta no mesmo conjunto, separando exemplos de calibração e avaliação. Relatar contagens de fotos e documentos enviados indevidamente à limpeza, cartões com paisagem encontrados e perdidos, volume de revisão e tempo por imagem. Comparar recorte central, vista inteira e OCR para justificar o custo. Exigir zero fotos e documentos protegidos enviados à limpeza nos testes de regressão e melhora na recuperação dos cartões sobre paisagem sem aumentar falsos positivos na amostra de avaliação. Se faltar amostra rotulada, declarar a validação pendente.

Entregar mudanças em etapas revisáveis, testes, atualização do README, instruções de dependências e comparativo antes/depois. Para a interface, anexar capturas com dados fictícios. Não usar o total de correções manuais históricas como medida de precisão.
