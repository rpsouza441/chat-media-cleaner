# Especificação e Plano — Chat Media Cleaner (`triagem.py`)

## 1. Objetivo
Separar automaticamente fotos reais de prints de tela, memes e imagens de "bom dia" acumuladas em pastas de WhatsApp e Telegram, usando detecção facial local via Machine Learning (**Buffalo_L / ONNX Runtime** com aceleração DirectML/GPU e fallback para CPU).

---

## 2. Estratégia: Mover vs. Copiar
- **Modo Teste (`--amostra 100`, padrão):** **copia** até 100 imagens aleatórias (seed fixa `42`) para `Triagem_Teste_*`, sem alterar nenhum arquivo original. Ideal para calibrar confiança antes do lote completo.
- **Modo Mover (`--mover`):** **move** todos os arquivos analisados para `Triagem_Final_*`, separados nas 3 pastas abaixo.
  - **Por que mover todas as 3 categorias?**
    - Garante rastreabilidade total: tudo o que saiu da pasta de origem foi efetivamente analisado; o que sobrar na origem são arquivos não-imagem (ex.: vídeos, PDFs) ou itens não processados em caso de interrupção.
    - É instantâneo no mesmo volume (usa `rename`, sem duplicar gigabytes em disco).
    - É **100% reversível** via `--desfazer registro.csv`.
  - *(Opcional)* A flag `--manter-rostos` mantém `Com_Rosto` na pasta original caso desejado.

---

## 3. Categorias e Critérios de Classificação

| Pasta de Destino | Significado | Critério | Motivos no CSV |
| :--- | :--- | :--- | :--- |
| **`Com_Rosto`** | Fotos confiáveis com rosto | `score >= 0.65` e rosto com tamanho compatível com foto real | `rosto_ok` |
| **`Revisar`** | Casos incertos / não confiáveis | Score intermediário (`0.40 <= score < 0.65` com `area >= 0.15%`), print com rosto pequeno (`area < 4%`), rosto minúsculo (`area < 0.3%` e `lado < 5%`), imagem `< 160 px` ou multiquadro (GIF/WEBP animado) | `print_com_rosto`, `rosto_muito_pequeno`, `score_intermediario`, `imagem_pequena`, `multiquadro` |
| **`Sem_Rosto`** | Prints, "bom dia", memes sem rosto | `score < 0.40` (ou ruído microscópico `area < 0.15%` com `score < 0.65`), após checagem em 4 recortes sobrepostos se imagem > 1000 px | `print_sem_rosto`, `sem_rosto` |

### Heurística conservadora de print (`looks_like_screenshot`)
Uma imagem é sinalizada como provável print se:
1. O nome começa com `screenshot`, `captura`, `screen_` ou `img_screenshot`; **ou**
2. É `.png` sem tags EXIF de câmera (`Make`/`Model`) **e** proporção alongada típica de tela (`>= 1.75`, ex.: 16:9, 19.5:9, 20:9).

> **Regra de segurança:** um provável print *com* rosto detectado **nunca** vai direto para `Sem_Rosto` — vai para `Revisar` (`print_com_rosto`) para conferência humana.

---

## 4. Garantias de Segurança e Validação
1. **Sem sobrescrita:** tanto na cópia (`open('xb')`) quanto na movimentação (`Path.rename`) e no `--desfazer`, qualquer conflito de destino aborta o arquivo com erro registrado sem sobrescrever nada.
2. **Integridade durante leitura:** `st_mtime_ns` e `st_size` são conferidos antes e depois da inferência; se o arquivo mudou no meio, ele não é movido.
3. **Sem symlinks/junctions:** ignorados durante a varredura para evitar loops ou movimentações fora da árvore esperada.
4. **Auditoria completa (`registro.csv`):** salvo em UTF-8 com BOM (`;` como separador, compatível com Excel) contendo `Origem;Categoria;Motivo;Score;Area_Rosto;Destino;Ação`, com `flush()` a cada arquivo.
5. **Reversão segura (`--desfazer registro.csv`):** restaura cada arquivo com `Ação == 'movida'` para o caminho original, recusando sobrescrever se a origem já existir, e remove apenas diretórios vazios da triagem.
6. **Resiliência:** erros de permissão em subpastas são logados sem derrubar o lote; `Ctrl+C` encerra graciosamente preservando o CSV parcial.

---

## 5. Plano de Execução e Testes
1. **Testes automatizados (`tests/test_triagem.py`):** validar classificação (todos os ramos), heurística de print, modo teste, modo mover (3 pastas), rollback via `registro.csv` e proteção contra sobrescrita.
2. **Teste piloto real (Modo Teste — 100 fotos):** rodar sobre uma pasta real de WhatsApp/Telegram (somente cópia) e inspecionar `Com_Rosto`, `Revisar` e `Sem_Rosto`.
3. **Calibração (se necessário):** ajustar `--threshold-rosto` ou `--threshold-revisar` com base no piloto.
4. **Execução definitiva (Modo Mover):** rodar na pasta completa, revisar `Revisar` e `Sem_Rosto` antes de excluir definitivamente os prints.

---

## 6. Plano da Fase 2 — Classificação Semântica (Fotos Reais vs. Prints/Cartões)

### Problema identificado no piloto
A detecção facial (Estágio 1) separa bem fotos com rosto, mas em `Sem_Rosto` e `Revisar` ainda ficam misturados:
- **Fotos reais sem rosto frontal** que vale preservar: pets/animais, plantas/paisagens, comida/pães, pessoas de costas/meio perfil.
- **Imagens descartáveis**: prints de tela, comprovantes, memes e cartões de "Bom dia / Boa noite" com texto sobreposto.

### Arquitetura proposta (2 estágios, 100% local via ONNX Runtime DirectML)
1. **Estágio 1 (atual — Buffalo_L):** separa `Com_Rosto` primeiro (alta velocidade).
2. **Estágio 2 (novo — CLIP / SigLIP ONNX sobre o restante):**
   - Usa um modelo vision-language leve em ONNX (ex.: **MobileCLIP** ou **CLIP ViT-B/32** quantizado/FP16), rodando no mesmo `onnxruntime-directml` já instalado (sem precisar de PyTorch).
   - Compara o embedding da imagem contra dois grupos de prompts semânticos (zero-shot):
     - **`Foto_Real` (preservar):** animais/pets, plantas/flores/natureza, comida/pães/pratos, pessoa de costas/perfil, objetos/paisagens fotografados por câmera.
     - **`Print_ou_Cartao` (descartar):** print de tela de celular/chat, cartão de "bom dia/boa noite" com texto decorativo, versículo/frase sobre imagem, meme ou arte gráfica, comprovante/documento de tela.
   - *(Opcional — reforço para cartões com texto)* **RapidOCR (ONNX)** apenas em casos intermediários para confirmar presença de texto sobreposto ("bom dia", "boa noite", "amém", etc.).

### Novas pastas na Fase 2 (implementado — CLIP hierárquico 2-em-2)
- **`Com_Rosto`** — fotos com pessoas (Estágio 1 — Buffalo_L, `score >= 0.65`)
- **`Fotos_Outros`** — fotos reais sem rosto (pets, plantas, comida, paisagens, pessoa de costas; Passo 1 CLIP >= `0.60`)
- **`Documentos`** — receitas médicas, ofícios, comprovantes, cartões de visita, fotos de tela com e-mail (Passo 2 CLIP >= `0.55` dentro de Não-Foto)
- **`Prints_Mensagens`** — prints de tela, cartões de bom dia/boa noite, versículos, memes (Passo 2 CLIP < `0.55` dentro de Não-Foto)
- **`Revisar`** — casos de baixa confiança no Passo 1 (`< 0.60`), imagens `< 160 px` ou multiquadro

