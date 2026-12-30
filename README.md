# chat-media-cleaner

Ferramenta em Python com Machine Learning (detector facial **Buffalo_L** via ONNX Runtime) para fazer triagem de imagens de pastas como WhatsApp e Telegram, separando fotos com rostos de prints, memes e mensagens sem rosto.

> Especificação completa e plano de validação em [`specs/triagem-spec.md`](specs/triagem-spec.md).

## Como funciona

O script executa um pipeline unificado (100% local via ONNX Runtime) e organiza as imagens em 5 categorias:

- **`Com_Rosto`** *(Buffalo_L)*: fotos confiáveis com rosto (`score >= 0.65`) — sempre protegidas.
- **`Fotos_Outros`** *(CLIP ViT-B/32 dupla vista + OCR)*: fotos reais sem rosto frontal (pets, plantas, paisagens, praias, comida, pessoa de costas).
- **`Documentos`** *(CLIP + OCR)*: receitas médicas, ofícios, comprovantes, notas fiscais e fotos de tela com e-mails/documentos.
- **`Prints_Mensagens`** *(CLIP dupla vista + OCR local RapidOCR)*: cartões de "bom dia/boa noite" (inclusive sobre paisagens), frases religiosas, memes e capturas de conversa.
- **`Revisar`**: casos de baixa confiança, conflitos, imagens `< 160 px` ou multiquadro.

Por padrão, o perfil **Limpar mensagens** move apenas `Prints_Mensagens` para uma pasta reversível e mantém todo o resto intacto na origem.

### Dependências básicas (Análise rápida — padrão, sem OCR)
- **Windows (DirectML GPU):** `iniciar.cmd` instala `requirements.txt` (sem baixar OCR).
- **Debian / Linux (CPU):** `./iniciar.sh` instala `requirements-linux.txt` (sem baixar OCR).

### Instalação opcional do OCR local (RapidOCR ONNX)
O OCR vem **desligado por padrão** para manter a análise rápida. Ele é opcional e ajuda a recuperar cartões de texto sobre paisagens:

- **Windows (preservando GPU `onnxruntime-directml`):**
  ```powershell
  .\.venv\Scripts\python.exe -m pip install -r requirements-ocr.txt
  .\.venv\Scripts\python.exe -m pip install --no-deps rapidocr-onnxruntime
  ```
- **Debian / Linux:**
  ```bash
  ./.venv/bin/python -m pip install rapidocr-onnxruntime
  ```

Na CLI, use `--ocr` para ativar o OCR explicitamente (ou `--sem-clip` para usar apenas detecção facial).

### Modos de execução
- **Teste (padrão):** copia até 100 fotos para `Triagem_Teste_*` ao lado da pasta selecionada, sem alterar os originais.
- **Mover tudo (`--mover`):** move os arquivos analisados para `Com_Rosto`, `Revisar` e `Sem_Rosto` dentro de `Triagem_Final_*`, gerando um `registro.csv` com `Motivo`, `Score` e `Area_Rosto`.
- **Desfazer (`--desfazer registro.csv`):** restaura com segurança todos os arquivos movidos de volta ao caminho original, sem sobrescrever nada.

## Requisitos

- Windows x64 com Python 3.12 (`py -3.12`)
- Aceleração por GPU via DirectML (`onnxruntime-directml`) com fallback automático para CPU.

## Instalação e uso

### Painel Web Interativo (Recomendado — Windows e Debian/Linux)

- **Windows:** execute `iniciar.cmd` — abre automaticamente `http://127.0.0.1:8765` no navegador com:
  - Dry-Run com thumbnails em cache local (sem alterar arquivos originais).
  - Sliders ao vivo (`Buffalo_L` e `CLIP`) com recálculo instantâneo sem rodar a IA novamente.
  - Revisão visual com reclassificação manual de 1 clique.
  - Mapeamento customizável das pastas de destino (ex.: agrupar `Com_Rosto` + `Fotos_Outros` + `Documentos` em uma pasta `Aprovadas`) e botão **Desfazer** via `registro.csv`.
- **Debian / Linux (ideal para OneDrive via `rclone mount`):**
  ```bash
  chmod +x iniciar.sh
  ./iniciar.sh
  ```
  Acesse pelo navegador em `http://<ip-do-debian>:8765` (ou via Tailscale). Veja mais detalhes em [`specs/web-dryrun-spec.md`](specs/web-dryrun-spec.md).

### Linha de comando (CLI)
```powershell
# Teste com 100 fotos (somente cópia)
.\.venv\Scripts\python.exe triagem.py --pasta "C:\caminho\WhatsApp Images"

# Mover tudo para Com_Rosto / Revisar / Sem_Rosto
.\.venv\Scripts\python.exe triagem.py --pasta "C:\caminho\WhatsApp Images" --mover

# Reverter uma movimentação usando o registro.csv
.\.venv\Scripts\python.exe triagem.py --desfazer "C:\caminho\Triagem_Final_xxx\registro.csv"
```

## Testes automatizados
```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
